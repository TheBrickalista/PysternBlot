# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, version 3 of the License.

"""Dev-only: stand in for Pyblication on the live link. Not packaged.

    uv run python tools/live_link_probe.py [--canvas JSON] [--keep-files]

1. Makes a temporary folder with its own workspace (HOME and
   PYSTERNBLOT_WORKSPACE point there: your real workspace is never read or
   written) and imports examples/tutorial_example.pbarchive into it.
2. Launches PysternBlot with the command the plugin's open_project_live
   builds: --project, --export-to <tmp>/pyblication/panels/blot.pdf,
   --preview-to <tmp>/pyblication/preview/blot.pdf, --link <name>
   [--canvas JSON]. PysternBlot's stderr is shown here.
3. Connects to the link and prints every reply and event, and a line each
   time the preview or the kept file changes on disk.

Type at the prompt: ping | status | keep | raw <one JSON line> | reconnect |
quit (or Ctrl-D). quit closes the connection only: PysternBlot carries on.
The probe exits once PysternBlot has quit. docs/live-link-protocol.md.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QCoreApplication, QObject, QTimer, Signal
from PySide6.QtNetwork import QLocalSocket

from pysternblot import __version__, plugin
from pysternblot.storage import Workspace

EXAMPLE = ROOT / "examples" / "tutorial_example.pbarchive"
CONNECT_TIMEOUT_S = 60


def _stamp() -> str:
    return datetime.now().strftime("%H:%M:%S.%f")[:-3]


def say(text: str) -> None:
    print(f"[{_stamp()}] {text}", flush=True)


class _Stdin(QObject):
    line = Signal(str)

    def start(self) -> None:
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self) -> None:
        for raw in sys.stdin:
            self.line.emit(raw.strip())
        self.line.emit("quit")


class Probe(QObject):
    def __init__(self, app, name: str, files: dict[str, Path], pb: subprocess.Popen):
        super().__init__()
        self.app, self.name, self.files, self.pb = app, name, files, pb
        self.sock: QLocalSocket | None = None
        self.buf = b""
        self.next_id = 0
        self.seen: dict[str, tuple] = {}
        self.waited = 0.0
        self.connect_timer = QTimer(self, interval=250)
        self.connect_timer.timeout.connect(self._try_connect)
        self.watch = QTimer(self, interval=200)
        self.watch.timeout.connect(self._poll)

    def start(self) -> None:
        self.connect_timer.start()
        self.watch.start()

    # -- connection
    def _try_connect(self) -> None:
        self.waited += 0.25
        if self.pb.poll() is not None:
            say(f"PysternBlot exited (code {self.pb.returncode}).")
            self.app.quit()
            return
        sock = QLocalSocket(self)
        sock.connectToServer(self.name)
        if sock.waitForConnected(200):
            self.connect_timer.stop()
            self.sock, self.buf = sock, b""
            sock.readyRead.connect(self._read)
            sock.disconnected.connect(self._gone)
            say(f"connected to link {self.name!r}. Type ping, status, keep, raw …, "
                "reconnect or quit.")
        else:
            sock.deleteLater()
            if self.waited > CONNECT_TIMEOUT_S:
                say("no link after 60 s; giving up (is PysternBlot showing a dialog?).")
                self.connect_timer.stop()

    def _gone(self) -> None:
        say("disconnected.")
        self.sock = None

    def _read(self) -> None:
        if self.sock is None:
            return
        self.buf += bytes(self.sock.readAll().data())
        while b"\n" in self.buf:
            line, self.buf = self.buf.split(b"\n", 1)
            try:
                message = json.loads(line)
                say("<- " + json.dumps(message, indent=2, ensure_ascii=False))
            except ValueError:
                say(f"<- (not JSON) {line!r}")

    def _send(self, data: bytes) -> None:
        if self.sock is None or self.sock.state() != QLocalSocket.ConnectedState:
            say("not connected (type reconnect).")
            return
        self.sock.write(data)
        self.sock.flush()
        say("-> " + data.decode("utf-8", "replace").rstrip())

    # -- commands
    def command(self, text: str) -> None:
        if not text:
            return
        cmd, _, rest = text.partition(" ")
        if cmd in ("ping", "status", "keep"):
            self.next_id += 1
            self._send(json.dumps({"v": 1, "id": self.next_id, "cmd": cmd}).encode() + b"\n")
        elif cmd == "raw":
            self._send(rest.encode("utf-8") + b"\n")
        elif cmd == "reconnect":
            if self.sock is not None:
                self.sock.disconnectFromServer()
            self.waited = 0.0
            self.connect_timer.start()
        elif cmd == "quit":
            if self.sock is not None:
                self.sock.disconnectFromServer()
                say("closed the connection; PysternBlot carries on. Waiting for it to quit…")
            self.connect_timer.stop()
        else:
            say(f"unknown: {cmd!r} (ping, status, keep, raw <json>, reconnect, quit)")

    # -- files and process
    def _poll(self) -> None:
        for label, path in self.files.items():
            try:
                st = path.stat()
            except FileNotFoundError:
                continue
            sig = (st.st_mtime_ns, st.st_size)
            if self.seen.get(label) != sig:
                self.seen[label] = sig
                when = datetime.fromtimestamp(st.st_mtime).strftime("%H:%M:%S.%f")[:-3]
                digest = hashlib.sha256(path.read_bytes()).hexdigest()
                say(f"{label} written: mtime {when}, {st.st_size} bytes, sha256 {digest[:12]}…")
        if self.pb.poll() is not None:
            say(f"PysternBlot exited (code {self.pb.returncode}).")
            self.app.quit()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--canvas", help="the --canvas JSON to ask for (optional)")
    parser.add_argument("--keep-files", action="store_true",
                        help="keep the temporary folder when the probe ends")
    args = parser.parse_args(argv)

    tmp = Path(tempfile.mkdtemp(prefix="pb-live-probe-"))
    workspace = tmp / "workspace"
    ws = Workspace(root=workspace)
    result = ws.import_archive(EXAMPLE, __version__)
    (project_id, *_) = result.imported_project_ids
    panels = tmp / "pyblication" / "panels"
    preview = tmp / "pyblication" / "preview"
    panels.mkdir(parents=True)
    preview.mkdir(parents=True)
    export_to, preview_to = panels / "blot.pdf", preview / "blot.pdf"
    name = f"pb-probe-{os.getpid()}"
    canvas = json.loads(args.canvas) if args.canvas else None

    cmd = plugin._command(project_id, str(export_to), preview_to=str(preview_to),
                          link=name, canvas=canvas)
    env = dict(os.environ, HOME=str(tmp / "home"), **{plugin.WORKSPACE_ENV: str(workspace)})
    (tmp / "home").mkdir()
    say(f"temporary folder: {tmp}")
    say(f"project {project_id}; launching: {' '.join(cmd[1:])}")
    say("(a fresh HOME: PysternBlot may ask about update checks first; answer No.)")
    pb = subprocess.Popen(cmd, env=env, cwd=str(ROOT))

    app = QCoreApplication(sys.argv[:1])
    probe = Probe(app, name, {"preview": preview_to, "kept file": export_to}, pb)
    stdin = _Stdin()
    stdin.line.connect(probe.command)
    probe.start()
    stdin.start()
    try:
        app.exec()
    finally:
        if pb.poll() is None:
            pb.wait()
        if args.keep_files:
            say(f"files kept in {tmp}")
        else:
            shutil.rmtree(tmp, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
