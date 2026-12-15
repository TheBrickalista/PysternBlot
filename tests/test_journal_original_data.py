# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, version 3 of the License.

"""Original data for journals: the how_to_assemble.txt and size note
(journal_instructions.py), the transparency dialog with a journal profile,
the export run (export_mixin.export_original_data_for_journal: every file
written, logged and saved), and the journal section of the Export dialog
(the profile id dispatched, the profile remembered)."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import test_blot_transparency as tb
import test_pdf_export as tp
from PySide6.QtCore import QCoreApplication, QSettings
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QLabel

from pysternblot import __version__
from pysternblot.integrity import build_integrity_report, collect_exports
from pysternblot.journal_instructions import (
    ONE_PANEL_NOTE,
    OnPages,
    WrittenFile,
    instructions_filename,
    instructions_text,
    size_note,
)
from pysternblot.journal_source_data import OTHER_ID, load_catalog
from pysternblot.storage import Workspace, sha256_file
from pysternblot.ui import export_dialog
from pysternblot.ui import export_mixin as export_mixin_module
from pysternblot.ui.export_dialog import JOURNAL_SUPPORTING, ExportDialog
from pysternblot.ui.main_window import MainWindow
from pysternblot.ui.transparency_dialog import FINAL_NAME_HINT, BlotTransparencyDialog

EXPORTED_UTC = tb.EXPORTED_UTC
CATALOG = load_catalog()
PROFILES = CATALOG.with_other()
FILES = [WrittenFile("Fig2B_blot_transparency.pdf", "Blot transparency PDF", "a" * 64),
         WrittenFile("Fig2B_row1_GAPDH_uncropped.pdf", "page, row 1 (PDF)", "b" * 64)]


def _profile(profile_id):
    return CATALOG.get(profile_id)


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv)
    return app


@pytest.fixture
def isolated_settings(qapp, tmp_path):
    """QSettings in a throwaway ini file (as test_export_dialog.py)."""
    QSettings.setDefaultFormat(QSettings.IniFormat)
    QCoreApplication.setOrganizationName("PysternBlotTests")
    QCoreApplication.setApplicationName("PysternBlotTests")
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(tmp_path / "settings"))
    QSettings().clear()
    yield
    QSettings().clear()


# ---------------------------------------------------------------------------
# The instructions and the size note
# ---------------------------------------------------------------------------

def _text(profile, **kw):
    args = {"figure_reference": "Fig. 2B", "final_name": None, "version": "1.5.0",
            "exported_utc": EXPORTED_UTC, "files": FILES, "size_bytes": 3_900_000,
            "on_pages": OnPages(markers="all", lane_labels=True, capture="some")}
    args.update(kw)
    return instructions_text(profile, **args)


def test_plos_instructions_in_full():
    plos = _profile("plos")
    text = _text(plos, final_name="S1_raw_images")
    assert text == "\n".join([
        "Original data for PLOS — Fig. 2B",
        f"Made by PysternBlot 1.5.0 on {EXPORTED_UTC}.",
        ("Journal requirements checked on 2026-10-25 and 2026-12-15; check the journal's "
        "current author guidelines:"),
        *[f"  {s.url}" + (f" ({s.note})" if s.note else "") for s in plos.sources],
        "",
        "What PLOS asks for",
        f"  {plos.asks}",
        "",
        "How to assemble",
        f"  {plos.what_to_do}",
        ("  PLOS wants one file for the whole manuscript: combine these pages with those of "
        "every other panel, in figure order."),
        "  Final file name: S1_raw_images",
        "  Upload as: Supporting information file",
        ("  Size limit: 20 MB for one file covering all figures. This panel's file is 3.9 MB "
        "of PLOS's 20 MB limit for one file covering all figures."),
        f"  When: {plos.timing}",
        "",
        "Labels PLOS requires",
        *[f"  - {label}" for label in plos.required_labels],
        ("On these pages: figure reference and row, the region used (red outline), "
        "molecular-weight markers, lane labels, capture method (not on every row)."),
        "",
        "Files written for this panel",
        f"  Fig2B_blot_transparency.pdf — Blot transparency PDF — SHA-256 {'a' * 64}",
        f"  Fig2B_row1_GAPDH_uncropped.pdf — page, row 1 (PDF) — SHA-256 {'b' * 64}",
        "",
        "Notes",
        *[f"  - {n}" for n in plos.notes],
        f"  - {ONE_PANEL_NOTE}",
    ]) + "\n"


@pytest.mark.parametrize("profile", PROFILES, ids=lambda p: p.id)
def test_instructions_for_every_profile(profile):
    text = _text(profile, final_name="SourceDataF2")
    lines = text.splitlines()
    assert lines[0] == f"Original data for {profile.name} — Fig. 2B"
    assert f"What {profile.name} asks for\n  {profile.asks}\n" in text
    assert "\nHow to assemble\n" in text
    assert f"  When: {profile.timing}\n" in text
    assert lines[-1] == f"  - {ONE_PANEL_NOTE}"
    for s in profile.sources:
        assert f"  {s.url}" in text
    for label in profile.required_labels:
        assert f"  - {label}\n" in text
    if profile.size_limit_mb is None:
        assert "  Size limit: none stated.\n" in text
        assert "This panel's" not in text
    if profile.upload_as:
        assert f"  Upload as: {profile.upload_as}\n" in text
    else:
        assert "Upload as:" not in text
    assert "{final_name}" not in text


def test_other_journal_instructions():
    text = _text(_profile(OTHER_ID), figure_reference=None)
    assert text.startswith("Original data for Other journal — figure reference not set\n")
    assert "No journal is chosen: check the journal's author guidelines.\n" in text
    assert "checked on" not in text
    assert "wants one" not in text                        # no delivery line
    assert "  Final file name: none set by the journal\n" in text
    assert "Labels Other journal requires" not in text
    assert "  Size limit: none stated.\n" in text


@pytest.mark.parametrize("delivery_id, line", [
    ("plos", ("PLOS wants one file for the whole manuscript: combine these pages with those "
             "of every other panel, in figure order.")),
    ("rup", ("JCB, JEM and JHI wants one file per figure: combine these pages only with "
            "those of the other panels of the same figure.")),
    ("elife", ("eLife wants one zipped folder per figure: put these files only with those of "
              "the other panels of the same figure.")),
])
def test_delivery_line(delivery_id, line):
    assert f"  {line}\n" in _text(_profile(delivery_id))


def test_final_name_in_what_to_do_and_jcs_fixed_name():
    text = _text(_profile("elife"), final_name="Figure 2–Source Data 1")
    assert "name the zip “Figure 2–Source Data 1”" in text
    assert "  Final file name: Figure 2–Source Data 1\n" in text
    jcs = _text(_profile("jcs"), final_name="Blot transparency")
    assert "  Final file name: Blot transparency (title of the supplementary figure)\n" in jcs


def test_size_note_wording():
    assert size_note(_profile("plos"), 3_949_999) == (
        "This panel's file is 3.9 MB of PLOS's 20 MB limit for one file covering all figures.")
    assert size_note(_profile("jcs"), 12_340_000) == (
        "This panel's file is 12.3 MB of Journal of Cell Science's 50 MB limit for all "
        "supplementary data.")
    assert size_note(_profile("elife"), 150_000_000) == (
        "This panel's files are 150.0 MB of eLife's 100 MB limit for each source data file.")
    assert size_note(_profile("rup"), 10**9) is None
    assert size_note(_profile(OTHER_ID), 10**9) is None


@pytest.mark.parametrize("on_pages, expected", [
    (OnPages(), "On these pages: figure reference and row, the region used (red outline)."),
    (OnPages(markers="some", capture="all"),
     ("On these pages: figure reference and row, the region used (red outline), "
     "molecular-weight markers (not on every row), capture method.")),
])
def test_on_pages(on_pages, expected):
    assert on_pages.text() == expected


def test_instructions_filename():
    assert instructions_filename("Fig2B", _profile("plos")) == "Fig2B_plos_how_to_assemble.txt"


# ---------------------------------------------------------------------------
# The transparency dialog with a profile
# ---------------------------------------------------------------------------

def _ok(dlg):
    return dlg.buttons.button(QDialogButtonBox.Ok)


def test_dialog_without_profile_is_unchanged(qapp):
    dlg = BlotTransparencyDialog(None, "Fig. 2B", "/tmp")
    assert dlg.windowTitle() == "Export Blot Transparency"
    assert dlg.final_name_edit is None and dlg.final_name() is None
    assert dlg.sources_cb.isEnabled() and not dlg.sources_cb.isChecked()
    assert dlg.sources_cb.text().endswith("(byte-exact copies)")


def test_dialog_with_a_profile(qapp):
    dlg = BlotTransparencyDialog(None, "Fig. 2B", "/tmp", profile=_profile("plos"))
    assert dlg.windowTitle() == "Original data for PLOS"
    intro = dlg.findChildren(QLabel)[0].text()
    assert intro == ("Writes the Blot transparency PDF and its integrity report, one PDF and "
                     "one SVG page per figure row (each blot and NIR channel shown in the "
                     "figure), and a text file on how to assemble them for PLOS.")
    assert dlg.final_name_edit is None                  # fixed name: nothing to type
    assert dlg.final_name() == "S1_raw_images"
    assert dlg.sources_cb.isEnabled()


def test_elife_requires_the_sources(qapp):
    dlg = BlotTransparencyDialog(None, "Fig. 2B", "/tmp", profile=_profile("elife"))
    assert dlg.sources_cb.isChecked() and not dlg.sources_cb.isEnabled()
    assert dlg.sources_cb.text().endswith(" — required by eLife")
    assert dlg.values()[2] is True


def test_final_name_follows_the_figure_reference_until_typed(qapp):
    dlg = BlotTransparencyDialog(None, "Fig. 2B", "/tmp", profile=_profile("rup"))
    edit = dlg.final_name_edit
    assert edit.placeholderText() == "e.g. SourceDataF2"
    assert edit.text() == "SourceDataF2" and dlg.final_name_hint.isHidden()
    dlg.figure_reference_edit.setText("Figure S3")
    assert edit.text() == "SourceDataFS3"
    assert _ok(dlg).isEnabled()

    dlg.figure_reference_edit.setText("Panel B")          # no figure number
    assert edit.text() == ""
    assert not dlg.final_name_hint.isHidden()
    assert dlg.final_name_hint.text() == FINAL_NAME_HINT
    assert not _ok(dlg).isEnabled()

    edit.setText("SourceDataF7")
    edit.textEdited.emit("SourceDataF7")                  # as typed by the user
    assert _ok(dlg).isEnabled() and dlg.final_name_hint.isHidden()
    dlg.figure_reference_edit.setText("Fig. 4")
    assert edit.text() == "SourceDataF7"
    assert dlg.final_name() == "SourceDataF7"


def test_export_needs_the_folder_and_the_name(qapp):
    dlg = BlotTransparencyDialog(None, "", "", profile=_profile("elife"))
    assert not _ok(dlg).isEnabled()
    dlg.folder_edit.setText("/tmp")
    assert not _ok(dlg).isEnabled()
    dlg.figure_reference_edit.setText("Fig. 3")
    assert dlg.final_name() == "Figure 3–Source Data 1"
    assert _ok(dlg).isEnabled()


# ---------------------------------------------------------------------------
# The export run
# ---------------------------------------------------------------------------

@pytest.fixture
def mixed(qapp, isolated_settings, tmp_path):
    ws = Workspace(root=tmp_path / "ws")
    ws.ensure()
    project, shas = tb._mixed(ws)
    return ws, project, shas


def _run(win, profile_id, folder, *, figure_reference="Fig. 2B", sources=False,
         final_name=None):
    profile = _profile(profile_id)
    with patch.object(export_mixin_module.QMessageBox, "information") as info, \
         patch.object(export_mixin_module.QMessageBox, "critical") as critical:
        result = win._run_original_data_export(
            profile, figure_reference, final_name, folder,
            sources or profile.requires_sources, "Fig2B")
    assert not critical.called, critical.call_args
    info.assert_called_once()
    return result, info.call_args.args


ROW_STEMS = ["Fig2B_row1_GAPDH_uncropped", "Fig2B_row2_RhoA_uncropped",
             "Fig2B_row3_Actin_785nm_uncropped"]


def test_writes_logs_and_saves_every_file(mixed, tmp_path):
    ws, project, shas = mixed
    win, path = tb._window(ws, project)
    out = tmp_path / "out"
    out.mkdir()
    result, (_parent, title, body) = _run(win, "plos", out, final_name="S1_raw_images")
    project = win.current_project

    expected = (["Fig2B_blot_transparency.pdf", "Fig2B_blot_transparency_report.json",
                 "Fig2B_blot_transparency_report.html"]
                + [f"{s}.{ext}" for s in ROW_STEMS for ext in ("pdf", "svg")]
                + ["Fig2B_plos_how_to_assemble.txt"])
    assert [p.name for p in result["files"]] == expected
    assert sorted(p.name for p in out.iterdir()) == sorted(expected)

    entries = tb._exports(project)
    assert [e.new_value["format"] for e in entries] == [
        "integrity_report_json", "integrity_report_html", "blot_transparency_pdf",
        *["blot_transparency_page_pdf", "blot_transparency_page_svg"] * 3,
        "assembly_instructions_txt"]
    logged = [Path(e.new_value["path"]).name for e in entries]
    assert logged == [expected[1], expected[2], expected[0], *expected[3:]]   # report first
    for e in entries:
        assert e.new_value["sha256"] == sha256_file(e.new_value["path"])
    pages = entries[3:9]
    assert [(e.target_id, e.asset_sha256, e.field) for e in pages[::2]] == [
        ("blot_01", shas[0], "blot_transparency_page"),
        ("blot_02", shas[1], "blot_transparency_page"),
        ("blot_03", shas[2], "blot_transparency_page")]
    assert [(e.new_value["row"], e.new_value["channel_index"], e.new_value["journal_profile"])
            for e in pages] == [(1, None, "plos"), (1, None, "plos"), (2, None, "plos"),
                                (2, None, "plos"), (3, 0, "plos"), (3, 0, "plos")]
    txt = entries[-1]
    assert (txt.field, txt.target_id) == ("journal_assembly_instructions", project.project.id)
    assert txt.new_value["journal_profile"] == "plos"
    assert txt.new_value["profile_checked"] == "2026-12-15"

    # Saved with every entry.
    saved = json.loads(path.read_text())
    assert [e["new_value"]["format"] for e in saved["operation_log"]
            if e["operation"] == "export_generated"] == [e.new_value["format"] for e in entries]

    # Later reports list the new files.
    formats = {r["format"] for r in collect_exports(project)}
    assert {"blot_transparency_page_pdf", "blot_transparency_page_svg",
            "assembly_instructions_txt"} <= formats
    later = build_integrity_report(project, ws)
    assert sum(r["format"] == "blot_transparency_page_svg" for r in later["exports"]) == 3

    # The instructions list every other file with its hash.
    text = (out / "Fig2B_plos_how_to_assemble.txt").read_text(encoding="utf-8")
    for e in entries[:-1]:
        assert f"  {Path(e.new_value['path']).name} — " in text
        assert f"SHA-256 {e.new_value['sha256']}" in text
    assert "  Fig2B_row3_Actin_785nm_uncropped.svg — page, row 3 (SVG) — SHA-256" in text
    assert f"Made by PysternBlot {__version__} on " in text
    assert "  Final file name: S1_raw_images\n" in text
    pdf_size = os.path.getsize(out / "Fig2B_blot_transparency.pdf")
    note = size_note(_profile("plos"), pdf_size)
    assert note in text and result["size_note"] == note
    assert "molecular-weight markers (not on every row)" in text   # blot_03 has none

    assert title == "Original data exported"
    assert body == ("Saved for PLOS:\n" + "\n".join(expected) + f"\n\n{note}\n\n"
                    "Next: open Fig2B_plos_how_to_assemble.txt for how to assemble the "
                    "files of all panels.")


def test_elife_exports_the_sources_without_the_tick(mixed, tmp_path):
    ws, project, shas = mixed
    win, _path = tb._window(ws, project)
    out = tmp_path / "out"
    out.mkdir()
    result, (_p, _t, body) = _run(win, "elife", out, final_name="Figure 2–Source Data 1")
    sources = [e for e in win.current_project.operation_log
               if e.operation == "source_asset_exported"]
    assert [e.asset_sha256 for e in sources] == shas[:3]
    text = result["instructions"].read_text(encoding="utf-8")
    for n, e in enumerate(sources, start=1):
        assert f"  {Path(e.new_value).name} — source file, row {n} — SHA-256 {e.asset_sha256}" \
            in text
    size = (os.path.getsize(out / "Fig2B_blot_transparency.pdf")
            + sum(os.path.getsize(e.new_value) for e in sources))
    assert result["size_note"] == size_note(_profile("elife"), size)
    assert result["size_note"].startswith("This panel's files are ")
    assert body.count("_source") == 3


def test_no_size_note_without_a_limit(mixed, tmp_path):
    ws, project, _ = mixed
    win, _path = tb._window(ws, project)
    out = tmp_path / "out"
    out.mkdir()
    result, (_p, _t, body) = _run(win, "rup", out, final_name="SourceDataF2")
    assert result["size_note"] is None
    assert "MB" not in body
    assert "\n\nNext: open Fig2B_rup_how_to_assemble.txt" in body


def test_a_failure_says_where_it_stopped(mixed, tmp_path):
    ws, project, _ = mixed
    win, path = tb._window(ws, project)
    out = tmp_path / "out"
    out.mkdir()
    with patch.object(export_mixin_module, "write_row_pages",
                      side_effect=OSError("disk full")), \
         patch.object(export_mixin_module.QMessageBox, "information") as info, \
         patch.object(export_mixin_module.QMessageBox, "critical") as critical:
        assert win._run_original_data_export(
            _profile("plos"), "Fig. 2B", None, out, False, "Fig2B") is None
    assert not info.called
    _parent, title, text = critical.call_args.args
    assert title == "Original data export error"
    assert text == ("The export stopped at the row pages:\ndisk full\n\n"
                    "Files already written are recorded in the project's log.")
    saved = json.loads(path.read_text())
    assert [e["new_value"]["format"] for e in saved["operation_log"]
            if e["operation"] == "export_generated"] == [
        "integrity_report_json", "integrity_report_html", "blot_transparency_pdf"]


def test_the_export_asks_once_for_every_file(mixed, tmp_path):
    ws, project, _ = mixed
    win, _path = tb._window(ws, project)
    out = tmp_path / "out"
    out.mkdir()
    seen = []

    class FakeDialog:
        def __init__(self, parent, figure_reference="", profile=None):
            seen.append(profile.id)

        def exec(self):
            return QDialog.Accepted

        def values(self):
            return "Fig. 2B", str(out), False          # eLife requires sources anyway

        def final_name(self):
            return "Figure 2–Source Data 1"

    def export(answer):
        with patch.object(export_mixin_module, "BlotTransparencyDialog", FakeDialog), \
             patch.object(export_mixin_module.QMessageBox, "information"), \
             patch.object(export_mixin_module.QMessageBox, "question",
                          return_value=answer) as question:
            win.export_original_data_for_journal("elife")
        return question

    assert not export(export_mixin_module.QMessageBox.Yes).called
    assert seen == ["elife"]
    n = len(win.current_project.operation_log)
    written = sorted(p.name for p in out.iterdir())
    assert len(written) == 3 + 6 + 3 + 1              # combined, pages, sources, txt

    question = export(export_mixin_module.QMessageBox.No)
    question.assert_called_once()
    listed = question.call_args.args[2]
    assert all(name in listed for name in written)
    assert len(win.current_project.operation_log) == n


def test_refusals(mixed):
    ws, project, _ = mixed
    win, _path = tb._window(ws, project)
    for blot in win.current_project.panel.blots:
        blot.included_in_final = False
    with patch.object(export_mixin_module.QMessageBox, "information") as info, \
         patch.object(export_mixin_module, "BlotTransparencyDialog") as dialog:
        win.export_original_data_for_journal("plos")
    assert not dialog.called
    assert info.call_args.args[1] == "Original data for journals"
    assert "No blot or channel is included" in info.call_args.args[2]


def test_plain_transparency_export_writes_no_journal_files(mixed, tmp_path):
    ws, project, _ = mixed
    win, _path = tb._window(ws, project)
    out = tmp_path / "out"
    out.mkdir()
    tb._run(win, out)
    assert len(list(out.iterdir())) == 3
    assert not list(out.glob("*.svg")) and not list(out.glob("*.txt"))


# ---------------------------------------------------------------------------
# The Export dialog's journal section
# ---------------------------------------------------------------------------

@pytest.fixture
def blot_window(qapp, isolated_settings, tmp_path):
    win, _project, _previews = tp._ecl_window(tmp_path)
    yield win
    win.close()


def _dialog():
    return ExportDialog("figure", canvas_text=None, canvas_prefix=True, blot_name="Blot 1")


def test_purpose_label_and_intro(qapp, isolated_settings):
    purpose = next(p for p in export_dialog.PURPOSES if p.id == JOURNAL_SUPPORTING)
    assert purpose.label == "Original data for journals"
    assert purpose.intro == (
        "Uncropped blots, source files and the integrity report of this panel, prepared for "
        "a journal. PysternBlot exports one panel at a time: you assemble the files of all "
        "panels into what the journal asks for.")
    dlg = _dialog()
    texts = [w.text() for w in dlg.findChildren(QLabel)]
    assert export_dialog.ONE_PIECE_HEADING == "Or export one piece:"
    assert "Or export one piece:" in texts
    assert export_dialog.JOURNAL_RESULT_TEXT in texts


def test_journal_picker_lists_the_profiles_then_other(qapp, isolated_settings):
    dlg = _dialog()
    combo = dlg.journal_combo
    assert [combo.itemData(i) for i in range(combo.count())] == [p.id for p in PROFILES]
    assert combo.itemText(combo.count() - 1) == "Other journal"
    assert dlg.current_journal().id == "jcs"
    assert dlg.journal_button.text() == "Export for Journal of Cell Science…"
    dlg.select_journal(OTHER_ID)
    assert dlg.journal_button.text() == "Export for another journal…"


def _detail_texts(dlg, profile_id):
    dlg.select_journal(profile_id)
    return [w.text() for w in dlg.journal_details[dlg.journal_combo.currentIndex()].findChildren(QLabel)]


def test_details_of_a_profile(qapp, isolated_settings):
    dlg = _dialog()
    texts = _detail_texts(dlg, "elife")
    elife = _profile("elife")
    for expected in ("Asks for:", elife.asks, "Delivery:", "One zipped folder per figure",
                     "Final file name:", "Labels required:", "Size limit:",
                     "100 MB for each source data file", "When:", elife.timing, "Sources:",
                     "Checked on 2026-12-15; check the journal's current author guidelines."):
        assert expected in texts, expected
    assert any(elife.sources[0].url in t for t in texts)
    texts = _detail_texts(dlg, "rup")
    assert "None stated" in texts and "One file per figure" in texts
    assert "Checked on 2026-12-14 and 2026-12-15; check the journal's current author " \
        "guidelines." in texts
    assert "None set by the journal" in _detail_texts(dlg, "nature")


def test_details_of_other_journal(qapp, isolated_settings):
    other = _profile(OTHER_ID)
    texts = _detail_texts(_dialog(), OTHER_ID)
    assert "Asks for:" in texts and other.asks in texts
    for absent in ("Delivery:", "Final file name:", "Size limit:", "Sources:"):
        assert absent not in texts


def test_journal_button_dispatches_the_profile_id(blot_window):
    calls = []

    def fake_exec(dlg):
        dlg.select_purpose(JOURNAL_SUPPORTING)
        dlg.select_journal("rup")
        dlg.journal_button.click()
        return dlg.result()

    with patch.object(ExportDialog, "exec", fake_exec), \
         patch.object(MainWindow, "export_original_data_for_journal",
                      lambda self, pid: calls.append(pid)):
        blot_window.export_btn.click()
    assert calls == ["rup"]


def test_the_journal_is_remembered(qapp, isolated_settings):
    dlg = _dialog()
    dlg.select_journal("elife")
    assert QSettings().value("export_dialog/journal_profile") == "elife"
    assert _dialog().current_journal().id == "elife"
    QSettings().setValue("export_dialog/journal_profile", "no_such_journal")
    assert _dialog().current_journal().id == "jcs"


def test_failing_settings_do_not_break_the_journal_picker(qapp, isolated_settings):
    class Broken:
        def value(self, *a, **k):
            raise RuntimeError("settings unavailable")

        def setValue(self, *a, **k):
            raise RuntimeError("settings unavailable")

    with patch.object(export_dialog, "_settings", lambda: Broken()):
        dlg = _dialog()
        assert dlg.current_journal().id == "jcs"
        dlg.select_journal("plos")
        assert dlg.journal_button.text() == "Export for PLOS…"
