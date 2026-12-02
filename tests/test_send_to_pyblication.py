# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only

"""
Send to Pyblication (--project ID --export-to PATH), Pyblication's M9c round
trip:

  - main.parse_export_to_arg / check_export_to: valid, relative, wrong
    suffix, missing folder, without --project; main() passes them to run();
  - the action exists only with a valid --export-to, in the toolbar and on
    the Final Result tab, never in a menu bar; it is enabled only while the
    --project project is open (disabled if that project was not found);
  - send: atomic write (no .part left, PATH never half-written), one
    export_generated entry with the file's sha256, a save, and
    plugin.identify(PATH) finds the project;
  - overwrite guard, before rendering and again right before os.replace;
  - refused in read-only mode;
  - plugin.describe()["open_project_send"] builds the right command.
"""

from __future__ import annotations

import hashlib
import os
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QMenuBar, QMessageBox
from test_pdf_export import _ecl_window

from pysternblot import app as app_module
from pysternblot import main as main_module
from pysternblot import paths, plugin
from pysternblot.logchain import append_log_entry, verify_log_chain
from pysternblot.models import OperationLogEntry
from pysternblot.storage import Workspace
from pysternblot.ui import export_mixin as export_mixin_module
from pysternblot.ui.main_window import MainWindow


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv)
    return app


@pytest.fixture
def dialogs(monkeypatch):
    """Record every message box instead of showing it."""
    shown: list[tuple[str, str, str]] = []

    def recorder(kind):
        def _show(_parent, title, text, *a, **k):
            shown.append((kind, title, text))
            return QMessageBox.Ok
        return _show

    for kind in ("information", "warning", "critical"):
        monkeypatch.setattr(QMessageBox, kind, staticmethod(recorder(kind)))
    return shown


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _exports(project) -> list[OperationLogEntry]:
    return [e for e in project.operation_log if e.operation == "export_generated"]


def _no_parts(folder: Path) -> bool:
    return not [p for p in folder.iterdir() if p.name.endswith(".part")]


@pytest.fixture
def sending(qapp, tmp_path, dialogs):
    """A window on an ECL project, launched with --export-to PATH."""
    win, project, _previews = _ecl_window(tmp_path)
    panels = tmp_path / "pyb" / "panels"
    panels.mkdir(parents=True)
    target = panels / "blot.pdf"
    win.enable_send_to_pyblication(project.project.id, str(target))
    yield win, project, target
    win.close()


# ===========================================================================
# Command line
# ===========================================================================

class TestParsing:

    @pytest.mark.parametrize("argv, expected", [
        (["--project", "p1", "--export-to", "/x/blot.pdf"], "/x/blot.pdf"),
        (["--export-to=/x/blot.pdf", "--project=p1"], "/x/blot.pdf"),
        (["--export-to"], None),
        (["--export-to="], None),
        (["--project", "p1"], None),
        ([], None),
    ])
    def test_parse(self, argv, expected):
        assert main_module.parse_export_to_arg(argv) == expected

    def test_valid(self, tmp_path):
        path = str(tmp_path / "blot.pdf")
        assert main_module.check_export_to(path, "p1") == (path, None)

    def test_upper_case_suffix_is_accepted(self, tmp_path):
        path = str(tmp_path / "blot.PDF")
        assert main_module.check_export_to(path, "p1") == (path, None)

    def test_not_given_is_not_an_error(self):
        assert main_module.check_export_to(None, "p1") == (None, None)

    @pytest.mark.parametrize("make_path, project_id, why", [
        (lambda t: "blot.pdf", "p1", "must be absolute"),
        (lambda t: str(t / "blot.svg"), "p1", "must end in .pdf"),
        (lambda t: str(t / "blot"), "p1", "must end in .pdf"),
        (lambda t: str(t / "missing" / "blot.pdf"), "p1", "folder does not exist"),
        (lambda t: str(t / "blot.pdf"), None, "only works together with --project"),
    ], ids=["relative", "svg", "no_suffix", "missing_folder", "no_project"])
    def test_invalid(self, tmp_path, make_path, project_id, why):
        path, error = main_module.check_export_to(make_path(tmp_path), project_id)
        assert path is None
        assert why in error
        assert error.startswith("--export-to was ignored")

    def test_main_passes_options_to_run(self, tmp_path):
        target = str(tmp_path / "blot.pdf")
        with patch.object(app_module, "run") as run:
            main_module.main(["--project", "p1", "--export-to", target])
        run.assert_called_once_with(project_id="p1", export_to=target)

    def test_main_passes_the_reason_when_invalid(self):
        with patch.object(app_module, "run") as run:
            main_module.main(["--project", "p1", "--export-to", "rel.pdf"])
        kwargs = run.call_args.kwargs
        assert kwargs["project_id"] == "p1"
        assert "export_to" not in kwargs
        assert "must be absolute" in kwargs["export_to_error"]

    def test_main_without_the_option_is_unchanged(self):
        with patch.object(app_module, "run") as run:
            main_module.main(["--project", "p1"])
        run.assert_called_once_with(project_id="p1")
        with patch.object(app_module, "run") as run:
            main_module.main([])
        run.assert_called_once_with()


# ===========================================================================
# Where the action appears
# ===========================================================================

class TestActionVisibility:

    def test_absent_without_export_to(self, qapp, tmp_path):
        ws = Workspace(root=tmp_path / "ws")
        ws.ensure()
        win = MainWindow(ws)
        try:
            assert not win.send_to_pyblication_action.isVisible()
            assert win.send_to_pyblication_btn.isHidden()
            assert not win.findChildren(QMenuBar)
            # Calling it does nothing at all.
            win.send_to_pyblication()
        finally:
            win.close()

    def test_toolbar_and_final_tab_with_export_to(self, sending):
        win, _project, target = sending
        assert win.send_to_pyblication_action.isVisible()
        assert not win.send_to_pyblication_btn.isHidden()
        assert win.send_to_pyblication_action.isEnabled()
        assert win.send_to_pyblication_btn.isEnabled()
        assert str(target) in win.send_to_pyblication_btn.toolTip()
        assert not win.findChildren(QMenuBar)

    def test_button_sits_next_to_export_pdf(self, sending):
        from PySide6.QtWidgets import QLayout

        win, _project, _target = sending

        def holding(layout, widget):
            if layout.indexOf(widget) >= 0:
                return layout
            for i in range(layout.count()):
                child = layout.itemAt(i).layout()
                if child is not None and (found := holding(child, widget)) is not None:
                    return found
            return None

        root = win.export_pdf_btn.parentWidget().layout()
        layout = holding(root, win.export_pdf_btn)
        assert isinstance(layout, QLayout)
        index = layout.indexOf(win.export_pdf_btn)
        assert layout.itemAt(index + 1).widget() is win.send_to_pyblication_btn

    def test_unknown_project_opens_normally_action_disabled(self, qapp, tmp_path, dialogs):
        ws = Workspace(root=tmp_path / "ws")
        ws.ensure()
        win = MainWindow(ws)
        target = tmp_path / "blot.pdf"
        try:
            app_module.apply_launch_options(win, "proj_missing", str(target))
            assert win.current_project is None
            assert any(title == "Project not found" for _k, title, _t in dialogs)
            assert win.send_to_pyblication_action.isVisible()
            assert not win.send_to_pyblication_action.isEnabled()
            assert not win.send_to_pyblication_btn.isEnabled()
            win.send_to_pyblication()
            assert not target.exists()
        finally:
            win.close()

    def test_invalid_export_to_shows_one_message(self, qapp, tmp_path, dialogs):
        ws = Workspace(root=tmp_path / "ws")
        ws.ensure()
        win = MainWindow(ws)
        try:
            _p, error = main_module.check_export_to("rel.pdf", "p1")
            app_module.apply_launch_options(win, None, None, error)
            assert [d for d in dialogs if d[1] == "Send to Pyblication"] == [
                ("warning", "Send to Pyblication", error)]
            assert not win.send_to_pyblication_action.isVisible()
        finally:
            win.close()

    def test_disabled_when_another_project_is_open(self, qapp, tmp_path, dialogs):
        ws = Workspace(root=tmp_path / "ws")
        ws.ensure()
        bound = ws.create_new_project("Bound")
        other = ws.create_new_project("Other")
        target = tmp_path / "blot.pdf"
        win = MainWindow(ws)
        try:
            app_module.apply_launch_options(win, bound.parent.name, str(target))
            assert win.send_to_pyblication_action.isEnabled()
            win.open_project_at(str(other))
            assert not win.send_to_pyblication_action.isEnabled()
            assert not win.send_to_pyblication_btn.isEnabled()
            win.send_to_pyblication()
            assert not target.exists()
            win.open_project_at(str(bound))
            assert win.send_to_pyblication_action.isEnabled()
        finally:
            win.close()


# ===========================================================================
# Sending
# ===========================================================================

class TestSend:

    def test_send_writes_logs_saves_and_is_identified(self, sending, dialogs, monkeypatch):
        win, project, target = sending
        win.send_to_pyblication()

        assert target.is_file()
        assert target.read_bytes().startswith(b"%PDF")
        assert _no_parts(target.parent)
        (entry,) = _exports(project)
        assert entry.field == "final_pdf"
        assert entry.target_id == project.project.id
        assert entry.new_value == {
            "path": str(target), "format": "pdf", "sha256": _sha(target),
            "size_bytes": target.stat().st_size,
        }
        assert verify_log_chain(project).status == "ok"
        saved = win.workspace.load_project(
            str(win.workspace.projects_dir / project.project.id / "project.json"))
        assert _exports(saved)[-1].new_value["sha256"] == _sha(target)
        # Status bar, no modal dialog.
        assert win.statusBar().currentMessage() == "Sent to Pyblication: blot.pdf"
        assert dialogs == []

        monkeypatch.setenv(paths.WORKSPACE_ENV, str(win.workspace.root))
        found = plugin.identify(str(target))
        assert found is not None
        assert found["project_id"] == project.project.id

    def test_pdf_is_the_same_as_export_final_pdf(self, sending):
        # Same writer: lossless, page = figure (see test_pdf_export).
        win, _project, target = sending
        win.send_to_pyblication()
        pdf = target.read_bytes()
        assert b"/DCTDecode" not in pdf
        assert b"/FontFile2" in pdf

    def test_second_send_replaces_the_previous_export(self, sending, dialogs):
        win, project, target = sending
        win.send_to_pyblication()
        first = _sha(target)
        project.panel.blots[0].protein_label.text = "Tubulin"   # a visible change
        win.send_to_pyblication()
        assert _sha(target) != first
        assert [e.new_value["sha256"] for e in _exports(project)] == [first, _sha(target)]
        assert _no_parts(target.parent)
        assert not [d for d in dialogs if d[0] in ("warning", "critical")]

    def test_read_only_refused(self, sending, dialogs):
        win, project, target = sending
        win.workspace.read_only_ids.add(project.project.id)
        win.send_to_pyblication()
        assert not target.exists()
        assert _exports(project) == []
        assert any("read-only" in text for _k, _t, text in dialogs)


class TestAtomicWrite:

    def _previous(self, win, target):
        win.send_to_pyblication()
        return target.read_bytes()

    @pytest.mark.parametrize("fail", ["replace", "fsync", "writer"])
    def test_failure_leaves_previous_export_untouched(self, sending, dialogs, monkeypatch, fail):
        win, project, target = sending
        before = self._previous(win, target)
        n = len(_exports(project))
        project.panel.blots[0].protein_label.text = "Changed"

        def boom(*_a, **_k):
            raise OSError("disk full")

        if fail == "replace":
            monkeypatch.setattr(export_mixin_module.os, "replace", boom)
        elif fail == "fsync":
            monkeypatch.setattr(export_mixin_module.os, "fsync", boom)
        else:
            monkeypatch.setattr(export_mixin_module, "_write_scene_pdf", lambda *a: False)
        win.send_to_pyblication()

        assert target.read_bytes() == before
        assert _no_parts(target.parent)
        assert len(_exports(project)) == n
        assert any(kind == "critical" for kind, _t, _x in dialogs)

    def test_first_send_failure_leaves_nothing(self, sending, dialogs, monkeypatch):
        win, project, target = sending
        monkeypatch.setattr(export_mixin_module.os, "replace",
                            lambda *a, **k: (_ for _ in ()).throw(OSError("x")))
        win.send_to_pyblication()
        assert not target.exists()
        assert sorted(target.parent.iterdir()) == []
        assert _exports(project) == []


class TestOverwriteGuard:

    def test_foreign_file_is_refused(self, sending, dialogs):
        win, project, target = sending
        target.write_bytes(b"%PDF-1.4 someone else's figure")
        before = target.read_bytes()
        win.send_to_pyblication()
        assert target.read_bytes() == before
        assert _exports(project) == []
        assert _no_parts(target.parent)
        assert ("warning", "Not sent to Pyblication",
                f"{target} exists and wasn't exported from this project; not overwritten."
                ) in dialogs

    def test_export_of_another_project_is_refused(self, sending, dialogs):
        win, project, target = sending
        target.write_bytes(b"%PDF-1.4 exported by another project")
        other_path = win.workspace.create_new_project("Other")
        other = win.workspace.load_project(str(other_path))
        append_log_entry(other, OperationLogEntry(
            timestamp_utc="2026-12-01T00:00:00+00:00", operation="export_generated",
            target_type="export", field="final_pdf",
            new_value={"path": str(target), "format": "pdf", "sha256": _sha(target),
                       "size_bytes": target.stat().st_size},
        ))
        win.workspace.save_project(other)
        before = target.read_bytes()
        win.send_to_pyblication()
        assert target.read_bytes() == before
        assert _exports(project) == []

    def test_legacy_string_entry_does_not_count(self, sending, dialogs):
        win, project, target = sending
        target.write_bytes(b"%PDF-1.4 old")
        append_log_entry(project, OperationLogEntry(
            timestamp_utc="2026-01-01T00:00:00+00:00", operation="export_generated",
            new_value=str(target)))
        win.send_to_pyblication()
        assert target.read_bytes() == b"%PDF-1.4 old"

    def test_changed_between_render_and_replace_is_refused(self, sending, dialogs, monkeypatch):
        win, project, target = sending
        win.send_to_pyblication()                 # a previous export: passes the first check
        n = len(_exports(project))
        real_write = export_mixin_module._write_scene_pdf

        def write_then_someone_else_writes(scene, rect, path):
            ok = real_write(scene, rect, path)
            target.write_bytes(b"%PDF-1.4 written by someone else meanwhile")
            return ok

        monkeypatch.setattr(export_mixin_module, "_write_scene_pdf", write_then_someone_else_writes)
        project.panel.blots[0].protein_label.text = "Changed"
        win.send_to_pyblication()

        assert target.read_bytes() == b"%PDF-1.4 written by someone else meanwhile"
        assert _no_parts(target.parent)
        assert len(_exports(project)) == n
        assert ("warning", "Not sent to Pyblication",
                f"{target} changed while sending; not overwritten.") in dialogs

    def test_appeared_between_render_and_replace_is_refused(self, sending, dialogs, monkeypatch):
        win, project, target = sending
        real_write = export_mixin_module._write_scene_pdf

        def write_then_file_appears(scene, rect, path):
            ok = real_write(scene, rect, path)
            target.write_bytes(b"%PDF-1.4 appeared")
            return ok

        monkeypatch.setattr(export_mixin_module, "_write_scene_pdf", write_then_file_appears)
        win.send_to_pyblication()
        assert target.read_bytes() == b"%PDF-1.4 appeared"
        assert _no_parts(target.parent)
        assert _exports(project) == []

    @pytest.mark.skipif(sys.platform == "win32", reason="directory fsync is POSIX only")
    def test_parent_folder_is_fsynced_after_replace(self, sending, monkeypatch):
        win, _project, target = sending
        synced = []
        real = export_mixin_module._fsync_dir
        monkeypatch.setattr(export_mixin_module, "_fsync_dir",
                            lambda p: (synced.append(Path(p)), real(p)))
        win.send_to_pyblication()
        assert synced == [target.parent]


# ===========================================================================
# Plugin
# ===========================================================================

class TestPluginSend:

    def test_describe_exposes_open_project_send(self):
        d = plugin.describe()
        assert callable(d["open_project_send"])
        assert d["protocol"] == 1
        assert d["open_project"] is plugin.open_project

    def test_command_and_launch(self, tmp_path):
        ws = tmp_path / "ws"
        project_json = ws / "projects" / "proj_abc" / "project.json"
        target = str(tmp_path / "panels" / "blot.pdf")
        with patch.object(plugin.subprocess, "Popen") as popen:
            assert plugin.describe()["open_project_send"](
                "proj_abc", str(project_json), target) is None
        (cmd,), kwargs = popen.call_args
        assert cmd == [sys.executable, "-m", "pysternblot", "--project", "proj_abc",
                       "--export-to", target]
        assert kwargs["env"][paths.WORKSPACE_ENV] == str(ws)
        assert kwargs["start_new_session"] is True

    def test_same_launch_as_open_project(self, tmp_path, monkeypatch):
        monkeypatch.setenv(paths.WORKSPACE_ENV, "/somewhere/else")
        with patch.object(plugin.subprocess, "Popen") as popen:
            plugin.open_project("proj_abc", None)
            plugin.open_project_send("proj_abc", None, "/p/blot.pdf")
        (open_call, send_call) = popen.call_args_list
        assert send_call.args[0][:5] == open_call.args[0]
        assert send_call.kwargs == open_call.kwargs
