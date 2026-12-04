# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only

"""
The canvas on the Figure tab (MainWindow._decorate_canvas_page,
ui/panel_handle.py):

  - the page (white sheet, grey outline), the shade outside the panel, the
    panel outline and the guides at the publisher's narrower widths are on
    screen only: never in the exported scene or file;
  - the view's Fit (and a canvas change) shows the whole page;
  - drag handles: right edge always, bottom edge only for a fixed height,
    none in read-only mode; a drag moves only the outline and a size tag,
    in 0.5 mm steps; its release is one set_canvas (one log entry, the
    zoom kept), nothing when the size did not change.
"""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, Qt
from PySide6.QtTest import QTest

from pysternblot import canvas as cv
from pysternblot.render import ROLE_KEY
from pysternblot.ui.panel_handle import HEIGHT, WIDTH, snap_mm

from _canvas_fixtures import box, custom_canvas, export, nature_canvas, qapp_instance, rich_window

VIEW_ROLES = {"page_sheet", "panel_shade", "panel_outline", "guide", "guide_label", "panel_handle"}


@pytest.fixture(scope="session")
def qapp():
    return qapp_instance()


@pytest.fixture
def rich(qapp, tmp_path):
    win, project = rich_window(tmp_path)
    win.resize(1200, 900)
    return win, project


def _roles(scene, role):
    return [i for i in scene.items() if i.data(ROLE_KEY) == role]


def _handles(win):
    return {h.axis: h for h in _roles(win.view.scene(), "panel_handle")}


def _canvas_ops(project):
    return [e for e in project.operation_log if e.operation == "canvas_changed"]


def test_page_decorations_are_on_screen_only(rich, tmp_path):
    win, _project = rich
    win.set_canvas(nature_canvas(panel_width_mm=89))
    scene = win.view.scene()
    (sheet,) = _roles(scene, "page_sheet")
    assert sheet.rect() == win._current_figure_panel().page_rect
    assert sheet.brush().color() == Qt.white
    (outline,) = _roles(scene, "panel_outline")
    assert outline.rect() == win._current_figure_panel().panel_rect
    (shade,) = _roles(scene, "panel_shade")
    assert not shade.contains(QPointF(10, 10))                 # inside the panel: clear
    assert shade.contains(QPointF(cv.mm_to_pt(150), 10))       # outside it: shaded

    exported = win._final_panel()
    assert not [i for i in exported.scene.items() if i.data(ROLE_KEY) in VIEW_ROLES]
    dest = tmp_path / "f.pdf"
    export(win, "export_final_pdf", dest)
    (media,) = box(dest.read_bytes(), b"MediaBox")
    assert media[2] == pytest.approx(cv.mm_to_pt(89), abs=0.01)   # the panel, not the page


def test_guides_at_the_publishers_narrower_widths(rich):
    win, _project = rich
    win.set_canvas(nature_canvas(panel_width_mm=89))
    scene = win.view.scene()
    xs = sorted(round(cv.pt_to_mm(g.line().x1()), 3) for g in _roles(scene, "guide"))
    assert xs == [89.0, 120.0, 136.0, 180.0]                   # 183 is the page edge
    labels = {lbl.text(): lbl for lbl in _roles(scene, "guide_label")}
    assert sorted(labels) == ["120 mm", "136 mm", "180 mm", "89 mm"]
    assert labels["89 mm"].toolTip() == "Nature single column"
    # The labels keep the view's fit to the page.
    page = win._current_figure_panel().page_rect
    assert page.adjusted(-1, -1, 1, 1).contains(scene.itemsBoundingRect())
    win.set_canvas(custom_canvas(200, 150, 100))               # no publisher: no guides
    assert _roles(win.view.scene(), "guide") == []


def test_fit_shows_the_whole_page(rich):
    win, _project = rich
    win.set_canvas(nature_canvas(panel_width_mm=89))
    page = win._current_figure_panel().page_rect
    visible = win.view.mapToScene(win.view.viewport().rect()).boundingRect()
    assert visible.adjusted(-1, -1, 1, 1).contains(page)
    win.view.scale(3, 3)
    win.view._leave_fit_mode()
    win.view.fit_scene()                                       # the Fit button / double-click
    visible = win.view.mapToScene(win.view.viewport().rect()).boundingRect()
    assert visible.adjusted(-1, -1, 1, 1).contains(page)


def test_handles(rich):
    win, project = rich
    win.set_canvas(nature_canvas(panel_width_mm=89))
    assert set(_handles(win)) == {WIDTH}                       # fit: no bottom handle
    win.set_canvas(nature_canvas(panel_width_mm=89, panel_height_mm=50))
    handles = _handles(win)
    assert set(handles) == {WIDTH, HEIGHT}
    box_rect = win._current_figure_panel().panel_rect
    assert handles[WIDTH].pos() == QPointF(box_rect.right(), box_rect.center().y())
    assert handles[HEIGHT].pos() == QPointF(box_rect.center().x(), box_rect.bottom())
    win._set_read_only(project, True)
    win._refresh_final_only(fit=False)
    assert _handles(win) == {}


def test_snap():
    assert snap_mm(112.26) == 112.5 and snap_mm(112.24) == 112.0
    assert snap_mm(3) == 10.0 and snap_mm(5000) == 2000.0


def test_drag_moves_the_outline_then_logs_once(rich, qapp):
    win, project = rich
    win.set_canvas(nature_canvas(panel_width_mm=89))
    before = len(_canvas_ops(project))
    win.view.scale(2, 2)
    win.view._leave_fit_mode()
    transform = win.view.transform()
    handle = _handles(win)[WIDTH]
    (outline,) = _roles(win.view.scene(), "panel_outline")
    handle.begin_drag()
    for mm in (95.1, 104.3, 112.26):
        handle.drag_to(QPointF(cv.mm_to_pt(mm), 50))
    assert handle.value_mm == 112.5
    assert outline.rect().width() == pytest.approx(cv.mm_to_pt(112.5))
    assert handle.tag_text() == "112.5 mm · height on release"
    assert len(_canvas_ops(project)) == before                 # nothing logged while dragging
    assert project.panel.canvas.panel_width_mm == 89.0
    handle.finish_drag()
    qapp.processEvents()
    (entry,) = _canvas_ops(project)[before:]
    assert entry.old_value["panel_width_mm"] == 89.0 and entry.new_value["panel_width_mm"] == 112.5
    assert entry.note == "Panel width dragged to 112.5 mm."
    assert project.panel.canvas.panel_width_mm == 112.5
    assert win.view.transform() == transform                   # the zoom is kept


def test_height_drag_and_unchanged_drag(rich, qapp):
    win, project = rich
    win.set_canvas(nature_canvas(panel_width_mm=89, panel_height_mm=50))
    before = len(_canvas_ops(project))
    handle = _handles(win)[HEIGHT]
    assert handle.tag_text() == "50 mm"
    handle.begin_drag()
    handle.drag_to(QPointF(10, cv.mm_to_pt(64.8)))
    handle.finish_drag()
    qapp.processEvents()
    assert project.panel.canvas.panel_height_mm == 65.0
    assert len(_canvas_ops(project)) == before + 1
    handle = _handles(win)[WIDTH]
    handle.begin_drag()
    handle.drag_to(QPointF(cv.mm_to_pt(89.1), 10))              # snaps back to 89
    handle.finish_drag()
    qapp.processEvents()
    assert len(_canvas_ops(project)) == before + 1


def test_mouse_drag_through_the_view(rich, qapp):
    win, project = rich
    win.show()
    win.set_canvas(nature_canvas(panel_width_mm=89))
    qapp.processEvents()
    view = win.view
    handle = _handles(win)[WIDTH]
    start = view.mapFromScene(handle.scenePos())
    end = view.mapFromScene(QPointF(cv.mm_to_pt(120), handle.scenePos().y()))
    vp = view.viewport()
    QTest.mousePress(vp, Qt.LeftButton, Qt.NoModifier, start)
    for i in range(1, 6):
        QTest.mouseMove(vp, start + (end - start) * i / 5)
    QTest.mouseRelease(vp, Qt.LeftButton, Qt.NoModifier, end)
    qapp.processEvents()
    width = project.panel.canvas.panel_width_mm
    assert width == pytest.approx(120, abs=1.0) and width % 0.5 == 0
    assert len(_canvas_ops(project)) == 2
    win.close()


def test_status_line(rich):
    win, _project = rich
    win.set_canvas(nature_canvas(panel_width_mm=89))
    panel = win._current_figure_panel()
    text = win.canvas_status_label.text()
    h = f"{round(panel.panel_height_mm, 1):g}"
    assert text.startswith(f"Nature double column 183 × 170 mm · panel 89 × {h} mm (fit) · images at ")
    assert text.endswith("ppi or more")
