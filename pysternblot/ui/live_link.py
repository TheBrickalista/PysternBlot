# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, version 3 of the License.

"""The live link with Pyblication (--preview-to PATH --link NAME): the
live preview and the local socket server. Protocol v1, specified in
docs/live-link-protocol.md; framing and messages in pysternblot/live_link.py.

Live preview: every figure redraw (MainWindow._show_figure) restarts a
500 ms single-shot timer; when it fires, the figure is built from the
project as it is (render.build_panel on the current crop caches, no
regeneration) and written to PATH with Keep's writer (exact panel with a
canvas, atomic). Nothing is logged and nothing is guarded: the preview file
is PysternBlot's to overwrite. A write is skipped when the render inputs
(live_link.render_key) are those of the last preview and the file is still
there, except right after a client (re)connects. Only for the project
Pyblication opened, never in read-only mode; stopped while no client is
connected after one has left. Failures go to the status bar.

Socket: a QLocalServer named NAME (UserAccessOption: this user only), one
client at a time (a second one gets one error line and is closed); a client
that leaves can connect again on the same name.
"""

from __future__ import annotations

import hashlib
import sys
from datetime import UTC, datetime
from pathlib import Path

from PySide6.QtCore import QObject, QTimer
from PySide6.QtNetwork import QAbstractSocket, QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication

from .. import __version__
from ..canvas import page_record, panel_record
from ..live_link import (
    PROTOCOL,
    LineBuffer,
    LineTooLong,
    encode,
    error_reply,
    event,
    parse_request,
    render_key,
    reply,
)
from ..migrations import unrecognized_canvas
from ..render import build_panel
from .export_mixin import KeepResult, _write_scene_pdf_atomic

PREVIEW_DEBOUNCE_MS = 500
CLOSING_FLUSH_MS = 200
# How long a server already on the name has to answer before it is called stale.
NAME_PROBE_MS = 300


def _now_utc() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def _no_guard(_path: Path) -> None:
    """The preview file is PysternBlot's own: always replaced."""


class LiveLink(QObject):
    def __init__(self, window, preview_to: Path, name: str):
        super().__init__(window)
        self._win = window
        self.preview_to = Path(preview_to)
        self.name = name
        self.server = QLocalServer(self)
        self.server.setSocketOptions(QLocalServer.UserAccessOption)
        self.server.newConnection.connect(self._on_new_connection)
        self.listening = False
        self.client: QLocalSocket | None = None
        self._buffer = LineBuffer()
        self.preview_active = True       # stops when a client leaves, resumes on connect
        self._force = True               # the first preview is always written
        self._last_key: str | None = None
        self.last_preview: dict | None = None   # {sha256, written_utc}
        self._closed = False

        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(PREVIEW_DEBOUNCE_MS)
        self.timer.timeout.connect(self.write_preview)

    # ------------------------------------------------------------ setup
    def start(self) -> None:
        """Listen on the name, then schedule the first preview.

        First, see whether a server answers on the name. This must come
        before listen(): with UserAccessOption, Qt on Unix creates the socket
        elsewhere and renames it over the name, replacing a live server's
        socket without any error. If one answers (another PysternBlot, or any
        other program), it is left alone: "link name in use" goes to the
        status bar and stderr, and this session runs without the socket (the
        preview still runs). Otherwise listen, and if a file is in the way
        (a stale socket left by a crash: nobody answered), remove it and
        listen again."""
        problem = None
        ok = False
        if self._name_answers():
            problem = (f"Live link name {self.name!r} is in use by another program; "
                       "running without the link. The live preview still works.")
        else:
            ok = self.server.listen(self.name)
            if not ok and self.server.serverError() == QAbstractSocket.AddressInUseError:
                QLocalServer.removeServer(self.name)       # stale: nobody answered
                ok = self.server.listen(self.name)
            if not ok:
                problem = (f"Live link {self.name!r} could not start: "
                           f"{self.server.errorString()}. The live preview still works.")
        self.listening = ok
        if problem is not None:
            print(f"pysternblot: {problem}", file=sys.stderr)
            self._win.statusBar().showMessage(problem, 30000)
        self._update_label()
        self.schedule(force=True)

    def _name_answers(self) -> bool:
        """True if a server accepts a connection on the name within
        NAME_PROBE_MS (the connection is closed at once)."""
        probe = QLocalSocket()
        probe.connectToServer(self.name)
        answered = probe.waitForConnected(NAME_PROBE_MS)
        if answered:
            probe.disconnectFromServer()
        probe.abort()
        return answered

    def close(self) -> None:
        """Quitting: the closing event (flushed for up to 200 ms), then the
        server stops. No preview after this."""
        if self._closed:
            return
        self._closed = True
        self.timer.stop()
        client = self.client
        if client is not None and client.state() == QLocalSocket.ConnectedState:
            client.write(encode(event("closing")))
            client.flush()
            client.waitForBytesWritten(CLOSING_FLUSH_MS)
            client.disconnectFromServer()
        self.client = None
        self.server.close()

    # ------------------------------------------------------------ preview
    def _eligible(self) -> bool:
        win = self._win
        project = win.current_project
        return (not self._closed and self.preview_active and project is not None
                and project.project.id == win._send_project_id
                and not win._is_read_only())

    def schedule(self, *, force: bool = False) -> None:
        """(Re)start the 500 ms timer; force: write even if unchanged."""
        if not self._eligible():
            return
        self._force = self._force or force
        self.timer.start()

    def after_keep(self) -> None:
        """A Keep regenerated every crop cache: write a preview only if that
        changed the figure (render_key), never just because of the Keep."""
        self.schedule()

    def write_preview(self) -> bool:
        """Write the preview now if the render inputs changed (or forced);
        True if a file was written."""
        if not self._eligible():
            return False
        win = self._win
        project = win.current_project
        force, self._force = self._force, False
        try:
            key = render_key(project, win.workspace.root)
            if not force and key == self._last_key and self.preview_to.is_file():
                return False
            panel = build_panel(project, win.workspace.root)
            rect = panel.export_rect if panel is not None else None
            if (panel is None or panel.scene is None or rect is None or not rect.isValid()
                    or rect.isNull() or panel.scene.itemsBoundingRect().isNull()):
                raise RuntimeError("the figure is empty")
            _write_scene_pdf_atomic(panel.scene, rect, self.preview_to, _no_guard,
                                    exact_page=panel.canvas is not None)
            digest = hashlib.sha256(self.preview_to.read_bytes()).hexdigest()
        except Exception as e:  # noqa: BLE001 (never a dialog: the status bar says it)
            self._force = force
            win.statusBar().showMessage(f"Live preview not written: {e}", 15000)
            return False
        self._last_key = key
        self.last_preview = {"sha256": digest, "written_utc": _now_utc()}
        self._update_label()
        return True

    def _update_label(self) -> None:
        label = getattr(self._win, "live_link_label", None)
        if label is None:
            return
        if self._win._is_read_only():
            text = "Live preview off (read-only)"
        elif not self.preview_active:
            text = "Live preview stopped (Pyblication disconnected)"
        elif self.last_preview is not None:
            when = datetime.fromisoformat(self.last_preview["written_utc"]).astimezone()
            text = f"Live preview {when:%H:%M:%S}"
        else:
            text = "Live preview on"
        label.setText(text)
        label.setToolTip(f"Live preview: {self.preview_to}\nLink: {self.name}"
                         + ("" if self.listening else " (not listening)"))
        label.setVisible(True)

    def read_only_changed(self, project, read_only: bool) -> None:
        """_set_read_only: tell the client, stop or resume the preview."""
        if project.project.id != self._win._send_project_id:
            return
        if read_only:
            self.timer.stop()
            self.send(event("read_only"))
        else:
            self.schedule(force=True)
        self._update_label()

    # ------------------------------------------------------------ socket
    def _on_new_connection(self) -> None:
        while self.server.hasPendingConnections():
            socket = self.server.nextPendingConnection()
            if self.client is not None and self.client.state() == QLocalSocket.ConnectedState:
                socket.write(encode(error_reply(
                    None, "busy", "Another client is connected to this live link.")))
                socket.flush()
                socket.disconnectFromServer()
                socket.disconnected.connect(socket.deleteLater)
                continue
            self._attach(socket)

    def _attach(self, socket: QLocalSocket) -> None:
        self.client = socket
        self._buffer = LineBuffer()
        socket.readyRead.connect(lambda s=socket: self._on_ready_read(s))
        socket.disconnected.connect(lambda s=socket: self._on_disconnected(s))
        self.preview_active = True
        if self._win._is_read_only() and self._win.current_project is not None \
                and self._win.current_project.project.id == self._win._send_project_id:
            self.send(event("read_only"))
        self._win.statusBar().showMessage("Pyblication connected: live preview on.", 5000)
        self._update_label()
        self.schedule(force=True)        # (re)connected: bypass the de-dup

    def _on_disconnected(self, socket: QLocalSocket) -> None:
        if socket is not self.client:
            return
        self.client = None
        socket.deleteLater()
        if self._closed:
            return
        self.preview_active = False
        self.timer.stop()
        self._win.statusBar().showMessage(
            "Pyblication disconnected: the live preview stopped; "
            "Keep this version still works.", 15000)
        self._update_label()

    def _on_ready_read(self, socket: QLocalSocket) -> None:
        if socket is not self.client:
            return
        try:
            lines = self._buffer.feed(bytes(socket.readAll().data()))
        except LineTooLong as e:
            self.send(error_reply(None, "error", f"{e}; disconnected."))
            socket.flush()
            socket.disconnectFromServer()
            return
        for line in lines:
            self._handle(line)

    def send(self, message: dict) -> bool:
        client = self.client
        if client is None or client.state() != QLocalSocket.ConnectedState:
            return False
        client.write(encode(message))
        client.flush()
        return True

    # ------------------------------------------------------------ requests
    def _handle(self, line: bytes) -> None:
        request, problem = parse_request(line)
        if problem is not None:
            self.send(problem)
            return
        rid, cmd = request["id"], request["cmd"]
        if cmd == "ping":
            self.send(reply(rid))
        elif cmd == "status":
            self.send(reply(rid, **self.status()))
        elif cmd == "keep":
            self._keep(rid)

    def _canvas_request(self) -> dict:
        error = getattr(self._win, "_canvas_request_error", None)
        return {"canvas_request": {"ok": False, "detail": error}} if error else {}

    def _keep(self, rid: int) -> None:
        win = self._win
        if win._keeping or QApplication.activeModalWidget() is not None:
            detail = ("A Keep is already in progress." if win._keeping
                      else "PysternBlot is showing a dialog; try again when it is closed.")
            self.send(error_reply(rid, "busy", detail, **self._canvas_request()))
            return
        win.keep_version(interactive=False,
                         on_done=lambda result: self._keep_done(rid, result))

    def _keep_done(self, rid: int, result: KeepResult) -> None:
        extra = self._canvas_request()
        if result.ok:
            self.send(reply(rid, path=result.path, sha256=result.sha256, size=result.size,
                            canvas=result.canvas, panel=result.panel, **extra))
        else:
            self.send(error_reply(rid, result.reason or "error", result.detail, **extra))

    def status(self) -> dict:
        win = self._win
        project = win.current_project
        bound = win._send_project_id
        open_ = project is not None and project.project.id == bound
        canvas = project.panel.canvas if open_ else None
        panel_value = None
        if canvas is not None:
            figure = win._current_figure_panel()
            height = figure.panel_height_mm if figure is not None else None
            if height is None:
                height = build_panel(project, win.workspace.root).panel_height_mm
            panel_value = panel_record(canvas, height)
        fields = {
            "app": "PysternBlot",
            "version": __version__,
            "protocol": PROTOCOL,
            "project_id": bound,
            "project_open": open_,
            "project_name": project.project.name if open_ else None,
            "read_only": bool(open_ and win._is_read_only()),
            "canvas": page_record(canvas) if canvas is not None else None,
            "panel": panel_value,
            "export_to": win._export_to,
            "preview_to": str(self.preview_to),
            "preview": self.last_preview,
            "last_kept": win._last_kept,
            "keeping": bool(win._keeping),
        }
        raw = unrecognized_canvas(project) if open_ else None
        if raw is not None:
            fields["canvas_unrecognized"] = raw
        fields.update(self._canvas_request())
        return fields
