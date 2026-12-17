# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only

"""The Notes page of the Lab book tab (ui/lab_book_notes.py): append-only
notes, corrections and withdrawals as new versions, the optional author
from Preferences, verification, read-only and the unsaved composer."""

from __future__ import annotations

import json
from itertools import pairwise
from unittest.mock import patch

import pytest
from PySide6.QtCore import QCoreApplication, QSettings
from PySide6.QtWidgets import QApplication, QPlainTextEdit
from test_lab_book import T0, _blot, make_project
from test_lab_book_report import _outputs

from pysternblot import labbook
from pysternblot.storage import Workspace
from pysternblot.ui import lab_book_notes, lab_book_prefs
from pysternblot.ui.lab_book_forms import UNSAVED_TIP
from pysternblot.ui.lab_book_notes import (
    CLOCK_LINE,
    NoteHistoryDialog,
    NotesPage,
    history_text,
)
from pysternblot.ui.lab_book_tab import LabBookTab

SENTINEL = "SENTINEL-9b2e composer text, private"
SENTINEL_2 = "SENTINEL-4d7a correction text, private"


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def isolated_settings(qapp, tmp_path):
    """QSettings in a throwaway ini file (as test_update_ui.py)."""
    QSettings.setDefaultFormat(QSettings.IniFormat)
    QCoreApplication.setOrganizationName("IRCAN")
    QCoreApplication.setApplicationName("PysternBlot")
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(tmp_path / "settings"))
    QSettings().clear()
    yield
    QSettings().clear()


class Host:
    """What MainWindow provides (ui/lab_book_mixin.py)."""

    def __init__(self, *, may_edit=True, saved=True):
        self.workspace = None
        self.may_edit = may_edit
        self.saved = saved
        self.saves = 0

    def lab_book_may_edit(self):
        return self.may_edit

    def lab_book_committed(self):
        self.saves += 1
        return self.saved


def _page(project=None, **host_kw):
    project = project or make_project([_blot("b1"), _blot("n1", nir=True)])
    host = Host(**host_kw)
    page = NotesPage()
    page.bind(project, host)
    return page, project, host


def _write(page, text, *, date=None, link=None):
    page.text_edit.setPlainText(text)
    if date is not None:
        page.date_edit.setText(date)
    if link is not None:
        page.link_combo.setCurrentIndex(page.link_combo.findText(link))
    page.add_btn.click()


def _correct(page, text, row=0):
    page.notes_list.setCurrentRow(row)
    page.correct_btn.click()
    page.text_edit.setPlainText(text)
    page.add_btn.click()


def _withdraw(page, row=0):
    page.notes_list.setCurrentRow(row)
    with patch.object(page, "confirm_withdraw", return_value=True):
        page.withdraw_btn.click()


def _rows(page):
    return [page.notes_list.item(i).text() for i in range(page.notes_list.count())]


def _dumps(project):
    return [e.model_dump(mode="json") for e in project.lab_book.entries]


# ---------------------------------------------------------------------------
# Experiment date
# ---------------------------------------------------------------------------

def test_date_starts_empty_and_a_note_without_it_has_null_date(qapp):
    page, project, _ = _page()
    assert page.date_edit.text() == ""
    _write(page, "Blot stripped and reprobed.")
    entry = project.lab_book.entries[0]
    assert entry.experiment_date is None
    assert project.operation_log[-1].new_value["experiment_date"] is None


def test_today_fills_the_date(qapp):
    page, project, _ = _page()
    with patch.object(lab_book_notes, "_today", return_value="2026-12-14"):
        page.today_btn.click()
    assert page.date_edit.text() == "2026-12-14"
    _write(page, "Exposure 2 min.")
    assert project.lab_book.entries[0].experiment_date == "2026-12-14"


def test_invalid_date_cannot_be_added(qapp):
    page, project, _ = _page()
    page.text_edit.setPlainText("text")
    page.date_edit.setText("14/12/2026")
    assert not page.add_btn.isEnabled()
    page._save()
    assert project.lab_book is None
    page.date_edit.setText("")
    assert page.add_btn.isEnabled()


def test_blank_text_cannot_be_added(qapp):
    page, _, _ = _page()
    page.text_edit.setPlainText("   \n ")
    assert not page.add_btn.isEnabled()


# ---------------------------------------------------------------------------
# Versions, authors, append-only
# ---------------------------------------------------------------------------

def test_add_correct_withdraw_append_versions_and_keep_earlier_ones(qapp):
    page, project, host = _page()
    lab_book_prefs.set_note_author("E.B.")
    page.refresh_author()
    _write(page, "First text.", date="2026-12-14", link="Blot: GAPDH")
    v1_dump = _dumps(project)[0]

    lab_book_prefs.set_note_author("X.Y.")          # another author corrects
    page.refresh_author()
    _correct(page, "Corrected text.")
    assert _dumps(project)[0] == v1_dump

    lab_book_prefs.set_note_author("")              # not set any more
    page.refresh_author()
    _withdraw(page)
    dumps = _dumps(project)
    assert dumps[0] == v1_dump

    versions = project.lab_book.entries
    assert [v.version for v in versions] == [1, 2, 3]
    assert len({v.entry_id for v in versions}) == 1
    assert versions[0].supersedes_sha256 is None
    for prev, nxt in pairwise(versions):
        assert nxt.supersedes_sha256 == labbook.entry_sha256(prev)
    assert [v.author for v in versions] == ["E.B.", "X.Y.", None]
    assert [v.text for v in versions] == ["First text.", "Corrected text.", ""]
    assert [v.withdrawn for v in versions] == [False, False, True]
    # The correction kept the date and the link.
    assert versions[1].experiment_date == "2026-12-14"
    assert versions[1].links == versions[0].links

    logged = [e for e in project.operation_log if e.operation in labbook.ENTRY_OPERATIONS]
    assert [e.new_value["author"] for e in logged] == ["E.B.", "X.Y.", None]
    assert [e.new_value["sha256"] for e in logged] == [labbook.entry_sha256(v) for v in versions]
    assert host.saves == 3
    assert page.verification_label.text() == "Notes verified: 3 versions, chain ok"

    history = history_text(project, versions[0].entry_id)
    assert "First text." in history and "Corrected text." in history
    assert "Author: E.B. (not verified)" in history
    assert "Author: X.Y. (not verified)" in history
    assert "Author: not set (not verified)" in history


def test_changing_the_author_leaves_earlier_versions_unchanged(qapp):
    page, project, _ = _page()
    lab_book_prefs.set_note_author("E.B.")
    _write(page, "Note.")
    before = _dumps(project)
    lab_book_prefs.set_note_author("X.Y.")
    page.refresh_author()
    page.reload()
    assert _dumps(project) == before
    assert project.lab_book.entries[0].author == "E.B."


def test_author_line(qapp):
    page, _, _ = _page()
    assert page.author_label.text() == "Author: not set (Preferences)"
    lab_book_prefs.set_note_author("E.B.")
    page.refresh_author()
    assert page.author_label.text() == "Author: E.B. (from Preferences; not verified)"


def test_unchanged_correction_writes_no_version(qapp):
    page, project, host = _page()
    _write(page, "Same.")
    page.notes_list.setCurrentRow(0)
    page.correct_btn.click()
    assert page.add_btn.text() == "Save correction"
    page.add_btn.click()
    assert len(project.lab_book.entries) == 1 and host.saves == 1
    assert page.add_btn.text() == "Add note" and page.text_edit.toPlainText() == ""


def test_correction_can_change_date_and_link(qapp):
    page, project, _ = _page()
    _write(page, "Note.", link="Blot: GAPDH")
    page.notes_list.setCurrentRow(0)
    page.correct_btn.click()
    assert page.link_combo.currentText() == "Blot: GAPDH"
    page.date_edit.setText("2026-12-10")
    page.link_combo.setCurrentIndex(page.link_combo.findText("Channel: GAPDH · ch1"))
    page.add_btn.click()
    v2 = project.lab_book.entries[1]
    assert v2.experiment_date == "2026-12-10"
    assert [link.model_dump(exclude_none=True) for link in v2.links] == [
        {"kind": "channel", "blot_id": "n1", "channel_index": 1}]


def test_withdrawn_note_is_struck_and_cannot_be_corrected(qapp):
    page, project, _ = _page()
    _write(page, "To withdraw.")
    _withdraw(page)
    item = page.notes_list.item(0)
    assert item.font().strikeOut()
    v2 = project.lab_book.entries[1]
    assert f"v2, withdraws v1 · withdrawn {lab_book_notes.local_date(v2.created_utc)}" in item.text()
    assert "To withdraw." in item.text()                 # the text it withdrew, struck
    assert not page.correct_btn.isEnabled() and not page.withdraw_btn.isEnabled()
    assert page.history_btn.isEnabled()


def test_withdraw_cancelled_changes_nothing(qapp):
    page, project, host = _page()
    _write(page, "Keep.")
    with patch.object(page, "confirm_withdraw", return_value=False):
        page.withdraw_btn.click()
    assert len(project.lab_book.entries) == 1 and host.saves == 1


def test_list_rows_newest_first_with_badge_and_correction_date(qapp):
    page, project, _ = _page()
    lab_book_prefs.set_note_author("E.B.")
    _write(page, "Older note.", date="2026-12-01")
    _write(page, "Newer note.\nSecond line.", date="2026-12-02", link="Channel: GAPDH · ch0")
    lab_book_prefs.set_note_author("X.Y.")
    _correct(page, "Older note, corrected.", row=1)
    v2 = project.lab_book.entries[-1]
    assert _rows(page) == [
        "2026-12-02 · E.B. · Channel: GAPDH · ch0\nNewer note.",
        ("2026-12-01 · E.B., X.Y. · no link\n"
         f"v2, corrects v1 · corrected {lab_book_notes.local_date(v2.created_utc)}\nOlder note, corrected."),
    ]


def test_no_api_path_edits_an_existing_version(qapp):
    """The page only appends (add_entry, revise_entry, withdraw_entry): after
    any sequence of actions, every earlier version is as it was."""
    page, project, _ = _page()
    snapshots = []
    _write(page, "a")
    snapshots.append(_dumps(project))
    _correct(page, "b")
    snapshots.append(_dumps(project))
    _write(page, "c")
    snapshots.append(_dumps(project))
    _withdraw(page, row=1)
    snapshots.append(_dumps(project))
    for before, after in pairwise(snapshots):
        assert after[:len(before)] == before
    assert labbook.verify_entries(project).status == "ok"


# ---------------------------------------------------------------------------
# Text never published; shown as plain text
# ---------------------------------------------------------------------------

def test_composer_text_never_in_log_or_reports(qapp, tmp_path):
    page, project, _ = _page(make_project())
    lab_book_prefs.set_note_author("E.B.")
    _write(page, SENTINEL, date="2026-12-14")
    _correct(page, SENTINEL_2)
    salts = [e.salt for e in project.lab_book.entries]
    outputs = _outputs(tmp_path, project)
    for name, text in outputs.items():
        for secret in (SENTINEL, SENTINEL_2, "SENTINEL", *salts):
            assert secret not in text, (name, secret)
    # The report does carry the versions' hashes and authors.
    report = json.loads(outputs["json"])["lab_book"]["entries"]
    assert [i["author"] for i in report["items"]] == ["E.B.", "E.B."]


def test_text_is_shown_plain_never_rendered(qapp):
    page, _, _ = _page()
    text = "**bold** <b>tag</b> ![img](file:///etc/hosts) [link](https://example.org)"
    _write(page, text)
    page.notes_list.setCurrentRow(0)
    assert isinstance(page.note_view, QPlainTextEdit)
    assert page.note_view.toPlainText() == text


def test_history_is_read_only(qapp):
    page, project, _ = _page()
    _write(page, "One.")
    _correct(page, "Two.")
    shown = []
    with patch.object(page, "show_history", side_effect=shown.append):
        page.history_btn.click()
    assert shown == [project.lab_book.entries[0].entry_id]
    dialog = NoteHistoryDialog(project, shown[0])
    assert isinstance(dialog.view, QPlainTextEdit) and dialog.view.isReadOnly()
    text = dialog.view.toPlainText()
    assert text.index("Version 1") < text.index("One.") < text.index("Version 2") < \
        text.index("Two.")


def test_withdrawal_stores_empty_text_and_history_keeps_earlier(qapp):
    page, project, _ = _page()
    _write(page, "Readable later.")
    _withdraw(page)
    assert project.lab_book.entries[-1].text == ""
    history = history_text(project, project.lab_book.entries[0].entry_id)
    assert "Readable later." in history and "Version 2 (withdrawal)" in history


# ---------------------------------------------------------------------------
# Verification and clock lines
# ---------------------------------------------------------------------------

def test_clock_line(qapp):
    page, _, _ = _page()
    assert page.clock_label.text() == CLOCK_LINE == (
        "Dates come from this computer's clock; the log is tamper-evident, not tamper-proof.")


def test_verification_lines(qapp):
    page, project, _ = _page()
    assert page.verification_label.text() == "No notes yet."
    _write(page, "One.", date="2026-12-14")
    assert page.verification_label.text() == "Notes verified: 1 version, chain ok"
    project.lab_book.entries[0].text = "Edited outside PysternBlot."
    page.reload()
    assert page.verification_label.text() == (
        "Notes not verified (changed): the note of 2026-12-14 v1: hash differs from the one "
        "logged")


def test_tampered_project_json_is_shown_changed(qapp, tmp_path):
    ws = Workspace(root=tmp_path / "ws")
    ws.ensure()
    project = make_project([_blot("b1")])
    labbook.add_entry(project, "Original.", timestamp_utc=T0)
    path = ws.save_project(project)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["lab_book"]["entries"][0]["text"] = "Tampered."
    path.write_text(json.dumps(data), encoding="utf-8")
    page, _, _ = _page(ws.load_project(str(path)))
    assert page.verification_label.text().startswith("Notes not verified (changed)")


# ---------------------------------------------------------------------------
# Read-only, lost lock, draft
# ---------------------------------------------------------------------------

def test_read_only_adds_nothing(qapp):
    page, project, host = _page()
    _write(page, "Existing.")
    page.set_read_only(True)
    page.notes_list.setCurrentRow(0)
    assert page.text_edit.isReadOnly() and page.date_edit.isReadOnly()
    assert not page.add_btn.isEnabled()
    assert not page.correct_btn.isEnabled() and not page.withdraw_btn.isEnabled()
    assert not page.today_btn.isEnabled() and not page.link_combo.isEnabled()
    assert page.history_btn.isEnabled()
    page.text_edit.setPlainText("typed anyway")
    page._save()
    page._withdraw()
    page._start_correction()
    assert len(project.lab_book.entries) == 1 and host.saves == 1


def test_lock_lost_while_typing_keeps_the_text(qapp):
    page, project, host = _page()
    page.text_edit.setPlainText(SENTINEL)
    host.may_edit = False                   # the window refuses: lock lost
    page.add_btn.click()
    assert project.lab_book is None and host.saves == 0
    assert page.text_edit.toPlainText() == SENTINEL
    assert page.is_unsaved() and page.text_edit.toolTip() == UNSAVED_TIP
    page.set_read_only(True)                # the window then goes read-only
    page.reload()                           # and the tab is shown again
    assert page.text_edit.toPlainText() == SENTINEL and page.is_unsaved()


def test_lock_lost_at_save_keeps_the_text(qapp):
    page, _, _host = _page(saved=False)
    page.text_edit.setPlainText("Typed.")
    page.add_btn.click()
    assert page.text_edit.toPlainText() == "Typed." and page.is_unsaved()


def test_lock_lost_during_a_correction_keeps_it(qapp):
    page, project, host = _page()
    _write(page, "One.")
    page.notes_list.setCurrentRow(0)
    page.correct_btn.click()
    page.text_edit.setPlainText("Corrected, not saved.")
    host.may_edit = False
    page.add_btn.click()
    assert len(project.lab_book.entries) == 1
    assert page.text_edit.toPlainText() == "Corrected, not saved." and page.is_unsaved()
    assert page.add_btn.text() == "Save correction"


def test_saved_note_clears_the_unsaved_mark(qapp):
    page, project, host = _page()
    page.text_edit.setPlainText("Typed.")
    host.may_edit = False
    page.add_btn.click()
    host.may_edit = True
    page.add_btn.click()
    assert len(project.lab_book.entries) == 1
    assert not page.is_unsaved() and page.text_edit.toPlainText() == ""


def test_draft_kept_on_reload_cleared_for_another_project(qapp):
    page, project, host = _page()
    page.text_edit.setPlainText("Draft.")
    page.bind(project, host)
    assert page.text_edit.toPlainText() == "Draft."
    page.bind(make_project(), host)
    assert page.text_edit.toPlainText() == ""


def test_correct_asks_before_replacing_a_draft(qapp):
    page, _, _ = _page()
    _write(page, "Saved note.")
    page.text_edit.setPlainText("Another draft.")
    page.notes_list.setCurrentRow(0)
    with patch.object(page, "confirm_replace_draft", return_value=False):
        page.correct_btn.click()
    assert page.text_edit.toPlainText() == "Another draft." and page.add_btn.text() == "Add note"


# ---------------------------------------------------------------------------
# Links
# ---------------------------------------------------------------------------

def test_links_offered_and_missing_shown(qapp):
    page, project, _ = _page()
    labels = [page.link_combo.itemText(i) for i in range(page.link_combo.count())]
    assert labels == ["(no link)", "Blot: GAPDH", "Blot: GAPDH", "Channel: GAPDH · ch0",
                      "Channel: GAPDH · ch1"]
    labbook.add_entry(project, "Gone.", timestamp_utc=T0,
                      links=[{"kind": "blot", "blot_id": "gone"}])
    page.reload()
    assert "missing (blot gone)" in _rows(page)[0]


# ---------------------------------------------------------------------------
# In the tab and the window
# ---------------------------------------------------------------------------

def test_tab_passes_read_only_to_notes(qapp, tmp_path):
    host = Host()
    host.workspace = Workspace(root=tmp_path / "ws")
    host.workspace.ensure()
    tab = LabBookTab()
    tab.bind(make_project([_blot("b1")]), host)
    tab.set_read_only(True)
    assert tab.notes_page.text_edit.isReadOnly()


def test_window_note_logged_saved_and_author_follows_preferences(qapp, tmp_path):
    from pysternblot.ui.main_window import MainWindow
    ws = Workspace(root=tmp_path / "ws")
    ws.ensure()
    path = ws.save_project(make_project([_blot("b1")]))
    win = MainWindow(ws)
    win.current_project = ws.load_project(str(path))
    win._bind_lab_book()
    editor, page = win.lab_library_editor, win.lab_book_tab.notes_page
    editor.author_edit.setText("E.B.")
    editor.author_edit.editingFinished.emit()
    assert page.author_label.text() == "Author: E.B. (from Preferences; not verified)"
    _write(page, SENTINEL)
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["lab_book"]["entries"][0]["author"] == "E.B."
    assert saved["operation_log"][-1]["operation"] == "lab_book_entry_added"
    assert SENTINEL not in json.dumps(saved["operation_log"])
