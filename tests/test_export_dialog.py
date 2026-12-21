# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, version 3 of the License.

"""The Export dialog (ui/export_dialog.py): opened from each tab's
Export… button on the tab's purpose, every purpose reachable from both,
each entry dispatching to the existing export method, Original images
disabled without a blot, and the last purpose remembered per context
(a failing QSettings never blocking the dialog).

The export methods are monkeypatched: no file is written here. The exports
themselves are covered by their own tests."""

from __future__ import annotations

import os
import sys
from unittest.mock import patch

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import test_pdf_export as tp
from PySide6.QtCore import QCoreApplication, QSettings
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QPushButton
from test_lab_book import T0

from pysternblot import labbook
from pysternblot.storage import Workspace
from pysternblot.ui import export_dialog
from pysternblot.ui.export_dialog import (
    AUDIT,
    ENTRIES,
    FIGURE,
    JOURNAL_FIGURE,
    JOURNAL_SUPPORTING,
    LAB_BOOK,
    ORIGINAL_IMAGE,
    ORIGINAL_IMAGES,
    PRESENTATION,
    PURPOSES,
    VECTOR_EDITING,
    ExportDialog,
)
from pysternblot.ui.main_window import MainWindow


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv)
    return app


@pytest.fixture
def isolated_settings(qapp, tmp_path):
    """QSettings in a throwaway ini file (as test_update_ui.py)."""
    QSettings.setDefaultFormat(QSettings.IniFormat)
    QCoreApplication.setOrganizationName("IRCAN")
    QCoreApplication.setApplicationName("PysternBlot")
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(tmp_path / "settings"))
    QSettings().clear()
    yield
    QSettings().clear()


@pytest.fixture
def blot_window(qapp, isolated_settings, tmp_path):
    win, _project, _previews = tp._ecl_window(tmp_path)
    yield win
    win.close()


@pytest.fixture
def empty_window(qapp, isolated_settings, tmp_path):
    ws = Workspace(tmp_path / "ws_empty")
    ws.ensure()
    win = MainWindow(ws)
    yield win
    win.close()


ALL_METHODS = sorted({e.method for e in ENTRIES.values()} | {export_dialog.CANVAS_METHOD})


def _opened(win, button):
    """Click a tab's Export… button; return the dialog it opened (closed
    without choosing)."""
    seen = []

    def fake_exec(dlg):
        seen.append(dlg)
        return QDialog.Rejected

    with patch.object(ExportDialog, "exec", fake_exec):
        button.click()
    assert len(seen) == 1
    return seen[0]


def _choose(win, button, purpose_id, entry_id=None):
    """Open the dialog from button, select purpose_id, click entry_id (or
    Canvas… when None); return the export methods called, all patched."""
    calls = []

    def fake_exec(dlg):
        dlg.select_purpose(purpose_id)
        target = (dlg.canvas_button if entry_id is None
                  else dlg.entry_buttons[purpose_id][entry_id])
        assert target.isEnabled()
        target.click()
        return dlg.result()

    patches = [patch.object(type(win), name, lambda self, n=name: calls.append(n))
               for name in ALL_METHODS]
    with patch.object(ExportDialog, "exec", fake_exec):
        for p in patches:
            p.start()
        try:
            button.click()
        finally:
            for p in patches:
                p.stop()
    return calls


# ---------------------------------------------------------------------------
# The tabs' Export… buttons
# ---------------------------------------------------------------------------

def test_the_old_export_buttons_are_gone(blot_window):
    for name in ("export_png_btn", "export_pdf_btn", "export_svg_btn", "export_eps_btn",
                 "export_integrity_btn", "export_detailed_integrity_btn",
                 "export_transparency_btn", "export_legend_zone_btn",
                 "export_original_tiff_btn", "export_all_original_tiff_btn",
                 "export_source_asset_btn", "export_all_source_assets_btn"):
        assert not hasattr(blot_window, name)
    assert blot_window.export_btn.text() == "Export…"
    assert blot_window.prov_export_btn.text() == "Export…"


def test_view_controls_stay_in_their_tabs(blot_window):
    win = blot_window
    for widget in (win.border_cb, win.final_refresh_btn, win.canvas_btn,
                   win.figure_reference_edit):
        assert widget.parentWidget() is win.export_btn.parentWidget()
    for widget in (win.legend_zone_cb, win.legend_zone_markers_cb, win.legend_zone_side_combo):
        assert widget.parentWidget() is win.prov_export_btn.parentWidget()


def test_figure_tab_opens_on_journal_figure(blot_window):
    dlg = _opened(blot_window, blot_window.export_btn)
    assert dlg.context == FIGURE
    assert dlg.current_purpose() == JOURNAL_FIGURE


def test_original_image_tab_opens_on_original_images(blot_window):
    dlg = _opened(blot_window, blot_window.prov_export_btn)
    assert dlg.context == ORIGINAL_IMAGE
    assert dlg.current_purpose() == ORIGINAL_IMAGES


def test_every_purpose_is_reachable_from_both_tabs(blot_window):
    ids = [p.id for p in PURPOSES]
    assert ids == [JOURNAL_FIGURE, JOURNAL_SUPPORTING, PRESENTATION, VECTOR_EDITING, AUDIT,
                   ORIGINAL_IMAGES, LAB_BOOK]
    for button in (blot_window.export_btn, blot_window.prov_export_btn):
        dlg = _opened(blot_window, button)
        assert dlg.purpose_list.count() == len(PURPOSES)
        for i, pid in enumerate(ids):
            assert dlg.purpose_list.item(i).text() == PURPOSES[i].label
            dlg.select_purpose(pid)
            assert dlg.pages.currentIndex() == i
            assert dlg.entry_buttons[pid]


# ---------------------------------------------------------------------------
# Each entry runs the existing method, after the dialog has closed
# ---------------------------------------------------------------------------

EXPECTED = [
    (JOURNAL_FIGURE, "pdf", "export_final_pdf"),
    (JOURNAL_FIGURE, "eps", "export_final_eps"),
    (JOURNAL_FIGURE, "png", "export_final_png"),
    (JOURNAL_SUPPORTING, "transparency", "export_blot_transparency"),
    (JOURNAL_SUPPORTING, "all_sources", "export_all_source_assets"),
    (JOURNAL_SUPPORTING, "integrity", "export_integrity_report"),
    (PRESENTATION, "png", "export_final_png"),
    (VECTOR_EDITING, "pdf", "export_final_pdf"),
    (VECTOR_EDITING, "svg", "export_final_svg"),
    (AUDIT, "integrity", "export_integrity_report"),
    (AUDIT, "detailed", "export_detailed_integrity_report"),
    (ORIGINAL_IMAGES, "context_tiff", "export_current_original_tiff"),
    (ORIGINAL_IMAGES, "all_context_tiffs", "export_all_original_tiffs"),
    (ORIGINAL_IMAGES, "zone_legend", "export_legend_zone_png"),
    (ORIGINAL_IMAGES, "source", "export_current_source_asset"),
    (ORIGINAL_IMAGES, "all_sources", "export_all_source_assets"),
    (LAB_BOOK, "methods_table", "export_methods_table"),
    (LAB_BOOK, "experiment_sheet", "export_experiment_sheet"),
    (LAB_BOOK, "lab_book_files", "export_lab_book_files"),
]


def test_purposes_list_exactly_the_expected_entries():
    listed = {(p.id, e) for p in PURPOSES for e in p.entries}
    assert listed == {(p, e) for p, e, _m in EXPECTED}


@pytest.mark.parametrize("purpose_id,entry_id,method", EXPECTED)
@pytest.mark.parametrize("tab", ["export_btn", "prov_export_btn"])
def test_entry_calls_the_existing_method(blot_window, tab, purpose_id, entry_id, method):
    assert callable(getattr(MainWindow, method))
    if purpose_id == LAB_BOOK:
        labbook.ensure_lab_book(blot_window.current_project, T0)
    assert _choose(blot_window, getattr(blot_window, tab), purpose_id, entry_id) == [method]


def test_canvas_shortcut_opens_the_canvas_dialog(blot_window):
    assert _choose(blot_window, blot_window.export_btn, JOURNAL_FIGURE) == ["open_canvas_dialog"]


def test_closing_runs_nothing(blot_window):
    calls = []
    patches = [patch.object(MainWindow, n, lambda self, n=n: calls.append(n))
               for n in ALL_METHODS]
    for p in patches:
        p.start()
    try:
        _opened(blot_window, blot_window.export_btn)
    finally:
        for p in patches:
            p.stop()
    assert calls == []


def test_export_runs_after_the_dialog_has_closed(blot_window):
    visible = []

    def fake_exec(dlg):
        dlg.show()
        dlg.entry_buttons[PRESENTATION]["png"].click()
        return dlg.result()

    def record(self):
        visible.append([w.isVisible() for w in QApplication.topLevelWidgets()
                        if isinstance(w, ExportDialog)])

    with patch.object(ExportDialog, "exec", fake_exec), \
         patch.object(MainWindow, "export_final_png", record):
        blot_window.export_btn.click()
    assert len(visible) == 1 and not any(visible[0])


# ---------------------------------------------------------------------------
# Context shown in the dialog
# ---------------------------------------------------------------------------

def test_without_canvas_the_size_follows_the_images(blot_window):
    dlg = _opened(blot_window, blot_window.export_btn)
    texts = [w.text() for w in dlg.pages.widget(0).findChildren(QLabel)]
    assert export_dialog.NO_CANVAS_TEXT in texts
    assert not any(t.startswith("Size: ") for t in texts)


def test_with_canvas_the_status_is_shown():
    dlg = ExportDialog(FIGURE, canvas_text="Custom 89 × 60 mm · panel 89 × 60 mm (fixed)",
                       blot_name="b")
    labels = [w.text() for w in dlg.pages.widget(0).findChildren(QPushButton)]
    assert labels == ["Canvas…", "Export PDF…", "Export EPS…", "Export PNG…"]
    texts = [w.text() for w in dlg.pages.widget(0).findChildren(QLabel)]
    assert "Size: Custom 89 × 60 mm · panel 89 × 60 mm (fixed)" in texts


def test_original_images_shows_the_blot_name(blot_window):
    dlg = _opened(blot_window, blot_window.prov_export_btn)
    page = dlg.pages.widget([p.id for p in PURPOSES].index(ORIGINAL_IMAGES))
    texts = [w.text() for w in page.findChildren(QLabel)]
    assert any("for the current blot (" in t and t.endswith("or for all blots at once.")
               for t in texts)
    name = blot_window._export_dialog_blot_name()
    assert any(f"({name})" in t for t in texts)
    assert all(b.isEnabled() for b in dlg.entry_buttons[ORIGINAL_IMAGES].values())


def test_original_images_disabled_without_a_blot(empty_window):
    for button in (empty_window.export_btn, empty_window.prov_export_btn):
        dlg = _opened(empty_window, button)
        dlg.select_purpose(ORIGINAL_IMAGES)
        assert dlg.current_purpose() == ORIGINAL_IMAGES   # still selectable, to explain
        page = dlg.pages.currentWidget()
        assert export_dialog.NO_BLOT_TEXT == (
            "No blot in this project. Import a blot to use these exports.")
        assert export_dialog.NO_BLOT_TEXT in [w.text() for w in page.findChildren(QLabel)]
        assert not any(b.isEnabled() for b in dlg.entry_buttons[ORIGINAL_IMAGES].values())
        # Elsewhere the entries stay enabled: the methods refuse on their own.
        assert all(b.isEnabled() for b in dlg.entry_buttons[JOURNAL_FIGURE].values())


# ---------------------------------------------------------------------------
# Remembered purpose
# ---------------------------------------------------------------------------

def test_last_purpose_is_remembered_per_context(blot_window):
    dlg = _opened(blot_window, blot_window.export_btn)
    dlg.select_purpose(AUDIT)
    dlg = _opened(blot_window, blot_window.prov_export_btn)
    dlg.select_purpose(VECTOR_EDITING)

    assert _opened(blot_window, blot_window.export_btn).current_purpose() == AUDIT
    assert _opened(blot_window, blot_window.prov_export_btn).current_purpose() == VECTOR_EDITING


def test_remembered_after_an_export(blot_window):
    assert _choose(blot_window, blot_window.export_btn, PRESENTATION, "png") == ["export_final_png"]
    assert _opened(blot_window, blot_window.export_btn).current_purpose() == PRESENTATION
    assert _opened(blot_window, blot_window.prov_export_btn).current_purpose() == ORIGINAL_IMAGES


def test_unknown_stored_purpose_falls_back_to_the_default(blot_window):
    QSettings().setValue("export_dialog/last_purpose/figure", "no_such_purpose")
    assert _opened(blot_window, blot_window.export_btn).current_purpose() == JOURNAL_FIGURE


class _BrokenSettings:
    def value(self, *a, **k):
        raise RuntimeError("settings unavailable")

    def setValue(self, *a, **k):
        raise RuntimeError("settings unavailable")


def test_failing_settings_do_not_break_the_dialog(blot_window):
    with patch.object(export_dialog, "_settings", lambda: _BrokenSettings()):
        dlg = _opened(blot_window, blot_window.prov_export_btn)
        assert dlg.current_purpose() == ORIGINAL_IMAGES
        dlg.select_purpose(AUDIT)                     # the write fails silently
        assert dlg.current_purpose() == AUDIT
        assert _choose(blot_window, blot_window.export_btn, AUDIT, "detailed") == [
            "export_detailed_integrity_report"]


def test_settings_constructor_failure_does_not_break_the_dialog(blot_window):
    def boom():
        raise RuntimeError("no settings")

    with patch.object(export_dialog, "_settings", boom):
        assert _opened(blot_window, blot_window.export_btn).current_purpose() == JOURNAL_FIGURE
