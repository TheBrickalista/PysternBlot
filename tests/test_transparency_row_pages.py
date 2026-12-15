# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, version 3 of the License.

"""Blot transparency pages (transparency.py): lane labels from the panel
legend, the "Captured with" line, the panel style's font, and the per-row
PDF and SVG pages (write_row_pages). The combined PDF's own tests are in
test_blot_transparency.py."""

from __future__ import annotations

import base64
import os
import re
import sys
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import test_blot_transparency as tb
from PySide6.QtCore import QRectF
from PySide6.QtGui import QImage, QPainter, QPdfWriter
from PySide6.QtWidgets import QApplication, QGraphicsTextItem

from pysternblot import transparency as tr
from pysternblot.integrity import build_integrity_report, write_integrity_json
from pysternblot.models import LegendRow, LegendZone
from pysternblot.storage import Workspace, sha256_file
from pysternblot.transparency import (
    AS_ACQUIRED_VIEW,
    CROWDED_LANE_LABELS_NOTE,
    FIGURE_VIEW,
    LANE_LABEL_MIN_PT,
    LANE_LABEL_PT,
    NO_LANE_LABELS_NOTE,
    build_lane_legend,
    build_row_views,
    capture_line,
    figure_reference_base,
    figure_rows,
    row_footer,
    row_page_stem,
    safe_name_part,
    write_blot_transparency_pdf,
    write_row_pages,
)

EXPORTED_UTC = tb.EXPORTED_UTC
LANES = ["Ctrl", "KD", "Ctrl", "KD", "Ctrl", "KD"]


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv)
    return app


@pytest.fixture
def mixed(qapp, tmp_path):
    ws = Workspace(root=tmp_path / "ws")
    ws.ensure()
    project, shas = tb._mixed(ws)
    project.panel.figure_reference = "Fig. 2B"
    return ws, project, shas


def _with_legend(project):
    project.panel.legend.upper_rows = [LegendRow(cells=["siRNA", "Drug"], cell_groups=[1, 2])]
    project.panel.legend.lower_rows = [LegendRow(left="IP:", cells=list(LANES), right="WB")]
    return project


def _report(ws, project, out: Path):
    report = build_integrity_report(project, ws)
    json_path = write_integrity_json(report, out / "r.json")
    return report, sha256_file(str(json_path))


def _write_all(ws, project, out: Path):
    """The combined PDF and the per-row pages, from one report."""
    out.mkdir(exist_ok=True)
    report, json_sha = _report(ws, project, out)
    kw = {"project": project, "workspace": ws, "report": report, "report_json_name": "r.json",
          "report_json_sha256": json_sha, "exported_utc": EXPORTED_UTC}
    write_blot_transparency_pdf(out / "t.pdf", **kw)
    pages = write_row_pages(out, "Fig2B", **kw)
    return report, json_sha, pages


class _Page72:
    """A dry _Page on a 72-dpi PDF writer, for layout (draws nothing)."""

    def __init__(self, tmp_path, family="Arial"):
        self.writer = QPdfWriter(str(tmp_path / "layout.pdf"))
        self.writer.setResolution(72)
        self.painter = QPainter(self.writer)
        self.page = tr._Page(self.painter, self.writer, 842.0, 595.0, family=family, dry=True)

    def close(self):
        self.painter.end()


# ---------------------------------------------------------------------------
# Per-row pages
# ---------------------------------------------------------------------------

class TestRowPages:

    def test_one_pdf_and_one_svg_per_row_named_as_specified(self, mixed, tmp_path):
        ws, project, _ = mixed
        _, _sha, pages = _write_all(ws, project, tmp_path / "out")
        assert [(p.pdf.name, p.svg.name) for p in pages] == [
            ("Fig2B_row1_GAPDH_uncropped.pdf", "Fig2B_row1_GAPDH_uncropped.svg"),
            ("Fig2B_row2_RhoA_uncropped.pdf", "Fig2B_row2_RhoA_uncropped.svg"),
            ("Fig2B_row3_Actin_785nm_uncropped.pdf", "Fig2B_row3_Actin_785nm_uncropped.svg"),
        ]
        assert all(p.pdf.is_file() and p.svg.is_file() for p in pages)
        assert sorted(f.name for f in (tmp_path / "out").iterdir()) == sorted(
            ["r.json", "t.pdf"] + [p.pdf.name for p in pages] + [p.svg.name for p in pages])

    def test_text_and_hashes_as_on_the_combined_pdf(self, mixed, tmp_path):
        ws, project, _ = mixed
        _, json_sha, pages = _write_all(ws, project, tmp_path / "out")
        combined = tb._page_texts(tmp_path / "out" / "t.pdf")
        cite = f"From r.json (integrity report JSON SHA-256 {json_sha}), exported {EXPORTED_UTC}."
        for i, page in enumerate(pages, start=1):
            (pdf_text,) = tb._page_texts(page.pdf)
            for line in combined[i].splitlines():
                assert line in pdf_text, (page.pdf.name, line)
            assert cite in pdf_text and cite not in combined[i]
            sha = page.row.record["source_image"]["sha256"]
            svg = page.svg.read_text(encoding="utf-8")
            texts = [_unescape(t) for t in re.findall(r"<text[^>]*>([^<]*)</text>", svg)]
            assert f"Fig. 2B · row {i} of 3" in " ".join(texts)
            assert f"SHA-256: {sha}" in texts
            assert cite in texts

    def test_pdf_images_lossless_at_their_own_size(self, mixed, tmp_path):
        ws, project, _ = mixed
        _, _sha, pages = _write_all(ws, project, tmp_path / "out")
        for page in pages:
            pdf = page.pdf.read_bytes()
            assert b"DCTDecode" not in pdf
            views = build_row_views(project, ws, page.row)
            assert sorted(tb._pdf_images(pdf)) == sorted(
                (v.image.width(), v.image.height(), tb._rgb_bytes(v.image)) for v in views)

    def test_svg_images_png_at_their_own_size(self, mixed, tmp_path):
        ws, project, _ = mixed
        _, _sha, pages = _write_all(ws, project, tmp_path / "out")
        for page in pages:
            svg = page.svg.read_text(encoding="utf-8")
            assert "image/jpeg" not in svg
            embedded = []
            for kind, data in re.findall(r'xlink:href="data:image/(\w+);base64,([^"]+)"', svg):
                assert kind == "png"
                img = QImage()
                assert img.loadFromData(base64.b64decode(data), "PNG")
                img = img.convertToFormat(QImage.Format_RGB888)
                embedded.append((img.width(), img.height(), tb._rgb_bytes(img)))
            views = build_row_views(project, ws, page.row)
            assert sorted(embedded) == sorted(
                (v.image.width(), v.image.height(), tb._rgb_bytes(v.image)) for v in views)

    def test_pages_log_nothing_and_change_nothing(self, mixed, tmp_path):
        ws, project, _ = mixed
        before = project.model_dump_json()
        _write_all(ws, project, tmp_path / "out")
        assert project.model_dump_json() == before

    def test_no_rows(self, mixed, tmp_path):
        ws, project, _ = mixed
        for blot in project.panel.blots:
            blot.included_in_final = False
        report, sha = _report(ws, project, tmp_path)
        with pytest.raises(ValueError):
            write_row_pages(tmp_path, "Fig2B", project=project, workspace=ws, report=report,
                            report_json_name="r.json", report_json_sha256=sha,
                            exported_utc=EXPORTED_UTC)


def _unescape(text: str) -> str:
    return (text.replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"')
            .replace("&#39;", "'").replace("&amp;", "&").strip())


# ---------------------------------------------------------------------------
# File names
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("text,expected", [
    ("GAPDH", "GAPDH"),
    ("β-actin", "beta-actin"),
    ("GAPDH (total)", "GAPDH_total"),
    ("p-ERK1/2", "p-ERK1_2"),
    ("Café  à  la  crème", "Cafe_a_la_creme"),
    ("TNF-α / IκBα", "TNF-alpha_IkappaBalpha"),
    ("  ..  ", ""),
    ("", ""),
    (None, ""),
    ("x" * 60, "x" * 40),
])
def test_safe_name_part(text, expected):
    assert safe_name_part(text) == expected


@pytest.mark.parametrize("ref,expected", [
    ("Fig. 2B", "Fig2B"),
    ("Fig. S3A", "FigS3A"),
    ("Extended Data Fig. 1", "ExtendedDataFig1"),
    ("Fig. 2B/C", "Fig2B_C"),
    ("", "MyProject"),
    (None, "MyProject"),
    ("...", "MyProject"),
])
def test_figure_reference_base(ref, expected):
    assert figure_reference_base(ref, "MyProject") == expected


def test_row_page_stem_without_protein_or_wavelength(mixed):
    ws, project, _ = mixed
    project.panel.blots[0].protein_label.text = ""
    project.panel.blots[2].channels[0].wavelength_nm = None
    rows = figure_rows(project, build_integrity_report(project, ws))
    assert [row_page_stem("Fig2B", r) for r in rows] == [
        "Fig2B_row1_uncropped", "Fig2B_row2_RhoA_uncropped", "Fig2B_row3_Actin_ch0_uncropped"]


# ---------------------------------------------------------------------------
# Captured with
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("meta,expected", [
    ({"model": "ChemiDoc MP", "imaging_mode": "Chemi Hi Sensitivity", "exposure_s": 12.5},
     "Captured with: ChemiDoc MP, Chemi Hi Sensitivity, exposure 12.5 s"),
    ({"model": "Odyssey CLx"}, "Captured with: Odyssey CLx"),
    ({"exposure_s": 30}, "Captured with: exposure 30 s"),
    ({"exposure_s": "1/60"}, "Captured with: exposure 1/60 s"),
    ({"model": {"weird": 1}}, "Captured with: {'weird': 1}"),
    ({"model": "", "imaging_mode": "  "}, None),
    ({"software": "Image Lab"}, None),
    ({}, None),
    (None, None),
    ("not a dict", None),
])
def test_capture_line(meta, expected):
    assert capture_line({"acquisition_metadata": meta}) == expected


def test_capture_line_in_the_footer_after_the_source_file(mixed, tmp_path):
    ws, project, shas = mixed
    project.assets[shas[0]].acquisition_metadata = {"model": "ChemiDoc MP", "exposure_s": 2}
    report = build_integrity_report(project, ws)
    rows = figure_rows(project, report)
    footer = [t for _s, t in row_footer(rows[0])]
    assert footer[0].startswith("Source file: ")
    assert footer[1] == "Captured with: ChemiDoc MP, exposure 2 s"
    assert footer[2].startswith("SHA-256: ")
    assert not any(t.startswith("Captured with") for _s, t in row_footer(rows[1]))
    _, _sha, pages = _write_all(ws, project, tmp_path / "out")
    assert "Captured with: ChemiDoc MP, exposure 2 s" in tb._page_texts(pages[0].pdf)[0]
    assert "Captured with: ChemiDoc MP, exposure 2 s" in tb._page_texts(tmp_path / "out" / "t.pdf")[1]


# ---------------------------------------------------------------------------
# The panel style's font
# ---------------------------------------------------------------------------

def test_pages_use_the_panel_font(mixed, tmp_path):
    ws, project, _ = mixed
    project.panel.style.font_family = "Times New Roman"
    _, _sha, pages = _write_all(ws, project, tmp_path / "out")
    families = set(re.findall(r'font-family="([^"]*)"', pages[0].svg.read_text(encoding="utf-8")))
    assert families == {"Times New Roman"}
    page = _Page72(tmp_path, family="Times New Roman")
    try:
        font = page.page.font(7.0)
        assert font.family() == "Times New Roman"
        assert font.styleStrategy() & tr.QFont.PreferNoShaping
    finally:
        page.close()


def test_default_font_is_arial(mixed, tmp_path):
    ws, project, _ = mixed
    assert project.panel.style.font_family == "Arial"
    _, _sha, pages = _write_all(ws, project, tmp_path / "out")
    families = set(re.findall(r'font-family="([^"]*)"', pages[0].svg.read_text(encoding="utf-8")))
    assert families == {"Arial"}


# ---------------------------------------------------------------------------
# Lane labels
# ---------------------------------------------------------------------------

def _lane_label_items(legend):
    """The lower row's lane label items, left to right."""
    items = [i for i in legend.scene.items() if isinstance(i, QGraphicsTextItem)
             and i.toPlainText() in ("Ctrl", "KD")]
    return sorted(items, key=lambda i: i.sceneBoundingRect().center().x())


def _views(ws, project):
    report = build_integrity_report(project, ws)
    return [build_row_views(project, ws, row) for row in figure_rows(project, report)]


class TestLaneLabels:

    def test_aligned_on_the_crops_lanes_at_page_level(self, mixed, tmp_path):
        ws, project, _ = mixed
        _with_legend(project)
        page = _Page72(tmp_path)
        try:
            for views in _views(ws, project):
                figure = views[0]
                assert figure.kind == FIGURE_VIEW and figure.lane_crop is not None
                box = QRectF(34, 120, 380, 400)
                layout = tr._view_layout(page.page, figure, box)
                legend = layout.legend
                crop_x, crop_w = figure.lane_crop
                crop_left = layout.ix + crop_x * layout.scale
                assert layout.legend_origin_x == pytest.approx(crop_left)
                lane_w = crop_w * layout.scale / len(LANES)
                items = _lane_label_items(legend)
                assert [i.toPlainText() for i in items] == LANES
                for k, item in enumerate(items):
                    page_cx = layout.legend_origin_x + item.sceneBoundingRect().center().x() * legend.scale
                    assert page_cx == pytest.approx(crop_left + (k + 0.5) * lane_w, abs=0.5)
                # Above the image, inside the box.
                assert layout.iy - tr.LANE_LABEL_GAP_PT - legend.height_pt >= layout.caption_bottom - 0.01
        finally:
            page.close()

    def test_the_crop_matches_the_outline(self, mixed):
        ws, project, _ = mixed
        _with_legend(project)
        for views in _views(ws, project):
            figure = views[0]
            xs = [c.x() for c in figure.crop_corners]
            assert figure.lane_crop == pytest.approx((min(xs), max(xs) - min(xs)))

    def test_as_acquired_only_in_the_figures_orientation(self, mixed):
        ws, project, _ = mixed
        _with_legend(project)
        v1, v2, v3 = _views(ws, project)
        # Row 1: levels differ, orientation is the original one: labels on both.
        assert [v.kind for v in v1] == [FIGURE_VIEW, AS_ACQUIRED_VIEW]
        assert v1[1].lane_crop == pytest.approx(v1[0].lane_crop)
        # Row 2: rotated and flipped: no labels on the as-acquired view.
        assert v2[1].lane_crop is None and v2[1].legend_project is None
        assert v2[1].caption.endswith(
            " Molecular-weight markers and lane labels are shown on the figure view.")
        # Row 3: no as-acquired view, labels on the figure view.
        assert len(v3) == 1 and v3[0].lane_crop is not None

    def test_as_acquired_caption_without_markers(self, mixed):
        ws, project, _ = mixed
        _with_legend(project)
        project.panel.blots[1].overlay_ladder.bands = []
        _v1, v2, _v3 = _views(ws, project)
        assert v2[1].caption.endswith(" Lane labels are shown on the figure view.")

    def test_empty_legend_no_labels_and_a_note(self, mixed, tmp_path):
        ws, project, _ = mixed
        assert not project.panel.legend.upper_rows and not project.panel.legend.lower_rows
        for views in _views(ws, project):
            assert all(v.lane_crop is None for v in views)
            assert NO_LANE_LABELS_NOTE in views[0].notes
            assert all(NO_LANE_LABELS_NOTE not in v.notes for v in views[1:])
        _, _sha, pages = _write_all(ws, project, tmp_path / "out")
        assert NO_LANE_LABELS_NOTE in tb._page_texts(pages[0].pdf)[0]
        _v1, v2, _v3 = _views(ws, project)
        assert v2[1].caption.endswith(" Molecular-weight markers are shown on the figure view.")

    def test_the_legend_zone_plays_no_part(self, mixed, tmp_path):
        ws, project, _ = mixed
        _with_legend(project)
        before = [[(v.lane_crop, v.kind) for v in views] for views in _views(ws, project)]
        for blot in project.panel.blots:
            blot.legend_zone = LegendZone(x=0, y=0, w=50, h=50, show_markers=False)
        after = [[(v.lane_crop, v.kind) for v in views] for views in _views(ws, project)]
        assert after == before

    def test_seven_points_when_the_lanes_allow(self, mixed):
        _ws, project, _ = mixed
        _with_legend(project)
        legend = build_lane_legend(project, 2000.0)
        assert legend.scale * project.panel.style.font_size_pt == pytest.approx(LANE_LABEL_PT)
        assert not legend.crowded

    def test_shrinks_to_fit_the_lanes(self, mixed):
        _ws, project, _ = mixed
        _with_legend(project)
        base = project.panel.style.font_size_pt
        widest = max(w * n for w, n in tr._lane_label_widths(project))
        width = widest * 5.5 / base          # the widest label fits its lane at 5.5 pt
        legend = build_lane_legend(project, width)
        pt = legend.scale * project.panel.style.font_size_pt
        assert pt == pytest.approx(5.5) and not legend.crowded
        for item in _lane_label_items(legend):
            assert item.sceneBoundingRect().width() * legend.scale <= width / len(LANES) + 1e-6

    def test_crowded_below_four_points_with_a_note(self, mixed, tmp_path):
        ws, project, _ = mixed
        _with_legend(project)
        legend = build_lane_legend(project, 20.0)
        assert legend.crowded
        assert legend.scale * project.panel.style.font_size_pt == pytest.approx(LANE_LABEL_MIN_PT)
        project.panel.legend.lower_rows[0].cells = ["A very long lane label"] * 12
        page = _Page72(tmp_path)
        try:
            figure = _views(ws, project)[0][0]
            layout = tr._view_layout(page.page, figure, QRectF(34, 120, 380, 400))
            assert layout.legend.crowded
            assert layout.notes.count(CROWDED_LANE_LABELS_NOTE) == 1
        finally:
            page.close()

    def test_labels_are_text_in_pdf_and_svg(self, mixed, tmp_path):
        ws, project, _ = mixed
        _with_legend(project)
        _, _sha, pages = _write_all(ws, project, tmp_path / "out")
        pdf_text = tb._page_texts(pages[0].pdf)[0]
        for word in ("siRNA", "Drug", "IP:", "WB", "Ctrl", "KD"):
            assert word in pdf_text
        svg_texts = [_unescape(t) for t in re.findall(
            r"<text[^>]*>([^<]*)</text>", pages[0].svg.read_text(encoding="utf-8"))]
        # Row 1 has both views in the figure's orientation: labels on each.
        assert svg_texts.count("Ctrl") == 2 * LANES.count("Ctrl")
        assert svg_texts.count("siRNA") == 2
