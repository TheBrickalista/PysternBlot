# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only

"""Plan <-> legend in labbook.py (Qt-free, spec 7.4): the check, both pure
fills and their previews, the lane mapping when the counts differ, one log
entry per fill, render_key, rollback of the legend, and the report."""

from __future__ import annotations

import pytest
from test_lab_book import T0, T1, _blot, make_project

from pysternblot import labbook
from pysternblot.live_link import render_key
from pysternblot.logchain import verify_log_chain
from pysternblot.models import GelLane, GelLink, GelPlan, LegendRow, LegendSettings


def _plan(categories, lanes, name="Gel 1") -> GelPlan:
    """lanes: [(sample, [values...])]."""
    return GelPlan(id="gel_1", name=name, categories=list(categories),
                   lanes=[GelLane(sample=s, values=list(v)) for s, v in lanes])


def _row(left, cells, **kw) -> LegendRow:
    return LegendRow(left=left, cells=list(cells), **kw)


def _lower(*rows) -> LegendSettings:
    return LegendSettings(lower_rows=list(rows))


PLAN4 = _plan(["siRNA"], [("A", ["siCtrl"]), ("B", ["siCtrl"]), ("C", ["siKD"]), ("D", ["siKD"])])


# ---------------------------------------------------------------------------
# Matching rows
# ---------------------------------------------------------------------------

def test_rows_matched_by_trimmed_case_insensitive_left_label_first_wins():
    legend = LegendSettings(upper_rows=[_row("  SIRNA ", ["x"])],
                            lower_rows=[_row("siRNA", ["y"]), _row("kDa", [])])
    assert labbook.find_legend_row(legend, "sirna") == ("upper", 0)
    assert labbook.find_legend_row(legend, " kda") == ("lower", 1)
    assert labbook.find_legend_row(legend, "Dose") is None
    assert labbook.find_legend_row(legend, "  ") is None


# ---------------------------------------------------------------------------
# Check
# ---------------------------------------------------------------------------

def test_check_match_and_other_rows_ignored():
    legend = LegendSettings(upper_rows=[_row("Treatment title", ["DMSO"])],
                            lower_rows=[_row(" siRNA", ["siCtrl", "siCtrl ", "siKD", "siKD"])])
    check = labbook.compare_plan_and_legend(PLAN4, legend, 1, 4)
    assert check.status == labbook.MATCH and check.differences == ()
    assert (check.n_legend, check.n_range) == (4, 4)


def test_check_differs_values_trimmed_case_sensitive():
    legend = _lower(_row("siRNA", ["siCtrl", "sictrl", "siKD", "siX"]))
    check = labbook.compare_plan_and_legend(PLAN4, legend, 1, 4)
    assert check.status == labbook.DIFFERS
    assert [d.as_dict() for d in check.differences] == [
        {"lane": 2, "legend_lane": 2, "category": "siRNA", "plan": "siCtrl", "legend": "sictrl"},
        {"lane": 4, "legend_lane": 4, "category": "siRNA", "plan": "siKD", "legend": "siX"}]
    assert labbook.check_summary(check) == "Differs from the legend in lanes 2, 4 (siRNA)."


def test_check_no_legend():
    assert labbook.compare_plan_and_legend(PLAN4, LegendSettings(), 1, 4).status == \
        labbook.NO_LEGEND
    no_cells = LegendSettings(upper_rows=[_row("Title", [])], lower_rows=[_row("siRNA", [])])
    assert labbook.compare_plan_and_legend(PLAN4, no_cells, 1, 4).status == labbook.NO_LEGEND


def test_check_category_without_row_does_not_differ():
    plan = _plan(["siRNA", "Dose"], [("", ["a", "1"]), ("", ["b", "2"])])
    check = labbook.compare_plan_and_legend(plan, _lower(_row("siRNA", ["a", "b"])), 1, 2)
    assert check.status == labbook.MATCH and check.unmatched == ("Dose",)


def test_check_sample_pseudo_category_only_with_a_sample_row():
    legend = _lower(_row("siRNA", ["siCtrl"] * 2 + ["siKD"] * 2))
    assert labbook.compare_plan_and_legend(PLAN4, legend, 1, 4).status == labbook.MATCH
    legend.lower_rows.append(_row("sample", ["A", "B", "C", "x"]))
    check = labbook.compare_plan_and_legend(PLAN4, legend, 1, 4)
    assert [(d.lane, d.category, d.plan, d.legend) for d in check.differences] == [
        (4, "Sample", "D", "x")]


def test_lane_count_mapping_range_shorter_than_legend():
    """M = 3 (gel lanes 2-4), N = 5: legend lanes 1-3 <-> gel lanes 2-4;
    legend lanes 4-5 are not compared (their values never count)."""
    plan = _plan(["siRNA"], [("", [v]) for v in ["L", "a", "b", "c", "z"]])
    legend = _lower(_row("siRNA", ["a", "B", "c", "NOT", "COMPARED"]))
    check = labbook.compare_plan_and_legend(plan, legend, 2, 4)
    assert check.status == labbook.LANE_COUNT
    assert [(d.lane, d.legend_lane, d.plan, d.legend) for d in check.differences] == [
        (3, 2, "b", "B")]
    assert labbook.lane_mapping(2, 4, 5) == [(1, 2), (2, 3), (3, 4)]
    assert labbook.check_summary(check) == (
        "The figure shows 5 lanes, the range covers 3. Differs from the legend in lane 3 (siRNA).")
    assert labbook.mapping_note(2, 4, 5) == (
        "The figure shows 5 lanes, the range covers 3: legend lanes 1–3 ↔ gel lanes 2–4. "
        "Legend lanes 4–5 are left as they are.")


def test_lane_count_mapping_range_longer_than_legend():
    """M = 6 (gel lanes 1-6), N = 4: legend lanes 1-4 <-> gel lanes 1-4;
    gel lanes 5-6 are not compared."""
    plan = _plan(["siRNA"], [("", [v]) for v in ["a", "b", "c", "d", "X", "Y"]])
    check = labbook.compare_plan_and_legend(plan, _lower(_row("siRNA", list("abcd"))), 1, 6)
    assert check.status == labbook.LANE_COUNT and check.differences == ()
    assert labbook.lane_mapping(1, 6, 4) == [(1, 1), (2, 2), (3, 3), (4, 4)]
    assert labbook.mapping_note(1, 6, 4) == (
        "The figure shows 4 lanes, the range covers 6: legend lanes 1–4 ↔ gel lanes 1–4. "
        "Gel lanes 5–6 are left as they are.")
    assert labbook.mapping_note(1, 4, 4) is None and labbook.mapping_note(1, 4, 0) is None


def test_group_label_row_read_one_level_deep():
    """An upper row grouped over the lane groups of the lane reference
    covers those lanes; one nested under another group row is not compared."""
    legend = LegendSettings(
        upper_rows=[_row("siRNA", ["siCtrl", "siKD"], cell_groups=[1, 2])],
        lower_rows=[_row("Lane", ["1", "2", "3", "4"], cell_groups=[1, 1, 2, 2])])
    assert labbook.legend_lane_values(legend, "upper", 0) == ["siCtrl", "siCtrl", "siKD", "siKD"]
    # siRNA matches the grouped row; Sample falls back to the lane row.
    plan = _plan(["siRNA"], [("1", ["siCtrl"]), ("2", ["siCtrl"]), ("3", ["siKD"]),
                             ("4", ["siKD"])])
    assert labbook.compare_plan_and_legend(plan, legend, 1, 4).status == labbook.MATCH
    nested = LegendSettings(
        upper_rows=[_row("siRNA", ["all"], cell_groups=[7]),
                    _row("Dose", ["x", "y"], cell_groups=[1, 2], parent_groups=[7, 7])],
        lower_rows=[_row("Lane", ["1", "2", "3", "4"], cell_groups=[1, 1, 2, 2])])
    assert labbook.legend_lane_values(nested, "upper", 0) is None
    check = labbook.compare_plan_and_legend(plan, nested, 1, 4)
    assert check.not_compared == ("siRNA",) and check.status == labbook.MATCH


def test_check_on_a_link_and_missing_gel():
    project = make_project([_blot("b1")])
    project.panel.legend = _lower(_row("siRNA", ["siCtrl", "siKD"]))
    gel = labbook.add_gel(project, timestamp_utc=T0, n_lanes=4)
    labbook.set_lane_value(project, gel.id, 1, "siRNA", "siCtrl", timestamp_utc=T0)
    labbook.set_lane_value(project, gel.id, 2, "siRNA", "siKD", timestamp_utc=T0)
    link = GelLink(blot_id="b1", gel_id=gel.id, first_lane=1, last_lane=2)
    assert labbook.check_plan_vs_legend(project, link).status == labbook.MATCH
    gone = GelLink(blot_id="b1", gel_id="gel_gone", first_lane=1, last_lane=2)
    assert labbook.check_plan_vs_legend(project, gone).status == labbook.MISSING_GEL


# ---------------------------------------------------------------------------
# Fill the legend from the plan (pure)
# ---------------------------------------------------------------------------

def _item(preview, key):
    return next(i for i in preview.items if i.key == key)


def test_fill_legend_matching_row_keeps_its_label_font_and_underline():
    legend = _lower(_row(" sirna ", ["x", "x", "x", "x"], right="R", font_size_pt=9.0,
                         underline=True, cell_groups=[1, 1, 0, 0]))
    before = legend.model_dump(mode="json")
    item = _item(labbook.legend_fill_preview(legend, PLAN4, 1, 4), "siRNA")
    assert (item.kind, item.checked, item.target) == ("category", True, ("lower", 0))
    option = item.option(item.target)
    assert option.old == ("x",) * 4 and option.new == ("siCtrl", "siCtrl", "siKD", "siKD")
    assert [o.target for o in item.options] == [("lower", 0), "new_upper", "new_lower"]
    out = labbook.fill_legend_from_plan(legend, PLAN4, 1, 4, ["siRNA"])
    row = out.lower_rows[0]
    assert row.cells == ["siCtrl", "siCtrl", "siKD", "siKD"]
    assert (row.left, row.right, row.font_size_pt, row.underline) == (" sirna ", "R", 9.0, True)
    assert row.cell_groups == [1, 1, 0, 0]                # same length: groups kept
    assert legend.model_dump(mode="json") == before       # pure


def test_fill_legend_no_label_match_writes_the_lane_reference_row():
    """The first category without a match gets the (unlabelled) lane-reference
    row; the next one a new row above the blots; Sample (unticked) the same."""
    legend = _lower(_row("", ["1", "2", "3", "4"]))
    plan = _plan(["siRNA", "Dose"], [("A", ["s1", "1"]), ("B", ["s2", "2"]),
                                     ("C", ["s3", "3"]), ("D", ["s4", "4"])])
    preview = labbook.legend_fill_preview(legend, plan, 1, 4)
    assert [(i.key, i.target, i.checked) for i in preview.items] == [
        ("siRNA", ("lower", 0), True), ("Dose", "new_upper", True),
        ("Sample", "new_upper", False)]
    out = labbook.fill_legend_from_plan(legend, plan, 1, 4, ["siRNA", "Dose"])
    assert [(r.left, r.cells) for r in out.lower_rows] == [("", ["s1", "s2", "s3", "s4"])]
    assert [(r.left, r.cells) for r in out.upper_rows] == [("Dose", ["1", "2", "3", "4"])]
    assert labbook.lane_reference_rows(out) == [out.lower_rows[0]]     # unchanged
    assert out.lower_rows[0].left == ""                                 # labels kept


def test_a_labelled_lane_row_is_not_a_fallback():
    """A lane-reference row with a left label is used only by its label (or
    a stored choice): with every category matched, Sample has no row; it is
    listed as unmatched, offered a new row, and the check still matches."""
    legend = LegendSettings(lower_rows=[_row("siRNA", ["siCtrl", "siCtrl", "siKD", "siKD"]),
                                        _row("Lane", ["1", "2", "3", "4"])])
    lane = _lower(_row("Lane", ["1", "2", "3", "4"]))
    assert labbook.lane_reference_row(lane) == ("lower", 0)
    assert labbook.assign_rows(PLAN4, lane).rows == {"siRNA": None, "Sample": None}
    assigned = labbook.assign_rows(PLAN4, legend)
    assert assigned.rows == {"siRNA": ("lower", 0), "Sample": None}
    check = labbook.compare_plan_and_legend(PLAN4, legend, 1, 4)
    assert check.status == labbook.MATCH and check.differences == ()
    assert check.unmatched == ("Sample",)
    assert check.rows == (("siRNA", "lower row 1 “siRNA”"),)
    assert labbook.check_summary(check) == "Matches the legend."
    item = _item(labbook.legend_fill_preview(legend, PLAN4, 1, 4), "Sample")
    assert (item.target, item.checked) == (labbook.NEW_UPPER, False)
    assert item.option(("lower", 1)).label == "Lower row 2 “Lane”"
    no_samples = _plan(["siRNA"], [("", ["siCtrl"]), ("", ["siCtrl"]),
                                    ("", ["siKD"]), ("", ["siKD"])])
    check = labbook.compare_plan_and_legend(no_samples, legend, 1, 4)
    assert check.status == labbook.MATCH and check.unmatched == ()   # no samples named


def test_rows_compared_are_described():
    """describe_row / compared_rows_text: the zone, the 1-based row, its
    label or "(unlabelled)", and "(stored choice)" for GelLink.legend_rows."""
    legend = LegendSettings(upper_rows=[_row("", ["A", "B", "C", "D"])],
                            lower_rows=[_row("siRNA", ["siCtrl", "siCtrl", "siKD", "siKD"])])
    assert labbook.describe_row(legend, ("upper", 0)) == "upper row 1 (unlabelled)"
    assert labbook.describe_row(legend, ("lower", 0), stored=True) == (
        "lower row 1 “siRNA” (stored choice)")
    check = labbook.compare_plan_and_legend(PLAN4, legend, 1, 4)
    assert check.rows == (("siRNA", "lower row 1 “siRNA”"),)   # lane row is labelled
    stored = {"Sample": {"zone": "upper", "index": 0}}
    check = labbook.compare_plan_and_legend(PLAN4, legend, 1, 4, stored)
    assert check.status == labbook.MATCH
    assert labbook.compared_rows_text(check) == (
        "Rows compared: siRNA: lower row 1 “siRNA”; "
        "Sample: upper row 1 (unlabelled) (stored choice).")
    preview = labbook.legend_fill_preview(legend, PLAN4, 1, 4, stored)
    sample = _item(preview, "Sample")
    assert [o.label for o in sample.options] == [
        "Upper row 1 (unlabelled) (stored choice)", "Lower row 1 “siRNA”, lane row",
        "New row above the blots", "New row below the blots"]
    assert _item(preview, "siRNA").option(("lower", 0)).label == (
        "Lower row 1 “siRNA”, lane row")                       # only the stored line says so
    plan_preview = labbook.plan_fill_preview(PLAN4, legend, 1, 4, stored)
    assert _item(plan_preview, "Sample").options[0].label == (
        "Upper row 1 (unlabelled) (stored choice)")
    assert labbook.compared_rows_text(labbook.compare_plan_and_legend(
        PLAN4, LegendSettings(), 1, 4)) == ""


def test_new_upper_row_goes_above_the_lane_row_in_an_upper_only_legend():
    legend = LegendSettings(upper_rows=[_row("Title", ["T"]), _row("", ["1", "2", "3", "4"])])
    ref = labbook.lane_reference_rows(legend)[0].model_dump()
    out = labbook.fill_legend_from_plan(
        legend, PLAN4, 1, 4, {"siRNA": labbook.NEW_UPPER, "Sample": labbook.NEW_UPPER})
    assert [r.left for r in out.upper_rows] == ["Title", "siRNA", "Sample", ""]
    assert out.upper_rows[1].cells == ["siCtrl", "siCtrl", "siKD", "siKD"]
    assert out.upper_rows[2].cells == ["A", "B", "C", "D"]
    assert labbook.lane_reference_rows(out)[0].model_dump() == ref      # still the lane row
    assert out.lower_rows == []


def test_new_upper_row_in_a_legend_with_lower_rows_keeps_the_lane_rows():
    legend = LegendSettings(upper_rows=[_row("Title", ["T"])],
                            lower_rows=[_row("Lane", ["1", "2", "3", "4"])])
    out = labbook.fill_legend_from_plan(legend, PLAN4, 1, 4, {"siRNA": labbook.NEW_UPPER})
    assert [r.left for r in out.upper_rows] == ["Title", "siRNA"]
    assert labbook.lane_reference_rows(out) == [out.lower_rows[0]]
    assert out.lower_rows[0].cells == ["1", "2", "3", "4"]


def test_new_lower_row_in_an_upper_only_legend_says_the_lanes_move():
    legend = LegendSettings(upper_rows=[_row("", ["1", "2", "3", "4"])])
    item = _item(labbook.legend_fill_preview(legend, PLAN4, 1, 4), "siRNA")
    option = item.option(labbook.NEW_LOWER)
    assert option.notes == (("A row below the blots: the figure's lanes would then follow "
                             "the lower rows, not the last upper row."),)
    assert item.target == ("upper", 0)                    # the lane row is the default
    out = labbook.fill_legend_from_plan(legend, PLAN4, 1, 4, {"siRNA": labbook.NEW_LOWER})
    assert out.lower_rows[0].cells == ["siCtrl", "siCtrl", "siKD", "siKD"]


def test_fill_an_empty_legend_gets_upper_rows():
    preview = labbook.legend_fill_preview(LegendSettings(), PLAN4, 2, 4)
    assert preview.notes == () and _item(preview, "siRNA").target == labbook.NEW_UPPER
    out = labbook.fill_legend_from_plan(LegendSettings(), PLAN4, 2, 4, ["siRNA"])
    assert [(r.left, r.cells) for r in out.upper_rows] == [("siRNA", ["siCtrl", "siKD", "siKD"])]
    assert out.lower_rows == []


def test_two_categories_on_one_row_refused():
    legend = _lower(_row("siRNA", ["", "", "", ""]))
    plan = _plan(["siRNA", "Dose"], [("", ["a", "1"])] * 4)
    with pytest.raises(ValueError, match="cannot use the same row"):
        labbook.fill_legend_from_plan(legend, plan, 1, 4,
                                      {"siRNA": ("lower", 0), "Dose": ("lower", 0)})
    with pytest.raises(ValueError, match="cannot use the same row"):
        labbook.fill_plan_from_legend(plan, legend, 1, 4,
                                      {"siRNA": ("lower", 0), "Dose": ("lower", 0)})


def test_fill_when_the_legend_has_no_lanes_pads_the_other_lane_rows():
    """N = 0 -> M: the filled row gets M cells, the other lane-reference rows
    are padded with ""."""
    legend = _lower(_row("siRNA", []), _row("Lane", []), _row("Dose", []))
    preview = labbook.legend_fill_preview(legend, PLAN4, 1, 4)
    assert preview.notes == (("The legend has no lanes yet: filling gives it 4; the other lane "
                              "rows get empty cells."),)
    out = labbook.fill_legend_from_plan(legend, PLAN4, 1, 4, ["siRNA"])
    assert [r.cells for r in out.lower_rows] == [
        ["siCtrl", "siCtrl", "siKD", "siKD"], ["", "", "", ""], ["", "", "", ""]]


def test_fill_groups_reset_only_when_the_length_changes():
    legend = LegendSettings(upper_rows=[_row("siRNA", ["", ""], cell_groups=[5, 6])],
                            lower_rows=[])
    out = labbook.fill_legend_from_plan(legend, PLAN4, 1, 4, ["siRNA"])   # N = 2 -> 2
    assert out.upper_rows[0].cell_groups == [5, 6]
    assert out.upper_rows[0].cells == ["siCtrl", "siCtrl"]


def test_fill_legend_lane_mapping_range_shorter_than_legend():
    """M = 3 < N = 5: legend lanes 1-3 take gel lanes 2-4; legend lanes 4-5
    keep their cells; the preview says so in amber."""
    plan = _plan(["siRNA"], [("", [v]) for v in ["L", "a", "b", "c", "z"]])
    legend = _lower(_row("siRNA", ["1", "2", "3", "keep4", "keep5"]))
    preview = labbook.legend_fill_preview(legend, plan, 2, 4)
    assert preview.notes == (labbook.mapping_note(2, 4, 5),)
    assert "Legend lanes 4–5 are left as they are." in preview.notes[0]
    out = labbook.fill_legend_from_plan(legend, plan, 2, 4, ["siRNA"])
    assert out.lower_rows[0].cells == ["a", "b", "c", "keep4", "keep5"]


def test_fill_legend_lane_mapping_range_longer_than_legend():
    """M = 6 > N = 4: legend lanes 1-4 take gel lanes 1-4; gel lanes 5-6 are
    not written (no new cells)."""
    plan = _plan(["siRNA"], [("", [v]) for v in "abcdXY"])
    legend = _lower(_row("siRNA", ["", "", "", ""]))
    preview = labbook.legend_fill_preview(legend, plan, 1, 6)
    assert "Gel lanes 5–6 are left as they are." in preview.notes[0]
    out = labbook.fill_legend_from_plan(legend, plan, 1, 6, ["siRNA"])
    assert out.lower_rows[0].cells == ["a", "b", "c", "d"]


def test_fill_legend_grouped_row_offered_unticked_and_flattened():
    legend = LegendSettings(
        upper_rows=[_row("siRNA", ["old", "old2"], cell_groups=[1, 2])],
        lower_rows=[_row("Lane", ["1", "2", "3", "4"], cell_groups=[1, 1, 2, 2])])
    item = _item(labbook.legend_fill_preview(legend, PLAN4, 1, 4), "siRNA")
    assert item.target == ("upper", 0) and not item.checked
    assert item.option(item.target).flatten and item.option(item.target).notes
    out = labbook.fill_legend_from_plan(legend, PLAN4, 1, 4, ["siRNA"])
    assert out.upper_rows[0].cells == ["siCtrl", "siCtrl", "siKD", "siKD"]
    assert out.upper_rows[0].cell_groups == [0, 0, 0, 0]


def test_fill_legend_unchanged_row_unticked_and_no_change():
    legend = _lower(_row("siRNA", ["siCtrl", "siCtrl", "siKD", "siKD"]))
    item = labbook.legend_fill_preview(legend, PLAN4, 1, 4).items[0]
    assert not item.option(item.target).changed and not item.checked
    out = labbook.fill_legend_from_plan(legend, PLAN4, 1, 4, ["siRNA"])
    assert out.model_dump() == legend.model_dump()


# ---------------------------------------------------------------------------
# Fill the plan from the legend (pure)
# ---------------------------------------------------------------------------

def test_fill_plan_range_only_and_lanes_outside_untouched():
    plan = _plan(["siRNA"], [("S1", ["p1"]), ("S2", ["p2"]), ("S3", ["p3"]), ("S4", ["p4"])])
    legend = _lower(_row("siRNA", ["l1", "l2"]))
    before = plan.model_dump(mode="json")
    item = _item(labbook.plan_fill_preview(plan, legend, 2, 3), "siRNA")
    option = item.option(item.target)
    assert (item.kind, item.target, option.old, option.new, item.checked) == (
        "category", ("lower", 0), ("p2", "p3"), ("l1", "l2"), True)
    out = labbook.fill_plan_from_legend(plan, legend, 2, 3, ["siRNA"])
    assert [lane.values for lane in out.lanes] == [["p1"], ["l1"], ["l2"], ["p4"]]
    assert plan.model_dump(mode="json") == before          # pure


def test_fill_plan_reads_the_lane_row_without_a_label_match():
    plan = _plan(["siRNA"], [("", ["p1"]), ("", ["p2"])])
    legend = LegendSettings(upper_rows=[_row("Title", ["T1", "T2"]), _row("", ["a", "b"]),
                                        _row("Group", ["g"])])
    legend.upper_rows = [legend.upper_rows[2], legend.upper_rows[0], legend.upper_rows[1]]
    item = _item(labbook.plan_fill_preview(plan, legend, 1, 2), "siRNA")
    assert item.target == ("upper", 2) and item.checked
    assert [o.target for o in item.options] == [("upper", 1), ("upper", 2)]  # one cell: not offered
    out = labbook.fill_plan_from_legend(plan, legend, 1, 2, ["siRNA"])
    assert [lane.values for lane in out.lanes] == [["a"], ["b"]]
    out = labbook.fill_plan_from_legend(plan, legend, 1, 2, {"siRNA": ("upper", 1)})
    assert [lane.values for lane in out.lanes] == [["T1"], ["T2"]]    # "Read from" another row


def test_fill_plan_new_categories_offered_unticked():
    plan = _plan(["siRNA"], [("", ["a"]), ("", ["b"]), ("", ["c"])])
    legend = LegendSettings(upper_rows=[_row("Title", [])],
                            lower_rows=[_row("siRNA", ["a", "b"]), _row("Dose", ["1", "2"]),
                                        _row("Empty", ["", ""]), _row("", ["x", "y"])])
    preview = labbook.plan_fill_preview(plan, legend, 1, 2)
    assert [(i.key, i.kind, i.checked) for i in preview.items] == [
        ("siRNA", "category", False), ("Sample", "sample", False),
        ("Dose", "new_category", False)]
    assert _item(preview, "Sample").target is None        # the lane row is siRNA's
    out = labbook.fill_plan_from_legend(plan, legend, 1, 2, ["Dose"])
    assert out.categories == ["siRNA", "Dose"]
    assert [lane.values for lane in out.lanes] == [["a", "1"], ["b", "2"], ["c", ""]]


def test_fill_plan_sample_and_unmatched_notes():
    plan = _plan(["siRNA", "Dose"], [("", ["a", "1"]), ("", ["b", "2"])])
    legend = _lower(_row("Sample", ["HeLa", "U2OS"]), _row("siRNA", ["a", "b"]))
    preview = labbook.plan_fill_preview(plan, legend, 1, 2)
    sample = _item(preview, "Sample")
    assert sample.kind == "sample" and not sample.checked and sample.target == ("lower", 0)
    assert "No legend row for: Dose (pick one, or they are left as they are)." in preview.notes
    out = labbook.fill_plan_from_legend(plan, legend, 1, 2, ["Sample"])
    assert [lane.sample for lane in out.lanes] == ["HeLa", "U2OS"]
    assert [lane.values for lane in out.lanes] == [["a", "1"], ["b", "2"]]


def test_fill_plan_lane_mapping_range_shorter_than_legend():
    """M = 2 (gel lanes 3-4) < N = 4: legend lanes 1-2 -> gel lanes 3-4;
    legend lanes 3-4 are not copied; gel lanes 1-2 untouched."""
    plan = _plan(["siRNA"], [("", ["p1"]), ("", ["p2"]), ("", ["p3"]), ("", ["p4"])])
    legend = _lower(_row("siRNA", ["l1", "l2", "l3", "l4"]))
    preview = labbook.plan_fill_preview(plan, legend, 3, 4)
    assert "Legend lanes 3–4 are left as they are." in preview.notes[0]
    out = labbook.fill_plan_from_legend(plan, legend, 3, 4, ["siRNA"])
    assert [lane.values for lane in out.lanes] == [["p1"], ["p2"], ["l1"], ["l2"]]


def test_fill_plan_lane_mapping_range_longer_than_legend():
    """M = 4 (gel lanes 1-4) > N = 2: legend lanes 1-2 -> gel lanes 1-2;
    gel lanes 3-4 untouched."""
    plan = _plan(["siRNA"], [("", ["p1"]), ("", ["p2"]), ("", ["p3"]), ("", ["p4"])])
    legend = _lower(_row("siRNA", ["l1", "l2"]))
    preview = labbook.plan_fill_preview(plan, legend, 1, 4)
    assert "Gel lanes 3–4 are left as they are." in preview.notes[0]
    out = labbook.fill_plan_from_legend(plan, legend, 1, 4, ["siRNA"])
    assert [lane.values for lane in out.lanes] == [["l1"], ["l2"], ["p3"], ["p4"]]


def test_fill_plan_from_a_legend_without_lanes_offers_nothing():
    preview = labbook.plan_fill_preview(PLAN4, LegendSettings(), 1, 4)
    assert preview.items == () and preview.notes == ("The legend has no lanes: nothing to copy.",)


# ---------------------------------------------------------------------------
# Logged fills, render_key, rollback, report, warnings
# ---------------------------------------------------------------------------

def _linked_project(legend=None):
    project = make_project([_blot("b1"), _blot("b2")])
    project.panel.legend = legend if legend is not None else _lower(_row("siRNA", ["", ""]))
    gel = labbook.add_gel(project, timestamp_utc=T0, n_lanes=4)
    for lane, value in enumerate(["L", "siCtrl", "siKD", "z"], start=1):
        labbook.set_lane_value(project, gel.id, lane, "siRNA", value, timestamp_utc=T0)
    labbook.set_gel_link(project, "b1", None, gel.id, 2, 3, timestamp_utc=T0)
    return project, gel, labbook.find_gel_link(project.lab_book, "b1", None)


def test_fill_legend_one_entry_and_render_key_changes(tmp_path):
    project, _gel, link = _linked_project()
    key = render_key(project, tmp_path)
    n = len(project.operation_log)
    old = project.panel.legend.model_dump(mode="json")
    assert labbook.fill_legend(project, link, ["siRNA"], timestamp_utc=T1)
    assert len(project.operation_log) == n + 1
    entry = project.operation_log[-1]
    assert (entry.operation, entry.target_type, entry.field) == (
        "legend_filled_from_loading_plan", "project", "panel.legend")
    assert entry.old_value == old
    assert entry.new_value == project.panel.legend.model_dump(mode="json")
    assert entry.new_value["lower_rows"][0]["cells"] == ["siCtrl", "siKD"]
    assert entry.note == "from Gel 1, lanes 2–3 (blot b1): siRNA"
    assert verify_log_chain(project).status == "ok"
    assert render_key(project, tmp_path) != key
    # Nothing to change, or nothing ticked: no entry.
    assert not labbook.fill_legend(project, link, ["siRNA"], timestamp_utc=T1)
    assert not labbook.fill_legend(project, link, [], timestamp_utc=T1)
    assert len(project.operation_log) == n + 1


def test_fill_plan_one_entry_and_render_key_never_changes(tmp_path):
    project, gel, link = _linked_project(_lower(_row("siRNA", ["A", "B"]),
                                                _row("Dose", ["1", "2"])))
    key = render_key(project, tmp_path)
    n = len(project.operation_log)
    old = {"categories": list(gel.categories),
           "lanes": [lane.model_dump(mode="json") for lane in gel.lanes]}
    assert labbook.fill_plan(project, link, ["siRNA", "Dose"], timestamp_utc=T1)
    assert len(project.operation_log) == n + 1
    entry = project.operation_log[-1]
    assert (entry.operation, entry.field) == (
        "loading_plan_filled_from_legend", f"lab_book.gels[{gel.id}]")
    assert entry.old_value == old
    assert entry.new_value["categories"] == ["siRNA", "Dose"]
    assert [lane.values for lane in gel.lanes] == [["L", ""], ["A", "1"], ["B", "2"], ["z", ""]]
    assert verify_log_chain(project).status == "ok"
    assert render_key(project, tmp_path) == key
    assert not labbook.fill_plan(project, link, ["siRNA", "Dose"], timestamp_utc=T1)
    assert len(project.operation_log) == n + 1
    assert render_key(project, tmp_path) == key


def test_snapshot_with_legend_rolls_back_the_legend():
    project, _gel, link = _linked_project()
    legend_before = project.panel.legend.model_dump(mode="json")
    lab_book_before = project.lab_book.model_dump(mode="json")
    n = len(project.operation_log)
    snap = labbook.snapshot(project, legend=True)
    labbook.fill_legend(project, link, ["siRNA"], timestamp_utc=T1)
    labbook.roll_back(project, snap)
    assert project.panel.legend.model_dump(mode="json") == legend_before
    assert project.lab_book.model_dump(mode="json") == lab_book_before
    assert len(project.operation_log) == n
    # Without legend=True the legend is not kept (as before PR 5).
    assert labbook.snapshot(project).legend is None


def test_report_gel_links_carry_the_check():
    # lab_book_report is the report's lab_book section (the whole report
    # needs the image files).
    project, _gel, link = _linked_project(_lower(_row("siRNA", ["siCtrl", "X"])))
    record = labbook.lab_book_report(project)["gel_links"][0]
    assert record["legend_check"] == "differs"
    assert record["differences"] == [{"lane": 3, "legend_lane": 2, "category": "siRNA",
                                      "plan": "siKD", "legend": "X"}]
    labbook.fill_legend(project, link, ["siRNA"], timestamp_utc=T1)
    record = labbook.lab_book_report(project)["gel_links"][0]
    assert (record["legend_check"], record["differences"]) == ("match", [])


def test_legend_plan_warning_and_other_rows():
    project, gel, link = _linked_project(_lower(_row("siRNA", ["siCtrl", "siKD"])))
    assert labbook.legend_plan_warning(project) is None                # match
    labbook.set_gel_link(project, "b2", None, gel.id, 1, 3, timestamp_utc=T1)   # 3 lanes vs 2
    text, flagged = labbook.legend_plan_warning(project)
    assert text == "Differs from the loading plan of Gel 1 (lanes 1–3)."
    assert flagged.blot_id == "b2"
    project.panel.legend.lower_rows[0].cells = ["x", "siKD"]
    text, flagged = labbook.legend_plan_warning(project)
    assert text == "Differs from the loading plan of Gel 1 (lanes 2–3) and 1 other row."
    assert flagged.blot_id == "b1"
    filled = labbook.fill_legend_from_plan(project.panel.legend, gel, 2, 3, ["siRNA"])
    assert labbook.links_differing_with(project, filled, link) == [
        "blot b2 (Gel 1, lanes 1–3)"]
    project.panel.legend = LegendSettings()
    assert labbook.legend_plan_warning(project) is None                # no_legend: not shown


def test_report_html_shows_the_check_escaped(tmp_path):
    from test_lab_book_report import _ws_with_asset

    from pysternblot.integrity import build_integrity_report, write_integrity_html
    project, _gel, _link = _linked_project(_lower(_row("siRNA", ["siCtrl", "<b>X</b>"])))
    report = build_integrity_report(project, _ws_with_asset(tmp_path))
    html = write_integrity_html(report, tmp_path / "r.html").read_text(encoding="utf-8")
    assert "<th>Legend check</th>" in html and "<td>differs</td>" in html
    assert "3 / 2 siRNA: siKD → &lt;b&gt;X&lt;/b&gt;" in html
    assert "<b>X</b>" not in html


# ---------------------------------------------------------------------------
# The UI-check case, stored choices
# ---------------------------------------------------------------------------

def _test150():
    """As project "Test 150": two unlabelled upper rows (2 and 6 cells, the
    second the lane row), a plan with no categories whose samples are
    0/10 in lanes 3-8, linked to lanes 3-8."""
    project = make_project([_blot("blot_01")])
    project.panel.legend = LegendSettings(upper_rows=[
        LegendRow(left="", cells=["", ""], cell_groups=[0, 0]),
        LegendRow(left="", cells=[""] * 6, cell_groups=[0] * 6)])
    gel = labbook.add_gel(project, timestamp_utc=T0, n_lanes=10)
    assert gel.categories == []
    for lane, sample in enumerate(["Empty", "Markers", "0", "10", "0", "10", "0", "10",
                                   "Empty", "Empty"], start=1):
        labbook.set_lane_field(project, gel.id, lane, "sample", sample, timestamp_utc=T0)
    labbook.set_gel_link(project, "blot_01", None, gel.id, 3, 8, timestamp_utc=T0)
    return project, gel, labbook.find_gel_link(project.lab_book, "blot_01", None)


def test_ui_check_case_sample_fills_the_unlabelled_lane_row_in_place():
    project, gel, link = _test150()
    preview = labbook.legend_fill_preview(project.panel.legend, gel, 3, 8)
    sample = _item(preview, "Sample")
    assert sample.target == ("upper", 1) and sample.checked           # the only line: ticked
    assert [o.label for o in sample.options] == [
        "Upper row 2 (unlabelled), lane row", "New row above the blots",
        "New row below the blots"]                                     # row 1: 2 cells
    n = len(project.operation_log)
    assert labbook.fill_legend(project, link, ["Sample"], timestamp_utc=T1)
    legend = project.panel.legend
    assert legend.lower_rows == []                                     # no new lower row
    assert [(r.left, r.cells) for r in legend.upper_rows] == [
        ("", ["", ""]), ("", ["0", "10", "0", "10", "0", "10"])]
    assert [e.operation for e in project.operation_log[n:]] == [
        "legend_filled_from_loading_plan"]                             # default: nothing stored
    assert link.legend_rows == {}
    # The check follows the fill: Sample is compared with that row.
    assert labbook.check_plan_vs_legend(project, link).status == labbook.MATCH
    legend.upper_rows[1].cells[2] = "5"
    check = labbook.check_plan_vs_legend(project, link)
    assert [(d.lane, d.legend_lane, d.category, d.plan, d.legend) for d in check.differences] \
        == [(5, 3, "Sample", "0", "5")]


def test_stored_non_default_choice_is_followed_by_the_check():
    project, _gel, link = _test150()
    project.panel.legend.upper_rows[0].cells = [""] * 6       # now readable too
    n = len(project.operation_log)
    assert labbook.fill_legend(project, link, {"Sample": ("upper", 0)}, timestamp_utc=T1)
    fill, stored = project.operation_log[n:]
    assert fill.operation == "legend_filled_from_loading_plan"
    assert (stored.operation, stored.field) == (
        "gel_link_changed", "lab_book.gel_links[blot_01].legend_rows")
    assert (stored.old_value, stored.new_value) == ({}, {"Sample": {"zone": "upper", "index": 0}})
    assert link.legend_rows["Sample"].model_dump() == {"zone": "upper", "index": 0}
    assert link.model_dump(mode="json")["legend_rows"] == {"Sample": {"zone": "upper", "index": 0}}
    assert verify_log_chain(project).status == "ok"
    assert labbook.check_plan_vs_legend(project, link).status == labbook.MATCH
    project.panel.legend.upper_rows[0].cells[0] = "x"          # the stored row is compared
    assert labbook.check_plan_vs_legend(project, link).differences[0].legend == "x"
    # A later fill to the default row drops the stored choice.
    project.panel.legend.upper_rows[0].cells[0] = "0"
    assert labbook.fill_legend(project, link, {"Sample": ("upper", 1)}, timestamp_utc=T1)
    assert link.legend_rows == {}
    assert project.operation_log[-1].new_value == {}


def test_stored_row_removed_falls_back_to_the_defaults():
    project, _gel, link = _test150()
    project.panel.legend.upper_rows[0].cells = [""] * 6
    labbook.fill_legend(project, link, {"Sample": ("upper", 0)}, timestamp_utc=T1)
    project.panel.legend.upper_rows[0].cells = ["", ""]        # no longer one cell per lane
    check = labbook.check_plan_vs_legend(project, link)
    assert check.stale == ("Sample",)
    assert check.status == labbook.DIFFERS                     # compared with the lane row
    assert labbook.check_summary(check).endswith(
        "Stored row no longer matches for Sample, using defaults.")



def test_stored_row_deleted_falls_back_to_the_defaults():
    project, gel, link = _test150()
    legend = project.panel.legend
    legend.upper_rows = [LegendRow(cells=[""] * 6), LegendRow(cells=[""] * 6),
                         LegendRow(cells=[""] * 6)]                    # lane row: index 2
    labbook.fill_legend(project, link, {"Sample": ("upper", 1)}, timestamp_utc=T1)
    assert link.legend_rows["Sample"].index == 1
    legend = project.panel.legend                                      # the filled legend
    del legend.upper_rows[:2]                                          # index 1 is gone
    check = labbook.check_plan_vs_legend(project, link)
    assert check.stale == ("Sample",) and check.status == labbook.DIFFERS
    assert "Stored row no longer matches for Sample, using defaults." in (
        labbook.legend_fill_preview(legend, gel, 3, 8, link.legend_rows).notes)


def test_stored_choices_shift_when_rows_go_above_the_lane_row():
    """Sample stored on the lane row (Dose would get it by default); a new
    row inserted above the lane row moves it down, and the stored index
    follows."""
    project, gel, link = _test150()
    labbook.set_categories(project, gel.id, ["Dose"], timestamp_utc=T1)
    preview = labbook.legend_fill_preview(project.panel.legend, gel, 3, 8)
    assert _item(preview, "Dose").target == ("upper", 1)
    assert _item(preview, "Sample").target == labbook.NEW_UPPER
    labbook.fill_legend(project, link, {"Sample": ("upper", 1)}, timestamp_utc=T1)
    assert link.legend_rows["Sample"].model_dump() == {"zone": "upper", "index": 1}
    labbook.fill_legend(project, link, {"Dose": labbook.NEW_UPPER}, timestamp_utc=T1)
    assert [r.left for r in project.panel.legend.upper_rows] == ["", "Dose", ""]
    assert link.legend_rows["Sample"].model_dump() == {"zone": "upper", "index": 2}
    check = labbook.check_plan_vs_legend(project, link)
    assert check.stale == () and check.status == labbook.MATCH


def test_range_edit_keeps_stored_rows_gel_change_clears_them():
    project, gel, link = _test150()
    project.panel.legend.upper_rows[0].cells = [""] * 6
    labbook.fill_legend(project, link, {"Sample": ("upper", 0)}, timestamp_utc=T1)
    labbook.set_gel_link(project, "blot_01", None, gel.id, 4, 9, timestamp_utc=T1)
    assert "Sample" in link.legend_rows
    other = labbook.add_gel(project, timestamp_utc=T1, n_lanes=10)
    labbook.set_gel_link(project, "blot_01", None, other.id, 1, 6, timestamp_utc=T1)
    assert link.legend_rows == {}
    assert "legend_rows" not in project.operation_log[-1].new_value


def test_failed_save_rolls_back_the_stored_choice():
    project, _gel, link = _test150()
    project.panel.legend.upper_rows[0].cells = [""] * 6
    snap = labbook.snapshot(project, legend=True)
    labbook.fill_legend(project, link, {"Sample": ("upper", 0)}, timestamp_utc=T1)
    labbook.roll_back(project, snap)
    restored = labbook.find_gel_link(project.lab_book, "blot_01", None)
    assert restored.legend_rows == {}
    assert project.panel.legend.upper_rows[0].cells == [""] * 6


def test_plan_fill_stores_a_non_default_read_from():
    project, gel, link = _test150()
    project.panel.legend.upper_rows[0].cells = ["a", "b", "c", "d", "e", "f"]
    assert labbook.fill_plan(project, link, {"Sample": ("upper", 0)}, timestamp_utc=T1)
    assert [lane.sample for lane in gel.lanes[2:8]] == list("abcdef")
    assert link.legend_rows["Sample"].model_dump() == {"zone": "upper", "index": 0}
    assert project.operation_log[-1].field == "lab_book.gel_links[blot_01].legend_rows"
    assert labbook.check_plan_vs_legend(project, link).status == labbook.MATCH


# ---------------------------------------------------------------------------
# UI check 2: Sample ticked, empty legend wording
# ---------------------------------------------------------------------------

def test_sample_is_ticked_when_alone_or_on_the_unlabelled_lane_row():
    project, gel, _link = _test150()
    preview = labbook.legend_fill_preview(project.panel.legend, gel, 3, 8)
    assert [(i.key, i.checked) for i in preview.items] == [("Sample", True)]
    assert preview.defaults() == {"Sample": ("upper", 1)}
    # The only line, on a new row (an empty legend): ticked as well.
    preview = labbook.legend_fill_preview(LegendSettings(), gel, 3, 8)
    assert [(i.key, i.target, i.checked) for i in preview.items] == [
        ("Sample", labbook.NEW_UPPER, True)]
    # On the unlabelled lane row, no category ticked (siRNA unchanged): ticked.
    legend = LegendSettings(lower_rows=[_row("", ["", "", "", ""]),
                                        _row("siRNA", ["siCtrl", "siCtrl", "siKD", "siKD"])])
    preview = labbook.legend_fill_preview(legend, PLAN4, 1, 4)
    assert [(i.key, i.target, i.checked) for i in preview.items] == [
        ("siRNA", ("lower", 1), False), ("Sample", ("lower", 0), True)]
    # A category is ticked too: Sample stays unticked.
    legend.lower_rows[1].cells = ["x", "x", "x", "x"]
    preview = labbook.legend_fill_preview(legend, PLAN4, 1, 4)
    assert [(i.key, i.checked) for i in preview.items] == [("siRNA", True), ("Sample", False)]
    # Not alone and on a new row: unticked.
    preview = labbook.legend_fill_preview(
        _lower(_row("siRNA", ["siCtrl", "siCtrl", "siKD", "siKD"])), PLAN4, 1, 4)
    assert [(i.key, i.target, i.checked) for i in preview.items] == [
        ("siRNA", ("lower", 0), False), ("Sample", labbook.NEW_UPPER, False)]


def test_an_empty_legend_is_worded_as_not_filled():
    project, gel, link = _test150()
    check = labbook.check_plan_vs_legend(project, link)
    assert check.status == labbook.DIFFERS and check.legend_empty
    assert check.compared_lanes == (3, 4, 5, 6, 7, 8)
    assert labbook.check_summary(check) == (
        "Legend empty in lanes 3–8 (Sample): fill it from the loading plan?")
    record = labbook.lab_book_report(project)["gel_links"][0]
    assert (record["legend_check"], record["legend_empty"]) == ("differs", True)
    text, flagged = labbook.legend_plan_warning(project)
    assert text == f"Legend not filled from the loading plan of {gel.name} (lanes 3–8)."
    assert flagged is link
    # One cell filled: a real disagreement, worded as before.
    project.panel.legend.upper_rows[1].cells[0] = "0"
    check = labbook.check_plan_vs_legend(project, link)
    assert check.status == labbook.DIFFERS and not check.legend_empty
    assert labbook.check_summary(check) == "Differs from the legend in lanes 4–8 (Sample)."
    assert labbook.legend_plan_warning(project)[0].startswith("Differs from the loading plan")
    assert labbook.lab_book_report(project)["gel_links"][0]["legend_empty"] is False
    # Another lane count keeps its lead sentence.
    project.panel.legend.upper_rows[1].cells = [""] * 5
    check = labbook.check_plan_vs_legend(project, link)
    assert check.status == labbook.LANE_COUNT and check.legend_empty
    assert labbook.check_summary(check) == (
        "The figure shows 5 lanes, the range covers 6. Legend empty in lanes 3–7 (Sample): "
        "fill it from the loading plan?")
    # Matching empty plan values are not "empty legend".
    gel.lanes[2].sample = gel.lanes[3].sample = ""
    project.panel.legend.upper_rows[1].cells = [""] * 6
    check = labbook.check_plan_vs_legend(project, link)
    assert check.legend_empty and labbook.check_summary(check).startswith(
        "Legend empty in lanes 3–8 (Sample)")


def test_report_html_marks_an_empty_legend(tmp_path):
    from test_lab_book_report import _ws_with_asset

    from pysternblot.integrity import build_integrity_report, write_integrity_html
    project, _gel, _link = _linked_project(_lower(_row("siRNA", ["", " "])))
    report = build_integrity_report(project, _ws_with_asset(tmp_path))
    assert report["lab_book"]["gel_links"][0]["legend_empty"] is True
    html = write_integrity_html(report, tmp_path / "r.html").read_text(encoding="utf-8")
    assert "<td>differs (legend empty)</td>" in html
