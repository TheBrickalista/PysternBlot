# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only

"""The lab book's exports (lab book PR 7): Methods table (CSV, DOCX),
experiment sheet (PDF), lab book files (notebook/ folder), and the Export…
dialog's "Methods and lab book" purpose."""

from __future__ import annotations

import csv
import io
import json
import sys
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as ET

import _pages_golden as golden
import pytest
import test_blot_transparency as tb
from PySide6.QtCore import QCoreApplication, QSettings
from PySide6.QtWidgets import QApplication, QDialog, QLabel

from pysternblot import lab_book_exports as lbx
from pysternblot import labbook
from pysternblot.docx_table import MEMBERS, W_NS, Cell, write_docx_table
from pysternblot.experiment_sheet import write_experiment_sheet_pdf
from pysternblot.models import (
    AntibodyRecord,
    GelLane,
    GelLink,
    GelPlan,
    MethodPreset,
    ProbeRecord,
)
from pysternblot.storage import sha256_file
from pysternblot.ui import export_dialog
from pysternblot.ui import lab_book_export_mixin as mixin_module
from pysternblot.ui.experiment_sheet_dialog import ExperimentSheetDialog
from pysternblot.ui.export_dialog import FIGURE, LAB_BOOK, ExportDialog

T0 = "2026-12-18T15:40:00+00:00"
CET = timezone(timedelta(hours=1))
NOTE_TEXT = "SENTINEL-NOTE-7f3a: membrane cut at 50 kDa"
SPECIAL = "µ ° < & > é ü “q”"
W = f"{{{W_NS}}}"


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


def fill_lab_book(project) -> None:
    """Figure rows: 1 blot_01, 2 blot_02, 3 blot_03 ch0; blot_04 is not in
    the figure. Rows 1 and 2 share a primary use; row 3 another; blot_04
    a third, which the Methods table leaves out."""
    lb = labbook.ensure_lab_book(project, T0)
    lb.antibodies += [
        AntibodyRecord(id="ab_1", name="anti-GAPDH (14C10)", target="GAPDH", host="rabbit",
                       clonality="monoclonal", clone="14C10", supplier="CST",
                       catalog_number="2118", lot="12", rrid="RRID:AB_561053"),
        AntibodyRecord(id="ab_2", name=f"anti-RhoA {SPECIAL}", target="RhoA", host="mouse",
                       clonality="polyclonal", supplier="Société Bio"),
        AntibodyRecord(id="ab_3", name="anti-unused", target="Unused"),
        AntibodyRecord(id="sec_1", kind="secondary", name="anti-rabbit HRP", host="goat",
                       conjugate="HRP"),
    ]
    lb.methods += [
        MethodPreset(id="m_block", kind="blocking", name="5 % milk", text="TBST, 1 h, 22 °C"),
        MethodPreset(id="m_transfer", kind="transfer", name="Wet transfer", text="100 V, 1 h"),
        MethodPreset(id="m_imaging", kind="imaging", name="ChemiDoc"),
    ]
    lb.probes += [
        ProbeRecord(blot_id="blot_01", primary_antibody_id="ab_1", primary_dilution="1:1000",
                    primary_incubation="overnight, 4 °C", secondary_antibody_id="sec_1",
                    secondary_dilution="1:5000", blocking_id="m_block", transfer_id="m_transfer",
                    imaging_id="m_imaging", imaging_note="auto exposure"),
        ProbeRecord(blot_id="blot_02", primary_antibody_id="ab_1", primary_dilution=" 1:1000",
                    primary_incubation="overnight, 4 °C", secondary_antibody_id="sec_1",
                    secondary_dilution="1:5000", blocking_id="m_block"),
        ProbeRecord(blot_id="blot_03", channel_index=0, primary_antibody_id="ab_2",
                    primary_dilution="1:500", primary_incubation="1 h, 22 °C"),
        ProbeRecord(blot_id="blot_04", primary_antibody_id="ab_3"),
    ]
    lb.gels += [
        GelPlan(id="gel_1", name="Gel 1/A", categories=["siRNA"], lanes=[
            GelLane(sample="Ladder", values=[""], ladder=True),
            GelLane(sample="HeLa é", values=["siCtrl"], volume_ul=15.0, protein_ug=20.0),
            GelLane(sample="HeLa ü", values=["siKD"], volume_ul=15.0, protein_ug=20.0,
                    note="lane note"),
        ]),
        GelPlan(id="gel_2", name="Gel 1_A", lanes=[GelLane(sample="x")]),   # name clash
        GelPlan(id="gel_3", name="", lanes=[GelLane()]),
    ]
    lb.gel_links += [GelLink(blot_id="blot_01", gel_id="gel_1", first_lane=2, last_lane=3),
                     GelLink(blot_id="blot_03", gel_id="gel_1", first_lane=1, last_lane=3)]


def add_notes(project) -> None:
    labbook.add_entry(project, NOTE_TEXT, timestamp_utc=T0, author="E.B.",
                      experiment_date="2026-12-17")
    entry_id = project.lab_book.entries[-1].entry_id
    labbook.revise_entry(project, entry_id, NOTE_TEXT + " (corrected)",
                         timestamp_utc="2026-12-18T16:00:00+00:00", author="X.Y.")
    labbook.add_entry(project, "undated note", timestamp_utc=T0)


@pytest.fixture
def mixed(qapp, isolated_settings, tmp_path):
    ws, project = golden.mixed_project(tmp_path)
    fill_lab_book(project)
    return ws, project


def _csv(path: Path) -> list[list[str]]:
    raw = path.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")                    # UTF-8 BOM
    return list(csv.reader(io.StringIO(raw.decode("utf-8-sig"))))


# ---------------------------------------------------------------------------
# Methods table
# ---------------------------------------------------------------------------

def test_methods_table_rows_dedup_and_order(mixed):
    _ws, project = mixed
    table = lbx.methods_table(project)
    assert table.primaries == [
        ["1, 2", "GAPDH", "anti-GAPDH (14C10)", "rabbit", "monoclonal, clone 14C10", "", "CST",
         "2118", "12", "RRID:AB_561053", "1:1000", "overnight, 4 °C"],
        ["3", "RhoA", f"anti-RhoA {SPECIAL}", "mouse", "polyclonal", "", "Société Bio", "", "",
         "", "1:500", "1 h, 22 °C"]]
    assert table.secondaries == [
        ["1, 2", "", "anti-rabbit HRP", "goat", "", "HRP", "", "", "", "", "1:5000", ""]]
    assert table.methods == [["1, 2", "Blocking", "5 % milk", "TBST, 1 h, 22 °C"],
                             ["1", "Transfer", "Wet transfer", "100 V, 1 h"],
                             ["1", "Imaging", "ChemiDoc", ""]]


def test_methods_table_follows_figure_row_order(mixed):
    _ws, project = mixed
    project.panel.layout.order = ["blot_03", "blot_02", "blot_01", "blot_04"]
    table = lbx.methods_table(project)
    assert [r[0] for r in table.primaries] == ["1", "2, 3"]
    assert table.primaries[0][2].startswith("anti-RhoA")


def test_methods_csv(mixed, tmp_path):
    _ws, project = mixed
    lbx.write_methods_table(project, tmp_path / "m.csv", tmp_path / "m.docx")
    rows = _csv(tmp_path / "m.csv")
    assert rows[0] == ["Primary antibodies"]
    assert rows[1] == ["Figure rows", "Target", "Antibody", "Host", "Clonality/clone",
                       "Conjugate", "Supplier", "Cat. no.", "Lot", "RRID", "Dilution",
                       "Incubation"]
    assert rows[2][0] == "1, 2" and rows[3][2] == f"anti-RhoA {SPECIAL}"
    assert rows[4] == [] and rows[5] == ["Secondary antibodies"]
    assert rows[8] == [] and rows[9] == ["Methods"]
    assert rows[10] == ["Figure rows", "Kind", "Name", "Text"]
    assert len(rows) == 14
    assert "anti-unused" not in (tmp_path / "m.csv").read_text(encoding="utf-8-sig")


def _docx_cells(path: Path) -> list[list[tuple[str, int, bool]]]:
    with zipfile.ZipFile(path) as z:
        assert z.namelist() == list(MEMBERS)
        assert z.testzip() is None
        for name in MEMBERS:
            ET.fromstring(z.read(name))                        # every part parses
        root = ET.fromstring(z.read("word/document.xml"))
    out = []
    for tr in root.iter(f"{W}tr"):
        row = []
        for tc in tr.findall(f"{W}tc"):
            span = tc.find(f"{W}tcPr/{W}gridSpan")
            text = "\n".join("".join(t.text or "" for t in p.iter(f"{W}t"))
                             for p in tc.findall(f"{W}p"))
            row.append((text, int(span.get(f"{W}val")) if span is not None else 1,
                        tc.find(f".//{W}b") is not None))
        out.append(row)
    return out


def test_methods_docx_same_content_as_the_csv(mixed, tmp_path):
    _ws, project = mixed
    lbx.write_methods_table(project, tmp_path / "m.csv", tmp_path / "m.docx")
    cells = _docx_cells(tmp_path / "m.docx")
    texts = [[c[0] for c in row] for row in cells]
    csv_rows = [r for r in _csv(tmp_path / "m.csv") if r]
    assert texts == csv_rows                                    # blank separators aside
    assert all(sum(c[1] for c in row) == 12 for row in cells)
    assert cells[0] == [("Primary antibodies", 12, True)]
    assert cells[-1][-1] == ("", 9, False)                     # Imaging preset, no text


def test_docx_escapes_and_round_trips_special_characters(tmp_path):
    text = f"{SPECIAL} ]]> &amp; \x01ctrl\nline 2"
    write_docx_table(tmp_path / "t.docx", [[Cell("H", bold=True), "b"], [text, ""]], 2)
    raw = zipfile.ZipFile(tmp_path / "t.docx").read("word/document.xml").decode("utf-8")
    assert "&lt;" in raw and "&amp;amp;" in raw and "\x01" not in raw
    cells = [[c[0] for c in row] for row in _docx_cells_any(tmp_path / "t.docx")]
    assert cells == [["H", "b"], [f"{SPECIAL} ]]> &amp; ctrlline 2", ""]]
    assert "<w:br/>" in raw                                    # the newline


def _docx_cells_any(path: Path) -> list[list[tuple[str, int, bool]]]:
    root = ET.fromstring(zipfile.ZipFile(path).read("word/document.xml"))
    return [[("".join(t.text or "" for t in tc.iter(f"{W}t")), 1, False)
             for tc in tr.findall(f"{W}tc")] for tr in root.iter(f"{W}tr")]


def test_docx_is_deterministic_and_rejects_bad_spans(tmp_path):
    rows = [["a", "b"]]
    write_docx_table(tmp_path / "1.docx", rows, 2)
    write_docx_table(tmp_path / "2.docx", rows, 2)
    assert (tmp_path / "1.docx").read_bytes() == (tmp_path / "2.docx").read_bytes()
    with pytest.raises(ValueError):
        write_docx_table(tmp_path / "3.docx", [[Cell("a", span=3)]], 2)


# ---------------------------------------------------------------------------
# Experiment sheet
# ---------------------------------------------------------------------------

def test_local_time_text():
    assert lbx.local_time_text("2026-12-18T15:40:00+00:00", CET) == "2026-12-18 16:40 (UTC+01:00)"
    assert lbx.local_time_text("2026-07-01T10:00:00+00:00",
                               timezone(timedelta(hours=-5, minutes=-30))) == \
        "2026-07-01 04:30 (UTC-05:30)"
    assert lbx.local_time_text("not a time", CET) == "not a time"


def _flat(text: str) -> str:
    """PDF-extracted text with every run of whitespace as one space, so no
    assertion depends on where a line wraps (fonts differ between
    machines)."""
    return " ".join(text.split())


def _sheet(project, tmp_path: Path, include_notes: bool) -> tuple[int, list[str]]:
    path = tmp_path / f"sheet_{include_notes}.pdf"
    pages = write_experiment_sheet_pdf(path, project, version="1.6.0", exported_utc=T0,
                                       include_notes=include_notes, tz=CET)
    return pages, tb._page_texts(path)


def test_experiment_sheet_without_notes(mixed, tmp_path):
    _ws, project = mixed
    add_notes(project)
    pages, texts = _sheet(project, tmp_path, False)
    assert pages == len(texts) == 3                           # one page per gel
    first = _flat(texts[0])
    assert "Experiment sheet" in first and "Exported: 2026-12-18 16:40 (UTC+01:00)" in first
    assert "Gel: Gel 1/A (3 lanes)" in first
    assert "Volume (µL)" in first and "HeLa é" in first and "lane note" in first
    joined = _flat(" ".join(texts))
    assert "lanes 2–3" in joined
    assert "ch0" in joined and "(the blot's link)" in joined
    assert "Primary: anti-GAPDH (14C10), 1:1000, overnight, 4 °C" in joined
    assert "Imaging note: auto exposure" in joined
    assert "Blots without a gel" in joined and "Method presets" in joined
    assert _flat(NOTE_TEXT) not in joined and "Notes" not in texts[-1].splitlines()[0]
    assert "not verified" not in joined


def test_experiment_sheet_with_notes(mixed, tmp_path):
    _ws, project = mixed
    add_notes(project)
    pages, texts = _sheet(project, tmp_path, True)
    assert pages == len(texts) == 4
    assert texts[-1].splitlines()[0] == "Notes"
    notes = _flat(texts[-1])
    assert _flat(NOTE_TEXT + " (corrected)") in notes          # the latest version only
    assert "v2 (corrects v1)" in notes
    assert "Author: X.Y. (not verified)" in notes and "Author: not set" in notes
    assert "Experiment date: 2026-12-17" in notes and "Experiment date: not set" in notes
    assert "Written: 2026-12-18 17:00 (UTC+01:00)" in notes   # local, with the offset
    assert _flat(labbook.CLOCK_NOTE) in notes
    assert "T16:00:00" not in notes                            # one convention on the sheet


def test_experiment_sheet_dialog_notes_off_by_default(qapp):
    dialog = ExperimentSheetDialog(None, "x_experiment_sheet.pdf")
    assert dialog.notes_check.text() == "Include notes"
    assert dialog.include_notes() is False
    assert dialog.path() == "x_experiment_sheet.pdf"
    texts = [w.text() for w in dialog.findChildren(QLabel)]
    assert any("never included in journal exports" in t for t in texts)
    dialog.path_edit.setText("")
    assert not dialog.buttons.button(dialog.buttons.StandardButton.Ok).isEnabled()
    dialog.path_edit.setText("a")
    assert dialog.path() == "a.pdf"


# ---------------------------------------------------------------------------
# Lab book files
# ---------------------------------------------------------------------------

NOW = datetime(2026, 12, 18, 16, 40)


def test_notebook_folder_absent_empty_or_new(tmp_path):
    assert lbx.notebook_folder(tmp_path, NOW) == tmp_path / "notebook"
    (tmp_path / "notebook").mkdir()
    assert lbx.notebook_folder(tmp_path, NOW) == tmp_path / "notebook"        # empty
    (tmp_path / "notebook" / "x.txt").write_text("keep")
    assert lbx.notebook_folder(tmp_path, NOW) == tmp_path / "notebook_2026-12-18_1640"
    (tmp_path / "notebook_2026-12-18_1640").mkdir()
    (tmp_path / "notebook_2026-12-18_1640" / "y").write_text("keep")
    assert lbx.notebook_folder(tmp_path, NOW) == tmp_path / "notebook_2026-12-18_1640_2"
    with pytest.raises(FileExistsError):
        lbx.write_lab_book_files(tmp_path / "notebook", None)


def test_lab_book_files(mixed, tmp_path):
    _ws, project = mixed
    add_notes(project)
    folder = tmp_path / "notebook"
    written = lbx.write_lab_book_files(folder, project)
    names = sorted(str(p.relative_to(folder)) for p, _fmt in written)
    entries = project.lab_book.entries
    assert names == sorted([
        "lab_book.json", "antibodies.csv", "gels/Gel 1_A.csv", "gels/Gel 1_A_2.csv",
        "gels/gel_3.csv",
        f"entries/2026-12-17_{entries[0].entry_id}_v1.md",
        f"entries/2026-12-17_{entries[1].entry_id}_v2.md",
        f"entries/undated_{entries[2].entry_id}_v1.md"])
    assert sorted(str(p.relative_to(folder)) for p in folder.rglob("*") if p.is_file()) == names
    assert {fmt for _p, fmt in written} == {"lab_book_json", "lab_book_entry_md",
                                             "lab_book_antibodies_csv", "lab_book_gel_csv"}
    data = json.loads((folder / "lab_book.json").read_text(encoding="utf-8"))
    assert data == project.lab_book.model_dump(mode="json")
    assert data["entries"][0]["salt"] == entries[0].salt          # salts included
    md = (folder / f"entries/2026-12-17_{entries[1].entry_id}_v2.md").read_text(encoding="utf-8")
    head, text = md.split("\n\n", 1)
    assert head.splitlines()[:5] == [
        f"Note: {entries[1].entry_id}", "Version: 2", "Experiment date: 2026-12-17",
        "Created (UTC): 2026-12-18T16:00:00+00:00", "Author: X.Y. (not verified)"]
    assert f"Supersedes (SHA-256): {labbook.entry_sha256(entries[0])}" in head
    assert f"SHA-256: {labbook.entry_sha256(entries[1])}" in head
    assert text == NOTE_TEXT + " (corrected)\n"
    antibodies = _csv(folder / "antibodies.csv")
    assert antibodies[0][:3] == ["id", "kind", "name"] and len(antibodies) == 5
    assert antibodies[2][2] == f"anti-RhoA {SPECIAL}"
    gel = _csv(folder / "gels/Gel 1_A.csv")
    assert gel == [["Lane", "Sample", "siRNA", "Volume (µL)", "Protein (µg)", "Ladder",
                    "Marker set", "Note"],
                   ["1", "Ladder", "", "", "", "yes", "", ""],
                   ["2", "HeLa é", "siCtrl", "15", "20", "", "", ""],
                   ["3", "HeLa ü", "siKD", "15", "20", "", "", "lane note"]]
    assert _csv(folder / "gels/Gel 1_A_2.csv")[1][1] == "x"


# ---------------------------------------------------------------------------
# From the window: logged with hashes, then saved; read-only refused
# ---------------------------------------------------------------------------

def _exports(project, since: int = 0):
    return [e for e in project.operation_log[since:] if e.operation == "export_generated"]


def _run(win, method: str, *args):
    with patch.object(mixin_module.QMessageBox, "information") as info, \
         patch.object(mixin_module.QMessageBox, "critical") as critical:
        result = getattr(win, method)(*args)
    assert not critical.called, critical.call_args
    info.assert_called_once()
    return result


def _assert_logged_then_saved(win, path_json: Path, files: list[Path], fmts: list[str], n0: int):
    entries = _exports(win.current_project, n0)
    assert [Path(e.new_value["path"]) for e in entries] == files
    assert [e.new_value["format"] for e in entries] == fmts
    for e, f in zip(entries, files):
        assert e.new_value["sha256"] == sha256_file(str(f))
        assert e.field == "lab_book" and e.target_id == win.current_project.project.id
    saved = json.loads(path_json.read_text(encoding="utf-8"))          # saved after logging
    assert len(saved["operation_log"]) == len(win.current_project.operation_log)


def test_window_methods_table(mixed, tmp_path):
    ws, project = mixed
    win, path = tb._window(ws, project)
    n0 = len(win.current_project.operation_log)
    files = _run(win, "_run_methods_table_export", tmp_path)
    assert [f.name for f in files] == [f"{win._lab_book_base()}_methods_table.csv",
                                       f"{win._lab_book_base()}_methods_table.docx"]
    _assert_logged_then_saved(win, path, files, ["methods_table_csv", "methods_table_docx"], n0)
    win.close()


def test_window_experiment_sheet(mixed, tmp_path):
    ws, project = mixed
    win, path = tb._window(ws, project)
    for include in (False, True):
        n0 = len(win.current_project.operation_log)
        out = tmp_path / f"s{include}.pdf"
        assert _run(win, "_run_experiment_sheet_export", out, include, T0) >= 3
        _assert_logged_then_saved(win, path, [out], ["experiment_sheet_pdf"], n0)
        assert _exports(win.current_project, n0)[0].new_value["include_notes"] is include
    win.close()


def test_window_lab_book_files_never_mixed(mixed, tmp_path):
    ws, project = mixed
    add_notes(project)
    win, path = tb._window(ws, project)
    parent = tmp_path / "out"
    parent.mkdir()
    asked = []

    def question(*args, **_kw):
        asked.append(args[2])
        return mixin_module.QMessageBox.Yes

    with patch.object(mixin_module.QFileDialog, "getExistingDirectory", return_value=str(parent)), \
         patch.object(mixin_module.QMessageBox, "question", side_effect=question), \
         patch.object(mixin_module.QMessageBox, "information"), \
         patch.object(mixin_module.QMessageBox, "critical") as critical:
        n0 = len(win.current_project.operation_log)
        win.export_lab_book_files()                              # notebook/ absent: no question
        assert asked == [] and not critical.called
        first = sorted(p for p in (parent / "notebook").rglob("*") if p.is_file())
        before = {p: p.read_bytes() for p in first}
        entries = _exports(win.current_project, n0)
        assert sorted(Path(e.new_value["path"]) for e in entries) == first
        n1 = len(win.current_project.operation_log)
        win.export_lab_book_files()                              # notebook/ has files
    assert len(asked) == 1 and "notebook_" in asked[0] and "Nothing is deleted" in asked[0]
    second = [d for d in parent.iterdir() if d.name.startswith("notebook_")]
    assert len(second) == 1
    assert {p: p.read_bytes() for p in first} == before          # nothing overwritten
    assert len([p for p in second[0].rglob("*") if p.is_file()]) == len(first)
    assert all(str(second[0]) in e.new_value["path"] for e in _exports(win.current_project, n1))
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert len(saved["operation_log"]) == len(win.current_project.operation_log)
    win.close()


def test_lab_book_files_question_cancelled_writes_nothing(mixed, tmp_path):
    ws, project = mixed
    win, _path = tb._window(ws, project)
    parent = tmp_path / "out"
    (parent / "notebook").mkdir(parents=True)
    (parent / "notebook" / "old.txt").write_text("old")
    n0 = len(win.current_project.operation_log)
    with patch.object(mixin_module.QFileDialog, "getExistingDirectory", return_value=str(parent)), \
         patch.object(mixin_module.QMessageBox, "question",
                      return_value=mixin_module.QMessageBox.Cancel):
        win.export_lab_book_files()
    assert sorted(str(p.relative_to(parent)) for p in parent.rglob("*")) == [
        "notebook", "notebook/old.txt"]
    assert len(win.current_project.operation_log) == n0
    win.close()


@pytest.mark.parametrize("method", ["export_methods_table", "export_experiment_sheet",
                                    "export_lab_book_files"])
def test_read_only_refused(mixed, tmp_path, method):
    ws, project = mixed
    win, _path = tb._window(ws, project)
    win.workspace.read_only_ids.add(win.current_project.project.id)
    n0 = len(win.current_project.operation_log)
    with patch.object(mixin_module.QFileDialog, "getExistingDirectory") as folder, \
         patch.object(mixin_module, "ExperimentSheetDialog") as dialog, \
         patch.object(type(win), "_refuse_if_read_only", return_value=True) as refuse:
        getattr(win, method)()
    refuse.assert_called_once_with("export from it")
    assert not folder.called and not dialog.called
    assert len(win.current_project.operation_log) == n0
    win.close()


def test_read_only_message_is_the_real_one(mixed):
    ws, project = mixed
    win, _path = tb._window(ws, project)
    win.workspace.read_only_ids.add(win.current_project.project.id)
    with patch("pysternblot.ui.project_io_mixin.QMessageBox.information") as info, \
         patch.object(mixin_module.QFileDialog, "getExistingDirectory") as folder:
        win.export_methods_table()
    assert info.called and not folder.called
    win.close()


def test_without_lab_book_the_methods_refuse(qapp, isolated_settings, tmp_path):
    ws, project = golden.mixed_project(tmp_path)
    win, _path = tb._window(ws, project)
    with patch.object(mixin_module.QMessageBox, "information") as info, \
         patch.object(mixin_module.QFileDialog, "getExistingDirectory") as folder:
        win.export_methods_table()
    assert info.call_args[0][2] == mixin_module.NO_LAB_BOOK and not folder.called
    win.close()


# ---------------------------------------------------------------------------
# Export… dialog
# ---------------------------------------------------------------------------

def _page(dlg):
    dlg.select_purpose(LAB_BOOK)
    return dlg.pages.currentWidget()


def test_purpose_always_listed_disabled_without_a_lab_book(qapp, isolated_settings):
    dlg = ExportDialog(FIGURE, blot_name="b")
    labels = [dlg.purpose_list.item(i).text() for i in range(dlg.purpose_list.count())]
    assert "Methods and lab book" in labels
    texts = [w.text() for w in _page(dlg).findChildren(QLabel)]
    assert export_dialog.NO_LAB_BOOK_TEXT == (
        "No lab book in this project. Fill in the Lab book tab to use these exports.")
    assert export_dialog.NO_LAB_BOOK_TEXT in texts
    buttons = dlg.entry_buttons[LAB_BOOK]
    assert [b.text() for b in buttons.values()] == [
        "Export Methods Table…", "Export Experiment Sheet…", "Export Lab Book Files…"]
    assert not any(b.isEnabled() for b in buttons.values())


def test_purpose_enabled_with_a_lab_book(qapp, isolated_settings):
    dlg = ExportDialog(FIGURE, blot_name="b", lab_book=True)
    texts = [w.text() for w in _page(dlg).findChildren(QLabel)]
    assert export_dialog.NO_LAB_BOOK_TEXT not in texts
    assert all(b.isEnabled() for b in dlg.entry_buttons[LAB_BOOK].values())
    dlg.entry_buttons[LAB_BOOK]["experiment_sheet"].click()
    assert dlg.chosen_method == "export_experiment_sheet"


@pytest.mark.parametrize("has_lab_book", [False, True])
def test_window_passes_whether_there_is_a_lab_book(qapp, isolated_settings, tmp_path,
                                                   has_lab_book):
    ws, project = golden.mixed_project(tmp_path)
    if has_lab_book:
        fill_lab_book(project)
    win, _path = tb._window(ws, project)
    seen = []

    def fake_exec(dlg):
        seen.append(all(b.isEnabled() for b in dlg.entry_buttons[LAB_BOOK].values()))
        return QDialog.Rejected

    for button in (win.export_btn, win.prov_export_btn):
        with patch.object(ExportDialog, "exec", fake_exec):
            button.click()
    assert seen == [has_lab_book, has_lab_book]
    win.close()


# ---------------------------------------------------------------------------
# Rows left out of the Methods table; files left by a failed export
# ---------------------------------------------------------------------------

def test_methods_table_names_the_rows_left_out(mixed, tmp_path):
    ws, project = mixed
    lb = project.lab_book
    lb.probes.append(ProbeRecord(blot_id="blot_02", primary_antibody_id="ab_2"))   # conflict
    lb.probes = [p for p in lb.probes if p.blot_id != "blot_03"]                  # no record
    table = lbx.methods_table(project)
    assert table.left_out == ["Row 2: 2 conflicting probe records, not included",
                              "Row 3: no probe record, not included"]
    assert [r[0] for r in table.primaries] == ["1"]
    lb.probes.append(ProbeRecord(blot_id="blot_03", channel_index=0, imaging_note="only"))
    assert lbx.methods_table(project).left_out[-1] == (
        "Row 3: no antibody or method recorded, not included")
    win, _path = tb._window(ws, project)
    with patch.object(mixin_module.QMessageBox, "information") as info:
        win._run_methods_table_export(tmp_path)
    text = info.call_args[0][2]
    assert text.endswith("\n\nNot in the table:\n"
                         "Row 2: 2 conflicting probe records, not included\n"
                         "Row 3: no antibody or method recorded, not included")
    win.close()


def test_methods_table_message_without_rows_left_out(mixed, tmp_path):
    ws, project = mixed
    win, _path = tb._window(ws, project)
    with patch.object(mixin_module.QMessageBox, "information") as info:
        win._run_methods_table_export(tmp_path)
    assert "Not in the table" not in info.call_args[0][2]
    win.close()


def _failed(win, method: str, *args) -> str:
    n0 = len(win.current_project.operation_log)
    with patch.object(mixin_module.QMessageBox, "information") as info, \
         patch.object(mixin_module.QMessageBox, "critical") as critical:
        assert getattr(win, method)(*args) is None
    assert not info.called
    critical.assert_called_once()
    return critical.call_args[0][2], len(win.current_project.operation_log) - n0


def _listed(text: str) -> list[str]:
    assert mixin_module.NOT_LOGGED in text
    return text.split(mixin_module.NOT_LOGGED + "\n", 1)[1].splitlines()


def test_failed_methods_table_lists_the_csv(mixed, tmp_path):
    ws, project = mixed
    win, _path = tb._window(ws, project)
    with patch.object(lbx, "write_docx_table", side_effect=OSError("disk full")):
        text, logged = _failed(win, "_run_methods_table_export", tmp_path)
    csv_path, _docx = win.methods_table_paths(tmp_path)
    assert text.startswith("Export failed:\ndisk full")
    assert _listed(text) == [str(csv_path)] and logged == 0
    win.close()


def test_failed_lab_book_files_list_what_was_written(mixed, tmp_path):
    ws, project = mixed
    add_notes(project)
    win, _path = tb._window(ws, project)
    real = lbx.write_csv

    def failing(path, rows, **kw):
        if Path(path).parent.name == "gels":
            raise OSError("no space")
        real(path, rows, **kw)

    folder = tmp_path / "notebook"
    with patch.object(lbx, "write_csv", side_effect=failing):
        text, logged = _failed(win, "_run_lab_book_files_export", folder)
    assert logged == 0
    assert sorted(Path(p).relative_to(folder).as_posix() for p in _listed(text)) == sorted(
        p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file())
    assert len(_listed(text)) == 5          # json, three note versions, antibodies.csv
    win.close()


def test_failed_logging_lists_only_the_files_not_logged(mixed, tmp_path):
    ws, project = mixed
    win, _path = tb._window(ws, project)
    real = type(win)._log_export
    calls = []

    def log_once(self, path, **kw):
        calls.append(path)
        if len(calls) == 2:
            raise OSError("cannot hash")
        return real(self, path, **kw)

    with patch.object(type(win), "_log_export", log_once):
        text, logged = _failed(win, "_run_methods_table_export", tmp_path)
    _csv_path, docx_path = win.methods_table_paths(tmp_path)
    assert logged == 1                                      # the CSV's entry
    assert _listed(text) == [str(docx_path)]
    win.close()


def test_failed_experiment_sheet(mixed, tmp_path):
    ws, project = mixed
    win, _path = tb._window(ws, project)
    out = tmp_path / "s.pdf"

    def partial(path, *_a, **_kw):
        Path(path).write_bytes(b"%PDF-1.4 partial")
        raise OSError("interrupted")

    with patch.object(mixin_module, "write_experiment_sheet_pdf", side_effect=partial):
        text, logged = _failed(win, "_run_experiment_sheet_export", out, False, T0)
    assert _listed(text) == [str(out)] and logged == 0
    # A file this export never touched is not listed.
    with patch.object(mixin_module, "write_experiment_sheet_pdf",
                      side_effect=OSError("cannot open")):
        text, logged = _failed(win, "_run_experiment_sheet_export", out, False, T0)
    assert text == "Export failed:\ncannot open" and logged == 0
    win.close()
