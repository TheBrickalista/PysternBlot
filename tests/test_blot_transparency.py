# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only

"""
Blot transparency PDF (transparency.py, export_mixin.export_blot_transparency):

  - one cover page, then one page per figure row (included ECL blots and
    included NIR channels), in the figure's order; the cover lists what is
    not in the figure;
  - page text (figure reference, rows, file names, SHA-256 values) matches
    the assets and the report records; the cover cites the SHA-256 of the
    report JSON written alongside;
  - the figure view's crop rectangle is the stored effective crop (scene
    level); the "as acquired" view appears exactly when the levels are not
    the defaults or a rotation or flip is set, and its outline is the
    displayed crop mapped back to the source;
  - images are embedded losslessly at their own pixel size; the overlay is
    multiplied, not drawn opaque;
  - export_generated entries (hash-verified) for the PDF and its report,
    "ok" then "changed"; figure-reference edits logged; refusals.
"""

from __future__ import annotations

import json
import math
import os
import re
import sys
import zlib
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pytest
import tifffile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).parent))

from PySide6.QtWidgets import QApplication, QDialog
from test_source_export import _minimal_ladder, _minimal_project, _write_asset

from pysternblot.integrity import (
    build_integrity_report,
    collect_exports,
    write_integrity_json,
)
from pysternblot.models import (
    AssetEntry,
    Blot,
    BlotChannel,
    Crop,
    CropTemplate,
    DisplaySettings,
    LadderBandAssignment,
    OverlayLadder,
    ProteinLabel,
)
from pysternblot.physical_scale import native_crop_size
from pysternblot.storage import Workspace, sha256_file
from pysternblot.transparency import (
    AS_ACQUIRED_VIEW,
    FIGURE_VIEW,
    RowDisplay,
    build_row_views,
    excluded_items,
    figure_rows,
    provenance_scene,
    scene_crop_rect,
    write_blot_transparency_pdf,
)
from pysternblot.ui import export_mixin as export_mixin_module
from pysternblot.ui import project_io_mixin

ROOT = Path(__file__).resolve().parent.parent
CHEMI = ROOT / "examples" / "Chemi_16.tif"
RHOA = ROOT / "tests" / "rhoa 20260220_131003_Ch_Chemi.tif"
IRLONG = ROOT / "tests" / "20260507-142651-[IRlong].tif"
IRSHORT = ROOT / "tests" / "20260507-142651-[IRshort].tif"
EXPORTED_UTC = "2026-12-14T10:00:00+00:00"


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication(sys.argv)


# ---------------------------------------------------------------------------
# The mixed project
# ---------------------------------------------------------------------------

def _mixed(ws: Workspace):
    """blot_01: ECL, non-default levels, markers (one hidden from the figure).
    blot_02: ECL, 7° + horizontal flip, default levels, one marker.
    blot_03: NIR, ch0 included (inverted, default levels), ch1 excluded.
    blot_04: ECL, not included in the final figure."""
    files = [CHEMI, RHOA, IRLONG, IRSHORT]
    shas = [_write_asset(ws.root, f.read_bytes(), ".tif") for f in files]
    assets = {s: AssetEntry(sha256=s, stored_original_path=str(ws.asset_original_file(s)),
                            original_source_path=str(f)) for s, f in zip(shas, files)}
    blots = [
        Blot(id="blot_01", asset_sha256=shas[0], crop=Crop(x=300, y=400, w=400, h=150),
             ladder=_minimal_ladder(), protein_label=ProteinLabel(text="GAPDH"),
             antibody_name="anti-GAPDH", display_name="Membrane 1",
             display=DisplaySettings(levels_black=500, levels_white=30000, levels_gamma=1.2),
             overlay_ladder=OverlayLadder(marker_set_id="none", bands=[
                 LadderBandAssignment(y_px=420, kda=55),
                 LadderBandAssignment(y_px=500, kda=36),
                 LadderBandAssignment(y_px=600, kda=25, show_in_final=False)])),
        Blot(id="blot_02", asset_sha256=shas[1], crop=Crop(x=250, y=700, w=400, h=150),
             ladder=_minimal_ladder(), protein_label=ProteinLabel(text="RhoA"),
             display=DisplaySettings(rotation_deg=7.0, flip_horizontal=True),
             overlay_ladder=OverlayLadder(marker_set_id="none", bands=[
                 LadderBandAssignment(y_px=750, kda=21)])),
        Blot(id="blot_03", asset_sha256=shas[2], crop=Crop(x=500, y=900, w=400, h=150),
             ladder=_minimal_ladder(), protein_label=ProteinLabel(text="NIR"),
             modality="nir_fluorescence", display_name="Membrane 3",
             channels=[
                 BlotChannel(channel_index=0, asset_sha256=shas[2], wavelength_nm=785,
                             protein_label=ProteinLabel(text="Actin"),
                             display=DisplaySettings(invert=True)),
                 BlotChannel(channel_index=1, asset_sha256=shas[3], wavelength_nm=685,
                             included_in_final=False),
             ]),
        Blot(id="blot_04", asset_sha256=shas[0], crop=Crop(x=0, y=0, w=400, h=150),
             ladder=_minimal_ladder(), protein_label=ProteinLabel(text="Spare"),
             included_in_final=False),
    ]
    project = _minimal_project(blots, assets=assets)
    project.panel.crop_template = CropTemplate(w=400.0, h=150.0)
    return project, shas


@pytest.fixture
def mixed(qapp, tmp_path):
    ws = Workspace(root=tmp_path / "ws")
    ws.ensure()
    project, shas = _mixed(ws)
    return ws, project, shas


def _write(ws, project, out: Path, figure_reference="Fig. 2B"):
    project.panel.figure_reference = figure_reference
    report = build_integrity_report(project, ws)
    json_path = write_integrity_json(report, out / "r.json")
    pages = write_blot_transparency_pdf(
        out / "t.pdf", project=project, workspace=ws, report=report,
        report_json_name="r.json", report_json_sha256=sha256_file(str(json_path)),
        exported_utc=EXPORTED_UTC)
    return report, pages


def _page_texts(path: Path) -> list[str]:
    from PySide6.QtPdf import QPdfDocument
    doc = QPdfDocument()
    doc.load(str(path))
    texts = [doc.getAllText(i).text() for i in range(doc.pageCount())]
    doc.close()
    return texts


def _pdf_images(pdf: bytes) -> list[tuple[int, int, bytes]]:
    """(width, height, decoded bytes) of every image XObject (Qt writes
    object dictionaries uncompressed and image data Flate-compressed)."""
    out = []
    for m in re.finditer(rb"<<(?:[^<>]|<<[^<>]*>>)*>>\s*stream\r?\n", pdf):
        d = m.group(0)
        if not re.search(rb"/Subtype\s*/Image\b", d):
            continue
        assert b"/FlateDecode" in d and b"DCTDecode" not in d
        w = int(re.search(rb"/Width (\d+)", d).group(1))
        h = int(re.search(rb"/Height (\d+)", d).group(1))
        end = pdf.index(b"endstream", m.end())
        out.append((w, h, zlib.decompress(pdf[m.end():end])))
    return out


def _rgb_bytes(img) -> bytes:
    w, h, bpl = img.width(), img.height(), img.bytesPerLine()
    arr = np.frombuffer(img.constBits(), np.uint8, count=img.sizeInBytes()).reshape(h, bpl)
    return arr[:, :w * 3].tobytes()


# ---------------------------------------------------------------------------
# Rows, exclusions, the view rule
# ---------------------------------------------------------------------------

class TestRows:

    def test_rows_follow_the_figure_and_exclusions_are_named(self, mixed):
        ws, project, _ = mixed
        rows = figure_rows(project, build_integrity_report(project, ws))
        assert [(r.number, r.total, r.blot.id, r.channel.channel_index if r.channel else None)
                for r in rows] == [(1, 3, "blot_01", None), (2, 3, "blot_02", None),
                                   (3, 3, "blot_03", 0)]
        assert rows[2].record["channel_index"] == 0
        assert excluded_items(project) == [
            "Membrane 3 (blot_03) ch1 · 685 nm: not included in the final figure",
            "blot_04: not included in the final figure",
        ]

    def test_blot_missing_from_the_layout_is_named(self, mixed):
        _ws, project, _ = mixed
        project.panel.layout.order = ["blot_01", "blot_03"]
        assert "blot_02: not in the figure layout" in excluded_items(project)

    @pytest.mark.parametrize("change, expected", [
        ({}, False),
        ({"black": 1}, True),
        ({"white": 65534}, True),
        ({"gamma": 1.2}, True),
        ({"rotation_deg": 7.0}, True),
        ({"rotation_deg": 360.0}, False),
        ({"flip_h": True}, True),
        ({"flip_v": True}, True),
        ({"invert": True}, False),                       # invert alone: one view
        ({"white": 255, "full_scale": 255}, False),      # 8-bit defaults
        ({"white": 65535, "full_scale": 255}, True),
    ])
    def test_as_acquired_rule(self, change, expected):
        values = {"black": 0, "white": 65535, "gamma": 1.0, "invert": False,
                  "rotation_deg": 0.0, "flip_h": False, "flip_v": False, "full_scale": 65535}
        values.update(change)
        assert RowDisplay(**values).needs_as_acquired is expected


# ---------------------------------------------------------------------------
# Views
# ---------------------------------------------------------------------------

class TestViews:

    def test_views_per_row(self, mixed):
        ws, project, _ = mixed
        rows = figure_rows(project, build_integrity_report(project, ws))
        v1, v2, v3 = (build_row_views(project, ws, r) for r in rows)

        # Non-default levels, original orientation: two views, markers on both
        # (the figure's own bands: show_in_final=False left out).
        assert [v.kind for v in v1] == [FIGURE_VIEW, AS_ACQUIRED_VIEW]
        assert [lab for _y, lab, _h in v1[0].markers] == ["55 kDa", "36 kDa"]
        assert v1[1].markers == v1[0].markers

        # 7° + flip, default levels: two views; markers on the figure view only.
        assert [v.kind for v in v2] == [FIGURE_VIEW, AS_ACQUIRED_VIEW]
        assert [lab for _y, lab, _h in v2[0].markers] == ["21 kDa"]
        assert v2[1].markers == []
        assert "Molecular-weight markers are shown on the figure view." in v2[1].caption
        assert any("source corners outside the frame are not shown; see the as-acquired view"
                   in n for n in v2[0].notes)
        assert v2[1].caption.startswith(
            "As acquired: full source, linear levels (0–65535, γ=1), original orientation")

        # Default levels, no rotation, no flip (inverted only): one view.
        assert [v.kind for v in v3] == [FIGURE_VIEW]
        assert "No molecular-weight markers are assigned for this row." in v3[0].notes

    def test_figure_view_crop_is_the_stored_effective_crop(self, mixed):
        """Scene level: the crop rectangle of each page's figure scene."""
        ws, project, _ = mixed
        for row in figure_rows(project, build_integrity_report(project, ws)):
            idx = row.channel.channel_index if row.channel is not None else -1
            crop = row.blot.get_channel_crop(idx)
            nw, nh = native_crop_size(project, row.blot)
            r = scene_crop_rect(provenance_scene(project, ws, row))
            assert (r.x(), r.y(), r.width(), r.height()) == (crop.x, crop.y, nw, nh)
            view = build_row_views(project, ws, row)[0]
            assert [(p.x(), p.y()) for p in view.crop_corners] == \
                [(crop.x, crop.y), (crop.x + nw, crop.y), (crop.x + nw, crop.y + nh),
                 (crop.x, crop.y + nh)]

    def test_as_acquired_outline_is_the_displayed_crop_mapped_back(self, mixed):
        """7° + horizontal flip: the quadrilateral's corners equal an
        independent inverse mapping (undo the flip, rotate back about the
        image centre)."""
        ws, project, _ = mixed
        row = figure_rows(project, build_integrity_report(project, ws))[1]
        view = build_row_views(project, ws, row)[1]
        iw, ih = view.image.width(), view.image.height()
        src = tifffile.imread(ws.asset_original_file(row.blot.asset_sha256))
        assert (ih, iw) == src.shape[:2]                     # full source, unrotated
        x, y, w, h = 250, 700, 400, 150
        t = math.radians(7.0)
        cx, cy = iw / 2, ih / 2
        expected = []
        for X, Y in ((x, y), (x + w, y), (x + w, y + h), (x, y + h)):
            X = iw - X                                       # undo the horizontal flip
            dx, dy = X - cx, Y - cy
            expected.append((math.cos(t) * dx - math.sin(t) * dy + cx,
                             math.sin(t) * dx + math.cos(t) * dy + cy))
        for p, (ex, ey) in zip(view.crop_corners, expected):
            assert p.x() == pytest.approx(ex, abs=1e-9) and p.y() == pytest.approx(ey, abs=1e-9)

    def test_outside_the_source_is_grey_on_the_page_only(self, mixed):
        """7° + flip: the figure view's corner pixels (the renderer's
        out-of-source fill) are #d9d9d9 on the page; the renderer itself
        still draws them black; the as-acquired view has none."""
        from pysternblot.transparency import _composite
        ws, project, _ = mixed
        row = figure_rows(project, build_integrity_report(project, ws))[1]
        figure, as_acquired = build_row_views(project, ws, row)
        img = figure.image
        w, h = img.width(), img.height()
        corners = [(0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)]
        for x, y in corners:
            assert img.pixelColor(x, y).name() == "#d9d9d9"
        assert img.pixelColor(w // 2, h // 2).name() != "#d9d9d9"
        assert any(n.endswith("Grey: outside the source image.") for n in figure.notes)
        scene_image = _composite(provenance_scene(project, ws, row))
        for x, y in corners:
            assert scene_image.pixelColor(x, y).name() == "#000000"   # the figure renderer
        a = as_acquired.image
        assert all(a.pixelColor(x, y).name() != "#d9d9d9"
                   for x, y in [(0, 0), (a.width() - 1, a.height() - 1)])

    def test_views_change_nothing_and_log_nothing(self, mixed):
        ws, project, _ = mixed
        before = project.model_dump_json()
        for row in figure_rows(project, build_integrity_report(project, ws)):
            build_row_views(project, ws, row)
        assert project.model_dump_json() == before

    def test_overlay_is_multiplied_not_opaque(self, qapp, tmp_path):
        ws = Workspace(root=tmp_path / "ws")
        ws.ensure()
        membrane = np.full((120, 160), 20000, dtype=np.uint16)
        overlay = np.full((120, 160), 60000, dtype=np.uint16)
        overlay[50:60, :] = 1000                              # a dark marker band
        sha = _write_asset(ws.root, _tiff(membrane), ".tif")
        osha = _write_asset(ws.root, _tiff(overlay), ".tif")
        blot = Blot(id="b", asset_sha256=sha, overlay_asset_sha256=osha,
                    crop=Crop(x=0, y=0, w=100, h=50), ladder=_minimal_ladder(),
                    protein_label=ProteinLabel(text="X"),
                    display=DisplaySettings(overlay_levels_black=0, overlay_levels_white=60000,
                                            overlay_invert=False))
        assets = {s: AssetEntry(sha256=s, stored_original_path=str(ws.asset_original_file(s)))
                  for s in (sha, osha)}
        project = _minimal_project([blot], assets=assets)
        project.panel.crop_template = CropTemplate(w=100.0, h=50.0)
        row = figure_rows(project, build_integrity_report(project, ws))[0]
        with_overlay = build_row_views(project, ws, row)[0].image
        blot.display.overlay_visible = False
        without = build_row_views(project, ws, row)[0].image
        # Off the band the membrane shows through unchanged (white overlay);
        # in the band it is darkened. An opaque overlay would be white.
        assert with_overlay.pixelColor(80, 20) == without.pixelColor(80, 20)
        assert without.pixelColor(80, 20).red() < 250
        assert with_overlay.pixelColor(80, 55).red() < without.pixelColor(80, 55).red() // 2


def _tiff(arr) -> bytes:
    import io
    buf = io.BytesIO()
    tifffile.imwrite(buf, arr)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# The PDF
# ---------------------------------------------------------------------------

class TestPdf:

    def test_pages_and_text_match_the_report(self, mixed, tmp_path):
        ws, project, shas = mixed
        report, pages = _write(ws, project, tmp_path)
        texts = _page_texts(tmp_path / "t.pdf")
        assert pages == len(texts) == 1 + 3                   # cover + 2 ECL + 1 NIR channel

        cover = texts[0]
        assert "Blot transparency" in cover and "Figure reference: Fig. 2B" in cover
        assert f"Integrity report JSON SHA-256: {sha256_file(str(tmp_path / 'r.json'))}" in cover
        assert f"Integrity report schema: {report['schema']}" in cover
        assert f"Exported (UTC): {EXPORTED_UTC}" in cover
        assert "Membrane 3 (blot_03) ch1 · 685 nm: not included in the final figure" in cover
        assert "blot_04: not included in the final figure" in cover
        assert "Page 4: row 3 of 3 · Membrane 3 · Actin · ch0 · 785 nm" in cover
        assert "No molecular-weight markers assigned: row(s) 3." in cover

        records = {r["blot_id"]: r for r in report["blots"]}
        expected = [
            ("Membrane 1", records["blot_01"]["source_image"], CHEMI, shas[0]),
            ("blot_02", records["blot_02"]["source_image"], RHOA, shas[1]),
            ("Membrane 3", records["blot_03"]["channels"][0]["source_image"], IRLONG, shas[2]),
        ]
        for i, (name, src, file, sha) in enumerate(expected, start=1):
            text = texts[i]
            assert text.startswith(f"Fig. 2B · row {i} of 3 · {name}")
            assert src["sha256"] == sha
            assert f"SHA-256: {sha}" in text
            assert f"Source file: {file.name} (stored as {src['filename']})" in text
        assert "Channel: ch0 · 785 nm" in texts[3]
        assert "Crop (region cut): x=300, y=400, 400 × 150 px" in texts[1]
        assert "Rotation: 7° (flipped horizontally)" in texts[2]
        assert "Levels: 500–30000, γ=1.2" in texts[1]
        sat = records["blot_02"]["source_image"]["saturation_crop_region"]
        assert sat["saturated_count"] == 0
        assert (f"Crop-region saturation: none (max {sat['max_value']:,} of "
                f"{sat['full_scale']:,})") in texts[2]
        assert "None." not in "".join(texts)

    def test_markers_and_captions_on_the_pages(self, mixed, tmp_path):
        ws, project, _ = mixed
        _write(ws, project, tmp_path)
        _cover, p1, p2, p3 = _page_texts(tmp_path / "t.pdf")
        assert p1.count("55 kDa") == 2 and p1.count("36 kDa") == 2 and "25 kDa" not in p1
        assert p2.count("21 kDa") == 1
        assert "As acquired: full source" in p1 and "As acquired: full source" in p2
        assert "As acquired" not in p3
        assert "see the as-acquired view" in p2

    def test_images_are_embedded_losslessly_at_their_own_size(self, mixed, tmp_path):
        ws, project, _ = mixed
        report, _ = _write(ws, project, tmp_path)
        pdf = (tmp_path / "t.pdf").read_bytes()
        assert b"DCTDecode" not in pdf
        embedded = sorted(_pdf_images(pdf))
        views = [v for row in figure_rows(project, report) for v in build_row_views(project, ws, row)]
        assert len(embedded) == len(views) == 5
        assert embedded == sorted((v.image.width(), v.image.height(), _rgb_bytes(v.image))
                                  for v in views)

    def test_no_figure_reference(self, mixed, tmp_path):
        ws, project, _ = mixed
        _write(ws, project, tmp_path, figure_reference=None)
        texts = _page_texts(tmp_path / "t.pdf")
        assert "Figure reference: not set" in texts[0]
        assert texts[1].startswith("Figure reference not set · row 1 of 3")

    def test_ecl_records_carry_the_native_crop(self, mixed):
        ws, project, _ = mixed
        record = build_integrity_report(project, ws)["blots"][0]
        nw, nh = native_crop_size(project, project.panel.blots[0])
        assert record["operations"]["native_crop_px"] == {"w": round(nw), "h": round(nh)}


# ---------------------------------------------------------------------------
# The export: logging, saving, refusals
# ---------------------------------------------------------------------------

def _window(ws, project):
    from pysternblot.ui.main_window import MainWindow
    path = ws.save_project(project)
    win = MainWindow(ws)
    win.current_project = ws.load_project(str(path))
    return win, path


def _run(win, folder, *, figure_reference="Fig. 2B", sources=False):
    with patch.object(export_mixin_module.QMessageBox, "information") as info, \
         patch.object(export_mixin_module.QMessageBox, "critical") as critical:
        result = win._run_blot_transparency_export(figure_reference, folder, sources)
    assert not critical.called, critical.call_args
    info.assert_called_once()
    return result


def _exports(project):
    return [e for e in project.operation_log if e.operation == "export_generated"]


class TestExport:

    def test_writes_logs_and_saves(self, mixed, tmp_path):
        ws, project, _ = mixed
        win, path = _window(ws, project)
        out = tmp_path / "out"
        out.mkdir()
        result = _run(win, out)
        project = win.current_project

        refs = [e for e in project.operation_log if e.operation == "figure_reference_changed"]
        assert [(e.old_value, e.new_value) for e in refs] == [(None, "Fig. 2B")]
        entries = _exports(project)
        assert [e.new_value["format"] for e in entries] == \
            ["integrity_report_json", "integrity_report_html", "blot_transparency_pdf"]
        assert project.operation_log.index(refs[0]) < project.operation_log.index(entries[0])
        for e in entries:
            assert e.new_value["sha256"] == sha256_file(e.new_value["path"])
        assert entries[2].new_value["path"] == str(result["pdf"])
        assert result["pages"] == 4

        report = json.loads(result["json"].read_text())
        assert report["panel"]["figure_reference"] == "Fig. 2B"
        cover = _page_texts(result["pdf"])[0]
        assert f"Integrity report JSON SHA-256: {sha256_file(str(result['json']))}" in cover
        assert f"Integrity report exported with this PDF: {result['json'].name}" in cover

        saved = json.loads(path.read_text())
        assert [e["new_value"]["format"] for e in saved["operation_log"]
                if e["operation"] == "export_generated"] == \
            ["integrity_report_json", "integrity_report_html", "blot_transparency_pdf"]

        status = {r["format"]: r["status"] for r in collect_exports(project)}
        assert status["blot_transparency_pdf"] == "ok"
        with open(result["pdf"], "ab") as f:
            f.write(b"\n% edited")
        status = {r["format"]: r["status"] for r in collect_exports(project)}
        assert status["blot_transparency_pdf"] == "changed"

        # A later report lists the PDF (format shown in the exports table).
        later = build_integrity_report(project, ws)
        assert any(r["format"] == "blot_transparency_pdf" and r["status"] == "changed"
                   for r in later["exports"])

    def test_unchanged_figure_reference_logs_nothing(self, mixed, tmp_path):
        ws, project, _ = mixed
        project.panel.figure_reference = "Fig. 2B"
        win, _path = _window(ws, project)
        out = tmp_path / "out"
        out.mkdir()
        _run(win, out, figure_reference=" Fig. 2B ")
        assert not [e for e in win.current_project.operation_log
                    if e.operation == "figure_reference_changed"]

    def test_source_files_of_included_rows_only(self, mixed, tmp_path):
        ws, project, shas = mixed
        win, _path = _window(ws, project)
        out = tmp_path / "out"
        out.mkdir()
        result = _run(win, out, sources=True)
        entries = [e for e in win.current_project.operation_log
                   if e.operation == "source_asset_exported"]
        assert [(e.target_id, e.asset_sha256) for e in entries] == \
            [("blot_01", shas[0]), ("blot_02", shas[1]), ("blot_03", shas[2])]
        assert len(result["sources"]) == 3
        for e in entries:
            assert sha256_file(e.new_value) == e.asset_sha256

    def test_refusals(self, mixed, tmp_path):
        ws, project, _ = mixed
        win, _path = _window(ws, project)

        # export_mixin and project_io_mixin share one QMessageBox class:
        # one patch sees both the read-only refusal and the export's own.
        assert export_mixin_module.QMessageBox is project_io_mixin.QMessageBox

        def attempt() -> str:
            with patch.object(export_mixin_module.QMessageBox, "information") as info, \
                 patch.object(export_mixin_module, "BlotTransparencyDialog") as dialog:
                win.export_blot_transparency()
            assert not dialog.called
            info.assert_called_once()
            return info.call_args.args[2]

        win._set_read_only(win.current_project, True)
        assert "read-only" in attempt()
        win._set_read_only(win.current_project, False)

        for blot in win.current_project.panel.blots:
            blot.included_in_final = False
        assert "No blot or channel is included" in attempt()

        win.current_project.panel.blots = []
        assert "no blots" in attempt()
        assert not _exports(win.current_project)

    def test_dialog_and_one_overwrite_confirmation(self, mixed, tmp_path):
        ws, project, _ = mixed
        win, _path = _window(ws, project)
        out = tmp_path / "out"
        out.mkdir()

        class FakeDialog:
            def __init__(self, parent, figure_reference=""):
                assert figure_reference == (win.current_project.panel.figure_reference or "")

            def exec(self):
                return QDialog.Accepted

            def values(self):
                return "Fig. 3", str(out), False

        def export(answer):
            with patch.object(export_mixin_module, "BlotTransparencyDialog", FakeDialog), \
                 patch.object(export_mixin_module.QMessageBox, "information"), \
                 patch.object(export_mixin_module.QMessageBox, "question",
                              return_value=answer) as question:
                win.export_blot_transparency()
            return question

        question = export(export_mixin_module.QMessageBox.Yes)
        assert not question.called                       # nothing to replace yet
        n = len(win.current_project.operation_log)
        pdf = next(out.glob("*_blot_transparency.pdf"))
        before = pdf.read_bytes()

        question = export(export_mixin_module.QMessageBox.No)
        question.assert_called_once()                    # one question for all three files
        assert question.call_args.args[2].count("_blot_transparency") == 3
        assert len(win.current_project.operation_log) == n and pdf.read_bytes() == before

        export(export_mixin_module.QMessageBox.Yes)
        assert len(_exports(win.current_project)) == 6


# ---------------------------------------------------------------------------
# Saturation wording ("none (max … of …)") and the shared validity mask
# ---------------------------------------------------------------------------

class TestWording:

    def _sat(self, saturated, solid, max_value=11429, full_scale=65535):
        return {"max_value": max_value, "full_scale": full_scale,
                "saturated_count": saturated, "solid_saturated_count": solid,
                "total_pixels": 1000, "assessable": True}

    def test_no_saturation_gives_the_evidence(self):
        from pysternblot.integrity import _saturation_crop_message, _saturation_message
        assert _saturation_message(self._sat(0, 0)) == ("clean", "none (max 11,429 of 65,535)")
        assert _saturation_crop_message(self._sat(0, 0, max_value=200, full_scale=255)) == \
            ("clean", "none (max 200 of 255)")
        assert _saturation_message(self._sat(0, 0, full_scale=None)) == \
            ("clean", "none (max 11,429)")

    def test_every_other_case_is_unchanged(self):
        from pysternblot.integrity import _saturation_crop_message, _saturation_message
        assert _saturation_message(None) == \
            ("not_assessed", "Not assessed (imported by an earlier version).")
        assert _saturation_message(self._sat(3, 0)) == \
            ("dust", "3 isolated pixel(s) (no solid regions).")
        assert _saturation_message(self._sat(40, 9)) == \
            ("warning", "40 saturated pixel(s), 9 in solid regions.")
        assert _saturation_crop_message(self._sat(40, 9))[1].startswith(
            "Displayed panel contains clipped signal: 40 saturated pixel(s)")

    def test_html_report(self, mixed, tmp_path):
        from pysternblot.image_utils import (
            compute_saturation_stats,
            load_image_as_uint16,
        )
        from pysternblot.integrity import write_integrity_html
        ws, project, shas = mixed
        # Whole-image stats as recorded at import (the fixture's assets have none).
        project.assets[shas[1]].saturation = compute_saturation_stats(
            load_image_as_uint16(ws.asset_original_file(shas[1])), 16)
        html = write_integrity_html(build_integrity_report(project, ws), tmp_path / "r.html").read_text()
        assert "Whole image: none (max " in html and "Crop region: none (max " in html
        assert "None." not in html

    @pytest.mark.parametrize("deg,fh,fv", [(7.0, True, False), (90.0, False, True), (180.0, True, True)])
    def test_displayed_mask_is_source_crop_windows_validity(self, deg, fh, fv):
        from pysternblot.image_utils import displayed_source_mask, source_crop_window
        img = np.ones((90, 130), dtype=np.uint16)
        _values, valid = source_crop_window(img, deg, fh, fv, 0, 0, 130, 90)
        mask = displayed_source_mask(130, 90, deg, fh, fv)
        assert mask.shape == (90, 130) and (mask == valid).all()
