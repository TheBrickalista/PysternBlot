# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, version 3 of the License.

"""The Export dialog: every figure and original-image export, organised by
what the export is for (purpose) rather than by format.

The dialog only chooses. Clicking an entry records the name of the
MainWindow method that runs it (chosen_method) and closes the dialog; the
window then calls that method, exactly as the export buttons did: its file
dialog, refusals, logging, save and messages are the method's own.

The last purpose selected is remembered per context (the tab the dialog
was opened from) in QSettings; a failing QSettings only means the
context's default purpose is used.
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

FIGURE = "figure"
ORIGINAL_IMAGE = "original_image"

SETTINGS_KEY = "export_dialog/last_purpose/{context}"


@dataclass(frozen=True)
class Entry:
    method: str     # the MainWindow method the entry runs
    button: str
    purpose: str    # what it is for
    result: str     # what you get


@dataclass(frozen=True)
class Purpose:
    id: str
    label: str
    intro: str
    entries: tuple[str, ...]


ENTRIES: dict[str, Entry] = {
    "pdf": Entry(
        "export_final_pdf", "Export PDF…",
        "The figure as vector graphics with editable text, for submission or editing.",
        "One PDF: vector shapes, text kept as text, and the figure's images as displayed "
        "(8-bit), without compression loss, at their own pixel size. With a canvas, the "
        "page is exactly the panel's size."),
    "eps": Entry(
        "export_final_eps", "Export EPS…",
        "For journals that require EPS.",
        "One EPS: the same page and the same 8-bit images as the PDF, with text converted "
        "to outlines, so no fonts are needed and the text can no longer be edited."),
    "png": Entry(
        "export_final_png", "Export PNG…",
        "A raster image of the figure, e.g. for slides, posters or preprints.",
        "One PNG. With a canvas: the page at the preset's resolution (300 dpi for a custom "
        "size). Without a canvas: twice the on-screen size, with a white margin."),
    "svg": Entry(
        "export_final_svg", "Export SVG…",
        "The figure for a vector app, with editable text.",
        "One SVG with vector shapes and editable text."),
    "transparency": Entry(
        "export_blot_transparency", "Export Blot Transparency…",
        "The full, uncropped membranes behind the figure, for journals that ask to see "
        "them (e.g. Journal of Cell Science's “Blot transparency”; check the "
        "journal's author guidelines).",
        "A PDF with a cover page and one page per blot or NIR channel shown in the figure "
        "(uncropped, with molecular-weight markers), plus the integrity report it cites "
        "(HTML and JSON) and, if you choose, the original source files, in a folder you "
        "choose."),
    "all_sources": Entry(
        "export_all_source_assets", "Export All Source Files…",
        "The original image files, unchanged, for journals or reviewers who ask for raw "
        "data.",
        "Every blot's imported file (each NIR channel's), copied byte for byte into a "
        "folder you choose, each checked by its SHA-256."),
    "integrity": Entry(
        "export_integrity_report", "Export Integrity Report…",
        "A summary of how the figure was made, to share with an editor or reviewer.",
        "An HTML report and a JSON file with the same data, in a folder you choose: the "
        "SHA-256 of each source, crops, display levels, bit-depth and lossy-source flags."),
    "detailed": Entry(
        "export_detailed_integrity_report", "Export Detailed Report…",
        "The full record for an audit.",
        "Everything in the integrity report plus every logged operation in detail, as "
        "HTML and JSON, in a folder you choose."),
    "context_tiff": Entry(
        "export_current_original_tiff", "Export Annotated Context TIFF…",
        "Show where the crop sits on the whole image, e.g. for a reviewer.",
        "One TIFF of the current blot's image with the current display settings, the crop "
        "rectangle and the MW markers drawn in. It is not the original data: for that, "
        "use Export Source File."),
    "all_context_tiffs": Entry(
        "export_all_original_tiffs", "Export All Annotated Context…",
        "The same, for every blot in the project at once.",
        "One TIFF per blot, in a folder you choose."),
    "zone_legend": Entry(
        "export_legend_zone_png", "Export Zone + Legend…",
        "A region of the original image with the panel legend drawn above it.",
        "One PNG at 2× scale, with MW markers on the side chosen on the Original Image "
        "tab. It needs the Legend export zone turned on there."),
    "source": Entry(
        "export_current_source_asset", "Export Source File…",
        "The current blot's original file, unchanged.",
        "The imported file copied byte for byte, with no display settings, annotations or "
        "format conversion."),
}

JOURNAL_FIGURE = "journal_figure"
JOURNAL_SUPPORTING = "journal_supporting"
PRESENTATION = "presentation"
VECTOR_EDITING = "vector_editing"
AUDIT = "audit"
ORIGINAL_IMAGES = "original_images"

PURPOSES: tuple[Purpose, ...] = (
    Purpose(
        JOURNAL_FIGURE, "Journal submission: figure",
        "The final figure, as you send it with the manuscript. Accepted formats vary "
        "between journals: check the journal's author guidelines.",
        ("pdf", "eps", "png")),
    Purpose(
        JOURNAL_SUPPORTING, "Journal submission: supporting files",
        "Files that back up the figure, for journals or reviewers who ask for them. Check "
        "the journal's author guidelines for what is required.",
        ("transparency", "all_sources", "integrity")),
    Purpose(
        PRESENTATION, "Presentation / slides",
        "The figure as an image to place in slides or a poster.",
        ("png",)),
    Purpose(
        VECTOR_EDITING, "Editing in a vector app",
        "The figure as vector graphics with editable text, to finish the layout in a "
        "vector app (e.g. Illustrator, Inkscape, Affinity).",
        ("pdf", "svg")),
    Purpose(
        AUDIT, "Audit / review",
        "A record of how the figure was made from its source files. The integrity report "
        "is the summary to share with an editor or reviewer; the detailed report adds "
        "every logged operation, for a full audit.",
        ("integrity", "detailed")),
    Purpose(
        ORIGINAL_IMAGES, "Original images",
        "Exports from the Original Image tab, for the current blot ({blot}) or for all "
        "blots at once.",
        ("context_tiff", "all_context_tiffs", "zone_legend", "source", "all_sources")),
)

DEFAULT_PURPOSE = {FIGURE: JOURNAL_FIGURE, ORIGINAL_IMAGE: ORIGINAL_IMAGES}

NO_BLOT_TEXT = "No blot in this project. Import a blot to use these exports."
NO_CANVAS_TEXT = ("No canvas: the figure's size follows its images. To set a printed size "
                  "or a journal preset, use Canvas…")
CANVAS_METHOD = "open_canvas_dialog"


def _settings() -> QSettings:
    return QSettings()  # org/app configured in app.py


def load_last_purpose(context: str) -> str | None:
    """The purpose last selected in this context, or None (never set, or
    QSettings failed)."""
    try:
        value = _settings().value(SETTINGS_KEY.format(context=context), None)
    except Exception:  # noqa: BLE001 - any failure: the context's default
        return None
    return value if isinstance(value, str) else None


def save_last_purpose(context: str, purpose_id: str) -> None:
    """Remember the purpose; a failure is ignored."""
    try:
        _settings().setValue(SETTINGS_KEY.format(context=context), purpose_id)
    except Exception:  # noqa: BLE001, S110 - never block the dialog
        pass


class ExportDialog(QDialog):
    """canvas_text: the Figure tab's canvas status, or None when there is
    no canvas. blot_name: the current blot's name, or None when there is
    no blot (Original images is then disabled)."""

    def __init__(self, context: str, *, canvas_text: str | None = None,
                 canvas_prefix: bool = True, blot_name: str | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Export")
        self.context = context
        self.chosen_method: str | None = None
        # entry buttons per purpose, for tests: {purpose_id: {entry_id: QPushButton}}
        self.entry_buttons: dict[str, dict[str, QPushButton]] = {}
        self.canvas_button: QPushButton | None = None

        self.purpose_list = QListWidget()
        self.pages = QStackedWidget()
        for purpose in PURPOSES:
            self.purpose_list.addItem(purpose.label)
            self.pages.addWidget(self._page(purpose, canvas_text, canvas_prefix, blot_name))
        self.purpose_list.setFixedWidth(
            self.purpose_list.sizeHintForColumn(0) + 2 * self.purpose_list.frameWidth() + 16)
        self.purpose_list.currentRowChanged.connect(self._on_purpose_changed)

        left = QVBoxLayout()
        left.addWidget(QLabel("What is the export for?"))
        left.addWidget(self.purpose_list, 1)

        # Scrolls only when the window is made smaller than the content.
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setWidget(self.pages)

        body = QHBoxLayout()
        body.addLayout(left)
        body.addWidget(scroll, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(body, 1)
        layout.addWidget(buttons)
        self.resize(860, 560)

        ids = [p.id for p in PURPOSES]
        start = load_last_purpose(context)
        if start not in ids:
            start = DEFAULT_PURPOSE.get(context, JOURNAL_FIGURE)
        self.purpose_list.setCurrentRow(ids.index(start))
        self.pages.setCurrentIndex(ids.index(start))

    # ------------------------------------------------------------------

    def current_purpose(self) -> str:
        return PURPOSES[self.purpose_list.currentRow()].id

    def select_purpose(self, purpose_id: str) -> None:
        self.purpose_list.setCurrentRow([p.id for p in PURPOSES].index(purpose_id))

    def _on_purpose_changed(self, row: int) -> None:
        if row < 0:
            return
        self.pages.setCurrentIndex(row)
        save_last_purpose(self.context, PURPOSES[row].id)

    def _choose(self, method: str) -> None:
        self.chosen_method = method
        self.accept()

    # ------------------------------------------------------------------

    @staticmethod
    def _wrapped(text: str, style: str = "") -> QLabel:
        label = QLabel(text)
        label.setWordWrap(True)
        label.setTextFormat(Qt.PlainText)
        if style:
            label.setStyleSheet(style)
        return label

    def _page(self, purpose: Purpose, canvas_text: str | None, canvas_prefix: bool,
              blot_name: str | None) -> QWidget:
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(12, 0, 0, 0)

        title = QLabel(purpose.label)
        title.setStyleSheet("font-weight: bold; font-size: 14px;")
        v.addWidget(title)

        enabled = True
        if purpose.id == ORIGINAL_IMAGES:
            if blot_name is None:
                enabled = False
                v.addWidget(self._wrapped(NO_BLOT_TEXT))
            else:
                v.addWidget(self._wrapped(purpose.intro.format(blot=blot_name)))
        else:
            v.addWidget(self._wrapped(purpose.intro))

        if purpose.id == JOURNAL_FIGURE:
            row = QHBoxLayout()
            if canvas_text is None:
                text = NO_CANVAS_TEXT
            else:
                text = f"Size: {canvas_text}" if canvas_prefix else canvas_text
            row.addWidget(self._wrapped(text, "color: #374151;"), 1)
            self.canvas_button = QPushButton("Canvas…")
            self.canvas_button.clicked.connect(lambda: self._choose(CANVAS_METHOD))
            row.addWidget(self.canvas_button, 0, Qt.AlignTop)
            v.addLayout(row)

        line = QFrame()
        line.setFrameShape(QFrame.HLine)
        line.setFrameShadow(QFrame.Sunken)
        v.addWidget(line)

        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(10)
        grid.setColumnStretch(1, 1)
        buttons: dict[str, QPushButton] = {}
        for i, entry_id in enumerate(purpose.entries):
            entry = ENTRIES[entry_id]
            btn = QPushButton(entry.button)
            btn.setEnabled(enabled)
            btn.clicked.connect(lambda _=False, m=entry.method: self._choose(m))
            buttons[entry_id] = btn
            grid.addWidget(btn, i, 0, Qt.AlignTop)
            text = QVBoxLayout()
            text.setSpacing(2)
            text.addWidget(self._wrapped(entry.purpose))
            text.addWidget(self._wrapped(entry.result, "color: #4b5563; font-size: 11px;"))
            grid.addLayout(text, i, 1)
        self.entry_buttons[purpose.id] = buttons
        v.addLayout(grid)
        v.addStretch(1)
        return page
