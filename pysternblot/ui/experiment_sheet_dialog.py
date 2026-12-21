# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, version 3 of the License.

"""Export Experiment Sheet…: the PDF's path and whether to include the
notes (off by default, decision 3)."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
)

from ..lab_book_exports import NOTES_NEVER_IN_JOURNALS

INCLUDE_NOTES = "Include notes"
NOTES_HINT = ("With their version, dates (local time) and author as typed (not verified). "
              + NOTES_NEVER_IN_JOURNALS)


class ExperimentSheetDialog(QDialog):
    def __init__(self, parent=None, default_path: str = ""):
        super().__init__(parent)
        self.setWindowTitle("Export Experiment Sheet")
        self.path_edit = QLineEdit(default_path)
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse)
        row = QHBoxLayout()
        row.addWidget(self.path_edit, 1)
        row.addWidget(browse)

        self.notes_check = QCheckBox(INCLUDE_NOTES)
        self.notes_check.setChecked(False)
        hint = QLabel(NOTES_HINT)
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #4b5563; font-size: 11px;")

        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Ok).setText("Export")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.path_edit.textChanged.connect(self._update_ok)

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("PDF file:"))
        layout.addLayout(row)
        layout.addWidget(self.notes_check)
        layout.addWidget(hint)
        layout.addWidget(self.buttons)
        self.resize(520, 0)
        self._update_ok()

    def _update_ok(self) -> None:
        self.buttons.button(QDialogButtonBox.Ok).setEnabled(bool(self.path().strip()))

    def _browse(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Experiment sheet", self.path(), "PDF (*.pdf)")
        if path:
            self.path_edit.setText(path)

    def path(self) -> str:
        text = self.path_edit.text().strip()
        if text and not text.lower().endswith(".pdf"):
            text += ".pdf"
        return text

    def include_notes(self) -> bool:
        return self.notes_check.isChecked()
