# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only

"""The legend's group geometry, Qt-free: lane groups (derive_lane_groups),
contiguous runs, and the horizontal layout of the upper rows
(compute_upper_legend_layout), with where each grouped cell takes its
extent from (UpperRowLayout.sources). render draws with these; the Legend
tab, labbook and legend_order read them without importing Qt."""

from __future__ import annotations

from dataclasses import dataclass, field

from .models import LegendRow

UNDERLINE_GAP_PX = 40.0


def derive_lane_groups(
    cell_groups: list[int],
) -> tuple[dict[int, tuple[int, int]], set[int]]:
    """Given per-lane group ids (0 = ungrouped), return:
      spans  — {group_id: (start_lane, end_lane)} for valid groups
               (contiguous run of >=2 lanes sharing that id).
      errors — set of group_ids whose occurrences are non-contiguous.

    Rules:
      - id 0 is always ignored.
      - Contiguous run of exactly 1 lane: valid but not in spans, not in errors.
      - Contiguous run of >=2 lanes: in spans.
      - Non-contiguous occurrences: in errors, not in spans.
    """
    spans: dict[int, tuple[int, int]] = {}
    errors: set[int] = set()
    ids = {g for g in cell_groups if g != 0}
    for gid in ids:
        positions = [i for i, g in enumerate(cell_groups) if g == gid]
        contiguous = positions[-1] - positions[0] == len(positions) - 1
        if not contiguous:
            errors.add(gid)
        elif len(positions) >= 2:
            spans[gid] = (positions[0], positions[-1])
    return spans, errors

def _lane_geometry(lane_row: LegendRow, img_col_w: float):
    """(n_lanes, lane_w, spans, errors) of the lane-reference row."""
    n_lanes = max(1, len(lane_row.cells)) if lane_row.cells else 1
    lane_w = img_col_w / float(n_lanes)
    raw = list(getattr(lane_row, "cell_groups", []) or [])
    spans, errors = derive_lane_groups((raw + [0] * n_lanes)[:n_lanes])
    return n_lanes, lane_w, spans, errors


def _padded(ids, n: int) -> list[int]:
    return (list(ids or []) + [0] * n)[:n]

def _underline_segments(extents, runs, pad: float) -> list[tuple[float, float]]:
    """One (x1, x2) per run (a, b) spanning extents[a][0]..extents[b][1],
    shortened by `pad` on each side; skipped if too short to draw."""
    segments = []
    for a, b in runs:
        x1 = extents[a][0] + pad
        x2 = extents[b][1] - pad
        if x2 > x1 + 1.0:
            segments.append((x1, x2))
    return segments


@dataclass
class UpperRowLayout:
    centers: list[float]
    extents: list[tuple[float, float]]
    lane_underlines: list[tuple[float, float]] = field(default_factory=list)
    parent_underlines: list[tuple[float, float]] = field(default_factory=list)
    parent_errors: set[int] = field(default_factory=set)
    # Per cell, where a grouped cell takes its extent from: ("parent", a, b)
    # = cells a..b of the row below (their Parent #), ("lane", a, b) = lanes
    # a..b of the lane reference, None = its own slot (or a lane cell).
    sources: list[tuple[str, int, int] | None] = field(default_factory=list)


@dataclass
class UpperLegendLayout:
    rows: list[UpperRowLayout]
    lane_w: float


def _contiguous_runs(ids: list[int]) -> tuple[dict[int, tuple[int, int]], set[int]]:
    """Like derive_lane_groups, but single-cell runs count too: {id: (a, b)}
    for every non-zero id whose cells are contiguous, plus the ids that are not."""
    runs: dict[int, tuple[int, int]] = {}
    errors: set[int] = set()
    for gid in {g for g in ids if g != 0}:
        positions = [i for i, g in enumerate(ids) if g == gid]
        if positions[-1] - positions[0] == len(positions) - 1:
            runs[gid] = (positions[0], positions[-1])
        else:
            errors.add(gid)
    return runs, errors


def compute_upper_legend_layout(
    upper_rows: list[LegendRow],
    lane_ref: LegendRow,
    img_col_x: float,
    img_col_w: float,
    pad: float = UNDERLINE_GAP_PX / 2.0,
) -> UpperLegendLayout:
    """Horizontal layout of the upper legend rows (pure, no Qt).

    upper_rows is the chain top -> bottom. In upper-only mode the lane
    reference is upper_rows[-1] (part of the chain); in mixed mode it is
    lower_rows[0] (below the chain). Every cell gets an x-extent: a lane for
    lane-reference cells; otherwise, resolved bottom-up for id g in row k:
      1. row k+1 is a non-lane-ref row whose parent_groups has a contiguous
         run of g -> the union of those cells' extents;
      2. g is a lane group of the lane reference -> that lane span;
      3. otherwise the cell's even slot (own_step).
    With every parent_groups empty, step 1 never matches and the layout is
    exactly the two-level one.

    Underlines: lane-group underlines on the lane-reference row (unchanged),
    plus, for each non-lane-ref row with a row above, one underline per
    contiguous run of >= 2 cells sharing a parent id that the row above uses.
    """
    n_lanes, lane_w, spans, _lane_errors = _lane_geometry(lane_ref, img_col_w)
    lane_extents = [(img_col_x + i * lane_w, img_col_x + (i + 1) * lane_w) for i in range(n_lanes)]
    n_rows = len(upper_rows)
    rows: list[UpperRowLayout | None] = [None] * n_rows

    def is_lane_ref(k: int) -> bool:
        return upper_rows[k] is lane_ref

    def parent_runs(k: int):
        row = upper_rows[k]
        return _contiguous_runs(_padded(getattr(row, "parent_groups", []), len(row.cells or [])))

    for k in range(n_rows - 1, -1, -1):
        row = upper_rows[k]
        n_cells = len(row.cells or [])
        if is_lane_ref(k):
            centers = [img_col_x + (i + 0.5) * lane_w for i in range(n_cells)]
            extents = [(img_col_x + i * lane_w, img_col_x + (i + 1) * lane_w) for i in range(n_cells)]
            rows[k] = UpperRowLayout(
                centers, extents,
                lane_underlines=_underline_segments(lane_extents, spans.values(), pad) if spans else [],
            )
            continue

        below_runs: dict[int, tuple[int, int]] = {}
        if k + 1 < n_rows and not is_lane_ref(k + 1):
            below_runs, _ = parent_runs(k + 1)
        below = rows[k + 1] if k + 1 < n_rows else None

        ids = _padded(getattr(row, "cell_groups", []), n_cells)
        own_step = img_col_w / float(n_cells) if n_cells > 0 else img_col_w
        centers, extents, sources = [], [], []
        for i in range(n_cells):
            gid = ids[i]
            if gid != 0 and gid in below_runs and below is not None:
                a, b = below_runs[gid]
                sources.append(("parent", a, b))
                x0 = min(e[0] for e in below.extents[a:b + 1])
                x1 = max(e[1] for e in below.extents[a:b + 1])
                centers.append((x0 + x1) / 2.0)
                extents.append((x0, x1))
            elif gid != 0 and gid in spans:
                a, b = spans[gid]
                sources.append(("lane", a, b))
                centers.append(img_col_x + (a + b + 1) / 2.0 * lane_w)
                extents.append((img_col_x + a * lane_w, img_col_x + (b + 1) * lane_w))
            else:
                sources.append(None)
                centers.append(img_col_x + (i + 0.5) * own_step)
                extents.append((img_col_x + i * own_step, img_col_x + (i + 1) * own_step))
        rows[k] = UpperRowLayout(centers, extents, sources=sources)

    # Parent-level underlines and non-contiguous parent ids, now that every
    # row's extents are known.
    for k in range(1, n_rows):
        if is_lane_ref(k):
            continue
        runs, errors = parent_runs(k)
        rows[k].parent_errors = errors
        above = upper_rows[k - 1]
        used_above = {g for g in _padded(getattr(above, "cell_groups", []), len(above.cells or [])) if g != 0}
        multi = [run for gid, run in sorted(runs.items()) if run[1] > run[0] and gid in used_above]
        rows[k].parent_underlines = _underline_segments(rows[k].extents, multi, pad)

    return UpperLegendLayout(rows=rows, lane_w=lane_w)
