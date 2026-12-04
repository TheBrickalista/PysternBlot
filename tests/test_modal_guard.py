# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only

"""
conftest.py's guard: a modal dialog in a test fails at once instead of
blocking the run (static message boxes, input and file dialogs, and exec()
of any dialog instance). And the export writer's fsync opens the file
read-write (Windows needs write access to flush it).
"""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from _canvas_fixtures import qapp_instance
from PySide6.QtWidgets import QDialog, QFileDialog, QInputDialog, QMessageBox

from pysternblot.ui import export_mixin


@pytest.fixture(scope="session")
def qapp():
    return qapp_instance()


@pytest.mark.parametrize("call", [
    lambda: QMessageBox.question(None, "t", "q"),
    lambda: QMessageBox.warning(None, "t", "w"),
    lambda: QMessageBox.information(None, "t", "i"),
    lambda: QMessageBox.critical(None, "t", "c"),
    lambda: QInputDialog.getText(None, "t", "label"),
    lambda: QInputDialog.getItem(None, "t", "label", ["a"]),
    lambda: QFileDialog.getSaveFileName(None, "t"),
    lambda: QFileDialog.getOpenFileName(None, "t"),
    lambda: QFileDialog.getExistingDirectory(None, "t"),
], ids=["question", "warning", "information", "critical", "getText", "getItem",
        "getSaveFileName", "getOpenFileName", "getExistingDirectory"])
def test_static_dialogs_fail(qapp, call):
    with pytest.raises(AssertionError, match="unexpected modal dialog"):
        call()


def test_instance_exec_fails(qapp):
    box = QMessageBox()
    box.setWindowTitle("Box")
    with pytest.raises(AssertionError, match="Box"):
        box.exec()
    dialog = QDialog()
    dialog.setWindowTitle("Dialog")
    with pytest.raises(AssertionError, match="Dialog"):
        dialog.exec()


def test_fsync_opens_the_file_read_write(tmp_path, monkeypatch):
    path = tmp_path / "f.pdf"
    path.write_bytes(b"%PDF")
    flags = []
    real_open = os.open

    def recording_open(p, f, *a, **k):
        flags.append(f)
        return real_open(p, f, *a, **k)
    monkeypatch.setattr(export_mixin.os, "open", recording_open)
    export_mixin._fsync_file(path)
    (f,) = flags
    assert f & os.O_RDWR == os.O_RDWR
    assert f & getattr(os, "O_BINARY", 0) == getattr(os, "O_BINARY", 0)
