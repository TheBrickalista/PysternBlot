# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, version 3 of the License.

"""The live link with Pyblication: protocol v1, without Qt.

Specified in docs/live-link-protocol.md. This module holds what can be
checked without a window: the line framing and its limit, request
validation, the reply and event messages, the --canvas launch option, and
the key that tells whether the figure's render inputs changed. The local
socket server and the live preview are in ui/live_link.py.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from pathlib import Path
from typing import Any

from .models import Canvas, Project

PROTOCOL = 1
MAX_LINE_BYTES = 64 * 1024
COMMANDS = ("ping", "status", "keep")
KEEP_REASONS = ("read_only", "refused", "busy", "cancelled", "error")
EVENTS = ("closing", "read_only")
LINK_NAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
# Page sizes in --canvas match the catalog's to within this.
PAGE_TOLERANCE_MM = 0.01


# -- framing -------------------------------------------------------------------


def encode(message: dict) -> bytes:
    """One message: compact UTF-8 JSON and a newline."""
    return json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"


class LineTooLong(Exception):
    """A line passed MAX_LINE_BYTES before its newline."""


class LineBuffer:
    """Splits a byte stream into newline-terminated lines. feed() returns the
    complete lines (without the newline; empty lines dropped) and raises
    LineTooLong once the pending line, or a complete one, is longer than
    MAX_LINE_BYTES. The server then drops the connection."""

    def __init__(self, limit: int = MAX_LINE_BYTES):
        self._limit = limit
        self._pending = b""

    def feed(self, data: bytes) -> list[bytes]:
        self._pending += data
        *lines, self._pending = self._pending.split(b"\n")
        if len(self._pending) > self._limit or any(len(line) > self._limit for line in lines):
            self._pending = b""
            raise LineTooLong(f"a line is longer than {self._limit} bytes")
        return [line.rstrip(b"\r") for line in lines if line.strip()]


# -- messages -------------------------------------------------------------------


def reply(request_id: Any, **fields) -> dict:
    return {"v": PROTOCOL, "id": request_id, "ok": True, **fields}


def error_reply(request_id: Any, reason: str, detail: str, **fields) -> dict:
    return {"v": PROTOCOL, "id": request_id, "ok": False, "reason": reason,
            "detail": detail, **fields}


def event(name: str) -> dict:
    return {"v": PROTOCOL, "event": name}


def parse_request(line: bytes) -> tuple[dict | None, dict | None]:
    """(request, None) for a valid request, else (None, the error reply).

    A request is a JSON object {"v": 1, "id": n, "cmd": "ping"|"status"|
    "keep"}; n is an integer, echoed in the reply (null in the reply to a
    request whose id could not be read). Extra keys are ignored."""
    try:
        data = json.loads(line.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None, error_reply(None, "error", "not a JSON object in UTF-8")
    if not isinstance(data, dict):
        return None, error_reply(None, "error", "not a JSON object")
    request_id = data.get("id")
    if not isinstance(request_id, int) or isinstance(request_id, bool):
        return None, error_reply(None, "error", "id must be an integer")
    version = data.get("v")
    if version != PROTOCOL or isinstance(version, bool):
        return None, error_reply(request_id, "error",
                                 f"unsupported protocol version {version!r} (supported: {PROTOCOL})")
    cmd = data.get("cmd")
    if cmd not in COMMANDS:
        return None, error_reply(request_id, "error", f"unknown command {cmd!r}")
    return data, None


# -- --canvas -------------------------------------------------------------------

_CANVAS_KEYS = ("preset", "page_width_mm", "page_height_mm", "panel_width_mm", "panel_height_mm")


def _number(value: Any) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value))


def parse_canvas_option(text: str) -> tuple[dict | None, str | None]:
    """The --canvas JSON as a request dict, or (None, why not).

    Shape: {"preset": name | null, "page_width_mm", "page_height_mm",
    "panel_width_mm", "panel_height_mm": number | null}; every key is
    required, others are refused. Whether the preset exists and the page
    matches it is checked by resolve_canvas."""
    try:
        data = json.loads(text)
    except ValueError as e:
        return None, f"--canvas is not valid JSON ({e})."
    if not isinstance(data, dict):
        return None, "--canvas must be a JSON object."
    missing = [k for k in _CANVAS_KEYS if k not in data]
    if missing:
        return None, f"--canvas is missing {', '.join(missing)}."
    extra = sorted(set(data) - set(_CANVAS_KEYS))
    if extra:
        return None, f"--canvas has unknown keys: {', '.join(extra)}."
    if data["preset"] is not None and (not isinstance(data["preset"], str) or not data["preset"]):
        return None, "--canvas preset must be a preset name or null."
    for key in _CANVAS_KEYS[1:4]:
        if not _number(data[key]):
            return None, f"--canvas {key} must be a number."
    if data["panel_height_mm"] is not None and not _number(data["panel_height_mm"]):
        return None, "--canvas panel_height_mm must be a number or null."
    return {k: data[k] for k in _CANVAS_KEYS}, None


def resolve_canvas(request: dict, catalog=None) -> tuple[Canvas | None, str | None]:
    """The Canvas a --canvas request asks for, or (None, why it is not
    applied): an unknown preset, a page that is not the preset's (width x
    maximum height), or a size out of range. With a preset, the canvas keeps
    the catalog's rules as its snapshot, as the Canvas dialog does."""
    from pydantic import ValidationError

    preset = None
    name = request.get("preset")
    if name is not None:
        if catalog is None:
            from .journal_presets import load_catalog
            catalog = load_catalog()
        found = catalog.get(name)
        if found is None:
            return None, f"--canvas preset {name!r} is not in this version's catalog."
        page = (request["page_width_mm"], request["page_height_mm"])
        if (abs(page[0] - found.width_mm) > PAGE_TOLERANCE_MM
                or abs(page[1] - found.max_height_mm) > PAGE_TOLERANCE_MM):
            return None, (f"--canvas page {page[0]:g} × {page[1]:g} mm does not match preset "
                          f"{name!r} ({found.width_mm:g} × {found.max_height_mm:g} mm).")
        preset = found.snapshot()
    try:
        canvas = Canvas(
            preset=preset,
            page_width_mm=float(request["page_width_mm"]),
            page_height_mm=float(request["page_height_mm"]),
            panel_width_mm=float(request["panel_width_mm"]),
            panel_height_mm=(None if request["panel_height_mm"] is None
                             else float(request["panel_height_mm"])),
        )
    except ValidationError as e:
        problems = "; ".join(f"{'.'.join(map(str, err['loc']))}: {err['msg']}" for err in e.errors())
        return None, f"--canvas is out of range ({problems})."
    return canvas, None


def canvas_matches(current: Canvas | None, requested: Canvas) -> bool:
    """True if the project's canvas already is the requested one: same
    preset name, page size and panel size (the preset's rules, a snapshot
    of the day it was chosen, are not compared)."""
    if current is None:
        return False

    def key(c: Canvas):
        return (c.preset.name if c.preset is not None else None,
                c.page_width_mm, c.page_height_mm, c.panel_width_mm, c.panel_height_mm)
    return key(current) == key(requested)


# -- render inputs -------------------------------------------------------------------


def _file_digest(path: Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def render_key(project: Project, workspace_root: Path) -> str:
    """A digest of everything render.build_panel reads, so an unchanged key
    means an unchanged figure:

    - project.panel (style, blots with their crops, display, labels,
      ladders and channels, layout order, legend, crop template, reference
      pixel size, canvas);
    - project.assets (pixel-size metadata) and project.marker_sets (the
      overlay ladders' band labels);
    - the contents of each row's crop cache, assets/<sha>/preview_crop_*.tif
      (the original's sha256 stands for the original when a cache is
      missing; originals are stored under their own hash).

    Not the operation log or the project's metadata: logging an export or
    saving does not change the figure."""
    h = hashlib.sha256()
    inputs = project.model_dump(mode="json", include={"panel", "assets", "marker_sets"})
    h.update(json.dumps(inputs, sort_keys=True, separators=(",", ":")).encode("utf-8"))
    assets = Path(workspace_root) / "assets"
    for blot in project.panel.blots:
        if not blot.included_in_final:
            continue
        files = []
        if blot.is_nir():
            for ch in blot.channels:
                if ch.included_in_final:
                    files.append((ch.asset_sha256,
                                  f"preview_crop_{blot.id}_ch{ch.channel_index}.tif"))
        else:
            files.append((blot.asset_sha256, f"preview_crop_{blot.id}.tif"))
        for sha, name in files:
            digest = _file_digest(assets / sha / name)
            h.update(f"\n{sha}/{name}:{digest or 'original:' + sha}".encode())
    return h.hexdigest()
