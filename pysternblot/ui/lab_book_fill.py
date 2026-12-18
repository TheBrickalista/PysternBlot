# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, version 3 of the License.

"""The preview dialog of the two fills between a loading plan and the
legend (labbook.legend_fill_preview / plan_fill_preview): per category a
checkbox, a "Write to" (or "Read from") row, old -> new for that row, and
amber notes. Two categories cannot use the same row: OK is refused, saying
which. OK is disabled while no line is ticked (with a row). It only chooses: the tab applies the choice (logged) and saves."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QGridLayout,
    QLabel,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from .lab_book_forms import mnemonic_text

AMBER = "color: #92400e; background: #fef3c7; padding: 4px;"
ERROR = "color: #991b1b;"


def _cells(values) -> str:
    if values is None:
        return "(new row)"
    return " | ".join(v if v.strip() else "·" for v in values) or "(no cells)"


def option_line(option) -> str:
    """"a | b → c | d", "(unchanged)" when nothing would change."""
    text = f"{_cells(option.old)} → {_cells(option.new)}"
    return text if option.changed else text + "  (unchanged)"


class FillDialog(QDialog):
    """Pick the lines a fill applies, and the row each uses. selected()
    gives {key: target} for the ticked lines."""

    def __init__(self, title: str, intro: str, preview, others: list[str] | None = None,
                 parent=None, *, reading: bool = False):
        super().__init__(parent)
        self.setWindowTitle(title)
        self._items = {item.key: item for item in preview.items}
        layout = QVBoxLayout(self)
        intro_label = QLabel(intro)
        intro_label.setWordWrap(True)
        layout.addWidget(intro_label)
        self.notes = []
        texts = list(preview.notes)
        if others:
            texts.append("After this fill, these rows would differ from their loading plan: "
                         + "; ".join(others) + ".")
        for note in texts:
            label = QLabel(note)
            label.setWordWrap(True)
            label.setStyleSheet(AMBER)
            layout.addWidget(label)
            self.notes.append(label)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        inner = QWidget()
        grid = QGridLayout(inner)
        grid.addWidget(QLabel("Read from" if reading else "Write to"), 0, 1)
        self.boxes: dict[str, QCheckBox] = {}
        self.targets: dict[str, QComboBox] = {}
        self.lines: dict[str, QLabel] = {}
        self.line_notes: dict[str, QLabel] = {}
        row = 1
        for item in preview.items:
            box = QCheckBox(mnemonic_text(item.label))
            box.setChecked(item.checked)
            combo = QComboBox()
            # Item data: the option's index (Qt would turn a tuple into a list).
            if item.default is None:
                combo.addItem("(choose a row)", -1)
            for i, option in enumerate(item.options):
                combo.addItem(option.label, i)
            combo.setCurrentIndex(item.default if item.default is not None else 0)
            line = QLabel("")
            line.setWordWrap(True)
            note = QLabel("")
            note.setWordWrap(True)
            note.setStyleSheet(AMBER)
            grid.addWidget(box, row, 0)
            grid.addWidget(combo, row, 1)
            grid.addWidget(line, row, 2)
            grid.addWidget(note, row + 1, 1, 1, 2)
            self.boxes[item.key] = box
            self.targets[item.key] = combo
            self.lines[item.key] = line
            self.line_notes[item.key] = note
            combo.currentIndexChanged.connect(lambda _i, k=item.key: self._show_line(k))
            combo.currentIndexChanged.connect(self._update_ok)
            box.toggled.connect(self._update_ok)
            self._show_line(item.key)
            row += 2
        if not preview.items:
            grid.addWidget(QLabel("Nothing to fill."), row, 0, 1, 3)
        grid.setColumnStretch(2, 1)
        grid.setRowStretch(row + 1, 1)
        scroll.setWidget(inner)
        layout.addWidget(scroll, 1)
        self.error = QLabel("")
        self.error.setWordWrap(True)
        self.error.setStyleSheet(ERROR)
        self.error.setVisible(False)
        layout.addWidget(self.error)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._on_ok)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.ok_btn = buttons.button(QDialogButtonBox.Ok)
        self._update_ok()
        self.resize(760, 460)

    def target(self, key: str):
        """The target picked for a line (None: no row chosen)."""
        i = self.targets[key].currentData()
        options = self._items[key].options
        return options[i].target if i is not None and 0 <= i < len(options) else None

    def set_target(self, key: str, target) -> None:
        options = self._items[key].options
        i = next(n for n, o in enumerate(options) if o.target == target)
        combo = self.targets[key]
        combo.setCurrentIndex(combo.findData(i))

    def _show_line(self, key: str) -> None:
        item = self._items[key]
        option = item.option(self.target(key))
        notes = list(item.notes)
        if option is None:
            self.lines[key].setText("")
        else:
            self.lines[key].setText(option_line(option))
            notes += list(option.notes)
        self.line_notes[key].setText("\n".join(notes))
        self.line_notes[key].setVisible(bool(notes))

    def selected(self) -> dict:
        return {key: self.target(key) for key, box in self.boxes.items()
                if box.isChecked() and self.target(key) is not None}

    def _update_ok(self, *_args) -> None:
        """No silent no-op: OK only when a line is ticked with a row."""
        self.ok_btn.setEnabled(bool(self.selected()))

    def problem(self) -> str | None:
        """Why OK is refused: two ticked lines on one existing row."""
        seen: dict = {}
        for key, target in self.selected().items():
            if isinstance(target, tuple):
                if target in seen:
                    return (f"“{seen[target]}” and “{key}” use the same row "
                            f"({self.targets[key].currentText()}). Pick another row for one "
                            "of them.")
                seen[target] = key
        return None

    def _on_ok(self) -> None:
        if not self.selected():
            return
        problem = self.problem()
        self.error.setText(problem or "")
        self.error.setVisible(bool(problem))
        if problem is None:
            self.accept()
