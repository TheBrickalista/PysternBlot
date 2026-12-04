# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only

"""
The live preview (ui/live_link.py) and Keep this version:

  - every figure redraw restarts a 500 ms single-shot timer; the preview is
    written when it fires: a first one at launch, one after a canvas change
    and after a handle release; nothing logged, nothing saved, no .part left;
  - preview and Keep give the same PDF after one edit of each kind (crop,
    rotation, kDa label size, protein label, legend text, legend row font,
    outline, canvas, handle release), and a Keep never causes a redundant
    preview;
  - de-dup on the render inputs, bypassed when the file is gone and when a
    client (re)connects;
  - only for the project Pyblication opened, never in read-only mode, stopped
    after the client leaves; failures go to the status bar;
  - Keep this version: the button, the toolbar action and the aliases kept
    for compatibility; the confirmation stays in the status bar.
"""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from _canvas_fixtures import box, nature_canvas, qapp_instance
from _live_fixtures import (
    Client,
    fire_preview,
    linked_window,
    pdf_difference,
    pump,
    same_pdf,
)
from PySide6.QtCore import QPointF

from pysternblot import canvas as cv
from pysternblot.render import ROLE_KEY
from pysternblot.ui.live_link import PREVIEW_DEBOUNCE_MS
from pysternblot.ui.panel_handle import WIDTH


@pytest.fixture(scope="session")
def qapp():
    return qapp_instance()


@pytest.fixture
def linked(qapp, tmp_path):
    win, project, target, preview, name = linked_window(tmp_path)
    yield win, project, target, preview, name
    win.close()


def _exports(project):
    return [e for e in project.operation_log if e.operation == "export_generated"]


def _handle(win, axis=WIDTH):
    return next(i for i in win.view.scene().items()
                if i.data(ROLE_KEY) == "panel_handle" and i.axis == axis)


# ---------------------------------------------------------------------------
# Timing and writing
# ---------------------------------------------------------------------------

def test_first_preview_at_launch(linked):
    win, project, _target, preview, _name = linked
    live = win._live_link
    assert live.timer.isSingleShot() and live.timer.interval() == PREVIEW_DEBOUNCE_MS == 500
    assert live.timer.isActive()
    n_log = len(project.operation_log)
    assert fire_preview(win)
    assert preview.read_bytes().startswith(b"%PDF")
    assert not [p for p in preview.parent.iterdir() if p.name.endswith(".part")]
    assert len(project.operation_log) == n_log            # not logged
    assert live.last_preview["sha256"] and live.last_preview["written_utc"]
    assert win.live_link_label.text().startswith("Live preview ")


def test_a_redraw_restarts_the_timer(linked):
    win, *_ = linked
    live = win._live_link
    fire_preview(win)
    assert not live.timer.isActive()
    win._show_figure()
    assert live.timer.isActive()


def test_the_timer_fires_after_500_ms(linked, qapp):
    _win, _project, _target, preview, _name = linked
    assert not preview.exists()
    pump(PREVIEW_DEBOUNCE_MS + 300)
    assert preview.is_file()


def test_unchanged_figure_is_not_written_again(linked):
    win, project, _target, _preview, _name = linked
    assert fire_preview(win)
    win._show_figure()
    assert not fire_preview(win)                           # same render inputs
    project.panel.blots[0].protein_label.text = "Tubulin"
    win._show_figure()
    assert fire_preview(win)


def test_missing_preview_file_bypasses_the_dedup(linked):
    win, _project, _target, preview, _name = linked
    assert fire_preview(win)
    preview.unlink()
    win._show_figure()
    assert fire_preview(win)
    assert preview.is_file()


def test_reconnect_bypasses_the_dedup(linked):
    win, _project, _target, _preview, name = linked
    assert fire_preview(win)
    client = Client(name)
    assert fire_preview(win)                               # forced: a client connected
    client.close()
    client = Client(name)                                  # same name again
    assert fire_preview(win)
    client.close()


def test_canvas_change_and_handle_release_each_write_one_preview(linked, qapp):
    win, _project, _target, preview, _name = linked
    fire_preview(win)
    win.set_canvas(nature_canvas(panel_width_mm=89))
    assert fire_preview(win)
    (media,) = box(preview.read_bytes(), b"MediaBox")
    assert media[2] == pytest.approx(cv.mm_to_pt(89), abs=0.01)

    handle = _handle(win)
    handle.begin_drag()
    for mm in (95.1, 104.3, 112.26):
        handle.drag_to(QPointF(cv.mm_to_pt(mm), 50))
    assert not win._live_link.timer.isActive()             # nothing while dragging
    handle.finish_drag()
    qapp.processEvents()
    assert fire_preview(win)
    (media,) = box(preview.read_bytes(), b"MediaBox")
    assert media[2] == pytest.approx(cv.mm_to_pt(112.5), abs=0.01)


def test_failure_goes_to_the_status_bar(linked):
    win, _project, _target, preview, _name = linked
    preview.parent.rmdir()
    assert not fire_preview(win)                           # no dialog (conftest guard)
    assert win.statusBar().currentMessage().startswith("Live preview not written: ")


def test_only_for_the_project_pyblication_opened(linked):
    win, _project, _target, preview, _name = linked
    fire_preview(win)
    other = win.workspace.create_new_project("Other")
    win.open_project_at(str(other))
    preview.unlink()
    win._show_figure()
    assert not fire_preview(win)
    assert not preview.exists()


def test_never_in_read_only_mode(linked):
    win, project, _target, preview, _name = linked
    win._set_read_only(project, True)
    win._show_figure()
    assert not fire_preview(win)
    assert not preview.exists()
    assert win.live_link_label.text() == "Live preview off (read-only)"
    win._set_read_only(project, False)
    assert fire_preview(win)


def test_disconnect_stops_the_preview_keep_still_works(linked):
    win, project, target, _preview, name = linked
    client = Client(name)
    fire_preview(win)
    client.close()
    assert not win._live_link.preview_active
    assert "disconnected" in win.statusBar().currentMessage()
    assert win.live_link_label.text() == "Live preview stopped (Pyblication disconnected)"
    project.panel.blots[0].protein_label.text = "Tubulin"
    win._show_figure()
    assert not win._live_link.timer.isActive()
    win.keep_this_version()
    assert target.is_file() and len(_exports(project)) == 1


# ---------------------------------------------------------------------------
# Preview = Keep, after one edit of each kind
# ---------------------------------------------------------------------------

def _crop(win, project):
    blot = project.panel.blots[0]
    blot.crop.x += 8
    blot.crop.y += 3
    win._on_crop_commit(blot)


def _rotation(win, _project):
    win.prov_rotate_dial.setValue(win.prov_rotate_dial.value() + 50)   # +5°


def _kda_label(win, _project):
    win.mw_label_size_spin.setValue(win.mw_label_size_spin.value() + 4)


def _protein_label(win, _project):
    win.protein_label_combo.setEditText("Tubulin")
    win._on_protein_label_changed()


def _legend_text(win, _project):
    combo = win.legend_tab._upper_row_widgets[0]._cell_combos[0]
    combo.setEditText("Vehicle")
    combo.lineEdit().editingFinished.emit()


def _legend_font(win, _project):
    spin = win.legend_tab._upper_row_widgets[0].font_size_spin
    spin.setValue(spin.value() + 2)


def _outline(win, _project):
    win.border_cb.setChecked(not win.border_cb.isChecked())
    win.border_width_spin.setValue(win.border_width_spin.value() + 2)


def _canvas(win, _project):
    win.set_canvas(nature_canvas(panel_width_mm=120, panel_height_mm=60))


def _handle_release(win, _project):
    win.set_canvas(nature_canvas(panel_width_mm=89))
    fire_preview(win)
    handle = _handle(win)
    handle.begin_drag()
    handle.drag_to(QPointF(cv.mm_to_pt(130.2), 50))
    handle.finish_drag()


EDITS = {
    "crop": _crop, "rotation": _rotation, "kda_label": _kda_label,
    "protein_label": _protein_label, "legend_text": _legend_text,
    "legend_row_font": _legend_font, "outline": _outline, "canvas": _canvas,
    "handle_release": _handle_release,
}


@pytest.mark.parametrize("edit", EDITS.values(), ids=EDITS.keys())
def test_preview_matches_keep_after_each_kind_of_edit(linked, qapp, edit):
    win, project, target, preview, _name = linked
    fire_preview(win)
    before = preview.read_bytes()
    edit(win, project)
    qapp.processEvents()
    assert fire_preview(win), "the edit should schedule a new preview"
    assert not same_pdf(preview.read_bytes(), before), "the edit should change the figure"
    result = win.keep_version(interactive=False)
    assert result.ok, result.detail
    assert same_pdf(preview.read_bytes(), target.read_bytes()), \
        pdf_difference(preview.read_bytes(), target.read_bytes())
    # The Keep regenerated every crop cache: same figure, no redundant preview.
    assert not fire_preview(win)


# ---------------------------------------------------------------------------
# Keep this version
# ---------------------------------------------------------------------------

def test_keep_button_action_and_aliases(linked):
    win, *_ = linked
    assert win.keep_btn.text() == "Keep this version"
    assert win.keep_action.text() == "Keep this version"
    assert win.send_to_pyblication_btn is win.keep_btn
    assert win.send_to_pyblication_action is win.keep_action
    from pysternblot.ui import export_mixin
    assert export_mixin.SendRefused is export_mixin.KeepRefused


def test_the_confirmation_stays_in_the_status_bar(linked):
    win, project, target, _preview, _name = linked
    assert not win.keep_status_label.isVisibleTo(win)
    win.keep_this_version()
    sha = _exports(project)[-1].new_value["sha256"]
    text = win.keep_status_label.text()
    assert text.startswith("Kept ") and text.endswith(f" · blot.pdf · {sha[:8]}…")
    assert win.keep_status_label.isVisibleTo(win)
    assert str(target) in win.keep_status_label.toolTip()
    win.statusBar().showMessage("Something else")
    assert win.keep_status_label.text() == text            # not replaced by messages
    assert win._last_kept == {"sha256": sha, "path": str(target),
                              "timestamp_utc": _exports(project)[-1].timestamp_utc}
