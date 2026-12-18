# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only

"""The loading order on original-data pages, Qt-free: the text a figure row
gets for the export's lane-label choice, built only from integrity-report
records (the lab_book section's figure_rows and gels), never from the
project.

  figure_legend  (A, the default) the figure's legend only, as in 1.5.0;
  x_marks        (B) the legend, plus the gel's other lanes marked X
                 ("Gel 1, lanes 1–2 and 9–10: X (not in the figure)");
  figure_lanes   (C) the loading plan of the linked lanes, as text;
  all_lanes      (D) the whole loading order, the figure's lanes in [ ].

Lane positions outside the crop are unknown, so B, C and D are text lines,
never drawn on the image; the drawn legend stays. Rows without a gel link
(or whose gel is missing) get nothing. Lane notes and lab-book notes are
never printed."""

from __future__ import annotations

from typing import Any

FIGURE_LEGEND = "figure_legend"
X_MARKS = "x_marks"
FIGURE_LANES = "figure_lanes"
ALL_LANES = "all_lanes"
CHOICES = (FIGURE_LEGEND, X_MARKS, FIGURE_LANES, ALL_LANES)

CHOICE_LABELS = {
    FIGURE_LEGEND: "Figure legend (figure lanes only)",
    X_MARKS: "Figure legend + other gel lanes marked X",
    FIGURE_LANES: "Loading plan, figure lanes only",
    ALL_LANES: "Loading plan, all gel lanes",
}

PLOS_HINT = (f"PLOS asks for lanes not in the figure to be marked with an X: "
             f"“{CHOICE_LABELS[X_MARKS]}” does that.")


def _num(value: float) -> str:
    return format(float(value), "g")


def _join(items: list[str]) -> str:
    """"a", "a and b", "a, b and c"."""
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def _runs(numbers: list[int]) -> list[str]:
    out, i = [], 0
    while i < len(numbers):
        j = i
        while j + 1 < len(numbers) and numbers[j + 1] == numbers[j] + 1:
            j += 1
        out.append(str(numbers[i]) if i == j else f"{numbers[i]}–{numbers[j]}")
        i = j + 1
    return out


def lanes_phrase(numbers: list[int]) -> str:
    """"lane 3", "lanes 1–2 and 9–10"."""
    runs = _runs(sorted(numbers))
    plural = len(numbers) > 1
    return f"lane{'s' if plural else ''} {_join(runs)}"


def lane_identity(lane: dict[str, Any]) -> str:
    """A lane of a report gel record as text: its sample, else its category
    values; then the protein and volume loaded when set. "ladder" for a
    ladder lane, "empty" for a lane with nothing. Never its note."""
    sample = str(lane.get("sample") or "").strip()
    if lane.get("ladder"):
        return f"ladder ({sample})" if sample else "ladder"
    identity = sample or ", ".join(v.strip() for v in lane.get("values") or [] if str(v).strip())
    parts = [identity] if identity else []
    if lane.get("protein_ug") is not None:
        parts.append(f"{_num(lane['protein_ug'])} µg")
    if lane.get("volume_ul") is not None:
        parts.append(f"{_num(lane['volume_ul'])} µL")
    return ", ".join(parts) or "empty"


def gel_name(gel: dict[str, Any]) -> str:
    return str(gel.get("name") or gel.get("gel_id"))


def row_line(choice: str, link: dict[str, Any] | None, gel: dict[str, Any] | None) -> str | None:
    """The line a figure row gets (link: its report figure_rows gel_link;
    gel: the report gel record), or None (choice A, no link, gel missing)."""
    if choice == FIGURE_LEGEND or link is None or gel is None:
        return None
    lanes = gel.get("lanes") or []
    first, last = int(link["first_lane"]), int(link["last_lane"])
    in_figure = range(first, last + 1)
    name = gel_name(gel)
    if choice == X_MARKS:
        others = [n for n in range(1, len(lanes) + 1) if n not in in_figure]
        if not others:
            return f"{name}: all {len(lanes)} lanes are in the figure."
        return f"{name}, {lanes_phrase(others)}: X (not in the figure)"
    if choice == FIGURE_LANES:
        items = [f"{n} {lane_identity(lanes[n - 1])}" for n in in_figure if n <= len(lanes)]
        return (f"Loading plan, {name}, {lanes_phrase(list(in_figure))} (in the figure): "
                + " · ".join(items))
    if choice == ALL_LANES:
        items = [(f"[{n}]" if n in in_figure else str(n)) + f" {lane_identity(lane)}"
                 for n, lane in enumerate(lanes, start=1)]
        return f"Loading order, {name} (lanes in the figure in [ ]): " + " · ".join(items)
    raise ValueError(f"Unknown lane-label choice: {choice!r}")


def figure_row_records(report: dict[str, Any]) -> list[dict[str, Any]]:
    """The report's lab_book figure_rows ([] without a lab book)."""
    section = report.get("lab_book") or {}
    return list(section.get("figure_rows") or []) if section.get("present") else []


def report_gel(report: dict[str, Any], gel_id: str | None) -> dict[str, Any] | None:
    section = report.get("lab_book") or {}
    return next((g for g in section.get("gels") or [] if g.get("gel_id") == gel_id), None)


def cover_lines(choice: str, report: dict[str, Any]) -> list[str]:
    """The cover's "Loading plans" lines: per gel and range, the rows that
    use it ([] for choice A or without a linked row)."""
    if choice == FIGURE_LEGEND:
        return []
    groups: dict[tuple, list[str]] = {}
    for rec in figure_row_records(report):
        link = rec.get("gel_link")
        if link is None or report_gel(report, link["gel_id"]) is None:
            continue
        key = (link["gel_id"], link["first_lane"], link["last_lane"])
        where = f"row {rec['row']}"
        if rec.get("channel_index") is not None:
            where += f" (ch{rec['channel_index']}" + (", the blot's link)" if rec.get("inherited")
                                                      else ")")
        groups.setdefault(key, []).append(where)
    return [f"{gel_name(report_gel(report, gel_id))}, {lanes_phrase(list(range(a, b + 1)))}: "
            + ", ".join(rows) for (gel_id, a, b), rows in groups.items()]


def on_pages_value(choice: str, linked: list[bool]) -> tuple[str, bool]:
    """(OnPages.loading_order, not on every row): "none" for choice A or
    without a linked figure row."""
    if choice == FIGURE_LEGEND or not any(linked):
        return "none", False
    return choice, not all(linked)
