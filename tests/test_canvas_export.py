# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only

"""
Exports of a panel with a canvas: the PANEL only (never the page), exactly
panel_width x panel_height mm (the computed height in fit mode):

  - PDF: page (MediaBox, and Qt's TrimBox) exactly the panel, valid xref,
    text at its style pt, lines >= 0.5 pt, each image drawn at
    native px x s pt, embedded TrueType text; no temp file left;
  - the page-box patch (_exact_media_box): succeeds on Qt's output, refuses
    a file it cannot patch exactly, and then nothing is written or logged;
  - SVG: width / height in mm; PNG: panel x dpi pixels, dpi recorded;
  - provenance in export_generated (page, panel with its height mode and
    computed height, scale, images, warnings with stable codes, png_dpi),
    shown in the integrity report;
  - Send to Pyblication writes the same exact panel;
  - without a canvas, export entries keep exactly their 4 keys.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage

from pysternblot import canvas as cv
from pysternblot.integrity import build_integrity_report, write_integrity_html
from pysternblot.ui import export_mixin
from pysternblot.ui.export_mixin import PdfPageBoxError, _exact_media_box

from _canvas_fixtures import (
    box, custom_canvas, effective_sizes, export, nature_canvas, qapp_instance, rich_window,
    xref_is_valid,
)

# A fixed 120 x 60 mm panel on the Nature double-column page (183 x 170 mm).
W_MM, H_MM = 120.0, 60.0


@pytest.fixture(scope="session")
def qapp():
    return qapp_instance()


@pytest.fixture
def on_canvas(qapp, tmp_path):
    win, project = rich_window(tmp_path)
    assert win.set_canvas(nature_canvas(panel_width_mm=W_MM, panel_height_mm=H_MM))
    return win, project


def _exports(project):
    return [e for e in project.operation_log if e.operation == "export_generated"]


def _page_pt():
    return cv.mm_to_pt(W_MM), cv.mm_to_pt(H_MM)


# ---------------------------------------------------------------------------
# PDF
# ---------------------------------------------------------------------------

def test_pdf_page_is_exactly_the_panel(on_canvas, tmp_path):
    win, _project = on_canvas
    dest = tmp_path / "out" / "figure.pdf"
    dest.parent.mkdir()
    _info, critical, _warning = export(win, "export_final_pdf", dest)
    assert not critical.called
    pdf = dest.read_bytes()
    w, h = _page_pt()
    for name in (b"MediaBox", b"TrimBox"):
        (b,) = box(pdf, name)
        assert b[:2] == (0, 0)
        assert b[2] == pytest.approx(w, abs=0.01) and b[3] == pytest.approx(h, abs=0.01)
    assert b"/CropBox" not in pdf
    assert xref_is_valid(pdf)
    assert [p.name for p in dest.parent.iterdir()] == ["figure.pdf"]      # no .part left


def test_fit_panel_exports_its_computed_height(on_canvas, tmp_path):
    win, project = on_canvas
    win.set_canvas(nature_canvas(panel_width_mm=89))
    panel = win._current_figure_panel()
    dest = tmp_path / "fit.pdf"
    export(win, "export_final_pdf", dest)
    (media,) = box(dest.read_bytes(), b"MediaBox")
    assert media[2] == pytest.approx(cv.mm_to_pt(89), abs=0.01)
    assert media[3] == pytest.approx(panel.panel_rect.height(), abs=0.01)
    assert media[3] < cv.mm_to_pt(170) - 1                    # not the page
    (entry,) = _exports(project)
    assert entry.new_value["panel"] == {
        "width_mm": 89.0, "height_mm": None, "height_mode": "fit",
        "computed_height_mm": round(panel.panel_height_mm, 2)}


def test_pdf_text_lines_and_images_at_true_size(on_canvas, tmp_path):
    win, project = on_canvas
    project.panel.style.kda_label_font_size_pt = 6.5
    dest = tmp_path / "figure.pdf"
    export(win, "export_final_pdf", dest)
    pdf = dest.read_bytes()
    texts, widths, images = effective_sizes(pdf)
    assert sorted(set(texts)) == [6.5, 9.0]
    assert widths and min(widths) >= 0.5 - 1e-3              # no 0.24 pt hairlines
    assert 0.5 in widths                                      # borders, markers, underlines
    panel = win._current_figure_panel()
    (ctm,) = images
    assert abs(ctm[0]) == pytest.approx(300 * panel.scale, rel=1e-3)
    assert abs(ctm[3]) == pytest.approx(200 * panel.scale, rel=1e-3)
    assert b"/FontFile2" in pdf and b"/ToUnicode" in pdf
    assert b"/Type3" not in pdf and b"/FontFile3" not in pdf


def test_pdf_logged_with_provenance(on_canvas, tmp_path):
    win, project = on_canvas
    dest = tmp_path / "figure.pdf"
    export(win, "export_final_pdf", dest)
    (entry,) = _exports(project)
    value = entry.new_value
    assert set(value) == {"path", "format", "sha256", "size_bytes",
                          "canvas", "panel", "scale", "images", "warnings"}
    assert value["canvas"] == {"preset": "Nature double column",
                               "page_width_mm": 183.0, "page_height_mm": 170.0}
    assert value["panel"] == {"width_mm": W_MM, "height_mm": H_MM, "height_mode": "fixed",
                              "computed_height_mm": H_MM}
    panel = win._current_figure_panel()
    assert value["scale"] == round(panel.scale, 6)
    (image,) = value["images"]
    assert image["native_px"] == [300, 200]
    assert image["effective_ppi"] == round(72 / panel.scale, 1)
    codes = [w["code"] for w in value["warnings"]]
    assert codes and set(codes) <= set(cv.WARNING_CODES)
    assert all(set(w) == {"code", "message"} for w in value["warnings"])
    on_disk = json.loads((win.workspace.projects_dir / project.project.id / "project.json")
                         .read_text(encoding="utf-8"))
    assert on_disk["operation_log"][-1]["new_value"]["sha256"] == value["sha256"]     # saved


def test_no_canvas_export_entry_is_unchanged(qapp, tmp_path):
    win, project = rich_window(tmp_path)
    for method, name in (("export_final_pdf", "f.pdf"), ("export_final_svg", "f.svg"),
                         ("export_final_png", "f.png")):
        export(win, method, tmp_path / name)
    assert [set(e.new_value) for e in _exports(project)] == [
        {"path", "format", "sha256", "size_bytes"}] * 3


# ---------------------------------------------------------------------------
# The page-box patch
# ---------------------------------------------------------------------------

# As Qt writes them (whole points, six decimals).
_QT_BOX = b"[0 0 519.000000 171.000000]"
_QT_LIKE = (b"%PDF-1.4\n1 0 obj\n<< /Type /Page /MediaBox " + _QT_BOX + b" /TrimBox " + _QT_BOX
            + b" >>\nendobj\n")


def test_exact_media_box_patches_in_place():
    out = _exact_media_box(_QT_LIKE, 518.740157, 170.07874)
    assert len(out) == len(_QT_LIKE)
    assert box(out, b"MediaBox") == [(0, 0, 518.740157, 170.07874)]
    assert box(out, b"TrimBox") == [(0, 0, 518.740157, 170.07874)]
    without_trim = _QT_LIKE.replace(b" /TrimBox " + _QT_BOX, b"")
    assert box(_exact_media_box(without_trim, 518.7, 170.1), b"MediaBox") == [(0, 0, 518.7, 170.1)]


@pytest.mark.parametrize("pdf, reason", [
    (_QT_LIKE + b"2 0 obj << /MediaBox [0 0 10 10] >>", "exactly one /MediaBox"),
    (_QT_LIKE.replace(b"/MediaBox " + _QT_BOX, b""), "exactly one /MediaBox"),
    (_QT_LIKE + b"<< /CropBox [0 0 519 171] >>", "/CropBox"),
    (_QT_LIKE + b"<< /BleedBox [0 0 519 171] /ArtBox [0 0 519 171] >>", "/BleedBox, /ArtBox"),
    (_QT_LIKE.replace(b"/TrimBox " + _QT_BOX, b"/TrimBox [0 0 500 171]"), "differs"),
    (_QT_LIKE + b"<< /TrimBox [0 0 519 171] >>", "at most one /TrimBox"),
    (_QT_LIKE.replace(b"/MediaBox " + _QT_BOX + b" /TrimBox " + _QT_BOX,
                      b"/MediaBox [0 0 519 171]"), "does not fit"),
], ids=["two-media", "no-media", "crop", "bleed-art", "trim-differs", "two-trim", "too-long"])
def test_exact_media_box_refuses(pdf, reason):
    with pytest.raises(PdfPageBoxError, match=re.escape(reason)):
        _exact_media_box(pdf, 518.740157, 170.07874)


def test_refused_page_box_writes_and_logs_nothing(on_canvas, tmp_path, monkeypatch):
    win, project = on_canvas

    def refuse(_pdf, _w, _h):
        raise PdfPageBoxError("Unexpected page boxes in the PDF: /CropBox.")

    monkeypatch.setattr(export_mixin, "_exact_media_box", refuse)
    folder = tmp_path / "out"
    folder.mkdir()
    dest = folder / "figure.pdf"
    log_len = len(project.operation_log)
    _info, critical, _warning = export(win, "export_final_pdf", dest)
    assert critical.called and "/CropBox" in critical.call_args.args[2]
    assert list(folder.iterdir()) == []                      # neither the PDF nor a temp file
    assert len(project.operation_log) == log_len


# ---------------------------------------------------------------------------
# SVG and PNG
# ---------------------------------------------------------------------------

def test_svg_size_in_mm(on_canvas, tmp_path):
    win, project = on_canvas
    dest = tmp_path / "figure.svg"
    _info, critical, _warning = export(win, "export_final_svg", dest)
    assert not critical.called
    head = dest.read_text(encoding="utf-8")[:2000]
    width = float(re.search(r'width="([\d.]+)mm"', head).group(1))
    height = float(re.search(r'height="([\d.]+)mm"', head).group(1))
    assert (width, height) == (pytest.approx(W_MM, abs=0.01), pytest.approx(H_MM, abs=0.01))
    (entry,) = _exports(project)
    assert entry.new_value["panel"]["width_mm"] == W_MM and "png_dpi" not in entry.new_value


def test_png_pixels_and_dpi(on_canvas, tmp_path):
    win, project = on_canvas
    dest = tmp_path / "figure.png"
    _info, critical, _warning = export(win, "export_final_png", dest)
    assert not critical.called
    img = QImage(str(dest))
    assert (img.width(), img.height()) == (round(W_MM / 25.4 * 300), round(H_MM / 25.4 * 300))
    assert img.dotsPerMeterX() == round(300 / 25.4 * 1000)
    (entry,) = _exports(project)
    assert entry.new_value["png_dpi"] == 300


def test_custom_canvas_png_uses_300_dpi(on_canvas, tmp_path):
    win, project = on_canvas
    win.set_canvas(custom_canvas(200, 150, 85, 60))
    dest = tmp_path / "figure.png"
    export(win, "export_final_png", dest)
    img = QImage(str(dest))
    assert img.width() == round(85 / 25.4 * cv.CUSTOM_DPI)
    (entry,) = _exports(project)
    assert entry.new_value["canvas"]["preset"] is None


# ---------------------------------------------------------------------------
# Integrity report and Send to Pyblication
# ---------------------------------------------------------------------------

def test_integrity_report_shows_the_canvas(on_canvas, tmp_path):
    win, project = on_canvas
    dest = tmp_path / "figure.pdf"
    export(win, "export_final_pdf", dest)
    report = build_integrity_report(project, win.workspace)
    assert report["panel"]["canvas"]["panel_width_mm"] == W_MM
    assert report["panel"]["canvas"]["page_width_mm"] == 183.0
    (rec,) = report["exports"]
    assert rec["status"] == "ok"
    assert rec["canvas"]["preset"] == "Nature double column" and rec["warnings"]
    html_path = write_integrity_html(report, tmp_path / "report.html")
    html = html_path.read_text(encoding="utf-8")
    assert "Canvas" in html and "Nature double column" in html
    assert "Page (reference, not exported): 183.0 × 170.0 mm" in html
    assert f"Panel: {W_MM} × {H_MM} mm (fixed)" in html


def test_integrity_report_without_canvas_has_no_canvas_key(qapp, tmp_path):
    win, project = rich_window(tmp_path)
    report = build_integrity_report(project, win.workspace)
    assert "canvas" not in report["panel"]


def test_send_to_pyblication_writes_the_exact_panel(on_canvas, tmp_path):
    win, project = on_canvas
    target = tmp_path / "pyb" / "panels" / "blot.pdf"
    target.parent.mkdir(parents=True)
    win.enable_send_to_pyblication(project.project.id, str(target))
    _info, critical, warning = export(win, "send_to_pyblication", Path("unused"))
    assert not critical.called and not warning.called
    pdf = target.read_bytes()
    (media,) = box(pdf, b"MediaBox")
    assert media[2:] == (pytest.approx(_page_pt()[0], abs=0.01), pytest.approx(_page_pt()[1], abs=0.01))
    assert xref_is_valid(pdf)
    (entry,) = _exports(project)
    assert entry.new_value["panel"]["height_mm"] == H_MM
    assert not [p for p in target.parent.iterdir() if p.name != "blot.pdf"]
