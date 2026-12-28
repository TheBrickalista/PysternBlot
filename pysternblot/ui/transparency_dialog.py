# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, version 3 of the License.

"""The Blot transparency export dialog: figure reference (pre-filled,
editable), output folder, and whether to also export the source files.

With a journal profile (the "Original data for journals" export), the same
dialog says what is written for that journal, asks for the final file name
when the journal's name needs a figure number that the figure reference
does not give, and ticks (and locks) the source files when the journal
needs the raw originals. Without a profile it is unchanged.

When a figure row has a gel link (lane_labels=True), a "Lane labels on the
pages" choice (loading_order.CHOICES; the figure legend by default, each
time), with a hint for PLOS that the X-marks option matches its practice.
Without one the dialog is as in 1.5.0 and the figure legend is used."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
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

from ..journal_source_data import (
    Profile,
    final_name,
    needs_figure_number,
    panel_folder_name,
)
from ..loading_order import CHOICE_LABELS, CHOICES, FIGURE_LEGEND, PLOS_HINT

FINAL_NAME_HINT = ("Could not read a figure number from the figure reference: "
                   "type the final file name.")
PANEL_FOLDER_HINT = ("Could not read a panel from the figure reference: "
                     "type the panel folder name.")


APPENDIX_TEXT = ("Include documentation appendix (lab-book attachments linked to the "
                 "figure's rows; not part of the figure's data)")
APPENDIX_TIP = ("After the row pages: each attachment's name, kind and SHA-256, and its "
                "image decoded from the stored file. PDF attachments are listed, not "
                "reproduced.")

class BlotTransparencyDialog(QDialog):

    def __init__(self, parent=None, figure_reference: str = "", folder: str = "",
                 profile: Profile | None = None, *, lane_labels: bool = False,
                 appendix: bool = False):
        super().__init__(parent)
        self.profile = profile
        self.lane_labels_combo: QComboBox | None = None
        self.plos_hint: QLabel | None = None
        # Offered only when lab-book attachments are linked to the figure's
        # rows; off by default, also for journals.
        self.appendix_cb: QCheckBox | None = None
        self.final_name_edit: QLineEdit | None = None
        self.final_name_hint: QLabel | None = None
        self._final_name_typed = False
        # A journal that wants one subfolder per panel (EMBO Press): the
        # panel's folder, inside the figure folder (the final name).
        self.panel_folder_edit: QLineEdit | None = None
        self.panel_folder_hint: QLabel | None = None
        self._panel_folder_typed = False
        if profile is None:
            self.setWindowTitle("Export Blot Transparency")
            intro = QLabel(
                "Writes a PDF with the full, uncropped membrane of every blot and channel in "
                "the figure, with molecular-weight markers and the region shown in the figure "
                "(Journal of Cell Science “Blot transparency”), and the integrity "
                "report it cites (JSON and HTML).")
        else:
            self.setWindowTitle(f"Original data for {profile.name}")
            if profile.delivery == "figure_zip_panels":
                intro = QLabel(
                    "Writes the Blot transparency PDF and its integrity report, and this "
                    "panel's folder inside the figure folder: the source files, one annotated "
                    "PDF and one annotated TIFF per figure row (each blot and NIR channel shown "
                    "in the figure), and a README; plus a text file on how to assemble them "
                    f"for {profile.name}.")
            else:
                intro = QLabel(
                    "Writes the Blot transparency PDF and its integrity report, one PDF and one "
                    "SVG page per figure row (each blot and NIR channel shown in the figure), "
                    f"and a text file on how to assemble them for {profile.name}.")
        intro.setWordWrap(True)

        self.figure_reference_edit = QLineEdit(figure_reference)
        self.figure_reference_edit.setPlaceholderText("e.g. Fig. 2B")

        self.folder_edit = QLineEdit(folder)
        choose = QPushButton("Choose…")
        choose.clicked.connect(self._choose_folder)
        folder_row = QHBoxLayout()
        folder_row.addWidget(self.folder_edit, 1)
        folder_row.addWidget(choose)

        sources_text = "Also export the source files of the included blots (byte-exact copies)"
        required = profile is not None and profile.requires_sources
        if required:
            sources_text += f" — required by {profile.name}"
        self.sources_cb = QCheckBox(sources_text)
        if required:
            self.sources_cb.setChecked(True)
            self.sources_cb.setEnabled(False)

        form = QFormLayout()
        form.addRow("Figure reference", self.figure_reference_edit)
        if profile is not None and needs_figure_number(profile):
            self.final_name_edit = QLineEdit()
            example = final_name(profile, "Fig. 2")
            if example:
                self.final_name_edit.setPlaceholderText(f"e.g. {example}")
            self.final_name_edit.textEdited.connect(self._on_final_name_typed)
            self.final_name_edit.textChanged.connect(self._update_ok)
            self.final_name_hint = QLabel(FINAL_NAME_HINT)
            self.final_name_hint.setWordWrap(True)
            self.final_name_hint.setStyleSheet("color: #92400e;")
            form.addRow("Final file name", self.final_name_edit)
            form.addRow("", self.final_name_hint)
            if profile.delivery == "figure_zip_panels":
                self.panel_folder_edit = QLineEdit()
                example = panel_folder_name(profile, "Fig. 2B")
                if example:
                    self.panel_folder_edit.setPlaceholderText(f"e.g. {example}")
                self.panel_folder_edit.textEdited.connect(self._on_panel_folder_typed)
                self.panel_folder_edit.textChanged.connect(self._update_ok)
                self.panel_folder_hint = QLabel(PANEL_FOLDER_HINT)
                self.panel_folder_hint.setWordWrap(True)
                self.panel_folder_hint.setStyleSheet("color: #92400e;")
                form.addRow("Panel folder", self.panel_folder_edit)
                form.addRow("", self.panel_folder_hint)
            self.figure_reference_edit.textChanged.connect(self._follow_figure_reference)
        form.addRow("Folder", folder_row)
        if lane_labels:
            self.lane_labels_combo = QComboBox()
            for choice in CHOICES:
                self.lane_labels_combo.addItem(CHOICE_LABELS[choice], choice)
            self.lane_labels_combo.setCurrentIndex(CHOICES.index(FIGURE_LEGEND))
            self.lane_labels_combo.setToolTip(
                "Gel lanes outside the crop are not on the image: the loading order is "
                "printed as text under it, for the rows linked to a gel in the Lab book.")
            form.addRow("Lane labels on the pages", self.lane_labels_combo)
            if profile is not None and profile.id == "plos":
                self.plos_hint = QLabel(PLOS_HINT)
                self.plos_hint.setWordWrap(True)
                self.plos_hint.setStyleSheet("color: #4b5563;")
                form.addRow("", self.plos_hint)

        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Ok).setText("Export")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.folder_edit.textChanged.connect(self._update_ok)
        if self.final_name_edit is not None:
            self._follow_figure_reference()
        self._update_ok()

        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addLayout(form)
        layout.addWidget(self.sources_cb)
        if appendix:
            self.appendix_cb = QCheckBox(APPENDIX_TEXT)
            self.appendix_cb.setChecked(False)
            self.appendix_cb.setToolTip(APPENDIX_TIP)
            layout.addWidget(self.appendix_cb)
        layout.addWidget(self.buttons)
        self.resize(520, self.sizeHint().height())

    def _choose_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, "Choose folder for the Blot Transparency export", self.folder_edit.text())
        if folder:
            self.folder_edit.setText(folder)

    def _on_final_name_typed(self, _text: str) -> None:
        # Typed by the user: no longer follows the figure reference.
        self._final_name_typed = True

    def _on_panel_folder_typed(self, _text: str) -> None:
        self._panel_folder_typed = True

    def _follow_figure_reference(self) -> None:
        """The final name (and the panel folder) follow the figure reference
        until the user types one (empty when the reference gives none)."""
        ref = self.figure_reference_edit.text()
        if not self._final_name_typed:
            self.final_name_edit.setText(final_name(self.profile, ref) or "")
        if self.panel_folder_edit is not None and not self._panel_folder_typed:
            self.panel_folder_edit.setText(panel_folder_name(self.profile, ref) or "")
        self._update_ok()

    def _update_ok(self) -> None:
        ok = bool(self.folder_edit.text().strip())
        if self.final_name_edit is not None:
            filled = bool(self.final_name_edit.text().strip())
            ok = ok and filled
            # Export needs the name: say how to get one while it is empty.
            self.final_name_hint.setVisible(not filled)
        if self.panel_folder_edit is not None:
            filled = bool(self.panel_folder_edit.text().strip())
            ok = ok and filled
            self.panel_folder_hint.setVisible(not filled)
        self.buttons.button(QDialogButtonBox.Ok).setEnabled(ok)

    def values(self) -> tuple[str, str, bool]:
        """(figure reference text, folder, include source files)."""
        return (self.figure_reference_edit.text(), self.folder_edit.text().strip(),
                self.sources_cb.isChecked())

    def documentation_appendix(self) -> bool:
        """Whether to add the documentation appendix (False when it is not
        offered)."""
        return self.appendix_cb is not None and self.appendix_cb.isChecked()

    def loading_order(self) -> str:
        """The lane-label choice (loading_order.CHOICES); the figure legend
        when the choice is not offered."""
        if self.lane_labels_combo is None:
            return FIGURE_LEGEND
        return self.lane_labels_combo.currentData()

    def final_name(self) -> str | None:
        """The journal's name for the assembled file: typed or derived here,
        else the profile's fixed name, else None (the journal sets none)."""
        if self.profile is None:
            return None
        if self.final_name_edit is not None:
            return self.final_name_edit.text().strip() or None
        return final_name(self.profile, self.figure_reference_edit.text())

    def panel_folder(self) -> str | None:
        """The panel's folder (one subfolder per panel), else None."""
        if self.panel_folder_edit is None:
            return None
        return self.panel_folder_edit.text().strip() or None
