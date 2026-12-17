# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only

"""The gel mock-up's layout maths (gel_layout.py, Qt-free)."""

from __future__ import annotations

import pytest

from pysternblot import gel_layout as gl


def test_wells_side_by_side_with_numbers_above():
    lay = gl.layout(10, 2 * gl.MARGIN + 10 * 50)
    assert lay.lane_w == 50 and len(lay.wells) == 10
    for i, well in enumerate(lay.wells):
        assert well.x == pytest.approx(gl.MARGIN + i * 50 + gl.GAP / 2)
        assert well.w == pytest.approx(50 - gl.GAP)
        cx, cy = lay.numbers[i]
        assert cx == pytest.approx(well.x + well.w / 2) and cy < well.y


def test_lane_width_bounded():
    assert gl.layout(2, 2000).lane_w == gl.MAX_LANE_W
    assert gl.layout(50, 300).lane_w == gl.MIN_LANE_W
    assert gl.layout(0, 600).n_lanes == 1


def test_brackets_span_their_lanes_and_stack_when_they_overlap():
    lay = gl.layout(10, 2 * gl.MARGIN + 10 * 50,
                    [("a", "A", 2, 9), ("b", "B", 3, 5), ("c", "C", 1, 1), ("d", "D", 10, 10)])
    rows = {b.key: b.row for b in lay.brackets}
    assert rows == {"a": 0, "b": 1, "c": 0, "d": 0}
    a = lay.brackets[0]
    assert a.x0 == lay.wells[1].x and a.x1 == lay.wells[8].right
    assert lay.brackets[1].y > a.y
    assert lay.height == pytest.approx(
        gl.MARGIN + gl.NUMBER_H + gl.WELL_H + gl.GAP + 2 * gl.BRACKET_ROW_H + gl.MARGIN)


def test_out_of_range_brackets_are_clamped():
    lay = gl.layout(4, 400, [("a", "A", 0, 9)])
    assert (lay.brackets[0].first, lay.brackets[0].last) == (1, 4)


def test_lane_at_and_lane_for_x():
    lay = gl.layout(10, 2 * gl.MARGIN + 10 * 50)
    well = lay.wells[3]
    assert gl.lane_at(lay, well.x + 5, well.y + 5) == 4
    assert gl.lane_at(lay, well.x + 5, lay.numbers[3][1]) == 4        # the number too
    assert gl.lane_at(lay, well.x + 5, well.bottom + 30) is None      # the bracket area
    assert gl.lane_for_x(lay, -100) == 1 and gl.lane_for_x(lay, 10_000) == 10
    assert gl.lane_for_x(lay, well.x + 1) == 4


def test_bracket_end_hit():
    lay = gl.layout(10, 2 * gl.MARGIN + 10 * 50, [("a", "A", 2, 9)])
    b = lay.brackets[0]
    assert gl.bracket_end_at(lay, b.x0 + 2, b.y) == (0, "first")
    assert gl.bracket_end_at(lay, b.x1 - 2, b.y + 3) == (0, "last")
    assert gl.bracket_end_at(lay, (b.x0 + b.x1) / 2, b.y) is None
    assert gl.bracket_end_at(lay, b.x0, b.y + gl.BRACKET_ROW_H) is None


@pytest.mark.parametrize(("end", "lane", "expected"), [
    ("first", 4, (4, 9)), ("first", 12, (9, 9)), ("last", 6, (2, 6)), ("last", 1, (2, 2)),
])
def test_dragged_range_never_crosses(end, lane, expected):
    assert gl.dragged_range(2, 9, end, lane) == expected
