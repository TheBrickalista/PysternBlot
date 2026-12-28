# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, version 3 of the License.

"""
On-disk format migrations of project.json, applied to the raw JSON dict
before Pydantic validation.

Each step takes the dict at version N and returns it at version N + 1. A
project whose version is newer than PROJECT_FORMAT_VERSION is never
migrated, loaded or saved over: check_supported() refuses it.

Version history
---------------
0       Projects written before versioning (no ``project.format_version``).
0 -> 1  Only the version stamp is added; nothing else changes, so the step
        is not recorded in the operation log. A later step that changes
        data should be logged by the loader.
1 -> 2  panel.canvas (an optional final page size). Nothing changes on
        load. A project is saved at format 2 only while it has a canvas
        (required_format_version); without one it is saved at format 1, so
        an older PysternBlot still opens it, and refuses a project whose
        canvas it would draw at the wrong size.
2 -> 3  lab_book.attachments (files stored under assets/ but referenced
        only from the lab book). Nothing changes on load. Saved at format 3
        only while there are attachments, so 1.4 and 1.5 refuse such a
        project (and skip it in an archive) instead of dropping its files.

Within format 2, normalize_canvas() repairs a canvas written by the first
development build ({preset, width_mm, height_mm}: one exported page) or of a
shape this version does not recognise; project_from_dict() applies it for
every reader. See CanvasRepair.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

from .models import PROJECT_FORMAT_VERSION


class ProjectFormatTooNewError(ValueError):
    """project.json was written by a newer PysternBlot than this one."""

    def __init__(self, version: int, path: str | Path | None = None):
        self.version = version
        self.path = path
        where = f"{path}\n\n" if path else ""
        super().__init__(
            f"{where}This project was saved by a newer PysternBlot "
            f"(project format {version}; this version supports up to "
            f"{PROJECT_FORMAT_VERSION}). Please update PysternBlot to open it."
        )


def read_format_version(data: Any) -> int:
    """project.format_version of a raw project dict; 0 when absent."""
    meta = data.get("project") if isinstance(data, dict) else None
    value = meta.get("format_version", 0) if isinstance(meta, dict) else 0
    try:
        return int(value)
    except (TypeError, ValueError):
        # An unreadable stamp cannot be proven old: treat it as too new.
        return PROJECT_FORMAT_VERSION + 1


def check_supported(data: Any, path: str | Path | None = None) -> int:
    """Raise ProjectFormatTooNewError if data is newer than this app."""
    version = read_format_version(data)
    if version > PROJECT_FORMAT_VERSION:
        raise ProjectFormatTooNewError(version, path)
    return version


def _v0_to_v1(data: dict[str, Any]) -> dict[str, Any]:
    return data


def _v1_to_v2(data: dict[str, Any]) -> dict[str, Any]:
    return data


def _v2_to_v3(data: dict[str, Any]) -> dict[str, Any]:
    return data


MIGRATIONS: dict[int, Callable[[dict[str, Any]], dict[str, Any]]] = {
    0: _v0_to_v1,
    1: _v1_to_v2,
    2: _v2_to_v3,
}


def required_format_version(project: Any) -> int:
    """The lowest format that describes project: 3 with lab-book
    attachments, 2 with a canvas (or an unrecognised one kept on disk),
    else 1."""
    lab_book = getattr(project, "lab_book", None)
    if lab_book is not None and getattr(lab_book, "attachments", None):
        return 3
    panel = getattr(project, "panel", None)
    if getattr(panel, "canvas", None) is not None or unrecognized_canvas(project) is not None:
        return 2
    return 1


def migrate_project_dict(data: dict[str, Any]) -> tuple[dict[str, Any], int]:
    """Bring a raw project dict up to PROJECT_FORMAT_VERSION.

    Returns (migrated copy, original version). Versions at or above this
    app's are returned unchanged (the loader refuses newer ones)."""
    version = read_format_version(data)
    if version >= PROJECT_FORMAT_VERSION:
        return data, version
    out = copy.deepcopy(data)
    v = max(version, 0)
    while v < PROJECT_FORMAT_VERSION:
        out = MIGRATIONS[v](out)
        v += 1
    if isinstance(out.get("project"), dict):
        out["project"]["format_version"] = PROJECT_FORMAT_VERSION
    return out, version


# ---------------------------------------------------------------------------
# panel.canvas written by development builds
# ---------------------------------------------------------------------------

CONVERTED = "converted"
UNRECOGNIZED = "unrecognized"
CONVERSION_NOTE = "Canvas converted from the first dev format"
_FIRST_DEV_KEYS = {"preset", "width_mm", "height_mm"}


@dataclass
class CanvasRepair:
    """A panel.canvas that loading repaired.

    converted: the first development build's shape {preset, width_mm,
        height_mm} (the exported page). It becomes a page (the preset's width
        x maximum height, or the old size without a preset) with a fixed
        panel of the old size, so exports keep their size. old is the stored
        dict, new the converted one; one canvas_changed entry records it on
        the first save or logged operation (pending until then).
    unrecognized: any other shape. The canvas is None in memory (the figure
        is drawn without one) and old is saved back unchanged at
        panel.canvas until the user sets or removes the canvas."""
    kind: str
    old: Any
    new: Optional[dict] = None
    pending: bool = True


def _convert_first_dev(raw: dict) -> Optional[dict]:
    from .models import Canvas

    if not isinstance(raw, dict) or set(raw) - _FIRST_DEV_KEYS \
            or "width_mm" not in raw or "height_mm" not in raw:
        return None
    preset = raw.get("preset")
    try:
        width, height = float(raw["width_mm"]), float(raw["height_mm"])
        if preset is not None:
            page_w, page_h = float(preset["width_mm"]), float(preset["max_height_mm"])
        else:
            page_w, page_h = width, height
        canvas = Canvas.model_validate({
            "preset": preset, "page_width_mm": page_w, "page_height_mm": page_h,
            "panel_width_mm": width, "panel_height_mm": height,
        })
    except (KeyError, TypeError, ValueError):     # pydantic's ValidationError is a ValueError
        return None
    return canvas.model_dump()


def normalize_canvas(data: dict[str, Any]) -> tuple[dict[str, Any], Optional[CanvasRepair]]:
    """(data, repair): data with panel.canvas a valid current canvas or None,
    copied if anything changed; repair None when nothing was repaired."""
    from pydantic import ValidationError
    from .models import Canvas

    panel = data.get("panel") if isinstance(data, dict) else None
    if not isinstance(panel, dict) or panel.get("canvas") is None:
        return data, None
    raw = panel["canvas"]
    try:
        Canvas.model_validate(raw)
        return data, None
    except ValidationError:
        pass
    converted = _convert_first_dev(raw)
    out = copy.deepcopy(data)
    if converted is not None:
        out["panel"]["canvas"] = converted
        return out, CanvasRepair(CONVERTED, old=copy.deepcopy(raw), new=converted)
    out["panel"]["canvas"] = None
    return out, CanvasRepair(UNRECOGNIZED, old=copy.deepcopy(raw), pending=False)


def project_from_dict(data: dict[str, Any]):
    """A Project from a raw project.json dict (format already checked by
    check_supported): migrated, panel.canvas repaired (normalize_canvas, the
    repair kept on the project), validated. Every reader goes through here."""
    from .models import Project

    data, _old_version = migrate_project_dict(data)
    data, repair = normalize_canvas(data)
    project = Project.model_validate(data)
    project._canvas_repair = repair
    return project


def unrecognized_canvas(project: Any) -> Any:
    """The stored canvas this version does not recognise (kept on disk), or
    None."""
    repair = getattr(project, "_canvas_repair", None)
    return repair.old if repair is not None and repair.kind == UNRECOGNIZED else None


def take_pending_conversion(project: Any) -> Optional[CanvasRepair]:
    """The first-dev-format conversion still to be logged, marked as logged;
    None if there is none."""
    repair = getattr(project, "_canvas_repair", None)
    if repair is None or repair.kind != CONVERTED or not repair.pending:
        return None
    repair.pending = False
    return repair


def flush_canvas_conversion(project: Any, timestamp_utc: str) -> bool:
    """Append the pending conversion's canvas_changed entry (chained) to the
    project's log. True if one was appended."""
    repair = take_pending_conversion(project)
    if repair is None:
        return False
    from .logchain import chain_entry
    from .models import OperationLogEntry

    chain_entry(project, OperationLogEntry(
        timestamp_utc=timestamp_utc,
        operation="canvas_changed",
        target_type="panel",
        target_id=project.project.id,
        field="panel.canvas",
        old_value=repair.old,
        new_value=repair.new,
        note=CONVERSION_NOTE,
    ))
    return True
