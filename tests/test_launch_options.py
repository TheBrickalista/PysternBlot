# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only

"""
The live-link launch options (main.check_live_options, app.apply_launch_options)
and the plugin's open_project_live:

  - --preview-to (absolute .pdf, existing folder, not the --export-to
    file), --link NAME and --canvas JSON need --project and a valid
    --export-to; --preview-to and --link only together;
  - ignored combinations: one launch dialog, and stderr; a --canvas that
    cannot be applied: the status bar, stderr, canvas_request in replies;
  - without the new options, main() calls run() exactly as before;
  - the launch question: asked once when the requested canvas differs
    (preset name, page and panel size); Yes is one logged set_canvas, No
    keeps the project; not asked when it matches or in read-only mode;
  - plugin: open_project_send accepts provenance; open_project_live builds
    the command; describe() announces live_link 1, protocol stays 1.
"""

from __future__ import annotations

import json
import os
import sys
from unittest.mock import patch

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from _canvas_fixtures import nature_canvas, qapp_instance
from _live_fixtures import fire_preview, link_name, linked_window
from PySide6.QtWidgets import QMessageBox

from pysternblot import app as app_module
from pysternblot import main as main_module
from pysternblot import plugin


@pytest.fixture(scope="session")
def qapp():
    return qapp_instance()


@pytest.fixture
def paths(tmp_path):
    (tmp_path / "panels").mkdir()
    (tmp_path / "preview").mkdir()
    return str(tmp_path / "panels" / "blot.pdf"), str(tmp_path / "preview" / "blot.pdf")


CANVAS = json.dumps({"preset": "Nature double column", "page_width_mm": 183,
                     "page_height_mm": 170, "panel_width_mm": 89, "panel_height_mm": None})


def _check(argv, project_id="p1", export_to=None):
    return main_module.check_live_options(argv, project_id, export_to)


# ---------------------------------------------------------------------------
# check_live_options
# ---------------------------------------------------------------------------

def test_no_live_options(paths):
    export_to, _ = paths
    assert _check(["--project", "p1"], export_to=export_to) == {}


def test_valid(paths):
    export_to, preview = paths
    out = _check(["--preview-to", preview, "--link=pyb-1", "--canvas", CANVAS],
                 export_to=export_to)
    assert out == {"preview_to": preview, "link": "pyb-1",
                   "canvas": nature_canvas(panel_width_mm=89)}


@pytest.mark.parametrize("project_id, valid_export", [(None, True), ("p1", False)])
def test_need_project_and_export_to(paths, project_id, valid_export):
    export_to, preview = paths
    out = _check(["--preview-to", preview, "--link", "x", "--canvas", CANVAS],
                 project_id=project_id, export_to=export_to if valid_export else None)
    assert set(out) == {"launch_error"}
    assert out["launch_error"].startswith("--preview-to, --link, --canvas ignored: ")
    assert "--project and a valid --export-to" in out["launch_error"]


@pytest.mark.parametrize("argv, why", [
    (lambda e, p: ["--preview-to", p], "must be given together"),
    (lambda e, p: ["--link", "x"], "must be given together"),
    (lambda e, p: ["--preview-to", p, "--link="], "must be given together"),
    (lambda e, p: ["--preview-to", "rel.pdf", "--link", "x"], "--preview-to must be absolute"),
    (lambda e, p: ["--preview-to", p[:-4] + ".svg", "--link", "x"], "must end in .pdf"),
    (lambda e, p: ["--preview-to", "/nonexistent-dir-pb/p.pdf", "--link", "x"],
     "does not exist"),
    (lambda e, p: ["--preview-to", e, "--link", "x"], "must not be the --export-to file"),
    (lambda e, p: ["--preview-to", p, "--link", "a/b"], "--link must be 1 to 64"),
], ids=["preview_only", "link_only", "empty_link", "relative", "svg", "missing_folder",
        "same_as_export", "bad_name"])
def test_live_link_refused(paths, argv, why):
    export_to, preview = paths
    out = _check(argv(export_to, preview), export_to=export_to)
    assert set(out) == {"launch_error"}
    assert out["launch_error"].startswith("--preview-to and --link were ignored")
    assert why in out["launch_error"]


def test_canvas_errors_do_not_stop_the_live_link(paths):
    export_to, preview = paths
    bad = CANVAS.replace("183", "180")
    out = _check(["--preview-to", preview, "--link", "x", "--canvas", bad], export_to=export_to)
    assert out["preview_to"] == preview and out["link"] == "x"
    assert "canvas" not in out and "launch_error" not in out
    assert out["canvas_error"].startswith("Canvas requested by Pyblication not applied: ")
    assert "does not match preset" in out["canvas_error"]


def test_canvas_alone_with_export_to(paths):
    export_to, _ = paths
    assert _check(["--canvas", CANVAS], export_to=export_to) == {
        "canvas": nature_canvas(panel_width_mm=89)}


def test_main_passes_options_and_writes_stderr(paths, capsys):
    export_to, preview = paths
    with patch.object(app_module, "run") as run:
        main_module.main(["--project", "p1", "--export-to", export_to,
                          "--preview-to", preview, "--link", "x", "--canvas", "{"])
    kwargs = run.call_args.kwargs
    assert kwargs["preview_to"] == preview and kwargs["link"] == "x"
    assert "not valid JSON" in kwargs["canvas_error"]
    err = capsys.readouterr().err
    assert err.startswith("pysternblot: Canvas requested by Pyblication not applied")
    with patch.object(app_module, "run") as run:
        main_module.main(["--project", "p1", "--link", "x"])
    assert "--export-to" in run.call_args.kwargs["launch_error"]
    assert "pysternblot: --link ignored" in capsys.readouterr().err


def test_main_without_new_options_is_unchanged(paths, capsys):
    export_to, _ = paths
    with patch.object(app_module, "run") as run:
        main_module.main(["--project", "p1", "--export-to", export_to])
    run.assert_called_once_with(project_id="p1", export_to=export_to)
    assert capsys.readouterr().err == ""


# ---------------------------------------------------------------------------
# apply_launch_options
# ---------------------------------------------------------------------------

@pytest.fixture
def unlinked(qapp, tmp_path):
    """The window before the launch options are applied."""
    win, project, target, preview, _name = linked_window(tmp_path, live=False)
    win._send_project_id = win._export_to = None
    yield win, project, target, preview
    win.close()


@pytest.fixture
def warnings(monkeypatch):
    shown = []
    monkeypatch.setattr(QMessageBox, "warning",
                        staticmethod(lambda _p, title, text, *a, **k: shown.append((title, text))))
    return shown


def _questions(monkeypatch, answer):
    asked = []

    def question(_parent, title, text, *a, **k):
        asked.append((title, text))
        return answer
    monkeypatch.setattr(QMessageBox, "question", staticmethod(question))
    return asked


def _apply(win, project, target, **kw):
    """apply_launch_options; returns the project as it was reopened."""
    app_module.apply_launch_options(win, project.project.id, str(target), **kw)
    assert win.current_project.project.id == project.project.id
    return win.current_project


def test_one_dialog_for_everything_ignored(qapp, tmp_path, warnings):
    from pysternblot.storage import Workspace
    from pysternblot.ui.main_window import MainWindow

    ws = Workspace(root=tmp_path / "ws")
    ws.ensure()
    win = MainWindow(ws)
    try:
        _p, export_error = main_module.check_export_to("rel.pdf", "p1")
        launch_error = _check(["--link", "x"], export_to=None)["launch_error"]
        app_module.apply_launch_options(win, None, None, export_error, launch_error=launch_error)
        assert warnings == [("Opened from Pyblication", f"{export_error}\n\n{launch_error}")]
        assert win._live_link is None
    finally:
        win.close()


def test_canvas_question_yes(unlinked, monkeypatch):
    win, project, target, _preview = unlinked
    asked = _questions(monkeypatch, QMessageBox.Yes)
    canvas = nature_canvas(panel_width_mm=89)
    project = _apply(win, project, target, canvas=canvas)
    ((title, text),) = asked
    assert title == "Canvas requested by Pyblication"
    assert "Nature double column 183 × 170 mm · panel 89 × … mm (fit)" in text
    assert "No canvas" in text
    entry = project.operation_log[-1]
    assert entry.operation == "canvas_changed" and entry.note == "Requested by Pyblication at launch"
    assert project.panel.canvas == canvas


def test_canvas_question_no(unlinked, monkeypatch):
    win, project, target, _preview = unlinked
    _questions(monkeypatch, QMessageBox.No)
    n = len(project.operation_log)
    project = _apply(win, project, target, canvas=nature_canvas(panel_width_mm=89))
    assert project.panel.canvas is None and len(project.operation_log) == n


def test_no_question_when_the_canvas_matches(unlinked):
    win, project, target, _preview = unlinked
    win.set_canvas(nature_canvas(panel_width_mm=89, dpi=450))   # older rules, same sizes
    n = len(project.operation_log)
    project = _apply(win, project, target, canvas=nature_canvas(panel_width_mm=89))  # no dialog
    assert len(project.operation_log) == n


def test_no_question_in_read_only_mode(unlinked):
    # Opened read-only (another window holds the project): no question.
    win, project, target, _preview = unlinked
    win.enable_keep(project.project.id, str(target))
    win._set_read_only(project, True)
    assert win.offer_requested_canvas(nature_canvas(panel_width_mm=89)) is False  # no dialog
    assert project.panel.canvas is None


def test_canvas_error_goes_to_the_status_bar(unlinked):
    win, project, target, _preview = unlinked
    _apply(win, project, target, canvas_error="Canvas requested by Pyblication not applied: x")
    assert win.statusBar().currentMessage() == "Canvas requested by Pyblication not applied: x"
    assert win._canvas_request_error.endswith(": x")


def test_question_then_live_link_then_first_preview(unlinked, monkeypatch):
    win, project, target, preview = unlinked
    _questions(monkeypatch, QMessageBox.Yes)
    _apply(win, project, target, canvas=nature_canvas(panel_width_mm=89),
           preview_to=str(preview), link=link_name())
    assert win._live_link is not None and win._live_link.listening
    assert win.keep_btn.isEnabled()
    assert fire_preview(win)
    from _canvas_fixtures import box

    from pysternblot import canvas as cv
    (media,) = box(preview.read_bytes(), b"MediaBox")
    assert media[2] == pytest.approx(cv.mm_to_pt(89), abs=0.01)   # the accepted canvas


# ---------------------------------------------------------------------------
# Plugin
# ---------------------------------------------------------------------------

@pytest.fixture
def launched(monkeypatch):
    calls = []
    monkeypatch.setattr(plugin, "_launch", lambda cmd, path: calls.append((cmd, path)))
    return calls


def test_describe():
    info = plugin.describe()
    assert info["protocol"] == 1 and info["live_link"] == 1
    assert info["open_project_live"] is plugin.open_project_live


def test_open_project_send_accepts_provenance(launched):
    plugin.open_project_send("p1", "/w/projects/p1/project.json", "/x/blot.pdf",
                             provenance={"project_id": "p1"})
    plugin.open_project_send("p1", None, "/x/blot.pdf")
    assert [c[0][3:] for c in launched] == [["--project", "p1", "--export-to", "/x/blot.pdf"]] * 2


def test_open_project_live(launched, tmp_path):
    canvas = json.loads(CANVAS)
    export_to, preview = str(tmp_path / "blot.pdf"), str(tmp_path / ".blot.preview.pdf")
    plugin.open_project_live("p1", "/w/projects/p1/project.json", export_to,
                             {"ignored": True}, preview_to=preview,
                             link="pyb-1", canvas=canvas)
    ((cmd, path),) = launched
    assert cmd[:3] == [sys.executable, "-m", "pysternblot"]
    assert cmd[3:] == ["--project", "p1", "--export-to", export_to,
                       "--preview-to", preview, "--link", "pyb-1",
                       "--canvas", json.dumps(canvas, separators=(",", ":"))]
    assert path == "/w/projects/p1/project.json"
    # main() reads the command back as it was meant.
    out = main_module.check_live_options(cmd[3:], "p1", export_to)
    assert out["canvas"] == nature_canvas(panel_width_mm=89) and out["link"] == "pyb-1"


@pytest.mark.parametrize("kw", [
    {"preview_to": "", "link": "x"}, {"preview_to": "/p.pdf", "link": ""},
    {"preview_to": "/p.pdf", "link": "x", "canvas": "{}"},
])
def test_open_project_live_refuses(launched, kw):
    with pytest.raises(ValueError):
        plugin.open_project_live("p1", None, "/x/blot.pdf", **kw)
    assert launched == []
