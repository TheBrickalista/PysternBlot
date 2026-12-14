# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, version 3 of the License.

"""The Blot transparency export dialog: figure reference (pre-filled,
editable), output folder, and whether to also export the source files."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
)


class BlotTransparencyDialog(QDialog):

    def __init__(self, parent=None, figure_reference: str = "", folder: str = ""):
        super().__init__(parent)
        self.setWindowTitle("Export Blot Transparency")

        intro = QLabel(
            "Writes a PDF with the full, uncropped membrane of every blot and channel in "
            "the figure, with molecular-weight markers and the region shown in the figure "
            "(Journal of Cell Science “Blot transparency”), and the integrity "
            "report it cites (JSON and HTML).")
        intro.setWordWrap(True)

        self.figure_reference_edit = QLineEdit(figure_reference)
        self.figure_reference_edit.setPlaceholderText("e.g. Fig. 2B")

        self.folder_edit = QLineEdit(folder)
        choose = QPushButton("Choose…")
        choose.clicked.connect(self._choose_folder)
        folder_row = QHBoxLayout()
        folder_row.addWidget(self.folder_edit, 1)
        folder_row.addWidget(choose)

        self.sources_cb = QCheckBox(
            "Also export the source files of the included blots (byte-exact copies)")

        form = QFormLayout()
        form.addRow("Figure reference", self.figure_reference_edit)
        form.addRow("Folder", folder_row)

        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Ok).setText("Export")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.folder_edit.textChanged.connect(self._update_ok)
        self._update_ok()

        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addLayout(form)
        layout.addWidget(self.sources_cb)
        layout.addWidget(self.buttons)
        self.resize(520, self.sizeHint().height())

    def _choose_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, "Choose folder for the Blot Transparency export", self.folder_edit.text())
        if folder:
            self.folder_edit.setText(folder)

    def _update_ok(self) -> None:
        self.buttons.button(QDialogButtonBox.Ok).setEnabled(bool(self.folder_edit.text().strip()))

    def values(self) -> tuple[str, str, bool]:
        """(figure reference text, folder, include source files)."""
        return (self.figure_reference_edit.text(), self.folder_edit.text().strip(),
                self.sources_cb.isChecked())
