# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only

"""
The Canvas dialog (ui/canvas_dialog.py) and the Canvas… button:

  - page: a preset gives its width x maximum height, read-only, with its
    rules kept as a snapshot; "Custom" makes the page editable, drops the
    rules and disables "Use the preset's font size"; "No canvas" returns None;
  - panel: a new canvas starts at the publisher's narrowest width (full page
    width for a custom page), fit to content; quick widths are the full page
    width, each narrower width of the same publisher's presets, and Custom;
    typing a width selects the matching quick width or Custom; a fixed height
    starts at the panel's current height; editing the panel keeps the preset;
  - a stored canvas whose preset the catalog no longer lists opens as stored;
  - MainWindow.open_canvas_dialog applies set_canvas, then (if ticked) the
    preset's font size, in one user action.
"""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QDialog

from pysternblot.ui import main_window as main_window_module
from pysternblot.ui.canvas_dialog import CUSTOM, FULL_PAGE, CanvasDialog

from _canvas_fixtures import custom_canvas, nature_canvas, qapp_instance, rich_window


@pytest.fixture(scope="session")
def qapp():
    return qapp_instance()


def _pick(combo, data):
    index = combo.findData(data)
    assert index >= 0, data
    combo.setCurrentIndex(index)


def _quick(dlg):
    combo = dlg.quick_width_combo
    return [combo.itemData(i) for i in range(combo.count())]


def _on(canvas=None, **kw):
    dlg = CanvasDialog(canvas, **kw)
    dlg.canvas_radio.setChecked(True)
    return dlg


def test_no_canvas_by_default(qapp):
    dlg = CanvasDialog(None)
    assert dlg.no_canvas_radio.isChecked()
    assert dlg.result_canvas() is None
    assert not dlg.use_preset_fonts()
    assert not dlg.settings.isEnabled()


def test_new_canvas_defaults(qapp):
    canvas = _on().result_canvas()
    assert canvas.preset.name == "Nature double column"
    assert (canvas.page_width_mm, canvas.page_height_mm) == (183.0, 170.0)
    assert canvas.panel_width_mm == 89.0                      # Nature's narrowest width
    assert canvas.panel_height_mm is None                     # fit to content


def test_preset_page_is_read_only_and_keeps_its_rules(qapp):
    dlg = _on()
    _pick(dlg.size_combo, "Nature single column")
    assert (dlg.page_width_spin.value(), dlg.page_height_spin.value()) == (89.0, 170.0)
    assert dlg.page_width_spin.isReadOnly() and dlg.page_height_spin.isReadOnly()
    canvas = dlg.result_canvas()
    assert canvas.preset.name == "Nature single column" and canvas.preset.font_size_pt == 7.0
    assert canvas.panel_width_mm == 89.0
    assert dlg.fonts_check.isEnabled() and "7 pt" in dlg.fonts_check.text()


def test_quick_widths(qapp):
    dlg = _on()
    assert _quick(dlg) == [FULL_PAGE, 89.0, 120.0, 136.0, 180.0, None]   # 183 = full page
    assert dlg.quick_width_combo.currentData() == 89.0
    assert dlg.quick_width_combo.itemText(0) == "Full page width — 183 mm"
    _pick(dlg.quick_width_combo, FULL_PAGE)
    assert dlg.panel_width_spin.value() == 183.0
    _pick(dlg.quick_width_combo, 120.0)
    assert dlg.result_canvas().panel_width_mm == 120.0
    dlg.panel_width_spin.setValue(101.5)                       # typed: Custom
    assert dlg.quick_width_combo.currentText() == CUSTOM
    dlg.panel_width_spin.setValue(136)                         # typed, matches a quick width
    assert dlg.quick_width_combo.currentData() == 136.0
    _pick(dlg.size_combo, "Nature single column")              # 89 mm page: only full + Custom
    assert _quick(dlg) == [FULL_PAGE, None]


def test_editing_the_panel_keeps_the_preset(qapp):
    dlg = _on()
    dlg.panel_width_spin.setValue(150.25)
    dlg.fixed_radio.setChecked(True)
    dlg.panel_height_spin.setValue(90)
    canvas = dlg.result_canvas()
    assert (canvas.panel_width_mm, canvas.panel_height_mm) == (150.25, 90.0)
    assert canvas.preset.name == "Nature double column" and canvas.preset.max_height_mm == 170.0
    dlg.fit_radio.setChecked(True)
    assert dlg.result_canvas().panel_height_mm is None
    assert not dlg.panel_height_spin.isEnabled()


def test_fixed_height_starts_at_the_current_height(qapp):
    dlg = _on(nature_canvas(panel_width_mm=89), computed_height_mm=47.3)
    assert dlg.fit_radio.isChecked() and dlg.panel_height_spin.value() == 47.3
    dlg.fixed_radio.setChecked(True)
    assert dlg.panel_height_spin.isEnabled()
    assert dlg.result_canvas().panel_height_mm == 47.3


def test_custom_page(qapp):
    dlg = _on()
    dlg.fonts_check.setChecked(True)
    _pick(dlg.publisher_combo, None)
    assert dlg.publisher_combo.currentText() == CUSTOM
    assert not dlg.size_combo.isEnabled()
    assert not dlg.page_width_spin.isReadOnly()
    assert not dlg.fonts_check.isEnabled() and not dlg.fonts_check.isChecked()
    assert _quick(dlg) == [FULL_PAGE, None]
    assert dlg.panel_width_spin.value() == dlg.page_width_spin.value()      # full page width
    dlg.page_width_spin.setValue(200)
    dlg.page_height_spin.setValue(150)
    assert dlg.panel_width_spin.value() == 200.0                # follows "Full page width"
    _pick(dlg.quick_width_combo, None)
    dlg.panel_width_spin.setValue(85)
    assert dlg.result_canvas() == custom_canvas(200, 150, 85)
    assert not dlg.use_preset_fonts()
    assert "300 ppi" in dlg.info_label.text()


def test_existing_canvas_opens_as_stored(qapp):
    base = nature_canvas(panel_width_mm=120, panel_height_mm=80)
    stored = base.model_copy(update={
        "preset": base.preset.model_copy(update={"name": "Retired preset", "dpi": 450})})
    dlg = CanvasDialog(stored)
    assert dlg.canvas_radio.isChecked()
    assert dlg.size_combo.currentText() == "Retired preset (as stored)"
    assert dlg.fixed_radio.isChecked()
    assert dlg.result_canvas() == stored                        # rules unchanged, dpi 450 kept
    custom = custom_canvas(200, 150, 85, 60)
    assert CanvasDialog(custom).result_canvas() == custom


class _StubDialog:
    def __init__(self, canvas, fonts):
        self._canvas, self._fonts = canvas, fonts

    def __call__(self, current, parent=None, **_kw):
        return self

    def exec(self):
        return QDialog.Accepted

    def result_canvas(self):
        return self._canvas

    def use_preset_fonts(self):
        return self._fonts


def test_canvas_button_applies_canvas_then_fonts(qapp, tmp_path, monkeypatch):
    win, project = rich_window(tmp_path)
    canvas = nature_canvas(panel_width_mm=89)
    monkeypatch.setattr(main_window_module, "CanvasDialog", _StubDialog(canvas, True))
    win.open_canvas_dialog()
    ops = [e.operation for e in project.operation_log]
    first = ops.index("canvas_changed")
    # The protein label follows the style (no size of its own): no entry.
    assert set(ops[first + 1:]) == {"style_font_size_changed", "kda_label_font_size_changed"}
    assert project.panel.canvas == canvas
    assert project.panel.style.font_size_pt == canvas.preset.font_size_pt


def test_canvas_button_without_fonts(qapp, tmp_path, monkeypatch):
    win, project = rich_window(tmp_path)
    monkeypatch.setattr(main_window_module, "CanvasDialog",
                        _StubDialog(nature_canvas(panel_width_mm=89), False))
    win.open_canvas_dialog()
    assert [e.operation for e in project.operation_log][-1] == "canvas_changed"
    assert project.panel.style.font_size_pt == 9.0
