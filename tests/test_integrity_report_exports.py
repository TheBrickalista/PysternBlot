# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only

"""
The standalone integrity reports (Figure tab: Export Integrity Report and
Export Detailed Report) record each file they write with its SHA-256:

  - one export_generated entry per file (format integrity_report_json /
    integrity_report_html, field integrity_report / detailed_integrity_report),
    then a save; integrity_report_generated / detailed_integrity_report_generated
    are still logged (the detailed one before the files are written, so the
    report contains its own generation event);
  - the next report lists the files as ok, then changed after an edit;
  - a project whose log has only the old *_generated entries gets the same
    exports section as before (those entries are not exports);
  - a failure saves what was logged; read-only projects still refuse.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from unittest.mock import patch

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import test_export_hashes as th
from test_export_hashes import _empty_project, _log, _log_export

from pysternblot.integrity import build_integrity_report, collect_exports
from pysternblot.logchain import verify_log_chain
from pysternblot.storage import Workspace, sha256_file
from pysternblot.ui import export_mixin as export_mixin_module

qapp = th.qapp  # the session QApplication fixture

BUTTONS = [
    ("export_integrity_report", "integrity_report", "integrity_report_generated",
     "_integrity_report"),
    ("export_detailed_integrity_report", "detailed_integrity_report",
     "detailed_integrity_report_generated", "_detailed_integrity_report"),
]


def _run(win, method: str, folder: Path):
    """Run a report button headless; returns the critical-message mock."""
    p1, p2, p3, p4 = th._patched_dialogs(folder=str(folder))
    with p1, p2, p3, p4 as critical:
        getattr(win, method)()
    return critical


def _on_disk(win, project) -> dict:
    path = win.workspace.projects_dir / project.project.id / "project.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _report_files(folder: Path, suffix: str) -> tuple[Path, Path]:
    (json_path,) = folder.glob(f"*{suffix}.json")
    return json_path, json_path.with_suffix(".html")


@pytest.mark.parametrize("method, field, generated_op, suffix", BUTTONS,
                         ids=["standard", "detailed"])
def test_each_report_file_is_logged_with_its_hash_and_saved(qapp, tmp_path, method, field,
                                                            generated_op, suffix):
    win, project, _blot = th._ecl_window(tmp_path)
    folder = tmp_path / "reports"
    folder.mkdir()
    n_before = len(project.operation_log)

    critical = _run(win, method, folder)
    assert not critical.called, critical.call_args

    json_path, html_path = _report_files(folder, suffix)
    new = project.operation_log[n_before:]
    assert [e.operation for e in new] == [generated_op, "export_generated", "export_generated"]
    generated, logged_json, logged_html = new
    assert generated.new_value == {"json": str(json_path), "html": str(html_path)}
    for entry, path, fmt in ((logged_json, json_path, "integrity_report_json"),
                             (logged_html, html_path, "integrity_report_html")):
        assert entry.field == field and entry.target_type == "export"
        assert entry.target_id == project.project.id
        assert entry.new_value == {"path": str(path), "format": fmt,
                                   "sha256": sha256_file(str(path)),
                                   "size_bytes": path.stat().st_size}
    assert verify_log_chain(project).status == "ok"
    # Saved: the entries are on disk.
    disk_ops = [e["operation"] for e in _on_disk(win, project)["operation_log"]]
    assert disk_ops[-3:] == [generated_op, "export_generated", "export_generated"]


def test_detailed_report_contains_its_own_generation_event(qapp, tmp_path):
    win, _project, _blot = th._ecl_window(tmp_path)
    folder = tmp_path / "reports"
    folder.mkdir()
    _run(win, "export_detailed_integrity_report", folder)
    json_path, _html = _report_files(folder, "_detailed_integrity_report")
    log = json.loads(json_path.read_text(encoding="utf-8"))["operation_log"]
    assert log[-1]["operation"] == "detailed_integrity_report_generated"


@pytest.mark.parametrize("method, field, generated_op, suffix", BUTTONS,
                         ids=["standard", "detailed"])
def test_next_report_lists_the_files_ok_then_changed(qapp, tmp_path, method, field,
                                                     generated_op, suffix):
    win, project, _blot = th._ecl_window(tmp_path)
    folder = tmp_path / "reports"
    folder.mkdir()
    _run(win, method, folder)
    json_path, html_path = _report_files(folder, suffix)

    rows = {r["path"]: r for r in build_integrity_report(project, win.workspace)["exports"]}
    for path, fmt in ((json_path, "integrity_report_json"), (html_path, "integrity_report_html")):
        row = rows[str(path)]
        assert (row["status"], row["format"], row["field"]) == ("ok", fmt, field)
        assert row["recorded_sha256"] == row["current_sha256"] == sha256_file(str(path))

    html_path.write_text(html_path.read_text(encoding="utf-8") + "<!-- edited -->",
                         encoding="utf-8")
    rows = {r["path"]: r for r in build_integrity_report(project, win.workspace)["exports"]}
    assert rows[str(html_path)]["status"] == "changed"
    assert rows[str(json_path)]["status"] == "ok"


def test_both_buttons_one_after_the_other(qapp, tmp_path):
    win, project, _blot = th._ecl_window(tmp_path)
    folder = tmp_path / "reports"
    folder.mkdir()
    for method, *_rest in BUTTONS:
        assert not _run(win, method, folder).called
    exports = collect_exports(project)
    assert [(r["field"], r["format"], r["status"]) for r in exports] == [
        ("integrity_report", "integrity_report_json", "ok"),
        ("integrity_report", "integrity_report_html", "ok"),
        ("detailed_integrity_report", "integrity_report_json", "ok"),
        ("detailed_integrity_report", "integrity_report_html", "ok"),
    ]


def test_old_generated_entries_leave_the_exports_section_unchanged(tmp_path):
    # A project logged before this change: the report buttons wrote only
    # integrity_report_generated / detailed_integrity_report_generated.
    figure = tmp_path / "fig.png"
    figure.write_bytes(b"\x89PNG exported bytes")
    old_json = tmp_path / "p_integrity_report.json"
    old_html = tmp_path / "p_integrity_report.html"
    old_json.write_text("{}")
    old_html.write_text("<html></html>")

    without = _empty_project()
    _log_export(without, figure)

    with_old = _empty_project()
    _log(with_old, "integrity_report_generated", field="integrity_report",
         new_value={"json": str(old_json), "html": str(old_html)})
    _log_export(with_old, figure)
    _log(with_old, "detailed_integrity_report_generated", field="detailed_integrity_report",
         new_value={"json": str(old_json), "html": str(old_html)})

    ws = Workspace(tmp_path / "ws")

    def section(project):
        rows = build_integrity_report(project, ws)["exports"]
        # log_index and timestamps differ with the extra entries; nothing else may.
        return [{k: v for k, v in r.items() if k not in ("log_index", "timestamp_utc")} for r in rows]

    assert section(with_old) == section(without)
    (row,) = section(with_old)
    assert row["path"] == str(figure) and row["status"] == "ok"
    assert (build_integrity_report(with_old, ws)["exports_summary"]
            == build_integrity_report(without, ws)["exports_summary"])


@pytest.mark.parametrize("method, field, generated_op, suffix", BUTTONS,
                         ids=["standard", "detailed"])
def test_failure_saves_what_was_logged(qapp, tmp_path, monkeypatch, method, field,
                                       generated_op, suffix):
    win, project, _blot = th._ecl_window(tmp_path)
    folder = tmp_path / "reports"
    folder.mkdir()
    real = export_mixin_module._ExportMixin._log_export
    calls = []

    def fail_on_html(self, path, **kwargs):
        calls.append(path)
        if path.endswith(".html"):
            raise OSError("disk went away")
        return real(self, path, **kwargs)

    monkeypatch.setattr(export_mixin_module._ExportMixin, "_log_export", fail_on_html)
    critical = _run(win, method, folder)
    assert critical.called and "disk went away" in critical.call_args.args[-1]
    disk_log = _on_disk(win, project)["operation_log"]
    assert disk_log[-2]["operation"] == generated_op
    assert disk_log[-1]["operation"] == "export_generated"
    assert disk_log[-1]["new_value"]["format"] == "integrity_report_json"


@pytest.mark.parametrize("method", [m for m, *_ in BUTTONS], ids=["standard", "detailed"])
def test_read_only_project_still_refuses(qapp, tmp_path, method):
    win, project, _blot = th._ecl_window(tmp_path)
    win._set_read_only(project, True)
    folder = tmp_path / "reports"
    folder.mkdir()
    n = len(project.operation_log)
    with patch.object(export_mixin_module.QFileDialog, "getExistingDirectory",
                      return_value=str(folder)) as ask, \
         patch("pysternblot.ui.project_io_mixin.QMessageBox.information") as info:
        getattr(win, method)()
    assert info.called and not ask.called
    assert list(folder.iterdir()) == [] and len(project.operation_log) == n
