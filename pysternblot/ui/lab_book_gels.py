# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, version 3 of the License.

"""The Gels page of the Lab book tab (loading plans), and the gel box of
the Blots & channels page (gel links).

Every change is a labbook.py call made after host.lab_book_may_edit(),
followed by host.lab_book_committed(); if that save does not happen, the
change is rolled back in memory (labbook.snapshot / roll_back) and the
field keeps its text, marked amber. Fields commit when an edit is finished,
never per keystroke; a fill down over a selected run, a categories edit and
a bracket drag are each one gesture, one log entry.

A new gel's categories are the left labels of the legend's rows
(labbook.legend_categories). Lane samples, lane values and category names
are picked from the Legend tab's menu list (host.lab_book_legend_suggestions),
and new ones added to it, as the Legend tab does. The plan never writes the
legend (that is PR 5's explicit fill)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .. import labbook
from .gel_mockup import GelMockup
from .lab_book_forms import UNSAVED_TIP, blot_label, channel_label, mnemonic_text
from .widgets import EditableHistoryCombo

SAMPLE_HINT = "Printed on original-data pages and exports. For patient samples, use codes."
NOTE_HINT = ("Included in the integrity report and the log. For private remarks, "
             "use a lab-book note (Notes page).")
NO_GEL = "(no gel)"
NO_CATEGORIES_HINT = ("No categories yet. Add rows in the Legend tab, "
                      "or use Edit categories…")
_UNSAVED_STYLE = "border: 2px solid #d97706; background: #fffbeb;"
_INVALID_STYLE = "border: 2px solid #dc2626;"
_WARNING_STYLE = "color: #92400e; background: #fef3c7; padding: 4px;"
_FIELD_LABELS = {"sample": "Sample", "volume_ul": "Volume (µL)", "protein_ug": "Protein (µg)",
                 "ladder": "Ladder", "note": "Note"}

SAVED, UNCHANGED, NOT_SAVED = "saved", "unchanged", "not_saved"


def _now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def apply_change(page, fn) -> str:
    """Run one labbook change for a page (which has _project, _host,
    _read_only): SAVED, UNCHANGED (nothing to do, or refused with a
    message), or NOT_SAVED (refused by the window, or the save did not
    happen: the change is rolled back)."""
    project = page._project
    if project is None or page._read_only or not page._host.lab_book_may_edit():
        return NOT_SAVED
    snap = labbook.snapshot(project)
    try:
        changed = fn()
    except (ValueError, KeyError) as e:          # GelInUseError, an invalid value
        # Refused before changing anything; roll back only if something was
        # written all the same, so the lab book objects stay the same.
        if len(project.operation_log) != snap.log_length:
            labbook.roll_back(project, snap)
        page.show_refusal(str(e))
        return UNCHANGED
    if not changed:
        return UNCHANGED
    if not page._host.lab_book_committed():
        labbook.roll_back(project, snap)
        return NOT_SAVED
    return SAVED


def link_label(project, link) -> str:
    """How a gel link's blot or channel is named in brackets and messages."""
    blot = next((b for b in project.panel.blots if b.id == link.blot_id), None)
    if blot is None:
        return f"missing (blot {link.blot_id})"
    if link.channel_index is None:
        return blot_label(blot) + (" (all channels)" if blot.is_nir() else "")
    ch = next((c for c in blot.channels if c.channel_index == link.channel_index), None)
    return channel_label(blot, ch) if ch is not None else \
        f"{blot_label(blot)} · ch{link.channel_index} (missing)"


def lane_label(lane) -> str:
    if lane.sample.strip():
        return lane.sample.strip()
    return ", ".join(v for v in lane.values if (v or "").strip())


def _marker_sets(host, project) -> list[tuple[str, str]]:
    fn = getattr(host, "lab_book_marker_sets", None)
    if fn is not None:
        return list(fn())
    return [(m.id, m.name) for m in project.marker_sets]


def _suggestions(host) -> list[str]:
    fn = getattr(host, "lab_book_legend_suggestions", None)
    return list(fn()) if fn is not None else []


def _add_suggestion(host, text: str) -> None:
    fn = getattr(host, "lab_book_add_legend_suggestion", None)
    if fn is not None and (text or "").strip():
        fn(text)


# ---------------------------------------------------------------------------
# Categories dialog
# ---------------------------------------------------------------------------

class CategoriesDialog(QDialog):
    """Edit a plan's categories: add (from the legend's menu list or typed),
    rename (old -> new, values carried), remove (asks first, listing the
    lanes holding a value), reorder (values follow by name). result()
    gives (categories, renames {original: new})."""

    def __init__(self, gel, suggestions: list[str], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Edit categories")
        self._gel = gel
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Categories are the legend rows the plan fills (e.g. siRNA, "
                                "Treatment), in order. Renaming keeps the lanes' values."))
        self.list = QListWidget()
        for c in gel.categories:
            item = QListWidgetItem(c)
            item.setData(Qt.UserRole, c)          # the original name
            self.list.addItem(item)
        layout.addWidget(self.list)
        add_row = QHBoxLayout()
        self.new_combo = EditableHistoryCombo(suggestions)
        self.new_combo.setCurrentText("")
        self.add_btn = QPushButton("Add")
        add_row.addWidget(self.new_combo, 1)
        add_row.addWidget(self.add_btn)
        layout.addLayout(add_row)
        buttons = QHBoxLayout()
        self.rename_btn = QPushButton("Rename…")
        self.remove_btn = QPushButton("Remove…")
        self.up_btn = QPushButton("Up")
        self.down_btn = QPushButton("Down")
        for b in (self.rename_btn, self.remove_btn, self.up_btn, self.down_btn):
            buttons.addWidget(b)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        self.error = QLabel("")
        self.error.setStyleSheet("color: #991b1b;")
        layout.addWidget(self.error)
        box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        box.accepted.connect(self._accept)
        box.rejected.connect(self.reject)
        layout.addWidget(box)
        self.add_btn.clicked.connect(lambda: self.add_category(self.new_combo.currentText()))
        self.rename_btn.clicked.connect(self._rename_selected)
        self.remove_btn.clicked.connect(self._remove_selected)
        self.up_btn.clicked.connect(lambda: self.move(self.list.currentRow(), -1))
        self.down_btn.clicked.connect(lambda: self.move(self.list.currentRow(), 1))

    def categories(self) -> list[str]:
        return [self.list.item(i).text() for i in range(self.list.count())]

    def _taken(self, name: str, except_row: int = -1) -> bool:
        return any(c.casefold() == name.casefold()
                   for i, c in enumerate(self.categories()) if i != except_row)

    def add_category(self, name: str) -> bool:
        name = (name or "").strip()
        if not name or self._taken(name):
            self.error.setText("Give a name not already in the list." if name else "")
            return False
        item = QListWidgetItem(name)
        item.setData(Qt.UserRole, None)
        self.list.addItem(item)
        self.new_combo.setCurrentText("")
        self.error.setText("")
        return True

    def rename(self, row: int, name: str) -> bool:
        name = (name or "").strip()
        if not 0 <= row < self.list.count() or not name or self._taken(name, row):
            self.error.setText("Give a name not already in the list.")
            return False
        self.list.item(row).setText(name)
        self.error.setText("")
        return True

    def remove(self, row: int) -> bool:
        """Asks first when lanes hold a value for the category."""
        if not 0 <= row < self.list.count():
            return False
        item = self.list.item(row)
        original = item.data(Qt.UserRole)
        lanes = labbook.category_lanes(self._gel, original) if original else []
        if lanes and not self.confirm_remove(item.text(), lanes):
            return False
        self.list.takeItem(row)
        return True

    def move(self, row: int, delta: int) -> None:
        target = row + delta
        if not (0 <= row < self.list.count() and 0 <= target < self.list.count()):
            return
        item = self.list.takeItem(row)
        self.list.insertItem(target, item)
        self.list.setCurrentRow(target)

    def result_value(self) -> tuple[list[str], dict[str, str]]:
        renames = {}
        for i in range(self.list.count()):
            item = self.list.item(i)
            original = item.data(Qt.UserRole)
            if original is not None and original != item.text():
                renames[original] = item.text()
        return self.categories(), renames

    def _rename_selected(self) -> None:
        row = self.list.currentRow()
        if row < 0:
            return
        name = self.ask_new_name(self.list.item(row).text())
        if name is not None:
            self.rename(row, name)

    def _remove_selected(self) -> None:
        self.remove(self.list.currentRow())

    def _accept(self) -> None:
        self.accept()

    # Dialogs (separate, so tests can answer them)
    def ask_new_name(self, current: str) -> str | None:
        name, ok = QInputDialog.getText(self, "Rename category",
                                        f"New name for “{current}” (its values are kept):",
                                        text=current)
        return name if ok else None

    def confirm_remove(self, name: str, lanes: list[int]) -> bool:
        return QMessageBox.question(
            self, "Remove category",
            f"Lanes {labbook._ranges(lanes)} have a value for “{name}”. Remove the category "
            "and these values?") == QMessageBox.Yes


# ---------------------------------------------------------------------------
# Lane editor
# ---------------------------------------------------------------------------

class LaneEditor(QWidget):
    """The selected lane's fields. Emits field_committed(field, value) or
    value_committed(category, value) when an edit is finished and differs
    from what is shown. A volume or protein entry that is not a number >= 0
    keeps its text, outlined in red, and is not committed."""
    field_committed = Signal(str, object)
    value_committed = Signal(str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._shown: dict[str, Any] = {}
        self._unsaved: set[str] = set()
        self._read_only = False
        self._loading = False
        self._emitted: dict[str, Any] = {}
        self.category_widgets: dict[str, EditableHistoryCombo] = {}
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        self.title = QLabel("")
        self.title.setStyleSheet("font-weight: 600;")
        root.addWidget(self.title)
        self.form = QFormLayout()
        root.addLayout(self.form)
        # Fed by the legend's menu list, like the category values. Picking an
        # entry or finishing an edit (cleared included) commits.
        self.sample = EditableHistoryCombo()
        self.sample.setToolTip(SAMPLE_HINT)
        self.sample.activated.connect(lambda _i: self._emit_field("sample"))
        self.sample.lineEdit().editingFinished.connect(lambda: self._emit_field("sample"))
        self.form.addRow("Sample", self.sample)
        self.sample_hint = QLabel(SAMPLE_HINT)
        self.sample_hint.setWordWrap(True)
        self.sample_hint.setStyleSheet("color: #6b7280; font-size: 10px;")
        self.form.addRow("", self.sample_hint)
        self.categories_form = QFormLayout()
        root.addLayout(self.categories_form)
        amounts = QFormLayout()
        root.addLayout(amounts)
        self.volume_ul = QLineEdit()
        self.protein_ug = QLineEdit()
        self.protein_ug.setPlaceholderText("optional")
        for field, w in (("volume_ul", self.volume_ul), ("protein_ug", self.protein_ug)):
            w.textChanged.connect(lambda _t, f=field: self._check_amount(f))
            w.editingFinished.connect(lambda f=field: self._emit_field(f))
            amounts.addRow(_FIELD_LABELS[field], w)
        ladder_row = QHBoxLayout()
        self.ladder = QCheckBox("Ladder")
        self.ladder.toggled.connect(lambda _c: self._emit_field("ladder"))
        self.marker_set = QComboBox()
        self.marker_set.activated.connect(lambda _i: self._emit_field("marker_set_id"))
        ladder_row.addWidget(self.ladder)
        ladder_row.addWidget(QLabel("marker set"))
        ladder_row.addWidget(self.marker_set, 1)
        amounts.addRow("", ladder_row)
        self.note = QLineEdit()
        self.note.setPlaceholderText("short, e.g. empty, omitted")
        self.note.editingFinished.connect(lambda: self._emit_field("note"))
        amounts.addRow("Note", self.note)
        self.note_hint = QLabel(NOTE_HINT)
        self.note_hint.setWordWrap(True)
        self.note_hint.setStyleSheet("color: #6b7280; font-size: 10px;")
        amounts.addRow("", self.note_hint)
        self._widgets = {"sample": self.sample, "volume_ul": self.volume_ul,
                         "protein_ug": self.protein_ug, "ladder": self.ladder,
                         "marker_set_id": self.marker_set, "note": self.note}

    # ------------------------------------------------------------------
    def set_lane(self, gel, lane_number: int | None, suggestions: list[str],
                 marker_sets: list[tuple[str, str]], selected: int = 1) -> None:
        """Show lane lane_number of gel (None: nothing). Clears marks."""
        self._loading = True
        self._emitted.clear()
        try:
            while self.categories_form.rowCount():
                self.categories_form.removeRow(0)
            self.category_widgets.clear()
            lane = gel.lanes[lane_number - 1] if gel is not None and lane_number else None
            self.setEnabled(lane is not None)
            if lane is None:
                self.title.setText("No lane selected.")
                return
            self.title.setText(f"Lane {lane_number}" + (
                f" (first of {selected} selected lanes)" if selected > 1 else ""))
            for i, category in enumerate(gel.categories):
                combo = EditableHistoryCombo(suggestions)
                value = lane.values[i] if i < len(lane.values) else ""
                combo.setCurrentText(value)
                combo.committed.connect(lambda text, c=category: self._emit_value(c, text))
                self.category_widgets[category] = combo
                self.categories_form.addRow(mnemonic_text(category), combo)
                self._shown[f"cat:{category}"] = value
            self.sample.set_items(suggestions)
            self.sample.setCurrentText(lane.sample)
            self.volume_ul.setText("" if lane.volume_ul is None else f"{lane.volume_ul:g}")
            self.protein_ug.setText("" if lane.protein_ug is None else f"{lane.protein_ug:g}")
            self.ladder.setChecked(lane.ladder)
            self.marker_set.clear()
            self.marker_set.addItem("(none)", "")
            for marker_id, name in marker_sets:
                self.marker_set.addItem(name or marker_id, marker_id)
            idx = self.marker_set.findData(lane.marker_set_id or "")
            if idx < 0:
                self.marker_set.addItem(f"missing ({lane.marker_set_id})", lane.marker_set_id)
                idx = self.marker_set.count() - 1
            self.marker_set.setCurrentIndex(idx)
            self.note.setText(lane.note)
            for field in self._widgets:
                self._shown[field] = self._value(field)
        finally:
            self._loading = False
        for key in list(self._unsaved):
            self._style(key, "")
        self._unsaved.clear()
        self._check_amount("volume_ul")
        self._check_amount("protein_ug")
        self.set_read_only(self._read_only)

    def set_read_only(self, read_only: bool) -> None:
        self._read_only = read_only
        for w in (self.volume_ul, self.protein_ug, self.note):
            w.setReadOnly(read_only)
        for w in (self.sample, self.ladder, self.marker_set, *self.category_widgets.values()):
            w.setEnabled(not read_only)
        self.marker_set.setEnabled(not read_only and self.ladder.isChecked())

    # ------------------------------------------------------------------
    def _value(self, field: str) -> Any:
        w = self._widgets[field]
        if field == "ladder":
            return w.isChecked()
        if field == "marker_set_id":
            return w.currentData() or None
        if field == "sample":
            return w.currentText()
        return w.text()

    def amount_valid(self, field: str) -> bool:
        try:
            labbook.parse_amount(self._widgets[field].text())
        except ValueError:
            return False
        return True

    def _check_amount(self, field: str) -> None:
        if field in self._unsaved:
            return
        valid = self.amount_valid(field)
        w = self._widgets[field]
        w.setStyleSheet("" if valid else _INVALID_STYLE)
        w.setToolTip("" if valid else "Not a number of 0 or more: not saved until corrected.")

    def _emit_field(self, field: str) -> None:
        if self._loading or self._read_only:
            return
        if field in ("volume_ul", "protein_ug") and not self.amount_valid(field):
            return                      # kept, outlined red, not committed
        value = self._value(field)
        if value == self._shown.get(field):
            return
        if field == "sample":
            # Once per value: picking from the list also ends the edit.
            if self._emitted.get(field, object()) == value:
                return
            self._emitted[field] = value
        self.field_committed.emit(field, value)

    def _emit_value(self, category: str, text: str) -> None:
        if self._loading or self._read_only:
            return
        if text != self._shown.get(f"cat:{category}"):
            self.value_committed.emit(category, text)

    def _style(self, key: str, style: str, tip: str = "") -> None:
        w = (self.category_widgets.get(key[4:]) if key.startswith("cat:")
             else self._widgets.get(key))
        if w is not None:
            w.setStyleSheet(style)
            w.setToolTip(tip)

    def mark_unsaved(self, key: str) -> None:
        """Keep the text, outlined amber: the edit was not saved."""
        self._unsaved.add(key)
        self._style(key, _UNSAVED_STYLE, UNSAVED_TIP)

    def is_unsaved(self, key: str) -> bool:
        return key in self._unsaved


# ---------------------------------------------------------------------------
# The Gels page
# ---------------------------------------------------------------------------

class GelsPage(QWidget):
    changed = Signal()        # the lab book changed (other pages refresh)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._project = None
        self._host = None
        self._read_only = False
        self._gel_id: str | None = None
        root = QVBoxLayout(self)
        top = QHBoxLayout()
        top.addWidget(QLabel("Gel"))
        self.gel_combo = QComboBox()
        self.gel_combo.setMinimumWidth(180)
        self.new_btn = QPushButton("New gel")
        self.rename_btn = QPushButton("Rename…")
        self.remove_btn = QPushButton("Remove…")
        for w in (self.gel_combo, self.new_btn, self.rename_btn, self.remove_btn):
            top.addWidget(w)
        top.addSpacing(16)
        top.addWidget(QLabel("Gel preset"))
        self.preset_combo = QComboBox()
        self.preset_combo.setMinimumWidth(180)
        top.addWidget(self.preset_combo)
        top.addStretch(1)
        root.addLayout(top)
        second = QHBoxLayout()
        second.addWidget(QLabel("Lanes"))
        self.lanes_spin = QSpinBox()
        self.lanes_spin.setRange(1, labbook.MAX_LANES)
        self.lanes_spin.setKeyboardTracking(False)
        second.addWidget(self.lanes_spin)
        second.addSpacing(16)
        self.categories_label = QLabel("")
        second.addWidget(self.categories_label)
        self.categories_btn = QPushButton("Edit categories…")
        second.addWidget(self.categories_btn)
        self.fill_btn = QToolButton()
        self.fill_btn.setText("Fill down")
        self.fill_btn.setPopupMode(QToolButton.InstantPopup)
        self.fill_menu = QMenu(self.fill_btn)
        self.fill_btn.setMenu(self.fill_menu)
        second.addWidget(self.fill_btn)
        second.addStretch(1)
        root.addLayout(second)
        self.empty_label = QLabel("No loading plan yet: click New gel.")
        self.empty_label.setStyleSheet("color: #6b7280;")
        root.addWidget(self.empty_label)
        self.mockup = GelMockup()
        root.addWidget(self.mockup)
        self.warnings = QLabel("")
        self.warnings.setWordWrap(True)
        self.warnings.setStyleSheet(_WARNING_STYLE)
        root.addWidget(self.warnings)
        self.categories_hint = QLabel(NO_CATEGORIES_HINT)
        self.categories_hint.setWordWrap(True)
        self.categories_hint.setStyleSheet("color: #6b7280;")
        root.addWidget(self.categories_hint)
        self.lane_editor = LaneEditor()
        root.addWidget(self.lane_editor)
        root.addStretch(1)

        self.gel_combo.activated.connect(self._on_gel_picked)
        self.new_btn.clicked.connect(self._new_gel)
        self.rename_btn.clicked.connect(self._rename_gel)
        self.remove_btn.clicked.connect(self._remove_gel)
        self.preset_combo.activated.connect(self._on_preset_picked)
        self.lanes_spin.editingFinished.connect(self._on_lanes_edited)
        self.categories_btn.clicked.connect(self._edit_categories)
        self.mockup.selection_changed.connect(self._show_lane)
        self.mockup.range_changed.connect(self._on_range_dragged)
        self.mockup.lane_activated.connect(lambda _n: self.lane_editor.sample.setFocus())
        self.lane_editor.field_committed.connect(self._on_lane_field)
        self.lane_editor.value_committed.connect(self._on_lane_value)
        self.reload()

    # ------------------------------------------------------------------
    def bind(self, project, host) -> None:
        if project is not self._project:
            self._gel_id = None
        self._project = project
        self._host = host
        self.reload()

    def set_read_only(self, read_only: bool) -> None:
        self._read_only = read_only
        self._apply_read_only()

    def gel(self):
        lab_book = self._project.lab_book if self._project is not None else None
        return labbook.find_gel(lab_book, self._gel_id)

    def select_gel(self, gel_id: str) -> None:
        self._gel_id = gel_id
        self.reload()

    def reload(self) -> None:
        lab_book = self._project.lab_book if self._project is not None else None
        gels = lab_book.gels if lab_book is not None else []
        if self._gel_id not in {g.id for g in gels}:
            self._gel_id = gels[0].id if gels else None
        self.gel_combo.blockSignals(True)
        self.gel_combo.clear()
        for g in gels:
            self.gel_combo.addItem(g.name or g.id, g.id)
        self.gel_combo.setCurrentIndex(self.gel_combo.findData(self._gel_id))
        self.gel_combo.blockSignals(False)
        gel = self.gel()
        has = gel is not None
        self.mockup.setVisible(has)
        self.lane_editor.setVisible(has)
        self.categories_hint.setVisible(has and not gel.categories)
        self.gel_combo.setEnabled(has)
        self.empty_label.setVisible(not has)
        self.preset_combo.blockSignals(True)
        self.preset_combo.clear()
        self.preset_combo.addItem("(none)", "")
        for m in (lab_book.methods if lab_book is not None else []):
            if m.kind == "gel":
                self.preset_combo.addItem(m.name or m.id, m.id)
        if has:
            idx = self.preset_combo.findData(gel.gel_preset_id or "")
            if idx < 0:
                self.preset_combo.addItem(f"missing ({gel.gel_preset_id})", gel.gel_preset_id)
                idx = self.preset_combo.count() - 1
            self.preset_combo.setCurrentIndex(idx)
        self.preset_combo.blockSignals(False)
        if has:
            self.lanes_spin.blockSignals(True)
            self.lanes_spin.setValue(len(gel.lanes))
            self.lanes_spin.blockSignals(False)
            self.categories_label.setText(
                "Categories: " + (", ".join(gel.categories) or "none"))
            self._reload_mockup()
            warnings = labbook.marker_set_warnings(self._project, gel)
            self.warnings.setText("\n".join(warnings))
            self.warnings.setVisible(bool(warnings))
        else:
            self.warnings.setVisible(False)
        self._reload_fill_menu()
        self._show_lane()
        self._apply_read_only()

    def _reload_mockup(self) -> None:
        gel = self.gel()
        lanes = [{"label": lane_label(lane), "ladder": lane.ladder,
                  "empty": not lane_label(lane) and not lane.ladder} for lane in gel.lanes]
        brackets = [((link.blot_id, link.channel_index), link_label(self._project, link),
                     link.first_lane, link.last_lane)
                    for link in labbook.gel_links_to(self._project.lab_book, gel.id)]
        self.mockup.set_data(lanes, brackets, editable=not self._read_only)

    def _reload_fill_menu(self) -> None:
        self.fill_menu.clear()
        gel = self.gel()
        if gel is None:
            return
        entries = [("Sample", {"field": "sample"})]
        entries += [(c, {"category": c}) for c in gel.categories]
        entries += [(_FIELD_LABELS[f], {"field": f})
                    for f in ("volume_ul", "protein_ug", "ladder", "note")]
        for text, what in entries:
            action = self.fill_menu.addAction(mnemonic_text(text))
            action.triggered.connect(lambda _c=False, w=what: self.fill_down(**w))

    def _show_lane(self) -> None:
        gel = self.gel()
        lanes = self.mockup.selected_lanes() if gel is not None else []
        first = lanes[0] if lanes else None
        self.lane_editor.set_lane(gel, first, _suggestions(self._host),
                                  _marker_sets(self._host, self._project) if self._project
                                  else [], selected=len(lanes))
        self.fill_btn.setEnabled(gel is not None and len(lanes) > 1 and not self._read_only)

    def _apply_read_only(self) -> None:
        ro = self._read_only or self._project is None
        has = self.gel() is not None
        self.new_btn.setEnabled(not ro)
        for w in (self.rename_btn, self.remove_btn, self.preset_combo, self.lanes_spin,
                  self.categories_btn):
            w.setEnabled(has and not ro)
        self.fill_btn.setEnabled(has and not ro and len(self.mockup.selected_lanes()) > 1)
        self.mockup.set_editable(not ro)
        self.lane_editor.set_read_only(ro)

    # ------------------------------------------------------------------
    def _after(self, result: str) -> str:
        if result == SAVED:
            self.reload()
            self.changed.emit()
        return result

    def _on_gel_picked(self, _i: int) -> None:
        self._gel_id = self.gel_combo.currentData()
        self.reload()

    def _new_gel(self) -> None:
        created = {}

        def fn():
            created["gel"] = labbook.add_gel(self._project, timestamp_utc=_now())
            return True
        if apply_change(self, fn) == SAVED:
            self._gel_id = created["gel"].id
            self._after(SAVED)

    def _rename_gel(self) -> None:
        gel = self.gel()
        if gel is None:
            return
        name = self.ask_name(gel.name)
        if name is None:
            return
        self._after(apply_change(self, lambda: labbook.rename_gel(
            self._project, gel.id, name, timestamp_utc=_now())))

    def _remove_gel(self) -> None:
        gel = self.gel()
        if gel is None:
            return
        users = labbook.gel_users(self._project, gel.id)
        if users:
            self.show_refusal(f"“{gel.name or gel.id}” is used by: " + "; ".join(users)
                              + ".\n\nRemove those links first.")
            return
        if not self.confirm_remove_gel(gel.name or gel.id):
            return
        if self._after(apply_change(self, lambda: labbook.remove_gel(
                self._project, gel.id, timestamp_utc=_now()))) == SAVED:
            self._gel_id = None
            self.reload()

    def _on_preset_picked(self, _i: int) -> None:
        gel = self.gel()
        if gel is None:
            return
        preset = self.preset_combo.currentData() or None
        if self._after(apply_change(self, lambda: labbook.set_gel_preset(
                self._project, gel.id, preset, timestamp_utc=_now()))) != SAVED:
            self.reload()

    def _on_lanes_edited(self) -> None:
        gel = self.gel()
        if gel is None or self._read_only:
            return
        n = self.lanes_spin.value()
        if n == len(gel.lanes):
            return
        if n < len(gel.lanes):
            lost = labbook.lanes_with_content(gel, n + 1)
            if lost and not self.confirm_trim(lost):
                self.reload()
                return
        if self._after(apply_change(self, lambda: labbook.resize_lanes(
                self._project, gel.id, n, timestamp_utc=_now()))) != SAVED:
            self.reload()

    def _edit_categories(self) -> None:
        gel = self.gel()
        if gel is None:
            return
        result = self.run_categories_dialog(gel)
        if result is None:
            return
        categories, renames = result
        for c in categories:
            _add_suggestion(self._host, c)
        self._after(apply_change(self, lambda: labbook.set_categories(
            self._project, gel.id, categories, renames=renames, timestamp_utc=_now())))

    def _on_lane_field(self, field: str, value) -> None:
        gel = self.gel()
        lane = self.mockup.selected_lanes()[0] if gel is not None else None
        if lane is None:
            return
        if field == "sample":
            _add_suggestion(self._host, value)       # as the Legend tab does
        result = apply_change(self, lambda: labbook.set_lane_field(
            self._project, gel.id, lane, field, value, timestamp_utc=_now()))
        if result == NOT_SAVED:
            self.lane_editor.mark_unsaved(field)
            self._reload_mockup()
        else:
            self._after(result)

    def _on_lane_value(self, category: str, value: str) -> None:
        gel = self.gel()
        lane = self.mockup.selected_lanes()[0] if gel is not None else None
        if lane is None:
            return
        _add_suggestion(self._host, value)
        result = apply_change(self, lambda: labbook.set_lane_value(
            self._project, gel.id, lane, category, value, timestamp_utc=_now()))
        if result == NOT_SAVED:
            self.lane_editor.mark_unsaved(f"cat:{category}")
            self._reload_mockup()
        else:
            self._after(result)

    def fill_down(self, field: str | None = None, category: str | None = None) -> str:
        gel = self.gel()
        lanes = self.mockup.selected_lanes()
        if gel is None or len(lanes) < 2:
            return UNCHANGED
        return self._after(apply_change(self, lambda: labbook.fill_down(
            self._project, gel.id, lanes, field=field, category=category,
            timestamp_utc=_now())))

    def _on_range_dragged(self, key, first: int, last: int) -> None:
        gel = self.gel()
        if gel is None:
            return
        blot_id, channel_index = key
        result = self._after(apply_change(self, lambda: labbook.set_gel_link(
            self._project, blot_id, channel_index, gel.id, first, last,
            timestamp_utc=_now())))
        if result != SAVED:
            self._reload_mockup()

    # ------------------------------------------------------------------
    # Dialogs (separate methods, so tests can answer them)
    # ------------------------------------------------------------------
    def ask_name(self, current: str) -> str | None:
        name, ok = QInputDialog.getText(self, "Rename gel", "Name:", text=current)
        return name if ok else None

    def confirm_remove_gel(self, name: str) -> bool:
        return QMessageBox.question(self, "Remove gel",
                                    f"Remove the loading plan “{name}”?") == QMessageBox.Yes

    def confirm_trim(self, lanes: list[int]) -> bool:
        return QMessageBox.question(
            self, "Fewer lanes",
            f"Lanes {labbook._ranges(lanes)} hold a sample or values that will be removed. "
            "Go on?") == QMessageBox.Yes

    def run_categories_dialog(self, gel):
        dialog = CategoriesDialog(gel, _suggestions(self._host), self)
        return dialog.result_value() if dialog.exec() == QDialog.Accepted else None

    def show_refusal(self, text: str) -> None:
        QMessageBox.information(self, "Lab book", text)


# ---------------------------------------------------------------------------
# The gel box of Blots & channels
# ---------------------------------------------------------------------------

def differences_text(check) -> str:
    """The check's details, one line each: the lane mapping when the counts
    differ, the rows compared, each difference, and the categories not
    compared."""
    lines = []
    if check.status == labbook.LANE_COUNT and check.differences is not None:
        lines.append(f"Compared: the first {min(check.n_legend, check.n_range)} lanes "
                     "(legend lane i ↔ gel lane first + i − 1).")
    rows = labbook.compared_rows_text(check)
    if rows:
        lines.append(rows)
    for d in check.differences:
        lines.append(f"Lane {d.lane} (legend lane {d.legend_lane}), {d.category}: "
                     f"plan “{d.plan}”, legend “{d.legend}”")
    if check.unmatched:
        lines.append("No legend row for: " + ", ".join(check.unmatched) + ".")
    if check.not_compared:
        lines.append("Not one cell per lane in the legend (not compared): "
                     + ", ".join(check.not_compared) + ".")
    return "\n".join(lines) if (check.differences or check.unmatched
                                or check.not_compared) else ""


SCOPE_BLOT, SCOPE_CHANNEL = "blot", "channel"


class GelLinkBox(QWidget):
    """Gel ▾ and Lanes [first]–[last] for one blot or NIR channel. A channel
    without its own link shows its blot's, as inherited; "Set for this
    channel" gives it its own link, a copy of the blot's to edit on its own
    (a channel can have its own crop, so its own lanes), and "Use the blot's
    link" removes that link again, back to inheriting. Emits
    link_requested(target_channel_index_or_None, gel_id_or_None, first, last)
    (first/last 0: the default range) and resolve_requested() for a
    duplicate-link conflict; the tab applies them.

    Under a link, the plan-vs-legend check (labbook.check_plan_vs_legend, as
    of now), "Show differences", and the two fills, which emit
    fill_legend_requested / fill_plan_requested (the tab previews, applies
    and saves)."""
    link_requested = Signal(object, object, int, int)
    resolve_requested = Signal()
    fill_legend_requested = Signal()
    fill_plan_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._row = None
        self._link = None
        self._inherited = False
        self._read_only = False
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 6)
        line = QHBoxLayout()
        line.addWidget(QLabel("Gel"))
        self.gel_combo = QComboBox()
        self.gel_combo.setMinimumWidth(160)
        line.addWidget(self.gel_combo)
        line.addWidget(QLabel("Lanes"))
        self.first_spin = QSpinBox()
        self.last_spin = QSpinBox()
        for spin in (self.first_spin, self.last_spin):
            spin.setRange(1, labbook.MAX_LANES)
            spin.setKeyboardTracking(False)
        line.addWidget(self.first_spin)
        line.addWidget(QLabel("–"))
        line.addWidget(self.last_spin)
        self.scope_combo = QComboBox()
        self.scope_combo.addItem("All channels of this blot", SCOPE_BLOT)
        self.scope_combo.addItem("This channel only", SCOPE_CHANNEL)
        line.addWidget(self.scope_combo)
        line.addStretch(1)
        root.addLayout(line)
        self.inherited_label = QLabel("")
        self.inherited_label.setStyleSheet("color: #4b5563;")
        self.own_btn = QPushButton("Set for this channel")
        self.blot_btn = QPushButton("Use the blot's link")
        inherited = QHBoxLayout()
        inherited.addWidget(self.inherited_label)
        inherited.addWidget(self.own_btn)
        inherited.addWidget(self.blot_btn)
        inherited.addStretch(1)
        root.addLayout(inherited)
        self.range_error = QLabel("")
        self.range_error.setStyleSheet("color: #991b1b;")
        root.addWidget(self.range_error)
        self.warning = QLabel("")
        self.warning.setWordWrap(True)
        self.warning.setStyleSheet(_WARNING_STYLE)
        root.addWidget(self.warning)
        check = QHBoxLayout()
        self.check_label = QLabel("")
        self.check_label.setWordWrap(True)
        check.addWidget(self.check_label, 1)
        self.diff_btn = QPushButton("Show differences")
        self.diff_btn.setCheckable(True)
        check.addWidget(self.diff_btn)
        root.addLayout(check)
        self.diff_view = QLabel("")
        self.diff_view.setWordWrap(True)
        self.diff_view.setStyleSheet("color: #374151; background: #f3f4f6; padding: 4px;")
        self.diff_view.setTextInteractionFlags(Qt.TextSelectableByMouse)
        root.addWidget(self.diff_view)
        fills = QHBoxLayout()
        self.fill_legend_btn = QPushButton("Fill legend from loading plan…")
        self.fill_plan_btn = QPushButton("Fill loading plan from legend…")
        fills.addWidget(self.fill_legend_btn)
        fills.addWidget(self.fill_plan_btn)
        fills.addStretch(1)
        root.addLayout(fills)
        self._check = None
        self.conflict_label = QLabel("")
        self.conflict_label.setWordWrap(True)
        self.conflict_label.setStyleSheet(
            "border: 2px solid #dc2626; background: #fef2f2; padding: 6px;")
        root.addWidget(self.conflict_label)
        self.resolve_btn = QPushButton("Remove a gel link…")
        root.addWidget(self.resolve_btn, 0, Qt.AlignLeft)
        self.gel_combo.activated.connect(self._on_gel_picked)
        for spin in (self.first_spin, self.last_spin):
            spin.editingFinished.connect(self._on_range_edited)
        self.own_btn.clicked.connect(self._make_own)
        self.blot_btn.clicked.connect(self._use_blot_link)
        self.resolve_btn.clicked.connect(self.resolve_requested)
        self.diff_btn.toggled.connect(lambda _c: self._show_check())
        self.fill_legend_btn.clicked.connect(self.fill_legend_requested)
        self.fill_plan_btn.clicked.connect(self.fill_plan_requested)
        self.show_row(None, None)

    # ------------------------------------------------------------------
    def show_row(self, project, row, read_only: bool = False) -> None:
        self._row = row
        self._read_only = read_only
        self._link, self._inherited = None, False
        self.range_error.setText("")
        for spin in (self.first_spin, self.last_spin):
            spin.setStyleSheet("")
        lab_book = project.lab_book if project is not None else None
        self.gel_combo.blockSignals(True)
        self.gel_combo.clear()
        self.gel_combo.addItem(NO_GEL, "")
        for g in (lab_book.gels if lab_book is not None else []):
            self.gel_combo.addItem(g.name or g.id, g.id)
        self.gel_combo.blockSignals(False)
        conflict = []
        if row is not None and project is not None:
            conflict = labbook.find_gel_links(lab_book, row["blot_id"], row["channel_index"])
        nir = row is not None and row["channel_index"] is not None
        self.conflict_label.setVisible(len(conflict) > 1)
        self.resolve_btn.setVisible(len(conflict) > 1)
        self.resolve_btn.setEnabled(not read_only)
        if len(conflict) > 1:
            self.conflict_label.setText(
                f"{len(conflict)} gel links for this {'channel' if nir else 'blot'}:\n"
                + "\n".join(f"record {i}: {labbook.gel_link_summary(lab_book, link)}"
                            for i, link in enumerate(conflict, start=1))
                + "\n\nEdits are refused until you remove all but one. Nothing is repaired "
                "automatically.")
            for w in (self.gel_combo, self.first_spin, self.last_spin, self.scope_combo,
                      self.own_btn):
                w.setEnabled(False)
            self.inherited_label.setVisible(False)
            self.own_btn.setVisible(False)
            self.blot_btn.setVisible(False)
            self.scope_combo.setVisible(nir)
            self.warning.setVisible(False)
            self._check = None
            self._show_check()
            return
        if row is not None and project is not None and not row.get("missing"):
            try:
                self._link, self._inherited = labbook.effective_gel_link(
                    project, row["blot_id"], row["channel_index"])
            except labbook.DuplicateKeyError:          # the blot's own link is duplicated
                self._link, self._inherited = None, False
        link = self._link
        gel = labbook.find_gel(lab_book, link.gel_id) if link is not None else None
        if link is not None:
            idx = self.gel_combo.findData(link.gel_id)
            if idx < 0:
                self.gel_combo.addItem(f"missing ({link.gel_id})", link.gel_id)
                idx = self.gel_combo.count() - 1
            self.gel_combo.setCurrentIndex(idx)
        else:
            self.gel_combo.setCurrentIndex(0)
        n_lanes = len(gel.lanes) if gel is not None else labbook.MAX_LANES
        for spin, value in ((self.first_spin, link.first_lane if link else 1),
                            (self.last_spin, link.last_lane if link else 1)):
            spin.blockSignals(True)
            spin.setRange(1, max(n_lanes, value))
            spin.setValue(value)
            spin.blockSignals(False)
        self.scope_combo.setVisible(nir)
        self.scope_combo.setCurrentIndex(
            self.scope_combo.findData(SCOPE_CHANNEL if nir and link is not None
                                      and not self._inherited else SCOPE_BLOT))
        self.inherited_label.setVisible(self._inherited)
        self.own_btn.setVisible(self._inherited)
        blot_link = None
        if nir and link is not None and not self._inherited:
            try:
                blot_link = labbook.find_gel_link(lab_book, row["blot_id"], None)
            except labbook.DuplicateKeyError:
                blot_link = None
        self.blot_btn.setVisible(blot_link is not None)
        if blot_link is not None:
            self.blot_btn.setToolTip(
                "Remove this channel's own link; it then uses the blot's: "
                + labbook.gel_link_summary(lab_book, blot_link))
        if self._inherited:
            self.inherited_label.setText(
                f"Inherited from the blot: {labbook.gel_link_summary(lab_book, link)} "
                "(changes here apply to all its channels)")
        warnings = []
        if link is not None and project is not None:
            count = labbook.lane_count_warning(project, link)
            if count:
                warnings.append(count)
            if gel is not None:
                warnings += labbook.marker_set_warnings(project, gel, blot_id=row["blot_id"])
        self.warning.setText("\n".join(warnings))
        self.warning.setVisible(bool(warnings))
        editable = row is not None and project is not None and not read_only \
            and not row.get("missing")
        self.gel_combo.setEnabled(editable)
        self.scope_combo.setEnabled(editable and link is None)
        for spin in (self.first_spin, self.last_spin):
            spin.setEnabled(editable and link is not None and gel is not None)
        self.own_btn.setEnabled(editable)
        self.blot_btn.setEnabled(editable)
        self._check = (labbook.check_plan_vs_legend(project, link)
                       if link is not None and project is not None else None)
        for btn in (self.fill_legend_btn, self.fill_plan_btn):
            btn.setEnabled(editable and gel is not None)
        self._show_check()

    def check(self):
        """The plan-vs-legend check shown (None: no link)."""
        return self._check

    def _show_check(self) -> None:
        check = self._check
        has = check is not None
        self.check_label.setVisible(has)
        for btn in (self.fill_legend_btn, self.fill_plan_btn):
            btn.setVisible(has)
        details = differences_text(check) if has else ""
        self.diff_btn.setVisible(bool(details))
        self.diff_btn.setText("Hide differences" if self.diff_btn.isChecked()
                              else "Show differences")
        self.diff_view.setText(details)
        self.diff_view.setVisible(bool(details) and self.diff_btn.isChecked())
        if not has:
            return
        rows = labbook.compared_rows_text(check)
        self.check_label.setText(labbook.check_summary(check) + (f"\n{rows}" if rows else ""))
        amber = check.status in (labbook.DIFFERS, labbook.LANE_COUNT)
        self.check_label.setStyleSheet(_WARNING_STYLE if amber else "color: #4b5563;")

    def link(self):
        """(the effective link, inherited)."""
        return self._link, self._inherited

    # ------------------------------------------------------------------
    def _target(self, *, own: bool = False):
        """The channel_index the change applies to: the link shown (own or
        the blot's), else the scope picked (NIR), else the blot."""
        row = self._row
        if row["channel_index"] is None:
            return None
        if own:
            return row["channel_index"]
        if self._link is not None:
            return self._link.channel_index
        return row["channel_index"] if self.scope_combo.currentData() == SCOPE_CHANNEL else None

    def _on_gel_picked(self, _i: int) -> None:
        if self._row is None:
            return
        gel_id = self.gel_combo.currentData() or None
        if self._link is not None and gel_id == self._link.gel_id:
            return
        self.link_requested.emit(self._target(), gel_id, 0, 0)

    def _on_range_edited(self) -> None:
        if self._row is None or self._link is None or self._read_only:
            return
        first, last = self.first_spin.value(), self.last_spin.value()
        if (first, last) == (self._link.first_lane, self._link.last_lane):
            return
        if first > last:
            self.range_error.setText(f"Lanes {first}–{last}: the first lane is after the last.")
            for spin in (self.first_spin, self.last_spin):
                spin.setStyleSheet(_INVALID_STYLE)
            return
        self.link_requested.emit(self._target(), self._link.gel_id, first, last)

    def _make_own(self) -> None:
        """An inherited link becomes this channel's own (same gel and range)."""
        if self._row is None or self._link is None:
            return
        self.link_requested.emit(self._target(own=True), self._link.gel_id,
                                 self._link.first_lane, self._link.last_lane)

    def _use_blot_link(self) -> None:
        """Remove this channel's own link: it inherits the blot's again."""
        if self._row is None or self._row["channel_index"] is None or self._inherited:
            return
        self.link_requested.emit(self._row["channel_index"], None, 0, 0)

    def mark_unsaved(self) -> None:
        for w in (self.gel_combo, self.first_spin, self.last_spin):
            w.setStyleSheet(_UNSAVED_STYLE)
            w.setToolTip(UNSAVED_TIP)
