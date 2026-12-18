# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only

"""Reordering legend rows (legend_order, Qt-free): one legend_rows_reordered
entry per move, none for a no-op; rows keep their content; stored lab-book
rows follow; the lane-row note; group links lost by a move."""

from __future__ import annotations

import pytest
from test_lab_book import T0, T1, _blot, make_project

from pysternblot import labbook, legend_order
from pysternblot.live_link import render_key
from pysternblot.logchain import verify_log_chain
from pysternblot.models import LegendRow, LegendRowRef, LegendSettings


def _row(left, cells, **kw) -> LegendRow:
    return LegendRow(left=left, cells=list(cells), **kw)


def _project(legend: LegendSettings):
    project = make_project([_blot("b1")])
    project.panel.legend = legend
    return project


def _reorder(project, zone, src, dst):
    return legend_order.reorder_legend_rows(project, zone, src, dst, timestamp_utc=T1)


def _grouped():
    """Title (no groups), "Cond." grouped over the lane groups, the lane row."""
    return LegendSettings(upper_rows=[
        _row("Title", ["T"]),
        _row("Cond.", ["Ctrl", "Drug"], cell_groups=[1, 2]),
        _row("", ["a", "b", "c", "d"], cell_groups=[1, 1, 2, 2])])


def test_moved_and_drop_index():
    assert legend_order.moved(4, 0, 2) == [1, 2, 0, 3]
    assert legend_order.moved(4, 3, 0) == [3, 0, 1, 2]
    assert legend_order.moved(3, 1, 1) == [0, 1, 2]
    # Gaps: 0..n, before row gap. Dropping row 1 into gap 1 or 2 keeps it.
    assert [legend_order.drop_index(1, gap) for gap in range(5)] == [0, 1, 1, 2, 3]


def test_one_entry_rows_keep_their_content():
    legend = LegendSettings(upper_rows=[
        _row("A", ["1"], font_size_pt=8.0, underline=True, right="r"),
        _row("B", ["2", "3"], cell_groups=[1, 1], parent_groups=[0, 0]),
        _row("", ["x", "y"])])
    project = _project(legend)
    rows = list(legend.upper_rows)
    dumps = [r.model_dump(mode="json") for r in rows]
    n = len(project.operation_log)
    result = _reorder(project, "upper", 0, 1)
    assert result.order == (1, 0, 2)
    assert [r for r in legend.upper_rows] == [rows[1], rows[0], rows[2]]
    assert legend.upper_rows[0] is rows[1] and legend.upper_rows[1] is rows[0]
    assert [r.model_dump(mode="json") for r in legend.upper_rows] == [dumps[1], dumps[0], dumps[2]]
    (entry,) = project.operation_log[n:]
    assert (entry.operation, entry.target_type, entry.field) == (
        "legend_rows_reordered", "project", "panel.legend.upper_rows")
    assert entry.old_value == {"order": [0, 1, 2], "left": ["A", "B", ""]}
    assert entry.new_value == {"order": [1, 0, 2], "left": ["B", "A", ""]}
    assert entry.note is None
    assert verify_log_chain(project).status == "ok"


def test_a_move_to_the_same_place_logs_nothing():
    project = _project(_grouped())
    before = project.panel.legend.model_dump(mode="json")
    n = len(project.operation_log)
    assert _reorder(project, "upper", 1, 1) is None
    assert len(project.operation_log) == n
    assert project.panel.legend.model_dump(mode="json") == before
    with pytest.raises(ValueError):
        _reorder(project, "upper", 0, 3)
    with pytest.raises(ValueError):
        _reorder(project, "side", 0, 1)


def test_lower_rows_move_among_lower_rows_only():
    legend = LegendSettings(upper_rows=[_row("T", ["t"])],
                            lower_rows=[_row("a", ["1"]), _row("b", ["2"]), _row("c", ["3"])])
    project = _project(legend)
    _reorder(project, "lower", 2, 0)
    assert [r.left for r in legend.lower_rows] == ["c", "a", "b"]
    assert [r.left for r in legend.upper_rows] == ["T"]
    assert project.operation_log[-1].field == "panel.legend.lower_rows"


def test_render_key_changes_after_a_move(tmp_path):
    project = _project(_grouped())
    key = render_key(project, tmp_path)
    _reorder(project, "upper", 0, 1)
    assert render_key(project, tmp_path) != key


# ---------------------------------------------------------------------------
# The lane row
# ---------------------------------------------------------------------------

def test_lane_note_only_when_the_lane_row_changes():
    project = _project(_grouped())
    assert _reorder(project, "upper", 0, 1).lane_note is None     # Title below Cond.
    result = _reorder(project, "upper", 2, 1)                       # the lane row moves up
    assert result.lane_note == "The figure's lanes now follow upper row 3 'Title'."
    mixed = _project(LegendSettings(upper_rows=[_row("T", ["t"])], lower_rows=[
        _row("siRNA", ["a", "b"]), _row("Dose", ["1", "2"]), _row("", ["x", "y"])]))
    assert _reorder(mixed, "lower", 1, 2).lane_note is None
    assert _reorder(mixed, "lower", 0, 1).lane_note == (
        "The figure's lanes now follow lower row 1 (unlabelled).")
    result = _reorder(mixed, "lower", 1, 0)
    assert result.lane_note == "The figure's lanes now follow lower row 1 'siRNA'."
    assert _reorder(mixed, "upper", 0, 0) is None


# ---------------------------------------------------------------------------
# Groups
# ---------------------------------------------------------------------------

def test_a_safe_move_keeps_the_group_links():
    project = _project(_grouped())
    links = set(legend_order.group_links(project.panel.legend))
    assert len(links) == 2                                   # Cond. groups 1 and 2 -> lanes
    result = _reorder(project, "upper", 0, 1)                # Title between Cond. and lanes
    assert result.group_warnings == () and result.notes == ()
    assert set(legend_order.group_links(project.panel.legend)) == links
    assert project.operation_log[-1].note is None


def test_a_label_row_moved_below_its_rows_is_allowed_with_a_warning():
    project = _project(_grouped())
    n = len(project.operation_log)
    result = _reorder(project, "upper", 1, 2)               # Cond. below the lane row
    assert [r.left for r in project.panel.legend.upper_rows] == ["Title", "", "Cond."]
    assert result.lane_note == "The figure's lanes now follow upper row 3 'Cond.'."
    assert result.group_warnings == (
        "Group 1 of upper row 3 'Cond.' no longer labels lanes 1–2 of upper row 2 (unlabelled).",
        "Group 2 of upper row 3 'Cond.' no longer labels lanes 3–4 of upper row 2 (unlabelled).")
    assert result.notes == (result.lane_note, *result.group_warnings)
    (entry,) = project.operation_log[n:]
    assert entry.note == " ".join(result.group_warnings)


def test_a_nested_parent_chain_reordered_is_allowed_with_a_warning():
    legend = LegendSettings(upper_rows=[
        _row("Top", ["All"], cell_groups=[1]),
        _row("Mid", ["Ctrl", "Drug"], cell_groups=[1, 2], parent_groups=[1, 1]),
        _row("", ["a", "b", "c", "d"], cell_groups=[1, 1, 2, 2])])
    project = _project(legend)
    kinds = sorted((link.row.left, link.kind) for link in
                   legend_order.group_links(legend).values())
    assert kinds == [("Mid", "lane"), ("Mid", "lane"), ("Top", "parent")]
    result = _reorder(project, "upper", 0, 1)                # Top below Mid
    assert result.lane_note is None
    assert result.group_warnings == (
        "Group 1 of upper row 2 'Top' no longer labels upper row 1 'Mid' (Parent # 1).",)
    assert project.operation_log[-1].note == result.group_warnings[0]


# ---------------------------------------------------------------------------
# Stored lab-book rows
# ---------------------------------------------------------------------------

def _linked():
    """Upper rows: Title, an unlabelled row the link stores for Sample, the
    lane row (labelled, so not a fallback)."""
    project = _project(LegendSettings())
    gel = labbook.add_gel(project, timestamp_utc=T0, n_lanes=4)        # no categories
    project.panel.legend = LegendSettings(upper_rows=[
        _row("Title", ["T"]), _row("", ["a", "x", "c", "d"]), _row("Lane", ["1", "2", "3", "4"])])
    for lane, sample in enumerate("abcd", start=1):
        labbook.set_lane_field(project, gel.id, lane, "sample", sample, timestamp_utc=T0)
    labbook.set_gel_link(project, "b1", None, gel.id, 1, 4, timestamp_utc=T0)
    link = labbook.find_gel_link(project.lab_book, "b1", None)
    link.legend_rows = {"Sample": LegendRowRef(zone="upper", index=1)}
    return project, link


def test_stored_rows_follow_their_rows_in_the_same_entry():
    project, link = _linked()
    check = labbook.check_plan_vs_legend(project, link)
    assert check.rows == (("Sample", "upper row 2 (unlabelled) (stored choice)"),)
    assert [(d.lane, d.legend) for d in check.differences] == [(2, "x")]
    n = len(project.operation_log)
    _reorder(project, "upper", 1, 0)
    assert link.legend_rows["Sample"].model_dump() == {"zone": "upper", "index": 0}
    (entry,) = project.operation_log[n:]
    assert entry.old_value["gel_link_rows"] == {"b1": {"Sample": {"zone": "upper", "index": 1}}}
    assert entry.new_value["gel_link_rows"] == {"b1": {"Sample": {"zone": "upper", "index": 0}}}
    after = labbook.check_plan_vs_legend(project, link)
    assert after.differences == check.differences                   # the same row compared
    assert after.rows == (("Sample", "upper row 1 (unlabelled) (stored choice)"),)
    # A move in the other zone, or one the stored row is not part of, keeps it.
    _reorder(project, "upper", 1, 2)                                   # Title <-> Lane
    assert link.legend_rows["Sample"].index == 0
    assert "gel_link_rows" in project.operation_log[-1].new_value      # still stored in the zone
    assert verify_log_chain(project).status == "ok"


def test_no_gel_link_rows_without_stored_rows():
    project, link = _linked()
    link.legend_rows = {}
    _reorder(project, "upper", 0, 1)
    assert "gel_link_rows" not in project.operation_log[-1].new_value


def test_snapshot_roll_back_restores_order_stored_rows_and_log():
    project, _link = _linked()
    order = [r.left for r in project.panel.legend.upper_rows]
    n = len(project.operation_log)
    snap = labbook.snapshot(project, legend=True)
    _reorder(project, "upper", 1, 0)
    labbook.roll_back(project, snap)
    assert [r.left for r in project.panel.legend.upper_rows] == order
    restored = labbook.find_gel_link(project.lab_book, "b1", None)
    assert restored.legend_rows["Sample"].index == 1
    assert len(project.operation_log) == n
