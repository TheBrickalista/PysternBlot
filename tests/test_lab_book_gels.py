# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only

"""Loading plans and gel links in labbook.py (Qt-free): one log entry per
gesture, plan shape, categories, ranges, inheritance, amounts, marker-set
warnings, and the figure untouched (render_key)."""

from __future__ import annotations

import pytest
from test_lab_book import T0, T1, T2, _blot, make_project

from pysternblot import labbook
from pysternblot.live_link import render_key
from pysternblot.logchain import verify_log_chain
from pysternblot.models import (
    BlotChannel,
    GelLink,
    LegendRow,
    LegendSettings,
    MarkerSet,
    MethodPreset,
    OverlayLadder,
)


def _legend(project, n: int, *, upper_only: bool = False) -> None:
    row = LegendRow(left="siRNA", cells=[""] * n)
    project.panel.legend = (LegendSettings(upper_rows=[row]) if upper_only
                            else LegendSettings(lower_rows=[row]))


def _ops(project) -> list[str]:
    return [e.operation for e in project.operation_log]


def _project(n_legend: int | None = 8):
    project = make_project([_blot("b1"), _blot("n1", nir=True)])
    if n_legend is not None:
        _legend(project, n_legend)
    return project


def _gel(project, n_lanes=10, categories=()):
    gel = labbook.add_gel(project, timestamp_utc=T0, n_lanes=n_lanes)
    if categories:
        labbook.set_categories(project, gel.id, list(categories), timestamp_utc=T0)
    return gel


# ---------------------------------------------------------------------------
# Legend lanes: one rule, shared with transparency
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("legend", [
    LegendSettings(),
    LegendSettings(upper_rows=[LegendRow(cells=["a"]), LegendRow(cells=["b", "c"])]),
    LegendSettings(upper_rows=[LegendRow(cells=["a"])],
                   lower_rows=[LegendRow(cells=["1", "2", "3"]), LegendRow(cells=["4"] * 3)]),
])
def test_lane_reference_rows_is_transparencys(legend):
    from pysternblot.transparency import _lane_reference_rows
    project = make_project()
    project.panel.legend = legend
    assert _lane_reference_rows(project) == labbook.lane_reference_rows(legend)


def test_legend_lane_count():
    project = make_project()
    assert labbook.legend_lane_count(project) == 0
    _legend(project, 8)
    assert labbook.legend_lane_count(project) == 8
    _legend(project, 6, upper_only=True)
    assert labbook.legend_lane_count(project) == 6


# ---------------------------------------------------------------------------
# Plans
# ---------------------------------------------------------------------------

def test_add_gel_one_entry_with_the_whole_plan():
    project = _project()
    gel = labbook.add_gel(project, timestamp_utc=T0, n_lanes=12)
    assert _ops(project) == ["lab_book_created", "gel_plan_added"]
    entry = project.operation_log[-1]
    assert entry.new_value == gel.model_dump(mode="json") and entry.old_value is None
    assert gel.name == "Gel 1" and len(gel.lanes) == 12 and gel.id.startswith("gel_")
    assert labbook.add_gel(project, timestamp_utc=T1).name == "Gel 2"
    for n in (0, 51):
        with pytest.raises(ValueError):
            labbook.add_gel(project, timestamp_utc=T1, n_lanes=n)


def test_new_gel_categories_from_the_legend_rows():
    """Left labels of upper then lower rows, in order, trimmed; blanks and
    case-insensitive duplicates skipped; logged in the same gel_plan_added."""
    project = make_project([_blot("b1")])
    project.panel.legend = LegendSettings(
        upper_rows=[LegendRow(left="  Treatment "), LegendRow(left=""), LegendRow(left="siRNA")],
        lower_rows=[LegendRow(left="SIRNA"), LegendRow(left="   "), LegendRow(left="Time & dose"),
                    LegendRow(left="treatment")])
    assert labbook.legend_categories(project.panel.legend) == [
        "Treatment", "siRNA", "Time & dose"]
    gel = labbook.add_gel(project, timestamp_utc=T0, n_lanes=3)
    assert gel.categories == ["Treatment", "siRNA", "Time & dose"]
    assert all(lane.values == ["", "", ""] for lane in gel.lanes)
    assert _ops(project) == ["lab_book_created", "gel_plan_added"]
    entry = project.operation_log[-1]
    assert entry.new_value["categories"] == ["Treatment", "siRNA", "Time & dose"]
    assert entry.new_value == gel.model_dump(mode="json")
    assert verify_log_chain(project).status == "ok"
    # The plan's values, not the legend: a later legend edit leaves it alone.
    project.panel.legend.upper_rows[0].left = "Drug"
    assert gel.categories[0] == "Treatment"


def test_new_gel_without_legend_rows_has_no_categories():
    project = make_project([_blot("b1")])
    assert labbook.add_gel(project, timestamp_utc=T0).categories == []
    assert project.operation_log[-1].new_value["categories"] == []


def test_rename_and_preset_one_entry_each():
    project = _project()
    gel = _gel(project)
    n = len(project.operation_log)
    assert labbook.rename_gel(project, gel.id, " Gel A ", timestamp_utc=T1)
    assert not labbook.rename_gel(project, gel.id, "Gel A", timestamp_utc=T1)
    with pytest.raises(ValueError):
        labbook.rename_gel(project, gel.id, "  ", timestamp_utc=T1)
    project.lab_book.methods.append(MethodPreset(id="meth_g", kind="gel", name="4–12 % Bis-Tris"))
    assert labbook.set_gel_preset(project, gel.id, "meth_g", timestamp_utc=T1)
    with pytest.raises(ValueError):
        labbook.set_gel_preset(project, gel.id, "meth_none", timestamp_utc=T1)
    assert _ops(project)[n:] == ["gel_plan_renamed", "gel_plan_preset_changed"]
    assert project.operation_log[-1].field == f"lab_book.gels[{gel.id}].gel_preset_id"
    # A preset in use by a gel cannot be removed (PR 2's rule).
    assert labbook.record_users(project, labbook.METHOD, "meth_g") == ["gel Gel A (gel preset)"]


def test_removal_refused_while_a_link_or_a_note_points_to_it():
    project = _project()
    gel = _gel(project)
    labbook.set_gel_link(project, "b1", None, gel.id, timestamp_utc=T1)
    n = len(project.operation_log)
    with pytest.raises(labbook.GelInUseError) as e:
        labbook.remove_gel(project, gel.id, timestamp_utc=T1)
    assert "blot b1 (lanes 1–8)" in str(e.value)
    labbook.set_gel_link(project, "b1", None, None, timestamp_utc=T1)
    note = labbook.add_entry(project, "x", timestamp_utc=T1, experiment_date="2026-12-14",
                             links=[{"kind": "gel", "gel_id": gel.id}])
    with pytest.raises(labbook.GelInUseError) as e:
        labbook.remove_gel(project, gel.id, timestamp_utc=T1)
    assert e.value.users == ["the note of 2026-12-14"]
    # A correction that links elsewhere frees the gel (the old version keeps its link).
    labbook.revise_entry(project, note.entry_id, "y", timestamp_utc=T2, links=[])
    n = len(project.operation_log)
    removed = labbook.remove_gel(project, gel.id, timestamp_utc=T2)
    assert _ops(project)[n:] == ["gel_plan_removed"]
    assert project.operation_log[-1].old_value == removed.model_dump(mode="json")
    assert project.operation_log[-1].new_value is None
    assert project.lab_book.gels == []


# ---------------------------------------------------------------------------
# Categories
# ---------------------------------------------------------------------------

def _values(gel) -> list[list[str]]:
    return [list(lane.values) for lane in gel.lanes]


def test_categories_reorder_rename_remove_add_in_one_entry():
    project = _project()
    gel = _gel(project, n_lanes=3, categories=["siRNA", "Treatment"])
    labbook.set_lane_value(project, gel.id, 1, "siRNA", "siCtrl", timestamp_utc=T1)
    labbook.set_lane_value(project, gel.id, 1, "Treatment", "DMSO", timestamp_utc=T1)
    labbook.set_lane_value(project, gel.id, 2, "siRNA", "siKD", timestamp_utc=T1)
    # Reorder: values follow by name.
    n = len(project.operation_log)
    assert labbook.set_categories(project, gel.id, ["Treatment", "siRNA"], timestamp_utc=T1)
    assert _values(gel) == [["DMSO", "siCtrl"], ["", "siKD"], ["", ""]]
    # Rename (explicit, values carried), remove one, add one: one entry.
    assert labbook.set_categories(project, gel.id, ["Drug", "Dose"],
                                  renames={"Treatment": "Drug"}, timestamp_utc=T2)
    assert _values(gel) == [["DMSO", ""], ["", ""], ["", ""]]
    assert _ops(project)[n:] == ["gel_categories_changed"] * 2
    entry = project.operation_log[-1]
    assert entry.old_value["categories"] == ["Treatment", "siRNA"]
    assert entry.new_value == {"categories": ["Drug", "Dose"],
                               "lanes": [lane.model_dump(mode="json") for lane in gel.lanes]}
    assert entry.note == "renamed Treatment -> Drug; removed siRNA; added Dose"


def test_categories_rename_is_not_a_remove_and_add():
    project = _project()
    gel = _gel(project, n_lanes=2, categories=["siRNA"])
    labbook.set_lane_value(project, gel.id, 2, "siRNA", "siKD", timestamp_utc=T1)
    labbook.set_categories(project, gel.id, ["Knock-down"], renames={"siRNA": "Knock-down"},
                           timestamp_utc=T1)
    assert _values(gel) == [[""], ["siKD"]]
    # Without the rename, a new name is a new (empty) category.
    labbook.set_categories(project, gel.id, ["Other"], timestamp_utc=T1)
    assert _values(gel) == [[""], [""]]


def test_categories_validated_and_category_lanes():
    project = _project()
    gel = _gel(project, n_lanes=4, categories=["siRNA"])
    for n in (2, 4):
        labbook.set_lane_value(project, gel.id, n, "siRNA", "x", timestamp_utc=T1)
    assert labbook.category_lanes(gel, "siRNA") == [2, 4]
    n = len(project.operation_log)
    for bad in (["a", "A"], [" "]):
        with pytest.raises(ValueError):
            labbook.set_categories(project, gel.id, bad, timestamp_utc=T1)
    assert not labbook.set_categories(project, gel.id, ["siRNA"], timestamp_utc=T1)
    assert len(project.operation_log) == n


# ---------------------------------------------------------------------------
# Lanes
# ---------------------------------------------------------------------------

def test_resize_and_its_limits():
    project = _project()
    gel = _gel(project, n_lanes=10, categories=["siRNA"])
    labbook.set_lane_field(project, gel.id, 9, "sample", "HeLa", timestamp_utc=T1)
    assert labbook.lanes_with_content(gel, 9) == [9]
    assert labbook.resize_lanes(project, gel.id, 12, timestamp_utc=T1)
    assert len(gel.lanes) == 12 and gel.lanes[-1].values == [""]
    labbook.set_gel_link(project, "b1", None, gel.id, 2, 9, timestamp_utc=T1)
    n = len(project.operation_log)
    with pytest.raises(labbook.GelInUseError) as e:
        labbook.resize_lanes(project, gel.id, 8, timestamp_utc=T1)
    assert "blot b1 (lanes 2–9)" in str(e.value)
    assert len(gel.lanes) == 12 and len(project.operation_log) == n
    assert labbook.resize_lanes(project, gel.id, 9, timestamp_utc=T1)
    entry = project.operation_log[-1]
    assert entry.operation == "gel_lanes_resized" and len(entry.old_value) == 12
    assert len(entry.new_value) == 9 and entry.note == "12 -> 9 lanes"
    with pytest.raises(ValueError):
        labbook.resize_lanes(project, gel.id, 51, timestamp_utc=T1)


def test_one_entry_per_lane_edit():
    project = _project()
    gel = _gel(project, categories=["siRNA"])
    n = len(project.operation_log)
    assert labbook.set_lane_field(project, gel.id, 3, "sample", " HeLa #3 ", timestamp_utc=T1)
    assert labbook.set_lane_value(project, gel.id, 3, "siRNA", "siKD1", timestamp_utc=T1)
    assert labbook.set_lane_field(project, gel.id, 3, "volume_ul", "15", timestamp_utc=T1)
    assert labbook.set_lane_field(project, gel.id, 3, "protein_ug", "20,5", timestamp_utc=T1)
    assert not labbook.set_lane_field(project, gel.id, 3, "sample", "HeLa #3", timestamp_utc=T1)
    assert _ops(project)[n:] == ["gel_lane_changed"] * 4
    lane = gel.lanes[2]
    assert (lane.sample, lane.values, lane.volume_ul, lane.protein_ug) == (
        "HeLa #3", ["siKD1"], 15.0, 20.5)
    entry = project.operation_log[-1]
    assert entry.field == f"lab_book.gels[{gel.id}].lanes[3]"
    assert entry.old_value["protein_ug"] is None and entry.new_value["protein_ug"] == 20.5


@pytest.mark.parametrize("bad", ["-1", "abc", "1e999", "nan"])
def test_amounts_must_be_numbers_of_zero_or_more(bad):
    project = _project()
    gel = _gel(project)
    n = len(project.operation_log)
    with pytest.raises(ValueError):
        labbook.set_lane_field(project, gel.id, 1, "volume_ul", bad, timestamp_utc=T1)
    assert len(project.operation_log) == n and gel.lanes[0].volume_ul is None


def test_ladder_defaults_to_the_linked_blots_marker_set_when_they_agree():
    project = _project()
    gel = _gel(project)
    labbook.set_gel_link(project, "b1", None, gel.id, timestamp_utc=T1)
    labbook.set_gel_link(project, "n1", None, gel.id, timestamp_utc=T1)
    assert labbook.set_lane_field(project, gel.id, 1, "ladder", True, timestamp_utc=T1)
    assert gel.lanes[0].marker_set_id == "ms1"          # both blots use ms1
    assert project.operation_log[-1].new_value["marker_set_id"] == "ms1"
    labbook.set_lane_field(project, gel.id, 1, "ladder", False, timestamp_utc=T1)
    assert gel.lanes[0].marker_set_id is None
    project.panel.blots[1].ladder.marker_set_id = "ms2"
    labbook.set_lane_field(project, gel.id, 1, "ladder", True, timestamp_utc=T1)
    assert gel.lanes[0].marker_set_id is None            # they differ: no default


def test_fill_down_is_one_entry():
    project = _project()
    gel = _gel(project, categories=["siRNA"])
    labbook.set_lane_value(project, gel.id, 3, "siRNA", "siKD1", timestamp_utc=T1)
    labbook.set_lane_value(project, gel.id, 5, "siRNA", "siKD1", timestamp_utc=T1)
    n = len(project.operation_log)
    assert labbook.fill_down(project, gel.id, [3, 4, 5, 6], category="siRNA", timestamp_utc=T2)
    assert _ops(project)[n:] == ["gel_lane_changed"]
    assert [lane.values[0] for lane in gel.lanes[2:6]] == ["siKD1"] * 4
    entry = project.operation_log[-1]
    assert entry.old_value["lanes"] == entry.new_value["lanes"] == [4, 6]
    assert entry.field == f"lab_book.gels[{gel.id}].lanes[4, 6]"
    assert entry.note == "fill down from lane 3: siRNA = 'siKD1', lanes 4, 6"
    assert not labbook.fill_down(project, gel.id, [3, 4], category="siRNA", timestamp_utc=T2)
    labbook.set_lane_field(project, gel.id, 1, "volume_ul", "15", timestamp_utc=T2)
    assert labbook.fill_down(project, gel.id, [1, 2, 3], field="volume_ul", timestamp_utc=T2)
    assert [lane.volume_ul for lane in gel.lanes[:3]] == [15.0] * 3
    assert project.operation_log[-1].field == f"lab_book.gels[{gel.id}].lanes[2–3]"


# ---------------------------------------------------------------------------
# Links: default range, validation, inheritance
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(("legend", "lanes", "expected"), [
    (10, 10, (1, 10)),        # the gel has the legend's N lanes
    (8, 10, (1, 8)),          # 1..min(N, gel lanes)
    (12, 10, (1, 10)),
    (None, 10, (1, 10)),      # no legend: the whole gel
])
def test_default_range(legend, lanes, expected):
    project = _project(legend)
    gel = _gel(project, n_lanes=lanes)
    assert labbook.default_range(project, gel) == expected
    labbook.set_gel_link(project, "b1", None, gel.id, timestamp_utc=T1)
    link = labbook.find_gel_link(project.lab_book, "b1", None)
    assert (link.first_lane, link.last_lane) == expected


def test_range_validated():
    project = _project()
    gel = _gel(project, n_lanes=10)
    n = len(project.operation_log)
    for first, last in ((0, 5), (5, 4), (2, 11)):
        with pytest.raises(ValueError):
            labbook.set_gel_link(project, "b1", None, gel.id, first, last, timestamp_utc=T1)
    assert len(project.operation_log) == n and project.lab_book.gel_links == []


def test_link_changes_one_entry_each():
    project = _project()
    gel = _gel(project)
    n = len(project.operation_log)
    assert labbook.set_gel_link(project, "b1", None, gel.id, 2, 9, timestamp_utc=T1)
    assert labbook.set_gel_link(project, "b1", None, gel.id, 2, 8, timestamp_utc=T1)
    assert not labbook.set_gel_link(project, "b1", None, gel.id, 2, 8, timestamp_utc=T1)
    assert labbook.set_gel_link(project, "b1", None, None, timestamp_utc=T1)
    assert _ops(project)[n:] == ["gel_link_changed"] * 3
    log = project.operation_log[n:]
    assert log[0].old_value is None and log[0].new_value["last_lane"] == 9
    assert log[1].old_value["last_lane"] == 9 and log[1].new_value["last_lane"] == 8
    assert log[2].new_value is None
    assert log[0].field == "lab_book.gel_links[b1]"
    assert verify_log_chain(project).status == "ok"


def test_channel_inherits_its_blots_link_unless_it_has_its_own():
    project = _project()
    gel = _gel(project)
    assert labbook.effective_gel_link(project, "n1", 0) == (None, False)
    labbook.set_gel_link(project, "n1", None, gel.id, 2, 9, timestamp_utc=T1)
    link, inherited = labbook.effective_gel_link(project, "n1", 1)
    assert inherited and (link.channel_index, link.first_lane) == (None, 2)
    labbook.set_gel_link(project, "n1", 1, gel.id, 3, 9, timestamp_utc=T1)
    link, inherited = labbook.effective_gel_link(project, "n1", 1)
    assert not inherited and link.first_lane == 3
    assert labbook.effective_gel_link(project, "n1", 0)[1]
    assert project.operation_log[-1].field == "lab_book.gel_links[n1/ch1]"


def test_duplicate_gel_links_never_picked():
    project = _project()
    gel = _gel(project)
    lb = project.lab_book
    lb.gel_links += [GelLink(blot_id="b1", gel_id=gel.id, first_lane=1, last_lane=8),
                     GelLink(blot_id="b1", gel_id=gel.id, first_lane=2, last_lane=9)]
    with pytest.raises(labbook.DuplicateKeyError) as e:
        labbook.find_gel_link(lb, "b1", None)
    assert "2 gel links for b1" in str(e.value)
    n = len(project.operation_log)
    with pytest.raises(labbook.DuplicateKeyError):
        labbook.set_gel_link(project, "b1", None, gel.id, 1, 5, timestamp_utc=T1)
    assert len(project.operation_log) == n
    removed = labbook.remove_gel_link(project, "b1", None, 1, timestamp_utc=T1)
    assert removed.first_lane == 2
    entry = project.operation_log[-1]
    assert (entry.operation, entry.new_value) == ("gel_link_changed", None)
    assert entry.note == "Duplicate key: removed record 2 of 2."


def test_renumbering_remaps_gel_links():
    blot = _blot("n1", nir=True)
    blot.channels = [BlotChannel(asset_sha256=c * 64, channel_index=i)
                     for c, i in (("b", 1), ("c", 1), ("d", 3))]
    project = make_project([blot])
    gel = labbook.add_gel(project, timestamp_utc=T0)
    labbook.set_gel_link(project, "n1", 3, gel.id, 2, 9, timestamp_utc=T0)
    labbook.set_gel_link(project, "n1", None, gel.id, 1, 8, timestamp_utc=T0)
    old, new = blot.renumber_channels_in_file_order()
    assert labbook.remap_channel_links(project, "n1", old, new, timestamp_utc=T1)
    assert labbook.find_gel_link(project.lab_book, "n1", 2).first_lane == 2
    assert labbook.find_gel_link(project.lab_book, "n1", None).first_lane == 1
    assert "GelLink ch3 -> ch2" in project.operation_log[-1].note


# ---------------------------------------------------------------------------
# Amounts, warnings
# ---------------------------------------------------------------------------

def test_amount_summary():
    project = _project()
    gel = _gel(project, n_lanes=6)
    assert labbook.amount_summary(gel, 2, 4) == "Not set in the plan (lanes 2–4)"
    for n in (2, 3, 4):
        labbook.set_lane_field(project, gel.id, n, "volume_ul", "15", timestamp_utc=T1)
    assert labbook.amount_summary(gel, 2, 4) == "15 µL, lanes 2–4"
    for n in (2, 3, 4):
        labbook.set_lane_field(project, gel.id, n, "protein_ug", "20", timestamp_utc=T1)
    assert labbook.amount_summary(gel, 2, 4) == "20 µg, lanes 2–4"     # protein wins
    labbook.set_lane_field(project, gel.id, 4, "protein_ug", "10", timestamp_utc=T1)
    labbook.set_lane_field(project, gel.id, 1, "ladder", True, timestamp_utc=T1)
    assert labbook.amount_summary(gel, 1, 4) == (
        "lane 2: 20 µg · lane 3: 20 µg · lane 4: 10 µg · lane 1: ladder")
    assert labbook.amount_summary(gel, 3, 3) == "20 µg, lane 3"


def test_lane_count_warning():
    project = _project(8)
    link = GelLink(blot_id="b1", gel_id="g", first_lane=2, last_lane=8)
    assert labbook.lane_count_warning(project, link) == (
        "The figure shows 8 lanes, the range covers 7.")
    link.last_lane = 9
    assert labbook.lane_count_warning(project, link) is None
    assert labbook.lane_count_warning(_project(None), link) is None


def test_marker_set_warnings_report_never_change():
    project = _project()
    project.marker_sets = [MarkerSet(id="ms1", name="PageRuler Plus", bands=[]),
                           MarkerSet(id="ms2", name="Precision Plus", bands=[])]
    gel = _gel(project)
    labbook.set_gel_link(project, "b1", None, gel.id, timestamp_utc=T1)
    labbook.set_lane_field(project, gel.id, 1, "ladder", True, timestamp_utc=T1)
    assert labbook.marker_set_warnings(project, gel) == []
    labbook.set_lane_field(project, gel.id, 1, "marker_set_id", "ms2", timestamp_utc=T1)
    blot = project.panel.blots[0]
    blot.overlay_ladder = OverlayLadder(marker_set_id="ms1")
    before = blot.model_dump()
    assert labbook.marker_set_warnings(project, gel) == [
        "Lane 1 is Precision Plus, but blot b1's ladder uses PageRuler Plus.",
        "Lane 1 is Precision Plus, but blot b1's overlay ladder uses PageRuler Plus.",
    ]
    assert labbook.marker_set_warnings(project, gel, blot_id="n1") == []
    assert blot.model_dump() == before and gel.lanes[0].marker_set_id == "ms2"


# ---------------------------------------------------------------------------
# The figure is untouched
# ---------------------------------------------------------------------------

def test_render_key_unchanged_by_every_plan_and_link_operation(tmp_path):
    project = _project()
    key = render_key(project, tmp_path)
    gel = _gel(project, categories=["siRNA"])
    project.lab_book.methods.append(MethodPreset(id="meth_g", kind="gel", name="Bis-Tris"))
    labbook.rename_gel(project, gel.id, "Gel A", timestamp_utc=T1)
    labbook.set_gel_preset(project, gel.id, "meth_g", timestamp_utc=T1)
    labbook.set_categories(project, gel.id, ["Drug", "Dose"], renames={"siRNA": "Drug"},
                           timestamp_utc=T1)
    labbook.resize_lanes(project, gel.id, 12, timestamp_utc=T1)
    labbook.set_lane_field(project, gel.id, 1, "ladder", True, timestamp_utc=T1)
    labbook.set_lane_field(project, gel.id, 2, "sample", "HeLa", timestamp_utc=T1)
    labbook.set_lane_value(project, gel.id, 2, "Drug", "DMSO", timestamp_utc=T1)
    labbook.fill_down(project, gel.id, [2, 3, 4], category="Drug", timestamp_utc=T1)
    labbook.set_gel_link(project, "b1", None, gel.id, timestamp_utc=T1)
    labbook.set_gel_link(project, "n1", 1, gel.id, 2, 9, timestamp_utc=T1)
    labbook.set_gel_link(project, "b1", None, gel.id, 2, 9, timestamp_utc=T1)
    labbook.set_gel_link(project, "b1", None, None, timestamp_utc=T1)
    labbook.set_gel_link(project, "n1", 1, None, timestamp_utc=T1)
    labbook.remove_gel(project, gel.id, timestamp_utc=T2)
    assert render_key(project, tmp_path) == key
    assert verify_log_chain(project).status == "ok"
