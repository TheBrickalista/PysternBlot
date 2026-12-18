# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only

"""Reordering legend rows within their zone (upper among upper, lower among
lower), Qt-free. One move is one log entry, legend_rows_reordered; the
rows keep their cells, groups, fonts and labels. A move that changes the
row the figure's lanes follow, or loses a group link (a Group # that
labelled cells of another row, as render places it), is allowed and
described in amber notes; the group warnings also go in the entry's note.
Stored lab-book rows (GelLink.legend_rows) of the zone follow their rows,
recorded in the same entry."""

from __future__ import annotations

from dataclasses import dataclass

from . import labbook
from .legend_layout import _padded, compute_upper_legend_layout
from .logchain import append_log_entry
from .models import LegendRowRef, OperationLogEntry, Project

LEGEND_ROWS_REORDERED = "legend_rows_reordered"
ZONES = ("upper", "lower")


def moved(n: int, src: int, dst: int) -> list[int]:
    """The new order as old indices: row src moved to index dst."""
    order = list(range(n))
    order.insert(dst, order.pop(src))
    return order


def drop_index(src: int, gap: int) -> int:
    """The final index of row src dropped into gap (0..n: before row gap)."""
    return gap - 1 if gap > src else gap


@dataclass(frozen=True)
class _Link:
    row: object         # the labelling upper row
    group: int
    kind: str           # "parent" (cells of the row below) or "lane"
    target: object      # the row whose cells it labels
    first: int
    last: int


def _lane_row(legend):
    pos = labbook.lane_reference_row(legend)
    return None if pos is None else getattr(legend, f"{pos[0]}_rows")[pos[1]]


def group_links(legend) -> dict[tuple, _Link]:
    """The group links of the upper rows, as render lays them out
    (legend_layout.compute_upper_legend_layout): each Group # of an upper row
    that takes its extent from the Parent # cells of the row below, or from
    a lane group of the lane-reference row. Keyed by row identity."""
    upper = legend.upper_rows
    lane_row = _lane_row(legend)
    if not upper or lane_row is None:
        return {}
    layout = compute_upper_legend_layout(upper, lane_row, 0.0, 1.0)
    out = {}
    for k, (row, row_layout) in enumerate(zip(upper, layout.rows)):
        ids = _padded(row.cell_groups, len(row.cells or []))
        for i, source in enumerate(row_layout.sources):
            if source is None:
                continue
            kind, first, last = source
            target = upper[k + 1] if kind == "parent" else lane_row
            out[(id(row), ids[i], kind, id(target))] = _Link(row, ids[i], kind, target,
                                                             first, last)
    return out


def _position(legend, row) -> tuple[str, int]:
    for zone in ZONES:
        for i, r in enumerate(getattr(legend, f"{zone}_rows")):
            if r is row:
                return zone, i
    raise ValueError("row not in the legend")


def _lost_text(legend, link: _Link) -> str:
    what = labbook.describe_row(legend, _position(legend, link.row))
    target = labbook.describe_row(legend, _position(legend, link.target))
    if link.kind == "parent":
        return f"Group {link.group} of {what} no longer labels {target} (Parent # {link.group})."
    lanes = (f"lane {link.first + 1}" if link.first == link.last
             else f"lanes {link.first + 1}–{link.last + 1}")
    return f"Group {link.group} of {what} no longer labels {lanes} of {target}."


@dataclass(frozen=True)
class ReorderResult:
    zone: str
    order: tuple[int, ...]              # the new order, as old indices
    lane_note: str | None               # "The figure's lanes now follow …"
    group_warnings: tuple[str, ...]     # lost group links

    @property
    def notes(self) -> tuple[str, ...]:
        return ((self.lane_note,) if self.lane_note else ()) + self.group_warnings


def _ref(ref) -> tuple[str, int]:
    return (ref["zone"], ref["index"]) if isinstance(ref, dict) else (ref.zone, ref.index)


def _stored_rows(project: Project, zone: str) -> dict[str, dict]:
    """{probe key: {category: {zone, index}}} of the gel links storing a row
    of zone."""
    lab_book = project.lab_book
    out = {}
    for link in (lab_book.gel_links if lab_book is not None else []):
        rows = {key: {"zone": z, "index": i}
                for key, (z, i) in ((k, _ref(r)) for k, r in link.legend_rows.items())
                if z == zone}
        if rows:
            out[labbook.probe_key(link.blot_id, link.channel_index)] = rows
    return out


def reorder_legend_rows(project: Project, zone: str, src: int, dst: int, *,
                        timestamp_utc: str) -> ReorderResult | None:
    """Move row src of zone to index dst, logged as one legend_rows_reordered
    entry (old and new order, as old indices, with the rows' left labels;
    plus "gel_link_rows" when stored lab-book rows follow). None, and
    nothing logged, when the row stays where it is."""
    if zone not in ZONES:
        raise ValueError(f"No such zone: {zone!r}.")
    legend = project.panel.legend
    rows = getattr(legend, f"{zone}_rows")
    n = len(rows)
    if not (0 <= src < n and 0 <= dst < n):
        raise ValueError(f"No row {src + 1} or {dst + 1} among the {zone} rows.")
    if src == dst:
        return None
    order = moved(n, src, dst)
    links_before = group_links(legend)
    lane_before = _lane_row(legend)
    stored_before = _stored_rows(project, zone)
    labels = [r.left or "" for r in rows]

    rows[:] = [rows[i] for i in order]
    new_index = {old: new for new, old in enumerate(order)}
    for link in (project.lab_book.gel_links if project.lab_book is not None else []):
        refs = {key: _ref(ref) for key, ref in link.legend_rows.items()}
        if any(z == zone for z, _i in refs.values()):
            link.legend_rows = {
                key: LegendRowRef(zone=z, index=new_index.get(i, i) if z == zone else i)
                for key, (z, i) in refs.items()}

    links_after = group_links(legend)
    warnings = tuple(_lost_text(legend, link) for key, link in links_before.items()
                     if key not in links_after)
    lane_after = _lane_row(legend)
    lane_note = None
    if lane_after is not None and lane_after is not lane_before:
        lane_note = ("The figure's lanes now follow "
                     f"{labbook.describe_row(legend, labbook.lane_reference_row(legend))}.")

    old_value = {"order": list(range(n)), "left": labels}
    new_value = {"order": order, "left": [labels[i] for i in order]}
    if stored_before:
        old_value["gel_link_rows"] = stored_before
        new_value["gel_link_rows"] = _stored_rows(project, zone)
    append_log_entry(project, OperationLogEntry(
        timestamp_utc=timestamp_utc, operation=LEGEND_ROWS_REORDERED, target_type="project",
        target_id=project.project.id, field=f"panel.legend.{zone}_rows",
        old_value=old_value, new_value=new_value,
        note=" ".join(warnings) or None))
    return ReorderResult(zone, tuple(order), lane_note, warnings)
