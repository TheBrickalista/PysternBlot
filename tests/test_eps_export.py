# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only

"""
Final-figure EPS (pysternblot/eps_engine.py, export_final_eps):

  - DSC structure: header order and values, %%BoundingBox (rounded outwards)
    and %%HiResBoundingBox equal to the PDF's page (whole points without a
    canvas, the exact panel with one), LanguageLevel 3, one page, %%EOF;
  - text as outlines: no font resource and no font or show operator;
  - images: lossless, at their own pixel size, 8 bits, DeviceGray when grey,
    and the same 8-bit pixels as Qt's PDF engine embeds in the PDF export
    (figure with and without a canvas, and every 16-bit grey level);
  - engine coverage: fill rules, pen cap / join / miter / dashes, cosmetic
    pens, clipping, polylines, source rects, alpha composited onto white;
  - unsupported drawing (opacity, semi-transparent colours, gradients) fails
    the export with a clear message: nothing written, nothing logged;
  - refusals (read-only, empty panel) and logging (export_generated with its
    SHA-256, canvas provenance, integrity report ok then changed);
  - rendering: Ghostscript's rendering of the EPS against Qt's raster of the
    same figure (the PNG export on a canvas), within a tolerance justified in
    _compare. Skipped without `gs`, unless PYSTERNBLOT_REQUIRE_GS=1 (CI).
"""

from __future__ import annotations

import base64
import os
import re
import shutil
import subprocess
import zlib
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import test_pdf_export as tp
from _canvas_fixtures import export, nature_canvas, qapp_instance, rich_window
from PySide6.QtCore import QLineF, QPointF, QRectF, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
)
from PySide6.QtWidgets import QGraphicsScene

from pysternblot import canvas as cv
from pysternblot import render
from pysternblot.eps_engine import EpsPaintDevice, EpsUnsupportedError, image_samples
from pysternblot.integrity import build_integrity_report
from pysternblot.logchain import verify_log_chain
from pysternblot.render import ROLE_KEY, TEXT_ROLES, PanelRender
from pysternblot.storage import sha256_file
from pysternblot.ui import export_mixin
from pysternblot.ui.export_mixin import (
    _PDF_RESOLUTION,
    _figure_painter_setup,
    _figure_size_pt,
    _write_eps,
)

W_MM, H_MM = 120.0, 60.0      # the canvas panel used below (as test_canvas_export)


@pytest.fixture(scope="session")
def qapp():
    return qapp_instance()


# ---------------------------------------------------------------------------
# Reading the files
# ---------------------------------------------------------------------------

_EPS_IMAGE = re.compile(
    r"/(Device\w+) setcolorspace\n<< /ImageType 1 /Width (\d+) /Height (\d+) "
    r"/BitsPerComponent (\d+) .*?>> image\n(.*?~>)", re.DOTALL)


def eps_images(text: str) -> list[tuple[str, int, int, np.ndarray]]:
    """(colour space, width, height, pixels as (h, w, components) uint8) of
    every image in an EPS written by eps_engine."""
    out = []
    for m in _EPS_IMAGE.finditer(text):
        space, w, h, bpc = m.group(1), int(m.group(2)), int(m.group(3)), int(m.group(4))
        assert bpc == 8
        data = zlib.decompress(base64.a85decode(re.sub(r"\s", "", m.group(5))[:-2], adobe=False))
        n = 1 if space == "DeviceGray" else 3
        out.append((space, w, h, np.frombuffer(data, np.uint8).reshape(h, w, n)))
    return out


def pdf_images(pdf: bytes) -> list[tuple[str, int, int, np.ndarray]]:
    """The same for a PDF written by Qt (dictionaries uncompressed, image
    data Flate), as test_blot_transparency reads them."""
    out = []
    for m in re.finditer(rb"<<(?:[^<>]|<<[^<>]*>>)*>>\s*stream\r?\n", pdf):
        d = m.group(0)
        if not re.search(rb"/Subtype\s*/Image\b", d):
            continue
        assert b"/FlateDecode" in d and b"DCTDecode" not in d
        w = int(re.search(rb"/Width (\d+)", d).group(1))
        h = int(re.search(rb"/Height (\d+)", d).group(1))
        space = re.search(rb"/ColorSpace\s*/(\w+)", d).group(1).decode()
        end = pdf.index(b"endstream", m.end())
        data = zlib.decompress(pdf[m.end():end])
        n = 1 if space == "DeviceGray" else 3
        out.append((space, w, h, np.frombuffer(data, np.uint8).reshape(h, w, n)))
    return out


def as_rgb(px: np.ndarray) -> np.ndarray:
    return np.repeat(px, 3, axis=2) if px.shape[2] == 1 else px


def header(text: str) -> list[str]:
    lines = text.split("\n")
    return lines[:lines.index("%%EndComments") + 1]


def dsc(text: str, key: str) -> str:
    (line,) = [ln for ln in header(text) if ln.startswith(f"%%{key}:")]
    return line.split(":", 1)[1].strip()


# PostScript operators that would make the file depend on fonts.
_FONT_TOKENS = re.compile(r"(?<![\w/])(findfont|selectfont|definefont|scalefont|setfont|makefont|"
                          r"show|ashow|widthshow|awidthshow|xshow|yshow|xyshow|kshow|glyphshow|"
                          r"cshow|charpath|FontType|sfnts)(?![\w])")


def code_lines(text: str) -> str:
    """The PostScript program without image data and DSC comments."""
    no_data = re.sub(r">> image\n.*?~>", ">> image", text, flags=re.DOTALL)
    return "\n".join(ln for ln in no_data.split("\n") if not ln.startswith("%"))


# ---------------------------------------------------------------------------
# Figures
# ---------------------------------------------------------------------------

@pytest.fixture
def on_canvas(qapp, tmp_path):
    win, project = rich_window(tmp_path)
    assert win.set_canvas(nature_canvas(panel_width_mm=W_MM, panel_height_mm=H_MM))
    return win, project


def _exports(project):
    return [e for e in project.operation_log if e.operation == "export_generated"]


def _eps(win, dest: Path) -> str:
    _info, critical, _warning = export(win, "export_final_eps", dest)
    assert not critical.called, critical.call_args
    return dest.read_text(encoding="ascii")


# ===========================================================================
# Structure
# ===========================================================================

_HEADER_ORDER = ["BoundingBox", "HiResBoundingBox", "Creator", "Title", "CreationDate",
                 "DocumentData", "LanguageLevel", "Pages", "EndComments"]


def _check_structure(text: str, w_pt: float, h_pt: float, name: str) -> None:
    lines = text.split("\n")
    assert lines[0] == "%!PS-Adobe-3.0 EPSF-3.0"
    keys = [ln[2:].split(":")[0] for ln in header(text)[1:]]
    assert keys == _HEADER_ORDER
    assert dsc(text, "BoundingBox").split() == ["0", "0", str(int(np.ceil(w_pt - 1e-9))),
                                                str(int(np.ceil(h_pt - 1e-9)))]
    hires = [float(v) for v in dsc(text, "HiResBoundingBox").split()]
    assert hires == [0.0, 0.0, pytest.approx(w_pt, abs=1e-6), pytest.approx(h_pt, abs=1e-6)]
    assert dsc(text, "LanguageLevel") == "3"
    assert dsc(text, "Pages") == "1"
    assert dsc(text, "Creator") == f"PysternBlot {export_mixin.__version__}"
    assert dsc(text, "Title") == f"({name})"
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d", dsc(text, "CreationDate"))
    order = ["%%EndComments", "%%BeginProlog", "%%EndProlog", "%%BeginSetup", "%%EndSetup",
             "%%Page: 1 1", "showpage", "%%Trailer", "%%EOF"]
    positions = [lines.index(tag) for tag in order]
    assert positions == sorted(positions)
    assert lines[-2:] == ["%%EOF", ""]
    assert all(ord(c) < 128 for c in text)
    # Outlines only: no font resource, no font or show operator.
    assert "%%BeginResource" not in text and "%%DocumentSuppliedResources" not in text
    assert "%%DocumentNeededResources" not in text
    assert _FONT_TOKENS.findall(code_lines(text)) == []
    assert "DCTDecode" not in text


def test_eps_without_canvas_has_the_pdf_page(qapp, tmp_path):
    win, project, _previews = tp._ecl_window(tmp_path)
    tp._export(win, "export_final_pdf", tmp_path / "figure.pdf")
    tp._export(win, "export_final_eps", tmp_path / "figure.eps")
    text = (tmp_path / "figure.eps").read_text(encoding="ascii")
    (box,) = tp._media_boxes((tmp_path / "figure.pdf").read_bytes())
    assert (box[2], box[3]) == tp._scene_size_pt(win, project)       # whole points
    _check_structure(text, box[2], box[3], "figure.eps")
    assert dsc(text, "BoundingBox") == f"0 0 {int(box[2])} {int(box[3])}"


def test_eps_on_canvas_is_exactly_the_panel(on_canvas, tmp_path):
    win, _project = on_canvas
    text = _eps(win, tmp_path / "panel.eps")
    w, h = cv.mm_to_pt(W_MM), cv.mm_to_pt(H_MM)
    _check_structure(text, w, h, "panel.eps")
    assert dsc(text, "BoundingBox") == f"0 0 {int(np.ceil(w))} {int(np.ceil(h))}"   # outwards


def test_text_is_drawn_as_outlines(on_canvas, tmp_path):
    win, _project = on_canvas
    text = _eps(win, tmp_path / "panel.eps")
    code = code_lines(text)
    # The labels are there as filled paths (curves), and nothing names a font.
    assert code.count(" c\n") > 100 and re.search(r"\nf\*?\n", code)
    assert "Arial" not in text and "Helvetica" not in text


def test_eps_title_escapes_non_ascii(qapp, tmp_path):
    win, _project, _previews = tp._ecl_window(tmp_path)
    tp._export(win, "export_final_eps", tmp_path / "Ab µ(1).eps")
    text = (tmp_path / "Ab µ(1).eps").read_text(encoding="ascii")
    assert dsc(text, "Title") == r"(Ab \302\265\(1\).eps)"


# ===========================================================================
# Images: lossless, own size, 8-bit, the PDF's pixels
# ===========================================================================

def _same_pixels_as_pdf(pdf: bytes, eps: str) -> None:
    p_imgs, e_imgs = pdf_images(pdf), eps_images(eps)
    assert len(p_imgs) == len(e_imgs) >= 1
    for (p_space, pw, ph, p_px), (e_space, ew, eh, e_px) in zip(p_imgs, e_imgs):
        assert (pw, ph) == (ew, eh)                       # own pixel size
        assert np.array_equal(as_rgb(p_px), as_rgb(e_px))  # the same 8-bit pixels
        grey = all(np.array_equal(p_px[:, :, 0], p_px[:, :, i]) for i in range(p_px.shape[2]))
        assert e_space == ("DeviceGray" if grey else "DeviceRGB")


@pytest.mark.parametrize("make", [tp._ecl_window, tp._nir_window], ids=["ecl", "nir_two_channels"])
def test_images_equal_the_pdf_export_without_canvas(qapp, tmp_path, make):
    win, _project, previews = make(tmp_path)
    tp._export(win, "export_final_pdf", tmp_path / "figure.pdf")
    tp._export(win, "export_final_eps", tmp_path / "figure.eps")
    eps = (tmp_path / "figure.eps").read_text(encoding="ascii")
    _same_pixels_as_pdf((tmp_path / "figure.pdf").read_bytes(), eps)
    assert sorted((w, h) for _s, w, h, _p in eps_images(eps)) == tp._native_sizes(previews)


def test_images_equal_the_pdf_export_on_canvas(on_canvas, tmp_path):
    win, _project = on_canvas
    export(win, "export_final_pdf", tmp_path / "panel.pdf")
    eps = _eps(win, tmp_path / "panel.eps")
    _same_pixels_as_pdf((tmp_path / "panel.pdf").read_bytes(), eps)


def _all_grey16() -> QImage:
    """Every 16-bit grey level once (256 x 256, row-major)."""
    values = np.arange(65536, dtype=np.uint16).reshape(256, 256)
    img = QImage(values.tobytes(), 256, 256, 512, QImage.Format_Grayscale16)
    return img.copy()


def _scene_with_pixmap(img: QImage) -> QGraphicsScene:
    scene = QGraphicsScene()
    scene.addPixmap(QPixmap.fromImage(img, Qt.NoFormatConversion))
    return scene


def test_every_16_bit_grey_level_converts_as_in_the_pdf(qapp, tmp_path):
    # The figure's crops are 16-bit grey pixmaps: the EPS must reduce them to
    # 8 bits exactly as Qt's PDF engine does, for every possible value.
    scene = _scene_with_pixmap(_all_grey16())
    rect = scene.itemsBoundingRect()
    pdf_path, eps_path = tmp_path / "g.pdf", tmp_path / "g.eps"
    assert export_mixin._write_scene_pdf(scene, rect, str(pdf_path))
    assert export_mixin._write_scene_eps(scene, rect, str(eps_path))
    eps = eps_path.read_text(encoding="ascii")
    _same_pixels_as_pdf(pdf_path.read_bytes(), eps)
    ((space, _w, _h, px),) = eps_images(eps)
    assert space == "DeviceGray" and len(np.unique(px)) == 256


def _draw(width_pt, height_pt, paint) -> str:
    device = EpsPaintDevice(width_pt, height_pt)
    painter = QPainter(device)
    _figure_painter_setup(painter)
    paint(painter)
    painter.end()
    return device.eps_text(title="t.eps", creator="test")


def test_image_colour_spaces_and_exact_samples(qapp):
    grey8 = QImage(3, 2, QImage.Format_Grayscale8)
    for i, v in enumerate([0, 17, 128, 200, 254, 255]):
        grey8.setPixel(i % 3, i // 3, QColor(v, v, v).rgb())
    colour = QImage(2, 2, QImage.Format_RGB32)
    for (x, y), c in zip([(0, 0), (1, 0), (0, 1), (1, 1)],
                         [QColor(255, 0, 0), QColor(0, 255, 0), QColor(0, 0, 255), QColor(9, 99, 199)]):
        colour.setPixelColor(x, y, c)
    grey_rgb = QImage(2, 1, QImage.Format_RGB32)
    grey_rgb.setPixelColor(0, 0, QColor(40, 40, 40))
    grey_rgb.setPixelColor(1, 0, QColor(220, 220, 220))

    def paint(p):
        p.drawImage(QRectF(0, 0, 30, 20), grey8)
        p.drawImage(QRectF(40, 0, 20, 20), colour)
        p.drawImage(QRectF(70, 0, 20, 10), grey_rgb)

    imgs = eps_images(_draw(100, 30, paint))
    assert [(s, w, h) for s, w, h, _ in imgs] == [
        ("DeviceGray", 3, 2), ("DeviceRGB", 2, 2), ("DeviceGray", 2, 1)]
    assert imgs[0][3][:, :, 0].tolist() == [[0, 17, 128], [200, 254, 255]]
    assert imgs[1][3].tolist() == [[[255, 0, 0], [0, 255, 0]], [[0, 0, 255], [9, 99, 199]]]
    assert imgs[2][3][:, :, 0].tolist() == [[40, 220]]


def test_alpha_is_composited_onto_white(qapp):
    img = QImage(3, 1, QImage.Format_ARGB32)
    img.setPixelColor(0, 0, QColor(0, 0, 0, 0))         # transparent -> white
    img.setPixelColor(1, 0, QColor(0, 0, 0, 255))       # opaque black
    img.setPixelColor(2, 0, QColor(255, 0, 0, 128))     # half red over white
    space, samples = image_samples(img)
    assert space == "DeviceRGB"
    px = np.frombuffer(samples, np.uint8).reshape(1, 3, 3)
    assert px[0, 0].tolist() == [255, 255, 255]
    assert px[0, 1].tolist() == [0, 0, 0]
    assert px[0, 2, 0] == 255 and abs(int(px[0, 2, 1]) - 127) <= 1 and px[0, 2, 1] == px[0, 2, 2]


def test_source_rect_is_honoured(qapp):
    img = QImage(10, 4, QImage.Format_Grayscale8)
    img.fill(90)

    def paint(p):
        p.drawImage(QRectF(10, 10, 20, 8), img, QRectF(2, 1, 5, 2))

    text = _draw(50, 30, paint)
    ((_s, w, h, _px),) = eps_images(text)
    assert (w, h) == (10, 4)                              # the whole image, at its own size
    # Clipped to the target rect; the source rect (2, 1, 5 x 2) maps onto it:
    # 4 user units per pixel, so the image's origin is at (10 - 8, 10 - 4).
    assert "10 10 20 8 rectclip" in text
    assert "2 6 translate 40 16 scale" in text
    assert "/ImageMatrix [10 0 0 4 0 0]" in text


def test_interpolation_follows_the_smooth_pixmap_hint(qapp):
    img = QImage(2, 2, QImage.Format_Grayscale8)
    img.fill(50)

    def paint(p):
        p.setRenderHint(QPainter.SmoothPixmapTransform, False)
        p.drawImage(QRectF(0, 0, 10, 10), img)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        p.drawImage(QRectF(20, 0, 10, 10), img)

    text = _draw(40, 20, paint)
    assert re.findall(r"/Interpolate (\w+)", text) == ["false", "true"]


def test_ascii85_lines_never_start_with_percent(qapp, tmp_path):
    rng = np.random.default_rng(7)
    data = rng.integers(0, 256, (200, 300), dtype=np.uint8)
    img = QImage(data.tobytes(), 300, 200, 300, QImage.Format_Grayscale8).copy()
    text = _draw(100, 80, lambda p: p.drawImage(QRectF(0, 0, 100, 66), img))
    block = re.search(r">> image\n(.*?~>)", text, re.DOTALL).group(1)
    assert not any(line.startswith("%") for line in block.split("\n"))
    ((_s, _w, _h, px),) = eps_images(text)
    assert np.array_equal(px[:, :, 0], data)


# ===========================================================================
# Engine coverage (structural)
# ===========================================================================

def test_paths_lines_pens_and_clips(qapp):
    def paint(p):
        pen = QPen(QColor(10, 20, 30), 2.0, Qt.DashLine, Qt.RoundCap, Qt.MiterJoin)
        pen.setMiterLimit(3.0)
        p.setPen(pen)
        p.drawLine(QLineF(0, 0, 50, 0))
        cosmetic = QPen(Qt.black, 0)
        p.setPen(cosmetic)
        p.drawRect(QRectF(0, 10, 10, 10))
        p.setPen(Qt.NoPen)
        p.setBrush(Qt.black)
        odd = QPainterPath()
        odd.setFillRule(Qt.OddEvenFill)
        odd.addRect(QRectF(20, 10, 10, 10))
        p.drawPath(odd)
        winding = QPainterPath()
        winding.setFillRule(Qt.WindingFill)
        winding.addRect(QRectF(40, 10, 10, 10))
        p.drawPath(winding)
        p.setPen(QPen(Qt.black, 1, Qt.SolidLine, Qt.FlatCap, Qt.BevelJoin))
        p.setBrush(Qt.NoBrush)
        p.drawPolyline(QPolygonF([QPointF(0, 30), QPointF(10, 40), QPointF(20, 30)]))
        p.setClipRect(QRectF(0, 0, 25, 25))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(200, 0, 0))
        p.drawEllipse(QRectF(0, 0, 50, 50))

    text = _draw(60, 60, paint)
    code = code_lines(text)
    assert "0.0392 0.0784 0.1176 rg" in code                    # pen colour
    assert "2 w 1 J 0 j\n3 M\n[8 4] 0 d\nS" in code             # width, cap, join, miter, dashes
    assert "pbDev setmatrix\n1 w 2 J 2 j\nS" in code             # cosmetic: 1 device px
    assert "f*\nQ" in code and "\nf\nQ" in code                  # odd-even and winding fills
    assert "1 w 0 J 2 j\nS" in code                              # polyline: stroke only
    clipped = code[re.search(r"\nW\*?\n", code).start():]           # the clip, then the ellipse
    assert "0.7843 0 0 rg" in clipped
    # Every draw is one gsave ... grestore (the fill-and-stroke ones nest a second).
    assert code.count("\nq\n") == code.count("\nQ\n")


def test_points_and_text_become_paths(qapp):
    def paint(p):
        p.setPen(QPen(Qt.black, 2))
        p.drawPoints([QPointF(5, 5), QPointF(10, 5)])
        p.drawText(QPointF(5, 20), "Text β")

    text = _draw(60, 30, paint)
    assert _FONT_TOKENS.findall(code_lines(text)) == []
    assert code_lines(text).count(" c\n") > 10


# ===========================================================================
# Unsupported drawing fails, clearly
# ===========================================================================

@pytest.mark.parametrize("paint, message", [
    (lambda p: (p.setOpacity(0.5), p.fillRect(QRectF(0, 0, 10, 10), Qt.black)),
     "semi-transparent drawing (opacity 0.50)"),
    (lambda p: p.fillRect(QRectF(0, 0, 10, 10), QColor(0, 0, 0, 128)),
     "semi-transparent fill"),
    (lambda p: (p.setPen(QPen(QColor(0, 0, 0, 100), 1)), p.drawLine(QLineF(0, 0, 9, 9))),
     "semi-transparent line"),
    (lambda p: p.fillRect(QRectF(0, 0, 10, 10), QBrush(QLinearGradient(0, 0, 10, 0))),
     "solid fills only"),
    (lambda p: (p.setCompositionMode(QPainter.CompositionMode_Multiply),
                p.fillRect(QRectF(0, 0, 10, 10), Qt.black)),
     "blend (composition) modes"),
], ids=["opacity", "fill_alpha", "pen_alpha", "gradient", "multiply"])
def test_unsupported_drawing_raises(qapp, paint, message):
    with pytest.raises(EpsUnsupportedError, match=re.escape(message)):
        _draw(20, 20, paint)


def test_semi_transparent_item_fails_the_export(qapp, tmp_path, monkeypatch):
    win, project, _previews = tp._ecl_window(tmp_path)
    real = render.build_panel

    def with_ghost(*args, **kwargs):
        panel = real(*args, **kwargs)
        ghost = panel.scene.addRect(QRectF(0, 0, 20, 20), QPen(Qt.NoPen), QBrush(Qt.black))
        ghost.setOpacity(0.4)
        return panel

    monkeypatch.setattr(export_mixin, "build_panel", with_ghost)
    folder = tmp_path / "out"
    folder.mkdir()
    n_log = len(project.operation_log)
    _info, critical, _warning = export(win, "export_final_eps", folder / "figure.eps")
    critical.assert_called_once()
    msg = critical.call_args.args[-1]
    assert "Could not write EPS" in msg and "opacity 0.40" in msg and "Export PDF or SVG" in msg
    assert list(folder.iterdir()) == []                      # neither the EPS nor a temp file
    assert len(project.operation_log) == n_log


# ===========================================================================
# Refusals, logging, integrity
# ===========================================================================

def test_read_only_project_refuses(qapp, tmp_path):
    win, project, _previews = tp._ecl_window(tmp_path)
    win._set_read_only(project, True)
    dest = tmp_path / "figure.eps"
    info, critical, _warning = export(win, "export_final_eps", dest)
    assert "read-only" in info.call_args.args[-1] and not critical.called
    assert not dest.exists() and _exports(project) == []


def test_empty_panel_refuses(qapp, tmp_path, monkeypatch):
    win, project, _previews = tp._ecl_window(tmp_path)
    monkeypatch.setattr(export_mixin, "build_panel",
                        lambda *a, **k: PanelRender(scene=QGraphicsScene()))
    dest = tmp_path / "figure.eps"
    _info, critical, _warning = export(win, "export_final_eps", dest)
    assert critical.call_args.args[-1] == "Final result scene is empty."
    assert not dest.exists() and _exports(project) == []


def test_unwritable_eps_logs_nothing(qapp, tmp_path):
    win, project, _previews = tp._ecl_window(tmp_path)
    dest = tmp_path / "nope" / "figure.eps"
    _info, critical, _warning = export(win, "export_final_eps", dest)
    assert "Could not write EPS" in critical.call_args.args[-1]
    assert _exports(project) == [] and not dest.exists()


def test_export_is_logged_with_its_hash_and_saved(qapp, tmp_path):
    win, project, _previews = tp._ecl_window(tmp_path)
    dest = tmp_path / "figure"                                 # suffix added
    info, critical, _warning = export(win, "export_final_eps", dest)
    assert not critical.called
    dest = dest.with_suffix(".eps")
    (entry,) = _exports(project)
    assert entry.field == "final_eps" and entry.target_type == "export"
    assert entry.new_value == {"path": str(dest), "format": "eps", "sha256": sha256_file(str(dest)),
                               "size_bytes": dest.stat().st_size}
    assert entry.new_value["sha256"][:12] in info.call_args.args[-1]
    assert verify_log_chain(project).status == "ok"
    on_disk = (win.workspace.projects_dir / project.project.id / "project.json").read_text(encoding="utf-8")
    assert entry.new_value["sha256"] in on_disk                # saved


def test_canvas_export_records_its_provenance(on_canvas, tmp_path):
    win, project = on_canvas
    _eps(win, tmp_path / "panel.eps")
    (entry,) = _exports(project)
    value = entry.new_value
    assert value["format"] == "eps"
    assert {"canvas", "panel", "scale", "images", "warnings"} <= set(value)
    assert "png_dpi" not in value
    assert value["panel"]["width_mm"] == W_MM


def test_integrity_report_ok_then_changed(qapp, tmp_path):
    win, project, _previews = tp._ecl_window(tmp_path)
    dest = tmp_path / "figure.eps"
    tp._export(win, "export_final_eps", dest)
    (rec,) = build_integrity_report(project, win.workspace)["exports"]
    assert rec["status"] == "ok" and rec["format"] == "eps"
    data = bytearray(dest.read_bytes())
    data[-10] ^= 0x01
    dest.write_bytes(bytes(data))
    (rec,) = build_integrity_report(project, win.workspace)["exports"]
    assert rec["status"] == "changed"


def test_button_runs_the_export(qapp, tmp_path):
    from pysternblot.ui import export_dialog

    win, project, _previews = tp._ecl_window(tmp_path)
    dest = tmp_path / "button.eps"

    def click_eps(dlg):
        button = dlg.entry_buttons[export_dialog.JOURNAL_FIGURE]["eps"]
        assert button.text() == "Export EPS…"
        button.click()
        return dlg.result()

    with patch.object(export_dialog.ExportDialog, "exec", click_eps), \
         patch.object(export_dialog, "load_last_purpose", return_value=None), \
         patch.object(export_dialog, "save_last_purpose"), \
         patch.object(export_mixin.QFileDialog, "getSaveFileName", return_value=(str(dest), "")), \
         patch.object(export_mixin.QMessageBox, "information"), \
         patch.object(export_mixin.QMessageBox, "critical") as critical, \
         patch.object(export_mixin.QMessageBox, "warning"):
        win.export_btn.click()
    assert not critical.called and dest.exists()
    assert [e.new_value["format"] for e in _exports(project)] == ["eps"]


# ===========================================================================
# Rendering with Ghostscript
# ===========================================================================

def _gs() -> str:
    gs = shutil.which("gs")
    if gs is None:
        if os.environ.get("PYSTERNBLOT_REQUIRE_GS") == "1":
            pytest.fail("Ghostscript (gs) is required (PYSTERNBLOT_REQUIRE_GS=1) but not found")
        pytest.skip("Ghostscript (gs) not installed")
    return gs


def gs_render(eps: Path, dpi: int) -> np.ndarray:
    """Ghostscript's rendering of an EPS (cropped to its BoundingBox) or a
    PDF, as luminance (h, w) float."""
    out = eps.with_suffix(f".gs{dpi}.png")
    subprocess.run([_gs(), "-q", "-dSAFER", "-dBATCH", "-dNOPAUSE", "-dEPSCrop",
                    "-sDEVICE=png16m", f"-r{dpi}", "-dTextAlphaBits=4", "-dGraphicsAlphaBits=4",
                    f"-sOutputFile={out}", str(eps)], check=True, timeout=120)
    return luminance(QImage(str(out)))


def luminance(img: QImage) -> np.ndarray:
    rgb = img.convertToFormat(QImage.Format_RGB888)
    h, w, bpl = rgb.height(), rgb.width(), rgb.bytesPerLine()
    a = np.frombuffer(rgb.constBits(), np.uint8, count=rgb.sizeInBytes()).reshape(h, bpl)[:, :w * 3]
    a = a.reshape(h, w, 3).astype(np.float64)
    return a @ np.array([0.299, 0.587, 0.114])


def qt_raster(scene, source: QRectF, w_pt: float, h_pt: float, dpi: int) -> np.ndarray:
    """Qt's raster of the scene's source rect on a w_pt x h_pt page at dpi,
    white background, with the PDF / EPS painter (so cosmetic pens are one
    _PDF_RESOLUTION device pixel wide, as in the PDF and EPS)."""
    assert dpi == _PDF_RESOLUTION
    img = QImage(int(np.ceil(w_pt * dpi / 72 - 1e-9)), int(np.ceil(h_pt * dpi / 72 - 1e-9)),
                 QImage.Format_RGB32)
    img.fill(Qt.white)
    painter = QPainter(img)
    painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
    _figure_painter_setup(painter)
    scene.render(painter, QRectF(0, 0, source.width(), source.height()), source)
    painter.end()
    return luminance(img)


# Tolerance (luminance, 0-255), calibrated with Ghostscript 10.08 against
# Qt 6.11's raster engine (macOS; see _compare for why each bound holds):
#   correct renders:  mean |d| 0.33-1.39, pixels failing the neighbourhood
#                     test: 0 for every margin >= 8 (1 at margin 0);
#   broken renders:   a missing protein label 450 pixels, a missing kDa
#                     label 6481, a 1 pt shift right 13932 / down 12000 (at
#                     margin 24; still >= 400 at margin 48).
MEAN_ABS_MAX = 2.0
NEIGHBOURHOOD_MARGIN = 24


def _local_range(a: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(min, max) over each pixel's 3 x 3 neighbourhood."""
    h, w = a.shape
    pad = np.pad(a, 1, mode="edge")
    windows = np.stack([pad[dy:dy + h, dx:dx + w] for dy in range(3) for dx in range(3)])
    return windows.min(axis=0), windows.max(axis=0)


def _compare(rendered: np.ndarray, ref: np.ndarray, top_offset: int = 0) -> dict:
    """How far Ghostscript's rendering of an EPS is from a reference raster of
    the same figure, aligned at their top-left corners (gs crops to the
    integer %%BoundingBox, so its page can be up to 1 pt taller:
    `top_offset` rows of white at the top are skipped).

    Two correct rasterisations of one drawing differ only along edges: by
    anti-aliasing coverage (Qt's exact area coverage vs gs's 4-bit alpha),
    by glyph hinting (Qt rasterises hinted glyphs, the EPS carries Qt's
    outlines) and by where each snaps a thin line (up to one device pixel;
    1/dpi inch). So a pixel FAILS only if its value lies outside the other
    image's 3 x 3 neighbourhood range by more than NEIGHBOURHOOD_MARGIN, in
    both directions: no shift of at most one pixel explains it. A correct
    file has no failing pixel; a missing, extra or moved object fails many
    (a moved one by more than a pixel, as 1 pt is 4 pixels at 300 dpi).
    The mean |difference| is a coarse guard on top (a missing label alone
    hardly moves it, so it is not the test)."""
    g = rendered[top_offset:]
    h, w = min(g.shape[0], ref.shape[0]), min(g.shape[1], ref.shape[1])
    g, r = g[:h, :w], ref[:h, :w]
    t = NEIGHBOURHOOD_MARGIN
    r_min, r_max = _local_range(r)
    g_min, g_max = _local_range(g)
    failing = (((g < r_min - t) | (g > r_max + t))
               & ((r < g_min - t) | (r > g_max + t)))
    return {"mean_abs": float(np.abs(g - r).mean()), "failing": int(failing.sum()), "size": (h, w)}


def _within_tolerance(m: dict) -> bool:
    return m["failing"] == 0 and m["mean_abs"] <= MEAN_ABS_MAX


def _top_offset(gs_lum: np.ndarray, h_pt: float, dpi: int) -> int:
    expected = int(np.ceil(h_pt * dpi / 72 - 1e-9))
    return max(0, gs_lum.shape[0] - expected)


def _canvas_figure(on_canvas, tmp_path):
    win, project = on_canvas
    eps_path = tmp_path / "panel.eps"
    _eps(win, eps_path)
    png_path = tmp_path / "panel.png"
    export(win, "export_final_png", png_path)
    dpi = _exports(project)[-1].new_value["png_dpi"]
    return win, project, eps_path, png_path, dpi


def test_gs_canvas_figure_matches_the_png_export(on_canvas, tmp_path):
    _gs()
    _win, _project, eps_path, png_path, dpi = _canvas_figure(on_canvas, tmp_path)
    g = gs_render(eps_path, dpi)
    ref = luminance(QImage(str(png_path)))
    m = _compare(g, ref, _top_offset(g, cv.mm_to_pt(H_MM), dpi))
    print("canvas vs PNG export:", m)
    assert _within_tolerance(m), m


def test_gs_figure_without_canvas_matches_qt(qapp, tmp_path):
    _gs()
    win, project = rich_window(tmp_path)
    eps_path = tmp_path / "figure.eps"
    _eps(win, eps_path)
    panel = render.build_panel(project, win.workspace.root)
    rect = panel.export_rect
    w_pt, h_pt = _figure_size_pt(rect)
    g = gs_render(eps_path, _PDF_RESOLUTION)
    ref = qt_raster(panel.scene, rect, w_pt, h_pt, _PDF_RESOLUTION)
    m = _compare(g, ref, _top_offset(g, h_pt, _PDF_RESOLUTION))
    print("no canvas vs Qt raster:", m)
    assert _within_tolerance(m), m


def _engine_scene() -> QGraphicsScene:
    scene = QGraphicsScene()
    dash = QPen(QColor(30, 60, 90), 2.0, Qt.DashDotLine, Qt.RoundCap, Qt.RoundJoin)
    scene.addLine(QLineF(10, 10, 190, 10), dash)
    scene.addRect(QRectF(10, 20, 40, 30), QPen(Qt.black, 0))                 # cosmetic
    scene.addRect(QRectF(60, 20, 40, 30), QPen(Qt.darkRed, 3, Qt.SolidLine, Qt.SquareCap, Qt.MiterJoin),
                  QBrush(QColor(250, 200, 100)))
    ring = QPainterPath()
    ring.setFillRule(Qt.OddEvenFill)
    ring.addEllipse(QRectF(110, 20, 40, 40))
    ring.addEllipse(QRectF(120, 30, 20, 20))
    scene.addPath(ring, QPen(Qt.NoPen), QBrush(QColor(0, 100, 200)))
    poly = scene.addPolygon(QPolygonF([QPointF(160, 20), QPointF(190, 60), QPointF(160, 60)]),
                            QPen(Qt.black, 1), QBrush(Qt.darkGreen))
    poly.setRotation(5)
    clipper = scene.addRect(QRectF(10, 60, 60, 30), QPen(Qt.NoPen))
    clipper.setFlag(clipper.GraphicsItemFlag.ItemClipsChildrenToShape)
    inner = scene.addEllipse(QRectF(0, 0, 100, 60), QPen(Qt.NoPen), QBrush(QColor(120, 120, 120)))
    inner.setParentItem(clipper)
    inner.setPos(-10, 50)
    t = scene.addText("Outlines 50 kDa")
    t.setPos(80, 65)
    return scene


def test_gs_engine_drawing_matches_the_pdf(qapp, tmp_path):
    # Against Ghostscript's rendering of Qt's own PDF of the same scene: Qt's
    # raster engine fits dashes to round and square caps differently from
    # PostScript and PDF (the EPS writes the very dash array Qt's PDF engine
    # writes), so the PDF, not the raster, is the reference for dashes.
    _gs()
    scene = _engine_scene()
    rect = QRectF(0, 0, 200, 100)
    eps_path, pdf_path = tmp_path / "engine.eps", tmp_path / "engine.pdf"
    assert _write_eps(scene, rect, 200, 100, str(eps_path))
    assert export_mixin._write_scene_pdf(scene, rect, str(pdf_path))
    m = _compare(gs_render(eps_path, _PDF_RESOLUTION), gs_render(pdf_path, _PDF_RESOLUTION))
    print("engine scene vs gs(PDF):", m)
    assert _within_tolerance(m), m


# Sensitivity controls: the comparison must catch a missing label and a
# 1 pt shift, so passing it means something.

def test_gs_comparison_catches_a_missing_label(on_canvas, tmp_path):
    _gs()
    win, project, _eps_path, png_path, dpi = _canvas_figure(on_canvas, tmp_path)
    panel = render.build_panel(project, win.workspace.root)
    (label,) = [i for i in panel.scene.items() if i.data(ROLE_KEY) == "protein_label"]
    assert TEXT_ROLES["protein_label"]
    panel.scene.removeItem(label)
    box = panel.export_rect
    broken = tmp_path / "missing_label.eps"
    assert _write_eps(panel.scene, box, box.width(), box.height(), str(broken))
    g = gs_render(broken, dpi)
    m = _compare(g, luminance(QImage(str(png_path))), _top_offset(g, box.height(), dpi))
    print("missing label:", m)
    assert not _within_tolerance(m), m


def test_gs_comparison_catches_a_1pt_shift(on_canvas, tmp_path):
    _gs()
    win, project, _eps_path, png_path, dpi = _canvas_figure(on_canvas, tmp_path)
    panel = render.build_panel(project, win.workspace.root)
    box = panel.export_rect
    shifted = tmp_path / "shifted.eps"
    assert _write_eps(panel.scene, box.translated(1.0, 0.0), box.width(), box.height(), str(shifted))
    g = gs_render(shifted, dpi)
    m = _compare(g, luminance(QImage(str(png_path))), _top_offset(g, box.height(), dpi))
    print("1 pt shift:", m)
    assert not _within_tolerance(m), m
