# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only

"""Plan <-> legend in the UI: the gel box's check, Show differences and the
two previewed fills (cancel, one entry, read-only, failed save), and, in the
main window, the Legend tab reloaded without logging the fill again, its
plan warning strip, and a failed save rolling back the legend, the Legend
tab and the figure."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from _canvas_fixtures import qapp_instance, rich_window
from test_lab_book import T0, _blot, make_project
from test_lab_book_gels_page import Host
from test_lab_book_gels_page import _tab as _gels_tab

from pysternblot import labbook
from pysternblot.models import LegendRow, LegendSettings
from pysternblot.ui.lab_book_fill import AMBER, FillDialog


@pytest.fixture(scope="session")
def qapp():
    return qapp_instance()


class LegendHost(Host):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.replaced = 0
        self.flushed = 0

    def lab_book_legend_replaced(self):
        self.replaced += 1

    def lab_book_flush_pending(self):
        self.flushed += 1


def _project(cells=("siCtrl", "siKD", "", "")):
    project = make_project([_blot("b1"), _blot("n1", nir=True)])
    project.panel.legend = LegendSettings(lower_rows=[LegendRow(left="siRNA", cells=list(cells))])
    gel = labbook.add_gel(project, timestamp_utc=T0, n_lanes=6)
    for lane, value in enumerate(["L", "siCtrl", "siKD", "siKD", "siCtrl"], start=1):
        labbook.set_lane_value(project, gel.id, lane, "siRNA", value, timestamp_utc=T0)
    labbook.set_gel_link(project, "b1", None, gel.id, 2, 5, timestamp_utc=T0)
    return project, gel


def _tab(tmp_path, project, **host_kw):
    tab, project, _ = _gels_tab(tmp_path, project)
    host = LegendHost(tab._host.workspace, **host_kw)
    tab.bind(project, host)
    tab.show_link_row("b1", None)
    return tab, host


def _ops(project, since):
    return [e.operation for e in project.operation_log[since:]]


# ---------------------------------------------------------------------------
# The gel box
# ---------------------------------------------------------------------------

def test_gel_box_check_and_show_differences(qapp, tmp_path):
    project, _gel = _project(cells=("siCtrl", "X", "siKD", "siCtrl"))
    tab, _ = _tab(tmp_path, project)
    box = tab.gel_box
    assert box.check().status == labbook.DIFFERS
    assert box.check_label.text() == ("Differs from the legend in lane 3 (siRNA).\n"
                                      "Rows compared: siRNA: lower row 1 “siRNA”.")
    assert box.diff_btn.isVisibleTo(box) and not box.diff_view.isVisibleTo(box)
    box.diff_btn.click()
    assert box.diff_view.isVisibleTo(box) and box.diff_btn.text() == "Hide differences"
    assert box.diff_view.text().splitlines() == [
        "Rows compared: siRNA: lower row 1 “siRNA”.",
        "Lane 3 (legend lane 2), siRNA: plan “siKD”, legend “X”"]
    assert box.fill_legend_btn.isEnabled() and box.fill_plan_btn.isEnabled()
    # A NIR channel inheriting its blot's link shows that link's check.
    labbook.set_gel_link(project, "n1", None, _gel.id, 2, 5, timestamp_utc=T0)
    tab.reload()
    tab.show_link_row("n1", 0)
    assert box.link()[1] and box.check_label.text().startswith(
        "Differs from the legend in lane 3 (siRNA).")


def test_gel_box_lane_count_states_the_mapping(qapp, tmp_path):
    project, _gel = _project(cells=("siCtrl", "siKD", "siKD"))       # N = 3, M = 4
    tab, _ = _tab(tmp_path, project)
    box = tab.gel_box
    assert box.check().status == labbook.LANE_COUNT
    assert box.check_label.text() == ("The figure shows 3 lanes, the range covers 4.\n"
                                      "Rows compared: siRNA: lower row 1 “siRNA”.")
    assert not box.diff_btn.isVisibleTo(box)                           # nothing differs
    project.panel.legend.lower_rows[0].cells = ["siCtrl", "x", "siKD"]
    tab.reload()
    box.diff_btn.setChecked(True)
    assert box.diff_view.text().splitlines() == [
        "Compared: the first 3 lanes (legend lane i ↔ gel lane first + i − 1).",
        "Rows compared: siRNA: lower row 1 “siRNA”.",
        "Lane 3 (legend lane 2), siRNA: plan “siKD”, legend “x”"]


def test_gel_box_names_the_rows_compared_and_stored_choices(qapp, tmp_path):
    """The check line and Show differences say which row each category is
    compared with, and "(stored choice)" for GelLink.legend_rows."""
    project, _gel = _project(cells=("siCtrl", "X", "siKD", "siCtrl"))
    project.panel.legend.upper_rows = [LegendRow(cells=["a", "b", "c", "d"])]
    link = project.lab_book.gel_links[0]
    link.legend_rows = {"Sample": {"zone": "upper", "index": 0}}
    tab, _ = _tab(tmp_path, project)
    box = tab.gel_box
    assert box.check_label.text().splitlines()[1] == (
        "Rows compared: siRNA: lower row 1 “siRNA”; "
        "Sample: upper row 1 (unlabelled) (stored choice).")
    box.diff_btn.setChecked(True)
    assert box.diff_view.text().splitlines()[0] == box.check_label.text().splitlines()[1]
    seen = {}

    def look(title, intro, preview, others, **kw):
        dialog = FillDialog(title, intro, preview, others)
        seen["Sample"] = dialog.targets["Sample"].currentText()
        seen["siRNA"] = dialog.targets["siRNA"].currentText()
    with patch.object(tab, "run_fill_dialog", side_effect=look):
        box.fill_legend_btn.click()
    assert seen == {"Sample": "Upper row 1 (unlabelled) (stored choice)",
                    "siRNA": "Lower row 1 “siRNA”, lane row"}


def test_gel_box_without_link_shows_no_check(qapp, tmp_path):
    project, _gel = _project()
    tab, _ = _tab(tmp_path, project)
    tab.show_link_row("n1", 1)
    labbook.set_gel_link(project, "b1", None, None, timestamp_utc=T0)
    tab.reload()
    box = tab.gel_box
    assert box.check() is None
    assert not box.check_label.isVisibleTo(box) and not box.fill_legend_btn.isVisibleTo(box)


# ---------------------------------------------------------------------------
# The dialog
# ---------------------------------------------------------------------------

def test_fill_dialog_write_to_lines_ticks_and_amber_notes(qapp):
    legend = LegendSettings(upper_rows=[LegendRow(cells=["1", "2", "3"])])
    _unused, gel = _project()
    preview = labbook.legend_fill_preview(legend, gel, 2, 5)
    dialog = FillDialog("Fill legend from loading plan", "intro", preview, ["blot b2 (Gel 1)"])
    assert list(dialog.boxes) == ["siRNA", "Sample"]
    # No label match: siRNA writes the lane row, ticked; Sample a new row, unticked.
    assert dialog.boxes["siRNA"].isChecked() and not dialog.boxes["Sample"].isChecked()
    combo = dialog.targets["siRNA"]
    assert [combo.itemText(i) for i in range(combo.count())] == [
        "Upper row 1 (unlabelled), lane row", "New row above the blots",
        "New row below the blots"]
    assert combo.currentText() == "Upper row 1 (unlabelled), lane row"
    assert dialog.lines["siRNA"].text() == "1 | 2 | 3 → siCtrl | siKD | siKD"
    dialog.set_target("siRNA", labbook.NEW_LOWER)                  # old -> new follows
    assert dialog.lines["siRNA"].text() == "(new row) → siCtrl | siKD | siKD"
    assert dialog.line_notes["siRNA"].text().startswith("A row below the blots")
    assert dialog.line_notes["siRNA"].styleSheet() == AMBER
    notes = [label.text() for label in dialog.notes]
    assert notes[0].startswith("The figure shows 3 lanes, the range covers 4")
    assert "Gel lane 5 are left as they are." in notes[0]
    assert notes[1] == ("After this fill, these rows would differ from their loading plan: "
                        "blot b2 (Gel 1).")
    assert all(label.styleSheet() == AMBER for label in dialog.notes)
    assert dialog.selected() == {"siRNA": labbook.NEW_LOWER}


def test_fill_dialog_refuses_two_categories_on_one_row(qapp):
    legend = LegendSettings(lower_rows=[LegendRow(left="siRNA", cells=["", "", "", ""])])
    _unused, gel = _project()
    preview = labbook.legend_fill_preview(legend, gel, 2, 5)
    dialog = FillDialog("Fill legend from loading plan", "intro", preview)
    dialog.boxes["Sample"].setChecked(True)
    dialog.set_target("Sample", ("lower", 0))                      # siRNA's row too
    with patch.object(dialog, "accept") as accept:
        dialog._on_ok()
    accept.assert_not_called()
    assert dialog.error.isVisibleTo(dialog)
    assert dialog.error.text().startswith("“siRNA” and “Sample” use the same row")
    dialog.set_target("Sample", labbook.NEW_UPPER)
    with patch.object(dialog, "accept") as accept:
        dialog._on_ok()
    accept.assert_called_once()
    assert dialog.selected() == {"siRNA": ("lower", 0), "Sample": labbook.NEW_UPPER}


def test_plan_fill_dialog_reads_from(qapp):
    legend = LegendSettings(upper_rows=[LegendRow(cells=["a", "b", "c", "d"])])
    _unused, gel = _project()
    preview = labbook.plan_fill_preview(gel, legend, 2, 5)
    dialog = FillDialog("Fill loading plan from legend", "intro", preview, reading=True)
    combo = dialog.targets["siRNA"]
    assert combo.currentText() == "Upper row 1 (unlabelled), lane row"
    assert dialog.lines["siRNA"].text() == "siCtrl | siKD | siKD | siCtrl → a | b | c | d"
    sample = dialog.targets["Sample"]                               # the lane row is taken
    assert sample.currentText() == "(choose a row)" and dialog.target("Sample") is None


# ---------------------------------------------------------------------------
# Fills from the tab
# ---------------------------------------------------------------------------

def test_cancel_changes_nothing(qapp, tmp_path):
    project, gel = _project()
    tab, host = _tab(tmp_path, project)
    legend = project.panel.legend.model_dump(mode="json")
    lanes = [lane.model_dump(mode="json") for lane in gel.lanes]
    n = len(project.operation_log)
    for btn in (tab.gel_box.fill_legend_btn, tab.gel_box.fill_plan_btn):
        with patch.object(tab, "run_fill_dialog", return_value=None) as run:
            btn.click()
        run.assert_called_once()
    assert len(project.operation_log) == n and host.saves == 0 and host.replaced == 0
    assert project.panel.legend.model_dump(mode="json") == legend
    assert [lane.model_dump(mode="json") for lane in gel.lanes] == lanes


def test_fill_legend_from_the_tab_one_entry(qapp, tmp_path):
    project, _gel = _project()
    tab, host = _tab(tmp_path, project)
    n = len(project.operation_log)
    with patch.object(tab, "run_fill_dialog", return_value=["siRNA"]) as run:
        tab.gel_box.fill_legend_btn.click()
    title, _intro, preview, others = run.call_args.args
    assert title == "Fill legend from loading plan" and others == []
    item = preview.items[0]
    assert item.option(item.target).new == ("siCtrl", "siKD", "siKD", "siCtrl")
    assert _ops(project, n) == ["legend_filled_from_loading_plan"]
    assert host.saves == 1 and host.replaced == 1 and host.flushed == 1
    assert project.panel.legend.lower_rows[0].cells == ["siCtrl", "siKD", "siKD", "siCtrl"]
    assert tab.gel_box.check_label.text() == ("Matches the legend.\n"
                                              "Rows compared: siRNA: lower row 1 “siRNA”.")


def test_fill_plan_from_the_tab_one_entry(qapp, tmp_path):
    project, gel = _project(cells=("a", "b", "c", "d"))
    tab, host = _tab(tmp_path, project)
    n = len(project.operation_log)
    with patch.object(tab, "run_fill_dialog", return_value=["siRNA"]) as run:
        tab.gel_box.fill_plan_btn.click()
    assert run.call_args.args[0] == "Fill loading plan from legend"
    assert _ops(project, n) == ["loading_plan_filled_from_legend"]
    assert host.saves == 1 and host.replaced == 0
    assert [lane.values[0] for lane in gel.lanes] == ["L", "a", "b", "c", "d", ""]
    assert tab.gels_page.mockup._lanes[1]["label"] == "a"            # the Gels page follows


def test_read_only_both_fills_refused_check_still_shown(qapp, tmp_path):
    project, _gel = _project(cells=("siCtrl", "X", "siKD", "siCtrl"))
    tab, host = _tab(tmp_path, project, may_edit=False)
    tab.set_read_only(True)
    box = tab.gel_box
    assert not box.fill_legend_btn.isEnabled() and not box.fill_plan_btn.isEnabled()
    assert box.check_label.isVisibleTo(box) and box.check().status == labbook.DIFFERS
    n = len(project.operation_log)
    legend = project.panel.legend.model_dump(mode="json")
    with patch.object(tab, "run_fill_dialog", return_value=["siRNA"]) as run:
        tab._fill(legend=True)
        tab._fill(legend=False)
    run.assert_not_called()
    assert len(project.operation_log) == n and host.saves == 0 and host.replaced == 0
    assert project.panel.legend.model_dump(mode="json") == legend


def test_failed_save_rolls_back_the_legend_fill(qapp, tmp_path):
    project, _gel = _project()
    tab, host = _tab(tmp_path, project, saved=False)
    legend = project.panel.legend.model_dump(mode="json")
    n = len(project.operation_log)
    with patch.object(tab, "run_fill_dialog", return_value=["siRNA"]):
        tab.gel_box.fill_legend_btn.click()
    assert host.saves == 1 and host.replaced == 1             # the Legend tab is reloaded
    assert project.panel.legend.model_dump(mode="json") == legend
    assert len(project.operation_log) == n


def test_failed_save_rolls_back_the_plan_fill(qapp, tmp_path):
    project, _gel = _project(cells=("a", "b", "c", "d"))
    tab, host = _tab(tmp_path, project, saved=False)
    lab_book = project.lab_book.model_dump(mode="json")
    n = len(project.operation_log)
    with patch.object(tab, "run_fill_dialog", return_value=["siRNA"]):
        tab.gel_box.fill_plan_btn.click()
    assert host.saves == 1
    assert project.lab_book.model_dump(mode="json") == lab_book
    assert len(project.operation_log) == n
    assert tab.gels_page.mockup._lanes[1]["label"] == "siCtrl"


# ---------------------------------------------------------------------------
# Main window
# ---------------------------------------------------------------------------

@pytest.fixture
def window(qapp, tmp_path):
    win, saved = rich_window(tmp_path)
    path = win.workspace.projects_dir / saved.project.id / "project.json"
    win.open_project_at(str(path))
    project = win.current_project
    # The rich legend: upper rows only; "Cond." is grouped over the lane
    # groups (1: lanes 1-2, 2: lanes 3-4) of the lane-reference row.
    gel = labbook.add_gel(project, timestamp_utc=T0, n_lanes=4)
    assert gel.categories == ["Cond."]
    for lane, value in enumerate(["Ctrl", "Ctrl", "Drug", "Drug"], start=1):
        labbook.set_lane_value(project, gel.id, lane, "Cond.", value, timestamp_utc=T0)
    # Sample is compared with the lane row (a-d), which no category names.
    for lane, sample in enumerate("abcd", start=1):
        labbook.set_lane_field(project, gel.id, lane, "sample", sample, timestamp_utc=T0)
    blot_id = project.panel.blots[0].id
    labbook.set_gel_link(project, blot_id, None, gel.id, 1, 4, timestamp_utc=T0)
    win.workspace.save_project(project)
    win._bind_lab_book()
    yield win, project, gel, blot_id, path
    win.close()


def _saved_legend(win, path):
    return win.workspace.load_project(str(path)).panel.legend.model_dump(mode="json")


def _legend_entries(project):
    return [e for e in project.operation_log if e.operation.startswith("legend_")]


def test_window_legend_fill_reloads_the_legend_tab_without_logging_again(window):
    win, project, _gel, blot_id, path = window
    tab = win.lab_book_tab
    tab.show_link_row(blot_id, None)
    assert tab.gel_box.check().status == labbook.MATCH        # grouped row read per lane
    with patch.object(tab, "run_fill_dialog", return_value=["Cond."]), \
         patch.object(win, "_refresh_final_only", wraps=win._refresh_final_only) as figure:
        tab.gel_box.fill_legend_btn.click()
    figure.assert_called()
    (entry,) = _legend_entries(project)
    assert entry.operation == "legend_filled_from_loading_plan"
    legend = project.panel.legend
    assert legend.upper_rows[0].cells == ["Ctrl", "Ctrl", "Drug", "Drug"]   # flattened
    assert legend.upper_rows[0].cell_groups == [0, 0, 0, 0]
    assert _saved_legend(win, path) == legend.model_dump(mode="json")
    legend_tab = win.legend_tab
    assert legend_tab._committed == legend.model_dump(mode="json")
    assert legend_tab._upper_row_widgets[0].row is legend.upper_rows[0]
    # A later commit of the Legend tab records nothing for the fill.
    legend_tab._commit_and_emit()
    assert _legend_entries(project) == [entry]


def test_window_failed_save_rolls_back_legend_tab_and_figure(window):
    win, project, _gel, blot_id, path = window
    tab = win.lab_book_tab
    tab.show_link_row(blot_id, None)
    n = len(project.operation_log)
    on_disk = _saved_legend(win, path)
    with patch.object(tab, "run_fill_dialog", return_value=["Cond."]), \
         patch.object(win, "_may_write", return_value=False), \
         patch.object(win, "_refresh_final_only", wraps=win._refresh_final_only) as figure:
        tab.gel_box.fill_legend_btn.click()
    figure.assert_called()
    legend = project.panel.legend
    assert legend.model_dump(mode="json") == on_disk == _saved_legend(win, path)
    assert len(project.operation_log) == n
    legend_tab = win.legend_tab
    assert legend_tab._committed == on_disk
    assert legend_tab._upper_row_widgets[0].row is legend.upper_rows[0]
    legend_tab._commit_and_emit()
    assert _legend_entries(project) == []


def test_window_pending_gesture_flushed_before_the_fill(window):
    win, project, _gel, blot_id, _path = window
    tab = win.lab_book_tab
    tab.show_link_row(blot_id, None)
    seen = []
    with patch.object(tab, "run_fill_dialog", return_value=["Cond."]), \
         patch.object(win, "_flush_gesture",
                      side_effect=lambda: seen.append(len(project.operation_log))):
        n = len(project.operation_log)
        tab.gel_box.fill_legend_btn.click()
    assert seen[0] == n                                        # before the fill's entry


def test_window_legend_strip_only_for_differs_and_lane_count(window):
    win, project, gel, blot_id, _path = window
    legend_tab = win.legend_tab
    assert not legend_tab.plan_warning.isVisibleTo(legend_tab)          # match
    labbook.set_lane_value(project, gel.id, 3, "Cond.", "Drug X", timestamp_utc=T0)
    win._refresh_legend_plan_warning()
    assert legend_tab.plan_warning.isVisibleTo(legend_tab)
    assert legend_tab.plan_warning.text() == "Differs from the loading plan of Gel 1 (lanes 1–4)."
    assert legend_tab.plan_warning_btn.text() == "Lab book ▸"
    win.lab_book_tab.show_link_row(project.panel.blots[-1].id, None)
    legend_tab.plan_warning_btn.click()
    assert win.tabs.currentWidget() is win.lab_book_tab
    assert win.lab_book_tab.pages.currentWidget() is win.lab_book_tab.probe_page
    row = win.lab_book_tab._current_probe_row()
    assert (row["blot_id"], row["channel_index"]) == (blot_id, None)
    # lane_count: shown; no_legend: hidden.
    labbook.set_lane_value(project, gel.id, 3, "Cond.", "Drug", timestamp_utc=T0)
    labbook.set_gel_link(project, blot_id, None, gel.id, 1, 3, timestamp_utc=T0)
    win._refresh_legend_plan_warning()
    assert legend_tab.plan_warning.isVisibleTo(legend_tab)
    project.panel.legend = LegendSettings()
    win._refresh_legend_plan_warning()
    assert not legend_tab.plan_warning.isVisibleTo(legend_tab)


def test_window_legend_edit_refreshes_the_strip(window):
    win, project, _gel, _blot_id, _path = window
    legend_tab = win.legend_tab
    project.panel.legend.upper_rows[0].cells = ["Ctrl", "Other"]
    legend_tab._commit_and_emit()                              # as a committed cell edit
    assert legend_tab.plan_warning.isVisibleTo(legend_tab)


def test_window_figure_tab_shows_no_plan_warning(window):
    win, project, gel, _blot_id, _path = window
    from PySide6.QtWidgets import QLabel
    labbook.set_lane_value(project, gel.id, 3, "Cond.", "Drug X", timestamp_utc=T0)
    win._refresh_legend_plan_warning()
    for i in range(win.tabs.count()):
        page = win.tabs.widget(i)
        if page in (win.legend_tab, win.lab_book_tab):
            continue
        texts = [label.text() for label in page.findChildren(QLabel)]
        assert not any("loading plan" in t for t in texts), win.tabs.tabText(i)


def test_ui_check_case_through_the_tab(qapp, tmp_path):
    """The UI-check bug: a plan without categories, an unlabelled upper-only
    legend. Sample now writes the lane row in place (no lower row) and the
    gel box then compares it."""
    from test_lab_book_legend import _test150
    project, _gel, _link = _test150()
    tab, host = _tab(tmp_path, project)
    tab.show_link_row("blot_01", None)
    box = tab.gel_box
    assert box.check().status == labbook.DIFFERS                  # empty row vs 0/10
    seen = {}

    def choose(title, intro, preview, others, **kw):
        dialog = FillDialog(title, intro, preview, others)
        seen["target"] = dialog.targets["Sample"].currentText()
        dialog.boxes["Sample"].setChecked(True)
        return dialog.selected()
    with patch.object(tab, "run_fill_dialog", side_effect=choose):
        box.fill_legend_btn.click()
    assert seen["target"] == "Upper row 2 (unlabelled), lane row"
    legend = project.panel.legend
    assert legend.lower_rows == []
    assert legend.upper_rows[1].cells == ["0", "10", "0", "10", "0", "10"]
    assert host.saves == 1 and host.replaced == 1
    assert box.check_label.text() == ("Matches the legend.\n"
                                      "Rows compared: Sample: upper row 2 (unlabelled).")


# ---------------------------------------------------------------------------
# UI check 2
# ---------------------------------------------------------------------------

def test_fill_dialogs_disable_ok_while_nothing_is_ticked(qapp):
    legend = LegendSettings(upper_rows=[LegendRow(cells=["1", "2", "3", "4"])])
    _unused, gel = _project()
    for preview, reading in ((labbook.legend_fill_preview(legend, gel, 2, 5), False),
                             (labbook.plan_fill_preview(gel, legend, 2, 5), True)):
        dialog = FillDialog("Fill", "intro", preview, reading=reading)
        assert dialog.boxes["siRNA"].isChecked() and dialog.ok_btn.isEnabled()
        for box in dialog.boxes.values():
            box.setChecked(False)
        assert not dialog.ok_btn.isEnabled()
        with patch.object(dialog, "accept") as accept:
            dialog._on_ok()                                   # no silent no-op
        accept.assert_not_called()
        dialog.boxes["siRNA"].setChecked(True)
        assert dialog.ok_btn.isEnabled()
    # Ticked but without a row ("(choose a row)") is still nothing.
    dialog.boxes["siRNA"].setChecked(False)
    dialog.boxes["Sample"].setChecked(True)
    assert dialog.target("Sample") is None and not dialog.ok_btn.isEnabled()


def test_test150_through_the_tab_sample_ticked_and_empty_wording(qapp, tmp_path):
    from test_lab_book_legend import _test150
    project, _gel, _link = _test150()
    tab, _host = _tab(tmp_path, project)
    tab.show_link_row("blot_01", None)
    box = tab.gel_box
    assert box.check_label.text().splitlines()[0] == (
        "Legend empty in lanes 3–8 (Sample): fill it from the loading plan?")
    seen = {}

    def look(title, intro, preview, others, **kw):
        dialog = FillDialog(title, intro, preview, others)
        seen["ticked"] = dialog.boxes["Sample"].isChecked()
        seen["ok"] = dialog.ok_btn.isEnabled()
        return dialog.selected()
    with patch.object(tab, "run_fill_dialog", side_effect=look):
        box.fill_legend_btn.click()
    assert seen == {"ticked": True, "ok": True}
    assert project.panel.legend.upper_rows[1].cells == ["0", "10", "0", "10", "0", "10"]
    assert box.check_label.text().startswith("Matches the legend.")


def test_blots_with_the_same_name_are_numbered(qapp):
    from pysternblot.ui.lab_book_tab import probe_rows
    project = make_project([_blot("b1"), _blot("b2"), _blot("b3"), _blot("n1", nir=True),
                            _blot("n2", nir=True)])
    project.panel.blots[2].protein_label.text = "Actin"
    project.panel.blots[4].protein_label.text = "Tubulin"
    assert [row["label"] for row in probe_rows(project)] == [
        "Blot 1 · GAPDH", "Blot 2 · GAPDH", "Actin", "GAPDH · ch0",    # one NIR GAPDH
        "GAPDH · ch1", "Tubulin · ch0", "Tubulin · ch1"]
    project.panel.blots[1].display_name = "GAPDH (long)"
    project.panel.blots[3].display_name = "GAPDH (NIR)"
    assert [row["label"] for row in probe_rows(project)][:4] == [
        "GAPDH", "GAPDH (long)", "Actin", "GAPDH (NIR) · ch0"]


def test_nir_blots_with_the_same_name_are_numbered(qapp):
    from pysternblot.ui.lab_book_tab import probe_rows
    project = make_project([_blot("n1", nir=True), _blot("b1"), _blot("n2", nir=True)])
    project.panel.blots[1].protein_label.text = "Actin"
    rows = [row["label"] for row in probe_rows(project)]
    assert rows[0] == "Blot 1 · GAPDH · ch0" and rows[2] == "Actin"
    project.panel.blots[1].protein_label.text = "GAPDH"           # an ECL GAPDH: not counted
    assert [row["label"] for row in probe_rows(project)][2] == "GAPDH"
    project.panel.blots[2].channels[1].channel_label = "800"
    assert [row["label"] for row in probe_rows(project)] == [
        "Blot 1 · GAPDH · ch0", "Blot 1 · GAPDH · ch1", "GAPDH",
        "Blot 3 · GAPDH · ch0", "Blot 3 · GAPDH · ch1 (800)"]
