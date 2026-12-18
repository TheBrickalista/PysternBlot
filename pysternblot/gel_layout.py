# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, version 3 of the License.

"""Layout of the gel mock-up (ui/gel_mockup.py), Qt-free so it is tested
on its own: where each well, lane number and bracket goes, and what a
point hits. Lanes are numbered from 1, as on the bench."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

MARGIN = 10.0
NUMBER_H = 16.0
WELL_H = 46.0
GAP = 4.0
BRACKET_ROW_H = 22.0
MAX_LANE_W = 64.0
MIN_LANE_W = 14.0
HANDLE = 6.0          # how close to a bracket end a press must be to grab it


@dataclass(frozen=True)
class Rect:
    x: float
    y: float
    w: float
    h: float

    @property
    def right(self) -> float:
        return self.x + self.w

    @property
    def bottom(self) -> float:
        return self.y + self.h

    def contains(self, x: float, y: float) -> bool:
        return self.x <= x <= self.right and self.y <= y <= self.bottom


@dataclass(frozen=True)
class Bracket:
    key: Any                 # (blot_id, channel_index), as given
    label: str
    first: int
    last: int
    row: int                 # 0 = just under the wells
    x0: float
    x1: float
    y: float


@dataclass
class GelLayout:
    n_lanes: int
    lane_w: float
    wells: list[Rect] = field(default_factory=list)
    numbers: list[tuple[float, float]] = field(default_factory=list)   # text centres
    brackets: list[Bracket] = field(default_factory=list)
    width: float = 0.0
    height: float = 0.0


def _rows(spans: list[tuple[int, int]]) -> list[int]:
    """A row per span, so that spans sharing a row never share a lane
    (greedy, in order of first lane)."""
    order = sorted(range(len(spans)), key=lambda i: (spans[i][0], spans[i][1]))
    row_end: list[int] = []
    rows = [0] * len(spans)
    for i in order:
        first, last = spans[i]
        for r, end in enumerate(row_end):
            if end < first:
                rows[i], row_end[r] = r, last
                break
        else:
            rows[i] = len(row_end)
            row_end.append(last)
    return rows


def layout(n_lanes: int, width: float, brackets: list[tuple[Any, str, int, int]] = ()) -> GelLayout:
    """Wells side by side (each at most MAX_LANE_W wide, at least
    MIN_LANE_W), lane numbers above, then one bracket per (key, label,
    first, last), stacked in rows where ranges overlap."""
    n_lanes = max(1, int(n_lanes))
    lane_w = max(MIN_LANE_W, min(MAX_LANE_W, (width - 2 * MARGIN) / n_lanes))
    lay = GelLayout(n_lanes=n_lanes, lane_w=lane_w)
    well_y = MARGIN + NUMBER_H
    for i in range(n_lanes):
        x = MARGIN + i * lane_w
        lay.wells.append(Rect(x + GAP / 2, well_y, lane_w - GAP, WELL_H))
        lay.numbers.append((x + lane_w / 2, MARGIN + NUMBER_H / 2))
    spans = [(max(1, min(first, n_lanes)), max(1, min(last, n_lanes)))
             for _key, _label, first, last in brackets]
    rows = _rows(spans)
    top = well_y + WELL_H + GAP
    for (key, label, _first, _last), (first, last), row in zip(brackets, spans, rows, strict=True):
        lay.brackets.append(Bracket(
            key=key, label=label, first=first, last=last, row=row,
            x0=lay.wells[first - 1].x, x1=lay.wells[last - 1].right,
            y=top + row * BRACKET_ROW_H + BRACKET_ROW_H / 2))
    lay.width = 2 * MARGIN + n_lanes * lane_w
    lay.height = top + max(1, (max(rows) + 1) if rows else 1) * BRACKET_ROW_H + MARGIN
    return lay


def lane_at(lay: GelLayout, x: float, y: float) -> int | None:
    """The lane (from 1) whose well or number is at (x, y), else None."""
    for n, well in enumerate(lay.wells, start=1):
        column = Rect(well.x - GAP / 2, MARGIN, lay.lane_w, NUMBER_H + WELL_H)
        if column.contains(x, y):
            return n
    return None


def lane_for_x(lay: GelLayout, x: float) -> int:
    """The lane under x, clamped to 1..n (while dragging)."""
    n = int((x - MARGIN) // lay.lane_w) + 1
    return max(1, min(lay.n_lanes, n))


def bracket_end_at(lay: GelLayout, x: float, y: float) -> tuple[int, str] | None:
    """(bracket index, "first" or "last") if (x, y) is on a bracket's end."""
    for i, b in enumerate(lay.brackets):
        if abs(y - b.y) > BRACKET_ROW_H / 2:
            continue
        if abs(x - b.x0) <= HANDLE:
            return i, "first"
        if abs(x - b.x1) <= HANDLE:
            return i, "last"
    return None


def dragged_range(first: int, last: int, end: str, lane: int) -> tuple[int, int]:
    """The range while one end is dragged to lane: that end moves, never
    past the other."""
    if end == "first":
        return min(lane, last), last
    return first, max(lane, first)
