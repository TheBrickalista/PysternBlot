# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only

"""The Lab book tab (Blots & channels, Antibodies & methods), the
Preferences library editor, and their place in the main window."""

from __future__ import annotations

import json
from unittest.mock import patch

import pytest
from PySide6.QtWidgets import QApplication, QLineEdit, QMessageBox
from test_lab_book import T0, _blot, make_project

from pysternblot import labbook
from pysternblot.labbook import ANTIBODY, METHOD
from pysternblot.models import AntibodyRecord, LabLibrary, MethodPreset
from pysternblot.storage import Workspace, project_json_text
from pysternblot.ui import lab_book_mixin, project_io_mixin
from pysternblot.ui.lab_book_forms import UNSAVED_TIP
from pysternblot.ui.lab_book_tab import PAGE_PROBES, PAGE_RECORDS, LabBookTab
from pysternblot.ui.lab_library_editor import LabLibraryEditor


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


class Host:
    """What MainWindow provides to the tab (ui/lab_book_mixin.py)."""

    def __init__(self, workspace, *, may_edit=True, saved=True):
        self.workspace = workspace
        self.may_edit = may_edit
        self.saved = saved
        self.saves = 0
        self.offers = []
        self.suggestions = []

    def lab_book_may_edit(self):
        return self.may_edit

    def lab_book_committed(self):
        self.saves += 1
        return self.saved

    def lab_book_offer_antibody_name(self, blot_id, channel_index, name):
        self.offers.append((blot_id, channel_index, name))

    def lab_book_add_antibody_suggestion(self, name):
        self.suggestions.append(name)


def _ws(tmp_path) -> Workspace:
    ws = Workspace(root=tmp_path / "ws")
    ws.ensure()
    return ws


def _tab(tmp_path, project=None, **host_kw):
    project = project or make_project([_blot("b1"), _blot("n1", nir=True)])
    host = Host(_ws(tmp_path), **host_kw)
    tab = LabBookTab()
    tab.bind(project, host)
    return tab, project, host


def _type_and_finish(widget: QLineEdit, text: str) -> None:
    """Keystrokes (no commit), then editing finished (one commit)."""
    widget.clear()
    for i in range(1, len(text) + 1):
        widget.setText(text[:i])
    widget.editingFinished.emit()


def _field(tab, name):
    return tab.probe_form._widgets[name]


# ---------------------------------------------------------------------------
# Pages and rows
# ---------------------------------------------------------------------------

def test_only_the_four_pages(qapp, tmp_path):
    tab, _, _ = _tab(tmp_path)
    assert [tab.pages.tabText(i) for i in range(tab.pages.count())] == [
        "Gels", PAGE_PROBES, PAGE_RECORDS, "Notes", "Attachments"]


def test_one_row_per_ecl_blot_and_nir_channel_and_missing_kept(qapp, tmp_path):
    project = make_project([_blot("b1"), _blot("n1", nir=True)])
    labbook.set_probe_field(project, "gone", None, "primary_dilution", "1:10", timestamp_utc=T0)
    tab, _, _ = _tab(tmp_path, project)
    texts = [tab.probe_list.item(i).text() for i in range(tab.probe_list.count())]
    assert texts == ["GAPDH", "GAPDH · ch0", "GAPDH · ch1", "missing (blot gone)"]
    tab.probe_list.setCurrentRow(3)
    assert _field(tab, "primary_dilution").text() == "1:10"
    assert _field(tab, "primary_dilution").isReadOnly()
    assert len(project.lab_book.probes) == 1


# ---------------------------------------------------------------------------
# Commits
# ---------------------------------------------------------------------------

def test_one_entry_and_one_save_per_committed_edit(qapp, tmp_path):
    tab, project, host = _tab(tmp_path)
    tab.probe_list.setCurrentRow(2)                      # n1 ch1
    _type_and_finish(_field(tab, "primary_dilution"), "1:2000")
    ops = [e.operation for e in project.operation_log]
    assert ops == ["lab_book_created", "probe_record_changed"]
    assert host.saves == 1
    assert labbook.find_probe(project.lab_book, "n1", 1).primary_dilution == "1:2000"
    _field(tab, "primary_dilution").editingFinished.emit()   # unchanged: nothing
    assert len(project.operation_log) == 2 and host.saves == 1


def test_refused_edit_keeps_text_marked_unsaved_until_reload(qapp, tmp_path):
    tab, project, host = _tab(tmp_path, may_edit=False)
    widget = _field(tab, "primary_dilution")
    _type_and_finish(widget, "1:500")
    assert project.operation_log == [] and project.lab_book is None and host.saves == 0
    assert widget.text() == "1:500"
    assert tab.probe_form.is_unsaved("primary_dilution")
    assert "#d97706" in widget.styleSheet() and widget.toolTip() == UNSAVED_TIP
    tab.reload()                                          # the tab is shown again
    assert widget.text() == "" and not tab.probe_form.is_unsaved("primary_dilution")
    assert widget.toolTip() == ""


def test_lost_lock_marks_the_field_unsaved(qapp, tmp_path):
    tab, _project, host = _tab(tmp_path, saved=False)
    widget = _field(tab, "imaging_note")
    _type_and_finish(widget, "30 s")
    assert host.saves == 1 and tab.probe_form.is_unsaved("imaging_note")
    assert widget.text() == "30 s"


def test_read_only_widgets(qapp, tmp_path):
    tab, project, _ = _tab(tmp_path)
    labbook.add_record(project, ANTIBODY, timestamp_utc=T0, name="a")
    tab.reload()
    tab.select_record(ANTIBODY, project.lab_book.antibodies[0].id)
    tab.set_read_only(True)
    assert _field(tab, "primary_dilution").isReadOnly()
    assert not _field(tab, "primary_antibody_id").isEnabled()
    assert tab.record_forms[ANTIBODY]._widgets["name"].isReadOnly()
    for b in (tab.new_antibody_btn, tab.new_method_btn, tab.from_library_btn,
              tab.update_btn, tab.remove_btn):
        assert not b.isEnabled()
    assert tab.save_to_library_btn.isEnabled()           # the workspace only
    tab.set_read_only(False)
    assert not _field(tab, "primary_dilution").isReadOnly()
    assert tab.new_antibody_btn.isEnabled()


# ---------------------------------------------------------------------------
# Records
# ---------------------------------------------------------------------------

def test_rrid_flagged_as_typed_and_kept(qapp, tmp_path):
    tab, project, _ = _tab(tmp_path)
    tab._new_record(ANTIBODY)
    form = tab.record_forms[ANTIBODY]
    rrid = form._widgets["rrid"]
    rrid.setText("AB_12")
    assert "#dc2626" in rrid.styleSheet() and "Not a valid RRID" in form.rrid_hint.text()
    rrid.editingFinished.emit()
    assert project.lab_book.antibodies[0].rrid == "AB_12"
    rrid.setText("ab_2533977")
    assert rrid.styleSheet() == "" and form.rrid_hint.text() == ""
    rrid.editingFinished.emit()
    assert project.lab_book.antibodies[0].rrid == "RRID:AB_2533977"


def test_record_field_one_entry_per_commit(qapp, tmp_path):
    tab, project, host = _tab(tmp_path)
    tab._new_record(ANTIBODY)
    n, saves = len(project.operation_log), host.saves
    _type_and_finish(tab.record_forms[ANTIBODY]._widgets["supplier"], "Abcam")
    assert len(project.operation_log) == n + 1 and host.saves == saves + 1
    assert project.operation_log[-1].operation == "lab_book_record_changed"


def test_from_library_copies_only_the_chosen_entry(qapp, tmp_path):
    tab, project, host = _tab(tmp_path)
    host.workspace.save_lab_library(LabLibrary(antibodies=[
        AntibodyRecord(id="lib_1", name="anti-GAPDH"), AntibodyRecord(id="lib_2", name="other")]))
    with patch.object(tab, "pick_from_library", return_value=(ANTIBODY, "lib_1")):
        tab._record_from_library()
    assert [a.name for a in project.lab_book.antibodies] == ["anti-GAPDH"]
    assert project.lab_book.antibodies[0].origin.library_entry_id == "lib_1"


def test_drift_badge_then_update_from_library(qapp, tmp_path):
    tab, project, host = _tab(tmp_path)
    host.workspace.save_lab_library(LabLibrary(methods=[
        MethodPreset(id="lib_m", kind="blocking", name="5 % milk")]))
    with patch.object(tab, "pick_from_library", return_value=(METHOD, "lib_m")):
        tab._record_from_library()
    assert tab.method_table.item(0, 2).text() == ""
    library = host.workspace.load_lab_library()
    library.methods[0].text = "TBST, 1 h"
    host.workspace.save_lab_library(library)
    tab.reload()
    assert tab.method_table.item(0, 2).text() == "library entry changed"
    tab.select_record(METHOD, project.lab_book.methods[0].id)
    with patch.object(tab, "confirm_update", return_value=True) as confirm:
        tab._update_from_library()
    assert confirm.call_args.args[0] == [("text", "", "TBST, 1 h")]
    assert project.lab_book.methods[0].text == "TBST, 1 h"
    assert tab.method_table.item(0, 2).text() == ""
    assert project.operation_log[-1].note == "Updated from library entry lib_m"


def test_update_cancelled_changes_nothing(qapp, tmp_path):
    tab, project, host = _tab(tmp_path)
    host.workspace.save_lab_library(LabLibrary(antibodies=[AntibodyRecord(id="l", name="x")]))
    with patch.object(tab, "pick_from_library", return_value=(ANTIBODY, "l")):
        tab._record_from_library()
    library = host.workspace.load_lab_library()
    library.antibodies[0].lot = "3"
    host.workspace.save_lab_library(library)
    tab.select_record(ANTIBODY, project.lab_book.antibodies[0].id)
    n = len(project.operation_log)
    with patch.object(tab, "confirm_update", return_value=False):
        tab._update_from_library()
    assert len(project.operation_log) == n and project.lab_book.antibodies[0].lot == ""


def test_remove_refused_while_referenced(qapp, tmp_path):
    tab, project, _ = _tab(tmp_path)
    ab = labbook.add_record(project, ANTIBODY, timestamp_utc=T0, name="anti-X")
    labbook.set_probe_field(project, "b1", None, "primary_antibody_id", ab.id, timestamp_utc=T0)
    tab.reload()
    tab.select_record(ANTIBODY, ab.id)
    n = len(project.operation_log)
    with patch("pysternblot.ui.lab_book_tab.QMessageBox.information") as info:
        tab._remove_record()
    assert "blot b1 (primary)" in info.call_args.args[2]
    assert len(project.operation_log) == n and len(project.lab_book.antibodies) == 1
    labbook.set_probe_field(project, "b1", None, "primary_antibody_id", None, timestamp_utc=T0)
    with patch.object(tab, "confirm_remove", return_value=True):
        tab._remove_record()
    assert project.lab_book.antibodies == []
    assert project.operation_log[-1].operation == "lab_book_record_removed"


def test_save_to_library_writes_the_workspace_only(qapp, tmp_path):
    tab, project, host = _tab(tmp_path)
    tab._new_record(METHOD)
    n = len(project.operation_log)
    tab._save_to_library()
    assert [m.name for m in host.workspace.load_lab_library().methods] == ["New method"]
    assert len(project.operation_log) == n


# ---------------------------------------------------------------------------
# Primary antibody: name suggestion and the offer
# ---------------------------------------------------------------------------

def test_primary_antibody_suggests_and_offers_the_name(qapp, tmp_path):
    tab, project, host = _tab(tmp_path)
    ab = labbook.add_record(project, ANTIBODY, timestamp_utc=T0, name="anti-GAPDH")
    tab.reload()
    tab.probe_list.setCurrentRow(0)
    combo = _field(tab, "primary_antibody_id")
    combo.setCurrentIndex(combo.findData(ab.id))
    combo.activated.emit(combo.currentIndex())
    assert labbook.find_probe(project.lab_book, "b1", None).primary_antibody_id == ab.id
    assert host.suggestions == ["anti-GAPDH"]
    assert host.offers == [("b1", None, "anti-GAPDH")]


def test_no_offer_when_the_blot_has_a_name(qapp, tmp_path):
    project = make_project([_blot("b1")])
    project.panel.blots[0].antibody_name = "already"
    tab, _, host = _tab(tmp_path, project)
    ab = labbook.add_record(project, ANTIBODY, timestamp_utc=T0, name="anti-GAPDH")
    tab.reload()
    combo = _field(tab, "primary_antibody_id")
    combo.setCurrentIndex(combo.findData(ab.id))
    combo.activated.emit(combo.currentIndex())
    assert host.offers == []


# ---------------------------------------------------------------------------
# Preferences library editor
# ---------------------------------------------------------------------------

def _editor(tmp_path, library=None):
    ws = _ws(tmp_path)
    if library is not None:
        ws.save_lab_library(library)
    return LabLibraryEditor(ws), ws


def test_editor_save_writes_the_file(qapp, tmp_path):
    editor, ws = _editor(tmp_path, LabLibrary(antibodies=[AntibodyRecord(id="a1", name="x")]))
    editor.form._widgets["rrid"].setText("ab_2533977")
    assert editor.has_unsaved_changes()
    assert editor.save()
    assert ws.load_lab_library().antibodies[0].rrid == "RRID:AB_2533977"
    assert not editor.has_unsaved_changes()


def test_editor_asks_before_dropping_edits(qapp, tmp_path):
    library = LabLibrary(antibodies=[AntibodyRecord(id="a1", name="one"),
                                     AntibodyRecord(id="a2", name="two")])
    editor, ws = _editor(tmp_path, library)
    editor.form._widgets["lot"].setText("L1")
    combo = editor.entry_combo
    with patch.object(editor, "ask_unsaved", return_value="cancel") as ask:
        combo.setCurrentIndex(1)
        editor._on_entry_picked(1)
    ask.assert_called_once()
    assert combo.currentData() == "a1" and editor.form._widgets["lot"].text() == "L1"
    with patch.object(editor, "ask_unsaved", return_value="discard"):
        combo.setCurrentIndex(1)
        editor._on_entry_picked(1)
    assert combo.currentData() == "a2" and ws.load_lab_library().antibodies[0].lot == ""
    editor.form._widgets["lot"].setText("L2")
    with patch.object(editor, "ask_unsaved", return_value="save"):
        assert editor.confirm_leave()
    assert ws.load_lab_library().antibodies[1].lot == "L2"


def test_editor_new_and_delete_ask_too(qapp, tmp_path):
    editor, _ = _editor(tmp_path, LabLibrary(antibodies=[AntibodyRecord(id="a1", name="one")]))
    editor.form._widgets["lot"].setText("L1")
    with patch.object(editor, "ask_unsaved", return_value="cancel") as ask:
        editor.new_entry()
        editor.duplicate_entry()
        editor.delete_entry()
    assert ask.call_count == 3 and editor.form._widgets["lot"].text() == "L1"


def test_editor_keeps_a_save_to_library_made_meanwhile(qapp, tmp_path):
    editor, ws = _editor(tmp_path, LabLibrary(antibodies=[AntibodyRecord(id="a1", name="one")]))
    editor.form._widgets["lot"].setText("L1")
    library = ws.load_lab_library()
    library.antibodies.append(AntibodyRecord(id="a9", name="from a project"))
    ws.save_lab_library(library)
    assert editor.save()
    assert [(a.id, a.lot) for a in ws.load_lab_library().antibodies] == [("a1", "L1"),
                                                                          ("a9", "")]


def test_editor_refuses_a_corrupt_library_and_leaves_it(qapp, tmp_path):
    ws = _ws(tmp_path)
    ws.lab_library_file.write_bytes(b"{broken")
    editor = LabLibraryEditor(ws)
    assert editor.error_label.isVisibleTo(editor) and "could not be read" in editor.error_label.text()
    assert not editor.new_btn.isEnabled() and not editor.save_btn.isEnabled()
    assert not editor.save() and editor.confirm_leave()
    assert ws.lab_library_file.read_bytes() == b"{broken"


# ---------------------------------------------------------------------------
# Main window
# ---------------------------------------------------------------------------

def _window(tmp_path):
    from pysternblot.ui.main_window import MainWindow
    ws = _ws(tmp_path)
    project = make_project([_blot("b1")])
    path = ws.save_project(project)
    win = MainWindow(ws)
    win.current_project = ws.load_project(str(path))
    win._bind_lab_book()
    return win, path


def test_tab_after_legend(qapp, tmp_path):
    win, _ = _window(tmp_path)
    names = [win.tabs.tabText(i) for i in range(win.tabs.count())]
    assert names[names.index("Legend") + 1] == "Lab book"


def test_window_edit_is_logged_and_saved(qapp, tmp_path):
    win, path = _window(tmp_path)
    _type_and_finish(_field(win.lab_book_tab, "primary_dilution"), "1:1000")
    saved = path.read_text(encoding="utf-8")
    assert '"primary_dilution": "1:1000"' in saved and "probe_record_changed" in saved


def test_window_read_only_no_entry_no_save(qapp, tmp_path):
    win, path = _window(tmp_path)
    win._set_read_only(win.current_project, True)
    assert _field(win.lab_book_tab, "primary_dilution").isReadOnly()   # _update_read_only_indicator
    before = path.read_bytes()
    with patch.object(project_io_mixin.QMessageBox, "information") as info:
        win.lab_book_tab._on_probe_field("primary_dilution", "1:1000")
    info.assert_called_once()
    assert win.current_project.operation_log == [] and win.current_project.lab_book is None
    assert path.read_bytes() == before
    assert win.lab_book_tab.probe_form.is_unsaved("primary_dilution")
    # The Preferences library stays editable.
    assert win.lab_library_editor.new_btn.isEnabled()


def test_window_offer_accepted_logs_antibody_name(qapp, tmp_path):
    win, path = _window(tmp_path)
    with patch.object(lab_book_mixin.QMessageBox, "question", return_value=QMessageBox.Yes):
        win.lab_book_offer_antibody_name("b1", None, "anti-GAPDH")
    blot = win.current_project.panel.blots[0]
    assert blot.antibody_name == "anti-GAPDH"
    entry = win.current_project.operation_log[-1]
    assert (entry.operation, entry.old_value, entry.new_value) == (
        "antibody_name_changed", "", "anti-GAPDH")
    assert "anti-GAPDH" in path.read_text(encoding="utf-8")


def test_window_offer_declined_changes_nothing(qapp, tmp_path):
    win, _ = _window(tmp_path)
    with patch.object(lab_book_mixin.QMessageBox, "question", return_value=QMessageBox.No):
        win.lab_book_offer_antibody_name("b1", None, "anti-GAPDH")
    assert win.current_project.panel.blots[0].antibody_name == ""
    assert win.current_project.operation_log == []


def test_leaving_preferences_with_unsaved_library_edits_asks(qapp, tmp_path):
    win, _ = _window(tmp_path)
    editor = win.lab_library_editor
    editor.workspace.save_lab_library(LabLibrary(antibodies=[AntibodyRecord(id="a", name="x")]))
    editor.reload()
    prefs = win.tabs.indexOf(win._preferences_tab)
    win.tabs.setCurrentIndex(prefs)
    editor.form._widgets["lot"].setText("L")
    with patch.object(editor, "ask_unsaved", return_value="cancel"):
        win.tabs.setCurrentIndex(win.tabs.indexOf(win.lab_book_tab))
    assert win.tabs.currentIndex() == prefs and editor.form._widgets["lot"].text() == "L"
    with patch.object(editor, "ask_unsaved", return_value="save"):
        win.tabs.setCurrentIndex(win.tabs.indexOf(win.lab_book_tab))
    assert win.tabs.currentWidget() is win.lab_book_tab
    assert editor.workspace.load_lab_library().antibodies[0].lot == "L"


def test_close_with_unsaved_library_edits_can_be_cancelled(qapp, tmp_path):
    from PySide6.QtGui import QCloseEvent
    win, _ = _window(tmp_path)
    editor = win.lab_library_editor
    editor.workspace.save_lab_library(LabLibrary(antibodies=[AntibodyRecord(id="a", name="x")]))
    editor.reload()
    editor.form._widgets["lot"].setText("L")
    event = QCloseEvent()
    with patch.object(editor, "ask_unsaved", return_value="cancel"):
        win.closeEvent(event)
    assert not event.isAccepted()
    assert editor.form._widgets["lot"].text() == "L"


def test_renumbering_channels_remaps_probe_records(qapp, tmp_path):
    from pysternblot.models import BlotChannel
    from pysternblot.ui.main_window import MainWindow
    ws = _ws(tmp_path)
    blot = _blot("n1", nir=True)
    blot.channels = [BlotChannel(asset_sha256=c * 64, channel_index=i)
                     for c, i in (("b", 1), ("c", 1), ("d", 3))]
    project = make_project([blot])
    labbook.set_probe_field(project, "n1", 1, "imaging_note", "700", timestamp_utc=T0)
    labbook.set_probe_field(project, "n1", 3, "imaging_note", "800", timestamp_utc=T0)
    path = ws.save_project(project)
    win = MainWindow(ws)
    project = ws.load_project(str(path))
    with patch.object(win, "_ask_renumber_channels", return_value=True):
        assert win._handle_duplicate_nir_channels(project)
    ops = [e.operation for e in project.operation_log]
    assert ops.count("lab_book_links_remapped") == 1
    assert ops[-2:] == ["nir_channels_renumbered", "lab_book_links_remapped"]
    assert labbook.find_probe(project.lab_book, "n1", 0).imaging_note == "700"
    assert labbook.find_probe(project.lab_book, "n1", 2).imaging_note == "800"
    from pysternblot.logchain import verify_log_chain
    assert verify_log_chain(project).status == "ok"


# ---------------------------------------------------------------------------
# Duplicate keys (e.g. a hand-edited project.json): reported, row refused
# ---------------------------------------------------------------------------

def _hand_edited_with_duplicate(tmp_path):
    """A project.json whose lab book has two records for n1 ch1, as a hand
    edit would leave it (not through labbook.py, so not logged)."""
    project = make_project([_blot("b1"), _blot("n1", nir=True)])
    labbook.set_probe_field(project, "n1", 1, "primary_dilution", "1:1000", timestamp_utc=T0)
    data = json.loads(project_json_text(project))
    data["lab_book"]["probes"].append({"blot_id": "n1", "channel_index": 1,
                                       "primary_dilution": "1:500"})
    path = tmp_path / "proj" / "project.json"
    path.parent.mkdir()
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return path


def test_duplicate_keys_load_are_reported_and_the_row_refuses_edits(qapp, tmp_path):
    path = _hand_edited_with_duplicate(tmp_path)
    ws = _ws(tmp_path)
    project = ws.load_project(str(path))
    assert len(labbook.find_probes(project.lab_book, "n1", 1)) == 2
    problem = ("2 probe records for blot n1 channel 1: edits to it are refused until all "
               "but one are removed.")
    # The report's lab_book section (integrity.build_integrity_report embeds
    # lab_book_report as is; the whole report needs the image files).
    assert problem in labbook.lab_book_report(project)["problems"]

    host = Host(ws)
    tab = LabBookTab()
    tab.bind(project, host)
    texts = [tab.probe_list.item(i).text() for i in range(tab.probe_list.count())]
    assert texts[2] == "GAPDH · ch1 — conflict: 2 records"
    assert texts[1] == "GAPDH · ch0"
    tab.probe_list.setCurrentRow(2)
    assert _field(tab, "primary_dilution").isReadOnly()
    assert _field(tab, "primary_dilution").text() == ""          # neither record picked
    message = tab.conflict_label.text()
    assert tab.conflict_label.isVisibleTo(tab) and tab.resolve_btn.isVisibleTo(tab)
    assert "record 1: primary dilution: 1:1000" in message
    assert "record 2: primary dilution: 1:500" in message

    # An edit that reaches the tab anyway is refused, naming the records.
    n = len(project.operation_log)
    with patch.object(QMessageBox, "warning") as warning:
        tab._on_probe_field("primary_dilution", "1:2")
    assert "record 2: primary dilution: 1:500" in warning.call_args.args[2]
    assert len(project.operation_log) == n and host.saves == 0
    assert tab.probe_form.is_unsaved("primary_dilution")

    # Nothing is repaired automatically: the user removes one.
    with patch.object(tab, "pick_record_to_remove", return_value=1) as pick:
        tab.resolve_btn.click()
    assert pick.call_args.args[1] == ["record 1: primary dilution: 1:1000",
                                      "record 2: primary dilution: 1:500"]
    assert project.operation_log[-1].operation == "probe_record_removed"
    assert host.saves == 1
    assert labbook.find_probe(project.lab_book, "n1", 1).primary_dilution == "1:1000"
    assert tab.probe_list.item(2).text() == "GAPDH · ch1"
    assert not tab.conflict_label.isVisibleTo(tab)
    assert not _field(tab, "primary_dilution").isReadOnly()
    assert _field(tab, "primary_dilution").text() == "1:1000"
    assert labbook.problems(project) == []


def test_duplicate_key_removal_refused_read_only(qapp, tmp_path):
    ws = _ws(tmp_path)
    project = ws.load_project(str(_hand_edited_with_duplicate(tmp_path)))
    host = Host(ws, may_edit=False)
    tab = LabBookTab()
    tab.bind(project, host)
    tab.set_read_only(True)
    tab.probe_list.setCurrentRow(2)
    assert not tab.resolve_btn.isEnabled()
    n = len(project.operation_log)
    with patch.object(tab, "pick_record_to_remove", return_value=0):
        tab._resolve_conflict()                   # host refuses (read-only)
    assert len(project.operation_log) == n
    assert len(labbook.find_probes(project.lab_book, "n1", 1)) == 2
