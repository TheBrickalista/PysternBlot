# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only

"""
panel.figure_reference (1.5.0): where the panel appears in the publication
("Fig. 2B"). Optional free text; old projects load with None; every change
is one logged figure_reference_changed entry (old -> new), then a save; it
is in the integrity report (JSON always, HTML only when set).
"""

from __future__ import annotations

import io
import json
import os
import sys
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pytest
import tifffile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).parent))

from test_source_export import _minimal_ladder, _minimal_project, _write_asset

from pysternblot.integrity import build_integrity_report, write_integrity_html
from pysternblot.logchain import verify_log_chain
from pysternblot.migrations import required_format_version
from pysternblot.models import AssetEntry, Blot, Crop, CropTemplate, Panel, ProteinLabel
from pysternblot.storage import Workspace
from pysternblot.ui import project_io_mixin


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication(sys.argv)


def _tiff_bytes(arr: np.ndarray) -> bytes:
    buf = io.BytesIO()
    tifffile.imwrite(buf, arr)
    return buf.getvalue()


def _project(ws: Workspace):
    sha = _write_asset(ws.root, _tiff_bytes(np.full((150, 200), 1000, dtype=np.uint16)), ".tif")
    blot = Blot(id="blot_01", asset_sha256=sha, crop=Crop(x=0, y=0, w=200, h=150),
                ladder=_minimal_ladder(), protein_label=ProteinLabel(text="A"))
    asset = AssetEntry(sha256=sha, stored_original_path=str(ws.asset_original_file(sha)))
    project = _minimal_project([blot], assets={sha: asset})
    project.panel.crop_template = CropTemplate(w=200.0, h=150.0)
    return project


def _workspace(tmp_path) -> Workspace:
    ws = Workspace(root=tmp_path / "ws")
    ws.ensure()
    return ws


def _window(tmp_path):
    from pysternblot.ui.main_window import MainWindow
    ws = _workspace(tmp_path)
    project = _project(ws)
    path = ws.save_project(project)
    win = MainWindow(ws)
    win.current_project = ws.load_project(str(path))
    win.refresh_previews()
    return win, path


def _ref_entries(project):
    return [e for e in project.operation_log if e.operation == "figure_reference_changed"]


def _edit(win, text):
    win.figure_reference_edit.setText(text)
    win._on_figure_reference_edited()


# ---------------------------------------------------------------------------
# Model and file
# ---------------------------------------------------------------------------

class TestModel:

    def test_default_is_none(self):
        assert Panel.model_fields["figure_reference"].default is None

    def test_old_project_loads_with_none(self, tmp_path):
        ws = _workspace(tmp_path)
        path = ws.save_project(_project(ws))
        data = json.loads(path.read_text())
        del data["panel"]["figure_reference"]            # as written before 1.5.0
        path.write_text(json.dumps(data))
        assert ws.load_project(str(path)).panel.figure_reference is None

    def test_saved_and_reloaded(self, tmp_path):
        ws = _workspace(tmp_path)
        project = _project(ws)
        project.panel.figure_reference = "Fig. S3A"
        path = ws.save_project(project)
        assert json.loads(path.read_text())["panel"]["figure_reference"] == "Fig. S3A"
        assert ws.load_project(str(path)).panel.figure_reference == "Fig. S3A"

    def test_unset_is_saved_as_null(self, tmp_path):
        ws = _workspace(tmp_path)
        path = ws.save_project(_project(ws))
        assert json.loads(path.read_text())["panel"]["figure_reference"] is None

    def test_no_format_bump(self, tmp_path):
        ws = _workspace(tmp_path)
        project = _project(ws)
        project.panel.figure_reference = "Fig. 2B"
        assert required_format_version(project) == 1


# ---------------------------------------------------------------------------
# Editing: one logged entry per change, then a save
# ---------------------------------------------------------------------------

class TestEditing:

    def test_each_change_is_one_logged_entry_and_saved(self, qapp, tmp_path):
        win, path = _window(tmp_path)
        project = win.current_project
        n = len(project.operation_log)

        _edit(win, "  Fig. 2B ")
        (entry,) = _ref_entries(project)
        assert len(project.operation_log) == n + 1
        assert (entry.target_type, entry.target_id, entry.field) == \
            ("project", project.project.id, "panel.figure_reference")
        assert (entry.old_value, entry.new_value) == (None, "Fig. 2B")
        assert win.figure_reference_edit.text() == "Fig. 2B"          # trimmed
        assert json.loads(path.read_text())["panel"]["figure_reference"] == "Fig. 2B"

        _edit(win, "Fig. 3C")
        _edit(win, "")                                                # cleared
        entries = _ref_entries(project)
        assert [(e.old_value, e.new_value) for e in entries] == [
            (None, "Fig. 2B"), ("Fig. 2B", "Fig. 3C"), ("Fig. 3C", None)]
        assert len(project.operation_log) == n + 3
        assert json.loads(path.read_text())["panel"]["figure_reference"] is None
        assert verify_log_chain(project).status == "ok"

    def test_unchanged_edit_logs_nothing(self, qapp, tmp_path):
        win, path = _window(tmp_path)
        _edit(win, "Fig. 2B")
        n = len(win.current_project.operation_log)
        before = path.read_bytes()
        _edit(win, "Fig. 2B")
        _edit(win, " Fig. 2B  ")          # same once trimmed
        assert len(win.current_project.operation_log) == n
        assert path.read_bytes() == before

    def test_empty_field_on_unset_reference_logs_nothing(self, qapp, tmp_path):
        win, _path = _window(tmp_path)
        n = len(win.current_project.operation_log)
        _edit(win, "   ")
        assert len(win.current_project.operation_log) == n
        assert win.current_project.panel.figure_reference is None

    def test_set_figure_reference_reports_a_change(self, qapp, tmp_path):
        win, _path = _window(tmp_path)
        assert win.set_figure_reference("Fig. 4") is True
        assert win.set_figure_reference("Fig. 4") is False
        assert len(_ref_entries(win.current_project)) == 1

    def test_read_only_is_refused_and_the_field_reverted(self, qapp, tmp_path):
        win, path = _window(tmp_path)
        _edit(win, "Fig. 2B")
        win._set_read_only(win.current_project, True)
        n = len(win.current_project.operation_log)
        before = path.read_bytes()
        with patch.object(project_io_mixin.QMessageBox, "information") as info:
            _edit(win, "Fig. 9")
        info.assert_called_once()
        assert win.current_project.panel.figure_reference == "Fig. 2B"
        assert win.figure_reference_edit.text() == "Fig. 2B"
        assert len(win.current_project.operation_log) == n
        assert path.read_bytes() == before

    def test_field_shows_the_loaded_project_value(self, qapp, tmp_path):
        win, _path = _window(tmp_path)
        win.current_project.panel.figure_reference = "Fig. 5A"
        win._sync_controls_from_project()
        assert win.figure_reference_edit.text() == "Fig. 5A"


# ---------------------------------------------------------------------------
# Integrity report
# ---------------------------------------------------------------------------

class TestReport:

    def test_json_always_has_it(self, tmp_path):
        ws = _workspace(tmp_path)
        project = _project(ws)
        assert build_integrity_report(project, ws)["panel"]["figure_reference"] is None
        project.panel.figure_reference = "Fig. 2B"
        assert build_integrity_report(project, ws)["panel"]["figure_reference"] == "Fig. 2B"

    def test_html_only_when_set_and_escaped(self, tmp_path):
        ws = _workspace(tmp_path)
        project = _project(ws)
        html = write_integrity_html(build_integrity_report(project, ws), tmp_path / "a.html").read_text()
        assert "Figure reference" not in html

        project.panel.figure_reference = 'Fig. 2B <script>alert("x")</script>'
        html = write_integrity_html(build_integrity_report(project, ws), tmp_path / "b.html").read_text()
        assert ("<p><strong>Figure reference:</strong> Fig. 2B "
                "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;</p>") in html
        assert "<script>" not in html
