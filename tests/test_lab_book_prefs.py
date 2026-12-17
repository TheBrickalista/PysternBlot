# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only

"""Preferences → Note author (ui/lab_book_prefs.py): per machine user in
QSettings, never in the workspace or a project; blank means not set."""

from __future__ import annotations

import pytest
from PySide6.QtCore import QCoreApplication, QSettings
from PySide6.QtWidgets import QApplication

from pysternblot.storage import Workspace
from pysternblot.ui import lab_book_prefs
from pysternblot.ui.lab_library_editor import LabLibraryEditor


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def isolated_settings(qapp, tmp_path):
    """QSettings in a throwaway ini file (as test_update_ui.py)."""
    QSettings.setDefaultFormat(QSettings.IniFormat)
    QCoreApplication.setOrganizationName("IRCAN")
    QCoreApplication.setApplicationName("PysternBlot")
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(tmp_path / "settings"))
    QSettings().clear()
    yield
    QSettings().clear()


def _editor(tmp_path) -> LabLibraryEditor:
    ws = Workspace(root=tmp_path / "ws")
    ws.ensure()
    return LabLibraryEditor(ws)


def test_not_set_by_default(isolated_settings):
    assert lab_book_prefs.note_author() is None


def test_stored_stripped_under_its_key(isolated_settings):
    lab_book_prefs.set_note_author("  E.B. ")
    assert lab_book_prefs.note_author() == "E.B."
    assert QSettings().value("lab_book/author") == "E.B."


def test_blank_means_not_set(isolated_settings):
    lab_book_prefs.set_note_author("E.B.")
    lab_book_prefs.set_note_author("   ")
    assert lab_book_prefs.note_author() is None
    assert not QSettings().contains("lab_book/author")


def test_not_in_the_workspace(isolated_settings, tmp_path):
    editor = _editor(tmp_path)
    editor.author_edit.setText("E.B.")
    editor.author_edit.editingFinished.emit()
    for path in (tmp_path / "ws").rglob("*"):
        if path.is_file():
            assert "E.B." not in path.read_text(encoding="utf-8", errors="replace"), path


def test_preferences_field_and_its_explanation(isolated_settings, tmp_path):
    lab_book_prefs.set_note_author("E.B.")
    editor = _editor(tmp_path)
    assert editor.author_edit.text() == "E.B."
    assert editor.author_help.text() == (
        "Stored with each note you write. Plain text, not verified: it records who says "
        "they wrote the note, not who did.")
    changes = []
    editor.author_changed.connect(lambda: changes.append(lab_book_prefs.note_author()))
    editor.author_edit.setText(" X.Y. ")
    editor.author_edit.editingFinished.emit()
    editor.author_edit.editingFinished.emit()          # unchanged: no second signal
    editor.author_edit.setText("")
    editor.author_edit.editingFinished.emit()
    assert changes == ["X.Y.", None]
    assert editor.author_edit.text() == ""


def test_not_part_of_the_library_unsaved_changes(isolated_settings, tmp_path):
    editor = _editor(tmp_path)
    editor.author_edit.setText("E.B.")
    editor.author_edit.editingFinished.emit()
    assert not editor.has_unsaved_changes()
