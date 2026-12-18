# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only

"""The figure's rows in stack order, Qt-free: render draws them, the
integrity report's lab_book section lists each row's gel link, and the
transparency pages follow them."""

from __future__ import annotations

from .models import Project


def render_rows(project: Project) -> list[tuple]:
    """(blot, channel|None) rows of the final figure, in stack order: only
    included blots; NIR blots give one row per included channel (sorted by
    channel_index), ECL blots one row (channel None)."""
    order = list(getattr(project.panel.layout, "order", []))
    blot_by_id = {b.id: b for b in project.panel.blots if b.included_in_final}
    ordered_blots = [blot_by_id[i] for i in order if i in blot_by_id] or list(blot_by_id.values())
    rows: list[tuple] = []
    for blot in ordered_blots:
        if blot.is_nir():
            for ch in sorted(blot.channels, key=lambda c: c.channel_index):
                if ch.included_in_final:
                    rows.append((blot, ch))
        else:
            rows.append((blot, None))
    return rows
