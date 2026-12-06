# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, version 3 of the License.

"""The membrane overlay's own display settings.

The overlay (blot.overlay_asset_sha256) is a different image from the blot,
with its own intensity range, so it has its own levels, gamma and invert in
blot.display.overlay_* (models.DisplaySettings). They are set once from
image_utils.overlay_auto_levels (at import, on the first editable open of an
older project, or with the Auto button) and stored; rendering only reads
them. Until they are stored (a read-only open), rendering uses the automatic
values, memoised here, without persisting them.

The background sample is the blot's crop, which always sits on the
membrane: ECL blots use blot.crop, NIR blots the given channel's crop, with
that image's rotation and flips (the crop is placed in the displayed image),
mapped back to raw overlay pixels.
"""

from __future__ import annotations

from collections import OrderedDict
from pathlib import Path
from typing import Any

from .image_utils import (
    get_bit_depth,
    load_image_as_uint16,
    overlay_auto_levels,
    overlay_region_in_original,
    tiff_is_min_is_white,
)
from .physical_scale import native_crop_size

FIELDS = ("overlay_levels_black", "overlay_levels_white", "overlay_levels_gamma", "overlay_invert")
_MEMO_SIZE = 32
_memo: OrderedDict[tuple, tuple[int, int, bool]] = OrderedDict()


def overlay_original(workspace_root: Path, sha256: str | None) -> Path | None:
    """assets/<sha>/original.*, or None."""
    if not sha256:
        return None
    folder = Path(workspace_root) / "assets" / sha256
    return next(iter(sorted(folder.glob("original.*"))), None) if folder.is_dir() else None


def overlay_bit_depth(workspace_root: Path, sha256: str | None) -> int:
    """8 for an 8-bit overlay source, else 16 (also when unknown)."""
    path = overlay_original(workspace_root, sha256)
    try:
        return 8 if path is not None and get_bit_depth(path) == 8 else 16
    except (OSError, ValueError):
        return 16


def _crop_in_display(project, blot, channel_index: int | None) -> tuple:
    """(x, y, w, h, rotation_deg, flip_h, flip_v): the crop rectangle in the
    displayed image and that image's transform."""
    channel = blot.resolve_channel(channel_index if channel_index is not None else 0)
    if channel is not None:
        display, index = channel.display, channel.channel_index
    else:
        display, index = blot.display, 0
    crop = blot.get_channel_crop(index)
    w, h = native_crop_size(project, blot)
    return (float(crop.x), float(crop.y), float(w), float(h),
            float(getattr(display, "rotation_deg", 0.0) or 0.0),
            bool(getattr(display, "flip_horizontal", False)),
            bool(getattr(display, "flip_vertical", False)))


def auto_levels(project, blot, workspace_root: Path,
                channel_index: int | None = None) -> tuple[int, int, bool] | None:
    """(black, white, invert) from overlay_auto_levels for blot's overlay,
    sampled at its crop; None if the overlay cannot be read."""
    path = overlay_original(workspace_root, getattr(blot, "overlay_asset_sha256", None))
    if path is None:
        return None
    try:
        arr = load_image_as_uint16(path)
    except Exception:          # noqa: BLE001 - any unreadable overlay: no levels
        return None
    try:
        x, y, w, h, rot, fh, fv = _crop_in_display(project, blot, channel_index)
        region = overlay_region_in_original(x, y, w, h, arr.shape, rot, fh, fv)
    except (AttributeError, TypeError, ValueError):
        region = None
    return overlay_auto_levels(arr, tiff_is_min_is_white(path), region)


def auto_display(project, blot, workspace_root: Path,
                 channel_index: int | None = None) -> dict[str, Any] | None:
    """The four stored fields as auto_levels sets them (gamma 1.0), or None."""
    levels = auto_levels(project, blot, workspace_root, channel_index)
    if levels is None:
        return None
    black, white, invert = levels
    return {"overlay_levels_black": black, "overlay_levels_white": white,
            "overlay_levels_gamma": 1.0, "overlay_invert": invert}


def record(display) -> dict[str, Any]:
    """The four fields of a DisplaySettings, as logged."""
    return {f: getattr(display, f, None) for f in FIELDS}


def is_initialised(display) -> bool:
    return (getattr(display, "overlay_levels_black", None) is not None
            and getattr(display, "overlay_levels_white", None) is not None
            and getattr(display, "overlay_invert", None) is not None)


def display_values(project, blot, workspace_root: Path,
                   channel_index: int | None = None) -> tuple[int, int, float, bool]:
    """(black, white, gamma, invert) to draw the overlay with: the stored
    fields, or (not initialised) the automatic levels, memoised by (overlay
    sha, crop region) and never persisted."""
    display = blot.display
    gamma = float(getattr(display, "overlay_levels_gamma", 1.0) or 1.0)
    if is_initialised(display):
        return (int(display.overlay_levels_black), int(display.overlay_levels_white),
                gamma, bool(display.overlay_invert))
    try:
        region = _crop_in_display(project, blot, channel_index)
    except (AttributeError, TypeError, ValueError):
        region = None
    key = (blot.overlay_asset_sha256, region)
    levels = _memo.get(key)
    if levels is None:
        levels = auto_levels(project, blot, workspace_root, channel_index) or (0, 65535, False)
        _memo[key] = levels
        while len(_memo) > _MEMO_SIZE:
            _memo.popitem(last=False)
    else:
        _memo.move_to_end(key)
    black, white, invert = levels
    return black, white, gamma, invert
