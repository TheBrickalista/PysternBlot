# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only

"""A lab-book change whose save fails (another window took over the edit
lock) is rolled back in memory: the Notes page and the other pages then
show what project.json holds, never an unsaved note, correction, withdrawal
or record as recorded. The composer (or field) keeps the typed text, amber."""

from __future__ import annotations

import json
import os
import time
from unittest.mock import patch

import pytest
from PySide6.QtWidgets import QApplication
from test_lab_book import _blot, make_project

from pysternblot import labbook
from pysternblot.storage import Workspace
from pysternblot.ui import lab_book_notes, project_io_mixin
from pysternblot.ui.lab_book_forms import UNSAVED_TIP

TYPED = "Typed while the lock was taken."


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _window(tmp_path):
    from pysternblot.ui.main_window import MainWindow
    ws = Workspace(root=tmp_path / "ws")
    ws.ensure()
    path = ws.save_project(make_project([_blot("b1")]))
    win = MainWindow(ws)
    win.current_project = ws.load_project(str(path))
    pid = win.current_project.project.id
    assert ws.acquire_lock(pid).acquired
    win._bind_lab_book()
    return win, path


def _take_lock(win, tmp_path):
    """Another PysternBlot takes over the project's edit lock."""
    Workspace(root=tmp_path / "ws").force_lock(win.current_project.project.id)


def _disk(path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _disk_entries(path) -> list:
    lab_book = _disk(path).get("lab_book")
    return lab_book["entries"] if lab_book else []


def _memory_matches_disk(win, path) -> None:
    project, disk = win.current_project, _disk(path)
    memory_lab_book = project.lab_book.model_dump(mode="json") if project.lab_book else None
    assert memory_lab_book == disk.get("lab_book")
    assert [e.model_dump(mode="json") for e in project.operation_log] == disk["operation_log"]


def _rows(page) -> list[str]:
    return [page.notes_list.item(i).text() for i in range(page.notes_list.count())]


def _lose_lock_during(win, tmp_path, action) -> list:
    _take_lock(win, tmp_path)
    with patch.object(project_io_mixin.QMessageBox, "warning") as warning:
        action()
    assert "took over editing" in warning.call_args.args[2]
    return warning


def _add(page, text):
    page.text_edit.setPlainText(text)
    page.add_btn.click()


def test_add_with_failed_save_is_not_shown(qapp, tmp_path):
    win, path = _window(tmp_path)
    page = win.lab_book_tab.notes_page
    page.text_edit.setPlainText(TYPED)
    _lose_lock_during(win, tmp_path, page.add_btn.click)
    assert _disk_entries(path) == []
    _memory_matches_disk(win, path)
    assert _rows(page) == []
    assert page.verification_label.text() == "No notes yet."
    assert page.text_edit.toPlainText() == TYPED
    assert page.is_unsaved() and page.text_edit.toolTip() == UNSAVED_TIP
    assert win._is_read_only()


def test_correction_with_failed_save_is_not_shown(qapp, tmp_path):
    win, path = _window(tmp_path)
    page = win.lab_book_tab.notes_page
    _add(page, "Saved first.")
    assert len(_disk_entries(path)) == 1
    page.notes_list.setCurrentRow(0)
    page.correct_btn.click()
    page.text_edit.setPlainText(TYPED)
    _lose_lock_during(win, tmp_path, page.add_btn.click)
    assert [e["version"] for e in _disk_entries(path)] == [1]
    _memory_matches_disk(win, path)
    assert _rows(page) == ["no experiment date · author not set · no link\nSaved first."]
    assert page.note_view.toPlainText() == "Saved first."
    assert page.verification_label.text() == "Notes verified: 1 version, chain ok"
    assert page.text_edit.toPlainText() == TYPED and page.is_unsaved()


def test_withdrawal_with_failed_save_is_not_shown(qapp, tmp_path):
    win, path = _window(tmp_path)
    page = win.lab_book_tab.notes_page
    _add(page, "Saved first.")
    page.notes_list.setCurrentRow(0)
    with patch.object(page, "confirm_withdraw", return_value=True):
        _lose_lock_during(win, tmp_path, page.withdraw_btn.click)
    assert [e["withdrawn"] for e in _disk_entries(path)] == [False]
    _memory_matches_disk(win, path)
    assert not page.notes_list.item(0).font().strikeOut()
    assert "withdraw" not in _rows(page)[0]
    assert page.note_view.toPlainText() == "Saved first."
    assert page.verification_label.text() == "Notes verified: 1 version, chain ok"


def test_probe_field_with_failed_save_is_not_shown(qapp, tmp_path):
    win, path = _window(tmp_path)
    tab = win.lab_book_tab
    field = tab.probe_form._widgets["primary_dilution"]
    field.setText("1:1000")
    _lose_lock_during(win, tmp_path, field.editingFinished.emit)
    assert "lab_book" not in _disk(path)
    _memory_matches_disk(win, path)
    assert field.text() == "1:1000" and tab.probe_form.is_unsaved("primary_dilution")
    tab.reload()                                   # the tab shown again: the disk's value
    assert field.text() == ""


def test_new_record_with_failed_save_is_not_shown(qapp, tmp_path):
    win, path = _window(tmp_path)
    tab = win.lab_book_tab
    _lose_lock_during(win, tmp_path, tab.new_antibody_btn.click)
    _memory_matches_disk(win, path)
    assert tab.antibody_table.rowCount() == 0


def test_saved_changes_still_saved(qapp, tmp_path):
    win, path = _window(tmp_path)
    page = win.lab_book_tab.notes_page
    _add(page, "One.")
    page.notes_list.setCurrentRow(0)
    page.correct_btn.click()
    page.text_edit.setPlainText("Two.")
    page.add_btn.click()
    _memory_matches_disk(win, path)
    assert [e["version"] for e in _disk_entries(path)] == [1, 2]


def test_roll_back_restores_lab_book_and_log():
    project = make_project()
    snap = labbook.snapshot(project)
    labbook.add_entry(project, "x", timestamp_utc="2026-12-16T10:00:00Z")
    labbook.roll_back(project, snap)
    assert project.lab_book is None and project.operation_log == []
    labbook.add_entry(project, "kept", timestamp_utc="2026-12-16T10:00:00Z")
    snap = labbook.snapshot(project)
    entry = project.lab_book.entries[0]
    labbook.revise_entry(project, entry.entry_id, "y", timestamp_utc="2026-12-16T11:00:00Z")
    labbook.roll_back(project, snap)
    assert [e.text for e in project.lab_book.entries] == ["kept"]
    assert len(project.operation_log) == 2
    assert labbook.verify_entries(project).status == "ok"


# ---------------------------------------------------------------------------
# Correction date in local time
# ---------------------------------------------------------------------------

@pytest.fixture
def far_east_timezone():
    """UTC+14 (no daylight saving), where noon UTC is already the next day."""
    if not hasattr(time, "tzset"):                       # pragma: no cover
        pytest.skip("time.tzset not available")
    old = os.environ.get("TZ")
    os.environ["TZ"] = "Pacific/Kiritimati"
    time.tzset()
    yield
    if old is None:
        os.environ.pop("TZ", None)
    else:
        os.environ["TZ"] = old
    time.tzset()


def test_local_date(far_east_timezone):
    assert lab_book_notes.local_date("2026-12-16T12:00:00+00:00") == "2026-12-17"
    assert lab_book_notes.local_date("2026-12-16T12:00:00Z") == "2026-12-17"
    assert lab_book_notes.local_date("not a time") == "not a time"


def test_correction_date_in_the_row_is_local(qapp, far_east_timezone):
    project = make_project()
    v1 = labbook.add_entry(project, "One.", timestamp_utc="2026-12-15T09:00:00+00:00")
    labbook.revise_entry(project, v1.entry_id, "Two.", timestamp_utc="2026-12-16T12:00:00+00:00")
    versions = project.lab_book.entries
    assert "v2, corrects v1 · corrected 2026-12-17" in lab_book_notes.note_row_text(
        project, versions)
