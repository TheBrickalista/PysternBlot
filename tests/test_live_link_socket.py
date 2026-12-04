# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only

"""
The live link's socket (ui/live_link.py, docs/live-link-protocol.md), with a
real QLocalSocket client in the same thread:

  - ping, status (every field), keep: the reply's canvas and panel are those
    of the export_generated entry; path, sha256 and size those of the file;
  - keep failures: read_only, refused, busy, cancelled, error (project not
    current), each without any dialog (conftest's guard);
  - a keep that meets the 8-bit warning raises the window, opens the box
    without blocking, and replies once the user has answered; meanwhile
    other requests are answered (keep: busy);
  - unknown command or version, invalid JSON, missing id: error replies;
    a line over 64 KiB: an error, then the connection is closed;
  - one client at a time; reconnection on the same name; events closing and
    read_only; canvas_request in replies when --canvas was not applied;
  - a name another server answers on is left alone (no socket, preview
    still written); a stale one is taken over.
"""

from __future__ import annotations

import hashlib
import os
import socket
import sys

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from _canvas_fixtures import nature_canvas, qapp_instance
from _live_fixtures import Client, fire_preview, link_name, linked_window, pump
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QMessageBox

from pysternblot import __version__
from pysternblot.live_link import MAX_LINE_BYTES


@pytest.fixture(scope="session")
def qapp():
    return qapp_instance()


@pytest.fixture
def linked(qapp, tmp_path):
    win, project, target, preview, name = linked_window(tmp_path)
    client = Client(name)
    yield win, project, target, preview, client
    client.close()
    win.close()


def _exports(project):
    return [e for e in project.operation_log if e.operation == "export_generated"]


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_ping(linked):
    *_, client = linked
    assert client.call("ping") == {"v": 1, "id": 1, "ok": True}


def test_status(linked):
    win, project, target, preview, client = linked
    status = client.call("status")
    assert status == {
        "v": 1, "id": 1, "ok": True,
        "app": "PysternBlot", "version": __version__, "protocol": 1,
        "project_id": project.project.id, "project_open": True,
        "project_name": project.project.name, "read_only": False,
        "canvas": None, "panel": None,
        "export_to": str(target), "preview_to": str(preview),
        "preview": None, "last_kept": None, "keeping": False,
    }
    fire_preview(win)
    win.set_canvas(nature_canvas(panel_width_mm=89))
    fire_preview(win)
    win.keep_this_version()
    status = client.call("status")
    assert status["canvas"] == {"preset": "Nature double column",
                                "page_width_mm": 183.0, "page_height_mm": 170.0}
    assert status["panel"] == _exports(project)[-1].new_value["panel"]
    assert status["preview"]["sha256"] == _sha(preview)
    assert status["last_kept"]["sha256"] == _sha(target)


@pytest.mark.parametrize("with_canvas", [False, True])
def test_keep(linked, with_canvas):
    win, project, target, _preview, client = linked
    if with_canvas:
        win.set_canvas(nature_canvas(panel_width_mm=89, panel_height_mm=60))
    n = len(project.operation_log)
    reply = client.call("keep")
    (entry,) = _exports(project)
    assert len(project.operation_log) == n + 1
    assert reply == {
        "v": 1, "id": 1, "ok": True,
        "path": str(target), "sha256": _sha(target), "size": target.stat().st_size,
        "canvas": entry.new_value.get("canvas"), "panel": entry.new_value.get("panel"),
    }
    assert entry.new_value["sha256"] == reply["sha256"]
    if with_canvas:
        assert reply["canvas"]["preset"] == "Nature double column"
        assert reply["panel"]["height_mode"] == "fixed"
    else:
        assert reply["canvas"] is None and reply["panel"] is None
    saved = win.workspace.load_project(
        str(win.workspace.projects_dir / project.project.id / "project.json"))
    assert _exports(saved)[-1].new_value["sha256"] == reply["sha256"]


def test_keep_read_only(linked):
    win, project, target, _preview, client = linked
    win._set_read_only(project, True)
    assert client.read() == {"v": 1, "event": "read_only"}
    reply = client.call("keep")
    assert reply["ok"] is False and reply["reason"] == "read_only"
    assert not target.exists()


def test_keep_refused(linked):
    _win, project, target, _preview, client = linked
    target.write_bytes(b"%PDF-1.4 not from this project")
    reply = client.call("keep")
    assert reply["reason"] == "refused" and "wasn't exported from this project" in reply["detail"]
    assert target.read_bytes() == b"%PDF-1.4 not from this project"
    assert _exports(project) == []


def test_keep_when_the_project_is_not_current(linked):
    win, project, target, _preview, client = linked
    other = win.workspace.create_new_project("Other")
    win.open_project_at(str(other))
    reply = client.call("keep")
    assert reply["reason"] == "error"
    assert project.project.id in reply["detail"] and "not the current project" in reply["detail"]
    assert not target.exists()
    assert "failed" in win.statusBar().currentMessage()


def test_keep_busy(linked):
    win, _project, target, _preview, client = linked
    win._keeping = True
    reply = client.call("keep")
    assert reply["reason"] == "busy"
    win._keeping = False
    assert not target.exists()


def test_keep_busy_while_any_dialog_is_open(linked):
    win, project, target, _preview, client = linked
    box = QMessageBox(win)
    box.setWindowTitle("Some dialog")
    box.open()                                            # modal, without blocking
    pump(10)
    reply = client.call("keep")
    assert reply["reason"] == "busy"
    assert reply["detail"] == "PysternBlot is showing a dialog; try again when it is closed."
    assert not target.exists()
    box.close()
    pump(10)
    assert client.call("keep")["ok"] and len(_exports(project)) == 1


def _answer_8bit(win, text):
    box = win._keep_question
    assert isinstance(box, QMessageBox) and box.isVisible()
    (button,) = [b for b in box.buttons() if b.text() == text]
    button.click()
    pump(10)


@pytest.mark.parametrize("answer, ok", [("Proceed with export", True), ("Cancel", False)])
def test_keep_waits_for_the_8bit_answer(linked, monkeypatch, answer, ok):
    win, project, target, _preview, client = linked
    monkeypatch.setattr(win, "_has_8bit_blots", lambda: True)
    first = client.request("keep")
    assert client.read(timeout=0.3) is None               # no reply until answered
    assert win._keeping and win._keep_question is not None
    assert client.call("ping")["ok"]                      # other requests still answered
    busy = client.call("keep")
    assert busy["reason"] == "busy"
    _answer_8bit(win, answer)
    reply = client.read()
    assert reply["id"] == first and reply["ok"] is ok
    if ok:
        assert target.is_file() and len(_exports(project)) == 1
    else:
        assert reply["reason"] == "cancelled" and not target.exists()
    assert not win._keeping and win._keep_question is None


@pytest.mark.parametrize("raw, reason_in_detail, rid", [
    (b'{"v":1,"id":7,"cmd":"jump"}', "unknown command", 7),
    (b'{"v":2,"id":8,"cmd":"ping"}', "unsupported protocol version", 8),
    (b'{"v":1,"cmd":"ping"}', "id must be an integer", None),
    (b'{"v":1,"id":true,"cmd":"ping"}', "id must be an integer", None),
    (b'not json', "not a JSON object", None),
    (b'[1,2]', "not a JSON object", None),
    (b'\xff\xfe', "not a JSON object", None),
])
def test_invalid_requests(linked, raw, reason_in_detail, rid):
    *_, client = linked
    client.send_raw(raw + b"\n")
    reply = client.read()
    assert reply["v"] == 1 and reply["id"] == rid and reply["ok"] is False
    assert reply["reason"] == "error" and reason_in_detail in reply["detail"]
    assert client.call("ping")["ok"]                      # still connected


def test_line_over_64_kib_closes_the_connection(linked):
    win, *_, client = linked
    client.send_raw(b'{"v":1,"id":1,"cmd":"ping","pad":"' + b"x" * MAX_LINE_BYTES)
    reply = client.read()
    assert reply["ok"] is False and str(MAX_LINE_BYTES) in reply["detail"]
    assert not client.connected()
    again = Client(win._live_link.name)                   # the server still accepts
    assert again.call("ping")["ok"]
    again.close()


def test_one_client_at_a_time(linked):
    win, *_, client = linked
    second = Client(win._live_link.name)
    message = second.read()
    assert message["ok"] is False and message["reason"] == "busy"
    assert not second.connected()
    assert client.call("ping")["ok"]


def test_reconnection_on_the_same_name(linked):
    win, *_, client = linked
    client.close()
    pump(20)
    again = Client(win._live_link.name)
    assert again.call("status")["project_open"]
    again.close()


def test_closing_event(linked):
    win, *_, client = linked
    win.close()
    assert client.read() == {"v": 1, "event": "closing"}
    assert not client.connected()


def test_read_only_event_on_connect(qapp, tmp_path):
    win, project, _target, _preview, name = linked_window(tmp_path)
    try:
        win._set_read_only(project, True)
        client = Client(name)
        assert client.read() == {"v": 1, "event": "read_only"}
        assert client.call("status")["read_only"] is True
        client.close()
    finally:
        win.close()


def test_canvas_request_in_replies(linked):
    win, *_, client = linked
    win.note_canvas_request_error("Canvas requested by Pyblication not applied: x")
    detail = {"ok": False, "detail": "Canvas requested by Pyblication not applied: x"}
    assert client.call("status")["canvas_request"] == detail
    assert client.call("keep")["canvas_request"] == detail
    assert "canvas_request" not in client.call("ping")


def test_a_name_in_use_is_left_alone(qapp, tmp_path, capsys):
    # Another server answers on the name: it keeps it; PB runs without the
    # socket, says so, and still writes the preview.
    name = link_name()
    other = QLocalServer()
    assert other.listen(name)
    win, _project, _target, preview, _ = linked_window(tmp_path, name=name)
    try:
        assert not win._live_link.listening
        message = win.statusBar().currentMessage()
        assert f"Live link name {name!r} is in use by another program" in message
        assert f"pysternblot: Live link name {name!r} is in use" in capsys.readouterr().err
        assert other.isListening()
        probe = QLocalSocket()
        probe.connectToServer(name)                      # still reaches the other server
        assert probe.waitForConnected(1000)
        assert other.waitForNewConnection(1000)
        probe.abort()
        assert fire_preview(win) and preview.is_file()
        assert "not listening" in win.live_link_label.toolTip()
    finally:
        win.close()
        other.close()


@pytest.mark.skipif(sys.platform == "win32", reason="named pipes leave no stale file")
def test_a_stale_name_is_taken_over(qapp, tmp_path, capsys):
    # A socket file nobody listens on (left by a crash): removed, then listened on.
    name = link_name()
    finder = QLocalServer()
    assert finder.listen(name)
    path = finder.fullServerName()
    finder.close()
    stale = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    stale.bind(path)
    stale.close()                                        # the file stays, nobody answers
    assert os.path.exists(path)
    win, *_ = linked_window(tmp_path, name=name)
    try:
        assert win._live_link.listening
        assert capsys.readouterr().err == ""
        client = Client(name)
        assert client.call("ping")["ok"]
        client.close()
    finally:
        win.close()
