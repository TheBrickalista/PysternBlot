# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only

"""
Canvas layout (render.build_panel with panel.canvas, canvas.py):

  - the layout fills the PANEL (panel_width_mm, at the page's top-left), not
    the page: fixed pt parts (label columns sized from their text, gaps,
    legend rows, fonts, lines) plus every image scaled by one factor s;
    fit to content: s from the panel width, the height follows; fixed
    height: s = min(width, height);
  - crops keep their relative scales and are never resampled (native
    pixmaps, scaled items); content aligned top-left, inside the page;
  - each image's effective ppi = 72 / (pt per native pixel);
  - each warning code fires on a crafted case, and only then;
  - without a canvas, nothing about the layout changes (no page, no s).
"""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QGraphicsPixmapItem, QGraphicsTextItem

from pysternblot import canvas as cv
from pysternblot import render
from pysternblot.models import Blot, Canvas, CanvasPreset
from pysternblot.render import TRUE_SIZE, build_panel, effective_pt

from _canvas_fixtures import custom_canvas, nature_canvas, qapp_instance, rich_window
from test_licor_marker_channels import _write_asset

EPS = 1e-3


@pytest.fixture(scope="session")
def qapp():
    return qapp_instance()


@pytest.fixture
def rich(qapp, tmp_path):
    return rich_window(tmp_path)


def _layout(win, project, canvas):
    project.panel.canvas = canvas
    return build_panel(project, win.workspace.root)


def _images(scene):
    return sorted((i for i in scene.items() if isinstance(i, QGraphicsPixmapItem)),
                  key=lambda i: i.pos().y())


def _codes(panel):
    return [w.code for w in panel.warnings]


# ---------------------------------------------------------------------------
# Without a canvas
# ---------------------------------------------------------------------------

def test_no_canvas_has_no_page(rich):
    win, project = rich
    panel = build_panel(project, win.workspace.root)
    assert panel.canvas is None and panel.page_rect is None and panel.scale is None
    assert panel.images == [] and panel.warnings == []
    assert panel.export_rect == panel.scene.itemsBoundingRect()
    (img,) = _images(panel.scene)
    # As before: image column at x0 + ladder column (20 + 60), drawn 1:1.
    assert (img.pos().x(), img.scale()) == (80.0, 1.0)


# ---------------------------------------------------------------------------
# Scale, fit and alignment
# ---------------------------------------------------------------------------

def test_fit_panel_fills_its_width_and_takes_the_content_height(rich):
    win, project = rich
    panel = _layout(win, project, nature_canvas(panel_width_mm=89))     # 89 mm on a 183 mm page
    page, box = panel.page_rect, panel.panel_rect
    assert (page.width(), page.height()) == pytest.approx((cv.mm_to_pt(183), cv.mm_to_pt(170)))
    assert (box.x(), box.y()) == (0.0, 0.0)                    # the page's top-left
    assert box.width() == pytest.approx(cv.mm_to_pt(89))
    assert panel.export_rect == box
    bbox = panel.scene.itemsBoundingRect()
    assert box.adjusted(-EPS, -EPS, EPS, EPS).contains(bbox)
    # Width-limited: the content reaches the panel's right margin ...
    assert bbox.right() == pytest.approx(box.right() - TRUE_SIZE.margin, abs=0.05)
    # ... and the panel ends one margin below it.
    assert box.bottom() == pytest.approx(bbox.bottom() + TRUE_SIZE.margin, abs=1e-6)
    assert panel.panel_height_mm == pytest.approx(cv.pt_to_mm(box.height()))


def test_scale_follows_the_panel_not_the_page(rich):
    win, project = rich
    narrow = _layout(win, project, nature_canvas(panel_width_mm=89))
    full = _layout(win, project, nature_canvas())                       # panel = page width
    assert full.scale > 2 * narrow.scale > 0
    assert full.panel_rect.height() > narrow.panel_rect.height()
    # A narrower page with the same panel lays out identically.
    single = _layout(win, project, nature_canvas("Nature single column", panel_width_mm=89))
    assert single.scale == pytest.approx(narrow.scale)
    assert single.panel_rect == narrow.panel_rect


def test_fixed_height_is_height_limited(rich):
    win, project = rich
    fit = _layout(win, project, nature_canvas(panel_width_mm=120))
    panel = _layout(win, project, nature_canvas(panel_width_mm=120, panel_height_mm=30))
    assert panel.scale < fit.scale
    box = panel.panel_rect
    assert (box.width(), box.height()) == pytest.approx((cv.mm_to_pt(120), cv.mm_to_pt(30)))
    bbox = panel.scene.itemsBoundingRect()
    assert box.adjusted(-EPS, -EPS, EPS, EPS).contains(bbox)
    assert bbox.bottom() == pytest.approx(box.bottom() - TRUE_SIZE.margin, abs=0.5)
    assert bbox.right() < box.right() - 10                    # spare space at the right
    # A tall fixed panel is width-limited, with spare space at the bottom.
    tall = _layout(win, project, nature_canvas(panel_width_mm=120, panel_height_mm=150))
    assert tall.scale == pytest.approx(fit.scale)
    assert tall.panel_rect.height() == pytest.approx(cv.mm_to_pt(150))


def test_content_is_aligned_top_left(rich):
    win, project = rich
    for canvas in (nature_canvas(panel_width_mm=89), nature_canvas(panel_height_mm=40)):
        bbox = _layout(win, project, canvas).scene.itemsBoundingRect()
        assert bbox.left() == pytest.approx(TRUE_SIZE.margin, abs=0.05)
        assert bbox.top() == pytest.approx(TRUE_SIZE.margin, abs=0.05)


def test_pixels_are_never_resampled(rich):
    win, project = rich
    panel = _layout(win, project, nature_canvas())
    (img,) = _images(panel.scene)
    assert (img.pixmap().width(), img.pixmap().height()) == (300, 200)   # native
    assert img.scale() == pytest.approx(panel.scale)
    (placed,) = panel.images
    assert placed.pt_per_pixel == pytest.approx(panel.scale)
    assert placed.effective_ppi == pytest.approx(72.0 / panel.scale)
    assert (placed.native_w, placed.native_h) == (300, 200)


def test_left_column_fits_the_kda_labels(rich):
    win, project = rich
    panel = _layout(win, project, nature_canvas())
    left, right = render._canvas_columns(project, render._render_rows(project), TRUE_SIZE)
    (img,) = _images(panel.scene)
    assert img.pos().x() == pytest.approx(TRUE_SIZE.margin + left)
    labels = [i for i in panel.scene.items()
              if isinstance(i, QGraphicsTextItem) and i.toPlainText().endswith(" kDa")]
    assert labels
    assert min(i.sceneBoundingRect().left() for i in labels) >= TRUE_SIZE.margin - EPS
    assert right > 0


def test_relative_scales_between_crops_are_kept(rich, monkeypatch):
    win, project = rich
    first = project.panel.blots[0]
    second = Blot.model_validate({**first.model_dump(), "id": "b2",
                                  "asset_sha256": _write_asset(win.workspace.root, 20000)})
    project.panel.blots.append(second)
    project.panel.layout.order.append("b2")
    monkeypatch.setattr(render, "blot_display_scale",
                        lambda _p, blot: 1.0 if blot.id == first.id else 0.5)
    panel = _layout(win, project, nature_canvas())
    top, bottom = _images(panel.scene)
    assert top.scale() == pytest.approx(panel.scale)
    assert bottom.scale() == pytest.approx(0.5 * panel.scale)
    ppis = {im.blot_id: im.effective_ppi for im in panel.images}
    assert ppis["b2"] == pytest.approx(2 * ppis[first.id])


def test_fonts_and_lines_are_at_true_size(rich):
    win, project = rich
    project.panel.style.kda_label_font_size_pt = 6.5
    panel = _layout(win, project, nature_canvas())
    sizes = {effective_pt(i) for i in panel.scene.items() if isinstance(i, QGraphicsTextItem)}
    assert sizes == {6.5, 9.0}
    for item in panel.scene.items():
        role = item.data(render.ROLE_KEY)
        if role in render.LINE_ROLES:
            assert not item.pen().isCosmetic()
            assert item.pen().widthF() == {"border": 0.5, "marker": 0.5,
                                           "marker_highlight": 1.0, "underline": 0.5}[role]


# ---------------------------------------------------------------------------
# Warnings
# ---------------------------------------------------------------------------

def test_low_ppi(rich):
    win, project = rich
    assert cv.LOW_PPI in _codes(_layout(win, project, nature_canvas()))   # 300 px over ~170 mm
    # The same crop over a 10 mm panel: well above 300 ppi.
    assert cv.LOW_PPI not in _codes(_layout(win, project, custom_canvas(100, 100, 30)))


def test_too_wide_is_the_panel_against_the_page(rich):
    win, project = rich
    assert cv.TOO_WIDE not in _codes(_layout(win, project, nature_canvas(panel_width_mm=183)))
    panel = _layout(win, project, nature_canvas("Nature single column", panel_width_mm=120))
    (warning,) = [w for w in panel.warnings if w.code == cv.TOO_WIDE]
    assert "120 mm" in warning.message and "89 mm" in warning.message


def test_too_tall_against_the_page_and_the_preset(rich):
    win, project = rich
    assert cv.TOO_TALL not in _codes(_layout(win, project, nature_canvas(panel_height_mm=170)))
    panel = _layout(win, project, nature_canvas(panel_height_mm=171))
    (warning,) = [w for w in panel.warnings if w.code == cv.TOO_TALL]
    assert "the page (170 mm)" in warning.message
    # Fit mode: the computed height counts (a full-width panel on a short page).
    short = custom_canvas(183, 30)
    fit = _layout(win, project, short)
    assert fit.panel_height_mm > 30 and cv.TOO_TALL in _codes(fit)


def test_too_tall_names_the_preset_limit_when_the_page_differs():
    preset = CanvasPreset(name="J", publisher="P", width_mm=80, max_height_mm=100, dpi=300,
                          font_size_pt=7, min_line_pt=0.25)
    canvas = Canvas(preset=preset, page_width_mm=80, page_height_mm=200, panel_width_mm=80)
    (w,) = cv.canvas_warnings(canvas, panel_height_mm=150)
    assert w.code == cv.TOO_TALL and "100 mm maximum height of J" in w.message
    assert "the page" not in w.message


def test_content_overflow(rich):
    win, project = rich
    panel = _layout(win, project, custom_canvas(100, 100, 10, 10))     # 24 pt kDa labels
    assert cv.CONTENT_OVERFLOW in _codes(panel)
    (warning,) = [w for w in panel.warnings if w.code == cv.CONTENT_OVERFLOW]
    assert "10 × 10 mm panel" in warning.message
    assert panel.scale >= render.MIN_CANVAS_SCALE
    assert (panel.panel_rect.width(), panel.panel_rect.height()) == pytest.approx(
        (cv.mm_to_pt(10), cv.mm_to_pt(10)))                     # the panel stays W x H
    fit = _layout(win, project, custom_canvas(100, 100, 10))   # fit mode: only the width limits
    (warning,) = [w for w in fit.warnings if w.code == cv.CONTENT_OVERFLOW]
    assert "10 mm wide panel" in warning.message
    assert cv.CONTENT_OVERFLOW not in _codes(_layout(win, project, nature_canvas()))


def test_font_out_of_range(rich):
    win, project = rich
    project.panel.style.kda_label_font_size_pt = 7
    project.panel.style.font_size_pt = 9                        # Nature: 5-7 pt
    panel = _layout(win, project, nature_canvas())
    (warning,) = [w for w in panel.warnings if w.code == cv.FONT_OUT_OF_RANGE]
    assert "9 pt" in warning.message and "kDa" not in warning.message
    project.panel.style.font_size_pt = 7
    assert cv.FONT_OUT_OF_RANGE not in _codes(_layout(win, project, nature_canvas()))


def test_line_too_thin(rich):
    win, project = rich
    assert cv.LINE_TOO_THIN not in _codes(_layout(win, project, nature_canvas()))
    panel = _layout(win, project, nature_canvas(min_line_pt=0.75))
    (warning,) = [w for w in panel.warnings if w.code == cv.LINE_TOO_THIN]
    assert "image borders 0.5 pt" in warning.message


def test_custom_page_has_no_journal_rules(rich):
    win, project = rich
    project.panel.style.font_size_pt = 30
    panel = _layout(win, project, custom_canvas(900, 900, 300))
    assert set(_codes(panel)) <= {cv.LOW_PPI}


def test_warning_codes_are_stable():
    assert cv.WARNING_CODES == ("low_ppi", "too_tall", "too_wide", "content_overflow",
                                "font_out_of_range", "line_too_thin")


def test_canvas_warnings_pure():
    preset = CanvasPreset(name="J", publisher="P", width_mm=80, max_height_mm=100, dpi=600,
                          font_size_pt=7, font_min_pt=6, font_max_pt=8, min_line_pt=0.5)
    canvas = Canvas(preset=preset, page_width_mm=80, page_height_mm=100, panel_width_mm=90)
    img = cv.PlacedImage("b1", None, 100, 100, 72 / 500)        # 500 ppi
    out = cv.canvas_warnings(canvas, panel_height_mm=120, images=[img],
                             fonts=[("legend text", 5.0)], lines=[("image borders", 0.25)],
                             overflow_mm=(95, 130))
    assert [w.code for w in out] == list(cv.WARNING_CODES)
    assert out[0].as_dict() == {"code": "low_ppi", "message": out[0].message}
    custom = Canvas(page_width_mm=90, page_height_mm=120, panel_width_mm=90)
    assert [w.code for w in cv.canvas_warnings(custom, images=[img])] == []       # 500 >= 300
    slow = cv.PlacedImage("b1", None, 100, 100, 72 / 200)
    assert [w.code for w in cv.canvas_warnings(custom, images=[slow])] == ["low_ppi"]


def test_status_text():
    canvas = nature_canvas(panel_width_mm=89)
    assert cv.describe(canvas, 47.31) == "Nature double column 183 × 170 mm · panel 89 × 47.3 mm (fit)"
    fixed = custom_canvas(200, 150, 100, 60)
    assert cv.describe(fixed) == "Custom 200 × 150 mm · panel 100 × 60 mm (fixed)"
    assert cv.describe(None) == "No canvas"
