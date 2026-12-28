# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only

"""Lab-book attachments in exports: the optional documentation appendix
of the Blot transparency PDF (off by default, never in journal exports
unless ticked), the experiment sheet's list, and the lab book files'
attachments/ folder (byte for byte)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
import test_blot_transparency as tb
from PySide6.QtCore import QCoreApplication, QSettings
from PySide6.QtWidgets import QApplication
from test_journal_original_data import _profile
from test_lab_book import T0, T1
from test_lab_book_attachments import _attach, _jpeg, _pdf, _png

from pysternblot import lab_book_exports as lbx
from pysternblot import labbook
from pysternblot.experiment_sheet import write_experiment_sheet_pdf
from pysternblot.integrity import build_integrity_report, write_integrity_json
from pysternblot.storage import Workspace, sha256_file
from pysternblot.transparency import (
    APPENDIX_DECODED,
    APPENDIX_PDF,
    APPENDIX_TITLE,
    write_blot_transparency_pdf,
)
from pysternblot.ui import export_mixin as export_mixin_module
from pysternblot.ui import lab_book_export_mixin as lb_mixin_module
from pysternblot.ui.transparency_dialog import APPENDIX_TEXT, BlotTransparencyDialog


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


@pytest.fixture
def linked(qapp, isolated_settings, tmp_path):
    """The transparency tests' mixed project (rows: blot_01, blot_02,
    blot_03 ch0; blot_04 not in the figure) with three attachments: a JPEG
    on blot_01, a PDF on blot_03's channel 0, a PNG on blot_04."""
    ws = Workspace(root=tmp_path / "ws")
    ws.ensure()
    project, _shas = tb._mixed(ws)
    files = tmp_path / "files"
    files.mkdir()
    refs = {
        "photo": _attach(project, ws, _jpeg(files / "gel photo.jpg"),
                         links=[{"kind": "blot", "blot_id": "blot_01"}]),
        "protocol": _attach(project, ws, _pdf(files / "protocol.pdf"), kind="protocol",
                            links=[{"kind": "channel", "blot_id": "blot_03",
                                    "channel_index": 0}]),
        "spare": _attach(project, ws, _png(files / "spare.png"), kind="ponceau",
                         links=[{"kind": "blot", "blot_id": "blot_04"}]),
    }
    return ws, project, refs


def _pdf_texts(ws, project, out: Path, appendix: bool):
    out.mkdir(exist_ok=True)
    project.panel.figure_reference = "Fig. 2B"
    report = build_integrity_report(project, ws)
    json_path = write_integrity_json(report, out / "r.json")
    pages = write_blot_transparency_pdf(
        out / "t.pdf", project=project, workspace=ws, report=report,
        report_json_name="r.json", report_json_sha256=sha256_file(str(json_path)),
        exported_utc=tb.EXPORTED_UTC, documentation_appendix=appendix)
    return pages, [" ".join(t.split()) for t in tb._page_texts(out / "t.pdf")]


# ---------------------------------------------------------------------------
# Documentation appendix
# ---------------------------------------------------------------------------

def test_appendix_absent_by_default_present_when_asked(linked, tmp_path):
    ws, project, refs = linked
    pages, texts = _pdf_texts(ws, project, tmp_path / "plain", appendix=False)
    assert pages == 4
    assert not any(APPENDIX_TITLE in t for t in texts)

    pages, texts = _pdf_texts(ws, project, tmp_path / "appendix", appendix=True)
    assert pages == 6                                   # one page per linked attachment
    assert "Documentation appendix" in texts[0]          # the cover says where it is
    photo, protocol = texts[4], texts[5]
    assert APPENDIX_TITLE in photo and "Not part of the figure's data." in photo
    assert "gel photo.jpg" in photo and refs["photo"].sha256 in photo
    assert APPENDIX_DECODED in photo
    assert "decoded from the stored file; no further compression" in photo
    assert "Linked to figure row 1" in photo
    assert "protocol.pdf" in protocol and APPENDIX_PDF in protocol
    assert "Linked to figure row 3" in protocol
    assert not any("spare.png" in t for t in texts)      # blot_04 is not in the figure


def test_appendix_with_a_missing_file_does_not_fail(linked, tmp_path):
    ws, project, refs = linked
    labbook.attachment_file(ws, refs["photo"].sha256).unlink()
    pages, texts = _pdf_texts(ws, project, tmp_path / "out", appendix=True)
    assert pages == 6
    assert "file missing from workspace" in texts[4]
    assert APPENDIX_DECODED not in texts[4]


def test_dialog_offers_the_appendix_unticked(qapp):
    plain = BlotTransparencyDialog(None, "Fig. 1")
    assert plain.appendix_cb is None and plain.documentation_appendix() is False
    offered = BlotTransparencyDialog(None, "Fig. 1", appendix=True)
    assert offered.appendix_cb.text() == APPENDIX_TEXT
    assert not offered.appendix_cb.isChecked() and offered.documentation_appendix() is False
    offered.appendix_cb.setChecked(True)
    assert offered.documentation_appendix() is True


def test_window_offers_the_appendix_only_with_linked_attachments(linked):
    ws, project, refs = linked
    win, _path = tb._window(ws, project)
    assert win._figure_rows_have_attachments()
    p = win.current_project
    for key in ("photo", "protocol"):
        labbook.unlink_attachment(p, refs[key].sha256, timestamp_utc=T1)
    assert not win._figure_rows_have_attachments()       # only blot_04's is left
    win.close()


def _transparency(win, folder, appendix):
    with patch.object(export_mixin_module.QMessageBox, "information"), \
         patch.object(export_mixin_module.QMessageBox, "critical") as critical:
        result = win._run_blot_transparency_export("Fig. 2B", folder, False,
                                                   documentation_appendix=appendix)
    assert not critical.called, critical.call_args
    return result


def test_window_transparency_logs_the_appendix_only_when_ticked(linked, tmp_path):
    ws, project, _refs = linked
    win, _path = tb._window(ws, project)
    for appendix in (False, True):
        out = tmp_path / str(appendix)
        out.mkdir()
        n0 = len(win.current_project.operation_log)
        result = _transparency(win, out, appendix)
        assert result["pages"] == (6 if appendix else 4)
        entries = [e for e in win.current_project.operation_log[n0:]
                   if e.operation == "export_generated"]
        for e in entries[:2]:
            assert ("documentation_appendix" in e.new_value) is appendix
    win.close()


def _journal(win, folder, **kw):
    profile = _profile("plos")
    with patch.object(export_mixin_module.QMessageBox, "information"), \
         patch.object(export_mixin_module.QMessageBox, "critical") as critical:
        result = win._run_original_data_export(profile, "Fig. 2B", None, folder, False,
                                               "Fig2B", **kw)
    assert not critical.called, critical.call_args
    return result


def test_journal_export_without_the_appendix_unless_ticked(linked, tmp_path):
    ws, project, _refs = linked
    win, _path = tb._window(ws, project)
    plain = tmp_path / "plain"
    plain.mkdir()
    _journal(win, plain)
    pdf = next(plain.glob("*transparency*.pdf"))
    assert not any(APPENDIX_TITLE in t for t in tb._page_texts(pdf))
    ticked = tmp_path / "ticked"
    ticked.mkdir()
    _journal(win, ticked, documentation_appendix=True)
    pdf = next(ticked.glob("*transparency*.pdf"))
    assert any(APPENDIX_TITLE in t for t in tb._page_texts(pdf))
    # The per-row journal pages never carry it.
    row_pdfs = list(ticked.glob("*_row*.pdf"))
    assert row_pdfs
    for row_pdf in row_pdfs:
        assert not any(APPENDIX_TITLE in t for t in tb._page_texts(row_pdf))
    win.close()


# ---------------------------------------------------------------------------
# Experiment sheet and lab book files
# ---------------------------------------------------------------------------

def _sheet_text(project, path: Path, workspace) -> str:
    write_experiment_sheet_pdf(path, project, version="1.6.0", exported_utc=T0,
                               workspace=workspace)
    return " ".join(" ".join(tb._page_texts(path)).split())


def test_experiment_sheet_lists_attachments(linked, tmp_path):
    ws, project, refs = linked
    text = _sheet_text(project, tmp_path / "s.pdf", ws)
    assert "Attachments" in text
    for ref in refs.values():
        assert ref.name in text and ref.sha256 in text
    assert "file missing from workspace" not in text
    labbook.attachment_file(ws, refs["spare"].sha256).unlink()
    text = _sheet_text(project, tmp_path / "s2.pdf", ws)
    assert text.count("file missing from workspace") == 1


def test_lab_book_files_carry_attachments_byte_exact(linked, tmp_path):
    ws, project, refs = linked
    missing: list[str] = []
    labbook.attachment_file(ws, refs["spare"].sha256).unlink()
    written = lbx.write_lab_book_files(tmp_path / "nb", project, workspace=ws, missing=missing)
    copies = {p.name: p for p, fmt in written if fmt == lbx.FMT_ATTACHMENT}
    assert set(copies) == {f"{refs['photo'].sha256}.jpg", f"{refs['protocol'].sha256}.pdf"}
    for key in ("photo", "protocol"):
        p = copies[next(n for n in copies if n.startswith(refs[key].sha256))]
        assert p.parent == tmp_path / "nb" / "attachments"
        assert sha256_file(str(p)) == refs[key].sha256
    assert missing == ["spare.png"]
    data = json.loads((tmp_path / "nb" / "lab_book.json").read_text(encoding="utf-8"))
    assert len(data["attachments"]) == 3


def test_window_lab_book_files_log_each_attachment(linked, tmp_path):
    ws, project, refs = linked
    win, path = tb._window(ws, project)
    labbook.attachment_file(ws, refs["spare"].sha256).unlink()
    n0 = len(win.current_project.operation_log)
    with patch.object(lb_mixin_module.QMessageBox, "information") as info, \
         patch.object(lb_mixin_module.QMessageBox, "critical") as critical:
        files = win._run_lab_book_files_export(tmp_path / "nb")
    assert not critical.called
    assert "Attachments missing from the workspace, not copied:\nspare.png" \
        in info.call_args.args[2]
    entries = [e for e in win.current_project.operation_log[n0:]
               if e.operation == "export_generated" and e.new_value["format"] == lbx.FMT_ATTACHMENT]
    assert len(entries) == 2
    for e in entries:
        assert e.new_value["sha256"] == sha256_file(e.new_value["path"])
        assert Path(e.new_value["path"]) in files
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert len(saved["operation_log"]) == len(win.current_project.operation_log)
    win.close()
