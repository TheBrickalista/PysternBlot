# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only

"""
Suite-wide guards.

QSettings: every test reads and writes a throwaway ini file of its own
(_isolated_settings), never the user's real settings, as the per-file
fixtures of test_update_ui.py and test_export_dialog.py do. Those fixtures
still apply on top of it.

Dialogs: an unexpected modal dialog fails the test at once instead
of blocking forever (offscreen, nobody can click it).

Modelled on Pycrograph's tests/conftest.py, and wider: besides the static
QMessageBox / QInputDialog helpers it covers the QFileDialog helpers and the
instance exec() of QDialog and QMessageBox (the 8-bit export warning, the
Canvas dialog, the import dialogs). A test that expects a dialog patches it
itself; its patch is applied after this fixture, so it wins.
"""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _fail(*args, **_kwargs):
    shown = [a for a in args[1:4] if isinstance(a, str)]
    raise AssertionError(f"unexpected modal dialog: {shown or args[:1]}")


@pytest.fixture(autouse=True)
def _no_modal_dialogs(monkeypatch):
    try:
        from PySide6.QtWidgets import QDialog, QFileDialog, QInputDialog, QMessageBox
    except ImportError:                                   # pragma: no cover
        return
    for name in ("question", "warning", "information", "critical", "about"):
        monkeypatch.setattr(QMessageBox, name, staticmethod(_fail))
    for name in ("getItem", "getText", "getInt", "getDouble", "getMultiLineText"):
        monkeypatch.setattr(QInputDialog, name, staticmethod(_fail))
    for name in ("getSaveFileName", "getOpenFileName", "getOpenFileNames", "getExistingDirectory"):
        monkeypatch.setattr(QFileDialog, name, staticmethod(_fail))

    def _fail_exec(self, *_a, **_k):
        raise AssertionError(f"unexpected modal dialog: {type(self).__name__} "
                             f"{self.windowTitle()!r}")
    monkeypatch.setattr(QDialog, "exec", _fail_exec)
    monkeypatch.setattr(QMessageBox, "exec", _fail_exec)


@pytest.fixture(autouse=True)
def _isolated_settings(tmp_path_factory):
    """QSettings in a throwaway ini file, cleared before and after each test."""
    try:
        from PySide6.QtCore import QCoreApplication, QSettings
    except ImportError:                                   # pragma: no cover
        yield
        return
    QSettings.setDefaultFormat(QSettings.IniFormat)
    QCoreApplication.setOrganizationName("IRCAN")
    QCoreApplication.setApplicationName("PysternBlot")
    folder = tmp_path_factory.mktemp("settings")
    for scope in (QSettings.UserScope, QSettings.SystemScope):
        QSettings.setPath(QSettings.IniFormat, scope, str(folder / scope.name))
    QSettings().clear()
    yield
    QSettings().clear()
