# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only

"""Shared fixtures for the live-link tests (not a test module).

- linked_window(): rich_window()'s project, opened as Pyblication's
  open_project_live opens it: Keep this version to <tmp>/pyb/panels/blot.pdf, the live preview to
  <tmp>/pyb/preview/blot.preview.pdf, a socket server on a unique name.
- fire_preview(): run the pending preview timer now.
- same_pdf(): two PDFs equal but for their dates and document uuid.
- Client: a blocking QLocalSocket client for the server in the same thread
  (it pumps the event loop while it waits).
"""

from __future__ import annotations

import json
import re
import time
import uuid
from pathlib import Path

from _canvas_fixtures import rich_window
from PySide6.QtCore import QCoreApplication
from PySide6.QtNetwork import QLocalSocket


def link_name() -> str:
    return f"pbtest-{uuid.uuid4().hex[:16]}"


def linked_window(tmp_path: Path, *, live: bool = True, name: str | None = None):
    """(win, project, target, preview, name). The project is opened as
    --project opens it (open_project_at: every crop cache regenerated, the
    Legend tab bound), so the caches the preview reads are current."""
    win, saved = rich_window(tmp_path)
    win.open_project_at(str(win.workspace.projects_dir / saved.project.id / "project.json"))
    project = win.current_project
    assert project is not None and project.project.id == saved.project.id
    panels = tmp_path / "pyb" / "panels"
    panels.mkdir(parents=True)
    previews = tmp_path / "pyb" / "preview"
    previews.mkdir(parents=True)
    target = panels / "blot.pdf"
    preview = previews / "blot.preview.pdf"
    name = name or link_name()
    win.enable_keep(project.project.id, str(target))
    if live:
        win.start_live_link(str(preview), name)
    return win, project, target, preview, name


def pump(ms: int = 0) -> None:
    deadline = time.monotonic() + ms / 1000
    while True:
        QCoreApplication.processEvents()
        if time.monotonic() >= deadline:
            return
        time.sleep(0.002)


def fire_preview(win) -> bool:
    """Settle the pending gesture redraw, then run the debounce timer now if
    it is running. True if a preview file was written."""
    win._gesture_committer.run_pending_redraw()
    live = win._live_link
    if live is None or not live.timer.isActive():
        return False
    live.timer.stop()
    return live.write_preview()


# What differs between two writes of the same figure: the dates and the
# document's uuid (XMP metadata and the trailer's /ID).
_VOLATILE = re.compile(
    rb"/(CreationDate|ModDate) \([^)]*\)|/ID \[[^\]]*\]|uuid:[0-9a-fA-F-]{36}"
    rb'|xmp:(CreateDate|ModifyDate|MetadataDate)="[^"]*"'
    rb"|<xmp:(CreateDate|ModifyDate|MetadataDate)>[^<]*<")


def same_pdf(a: bytes, b: bytes) -> bool:
    return _VOLATILE.sub(b"", a) == _VOLATILE.sub(b"", b)


def pdf_difference(a: bytes, b: bytes) -> str:
    """Where two PDFs first differ, for an assertion message."""
    a, b = _VOLATILE.sub(b"", a), _VOLATILE.sub(b"", b)
    i = next((k for k, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
    return (f"sizes {len(a)} / {len(b)}; first difference at byte {i}: "
            f"{a[max(0, i - 60):i + 60]!r} / {b[max(0, i - 60):i + 60]!r}")


class Client:
    def __init__(self, name: str, timeout_ms: int = 5000):
        self.sock = QLocalSocket()
        self.sock.connectToServer(name)
        assert self.sock.waitForConnected(timeout_ms), self.sock.errorString()
        self._buf = b""
        self._next_id = 0
        pump(10)       # let the server accept

    def send_raw(self, data: bytes) -> None:
        self.sock.write(data)
        self.sock.flush()

    def send(self, message: dict) -> None:
        self.send_raw(json.dumps(message).encode() + b"\n")

    def request(self, cmd: str, **extra) -> int:
        self._next_id += 1
        self.send({"v": 1, "id": self._next_id, "cmd": cmd, **extra})
        return self._next_id

    def read(self, timeout: float = 5.0) -> dict | None:
        """The next message, or None on timeout / disconnect."""
        deadline = time.monotonic() + timeout
        while b"\n" not in self._buf:
            if time.monotonic() > deadline:
                return None
            QCoreApplication.processEvents()
            self.sock.waitForReadyRead(5)
            self._buf += bytes(self.sock.readAll().data())
            if (self.sock.state() != QLocalSocket.ConnectedState and b"\n" not in self._buf
                    and not self.sock.bytesAvailable()):
                return None
        line, self._buf = self._buf.split(b"\n", 1)
        return json.loads(line)

    def call(self, cmd: str, **extra) -> dict:
        rid = self.request(cmd, **extra)
        message = self.read()
        assert message is not None, f"no reply to {cmd}"
        assert message.get("id") == rid, message
        return message

    def connected(self) -> bool:
        pump(20)
        return self.sock.state() == QLocalSocket.ConnectedState

    def close(self) -> None:
        self.sock.disconnectFromServer()
        pump(20)
