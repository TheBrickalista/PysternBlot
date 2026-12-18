# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only

"""The loading order on original-data pages (lab book PR 6): the per-export
lane-label choice (A figure legend, the default; B other gel lanes marked
X; C loading plan of the figure lanes; D the whole loading order).

Golden texts: tests/data/lab_book_pages_golden.json was written by 1.5.0's
functions (tests/_pages_golden.py) before this change; projects without a
lab book, and option A, must still give exactly that. Drawn outputs (SVG,
TIFF, PDF text) are compared within the run, with and without a lab book."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import patch

import _pages_golden as golden
import pytest
import test_blot_transparency as tb
from PySide6.QtCore import QCoreApplication, QSettings
from PySide6.QtWidgets import QApplication

from pysternblot import labbook, loading_order
from pysternblot.integrity import build_integrity_report, write_integrity_json
from pysternblot.journal_instructions import OnPages, ReadmeRow, readme_text
from pysternblot.journal_source_data import load_catalog
from pysternblot.loading_order import ALL_LANES, FIGURE_LANES, FIGURE_LEGEND, X_MARKS
from pysternblot.storage import sha256_file
from pysternblot.transparency import (
    figure_rows,
    row_footer,
    write_blot_transparency_pdf,
    write_row_pages,
)
from pysternblot.ui import export_mixin as export_mixin_module
from pysternblot.ui.transparency_dialog import BlotTransparencyDialog

T0 = "2026-12-18T09:00:00+00:00"
SENTINEL_NOTE = "SENTINEL-NOTE-TEXT-5c1e"
SENTINEL_LANE = "SENTINEL-LANE-NOTE-9b2d"


@pytest.fixture(scope="session")
def qapp():
    return QApplication.instance() or QApplication(sys.argv)


@pytest.fixture
def isolated_settings(qapp, tmp_path):
    QSettings.setDefaultFormat(QSettings.IniFormat)
    QCoreApplication.setOrganizationName("PysternBlotTests")
    QCoreApplication.setApplicationName("PysternBlotTests")
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(tmp_path / "settings"))
    QSettings().clear()
    yield
    QSettings().clear()


def _with_lab_book(project):
    """Gel 1, 10 lanes: 1 ladder, 2-9 samples (2-5 with amounts), 10 empty;
    blot_01 linked to lanes 2-5, blot_03 (NIR) to lanes 6-9, so its ch0
    inherits; blot_02 unlinked."""
    gel = labbook.add_gel(project, timestamp_utc=T0, n_lanes=10)
    labbook.rename_gel(project, gel.id, "Gel 1", timestamp_utc=T0)
    for n, lane in enumerate(gel.lanes, start=1):
        if n == 1:
            lane.ladder, lane.sample = True, "PageRuler"
        elif n <= 9:
            lane.sample = f"S{n}"
        if 2 <= n <= 5:
            lane.protein_ug = 20.0
        if n == 3:
            lane.volume_ul = 15.0
    gel.lanes[3].note = SENTINEL_LANE
    labbook.set_gel_link(project, "blot_01", None, gel.id, 2, 5, timestamp_utc=T0)
    labbook.set_gel_link(project, "blot_03", None, gel.id, 6, 9, timestamp_utc=T0)
    labbook.add_entry(project, SENTINEL_NOTE, timestamp_utc=T0)
    return gel


@pytest.fixture
def mixed(qapp, isolated_settings, tmp_path):
    return golden.mixed_project(tmp_path)


# ---------------------------------------------------------------------------
# Golden: 1.5.0's text, unchanged
# ---------------------------------------------------------------------------

def _golden():
    return json.loads(golden.GOLDEN.read_text(encoding="utf-8"))


def test_without_lab_book_the_texts_are_1_5_0s(mixed):
    ws, project = mixed
    assert golden.page_texts(ws, project) == _golden()
    for choice in loading_order.CHOICES:          # no link: every choice prints as 1.5.0
        assert golden.page_texts(ws, project, loading_order=choice) == _golden()


def test_option_a_with_a_lab_book_is_1_5_0s(mixed):
    ws, project = mixed
    _with_lab_book(project)
    assert golden.page_texts(ws, project) == _golden()
    assert golden.page_texts(ws, project, loading_order=FIGURE_LEGEND) == _golden()


def _row_pages(ws, project, out: Path, choice=FIGURE_LEGEND):
    report = build_integrity_report(project, ws)
    out.mkdir(parents=True)
    pages = write_row_pages(out, "Fig2B", project=project, workspace=ws, report=report,
                            report_json_name="r.json", report_json_sha256="a" * 64,
                            exported_utc=tb.EXPORTED_UTC, tiff=True, loading_order=choice)
    return [(p.svg.read_bytes(), p.tiff.read_bytes(), tb._page_texts(p.pdf)) for p in pages]


def test_drawn_pages_identical_with_option_a(mixed, tmp_path):
    ws, project = mixed
    before = _row_pages(ws, project, tmp_path / "before")
    _with_lab_book(project)
    after = _row_pages(ws, project, tmp_path / "after")
    assert after == before                          # SVG, TIFF bytes and PDF text


def _transparency_texts(ws, project, out: Path):
    """The PDF's text, with the same report name and SHA-256 either way (the
    report itself differs: it has a lab_book section)."""
    report = build_integrity_report(project, ws)
    write_blot_transparency_pdf(out, project=project, workspace=ws, report=report,
                                report_json_name="r.json", report_json_sha256="a" * 64,
                                exported_utc=tb.EXPORTED_UTC)
    return tb._page_texts(out)


def test_transparency_pdf_text_identical_with_option_a(mixed, tmp_path):
    ws, project = mixed
    before = _transparency_texts(ws, project, tmp_path / "a.pdf")
    _with_lab_book(project)
    assert _transparency_texts(ws, project, tmp_path / "b.pdf") == before


# ---------------------------------------------------------------------------
# B, C, D: linked rows only, from the report
# ---------------------------------------------------------------------------

def _footers(ws, project, choice, report=None):
    report = report or build_integrity_report(project, ws)
    return [[t for _s, t in row_footer(row, choice)] for row in figure_rows(project, report)]


def test_lines_only_for_linked_rows_after_the_crop_line(mixed):
    ws, project = mixed
    _with_lab_book(project)
    plain = _footers(ws, project, FIGURE_LEGEND)
    expected = {
        X_MARKS: ["Gel 1, lanes 1 and 6–10: X (not in the figure)",
                  "Gel 1, lanes 1–5 and 10: X (not in the figure)"],
        FIGURE_LANES: [
            ("Loading plan, Gel 1, lanes 2–5 (in the figure): 2 S2, 20 µg · 3 S3, 20 µg, 15 µL"
             " · 4 S4, 20 µg · 5 S5, 20 µg"),
            "Loading plan, Gel 1, lanes 6–9 (in the figure): 6 S6 · 7 S7 · 8 S8 · 9 S9"],
        ALL_LANES: [
            ("Loading order, Gel 1 (lanes in the figure in [ ]): 1 ladder (PageRuler) · "
             "[2] S2, 20 µg · [3] S3, 20 µg, 15 µL · [4] S4, 20 µg · [5] S5, 20 µg · 6 S6 · "
             "7 S7 · 8 S8 · 9 S9 · 10 empty"),
            ("Loading order, Gel 1 (lanes in the figure in [ ]): 1 ladder (PageRuler) · "
             "2 S2, 20 µg · 3 S3, 20 µg, 15 µL · 4 S4, 20 µg · 5 S5, 20 µg · [6] S6 · "
             "[7] S7 · [8] S8 · [9] S9 · 10 empty")],
    }
    for choice, (line_1, line_3) in expected.items():
        footers = _footers(ws, project, choice)
        crop = next(i for i, t in enumerate(plain[0]) if t.startswith("Crop"))
        assert footers[0] == plain[0][:crop + 1] + [line_1] + plain[0][crop + 1:]
        assert footers[1] == plain[1]                       # blot_02: no link
        crop3 = next(i for i, t in enumerate(plain[2]) if t.startswith("Crop"))
        assert footers[2] == plain[2][:crop3 + 1] + [line_3] + plain[2][crop3 + 1:]


def test_values_come_from_the_report(mixed):
    ws, project = mixed
    _with_lab_book(project)
    report = build_integrity_report(project, ws)
    gel = report["lab_book"]["gels"][0]
    gel["name"] = "From the report"
    gel["lanes"][1]["sample"] = "Reported"
    footers = _footers(ws, project, FIGURE_LANES, report)
    assert "Loading plan, From the report, lanes 2–5 (in the figure): 2 Reported, 20 µg" \
        in "\n".join(footers[0])
    report["lab_book"]["figure_rows"][0]["gel_link"] = None      # the report says: no link
    assert _footers(ws, project, FIGURE_LANES, report)[0] == _footers(
        ws, project, FIGURE_LEGEND, report)[0]


def test_nir_channel_prints_its_inherited_link(mixed):
    ws, project = mixed
    _with_lab_book(project)
    report = build_integrity_report(project, ws)
    rows = report["lab_book"]["figure_rows"]
    assert rows == [
        {"row": 1, "blot_id": "blot_01", "channel_index": None, "inherited": False,
         "gel_link": {"gel_id": rows[0]["gel_link"]["gel_id"], "first_lane": 2, "last_lane": 5}},
        {"row": 2, "blot_id": "blot_02", "channel_index": None, "inherited": False,
         "gel_link": None},
        {"row": 3, "blot_id": "blot_03", "channel_index": 0, "inherited": True,
         "gel_link": {"gel_id": rows[0]["gel_link"]["gel_id"], "first_lane": 6, "last_lane": 9}}]
    assert any(t.startswith("Gel 1, lanes 1–5 and 10") for t in _footers(ws, project, X_MARKS)[2])


def test_cover_lists_the_loading_plans_except_for_option_a(mixed):
    ws, project = mixed
    _with_lab_book(project)
    texts = golden.page_texts(ws, project, loading_order=X_MARKS)["cover"]
    at = texts.index(["h3", "Loading plans"])
    assert texts[at + 1:at + 3] == [["text", "Gel 1, lanes 2–5: row 1"],
                                    ["text", "Gel 1, lanes 6–9: row 3 (ch0, the blot's link)"]]
    assert ["h3", "Loading plans"] not in golden.page_texts(ws, project)["cover"]


# ---------------------------------------------------------------------------
# loading_order, OnPages, README (pure)
# ---------------------------------------------------------------------------

def test_loading_order_texts():
    assert loading_order.lanes_phrase([3]) == "lane 3"
    assert loading_order.lanes_phrase([10, 1, 2, 9]) == "lanes 1–2 and 9–10"
    assert loading_order.lanes_phrase([1, 3, 4, 9]) == "lanes 1, 3–4 and 9"
    assert loading_order.lane_identity({"sample": "", "values": ["siKD", " ", "DMSO"]}) == \
        "siKD, DMSO"
    assert loading_order.lane_identity({"sample": "", "values": [], "note": "x"}) == "empty"
    assert loading_order.lane_identity({"ladder": True, "sample": ""}) == "ladder"
    assert loading_order.lane_identity({"sample": "A", "protein_ug": 12.5}) == "A, 12.5 µg"
    gel = {"gel_id": "gel_1", "name": "", "lanes": [{"sample": "a"}, {"sample": "b"}]}
    link = {"gel_id": "gel_1", "first_lane": 1, "last_lane": 2}
    assert loading_order.row_line(X_MARKS, link, gel) == "gel_1: all 2 lanes are in the figure."
    assert loading_order.row_line(FIGURE_LEGEND, link, gel) is None
    assert loading_order.row_line(X_MARKS, None, gel) is None
    assert loading_order.row_line(X_MARKS, link, None) is None        # gel missing
    with pytest.raises(ValueError):
        loading_order.row_line("bold", link, gel)
    assert loading_order.on_pages_value(X_MARKS, [True, False]) == (X_MARKS, True)
    assert loading_order.on_pages_value(X_MARKS, [False]) == ("none", False)
    assert loading_order.on_pages_value(FIGURE_LEGEND, [True]) == ("none", False)


def test_on_pages_and_readme_loading_order():
    base = "On these pages: figure reference and row, the region used (red outline)"
    assert OnPages(loading_order="x_marks").text() == \
        f"{base}, gel lanes not in the figure marked X."
    assert OnPages(loading_order="figure_lanes", loading_order_some=True).text() == \
        f"{base}, loading plan of the figure's lanes (not on every row)."
    assert OnPages(loading_order="all_lanes").text() == \
        f"{base}, full loading order (figure lanes marked)."
    row = ReadmeRow(number=1, total=1, name="western GAPDH", header="h", source_name="s",
                    crop="Crop (region cut): x", capture=None, files=(),
                    loading_order="Gel 1, lane 1: X (not in the figure)")
    text = readme_text(figure_reference="Fig. 2B", version="1.6.0",
                       exported_utc=tb.EXPORTED_UTC, rows=[row], on_pages=OnPages())
    assert "  Crop (region cut): x\n  Gel 1, lane 1: X (not in the figure)\n" in text
    without = readme_text(figure_reference="Fig. 2B", version="1.6.0",
                          exported_utc=tb.EXPORTED_UTC,
                          rows=[ReadmeRow(**{**row.__dict__, "loading_order": None})],
                          on_pages=OnPages())
    assert "Gel 1" not in without


# ---------------------------------------------------------------------------
# The dialog
# ---------------------------------------------------------------------------

def _profile(pid):
    return next(p for p in load_catalog().profiles if p.id == pid)


def test_dialog_offers_the_choice_only_with_links(qapp):
    plain = BlotTransparencyDialog(None, "Fig. 2B", "/tmp")
    assert plain.lane_labels_combo is None and plain.loading_order() == FIGURE_LEGEND
    dialog = BlotTransparencyDialog(None, "Fig. 2B", "/tmp", lane_labels=True)
    combo = dialog.lane_labels_combo
    assert [combo.itemData(i) for i in range(combo.count())] == list(loading_order.CHOICES)
    assert [combo.itemText(i) for i in range(combo.count())] == [
        "Figure legend (figure lanes only)", "Figure legend + other gel lanes marked X",
        "Loading plan, figure lanes only", "Loading plan, all gel lanes"]
    assert dialog.loading_order() == FIGURE_LEGEND               # the default
    combo.setCurrentIndex(3)
    assert dialog.loading_order() == ALL_LANES
    assert dialog.plos_hint is None


def test_plos_hint(qapp):
    plos = BlotTransparencyDialog(None, "Fig. 2B", "/tmp", profile=_profile("plos"),
                                  lane_labels=True)
    assert plos.plos_hint is not None and plos.plos_hint.text() == loading_order.PLOS_HINT
    assert "Figure legend + other gel lanes marked X" in plos.plos_hint.text()
    assert plos.loading_order() == FIGURE_LEGEND                  # the default is unchanged
    jcs = BlotTransparencyDialog(None, "Fig. 2B", "/tmp", profile=_profile("jcs"),
                                 lane_labels=True)
    assert jcs.plos_hint is None
    unlinked = BlotTransparencyDialog(None, "Fig. 2B", "/tmp", profile=_profile("plos"))
    assert unlinked.plos_hint is None and unlinked.lane_labels_combo is None


def test_export_offers_the_choice_only_with_a_linked_row(mixed, tmp_path):
    ws, project = mixed
    win, _path = tb._window(ws, project)
    seen = []

    class FakeDialog:
        def __init__(self, *args, **kw):
            seen.append(kw)

        def exec(self):
            return 0                                           # cancelled

    with patch.object(export_mixin_module, "BlotTransparencyDialog", FakeDialog):
        win.export_blot_transparency()
        assert seen[-1] == {}                                  # as in 1.5.0
        _with_lab_book(win.current_project)
        win.export_blot_transparency()
        assert seen[-1] == {"lane_labels": True}
        win.export_original_data_for_journal("plos")
        assert seen[-1] == {"profile": _profile("plos"), "lane_labels": True}
    win.close()


# ---------------------------------------------------------------------------
# Exports: the choice logged, lines on the pages, no notes anywhere
# ---------------------------------------------------------------------------

def _run_journal(win, profile_id, folder, choice, panel=None):
    profile = _profile(profile_id)
    with patch.object(export_mixin_module.QMessageBox, "information"), \
         patch.object(export_mixin_module.QMessageBox, "critical") as critical:
        result = win._run_original_data_export(
            profile, "Fig. 2B", "Figure 2" if panel else None, folder,
            profile.requires_sources, "Fig2B",
            panel_dir=(folder / "Figure 2" / panel) if panel else None, loading_order=choice)
    assert not critical.called, critical.call_args
    return result


def _exports(project, since=0):
    return [e for e in project.operation_log[since:] if e.operation == "export_generated"]


def test_transparency_export_logs_the_choice(mixed, tmp_path):
    ws, project = mixed
    _with_lab_book(project)
    win, _path = tb._window(ws, project)
    out = tmp_path / "out"
    out.mkdir()
    with patch.object(export_mixin_module.QMessageBox, "information"):
        result = win._run_blot_transparency_export("Fig. 2B", out, False, loading_order=X_MARKS)
    entries = _exports(win.current_project)
    assert len(entries) == 3
    assert {e.new_value["lane_labels"] for e in entries} == {X_MARKS}
    texts = tb._page_texts(result["pdf"])
    assert "Gel 1, lanes 1 and 6–10: X (not in the figure)" in texts[1]
    assert "Loading plans" in texts[0]
    n = len(win.current_project.operation_log)
    with patch.object(export_mixin_module.QMessageBox, "information"):
        win._run_blot_transparency_export("Fig. 2B", out, False)
    assert {e.new_value["lane_labels"] for e in _exports(win.current_project, n)} == {
        FIGURE_LEGEND}
    win.close()


def _all_text(folder: Path) -> str:
    """Every text output under folder: SVG, TXT, JSON, HTML, and the PDFs'
    text."""
    parts = []
    for path in sorted(folder.rglob("*")):
        if path.suffix in (".svg", ".txt", ".json", ".html"):
            parts.append(path.read_text(encoding="utf-8"))
        elif path.suffix == ".pdf":
            parts += tb._page_texts(path)
    return "\n".join(parts)


def test_plos_export_pages_and_instructions(mixed, tmp_path):
    ws, project = mixed
    _with_lab_book(project)
    win, _path = tb._window(ws, project)
    out = tmp_path / "plos"
    out.mkdir()
    _run_journal(win, "plos", out, ALL_LANES)
    entries = _exports(win.current_project)
    assert {e.new_value["lane_labels"] for e in entries} == {ALL_LANES}
    instructions = (out / "Fig2B_plos_how_to_assemble.txt").read_text(encoding="utf-8")
    assert "full loading order (figure lanes marked) (not on every row)." in instructions
    svg = (out / "Fig2B_row1_GAPDH_uncropped.svg").read_text(encoding="utf-8")
    assert "[2] S2, 20 µg" in svg
    text = _all_text(out)
    assert SENTINEL_NOTE not in text
    assert SENTINEL_LANE in text             # lane notes: in the report (in clear), ...
    assert SENTINEL_LANE not in _all_text_pages(out)          # ... not on pages or the .txt
    win.close()


def _all_text_pages(folder: Path) -> str:
    """As _all_text, without the integrity report (JSON/HTML), which lists
    the plans' lanes in clear."""
    parts = []
    for path in sorted(folder.rglob("*")):
        if "report" in path.name:
            continue
        if path.suffix in (".svg", ".txt"):
            parts.append(path.read_text(encoding="utf-8"))
        elif path.suffix == ".pdf":
            parts += tb._page_texts(path)
    return "\n".join(parts)


def test_embo_readme_loading_order_line(mixed, tmp_path):
    ws, project = mixed
    _with_lab_book(project)
    win, _path = tb._window(ws, project)
    out = tmp_path / "embo"
    out.mkdir()
    _run_journal(win, "embo", out, FIGURE_LANES, panel="2B")
    readme = (out / "Figure 2" / "2B" / "README.txt").read_text(encoding="utf-8")
    assert ("  Loading plan, Gel 1, lanes 6–9 (in the figure): 6 S6 · 7 S7 · 8 S8 · 9 S9\n"
            in readme)
    assert "loading plan of the figure's lanes (not on every row)." in readme
    entries = _exports(win.current_project)
    assert {e.new_value["lane_labels"] for e in entries} == {FIGURE_LANES}
    assert SENTINEL_NOTE not in _all_text(out)
    assert SENTINEL_LANE not in _all_text_pages(out)
    win.close()


def test_option_a_journal_export_writes_no_loading_order(mixed, tmp_path):
    ws, project = mixed
    _with_lab_book(project)
    win, _path = tb._window(ws, project)
    out = tmp_path / "a"
    out.mkdir()
    _run_journal(win, "embo", out, FIGURE_LEGEND, panel="2B")
    readme = (out / "Figure 2" / "2B" / "README.txt").read_text(encoding="utf-8")
    assert "Loading" not in readme and "loading" not in readme
    win.close()


# ---------------------------------------------------------------------------
# The report: compared rows
# ---------------------------------------------------------------------------

def test_report_compared_rows(mixed):
    ws, project = mixed
    from pysternblot.models import LegendRow, LegendRowRef, LegendSettings
    gel = _with_lab_book(project)
    gel.categories = ["siRNA"]
    for lane in gel.lanes:
        lane.values = ["x"]
    project.panel.legend = LegendSettings(
        upper_rows=[LegendRow(left="", cells=["a"] * 4)],
        lower_rows=[LegendRow(left="siRNA", cells=["x"] * 4)])
    link = labbook.find_gel_link(project.lab_book, "blot_01", None)
    link.legend_rows = {"Sample": LegendRowRef(zone="upper", index=0)}
    report = build_integrity_report(project, ws)
    record = next(r for r in report["lab_book"]["gel_links"] if r["blot_id"] == "blot_01")
    assert record["compared_rows"] == {
        "siRNA": {"zone": "lower", "index": 0, "left": "siRNA", "stored": False},
        "Sample": {"zone": "upper", "index": 0, "left": "", "stored": True}}
    other = next(r for r in report["lab_book"]["gel_links"] if r["blot_id"] == "blot_03")
    assert other["compared_rows"] == {
        "siRNA": {"zone": "lower", "index": 0, "left": "siRNA", "stored": False},
        "Sample": None}                                # the lane row is labelled
    json_path = write_integrity_json(report, Path(ws.root) / "r.json")
    assert sha256_file(str(json_path))


def test_lane_note_hint(qapp):
    from pysternblot.ui.lab_book_gels import NOTE_HINT, LaneEditor
    assert NOTE_HINT == ("Included in the integrity report and the log. For private "
                         "remarks, use a lab-book note (Notes page).")
    editor = LaneEditor()
    assert editor.note_hint.text() == NOTE_HINT
    assert not editor.note_hint.isHidden()
