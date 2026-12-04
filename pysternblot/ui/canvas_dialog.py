# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, version 3 of the License.

"""
Canvas dialog: the page and the panel (models.Canvas).

Page: a publisher and a size from the journal presets (modelled on
Pycrograph's Page setup), or "Custom". With a preset the page is its width x
maximum height (read-only) and its rules apply; "Custom" makes the page size
editable and drops the rules. The page is a reference only: never exported.

Panel: the box the blot block takes in the final figure, at the page's
top-left, and all that exports contain. Its width comes from a quick list
(full page width, each width of the same publisher's presets) or is typed
(Custom); its height fits the content (default) or is fixed. Editing the
panel keeps the preset's rules. A new canvas's panel starts at the
publisher's narrowest width (full page width for a custom page).

"No canvas" returns to the figure sized by its images, as before.

The dialog only returns a value (result_canvas, use_preset_fonts); the
caller applies it through MainWindow.set_canvas, the single logged entry
point for canvas changes.
"""

from __future__ import annotations

import html
from typing import Optional

from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout,
    QGroupBox, QHBoxLayout, QLabel, QRadioButton, QVBoxLayout, QWidget,
)

from ..canvas import CUSTOM_DPI
from ..journal_presets import Catalog, JournalPreset, load_catalog, narrowest_width_mm, publisher_widths
from ..models import CANVAS_MAX_MM, CANVAS_MIN_MM, Canvas, CanvasPreset

CUSTOM = "Custom"
DEFAULT_PRESET = "Nature double column"
FULL_PAGE = "page"                 # quick-width data: the page's width
_STATUS_BADGE = {"official": "Official", "secondary": "Secondary — verify", "mixed": "Mixed"}
_EPS = 1e-6


def _mm_spin() -> QDoubleSpinBox:
    sp = QDoubleSpinBox()
    sp.setRange(CANVAS_MIN_MM, CANVAS_MAX_MM)
    sp.setDecimals(2)
    sp.setSingleStep(0.5)
    sp.setSuffix(" mm")
    return sp


class CanvasDialog(QDialog):
    def __init__(self, canvas: Optional[Canvas], parent=None, catalog: Optional[Catalog] = None,
                 computed_height_mm: Optional[float] = None):
        """computed_height_mm: the panel's current height (fit mode), the
        starting value when switching to a fixed height."""
        super().__init__(parent)
        self.setWindowTitle("Canvas")
        self._catalog = catalog or load_catalog()
        self._computed_height_mm = computed_height_mm
        # The preset whose rules apply: the stored snapshot until another
        # preset is picked (a later catalog correction never changes it).
        self._preset: Optional[CanvasPreset] = None

        layout = QVBoxLayout(self)
        intro = QLabel(
            "The page is a journal page, for reference: it is drawn on screen with the "
            "publisher's other widths as guides, and never exported. The panel is the "
            "space the blot block takes in the final figure, at the page's top-left: "
            "it is laid out in pt (text and lines at true size, the blot images scaled "
            "to its width) and is what every export contains. Pyblication decides "
            "where the panel goes in the final figure."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        self.no_canvas_radio = QRadioButton("No canvas (size follows the images, as before)")
        self.canvas_radio = QRadioButton("Canvas")
        group = QButtonGroup(self)
        group.addButton(self.no_canvas_radio)
        group.addButton(self.canvas_radio)
        layout.addWidget(self.no_canvas_radio)
        layout.addWidget(self.canvas_radio)

        self.settings = QWidget()
        settings_l = QVBoxLayout(self.settings)
        settings_l.setContentsMargins(24, 0, 0, 0)

        # ---- page
        page_box = QGroupBox("Page (reference, never exported)")
        page_form = QFormLayout(page_box)
        self.publisher_combo = QComboBox()
        for publisher in self._catalog.publishers():
            self.publisher_combo.addItem(publisher, publisher)
        self.publisher_combo.addItem(CUSTOM, None)
        self.size_combo = QComboBox()
        row = QHBoxLayout()
        row.addWidget(self.publisher_combo)
        row.addWidget(self.size_combo, 1)
        page_form.addRow("Journal", row)
        self.page_width_spin = _mm_spin()
        self.page_height_spin = _mm_spin()
        page_size = QHBoxLayout()
        page_size.addWidget(self.page_width_spin)
        page_size.addWidget(QLabel("×"))
        page_size.addWidget(self.page_height_spin)
        page_form.addRow("Size", page_size)
        self.info_label = QLabel()
        self.info_label.setWordWrap(True)
        self.info_label.setOpenExternalLinks(True)
        page_form.addRow(self.info_label)
        settings_l.addWidget(page_box)

        # ---- panel
        panel_box = QGroupBox("Panel (exported)")
        panel_form = QFormLayout(panel_box)
        self.quick_width_combo = QComboBox()
        self.panel_width_spin = _mm_spin()
        width_row = QHBoxLayout()
        width_row.addWidget(self.quick_width_combo, 1)
        width_row.addWidget(self.panel_width_spin)
        panel_form.addRow("Width", width_row)
        self.fit_radio = QRadioButton("Fit to content")
        self.fixed_radio = QRadioButton("Fixed")
        height_group = QButtonGroup(self)
        height_group.addButton(self.fit_radio)
        height_group.addButton(self.fixed_radio)
        self.panel_height_spin = _mm_spin()
        height_row = QHBoxLayout()
        height_row.addWidget(self.fit_radio)
        height_row.addWidget(self.fixed_radio)
        height_row.addWidget(self.panel_height_spin)
        height_row.addStretch(1)
        panel_form.addRow("Height", height_row)
        self.fonts_check = QCheckBox()
        panel_form.addRow(self.fonts_check)
        settings_l.addWidget(panel_box)
        layout.addWidget(self.settings)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self._load(canvas)

        self.canvas_radio.toggled.connect(self._update_enabled)
        self.publisher_combo.currentIndexChanged.connect(self._on_publisher)
        self.size_combo.currentIndexChanged.connect(self._on_size)
        self.page_width_spin.valueChanged.connect(self._on_page_width)
        self.quick_width_combo.currentIndexChanged.connect(self._on_quick_width)
        self.panel_width_spin.valueChanged.connect(self._on_panel_width)
        self.fixed_radio.toggled.connect(self._on_height_mode)
        self._update_enabled()

    # ---------------------------------------------------------------- state
    def _load(self, canvas: Optional[Canvas]) -> None:
        if canvas is None:
            self.no_canvas_radio.setChecked(True)
            entry = self._catalog.get(DEFAULT_PRESET) or self._catalog.presets[0]
            self._select_publisher(entry.publisher)
            self._select_size(entry.name)
            self._preset = entry.snapshot()
            self._set_page(entry.width_mm, entry.max_height_mm)
            panel_w = narrowest_width_mm(entry.publisher, entry.width_mm)
            panel_h = None
        else:
            self.canvas_radio.setChecked(True)
            self._preset = canvas.preset
            if canvas.preset is None:
                self._select_publisher(None)
            else:
                self._select_publisher(canvas.preset.publisher)
                self._select_size(canvas.preset.name)
            self._set_page(canvas.page_width_mm, canvas.page_height_mm)
            panel_w, panel_h = canvas.panel_width_mm, canvas.panel_height_mm
        self._fill_quick_widths()
        self._set_panel_width(panel_w)
        self._set_height(panel_h)
        self._show_info()

    def _select_publisher(self, publisher: Optional[str]) -> None:
        index = self.publisher_combo.findData(publisher)
        if index < 0:
            index = self.publisher_combo.count() - 1 if publisher is None else 0
        self.publisher_combo.blockSignals(True)
        self.publisher_combo.setCurrentIndex(index)
        self.publisher_combo.blockSignals(False)
        self._fill_sizes()

    def _fill_sizes(self) -> None:
        publisher = self.publisher_combo.currentData()
        self.size_combo.blockSignals(True)
        self.size_combo.clear()
        if publisher is not None:
            for entry in self._catalog.by_publisher(publisher):
                self.size_combo.addItem(f"{entry.name} — {entry.width_mm:g} mm", entry.name)
        self.size_combo.setEnabled(publisher is not None)
        self.size_combo.blockSignals(False)

    def _select_size(self, name: str) -> None:
        index = self.size_combo.findData(name)
        if index < 0 and name:
            # A preset the catalog no longer lists: keep its stored rules.
            self.size_combo.blockSignals(True)
            self.size_combo.addItem(f"{name} (as stored)", name)
            self.size_combo.blockSignals(False)
            index = self.size_combo.count() - 1
        self.size_combo.blockSignals(True)
        self.size_combo.setCurrentIndex(index)
        self.size_combo.blockSignals(False)

    def _set_page(self, width_mm: float, height_mm: float) -> None:
        for spin, value in ((self.page_width_spin, width_mm), (self.page_height_spin, height_mm)):
            spin.blockSignals(True)
            spin.setValue(float(value))
            spin.blockSignals(False)

    def _publisher(self) -> Optional[str]:
        return self._preset.publisher if self._preset is not None else None

    def _fill_quick_widths(self) -> None:
        """Full page width, each narrower width of the publisher's presets,
        Custom (then the width box is typed)."""
        page_w = self.page_width_spin.value()
        combo = self.quick_width_combo
        combo.blockSignals(True)
        combo.clear()
        combo.addItem(f"Full page width — {page_w:g} mm", FULL_PAGE)
        for width, names in publisher_widths(self._publisher()):
            if width < page_w - _EPS:
                combo.addItem(f"{' / '.join(names)} — {width:g} mm", width)
        combo.addItem(CUSTOM, None)
        combo.blockSignals(False)

    def _quick_width_mm(self, data) -> Optional[float]:
        if data == FULL_PAGE:
            return self.page_width_spin.value()
        return data

    def _sync_quick_width(self) -> None:
        """Show the quick width matching the panel width, else Custom."""
        value = self.panel_width_spin.value()
        combo = self.quick_width_combo
        index = combo.count() - 1
        for i in range(combo.count() - 1):
            width = self._quick_width_mm(combo.itemData(i))
            if width is not None and abs(width - value) < 0.005:
                index = i
                break
        combo.blockSignals(True)
        combo.setCurrentIndex(index)
        combo.blockSignals(False)

    def _set_panel_width(self, width_mm: float) -> None:
        self.panel_width_spin.blockSignals(True)
        self.panel_width_spin.setValue(float(width_mm))
        self.panel_width_spin.blockSignals(False)
        self._sync_quick_width()

    def _set_height(self, height_mm: Optional[float]) -> None:
        self.fixed_radio.blockSignals(True)
        if height_mm is None:
            self.fit_radio.setChecked(True)
            start = self._computed_height_mm or self.page_height_spin.value()
            self.panel_height_spin.setValue(float(min(max(start, CANVAS_MIN_MM), CANVAS_MAX_MM)))
        else:
            self.fixed_radio.setChecked(True)
            self.panel_height_spin.setValue(float(height_mm))
        self.fixed_radio.blockSignals(False)
        self.panel_height_spin.setEnabled(self.fixed_radio.isChecked())

    def _entry(self) -> Optional[JournalPreset]:
        name = self.size_combo.currentData()
        return self._catalog.get(name) if name else None

    # ------------------------------------------------------------- handlers
    def _on_publisher(self, _index: int) -> None:
        self._fill_sizes()
        if self.publisher_combo.currentData() is None:
            self._preset = None          # Custom page: no journal rules
            self._fill_quick_widths()
            self._set_panel_width(self.page_width_spin.value())   # full page width
            self._show_info()
        else:
            self._on_size(self.size_combo.currentIndex())

    def _on_size(self, _index: int) -> None:
        entry = self._entry()
        if entry is None:
            return
        # A preset's page is its width x maximum height (as in Pycrograph);
        # the panel starts at the publisher's narrowest width.
        self._preset = entry.snapshot()
        self._set_page(entry.width_mm, entry.max_height_mm)
        self._fill_quick_widths()
        self._set_panel_width(narrowest_width_mm(entry.publisher, entry.width_mm))
        self._show_info()

    def _on_page_width(self, _value: float) -> None:
        full = self.quick_width_combo.currentData() == FULL_PAGE
        self._fill_quick_widths()
        if full:
            self._set_panel_width(self.page_width_spin.value())
        else:
            self._sync_quick_width()

    def _on_quick_width(self, _index: int) -> None:
        width = self._quick_width_mm(self.quick_width_combo.currentData())
        if width is not None:
            self.panel_width_spin.blockSignals(True)
            self.panel_width_spin.setValue(float(width))
            self.panel_width_spin.blockSignals(False)

    def _on_panel_width(self, _value: float) -> None:
        self._sync_quick_width()

    def _on_height_mode(self, _checked: bool) -> None:
        self.panel_height_spin.setEnabled(self.fixed_radio.isChecked())

    def _update_enabled(self) -> None:
        on = self.canvas_radio.isChecked()
        self.settings.setEnabled(on)
        custom_page = self._preset is None
        for spin in (self.page_width_spin, self.page_height_spin):
            spin.setReadOnly(not custom_page)
            spin.setButtonSymbols(QDoubleSpinBox.UpDownArrows if custom_page
                                  else QDoubleSpinBox.NoButtons)
        self.panel_height_spin.setEnabled(self.fixed_radio.isChecked())
        self.fonts_check.setEnabled(on and not custom_page)
        if custom_page:
            self.fonts_check.setChecked(False)

    def _show_info(self) -> None:
        preset = self._preset
        if preset is None:
            self.info_label.setText(
                f"Custom page: no journal rules. Images are checked against {CUSTOM_DPI} ppi, "
                f"and PNG exports use {CUSTOM_DPI} dpi.")
            self.fonts_check.setText("Use the preset's font size for all text")
        else:
            esc = html.escape
            lines = [f"<b>{esc(preset.name)}</b> ({esc(preset.publisher or '')})",
                     f"{preset.width_mm:g} mm wide, {preset.max_height_mm:g} mm maximum height",
                     f"Images at least {preset.dpi} ppi; thinnest line {preset.min_line_pt:g} pt"]
            if preset.font_min_pt is not None or preset.font_max_pt is not None:
                lo = "" if preset.font_min_pt is None else f"{preset.font_min_pt:g}"
                hi = "" if preset.font_max_pt is None else f"{preset.font_max_pt:g}"
                lines.append(f"Text {lo}–{hi} pt ({esc(preset.font_family)} {preset.font_size_pt:g} pt)")
            entry = self._catalog.get(preset.name)
            if entry is not None:
                source = (f'<a href="{esc(entry.source)}">source</a>'
                          if entry.source.startswith(("https://", "http://")) else esc(entry.source))
                lines.append(f"{_STATUS_BADGE.get(entry.status, entry.status)} · {source}")
                if entry.unverified:
                    lines.append("Defaults, not stated by the journal: " + esc(", ".join(entry.unverified)))
            self.info_label.setText("<br>".join(lines))
            self.fonts_check.setText(
                f"Use the preset's font size ({preset.font_size_pt:g} pt) for all text")
        self._update_enabled()

    # --------------------------------------------------------------- result
    def result_canvas(self) -> Optional[Canvas]:
        """The chosen canvas, None for "No canvas"."""
        if not self.canvas_radio.isChecked():
            return None
        return Canvas(
            preset=self._preset.model_copy(deep=True) if self._preset is not None else None,
            page_width_mm=round(self.page_width_spin.value(), 2),
            page_height_mm=round(self.page_height_spin.value(), 2),
            panel_width_mm=round(self.panel_width_spin.value(), 2),
            panel_height_mm=(round(self.panel_height_spin.value(), 2)
                             if self.fixed_radio.isChecked() else None),
        )

    def use_preset_fonts(self) -> bool:
        """The "Use the preset's font size for all text" box (never for a
        custom page or no canvas)."""
        return (self.canvas_radio.isChecked() and self._preset is not None
                and self.fonts_check.isChecked())
