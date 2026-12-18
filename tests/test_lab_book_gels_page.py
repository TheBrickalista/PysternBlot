# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only

"""The Gels page, the gel mock-up and the gel box of Blots & channels:
one log entry per gesture, validation, read-only, rolled-back failed saves,
inheritance, amounts, conflicts, and gels in the Notes composer."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from test_lab_book import T0, _blot, make_project

from pysternblot import labbook
from pysternblot.models import BlotChannel, GelLink, LegendRow, LegendSettings
from pysternblot.storage import Workspace
from pysternblot.ui.lab_book_gels import (
    NO_CATEGORIES_HINT,
    SAMPLE_HINT,
    CategoriesDialog,
    GelsPage,
)
from pysternblot.ui.lab_book_tab import LabBookTab


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


class Host:
    def __init__(self, workspace=None, *, may_edit=True, saved=True):
        self.workspace = workspace
        self.may_edit = may_edit
        self.saved = saved
        self.saves = 0
        self.suggestions = ["siCtrl", "siKD1", "siRNA"]
        self.offers = []

    def lab_book_may_edit(self):
        return self.may_edit

    def lab_book_committed(self):
        self.saves += 1
        return self.saved

    def lab_book_legend_suggestions(self):
        return list(self.suggestions)

    def lab_book_add_legend_suggestion(self, text):
        if text.strip() and text not in self.suggestions:
            self.suggestions.append(text.strip())

    def lab_book_marker_sets(self):
        return [("ms1", "PageRuler Plus"), ("ms2", "Precision Plus")]

    def lab_book_offer_antibody_name(self, *a):
        self.offers.append(a)

    def lab_book_add_antibody_suggestion(self, name):
        pass


def _project(n_legend=8):
    project = make_project([_blot("b1"), _blot("n1", nir=True)])
    project.panel.legend = LegendSettings(lower_rows=[LegendRow(left="siRNA",
                                                                cells=[""] * n_legend)])
    return project


def _page(project=None, **host_kw):
    project = project or _project()
    host = Host(**host_kw)
    page = GelsPage()
    page.bind(project, host)
    return page, project, host


def _with_gel(page, project, n_lanes=10, categories=("siRNA",)):
    gel = labbook.add_gel(project, timestamp_utc=T0, n_lanes=n_lanes)
    if categories:
        labbook.set_categories(project, gel.id, list(categories), timestamp_utc=T0)
    page.reload()
    return gel


def _ops(project, since=0):
    return [e.operation for e in project.operation_log[since:]]


def _commit_text(widget, text):
    if hasattr(widget, "lineEdit"):                       # an editable combo
        widget.setCurrentText(text)
        widget.lineEdit().editingFinished.emit()
    else:
        widget.setText(text)
        widget.editingFinished.emit()


# ---------------------------------------------------------------------------
# Gels
# ---------------------------------------------------------------------------

def test_new_gel_logged_and_shown(qapp):
    page, project, host = _page()
    assert page.empty_label.isVisibleTo(page)
    page.new_btn.click()
    assert _ops(project) == ["lab_book_created", "gel_plan_added"] and host.saves == 1
    assert page.gel_combo.currentText() == "Gel 1"
    assert len(page.mockup.layout_data().wells) == 10


def test_rename_and_preset(qapp):
    page, project, _ = _page()
    gel = _with_gel(page, project)
    n = len(project.operation_log)
    with patch.object(page, "ask_name", return_value="Gel A"):
        page.rename_btn.click()
    from pysternblot.models import MethodPreset
    project.lab_book.methods.append(MethodPreset(id="meth_g", kind="gel", name="Bis-Tris"))
    project.lab_book.methods.append(MethodPreset(id="meth_b", kind="blocking", name="Milk"))
    page.reload()
    items = [page.preset_combo.itemText(i) for i in range(page.preset_combo.count())]
    assert items == ["(none)", "Bis-Tris"]                 # kind "gel" only
    page.preset_combo.setCurrentIndex(1)
    page.preset_combo.activated.emit(1)
    assert _ops(project, n) == ["gel_plan_renamed", "gel_plan_preset_changed"]
    assert gel.name == "Gel A" and gel.gel_preset_id == "meth_g"


def test_remove_refused_while_linked_naming_the_links(qapp):
    page, project, _ = _page()
    gel = _with_gel(page, project)
    labbook.set_gel_link(project, "b1", None, gel.id, 2, 9, timestamp_utc=T0)
    labbook.add_entry(project, "x", timestamp_utc=T0, experiment_date="2026-12-14",
                      links=[{"kind": "gel", "gel_id": gel.id}])
    n = len(project.operation_log)
    with patch.object(page, "show_refusal") as refusal, \
            patch.object(page, "confirm_remove_gel", return_value=True) as confirm:
        page.remove_btn.click()
    text = refusal.call_args.args[0]
    assert "blot b1 (lanes 2–9)" in text and "the note of 2026-12-14" in text
    confirm.assert_not_called()
    assert len(project.operation_log) == n and project.lab_book.gels == [gel]


def test_remove_when_free_logs_the_whole_plan(qapp):
    page, project, _ = _page()
    gel = _with_gel(page, project)
    with patch.object(page, "confirm_remove_gel", return_value=True):
        page.remove_btn.click()
    entry = project.operation_log[-1]
    assert entry.operation == "gel_plan_removed" and entry.old_value["id"] == gel.id
    assert page.empty_label.isVisibleTo(page)


def test_lane_count(qapp):
    page, project, _ = _page()
    gel = _with_gel(page, project)
    labbook.set_lane_field(project, gel.id, 9, "sample", "HeLa", timestamp_utc=T0)
    n = len(project.operation_log)
    page.lanes_spin.setValue(8)
    with patch.object(page, "confirm_trim", return_value=False) as ask:
        page.lanes_spin.editingFinished.emit()
    assert ask.call_args.args[0] == [9]
    assert len(gel.lanes) == 10 and page.lanes_spin.value() == 10
    labbook.set_gel_link(project, "b1", None, gel.id, 2, 9, timestamp_utc=T0)
    n = len(project.operation_log)
    page.lanes_spin.setValue(8)
    with patch.object(page, "confirm_trim", return_value=True), \
            patch.object(page, "show_refusal") as refusal:
        page.lanes_spin.editingFinished.emit()
    assert "blot b1 (lanes 2–9)" in refusal.call_args.args[0]
    assert len(gel.lanes) == 10 and len(project.operation_log) == n
    page.lanes_spin.setValue(12)
    page.lanes_spin.editingFinished.emit()
    assert len(gel.lanes) == 12 and _ops(project, n) == ["gel_lanes_resized"]


# ---------------------------------------------------------------------------
# Categories
# ---------------------------------------------------------------------------

def test_categories_dialog_rename_remove_reorder(qapp):
    page, project, _ = _page()
    gel = _with_gel(page, project, categories=("siRNA", "Treatment"))
    labbook.set_lane_value(project, gel.id, 2, "siRNA", "siKD1", timestamp_utc=T0)
    labbook.set_lane_value(project, gel.id, 4, "siRNA", "siKD2", timestamp_utc=T0)
    dialog = CategoriesDialog(gel, ["Dose", "siRNA"])
    assert dialog.rename(0, "Knock-down")
    assert not dialog.rename(1, "knock-down")            # taken
    assert dialog.add_category("Dose") and not dialog.add_category("Dose")
    dialog.move(2, -1)
    assert dialog.categories() == ["Knock-down", "Dose", "Treatment"]
    with patch.object(dialog, "confirm_remove", return_value=False) as ask:
        assert not dialog.remove(0)
    assert ask.call_args.args == ("Knock-down", [2, 4])  # the lanes holding a value
    with patch.object(dialog, "confirm_remove") as ask:
        assert dialog.remove(2)                          # Treatment: no value, no question
    ask.assert_not_called()
    assert dialog.result_value() == (["Knock-down", "Dose"], {"siRNA": "Knock-down"})


def test_categories_applied_in_one_entry(qapp):
    page, project, host = _page()
    gel = _with_gel(page, project, categories=("siRNA",))
    labbook.set_lane_value(project, gel.id, 2, "siRNA", "siKD1", timestamp_utc=T0)
    n = len(project.operation_log)
    with patch.object(page, "run_categories_dialog",
                      return_value=(["Knock-down", "Dose"], {"siRNA": "Knock-down"})):
        page.categories_btn.click()
    assert _ops(project, n) == ["gel_categories_changed"]
    assert gel.categories == ["Knock-down", "Dose"] and gel.lanes[1].values == ["siKD1", ""]
    assert {"Knock-down", "Dose"} <= set(host.suggestions)
    assert page.categories_label.text() == "Categories: Knock-down, Dose"


# ---------------------------------------------------------------------------
# Lane editor
# ---------------------------------------------------------------------------

def test_lane_fields_one_entry_each_and_the_sample_hint(qapp):
    page, project, host = _page()
    gel = _with_gel(page, project)
    page.mockup.select(3)
    editor = page.lane_editor
    assert editor.sample_hint.text() == SAMPLE_HINT == (
        "Printed on original-data pages and exports. For patient samples, use codes.")
    n = len(project.operation_log)
    _commit_text(editor.sample, "HeLa #3")
    editor.sample.lineEdit().editingFinished.emit()       # unchanged: nothing more
    combo = editor.category_widgets["siRNA"]
    combo.setCurrentText("siNEW")
    combo.committed.emit("siNEW")
    _commit_text(editor.note, "omitted")
    editor.ladder.setChecked(True)
    assert _ops(project, n) == ["gel_lane_changed"] * 4
    lane = gel.lanes[2]
    assert (lane.sample, lane.values, lane.note, lane.ladder) == (
        "HeLa #3", ["siNEW"], "omitted", True)
    assert "siNEW" in host.suggestions                    # as the Legend tab adds
    labels = [editor.marker_set.itemText(i) for i in range(editor.marker_set.count())]
    assert labels == ["(none)", "PageRuler Plus", "Precision Plus"]
    assert page.mockup._lanes[2]["label"] == "HeLa #3"


@pytest.mark.parametrize("bad", ["-1", "abc", "1..2"])
def test_invalid_amount_kept_red_never_committed(qapp, bad):
    page, project, _ = _page()
    gel = _with_gel(page, project)
    page.mockup.select(1)
    editor = page.lane_editor
    n = len(project.operation_log)
    _commit_text(editor.volume_ul, bad)
    assert len(project.operation_log) == n and gel.lanes[0].volume_ul is None
    assert editor.volume_ul.text() == bad and "#dc2626" in editor.volume_ul.styleSheet()
    _commit_text(editor.volume_ul, "15")
    assert gel.lanes[0].volume_ul == 15.0 and editor.volume_ul.styleSheet() == ""
    assert _ops(project, n) == ["gel_lane_changed"]


def test_fill_down_over_a_shift_selected_run_is_one_entry(qapp):
    page, project, _ = _page()
    gel = _with_gel(page, project)
    labbook.set_lane_value(project, gel.id, 2, "siRNA", "siKD1", timestamp_utc=T0)
    page.reload()
    page.mockup.select(2)
    page.mockup.select(5, extend=True)
    assert page.mockup.selected_lanes() == [2, 3, 4, 5]
    assert page.fill_btn.isEnabled()
    assert "first of 4 selected lanes" in page.lane_editor.title.text()
    n = len(project.operation_log)
    action = next(a for a in page.fill_menu.actions() if a.text() == "siRNA")
    action.trigger()
    assert _ops(project, n) == ["gel_lane_changed"]
    assert [lane.values[0] for lane in gel.lanes[1:5]] == ["siKD1"] * 4


def test_keyboard_moves_and_extends(qapp):
    page, project, _ = _page()
    _with_gel(page, project)
    page.mockup.select(3)
    QTest.keyClick(page.mockup, Qt.Key_Right)
    QTest.keyClick(page.mockup, Qt.Key_Right, Qt.ShiftModifier)
    assert page.mockup.current_lane() == 5 and page.mockup.selected_lanes() == [4, 5]


# ---------------------------------------------------------------------------
# Mock-up drag
# ---------------------------------------------------------------------------

def test_dragging_a_bracket_end_is_one_link_change_at_release(qapp):
    page, project, _ = _page()
    gel = _with_gel(page, project)
    labbook.set_gel_link(project, "b1", None, gel.id, 2, 9, timestamp_utc=T0)
    page.reload()
    mockup = page.mockup
    mockup.resize(600, mockup.height())
    lay = mockup.layout_data()
    b = lay.brackets[0]
    assert b.label == "GAPDH"
    n = len(project.operation_log)
    start = QPoint(int(b.x1) - 1, int(b.y))
    QTest.mousePress(mockup, Qt.LeftButton, Qt.NoModifier, start)
    for lane in (8, 7, 6):
        well = lay.wells[lane - 1]
        QTest.mouseMove(mockup, QPoint(int(well.x + well.w / 2), int(b.y)))
    assert len(project.operation_log) == n                  # nothing while dragging
    QTest.mouseRelease(mockup, Qt.LeftButton, Qt.NoModifier,
                       QPoint(int(lay.wells[5].x + 5), int(b.y)))
    assert _ops(project, n) == ["gel_link_changed"]
    link = labbook.find_gel_link(project.lab_book, "b1", None)
    assert (link.first_lane, link.last_lane) == (2, 6)


def test_read_only_page(qapp):
    page, project, host = _page()
    gel = _with_gel(page, project)
    page.set_read_only(True)
    n = len(project.operation_log)
    assert not page.new_btn.isEnabled() and not page.rename_btn.isEnabled()
    assert not page.remove_btn.isEnabled() and not page.lanes_spin.isEnabled()
    assert not page.categories_btn.isEnabled() and not page.preset_combo.isEnabled()
    assert not page.lane_editor.sample.isEnabled() and not page.mockup._editable
    page._new_gel()
    page.lane_editor.sample.setCurrentText("x")
    page.lane_editor._emit_field("sample")
    page.mockup.range_changed.emit(("b1", None), 1, 2)
    page.fill_down(field="sample")
    assert len(project.operation_log) == n and host.saves == 0 and len(project.lab_book.gels) == 1
    assert gel.lanes[0].sample == ""
    assert page.gel_combo.isEnabled()                     # browsing still works


def test_failed_save_rolls_back_a_plan_edit(qapp):
    page, project, host = _page()
    gel = _with_gel(page, project)
    before = project.lab_book.model_dump(mode="json")
    n = len(project.operation_log)
    host.saved = False
    page.mockup.select(2)
    _commit_text(page.lane_editor.sample, "Not saved")
    assert project.lab_book.model_dump(mode="json") == before
    assert len(project.operation_log) == n
    assert page.lane_editor.sample.currentText() == "Not saved"
    assert page.lane_editor.is_unsaved("sample")
    assert page.mockup._lanes[1]["label"] == ""
    assert page.gel().lanes[1].sample == ""             # the rolled-back plan
    assert page.gel().id == gel.id


# ---------------------------------------------------------------------------
# Blots & channels: the gel box
# ---------------------------------------------------------------------------

def _tab(tmp_path, project=None, **host_kw):
    ws = Workspace(root=tmp_path / "ws")
    ws.ensure()
    project = project or _project()
    host = Host(ws, **host_kw)
    tab = LabBookTab()
    tab.bind(project, host)
    return tab, project, host


def _pick_gel(box, text):
    i = box.gel_combo.findText(text)
    box.gel_combo.setCurrentIndex(i)
    box.gel_combo.activated.emit(i)


def test_link_default_range_amount_summary_and_kept_amount(qapp, tmp_path):
    project = _project(8)
    gel = labbook.add_gel(project, timestamp_utc=T0, n_lanes=10)
    for n in range(1, 11):
        labbook.set_lane_field(project, gel.id, n, "protein_ug", "20", timestamp_utc=T0)
    labbook.set_probe_field(project, "b1", None, "amount_loaded", "30 µg", timestamp_utc=T0)
    tab, _, _ = _tab(tmp_path, project)
    tab.probe_list.setCurrentRow(0)                        # ECL b1
    form = tab.probe_form
    assert form.amount_field_shown()
    n = len(project.operation_log)
    _pick_gel(tab.gel_box, "Gel 1")
    assert _ops(project, n) == ["gel_link_changed"]
    link = labbook.find_gel_link(project.lab_book, "b1", None)
    assert (link.first_lane, link.last_lane) == (1, 8)     # §7.3: 1..min(N, lanes)
    assert not form.amount_field_shown()
    assert form.amount_summary.text() == "20 µg, lanes 1–8"
    assert tab.gel_box.warning.isHidden()                  # 8 lanes = the legend's 8
    tab.gel_box.last_spin.setValue(7)
    tab.gel_box.last_spin.editingFinished.emit()
    assert tab.gel_box.warning.text() == "The figure shows 8 lanes, the range covers 7."
    _pick_gel(tab.gel_box, "(no gel)")
    assert form.amount_field_shown()
    assert labbook.find_probe(project.lab_book, "b1", None).amount_loaded == "30 µg"
    assert form._widgets["amount_loaded"].text() == "30 µg"


def test_channel_inherits_and_can_have_its_own(qapp, tmp_path):
    project = _project()
    labbook.add_gel(project, timestamp_utc=T0, n_lanes=10)
    tab, _, _ = _tab(tmp_path, project)
    tab.probe_list.setCurrentRow(1)                        # n1 ch0
    box = tab.gel_box
    assert box.scope_combo.isVisibleTo(box)
    assert box.scope_combo.currentData() == "blot"         # whole blot by default
    _pick_gel(box, "Gel 1")
    assert project.operation_log[-1].field == "lab_book.gel_links[n1]"
    tab.probe_list.setCurrentRow(2)                        # n1 ch1: inherited
    assert box.link()[1]
    assert box.inherited_label.text() == (
        "Inherited from the blot: Gel 1, lanes 1–8 (changes here apply to all its channels)")
    assert box.first_spin.isEnabled()
    n = len(project.operation_log)
    box.own_btn.click()
    assert _ops(project, n) == ["gel_link_changed"]
    assert project.operation_log[-1].field == "lab_book.gel_links[n1/ch1]"
    assert not tab.gel_box.link()[1]
    box.first_spin.setValue(3)
    box.first_spin.editingFinished.emit()
    assert labbook.find_gel_link(project.lab_book, "n1", 1).first_lane == 3
    assert labbook.find_gel_link(project.lab_book, "n1", None).first_lane == 1


def test_inverted_range_not_committed(qapp, tmp_path):
    project = _project()
    labbook.add_gel(project, timestamp_utc=T0, n_lanes=10)
    tab, _, _ = _tab(tmp_path, project)
    tab.probe_list.setCurrentRow(0)
    _pick_gel(tab.gel_box, "Gel 1")
    n = len(project.operation_log)
    tab.gel_box.first_spin.setValue(9)
    tab.gel_box.last_spin.setValue(3)
    tab.gel_box.last_spin.editingFinished.emit()
    assert len(project.operation_log) == n
    assert "first lane is after the last" in tab.gel_box.range_error.text()


def test_failed_save_rolls_back_a_link_change(qapp, tmp_path):
    project = _project()
    labbook.add_gel(project, timestamp_utc=T0, n_lanes=10)
    tab, _, host = _tab(tmp_path, project, saved=False)
    before = project.lab_book.model_dump(mode="json")
    n = len(project.operation_log)
    tab.probe_list.setCurrentRow(0)
    _pick_gel(tab.gel_box, "Gel 1")
    assert project.lab_book.model_dump(mode="json") == before
    assert len(project.operation_log) == n and host.saves == 1
    assert tab.gel_box.link() == (None, False)
    assert "#d97706" in tab.gel_box.gel_combo.styleSheet()
    assert tab.probe_form.amount_field_shown()


def test_read_only_gel_box(qapp, tmp_path):
    project = _project()
    labbook.add_gel(project, timestamp_utc=T0)
    tab, _, _ = _tab(tmp_path, project)
    tab.set_read_only(True)
    tab.probe_list.setCurrentRow(0)
    assert not tab.gel_box.gel_combo.isEnabled()
    assert not tab.gels_page.new_btn.isEnabled()


def test_duplicate_gel_links_conflict_row(qapp, tmp_path):
    project = _project()
    gel = labbook.add_gel(project, timestamp_utc=T0, n_lanes=10)
    project.lab_book.gel_links += [
        GelLink(blot_id="b1", gel_id=gel.id, first_lane=1, last_lane=8),
        GelLink(blot_id="b1", gel_id=gel.id, first_lane=2, last_lane=9)]
    assert labbook.problems(project) == [
        "2 gel links for blot b1: edits to it are refused until all but one are removed."]
    tab, _, _host = _tab(tmp_path, project)
    assert tab.probe_list.item(0).text() == "GAPDH — conflict: 2 gel links"
    tab.probe_list.setCurrentRow(0)
    box = tab.gel_box
    assert not box.gel_combo.isEnabled() and not box.last_spin.isEnabled()
    assert "record 1: Gel 1, lanes 1–8" in box.conflict_label.text()
    assert "record 2: Gel 1, lanes 2–9" in box.conflict_label.text()
    assert not tab.probe_form._widgets["primary_dilution"].isReadOnly()   # probes unaffected
    with patch.object(tab, "pick_record_to_remove", return_value=0) as pick:
        box.resolve_btn.click()
    assert pick.call_args.args[1] == ["record 1: Gel 1, lanes 1–8", "record 2: Gel 1, lanes 2–9"]
    entry = project.operation_log[-1]
    assert (entry.operation, entry.new_value) == ("gel_link_changed", None)
    assert labbook.find_gel_link(project.lab_book, "b1", None).first_lane == 2
    assert tab.probe_list.item(0).text() == "GAPDH"
    assert box.gel_combo.isEnabled()


def test_marker_set_warning_in_the_box(qapp, tmp_path):
    from pysternblot.models import MarkerSet
    project = _project()
    project.marker_sets = [MarkerSet(id="ms1", name="PageRuler Plus", bands=[]),
                           MarkerSet(id="ms2", name="Precision Plus", bands=[])]
    gel = labbook.add_gel(project, timestamp_utc=T0)
    labbook.set_gel_link(project, "b1", None, gel.id, timestamp_utc=T0)
    labbook.set_lane_field(project, gel.id, 1, "ladder", True, timestamp_utc=T0)
    labbook.set_lane_field(project, gel.id, 1, "marker_set_id", "ms2", timestamp_utc=T0)
    tab, _, _ = _tab(tmp_path, project)
    tab.probe_list.setCurrentRow(0)
    assert "Lane 1 is Precision Plus, but blot b1's ladder uses PageRuler Plus." in \
        tab.gel_box.warning.text()
    assert "Precision Plus" in tab.gels_page.warnings.text()
    assert project.panel.blots[0].ladder.marker_set_id == "ms1"


def test_gels_page_change_refreshes_other_pages(qapp, tmp_path):
    tab, project, _ = _tab(tmp_path)
    tab.gels_page.new_btn.click()
    tab.probe_list.setCurrentRow(0)
    assert tab.gel_box.gel_combo.findText("Gel 1") >= 0
    labels = [tab.notes_page.link_combo.itemText(i)
              for i in range(tab.notes_page.link_combo.count())]
    assert "Gel: Gel 1" in labels
    # A note linked to a real gel.
    notes = tab.notes_page
    notes.text_edit.setPlainText("Transfer bubbles in lanes 4-5.")
    notes.link_combo.setCurrentIndex(notes.link_combo.findText("Gel: Gel 1"))
    notes.add_btn.click()
    entry = project.lab_book.entries[0]
    gel = project.lab_book.gels[0]
    assert [link.model_dump(exclude_none=True) for link in entry.links] == [
        {"kind": "gel", "gel_id": gel.id}]
    assert "Gel: Gel 1" in notes.notes_list.item(0).text()
    assert labbook.gel_users(project, gel.id) == ["note " + entry.entry_id]


def test_window_renumbering_remaps_gel_links(qapp, tmp_path):
    from pysternblot.ui.main_window import MainWindow
    ws = Workspace(root=tmp_path / "ws")
    ws.ensure()
    blot = _blot("n1", nir=True)
    blot.channels = [BlotChannel(asset_sha256=c * 64, channel_index=i)
                     for c, i in (("b", 1), ("c", 1), ("d", 3))]
    project = make_project([blot])
    gel = labbook.add_gel(project, timestamp_utc=T0)
    labbook.set_gel_link(project, "n1", 3, gel.id, 2, 9, timestamp_utc=T0)
    path = ws.save_project(project)
    win = MainWindow(ws)
    project = ws.load_project(str(path))
    with patch.object(win, "_ask_renumber_channels", return_value=True):
        assert win._handle_duplicate_nir_channels(project)
    assert [e.operation for e in project.operation_log][-2:] == [
        "nir_channels_renumbered", "lab_book_links_remapped"]
    assert labbook.find_gel_link(project.lab_book, "n1", 2).first_lane == 2
    assert labbook.find_gel_links(project.lab_book, "n1", 3) == []


def test_channel_own_link_and_back_to_the_blots(qapp, tmp_path):
    """Blot link 2-9; ch 700 gets its own 3-8; ch 800 still inherits 2-9 and
    the blot's link is unchanged; "Use the blot's link" restores inheritance."""
    project = _project()
    blot = project.panel.blots[1]
    blot.channels[0].wavelength_nm, blot.channels[1].wavelength_nm = 700, 800
    gel = labbook.add_gel(project, timestamp_utc=T0, n_lanes=10)
    labbook.set_gel_link(project, "n1", None, gel.id, 2, 9, timestamp_utc=T0)
    tab, _, _ = _tab(tmp_path, project)
    box = tab.gel_box
    tab.probe_list.setCurrentRow(1)                        # ch0, 700 nm
    assert tab.probe_list.currentItem().text().endswith("(700 nm)")
    assert box.link()[1] and box.own_btn.isVisibleTo(box)
    assert not box.blot_btn.isVisibleTo(box)
    n = len(project.operation_log)
    box.own_btn.click()
    entry = project.operation_log[-1]
    assert _ops(project, n) == ["gel_link_changed"]
    assert entry.field == "lab_book.gel_links[n1/ch0]" and entry.old_value is None
    assert entry.new_value == {"blot_id": "n1", "channel_index": 0, "gel_id": gel.id,
                               "first_lane": 2, "last_lane": 9}
    assert not box.link()[1] and box.blot_btn.isVisibleTo(box)
    box.first_spin.setValue(3)
    box.first_spin.editingFinished.emit()
    box.last_spin.setValue(8)
    box.last_spin.editingFinished.emit()
    own = labbook.find_gel_link(project.lab_book, "n1", 0)
    assert (own.first_lane, own.last_lane) == (3, 8)
    blot_link = labbook.find_gel_link(project.lab_book, "n1", None)
    assert (blot_link.first_lane, blot_link.last_lane) == (2, 9)        # unchanged
    link, inherited = labbook.effective_gel_link(project, "n1", 1)       # ch1, 800 nm
    assert inherited and (link.first_lane, link.last_lane) == (2, 9)
    tab.probe_list.setCurrentRow(2)
    assert box.link()[1] and box.inherited_label.text().startswith(
        "Inherited from the blot: Gel 1, lanes 2–9")
    # Back to the blot's link.
    tab.probe_list.setCurrentRow(1)
    n = len(project.operation_log)
    box.blot_btn.click()
    entry = project.operation_log[-1]
    assert _ops(project, n) == ["gel_link_changed"]
    assert entry.field == "lab_book.gel_links[n1/ch0]" and entry.new_value is None
    assert entry.old_value["first_lane"] == 3
    link, inherited = labbook.effective_gel_link(project, "n1", 0)
    assert inherited and (link.first_lane, link.last_lane) == (2, 9)
    assert box.link()[1] and not box.blot_btn.isVisibleTo(box)
    assert labbook.find_gel_link(project.lab_book, "n1", None).last_lane == 9


# ---------------------------------------------------------------------------
# Ampersands, legend categories, the Sample list, the no-categories hint
# ---------------------------------------------------------------------------

def _shown(text: str) -> str:
    """What Qt shows for a mnemonic text: && is a literal &, a single &
    marks the shortcut letter and is not shown."""
    return text.replace("&&", "\0").replace("&", "").replace("\0", "&")


def test_ampersands_are_shown(qapp, tmp_path):
    project = _project()
    project.panel.legend = LegendSettings(upper_rows=[LegendRow(left="Ladder & marker set")])
    tab, _, _ = _tab(tmp_path, project)
    shown = [_shown(tab.pages.tabText(i)) for i in range(tab.pages.count())]
    assert shown == ["Gels", "Blots & channels", "Antibodies & methods", "Notes"]
    page = tab.gels_page
    page.new_btn.click()
    assert page.gel().categories == ["Ladder & marker set"]
    page.mockup.select(1)
    label = page.lane_editor.categories_form.labelForField(
        page.lane_editor.category_widgets["Ladder & marker set"])
    assert _shown(label.text()) == "Ladder & marker set"
    actions = [_shown(a.text()) for a in page.fill_menu.actions()]
    assert "Ladder & marker set" in actions
    assert page.categories_label.text() == "Categories: Ladder & marker set"   # plain label


def test_new_gel_takes_the_legend_rows_and_the_hint_goes(qapp):
    project = _project()
    project.panel.legend = LegendSettings(
        upper_rows=[LegendRow(left="Treatment")],
        lower_rows=[LegendRow(left=" siRNA "), LegendRow(left="treatment")])
    page, project, _ = _page(project)
    page.new_btn.click()
    entry = project.operation_log[-1]
    assert entry.operation == "gel_plan_added"
    assert entry.new_value["categories"] == ["Treatment", "siRNA"]
    assert page.categories_label.text() == "Categories: Treatment, siRNA"
    assert list(page.lane_editor.category_widgets) == ["Treatment", "siRNA"]
    assert not page.categories_hint.isVisibleTo(page)


def test_no_categories_hint(qapp):
    project = _project()
    project.panel.legend = LegendSettings()
    page, project, _ = _page(project)
    assert not page.categories_hint.isVisibleTo(page)          # no gel yet
    page.new_btn.click()
    assert page.gel().categories == []
    assert page.categories_hint.isVisibleTo(page)
    assert page.categories_hint.text() == NO_CATEGORIES_HINT == (
        "No categories yet. Add rows in the Legend tab, or use Edit categories…")
    layout = page.layout()
    assert layout.indexOf(page.categories_hint) < layout.indexOf(page.lane_editor)
    with patch.object(page, "run_categories_dialog", return_value=(["siRNA"], {})):
        page.categories_btn.click()
    assert page.gel().categories == ["siRNA"]
    assert not page.categories_hint.isVisibleTo(page)


def test_sample_is_picked_from_the_legend_menu_list(qapp):
    page, project, host = _page()
    gel = _with_gel(page, project)
    page.mockup.select(2)
    sample = page.lane_editor.sample
    assert sample.isEditable()
    assert [sample.itemText(i) for i in range(sample.count())] == ["siCtrl", "siKD1", "siRNA"]
    n = len(project.operation_log)
    sample.setCurrentIndex(1)
    sample.activated.emit(1)                                   # picked from the list
    sample.lineEdit().editingFinished.emit()                   # then the edit ends
    assert _ops(project, n) == ["gel_lane_changed"]            # one entry
    assert gel.lanes[1].sample == "siKD1"
    _commit_text(sample, "HeLa new")                           # a new value
    assert gel.lanes[1].sample == "HeLa new"
    assert host.suggestions[-1] == "HeLa new"                  # added, as the Legend tab does
    page.mockup.select(3)
    assert "HeLa new" in [page.lane_editor.sample.itemText(i)
                          for i in range(page.lane_editor.sample.count())]
    page.mockup.select(2)
    _commit_text(page.lane_editor.sample, "")                  # cleared: committed too
    assert gel.lanes[1].sample == ""
    assert _ops(project, n) == ["gel_lane_changed"] * 3
