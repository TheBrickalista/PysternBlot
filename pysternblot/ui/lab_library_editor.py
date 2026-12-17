# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, version 3 of the License.

"""Preferences → Lab book library: antibodies and method presets kept for
every project (presets/lab_library.json). Projects copy an entry when they
use it; editing the library never changes a project.

Edits are kept in the form until Save, as in the protein ladder editor.
Unlike that editor, unsaved edits are never dropped silently: switching
entry or library, New, Duplicate, Delete, leaving Preferences and closing
the window ask Save / Discard / Cancel first (confirm_leave).

Every write re-reads the file and changes only the entry concerned, so a
"Save to library" from the Lab book tab in the meantime is kept. A library
file that does not load is shown as an error and is not edited (or
overwritten) here.

The frame also holds the note author (ui/lab_book_prefs.py, QSettings per
machine user), saved as soon as it is edited and outside the Save /
Discard / Cancel tracking: it is not library data."""

from __future__ import annotations

import uuid

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
)

from ..labbook import ANTIBODY, METHOD, parse_rrid
from ..models import AntibodyRecord, MethodPreset
from . import lab_book_prefs
from .lab_book_forms import RecordForm

_KIND_LABELS = ((ANTIBODY, "Antibodies"), (METHOD, "Method presets"))
_MODELS = {ANTIBODY: (AntibodyRecord, "ab_", "antibodies"),
           METHOD: (MethodPreset, "meth_", "methods")}


class LabLibraryEditor(QFrame):
    library_changed = Signal()
    author_changed = Signal()

    def __init__(self, workspace, parent=None):
        super().__init__(parent)
        self.workspace = workspace
        self.setFrameShape(QFrame.StyledPanel)
        self.setObjectName("labLibraryFrame")
        self.setStyleSheet("""
            QFrame#labLibraryFrame {
                background: #f7f7f7;
                border: 1px solid #d2d2d2;
                border-radius: 8px;
            }
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)
        title = QLabel("Lab book library")
        title.setStyleSheet("font-size: 14px; font-weight: 600;")
        layout.addWidget(title)
        hint = QLabel("Antibodies and method presets for every project. A project copies "
                      "an entry when you use it; editing the library never changes a project.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #6b7280; font-size: 10px;")
        layout.addWidget(hint)

        top = QHBoxLayout()
        self.kind_combo = QComboBox()
        for kind, label in _KIND_LABELS:
            self.kind_combo.addItem(label, kind)
        self.entry_combo = QComboBox()
        self.entry_combo.setMinimumWidth(200)
        self.new_btn = QPushButton("New")
        self.duplicate_btn = QPushButton("Duplicate")
        self.delete_btn = QPushButton("Delete")
        self.save_btn = QPushButton("Save")
        for w in (self.kind_combo, self.entry_combo, self.new_btn, self.duplicate_btn,
                  self.delete_btn, self.save_btn):
            top.addWidget(w)
        top.addStretch(1)
        layout.addLayout(top)

        self.error_label = QLabel("")
        self.error_label.setWordWrap(True)
        self.error_label.setStyleSheet("color: #991b1b; background: #fee2e2; padding: 6px;")
        self.error_label.setVisible(False)
        layout.addWidget(self.error_label)

        self.forms = {ANTIBODY: RecordForm(ANTIBODY), METHOD: RecordForm(METHOD)}
        self.stack = QStackedWidget()
        for form in self.forms.values():
            self.stack.addWidget(form)
        layout.addWidget(self.stack)

        author_row = QHBoxLayout()
        author_row.addWidget(QLabel("Note author"))
        self.author_edit = QLineEdit(lab_book_prefs.note_author() or "")
        self.author_edit.setPlaceholderText("Name or initials")
        self.author_edit.setMaximumWidth(220)
        author_row.addWidget(self.author_edit)
        author_row.addStretch(1)
        layout.addLayout(author_row)
        self.author_help = QLabel(lab_book_prefs.AUTHOR_HELP)
        self.author_help.setWordWrap(True)
        self.author_help.setStyleSheet("color: #6b7280; font-size: 10px;")
        layout.addWidget(self.author_help)
        self.author_edit.editingFinished.connect(self._on_author_edited)

        self._kind = ANTIBODY
        self._entry_id: str | None = None
        self._error: str | None = None
        self.kind_combo.activated.connect(self._on_kind_picked)
        self.entry_combo.activated.connect(self._on_entry_picked)
        self.new_btn.clicked.connect(self.new_entry)
        self.duplicate_btn.clicked.connect(self.duplicate_entry)
        self.delete_btn.clicked.connect(self.delete_entry)
        self.save_btn.clicked.connect(self.save)
        self.reload()

    # ------------------------------------------------------------------
    @property
    def form(self) -> RecordForm:
        return self.forms[self._kind]

    def _read(self):
        library, self._error = self.workspace.read_lab_library()
        return library

    def _entries(self, library, kind=None):
        return getattr(library, _MODELS[kind or self._kind][2])

    def reload(self, select: str | None = None) -> None:
        """Show the library from disk (drops form edits: callers ask first)."""
        library = self._read()
        self.error_label.setText(
            (self._error or "") + "\n\nFix or remove the file; it is not changed here.")
        self.error_label.setVisible(self._error is not None)
        for w in (self.kind_combo, self.entry_combo, self.new_btn, self.duplicate_btn,
                  self.delete_btn, self.save_btn, self.stack):
            w.setEnabled(self._error is None)
        self.kind_combo.setCurrentIndex(self.kind_combo.findData(self._kind))
        self.stack.setCurrentWidget(self.form)
        entries = self._entries(library)
        self.entry_combo.blockSignals(True)
        self.entry_combo.clear()
        for e in entries:
            self.entry_combo.addItem(e.name or e.id, e.id)
        self.entry_combo.blockSignals(False)
        wanted = select if select is not None else self._entry_id
        idx = self.entry_combo.findData(wanted) if wanted else -1
        if idx < 0 and entries:
            idx = 0
        self.entry_combo.setCurrentIndex(idx)
        self._entry_id = self.entry_combo.itemData(idx) if idx >= 0 else None
        entry = next((e for e in entries if e.id == self._entry_id), None)
        self.form.set_record(entry)
        has = entry is not None and self._error is None
        self.duplicate_btn.setEnabled(has)
        self.delete_btn.setEnabled(has)
        self.save_btn.setEnabled(has)

    def has_unsaved_changes(self) -> bool:
        return self._entry_id is not None and self._error is None and self.form.is_modified()

    def confirm_leave(self) -> bool:
        """Before anything that would drop the form's edits: True to go on
        (saved or discarded), False to stay."""
        if not self.has_unsaved_changes():
            return True
        answer = self.ask_unsaved(self.entry_combo.currentText())
        if answer == "save":
            return self.save()
        if answer == "discard":
            self.reload()
            return True
        return False

    def ask_unsaved(self, name: str) -> str:
        """"save", "discard" or "cancel"."""
        answer = QMessageBox.question(
            self, "Unsaved library entry",
            f"The library entry “{name}” has changes that are not saved.",
            QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Save,
        )
        return {QMessageBox.Save: "save", QMessageBox.Discard: "discard"}.get(answer, "cancel")

    def _on_author_edited(self) -> None:
        """Saved at once (per machine user); blank means not set."""
        text = self.author_edit.text().strip()
        if text == (lab_book_prefs.note_author() or ""):
            self.author_edit.setText(text)
            return
        lab_book_prefs.set_note_author(text)
        self.author_edit.setText(text)
        self.author_changed.emit()

    # ------------------------------------------------------------------
    def _on_kind_picked(self, _i: int) -> None:
        kind = self.kind_combo.currentData()
        if kind == self._kind:
            return
        if not self.confirm_leave():
            self.kind_combo.setCurrentIndex(self.kind_combo.findData(self._kind))
            return
        self._kind = kind
        self._entry_id = None
        self.reload()

    def _on_entry_picked(self, _i: int) -> None:
        entry_id = self.entry_combo.currentData()
        if entry_id == self._entry_id:
            return
        if not self.confirm_leave():
            self.entry_combo.setCurrentIndex(self.entry_combo.findData(self._entry_id))
            return
        self.reload(select=entry_id)

    def _write(self, change) -> bool:
        """Re-read the file, apply change(entries) and save it."""
        library = self._read()
        if self._error is not None:
            self.reload()
            return False
        change(self._entries(library))
        self.workspace.save_lab_library(library)
        self.library_changed.emit()
        return True

    def save(self) -> bool:
        if self._entry_id is None or self._error is not None:
            return False
        model = _MODELS[self._kind][0]
        values = self.form.values()
        if self._kind == ANTIBODY:
            values["rrid"] = parse_rrid(values.get("rrid"))[0]
        for key, value in list(values.items()):
            if isinstance(value, str) and key != "text":
                values[key] = value.strip()
        try:
            entry = model.model_validate({**values, "id": self._entry_id})
        except ValueError as e:
            QMessageBox.warning(self, "Lab book library", str(e))
            return False

        def change(entries):
            for i, e in enumerate(entries):
                if e.id == entry.id:
                    entries[i] = entry
                    return
            entries.append(entry)
        if not self._write(change):
            return False
        self.reload(select=entry.id)
        return True

    def _new_id(self) -> str:
        return _MODELS[self._kind][1] + uuid.uuid4().hex[:10]

    def new_entry(self) -> None:
        if not self.confirm_leave():
            return
        name, ok = QInputDialog.getText(self, "New library entry", "Name:")
        if not ok or not name.strip():
            return
        entry = _MODELS[self._kind][0](id=self._new_id(), name=name.strip())
        if self._write(lambda entries: entries.append(entry)):
            self.reload(select=entry.id)

    def duplicate_entry(self) -> None:
        if self._entry_id is None or not self.confirm_leave():
            return
        source = next((e for e in self._entries(self._read()) if e.id == self._entry_id), None)
        if source is None:
            return
        copy = source.model_copy(deep=True, update={"id": self._new_id(),
                                                    "name": f"{source.name} copy"})
        if self._write(lambda entries: entries.append(copy)):
            self.reload(select=copy.id)

    def delete_entry(self) -> None:
        if self._entry_id is None or not self.confirm_leave():
            return
        name = self.entry_combo.currentText()
        if QMessageBox.question(
                self, "Delete library entry",
                f"Delete “{name}” from the library? Projects keep their own copies.",
        ) != QMessageBox.Yes:
            return
        entry_id = self._entry_id

        def change(entries):
            entries[:] = [e for e in entries if e.id != entry_id]
        if self._write(change):
            self._entry_id = None
            self.reload()
