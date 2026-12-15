# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, version 3 of the License.

"""EMBO Press source data: the profile, figure and panel folder names from
the figure reference (EV figures, panel ranges), the file names in the panel
folder, the panel's README.txt, the annotated TIFF at the source's own pixel
scale, the export run (every file logged, then a save) and the file lists of
the seven earlier profiles, unchanged."""

from __future__ import annotations

import json
import math
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import test_blot_transparency as tb
import tifffile
from PIL import Image
from PySide6.QtCore import QCoreApplication, QSettings
from PySide6.QtGui import QImage, QImageWriter
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QLabel
from test_source_export import _encode_png_uint16, _write_asset

from pysternblot import transparency as tr
from pysternblot.integrity import build_integrity_report, collect_exports
from pysternblot.journal_instructions import (
    NOT_TIFF_TEXT,
    OnPages,
    ReadmeRow,
    WrittenFile,
    instructions_text,
    panel_file_stems,
    readme_text,
    safe_file_name,
    size_note,
)
from pysternblot.journal_source_data import (
    FigureNumber,
    describe_final_name,
    final_name,
    load_catalog,
    panel_folder_name,
    parse_figure_reference,
    resource_text,
)
from pysternblot.models import AssetEntry, ProteinLabel
from pysternblot.storage import Workspace, sha256_file
from pysternblot.ui import export_mixin as export_mixin_module
from pysternblot.ui.transparency_dialog import PANEL_FOLDER_HINT, BlotTransparencyDialog

CATALOG = load_catalog()
EMBO = CATALOG.get("embo")


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv)
    return app


@pytest.fixture
def isolated_settings(qapp, tmp_path):
    QSettings.setDefaultFormat(QSettings.IniFormat)
    QCoreApplication.setOrganizationName("PysternBlotTests")
    QCoreApplication.setApplicationName("PysternBlotTests")
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(tmp_path / "settings"))
    QSettings().clear()
    yield
    QSettings().clear()


@pytest.fixture
def mixed(qapp, isolated_settings, tmp_path):
    ws = Workspace(root=tmp_path / "ws")
    ws.ensure()
    project, shas = tb._mixed(ws)
    return ws, project, shas


# ---------------------------------------------------------------------------
# The profile
# ---------------------------------------------------------------------------

def test_the_embo_profile():
    assert [p.id for p in CATALOG.profiles][-1] == "embo"
    assert EMBO.name == "EMBO Press"
    assert EMBO.publisher == "EMBO Press (published by Springer Nature)"
    assert EMBO.journals == ("The EMBO Journal", "EMBO Reports", "EMBO Molecular Medicine",
                             "Molecular Systems Biology")
    assert EMBO.delivery == "figure_zip_panels"
    assert EMBO.accepted_formats == ("ZIP",)
    assert EMBO.requires_sources is True
    assert (EMBO.size_limit_mb, EMBO.size_limit_scope) == (300, "all source data files (total)")
    assert EMBO.upload_as == "Figure Source Data File (one .zip per figure)"
    assert EMBO.required_labels == (
        "How the blot was cropped or otherwise edited for the figure",
        "Molecular-weight ladder", "Lane names", "Protein names")
    assert "TIFF recommended" in EMBO.asks
    assert describe_final_name(EMBO) == (
        "Figure # (main figure) or Figure EV# (Expanded View figure); "
        "name of the figure folder and of its zip")
    notes = " ".join(EMBO.notes)
    for words in ("Source Data Checklist", "Related Manuscript File", "BioImage Archive",
                  "‘EV’ figures are encouraged, not mandatory", "replicate",
                  "(FAQ 15)", "Life Science Alliance"):
        assert words in notes, words
    assert [(s.url, s.checked.isoformat(), s.note) for s in EMBO.sources] == [
        ("https://resource-cms.springernature.com/springer-cms/rest/v1/content/27825826/data/v1",
         "2026-12-15", "Source Data Submission Guidelines: FAQ, updated 3 April 2025"),
        ("https://www.embo.org/embo-press/", "2026-12-15",
         "the journals; all figures underpinned by published source data")]


def test_the_legend_documents_the_new_delivery():
    legend = json.loads(resource_text())["legend"]
    assert "figure_zip_panels = one zipped folder per figure, one subfolder per panel" \
        in legend["delivery"]
    assert "expanded_view" in legend["final_name"]


# ---------------------------------------------------------------------------
# Figure references: EV figures, panels, folder names
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("text, expected", [
    ("Fig. EV2B", FigureNumber("expanded_view", 2, None, "B")),
    ("Figure EV2", FigureNumber("expanded_view", 2)),
    ("Fig. 1E-F", FigureNumber("main", 1, None, "E-F")),
    ("Fig. 1E–F", FigureNumber("main", 1, None, "E–F")),
    ("Fig. 2BC", FigureNumber("main", 2, None, "BC")),
    ("Fig. 2-up", FigureNumber("main", 2)),
    ("Fig. 2B, left", FigureNumber("main", 2, None, "B")),
    ("Supplementary Fig. EV2", None),
])
def test_parse_ev_and_panel_ranges(text, expected):
    assert parse_figure_reference(text) == expected


@pytest.mark.parametrize("ref, figure, panel", [
    ("Fig. 2B", "Figure 2", "2B"),
    ("Fig. 2b", "Figure 2", "2B"),
    ("Fig. EV2B", "Figure EV2", "EV2B"),
    ("Fig. 1E-F", "Figure 1", "1E-F"),
    ("Fig. 1e – f", "Figure 1", "1E-F"),
    ("Fig. 2BC", "Figure 2", "2BC"),
    ("Fig. 2", "Figure 2", "2"),
    ("Fig. S3A", None, None),
    ("Extended Data Fig. 1", None, None),
    ("Panel B", None, None),
    ("", None, None),
])
def test_figure_and_panel_folders(ref, figure, panel):
    assert final_name(EMBO, ref) == figure
    assert panel_folder_name(EMBO, ref) == panel


def test_no_panel_folder_without_a_name_template():
    for pid in ("jcs", "plos", "nature", "cellmet", "jci", "other"):
        assert panel_folder_name(CATALOG.get(pid), "Fig. 2B") is None, pid


# ---------------------------------------------------------------------------
# File names in the panel folder
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("text, expected", [
    ("western GAPDH", "western GAPDH"),
    ("western β-actin", "western beta-actin"),
    ("western p-ERK1/2", "western p-ERK1_2"),
    ('western a<b>:c"d|e?f*g\\h', "western a_b__c_d_e_f_g_h"),
    ("western GAPDH (rabbit)", "western GAPDH (rabbit)"),
    ("  western   actin. . ", "western actin"),
    ("con", "con_"),
    ("COM1.txt", "COM1_.txt"),
    ("Console", "Console"),
    ("x" * 80, "x" * 60),
    ("é", "é"),
    ("", ""),
])
def test_safe_file_name(text, expected):
    assert safe_file_name(text) == expected


def _row(protein="", antibody="", channel=None):
    blot = SimpleNamespace(protein_label=ProteinLabel(text=protein), antibody_name=antibody)
    if channel is not None:
        ch = SimpleNamespace(protein_label=ProteinLabel(text=channel[0]), antibody_name=channel[1])
        return blot, ch
    return blot, None


def test_panel_file_stems_fall_back_and_stay_unique():
    rows = [_row("GAPDH"), _row("", "anti-Tubulin"), _row(), _row("gapdh"),
            _row("NIR", channel=("Actin", "")), _row("NIR", channel=("", "")),
            _row("β-catenin")]
    assert panel_file_stems(rows) == [
        "western GAPDH row 1", "western anti-Tubulin", "western row 3", "western gapdh row 4",
        "western Actin", "western row 6", "western beta-catenin"]


def test_a_typed_label_cannot_clash():
    rows = [_row("x row 2"), _row("x"), _row("x")]
    stems = panel_file_stems(rows)
    assert len({s.casefold() for s in stems}) == 3
    assert stems[0] == "western x row 2"


# ---------------------------------------------------------------------------
# README.txt and the instructions
# ---------------------------------------------------------------------------

def test_readme_text():
    rows = [ReadmeRow(
        number=1, total=1, name="western GAPDH",
        header="Protein: GAPDH · Antibody: anti-GAPDH · Modality: ECL",
        source_name="Chemi_16.tif",
        crop="Crop (region cut): x=1, y=2, 3 × 4 px · Rotation: 0°",
        capture="Captured with: Amersham ImageQuant 800",
        files=(WrittenFile("western GAPDH.png", f"source file as acquired, byte-exact copy "
                           f"({NOT_TIFF_TEXT})", "a" * 64),))]
    text = readme_text(figure_reference="Fig. 2B", version="1.5.0",
                       exported_utc=tb.EXPORTED_UTC, rows=rows,
                       on_pages=OnPages(markers="all"))
    assert text == "\n".join([
        "Source data for Fig. 2B — western blot",
        f"Made by PysternBlot 1.5.0 on {tb.EXPORTED_UTC}.",
        "Files in this folder, by row of the figure (top to bottom):",
        "",
        "Row 1 of 1: western GAPDH",
        "  Assay: western blot · Protein: GAPDH · Antibody: anti-GAPDH · Modality: ECL",
        "  Source file as imported: Chemi_16.tif",
        "  Crop (region cut): x=1, y=2, 3 × 4 px · Rotation: 0°",
        "  Captured with: Amersham ImageQuant 800",
        ("  western GAPDH.png — source file as acquired, byte-exact copy (not TIFF: exported "
        f"as it was imported) — SHA-256 {'a' * 64}"),
        "",
        ("On these pages: figure reference and row, the region used (red outline), "
        "molecular-weight markers."),
    ]) + "\n"


def test_instructions_name_the_panel_folder():
    text = instructions_text(
        EMBO, figure_reference="Fig. 2B", final_name="Figure 2", version="1.5.0",
        exported_utc=tb.EXPORTED_UTC, files=[], size_bytes=12_300_000, on_pages=OnPages(),
        panel_folder="2B")
    assert ("  EMBO Press wants one zipped folder per figure, with one subfolder per panel: "
            "this panel's files are in “Figure 2/2B”. Put the folders of the other panels of "
            "the same figure into “Figure 2” too, then zip “Figure 2”. This file and the files "
            "next to it are your records: they do not go into the zip.\n") in text
    assert ("  Put the panel folders of every panel of this figure into the figure folder "
            "“Figure 2”, zip it, name the zip “Figure 2.zip”") in text
    assert ("  Size limit: 300 MB for all source data files (total). This panel's files are "
            "12.3 MB of EMBO Press's 300 MB limit for all source data files (total).\n") in text


def test_size_note_counts_files():
    assert size_note(EMBO, 1_000_000).startswith("This panel's files are 1.0 MB")


# ---------------------------------------------------------------------------
# The dialog
# ---------------------------------------------------------------------------

def test_panel_folder_follows_the_reference_until_typed(qapp):
    dlg = BlotTransparencyDialog(None, "Fig. 2B", "/tmp", profile=EMBO)
    ok = dlg.buttons.button(QDialogButtonBox.Ok)
    assert dlg.final_name_edit.text() == "Figure 2"
    assert dlg.panel_folder_edit.text() == "2B"
    assert dlg.panel_folder_edit.placeholderText() == "e.g. 2B"
    assert dlg.panel_folder_hint.isHidden() and ok.isEnabled()

    dlg.figure_reference_edit.setText("Fig. EV3A")
    assert (dlg.final_name(), dlg.panel_folder()) == ("Figure EV3", "EV3A")

    dlg.figure_reference_edit.setText("Fig. S1")          # not an EMBO figure kind
    assert dlg.panel_folder_edit.text() == "" and not ok.isEnabled()
    assert not dlg.panel_folder_hint.isHidden()
    assert dlg.panel_folder_hint.text() == PANEL_FOLDER_HINT

    dlg.final_name_edit.setText("Figure 1")
    dlg.final_name_edit.textEdited.emit("Figure 1")
    dlg.panel_folder_edit.setText("1E-F")
    dlg.panel_folder_edit.textEdited.emit("1E-F")
    assert ok.isEnabled()
    dlg.figure_reference_edit.setText("Fig. 5C")
    assert (dlg.final_name(), dlg.panel_folder()) == ("Figure 1", "1E-F")


def test_the_dialogs_say_what_embo_gets(qapp, isolated_settings):
    from pysternblot.ui import export_dialog
    dlg = export_dialog.ExportDialog("figure", canvas_text=None, canvas_prefix=True,
                                     blot_name="Blot 1")
    dlg.select_journal("embo")
    assert dlg.journal_button.text() == "Export for EMBO Press…"
    assert dlg.journal_result.text() == export_dialog.JOURNAL_PANEL_RESULT_TEXT
    dlg.select_journal("plos")
    assert dlg.journal_result.text() == export_dialog.JOURNAL_RESULT_TEXT
    td = BlotTransparencyDialog(None, "Fig. 2B", "/tmp", profile=EMBO)
    assert "one annotated PDF and one annotated TIFF per figure row" in td.findChildren(
        QLabel)[0].text()


def test_no_panel_folder_field_for_other_journals(qapp):
    for p in CATALOG.with_other():
        if p.id != "embo":
            dlg = BlotTransparencyDialog(None, "Fig. 2B", "/tmp", profile=p)
            assert dlg.panel_folder_edit is None and dlg.panel_folder() is None, p.id


# ---------------------------------------------------------------------------
# The annotated TIFF
# ---------------------------------------------------------------------------

def _lzw_decode(data: bytes) -> bytes:
    """TIFF LZW (MSB-first codes, early change): tifffile leaves LZW to the
    optional imagecodecs package, so the test decodes the strips itself."""
    out = bytearray()
    table = [bytes([i]) for i in range(256)] + [b"", b""]
    acc = nacc = 0
    width, prev = 9, None
    for byte in data:
        acc, nacc = (acc << 8) | byte, nacc + 8
        while nacc >= width:
            nacc -= width
            code = (acc >> nacc) & ((1 << width) - 1)
            acc &= (1 << nacc) - 1
            if code == 256:                      # clear
                del table[258:]
                width, prev = 9, None
                continue
            if code == 257:                      # end of information
                return bytes(out)
            if prev is None:
                entry = table[code]
            else:
                entry = table[code] if code < len(table) else prev + prev[:1]
                table.append(prev + entry[:1])
            out += entry
            prev = entry
            if len(table) + 1 >= (1 << width) and width < 12:
                width += 1
    return bytes(out)


def _tifffile_pixels(path: Path) -> np.ndarray:
    """The pixels as tifffile reads them: its strip offsets, byte counts and
    shape, each strip LZW-decoded by _lzw_decode."""
    with tifffile.TiffFile(path) as tif:
        page = tif.pages[0]
        assert page.compression.name == "LZW" and page.predictor == 1
        assert page.planarconfig.name == "CONTIG" and page.bitspersample == 8
        strips = []
        for offset, count in zip(page.dataoffsets, page.databytecounts):
            tif.filehandle.seek(offset)
            strips.append(_lzw_decode(tif.filehandle.read(count)))
        size = page.imagelength * page.imagewidth * page.samplesperpixel
        data = b"".join(strips)
        assert len(data) == size
        return np.frombuffer(data, np.uint8).reshape(page.shape)


def test_lzw_decode_round_trip(tmp_path):
    rng = np.random.default_rng(0)
    for a in (np.zeros((40, 50, 3), np.uint8), rng.integers(0, 256, (300, 701, 3), np.uint8)):
        q = QImage(np.ascontiguousarray(a).data, a.shape[1], a.shape[0], a.shape[1] * 3,
                   QImage.Format_RGB888).copy()
        path = tmp_path / "x.tif"
        writer = QImageWriter(str(path), b"tiff")
        writer.setCompression(1)
        assert writer.write(q), writer.errorString()
        assert np.array_equal(_tifffile_pixels(path), a)


def _rgb(image: QImage) -> np.ndarray:
    q = image.convertToFormat(QImage.Format_RGB888)
    a = np.frombuffer(q.constBits(), np.uint8, count=q.sizeInBytes())
    return a.reshape(q.height(), q.bytesPerLine())[:, :q.width() * 3].reshape(
        q.height(), q.width(), 3)


def _near_segments(h, w, corners, width) -> np.ndarray:
    """True where a pixel is within `width` px of the polygon's edges."""
    yy, xx = np.mgrid[0:h, 0:w]
    near = np.zeros((h, w), bool)
    pts = [(c.x(), c.y()) for c in corners]
    for (x0, y0), (x1, y1) in zip(pts, pts[1:] + pts[:1]):
        dx, dy = x1 - x0, y1 - y0
        t = np.clip(((xx - x0) * dx + (yy - y0) * dy) / max(dx * dx + dy * dy, 1e-9), 0, 1)
        near |= np.hypot(xx - (x0 + t * dx), yy - (y0 + t * dy)) <= width
    return near


def test_tiff_is_lossless_at_the_sources_pixel_scale(mixed, tmp_path):
    ws, project, _ = mixed
    project.panel.figure_reference = "Fig. 2B"
    report = build_integrity_report(project, ws)
    for row in tr.figure_rows(project, report):
        views = tr.build_row_views(project, ws, row)
        path = tmp_path / f"row{row.number}.tif"
        k = tr.tiff_page_scale(row, views, "Fig. 2B", [], "Arial")
        placed = tr._write_row_tiff(path, row, views, "Fig. 2B", [], "Arial")
        with tifffile.TiffFile(path) as tif:
            page = tif.pages[0]
            assert page.compression.name == "LZW"
            assert page.photometric.name == "RGB"
            xres = page.tags["XResolution"].value
            assert page.tags["ResolutionUnit"].value == 2        # inch
            assert math.isclose(xres[0] / xres[1], 72 * k, rel_tol=0.01)
        # tifffile and Pillow read the same pixels; those are then checked
        # against the view images.
        tiff = _tifffile_pixels(path)
        assert np.array_equal(tiff, np.asarray(Image.open(path).convert("RGB")))
        w_pt, h_pt = tr._a4_landscape_pt()
        assert tiff.shape[:2] == (round(h_pt * k), round(w_pt * k))
        assert len(placed) == len(views)
        for view, at in zip(views, placed):
            ref = _rgb(view.image)
            h, w = ref.shape[:2]
            sub = tiff[at.y():at.y() + h, at.x():at.x() + w]
            assert sub.shape == ref.shape            # one TIFF pixel per image pixel
            differ = ~(sub == ref).all(axis=2)
            # Only the frame and the red outline are drawn over the image.
            frame = np.zeros((h, w), bool)
            edge = math.ceil(k) + 1
            frame[:edge], frame[-edge:], frame[:, :edge], frame[:, -edge:] = True, True, True, True
            outline = _near_segments(h, w, view.crop_corners, k + 1)
            assert not (differ & ~frame & ~outline).any(), (row.number, view.kind)
            assert differ.mean() < 0.05


def test_tiff_size_guard(mixed, tmp_path):
    ws, project, _ = mixed
    report = build_integrity_report(project, ws)
    row = tr.figure_rows(project, report)[0]
    views = tr.build_row_views(project, ws, row)
    with patch.object(tr, "TIFF_MAX_PX", 1000), pytest.raises(ValueError, match="1,000 px"):
        tr._write_row_tiff(tmp_path / "x.tif", row, views, None, [], "Arial")
    assert not (tmp_path / "x.tif").exists()


# ---------------------------------------------------------------------------
# The export run
# ---------------------------------------------------------------------------

PANEL = ["western GAPDH.tif", "western GAPDH annotated.pdf", "western GAPDH annotated.tif",
         "western RhoA.tif", "western RhoA annotated.pdf", "western RhoA annotated.tif",
         "western Actin.tif", "western Actin annotated.pdf", "western Actin annotated.tif",
         "README.txt"]
RECORDS = ["Fig2B_blot_transparency.pdf", "Fig2B_blot_transparency_report.json",
           "Fig2B_blot_transparency_report.html", "Fig2B_embo_how_to_assemble.txt"]


def _run(win, out, profile=EMBO, final="Figure 2", panel="2B", ref="Fig. 2B"):
    with patch.object(export_mixin_module.QMessageBox, "information") as info, \
         patch.object(export_mixin_module.QMessageBox, "critical") as critical:
        result = win._run_original_data_export(
            profile, ref, final, out, profile.requires_sources, "Fig2B",
            panel_dir=(out / final / panel) if panel else None)
    assert not critical.called, critical.call_args
    info.assert_called_once()
    return result, info.call_args.args[2]


def test_embo_export_writes_the_panel_folder(mixed, tmp_path):
    ws, project, shas = mixed
    win, path = tb._window(ws, project)
    out = tmp_path / "out"
    out.mkdir()
    result, body = _run(win, out)
    panel = out / "Figure 2" / "2B"

    assert sorted(p.name for p in out.iterdir()) == sorted([*RECORDS, "Figure 2"])
    assert [p.name for p in (out / "Figure 2").iterdir()] == ["2B"]
    assert sorted(p.name for p in panel.iterdir()) == sorted(PANEL)
    assert not list(out.rglob("*.svg"))
    assert body.splitlines()[1:4] == RECORDS[:3]
    assert "Figure 2/2B/western GAPDH.tif" in body.splitlines()

    # Sources: byte-exact, renamed, logged.
    sources = [e for e in win.current_project.operation_log
               if e.operation == "source_asset_exported"]
    assert [(Path(e.new_value).name, e.asset_sha256) for e in sources] == [
        ("western GAPDH.tif", shas[0]), ("western RhoA.tif", shas[1]),
        ("western Actin.tif", shas[2])]
    for e in sources:
        assert sha256_file(e.new_value) == e.asset_sha256

    entries = tb._exports(win.current_project)
    assert [(e.new_value["format"], Path(e.new_value["path"]).name) for e in entries] == [
        ("integrity_report_json", "Fig2B_blot_transparency_report.json"),
        ("integrity_report_html", "Fig2B_blot_transparency_report.html"),
        ("blot_transparency_pdf", "Fig2B_blot_transparency.pdf"),
        ("blot_transparency_page_pdf", "western GAPDH annotated.pdf"),
        ("blot_transparency_page_tiff", "western GAPDH annotated.tif"),
        ("blot_transparency_page_pdf", "western RhoA annotated.pdf"),
        ("blot_transparency_page_tiff", "western RhoA annotated.tif"),
        ("blot_transparency_page_pdf", "western Actin annotated.pdf"),
        ("blot_transparency_page_tiff", "western Actin annotated.tif"),
        ("source_data_readme_txt", "README.txt"),
        ("assembly_instructions_txt", "Fig2B_embo_how_to_assemble.txt")]
    for e in entries:
        assert e.new_value["sha256"] == sha256_file(e.new_value["path"])
    tiffs = [e for e in entries if e.new_value["format"] == "blot_transparency_page_tiff"]
    assert [(e.field, e.target_id, e.asset_sha256, e.new_value["row"],
             e.new_value["channel_index"], e.new_value["journal_profile"]) for e in tiffs] == [
        ("blot_transparency_page", "blot_01", shas[0], 1, None, "embo"),
        ("blot_transparency_page", "blot_02", shas[1], 2, None, "embo"),
        ("blot_transparency_page", "blot_03", shas[2], 3, 0, "embo")]
    readme = entries[-2]
    assert (readme.field, readme.new_value["journal_profile"]) == ("journal_panel_readme", "embo")

    # Saved, and listed in later reports.
    saved = json.loads(path.read_text())
    assert [e["new_value"]["format"] for e in saved["operation_log"]
            if e["operation"] == "export_generated"] == [e.new_value["format"] for e in entries]
    assert {"blot_transparency_page_tiff", "source_data_readme_txt"} <= {
        r["format"] for r in collect_exports(win.current_project)}

    # README: every file of the folder but itself, with its hash.
    text = (panel / "README.txt").read_text(encoding="utf-8")
    assert text.startswith("Source data for Fig. 2B — western blot\n")
    for name in PANEL[:-1]:
        assert f"  {name} — " in text
        assert f"SHA-256 {sha256_file(str(panel / name))}" in text
    assert "  Source file as imported: Chemi_16.tif\n" in text
    assert "Antibody: anti-GAPDH" in text
    assert "  Captured with: Amersham ImageQuant 800, Chemiluminescence, exposure 59.2 s\n" in text
    assert "Channel: ch0 · 785 nm" in text
    assert "Crop (region cut): x=300, y=400, 400 × 150 px" in text
    assert NOT_TIFF_TEXT not in text

    # The size note counts the panel folder; the instructions sit outside it.
    size = sum(os.path.getsize(p) for p in panel.iterdir())
    assert result["size_note"] == size_note(EMBO, size)
    instructions = (out / "Fig2B_embo_how_to_assemble.txt").read_text(encoding="utf-8")
    assert "this panel's files are in “Figure 2/2B”" in instructions
    assert "  Figure 2/2B/README.txt — README for the journal — SHA-256 " in instructions
    assert "  Final file name: Figure 2\n" in instructions


def test_a_non_tiff_source_is_said_so(qapp, isolated_settings, tmp_path):
    ws = Workspace(root=tmp_path / "ws")
    ws.ensure()
    project, _ = tb._mixed(ws)
    rng = np.random.default_rng(0)
    data = _encode_png_uint16(rng.integers(0, 60000, (300, 500), dtype=np.uint16))
    sha = _write_asset(ws.root, data, ".png")
    project.assets[sha] = AssetEntry(sha256=sha, stored_original_path=str(ws.asset_original_file(sha)),
                                     original_source_path="/data/scan 7.png")
    blot = project.panel.blots[0]
    blot.asset_sha256 = sha
    blot.crop.x, blot.crop.y = 10, 10
    project.panel.blots = [blot]
    win, _path = tb._window(ws, project)
    out = tmp_path / "out"
    out.mkdir()
    _result, _body = _run(win, out)
    panel = out / "Figure 2" / "2B"
    assert (panel / "western GAPDH.png").read_bytes() == data
    readme = (panel / "README.txt").read_text(encoding="utf-8")
    assert f"  western GAPDH.png — source file as acquired, byte-exact copy ({NOT_TIFF_TEXT})" \
        in readme
    instructions = (out / "Fig2B_embo_how_to_assemble.txt").read_text(encoding="utf-8")
    assert f"  Figure 2/2B/western GAPDH.png — source file, row 1 ({NOT_TIFF_TEXT})" in instructions


def test_one_question_names_every_file_by_its_path(mixed, tmp_path):
    ws, project, _ = mixed
    win, _path = tb._window(ws, project)
    out = tmp_path / "out"
    out.mkdir()

    class FakeDialog:
        def __init__(self, parent, figure_reference="", profile=None):
            assert profile.id == "embo"

        def exec(self):
            return QDialog.Accepted

        def values(self):
            return "Fig. 2B", str(out), True

        def final_name(self):
            return "Figure 2"

        def panel_folder(self):
            return "2B"

    def export(answer):
        with patch.object(export_mixin_module, "BlotTransparencyDialog", FakeDialog), \
             patch.object(export_mixin_module.QMessageBox, "information"), \
             patch.object(export_mixin_module.QMessageBox, "question",
                          return_value=answer) as question:
            win.export_original_data_for_journal("embo")
        return question

    assert not export(export_mixin_module.QMessageBox.Yes).called
    n = len(win.current_project.operation_log)
    question = export(export_mixin_module.QMessageBox.No)
    question.assert_called_once()
    listed = question.call_args.args[2]
    for name in PANEL:
        assert f"Figure 2/2B/{name}" in listed
    for name in RECORDS:
        assert name in listed
    assert len(win.current_project.operation_log) == n


def test_folder_names_are_made_safe(mixed, tmp_path):
    ws, project, _ = mixed
    win, _path = tb._window(ws, project)
    out = tmp_path / "out"
    out.mkdir()
    seen = {}

    class FakeDialog:
        def __init__(self, *a, **k):
            pass

        def exec(self):
            return QDialog.Accepted

        def values(self):
            return "Fig. 2B", str(out), True

        def final_name(self):
            return "Figure 2/3"

        def panel_folder(self):
            return seen.get("panel", "2B:")

    with patch.object(export_mixin_module, "BlotTransparencyDialog", FakeDialog), \
         patch.object(export_mixin_module.QMessageBox, "information"), \
         patch.object(win, "_run_original_data_export") as run:
        win.export_original_data_for_journal("embo")
        seen["panel"] = " . "
        win.export_original_data_for_journal("embo")
    assert run.call_count == 1
    assert run.call_args.args[2] == "Figure 2_3"
    assert run.call_args.kwargs["panel_dir"] == out / "Figure 2_3" / "2B_"


def test_a_too_large_tiff_stops_the_export(mixed, tmp_path):
    ws, project, _ = mixed
    win, _path = tb._window(ws, project)
    out = tmp_path / "out"
    out.mkdir()
    with patch.object(tr, "TIFF_MAX_PX", 1000), \
         patch.object(export_mixin_module.QMessageBox, "information") as info, \
         patch.object(export_mixin_module.QMessageBox, "critical") as critical:
        assert win._run_original_data_export(
            EMBO, "Fig. 2B", "Figure 2", out, True, "Fig2B",
            panel_dir=out / "Figure 2" / "2B") is None
    assert not info.called
    text = critical.call_args.args[2]
    assert text.startswith("The export stopped at the row pages:\nThe annotated TIFF of row 1")


# ---------------------------------------------------------------------------
# The seven earlier profiles write exactly what they wrote before
# ---------------------------------------------------------------------------

FLAT = ["Fig2B_blot_transparency.pdf", "Fig2B_blot_transparency_report.json",
        "Fig2B_blot_transparency_report.html",
        "Fig2B_row1_GAPDH_uncropped.pdf", "Fig2B_row1_GAPDH_uncropped.svg",
        "Fig2B_row2_RhoA_uncropped.pdf", "Fig2B_row2_RhoA_uncropped.svg",
        "Fig2B_row3_Actin_785nm_uncropped.pdf", "Fig2B_row3_Actin_785nm_uncropped.svg"]
SOURCES = ["Chemi_16_source.tif", "rhoa_20260220_131003_Ch_Chemi_source.tif",
           "20260507-142651-_IRlong__source_ch0_785nm.tif"]
GOLDEN = {
    "jcs": [*FLAT, "Fig2B_jcs_how_to_assemble.txt"],
    "plos": [*FLAT, "Fig2B_plos_how_to_assemble.txt"],
    "rup": [*FLAT, "Fig2B_rup_how_to_assemble.txt"],
    "nature": [*FLAT, "Fig2B_nature_how_to_assemble.txt"],
    "cellmet": [*FLAT, "Fig2B_cellmet_how_to_assemble.txt"],
    "elife": [*FLAT, *SOURCES, "Fig2B_elife_how_to_assemble.txt"],
    "jci": [*FLAT, "Fig2B_jci_how_to_assemble.txt"],
    "other": [*FLAT, "Fig2B_other_how_to_assemble.txt"],
}


@pytest.mark.parametrize("profile_id", list(GOLDEN))
def test_earlier_profiles_write_the_same_files(mixed, tmp_path, profile_id):
    ws, project, _ = mixed
    win, _path = tb._window(ws, project)
    out = tmp_path / "out"
    out.mkdir()
    _run(win, out, profile=CATALOG.get(profile_id), final=None, panel=None)
    assert sorted(p.name for p in out.iterdir()) == sorted(GOLDEN[profile_id])
    assert not [e for e in tb._exports(win.current_project)
                if e.new_value["format"] in ("blot_transparency_page_tiff",
                                             "source_data_readme_txt")]
