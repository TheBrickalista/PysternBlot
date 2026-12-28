# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only

from __future__ import annotations

import functools
import html
import json
import numbers
import platform
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import numpy as np
from PIL import Image, UnidentifiedImageError

from . import __version__
from .image_utils import (
    detect_lossy_jpeg,
    get_bit_depth,
    get_source_bits,
    load_image_as_uint16,
    load_tiff_source,
    compute_saturation_stats,
    source_crop_window,
)
from .jsonsafe import dumps_strict
from .labbook import lab_book_report
from .logchain import verify_log_chain
from .migrations import unrecognized_canvas
from .physical_scale import blot_scale_record, native_crop_size, scale_warnings
from .models import Project, SaturationStats
from .storage import (
    CropRenderArgs,
    Workspace,
    crop_render_args,
    levels_clipping_counts,
    sha256_file,
)


# v5 (1.6.0): the lab_book section (labbook.lab_book_report); every v4 key
# is unchanged.
REPORT_SCHEMA = "pysternblot.integrity_report.v5"
DETAILED_REPORT_SCHEMA = "pysternblot.detailed_integrity_report.v5"


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


# --- Saturation reporting thresholds -----------------------------------------
# A single hot pixel from dust/fibre is common and harmless; a saturated band
# is a solid, contiguous region of clipped signal. 3x3 binary erosion of the
# saturation mask removes isolated specks and one-pixel-wide structures,
# leaving only solid regions. SATURATION_SOLID_PIXEL_THRESHOLD is the minimum
# number of eroded ("solid") pixels required before a report escalates from
# an informational note to an amber warning.
#
# 1 was chosen because a pixel that survives 3x3 erosion already has all 8
# neighbours saturated too — by construction that is no longer an isolated
# speck, it is the core of a real clipped region. Raise this if erosion alone
# proves too sensitive on real acquisition noise (e.g. clustered hot pixels
# from a dirty scanner glass that are not a genuine saturated band).
SATURATION_SOLID_PIXEL_THRESHOLD = 1


def _saturation_message(sat: dict[str, Any] | None) -> tuple[str, str]:
    """
    Classify a whole-image or crop-region SaturationStats dict.

    Returns (severity, message). severity is one of:
    "not_assessed" | "not_assessable" | "clean" | "dust" | "warning".

    None means "not assessed" (an asset imported by an earlier version) —
    it must never be reported as "clean". A non-None dict with
    assessable=False means "not assessable" — a float source has no fixed
    detector ceiling to test against, a different claim from "not assessed":
    this asset WAS actively evaluated, and the answer is that the question
    does not apply.
    """
    if sat is None:
        return "not_assessed", "Not assessed (imported by an earlier version)."

    if not sat.get("assessable", True):
        return (
            "not_assessable",
            "Not assessable (float source has no fixed detector ceiling to test against).",
        )

    saturated = sat["saturated_count"]
    solid = sat["solid_saturated_count"]

    if saturated == 0:
        return "clean", _no_saturation_text(sat)

    if solid < SATURATION_SOLID_PIXEL_THRESHOLD:
        return "dust", f"{saturated} isolated pixel(s) (no solid regions)."

    return "warning", f"{saturated} saturated pixel(s), {solid} in solid regions."


def _format_count(value: Any) -> str:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return str(value)
    return f"{int(value):,}" if float(value).is_integer() else f"{value:,}"


def _no_saturation_text(sat: dict[str, Any]) -> str:
    """No saturated pixel, said so with the evidence: "none (max 11,429 of
    65,535)", never a bare "None." that reads as missing data."""
    max_value, full_scale = sat.get("max_value"), sat.get("full_scale")
    if max_value is None:
        return "none"
    if full_scale is None:
        return f"none (max {_format_count(max_value)})"
    return f"none (max {_format_count(max_value)} of {_format_count(full_scale)})"


def _saturation_crop_message(sat: dict[str, Any] | None) -> tuple[str, str]:
    """Like _saturation_message, but a warning is worded to say the displayed
    panel itself — not just the source image — contains clipped signal."""
    severity, message = _saturation_message(sat)
    if severity == "warning":
        message = (
            f"Displayed panel contains clipped signal: {sat['saturated_count']} "
            f"saturated pixel(s) within the crop, {sat['solid_saturated_count']} "
            f"in solid regions."
        )
    return severity, message


def _asset_info(
    workspace: Workspace,
    project: Project,
    sha256: str,
    crop_args: CropRenderArgs | None = None,
    crop_rect: tuple[float, float, float, float] | None = None,
) -> dict[str, Any]:
    """
    crop_args, if given, are the renderer's arguments for the crop this
    asset is shown in (storage.crop_render_args): x/y/w/h in the rotated,
    flipped display frame, with that rotation and those flips. Crop-region
    saturation is then computed at report time on the SOURCE pixels under
    the displayed crop (image_utils.source_crop_window: the renderer's
    inverse transform, nearest neighbour, out-of-source fill excluded),
    since only whole-image saturation is a fixed fact recorded at import —
    crop-region saturation changes as the user re-crops, rotates or flips.

    crop_rect, (x, y, w, h) in source pixels, is the older form: an
    unrotated, unflipped window. Ignored when crop_args is given.
    """
    path = workspace.asset_original_file(sha256)
    asset = project.assets.get(sha256)

    # Guard: bit depth must always be read from the original asset, never a preview
    if "preview" in path.name:
        raise RuntimeError(
            f"Source bit depth must be read from the original asset, not a preview: {path}"
        )

    # Pillow's im.mode/im.size is the exact, unchanged path for every source
    # that already worked (uint8/uint16/etc.) — it is only bypassed when
    # Pillow cannot open the file at all (e.g. a tiled float16 TIFF), in
    # which case the same shared reader the loader uses supplies width/height.
    try:
        with Image.open(path) as im:
            mode = im.mode
            width, height = im.size
    except (UnidentifiedImageError, OSError):
        arr_for_shape, source_dtype = load_tiff_source(path)
        height, width = arr_for_shape.shape[:2]
        mode = source_dtype

    raw_depth = get_bit_depth(path)
    bit_depth = raw_depth if raw_depth > 0 else None
    sample_format = "float" if bit_depth == 32 else ("uint" if bit_depth else None)
    source_bits = get_source_bits(path)

    bit_depth_warning = (
        "8-bit image: limited dynamic range. Not recommended for quantification purposes. "
        "16-bit is recommended."
        if bit_depth == 8 else None
    )

    saturation = getattr(asset, "saturation", None) if asset else None
    float_display_scale = getattr(asset, "float_display_scale", None) if asset else None

    float_scale_warning = None
    if float_display_scale and float_display_scale.get("negative_clipped_count"):
        float_scale_warning = (
            f"{float_display_scale['negative_clipped_count']} negative pixel(s) clipped to 0 "
            f"when building the display representation (source min: "
            f"{float_display_scale.get('source_min')})."
        )

    # JPEG-coded stored originals: projects from before the import gate
    # (1.0.0-1.0.2) and assets from a .pbarchive import never passed it.
    lossy_jpeg = detect_lossy_jpeg(path)
    lossy_jpeg_warning = (
        f"The stored source image is JPEG-coded ({lossy_jpeg}): its intensities "
        f"carry lossy compression artefacts, so it is unsuitable for quantification."
        if lossy_jpeg else None
    )

    saturation_crop_region = None
    if crop_args is not None:
        geometry = crop_args.geometry
    elif crop_rect is not None:
        geometry = (0.0, False, False, *(int(round(v)) for v in crop_rect))
    else:
        geometry = None
    if geometry is not None and bit_depth is not None:
        if bit_depth == 32:
            # Float source: the bridged (display-only) uint16 array has a
            # pixel at 65535 by construction and must never be tested for
            # saturation. Compute from the true float array instead, and
            # the result is always not-assessable, same as the whole-image
            # record — this is a property of the source, not of the crop.
            arr, _source_dtype = load_tiff_source(path)
            values, valid = source_crop_window(arr, *geometry)
            finite = values[valid & np.isfinite(values)]
            crop_max = float(finite.max()) if finite.size else 0.0
            saturation_crop_region = SaturationStats(
                max_value=crop_max,
                total_pixels=int(np.count_nonzero(valid)),
                assessable=False,
            )
        else:
            arr = load_image_as_uint16(path)
            values, valid = source_crop_window(arr, *geometry)
            saturation_crop_region = compute_saturation_stats(values, bit_depth, valid=valid)

    return {
        "sha256": sha256,
        "stored_original_path": str(path),
        "stored_original_sha256_check": sha256_file(str(path)),
        "original_source_path": getattr(asset, "original_source_path", None) if asset else None,
        "filename": path.name,
        "image_mode": mode,
        "bit_depth": bit_depth,
        "bit_depth_warning": bit_depth_warning,
        "sample_format": sample_format,          # "uint" | "float" | None
        "source_bits": source_bits,               # true on-disk BitsPerSample; 16 for a float16 source
        "width_px": width,
        "height_px": height,
        "acquisition_metadata": getattr(asset, "acquisition_metadata", None) if asset else None,
        "saturation": saturation.model_dump() if saturation else None,
        "saturation_crop_region": (
            saturation_crop_region.model_dump() if saturation_crop_region else None
        ),
        "float_display_scale": float_display_scale,
        "float_scale_warning": float_scale_warning,
        "lossy_jpeg": lossy_jpeg,                 # None, or what detect_lossy_jpeg found
        "lossy_jpeg_warning": lossy_jpeg_warning,
    }


def _marker_set_name(project: Project, marker_set_id: str | None) -> str | None:
    if not marker_set_id:
        return None
    for ms in project.marker_sets:
        if ms.id == marker_set_id:
            return ms.name
    return None


def _gamma_warning(gamma: float) -> str | None:
    """The gamma disclosure sentence for one display, or None when linear."""
    _gamma = float(gamma)
    return (
        f"Nonlinear gamma adjustment applied (γ = {_gamma:.2f}). "
        f"This is a permitted display adjustment but MUST be disclosed in the figure "
        f"legend or Methods per journal image-integrity guidelines (e.g. Nature, JCB). "
        f"Not suitable for densitometric quantification."
        if abs(_gamma - 1.0) > 1e-3 else None
    )


def _crop_dict(crop) -> dict[str, Any]:
    return {
        "x": crop.x,
        "y": crop.y,
        "w": crop.w,
        "h": crop.h,
        "mode": crop.mode,
        "ladder_anchor": crop.ladder_anchor,
    }


def _channel_display_fields(display) -> dict[str, Any]:
    """
    The DisplaySettings fields of one NIR channel that change its rendered
    pixels (levels -> rotation -> flip -> crop, see
    Workspace.ensure_blot_crop_preview), plus auto_contrast, reported as the
    blot record always has. Per-channel display analysis (e.g. levels
    clipping) belongs here, so it appears in every channel record at once.
    """
    return {
        "levels": {
            "black": display.levels_black,
            "white": display.levels_white,
            "gamma": display.levels_gamma,
        },
        "invert": display.invert,
        "auto_contrast": display.auto_contrast,
        "rotation_deg": display.rotation_deg,
        "flip_horizontal": display.flip_horizontal,
        "flip_vertical": display.flip_vertical,
        "gamma_warning": _gamma_warning(display.levels_gamma),
    }


def _pct(fraction: float) -> str:
    if 0.0 < fraction < 0.001:
        return "< 0.1 %"
    return f"{fraction * 100:.1f} %"


def levels_clipping_warns(clipping: dict[str, Any] | None) -> bool:
    """The warning rule: solid displayed clipping on either side, with the
    same 3x3 erosion and the same threshold as source saturation."""
    if not clipping:
        return False
    return (
        clipping["white_solid_count"] >= SATURATION_SOLID_PIXEL_THRESHOLD
        or clipping["black_solid_count"] >= SATURATION_SOLID_PIXEL_THRESHOLD
    )


def levels_clipping_source_sentence(clipping: dict[str, Any]) -> str | None:
    """How many of the clipped displayed pixels were at full scale or at 0
    in the source, as a sentence; None for a float source or when nothing is
    clipped. Shared by the report warning and the live readout's tooltip."""
    full, zero = clipping["source_at_full_scale_count"], clipping["source_at_zero_count"]
    clipped = clipping["white_count"] + clipping["black_count"]
    if full is None or not clipped:
        return None
    subject = "Of this pixel" if clipped == 1 else "Of these pixels"
    verb = "was" if full == 1 else "were"
    return f"{subject}, {full:,} {verb} already at full scale and {zero:,} at zero in the source."


def levels_clipping_warning(clipping: dict[str, Any]) -> str | None:
    """The report sentence for a levels-clipping record, or None. States
    what the display shows (and what the source held there); never says why."""
    if not levels_clipping_warns(clipping):
        return None
    sides = []
    for side in ("white", "black"):
        n = clipping[f"{side}_count"]
        if not n:
            continue
        solid = (", including solid regions"
                 if clipping[f"{side}_solid_count"] >= SATURATION_SOLID_PIXEL_THRESHOLD else "")
        sides.append((side, n, clipping[f"{side}_fraction"], solid))
    (s1, n1, f1, solid1), rest = sides[0], sides[1:]
    text = f"{_pct(f1)} of the displayed crop ({n1:,} px) is pure {s1}{solid1}"
    for s2, n2, f2, solid2 in rest:
        text += f", and {_pct(f2)} ({n2:,} px) is pure {s2}{solid2}"
    text += "."
    source = levels_clipping_source_sentence(clipping)
    if source is None:
        text += " Source values are not assessable (float source)."
    else:
        text += f" {source}"
    return (text + " Some journals, such as Journal of Cell Science, do not accept "
            "high-contrast blot images.")


def _levels_clipping_record(workspace: Workspace, args: CropRenderArgs) -> dict[str, Any] | None:
    """Levels clipping of the crop as the figure shows it (the preview
    renderer's own output for these arguments), with the warning. None if
    the asset is not in the workspace (nothing to measure)."""
    try:
        path = workspace.asset_original_file(args.sha256)
    except FileNotFoundError:
        return None
    record = levels_clipping_counts(load_image_as_uint16(path), get_bit_depth(path), args)
    record["warning"] = levels_clipping_warning(record)
    return record


def _channel_record(workspace: Workspace, project: Project, blot, ch) -> dict[str, Any]:
    """
    One NIR channel, as rendered: its own asset, its EFFECTIVE crop (its own,
    or blot.crop as fallback) and its own display. The crop size actually cut
    is native_crop_size(project, blot) -- the same blot-level size the
    renderer and the preview cache use for every channel -- and crop-region
    saturation is computed on that region of the channel's own source.
    """
    eff = blot.get_channel_crop(ch.channel_index)
    native_w, native_h = native_crop_size(project, blot)
    args = crop_render_args(blot, project.panel, project=project, channel=ch)
    return {
        "channel_index": ch.channel_index,
        "wavelength_nm": ch.wavelength_nm,
        "filter_name": ch.filter_name,
        "channel_label": ch.channel_label,
        "fluorophore": ch.fluorophore,
        "antibody_name": ch.antibody_name,
        "protein_label": {
            "text": ch.protein_label.text,
            "font_size_pt": ch.protein_label.font_size_pt,
        },
        "included_in_final": ch.included_in_final,
        "crop_source": "channel" if ch.crop is not None else "blot_fallback",
        "crop": _crop_dict(eff),
        "native_crop_px": {"w": round(native_w), "h": round(native_h)},
        **_channel_display_fields(ch.display),
        "levels_clipping": _levels_clipping_record(workspace, args),
        "source_image": _asset_info(workspace, project, ch.asset_sha256, crop_args=args),
    }


def _blot_record(workspace: Workspace, project: Project, blot) -> dict[str, Any]:
    display = blot.display
    crop = blot.crop
    native_w, native_h = native_crop_size(project, blot)

    gamma_warning = _gamma_warning(display.levels_gamma)

    # For NIR blots, rendering uses per-channel display, not blot.display.
    # Inspect each channel's gamma independently so non-default channel gammas
    # are not silently missed.
    if getattr(blot, "is_nir", lambda: False)() and getattr(blot, "channels", None):
        nir_flagged = [
            f"ch{ch.channel_index} (γ={float(ch.display.levels_gamma):.2f})"
            for ch in blot.channels
            if abs(float(ch.display.levels_gamma) - 1.0) > 1e-3
        ]
        if nir_flagged:
            nir_msg = (
                f"Nonlinear gamma on NIR channel(s): {', '.join(nir_flagged)}. "
                f"Permitted but must be declared in figure legend/Methods "
                f"(Nature, JCB image-integrity guidelines)."
            )
            gamma_warning = f"{gamma_warning} {nir_msg}" if gamma_warning else nir_msg

    is_nir = getattr(blot, "is_nir", lambda: False)()
    # The ECL render path (blot's own asset, display and crop). For an NIR
    # blot this describes blot.display, which the figure does not render:
    # its levels clipping is null, the channel records carry the real ones.
    blot_args = crop_render_args(blot, project.panel, -1, project=project)
    record = {
        "blot_id": blot.id,
        "modality": blot.modality,
        "display_name": blot.display_name,
        "antibody_name": blot.antibody_name,
        "protein_label": {
            "text": blot.protein_label.text,
            "font_size_pt": blot.protein_label.font_size_pt,
        },
        "gamma_warning": gamma_warning,
        "source_image": _asset_info(workspace, project, blot.asset_sha256, crop_args=blot_args),
        "physical_scale": blot_scale_record(project, blot),
        "operations": {
            "crop": _crop_dict(crop),
            # The region actually cut: the shared template in this blot's
            # native pixels (as channel records' native_crop_px).
            "native_crop_px": {"w": round(native_w), "h": round(native_h)},
            "rotation_deg": display.rotation_deg,
            "flip_horizontal": display.flip_horizontal,
            "flip_vertical": display.flip_vertical,
            "levels": {
                "black": display.levels_black,
                "white": display.levels_white,
                "gamma": display.levels_gamma,
            },
            "invert": display.invert,
            "auto_contrast": display.auto_contrast,
            "levels_clipping": None if is_nir else _levels_clipping_record(workspace, blot_args),
        },
        "overlay": {
            "present": blot.overlay_asset_sha256 is not None,
            "asset": (
                _asset_info(workspace, project, blot.overlay_asset_sha256)
                if blot.overlay_asset_sha256
                else None
            ),
            "visible": display.overlay_visible,
            "alpha": display.overlay_alpha,
            # The overlay's own display (None: not yet stored).
            "levels": {
                "black": blot.display.overlay_levels_black,
                "white": blot.display.overlay_levels_white,
                "gamma": blot.display.overlay_levels_gamma,
            },
            "invert": blot.display.overlay_invert,
            "blend": "multiply",
        },
        "ladder": {
            "lane_index": blot.ladder.lane_index,
            "marker_set_id": blot.ladder.marker_set_id,
            "marker_set_name": _marker_set_name(project, blot.ladder.marker_set_id),
            "show_ticks": blot.ladder.show_ticks,
            "calibration_points": [
                {"y_px": p.y_px, "kda": p.kda}
                for p in blot.ladder.calibration_points
            ],
            "fit": blot.ladder.fit.model_dump() if blot.ladder.fit else None,
        },
        "overlay_ladder": (
            blot.overlay_ladder.model_dump()
            if getattr(blot, "overlay_ladder", None) is not None
            else None
        ),
        # One record per NIR channel, in model order; [] for ECL blots.
        "channels": (
            [_channel_record(workspace, project, blot, ch) for ch in blot.channels]
            if is_nir else []
        ),
    }

    return record


# Operations that record a file written by Pystern Blot, and the format to
# assume for entries logged before export_generated carried {"format": ...}.
_EXPORT_OPERATIONS = ("export_generated", "source_asset_exported")
_LEGACY_EXPORT_FORMATS = {
    "final_png": "png",
    "legend_zone_png": "png",
    "final_pdf": "pdf",
    "final_svg": "svg",
    "original_annotated_tiff": "tiff",
    "source_asset": "source",
}
EXPORT_STATUSES = ("ok", "changed", "missing", "unreadable", "not_recorded", "superseded", "listed")


def _resolved_path_key(path: str) -> str:
    try:
        return str(Path(path).expanduser().resolve(strict=False))
    except (OSError, RuntimeError, ValueError):
        return str(path)


def _current_file_hash(path: str, cache: dict) -> tuple[Optional[str], str]:
    """(sha256 or None, "present" | "missing" | "unreadable"); each distinct
    resolved path is hashed at most once per report."""
    key = _resolved_path_key(path)
    if key not in cache:
        p = Path(path).expanduser()
        if not p.is_file():
            cache[key] = (None, "missing")
        else:
            try:
                cache[key] = (sha256_file(str(p)), "present")
            except OSError:
                cache[key] = (None, "unreadable")
    return cache[key]


_CANVAS_EXPORT_KEYS = ("canvas", "panel", "scale", "images", "warnings", "png_dpi",
                       "canvas_unrecognized")


def collect_exports(project: Project) -> list[dict[str, Any]]:
    """One record per export_generated / source_asset_exported log entry, in
    log order, each re-verified against the file currently at its path.

    status:
      - "superseded": a later entry wrote the same (resolved) path; only the
        latest entry for a path is checked against the disk.
      - "not_recorded": no hash was recorded (exported by an earlier
        version); current_sha256 is still reported if the file exists.
      - "missing" / "unreadable": the file is not at the path / cannot be read.
      - "ok" / "changed": the file's current hash matches / differs.

    Malformed entries are skipped; this never raises.
    """
    candidates: list[dict[str, Any]] = []
    for index, entry in enumerate(getattr(project, "operation_log", []) or []):
        if entry.operation not in _EXPORT_OPERATIONS:
            continue
        value = entry.new_value
        if isinstance(value, dict):
            path = value.get("path")
            if not isinstance(path, str) or not path:
                continue
            fmt = value.get("format") if isinstance(value.get("format"), str) else None
            recorded = value.get("sha256") if isinstance(value.get("sha256"), str) else None
        elif isinstance(value, str) and value:
            path, fmt, recorded = value, None, None
        else:
            continue
        if fmt is None:
            fmt = _LEGACY_EXPORT_FORMATS.get(entry.field or "")
        if entry.operation == "source_asset_exported":
            # The source export copies the asset byte for byte and verifies
            # the copy, so the asset hash is the hash of the written file.
            recorded = entry.asset_sha256 if isinstance(entry.asset_sha256, str) else None
        rec = {
            "log_index": index,
            "operation": entry.operation,
            "field": entry.field,
            "format": fmt,
            "path": path,
            "timestamp_utc": entry.timestamp_utc,
            "target_id": entry.target_id,
            "asset_sha256": entry.asset_sha256,
            "recorded_sha256": recorded,
            "current_sha256": None,
            "status": None,
        }
        if isinstance(value, dict):
            # Canvas exports (export_mixin.canvas_provenance): the page and
            # panel they were made for, the image scale, each image's effective ppi and
            # the warnings active then. Absent from other exports.
            for key in _CANVAS_EXPORT_KEYS:
                if key in value:
                    rec[key] = value[key]
        candidates.append(rec)

    latest_for_path: dict[str, int] = {}
    for i, rec in enumerate(candidates):
        latest_for_path[_resolved_path_key(rec["path"])] = i

    cache: dict = {}
    for i, rec in enumerate(candidates):
        if latest_for_path[_resolved_path_key(rec["path"])] != i:
            rec["status"] = "superseded"
            continue
        current, state = _current_file_hash(rec["path"], cache)
        rec["current_sha256"] = current
        if rec["recorded_sha256"] is None:
            rec["status"] = "not_recorded"
        elif state != "present":
            rec["status"] = state
        else:
            rec["status"] = "ok" if current == rec["recorded_sha256"] else "changed"
    return candidates


def _listed_export(path: str | Path, cache: dict) -> dict[str, Any]:
    """A row for a path passed via exported_files (kept for API
    compatibility): no log entry and no recorded hash."""
    current, state = _current_file_hash(str(path), cache)
    return {
        "log_index": None,
        "operation": None,
        "field": None,
        "format": None,
        "path": str(path),
        "timestamp_utc": None,
        "target_id": None,
        "asset_sha256": None,
        "recorded_sha256": None,
        "current_sha256": current,
        "status": "listed" if state == "present" else state,
    }


def build_integrity_report(
    project: Project,
    workspace: Workspace,
    project_json_path: str | Path | None = None,
    exported_files: list[str | Path] | None = None,
) -> dict[str, Any]:
    exported_files = exported_files or []

    report = {
        "schema": REPORT_SCHEMA,
        "created_utc": _utc_now(),
        "pysternblot_version": __version__,
        "operation_log_chain": verify_log_chain(project).model_dump(),
        "system": {
            "python": platform.python_version(),
            "platform": platform.platform(),
        },
        "project": {
            "id": project.project.id,
            "name": project.project.name,
            "created_utc": project.project.created_utc,
            "modified_utc": project.project.modified_utc,
            "app_version": project.project.app_version,
            "license": project.project.license,
            "project_json_path": str(project_json_path) if project_json_path else None,
            "project_json_sha256": (
                sha256_file(str(project_json_path))
                if project_json_path and Path(project_json_path).exists()
                else None
            ),
        },
        "panel": {
            "layout_order": list(project.panel.layout.order),
            "style": project.panel.style.model_dump(),
            "lane_layout": project.panel.lane_layout.model_dump(),
            "legend": project.panel.legend.model_dump(),
            "crop_template": project.panel.crop_template.model_dump(),
            "reference_pixel_size_um": project.panel.reference_pixel_size_um,
            "physical_scale_warnings": scale_warnings(project),
            "figure_reference": project.panel.figure_reference,
        },
        "blots": [
            _blot_record(workspace, project, blot)
            for blot in project.panel.blots
        ],
        # {"present": false} without a lab book. Notes appear only as
        # hashes: never their text or salt.
        "lab_book": lab_book_report(project, workspace),
    }

    raw_canvas = unrecognized_canvas(project)
    if raw_canvas is not None:
        # A stored canvas this version does not recognise (kept on disk).
        report["panel"]["canvas_unrecognized"] = raw_canvas
    canvas = getattr(project.panel, "canvas", None)
    if canvas is not None:
        # The final page size (canvas.py); absent without a canvas, so such
        # reports are unchanged. Each canvas export records its own canvas.
        report["panel"]["canvas"] = canvas.model_dump()

    # Exports are derived from the operation log (each export_generated /
    # source_asset_exported entry, re-verified against the file on disk),
    # plus any paths passed explicitly via exported_files.
    listed_cache: dict = {}
    exports = collect_exports(project) + [_listed_export(path, listed_cache) for path in exported_files]
    report["exports"] = exports
    summary = {status: 0 for status in EXPORT_STATUSES}
    for rec in exports:
        summary[rec["status"]] = summary.get(rec["status"], 0) + 1
    summary["total"] = len(exports)
    report["exports_summary"] = summary

    return report


def write_integrity_json(report: dict[str, Any], path: str | Path) -> Path:
    """Write the report as strict RFC 8259 JSON: a non-finite float (e.g. one
    loaded from a project.json carrying NaN/Infinity tokens) is written as
    null, never as a NaN/Infinity token."""
    path = Path(path)
    path.write_text(dumps_strict(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


# --- HTML report -----------------------------------------------------------
# Every value interpolated into the HTML goes through _esc: report values can
# come from an imported .pbarchive (labels, names, ids, the operation log) or
# from a crafted source file's tags (acquisition metadata). Markup produced on
# purpose (<br>, <b>, <code>, <td style=...>) stays outside the escaped parts.

def _esc(value: Any, *, blank_none: bool = False) -> str:
    """html.escape(str(value), quote=True); None as '' if blank_none."""
    if value is None and blank_none:
        return ""
    return html.escape(str(value), quote=True)


# Defence in depth: no script, no external or embedded load of any kind
# (the report embeds no images). style-src covers the <style> block and the
# style= attributes; base-uri and form-action do not fall back to
# default-src, so they are stated explicitly.
REPORT_CSP = "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"


_EXPORT_STATUS_STYLE = {
    "ok": "background:#dcfce7;color:#166534;font-weight:bold;",
    "changed": "background:#fee2e2;color:#991b1b;font-weight:bold;",
    "unreadable": "background:#fef3c7;color:#92400e;font-weight:bold;",
    "missing": "background:#f3f4f6;color:#4b5563;",
    "not_recorded": "background:#f3f4f6;color:#4b5563;",
    "superseded": "background:#f3f4f6;color:#4b5563;",
    "listed": "background:#f3f4f6;color:#4b5563;",
}
_EXPORT_STATUS_TEXT = {
    "ok": "Matches the file on disk.",
    "changed": (
        "File at this path differs from the exported bytes (expected if edited in "
        "another application after export)."
    ),
    "missing": (
        "Not found at the recorded path (moved, renamed, or report generated on "
        "another machine). Verify by hash."
    ),
    "unreadable": "The file exists but could not be read.",
    "not_recorded": "Hash not recorded (exported by an earlier version).",
    "superseded": "Overwritten by a later export to the same path.",
    "listed": "Listed for this report; no hash recorded at export time.",
}


def _exports_html(exports: list[dict[str, Any]]) -> str:
    """The "Exported files" table. Every interpolated value is escaped:
    paths are chosen by the user."""
    esc = functools.partial(_esc, blank_none=True)
    intro = (
        "<p>The recorded SHA-256 identifies each file as written by Pystern Blot. "
        "Files re-encoded downstream (e.g. by a journal's submission system) will not match.</p>"
    )
    if not exports:
        return (
            "<h2>Exported files</h2>\n" + intro +
            "\n<p>No exports recorded in this project's operation log.</p>"
        )
    rows = []
    for rec in exports:
        status = rec.get("status") or ""
        kind = " / ".join(esc(v) for v in (rec.get("format"), rec.get("field")) if v)
        canvas = rec.get("canvas")
        if isinstance(canvas, dict):
            name = canvas.get("preset") or "Custom"
            kind += (f"<br>Page: {esc(name)}, {esc(canvas.get('page_width_mm'))} × "
                     f"{esc(canvas.get('page_height_mm'))} mm")
            panel = rec.get("panel")
            if isinstance(panel, dict):
                kind += (f"<br>Panel: {esc(panel.get('width_mm'))} × "
                         f"{esc(panel.get('computed_height_mm'))} mm "
                         f"({esc(panel.get('height_mode'))})")
            ppis = [im.get("effective_ppi") for im in rec.get("images") or []
                    if isinstance(im, dict) and isinstance(im.get("effective_ppi"), (int, float))]
            if ppis:
                kind += f"<br>Lowest image resolution: {esc(min(ppis))} ppi"
            for w in rec.get("warnings") or []:
                if isinstance(w, dict):
                    kind += f"<br>⚠ {esc(w.get('code'))}: {esc(w.get('message'))}"
        if "canvas_unrecognized" in rec:
            kind += "<br>⚠ Made without the stored canvas (not recognised by this version)"
        status_html = f"<b>{esc(status)}</b><br>{esc(_EXPORT_STATUS_TEXT.get(status, ''))}"
        if status == "changed" and rec.get("current_sha256"):
            status_html += f"<br>Current: <code>{esc(rec['current_sha256'])}</code>"
        rows.append(
            "<tr>"
            f"<td>{esc(rec.get('timestamp_utc'))}</td>"
            f"<td>{kind}</td>"
            f"<td>{esc(rec.get('target_id'))}</td>"
            f"<td><code>{esc(rec.get('path'))}</code></td>"
            f"<td><code>{esc(rec.get('recorded_sha256'))}</code></td>"
            f'<td style="{_EXPORT_STATUS_STYLE.get(status, "")}">{status_html}</td>'
            "</tr>"
        )
    return (
        "<h2>Exported files</h2>\n" + intro + "\n<table>\n<thead>\n<tr>"
        "<th>Time UTC</th><th>Kind</th><th>Target</th><th>Path</th>"
        "<th>Recorded SHA-256</th><th>Status</th>"
        "</tr>\n</thead>\n<tbody>\n" + "\n".join(rows) + "\n</tbody>\n</table>"
    )


def _canvas_html(panel: dict[str, Any]) -> str:
    """The "Canvas" section (only for a project with a canvas)."""
    canvas = panel.get("canvas")
    esc = functools.partial(_esc, blank_none=True)
    if "canvas_unrecognized" in panel:
        return (
            "<h2>Canvas</h2>\n"
            "<p>The project's stored canvas is in a format this version of PysternBlot "
            "does not recognise. It is kept unchanged in project.json; the figure and "
            "its exports are made without a canvas.</p>\n"
            f"<pre>{esc(json.dumps(panel['canvas_unrecognized'], indent=2, ensure_ascii=False))}</pre>\n"
        )
    if not isinstance(canvas, dict):
        return ""
    preset = canvas.get("preset")
    if isinstance(preset, dict):
        rules = (f"{esc(preset.get('name'))} ({esc(preset.get('publisher'))}): "
                 f"{esc(preset.get('dpi'))} dpi, maximum height {esc(preset.get('max_height_mm'))} mm, "
                 f"thinnest line {esc(preset.get('min_line_pt'))} pt")
        lo, hi = preset.get("font_min_pt"), preset.get("font_max_pt")
        if lo is not None or hi is not None:
            rules += f", fonts {esc(lo)}–{esc(hi)} pt"
    else:
        rules = "Custom page (no journal preset)"
    height = canvas.get("panel_height_mm")
    panel_height = "fit to content" if height is None else f"{esc(height)} mm"
    return (
        "<h2>Canvas</h2>\n"
        f"<p>Page (reference, not exported): {esc(canvas.get('page_width_mm'))} × "
        f"{esc(canvas.get('page_height_mm'))} mm.<br>"
        f"Panel (exported, at the page's top-left): {esc(canvas.get('panel_width_mm'))} mm wide, "
        f"height {panel_height}; laid out in pt at true size.<br>"
        f"Preset: {rules}.</p>\n"
        "<p>Each canvas export below records the page and panel it was made for, the "
        "effective resolution of every image and the warnings active at export time.</p>\n"
    )


_AMBER = "background:#fef3c7;color:#92400e;font-weight:bold;"
_RED = "background:#fee2e2;color:#991b1b;font-weight:bold;"


def _bit_depth_cells(src: dict[str, Any]) -> tuple[str, str]:
    """(bit-depth <td>, bit-depth warning text) for one source image."""
    sample_format_val = src.get("sample_format")
    source_bits_val = src.get("source_bits")
    depth_suffix = ""
    if sample_format_val == "float":
        depth_suffix = (
            f" (float32 in memory; {source_bits_val}-bit float source)"
            if source_bits_val else " (float32 in memory)"
        )
    elif source_bits_val and source_bits_val != src.get("bit_depth"):
        depth_suffix = f" ({source_bits_val}-bit source)"

    if src.get("bit_depth") == 8:
        bit_depth_cell = (
            f'<td style="{_AMBER}">'
            f"8-bit ⚠ Not recommended for quantification{_esc(depth_suffix)}</td>"
        )
    else:
        bit_depth_cell = f'<td>{_esc(src.get("bit_depth", ""))}{_esc(depth_suffix)}</td>'

    return bit_depth_cell, _esc(src.get("bit_depth_warning") or "")


def _gamma_cell(gamma_warning_val: str) -> str:
    if gamma_warning_val:
        return f'<td style="{_AMBER}">{_esc(gamma_warning_val)}</td>'
    return "<td></td>"


def _levels_clipping_line(clipping: dict[str, Any]) -> str:
    """One factual line: displayed white/black clipping, solid counts, and
    the source values under the clipped pixels (when assessable)."""
    def side(name: str) -> str:
        return (f"{name} {clipping[f'{name}_count']:,} px ({_pct(clipping[f'{name}_fraction'])}), "
                f"{clipping[f'{name}_solid_count']:,} solid")
    line = f"Levels clipping: {side('white')}; {side('black')}"
    if clipping.get("source_at_full_scale_count") is not None:
        line += (f"; source at full scale {clipping['source_at_full_scale_count']:,}, "
                 f"at zero {clipping['source_at_zero_count']:,}")
    return line


def _levels_cell(levels: dict[str, Any], clipping: dict[str, Any] | None = None) -> str:
    """Levels <td>: black–white and gamma, then, when given, the levels
    clipping of the displayed crop and its warning; amber when the clipping
    rule fires. Without clipping, the cell is exactly the pre-1.5 cell."""
    text = f'{_esc(levels["black"])}–{_esc(levels["white"])}, γ={_esc(levels["gamma"])}'
    if not isinstance(clipping, dict):
        return f"<td>{text}</td>"
    lines = [_levels_clipping_line(clipping)]
    if clipping.get("warning"):
        lines.append(f"⚠ {clipping['warning']}")
    text += "".join(f"<br>{_esc(line)}" for line in lines)
    style = f' style="{_AMBER}"' if levels_clipping_warns(clipping) else ""
    return f"<td{style}>{text}</td>"


def _saturation_cell(src: dict[str, Any]) -> str:
    """Whole-image and crop-region saturation <td> for one source image."""
    sat_severity, sat_message = _saturation_message(src.get("saturation"))
    crop_severity, crop_message = _saturation_crop_message(src.get("saturation_crop_region"))

    sat_lines = [f"Whole image: {sat_message}"]
    if src.get("saturation_crop_region") is not None or crop_severity != "not_assessed":
        sat_lines.append(f"Crop region: {crop_message}")

    float_scale_warning_val = src.get("float_scale_warning") or ""
    if float_scale_warning_val:
        sat_lines.append(f"⚠ {float_scale_warning_val}")

    if sat_severity == "warning" or crop_severity == "warning" or float_scale_warning_val:
        sat_style = _AMBER
    elif sat_severity == "not_assessed" or sat_severity == "not_assessable":
        sat_style = "background:#f3f4f6;color:#4b5563;"
    else:
        sat_style = ""
    return f'<td style="{sat_style}">{"<br>".join(_esc(line) for line in sat_lines)}</td>'


def _is_number(value: Any) -> bool:
    return isinstance(value, numbers.Real) and not isinstance(value, bool)


def _acquisition_cell(src: dict[str, Any]) -> str:
    """
    Acquisition-metadata <td> for one source image. Never raises:
    acquisition_metadata is a free dict that an imported .pbarchive or a
    crafted file's tags can fill with anything. A value of the expected type
    renders exactly as before; any other value is shown as str(value).
    Every value is escaped.
    """
    acq = src.get("acquisition_metadata") or {}
    if not isinstance(acq, dict) or not acq:
        return "<td></td>"

    def pairs(value: Any) -> str:
        # "k=v, ..." for a dict; str(value) for anything else.
        if isinstance(value, dict):
            return ", ".join(f"{k}={v}" for k, v in value.items())
        return str(value)

    acq_parts = []
    if acq.get("channel") is not None:
        acq_parts.append(f"<b>Channel: {_esc(acq['channel'])}</b>")
    if acq.get("model"):
        acq_parts.append(f"Instrument: {_esc(acq['model'])}")
    if acq.get("instrument_serial"):
        acq_parts.append(f"Serial: {_esc(acq['instrument_serial'])}")
    if acq.get("serial_number"):
        acq_parts.append(f"Serial: {_esc(acq['serial_number'])}")
    if acq.get("imaging_mode"):
        acq_parts.append(f"Mode: {_esc(acq['imaging_mode'])}")
    if acq.get("exposure_s") is not None:
        exposure = acq["exposure_s"]
        exposure_text = format(exposure, "g") if _is_number(exposure) else str(exposure)
        acq_parts.append(f"Exposure: {_esc(exposure_text)} s")
    if acq.get("binning"):
        acq_parts.append(f"Binning: {_esc(acq['binning'])}")
    if acq.get("image_area_mm"):
        area = acq["image_area_mm"]
        if isinstance(area, (list, tuple)) and len(area) >= 2:
            acq_parts.append(f"Image area: {_esc(area[0])} × {_esc(area[1])} mm")
        else:
            acq_parts.append(f"Image area: {_esc(area)} mm")
    if acq.get("software"):
        acq_parts.append(f"Software: {_esc(acq['software'])}")
    if acq.get("datetime"):
        acq_parts.append(f"Acquired: {_esc(acq['datetime'])}")
    if acq.get("pixel_size_um") is not None:
        px = acq["pixel_size_um"]
        px_text = f"{float(px):.1f}" if _is_number(px) else str(px)
        acq_parts.append(f"Pixel size: {_esc(px_text)} µm")
    if acq.get("scale_type"):
        acq_parts.append(f"<b>Scale: {_esc(acq['scale_type'])}</b>")
    if acq.get("scan_mode"):
        acq_parts.append(f"Mode: {_esc(acq['scan_mode'])}")
    if acq.get("scan_speed"):
        acq_parts.append(f"Speed: {_esc(acq['scan_speed'])}")
    if acq.get("laser_name"):
        acq_parts.append(f"Laser: {_esc(acq['laser_name'])}")
    if acq.get("pmt_voltage") is not None:
        acq_parts.append(f"PMT: {_esc(acq['pmt_voltage'])} V")
    if acq.get("laser_power_mode"):
        acq_parts.append(f"Laser power: {_esc(acq['laser_power_mode'])}")
    if acq.get("corrections"):
        acq_parts.append(f"Corrections: {_esc(pairs(acq['corrections']))}")
    if acq.get("signal_process"):
        acq_parts.append(f"Signal: {_esc(pairs(acq['signal_process']))}")
    return f'<td style="font-size:11px;">{"<br>".join(acq_parts)}</td>'


def _flip_suffix(ops: dict[str, Any]) -> str:
    """'' when no flip is set, so an unflipped row reads exactly as before."""
    flips = [name for name, key in (("horizontal", "flip_horizontal"), ("vertical", "flip_vertical"))
             if ops.get(key)]
    return f"; flip: {' + '.join(flips)}" if flips else ""


def _lossy_row(label: str, src: dict[str, Any] | None) -> str:
    """A full-width red row under the blot/channel whose stored source is
    JPEG-coded; '' otherwise (no row, nothing changes)."""
    warning = (src or {}).get("lossy_jpeg_warning")
    if not warning:
        return ""
    return f"""
        <tr>
          <td colspan="14" style="{_RED}">⚠ {_esc(label)}: {_esc(warning)}</td>
        </tr>
        """


def _channel_row(blot_id: str, ch: dict[str, Any]) -> str:
    """One NIR channel sub-row, in the blot table's 14 columns. Every value
    is escaped."""
    e = _esc
    src = ch["source_image"]

    name = ch.get("channel_label") or (
        f'{ch["wavelength_nm"]} nm' if ch.get("wavelength_nm") is not None else ""
    ) or ch.get("filter_name") or ""
    title = f'↳ {e(blot_id)} ch{e(ch["channel_index"])}' + (f" · {e(name)}" if name else "")
    if not ch.get("included_in_final", True):
        title += "<br>(not in final figure)"

    protein = e(ch["protein_label"]["text"])
    if ch.get("antibody_name"):
        protein += f'<br>Antibody: {e(ch["antibody_name"])}'

    bit_depth_cell, warning_text = _bit_depth_cells(src)
    crop = ch["crop"]
    native = ch["native_crop_px"]
    crop_text = f'x={e(crop["x"])}, y={e(crop["y"])}, w={e(native["w"])}, h={e(native["h"])}'
    if ch["crop_source"] == "blot_fallback":
        crop_text += " (fallback: blot crop)"
    levels = ch["levels"]

    return f"""
        <tr style="background:#fafafa;">
          <td>{title}</td>
          <td>{protein}</td>
          <td>{e(src["filename"])}<br><code>{e(src["sha256"])}</code></td>
          {bit_depth_cell}
          <td>{warning_text}</td>
          {_gamma_cell(ch.get("gamma_warning") or "")}
          {_saturation_cell(src)}
          {_acquisition_cell(src)}
          <td>{e(src["width_px"])} × {e(src["height_px"])}</td>
          <td>— (blot)</td>
          <td>{crop_text}</td>
          <td>{e(ch["rotation_deg"])}{e(_flip_suffix(ch))}</td>
          {_levels_cell(levels, ch.get("levels_clipping"))}
          <td>—</td>
        </tr>
        """


_VERIFY_STYLE = {
    "ok": "background:#dcfce7;color:#166534;font-weight:bold;",
    "unlogged": "background:#fef3c7;color:#92400e;font-weight:bold;",
    "missing": "background:#fee2e2;color:#991b1b;font-weight:bold;",
    "changed": "background:#fee2e2;color:#991b1b;font-weight:bold;",
    "broken": "background:#fee2e2;color:#991b1b;font-weight:bold;",
}


def _lb_table(headers: list[str], rows: list[list[Any]]) -> str:
    """A table of escaped values; '' when there are no rows."""
    if not rows:
        return ""
    head = "".join(f"<th>{_esc(h)}</th>" for h in headers)
    body = "".join(
        "<tr>" + "".join(f"<td>{_esc(v, blank_none=True)}</td>" for v in row) + "</tr>"
        for row in rows
    )
    return f"<table>\n<thead><tr>{head}</tr></thead>\n<tbody>\n{body}\n</tbody>\n</table>\n"


def _lb_links(links: list[dict[str, Any]]) -> str:
    parts = []
    for link in links or []:
        if link.get("kind") == "gel":
            text = f"gel {link.get('gel_id')}"
        else:
            text = f"blot {link.get('blot_id')}"
            if link.get("channel_index") is not None:
                text += f" ch{link.get('channel_index')}"
        if link.get("missing"):
            text += " (missing)"
        parts.append(text)
    return ", ".join(parts)


def _lb_missing(record: dict[str, Any]) -> str:
    missing = record.get("missing_references") or []
    return "missing: " + ", ".join(missing) if missing else ""


def _lab_book_html(lab_book: dict[str, Any]) -> str:
    """The report's Lab book section; '' without a lab book, so such a
    report is unchanged. Notes appear only as hashes and metadata."""
    if not lab_book.get("present"):
        return ""
    from .labbook import AUTHOR_NOTE, CLOCK_NOTE

    out = [
        "<h2>Lab book</h2>",
        (f'<p style="background:#f3f4f6;padding:6px;">{_esc(CLOCK_NOTE)} '
         "Notes are shown by their hash only, never their text.</p>"),
        f"<p><strong>Lab book SHA-256:</strong> <code>{_esc(lab_book.get('sha256'))}</code></p>",
    ]
    for problem in lab_book.get("problems") or []:
        out.append(f'<p style="{_AMBER}padding:6px;">⚠ {_esc(problem)}</p>')

    antibodies = lab_book.get("antibodies") or []
    if antibodies:
        out.append("<h3>Antibodies</h3>")
        out.append(_lb_table(
            ["ID", "Kind", "Name", "Target", "Host", "Clonality", "Clone", "Conjugate",
             "Supplier", "Cat. no.", "Lot", "RRID", "RRID check"],
            [[a.get("id"), a.get("kind"), a.get("name"), a.get("target"), a.get("host"),
              a.get("clonality"), a.get("clone"), a.get("conjugate"), a.get("supplier"),
              a.get("catalog_number"), a.get("lot"), a.get("rrid"), a.get("rrid_status")]
             for a in antibodies]))
    methods = lab_book.get("methods") or []
    if methods:
        out.append("<h3>Methods</h3>")
        out.append(_lb_table(["ID", "Kind", "Name", "Details"],
                             [[m.get("id"), m.get("kind"), m.get("name"), m.get("text")]
                              for m in methods]))
    probes = lab_book.get("probes") or []
    if probes:
        out.append("<h3>Blots and channels</h3>")
        out.append(_lb_table(
            ["Blot", "Channel", "Primary", "Dilution", "Incubation", "Secondary", "Dilution",
             "Amount loaded", "Blocking", "Transfer", "Imaging", "Imaging note", "References"],
            [[p.get("blot_id"), p.get("channel_index"), p.get("primary_antibody_id"),
              p.get("primary_dilution"), p.get("primary_incubation"),
              p.get("secondary_antibody_id"), p.get("secondary_dilution"),
              p.get("amount_loaded"), p.get("blocking_id"), p.get("transfer_id"),
              p.get("imaging_id"), p.get("imaging_note"), _lb_missing(p)]
             for p in probes]))
    for gel in lab_book.get("gels") or []:
        categories = list(gel.get("categories") or [])
        out.append(f"<h3>Loading plan: {_esc(gel.get('name') or gel.get('gel_id'))}</h3>")
        out.append(f"<p>Gel ID: {_esc(gel.get('gel_id'))} · SHA-256: "
                   f"<code>{_esc(gel.get('sha256'))}</code></p>")
        rows = []
        for n, lane in enumerate(gel.get("lanes") or [], start=1):
            values = list(lane.get("values") or [])
            rows.append([n, lane.get("sample")] + values
                        + [""] * (len(categories) - len(values))
                        + [lane.get("volume_ul"), lane.get("protein_ug"),
                           "yes" if lane.get("ladder") else "", lane.get("marker_set_id"),
                           lane.get("note")])
        out.append(_lb_table(["Lane", "Sample"] + categories
                             + ["Volume (µL)", "Protein (µg)", "Ladder", "Marker set", "Note"],
                             rows))
    links = lab_book.get("gel_links") or []
    if links:
        out.append("<h3>Gels of the blots and channels</h3>")
        out.append(_lb_table(
            ["Blot", "Channel", "Gel", "Lanes in the figure", "References",
             "Legend check", "Differences (gel lane / legend lane: plan → legend)"],
            [[link.get("blot_id"), link.get("channel_index"), link.get("gel_id"),
              f"{link.get('first_lane')}–{link.get('last_lane')}", _lb_missing(link),
              (f"{link.get('legend_check')} (legend empty)" if link.get("legend_empty")
               else link.get("legend_check")),
              _lb_differences(link.get("differences"))]
             for link in links]))

    entries = lab_book.get("entries") or {}
    status = entries.get("verification") or "ok"
    out.append("<h3>Notes</h3>")
    out.append(f'<p style="{_VERIFY_STYLE.get(status, "")}padding:6px;">'
               f"{_esc(entries.get('verification_message'))}</p>")
    items = entries.get("items") or []
    if items:
        out.append(f"<p>{_esc(AUTHOR_NOTE)}</p>")
        out.append(_lb_table(
            ["Note", "Version", "Written (UTC)", "Experiment date",
             "Author (as typed, not verified)", "SHA-256", "Supersedes", "Withdrawn",
             "Links", "Check"],
            [[i.get("entry_id"), i.get("version"), i.get("created_utc"),
              i.get("experiment_date"), i.get("author"), i.get("sha256"),
              i.get("supersedes_sha256"), "yes" if i.get("withdrawn") else "",
              _lb_links(i.get("links")), i.get("status")]
             for i in items]))
    missing = entries.get("missing") or []
    if missing:
        out.append(_lb_table(
            ["Note", "Version", "Logged SHA-256", "Check"],
            [[m.get("entry_id"), m.get("version"), m.get("logged_sha256"), "missing"]
             for m in missing]))
    attachments = lab_book.get("attachments") or []
    if attachments:
        out.append("<h3>Attachments</h3>")
        out.append("<p>Files kept with the lab book (photos, Ponceau stains, protocols). "
                   "They are never a blot source and are not part of the figure's data.</p>")
        out.append(_lb_table(
            ["Name", "Kind", "Type", "JPEG-coded", "Added (UTC)", "SHA-256", "Links",
             "In workspace"],
            [[a.get("name"), a.get("kind"), a.get("media_type"), a.get("lossy_jpeg"),
              a.get("added_utc"), a.get("sha256"), _lb_links(a.get("links")),
              {True: "yes", False: "missing", None: "not checked"}[a.get("present_in_workspace")]]
             for a in attachments]))
    return "\n".join(out) + "\n"


def _lb_differences(differences) -> str:
    """A gel link's plan-vs-legend differences as one cell (escaped by
    _lb_table): "3 / 2 siRNA: siKD → X; …"."""
    return "; ".join(
        f"{d.get('lane')} / {d.get('legend_lane')} {d.get('category')}: "
        f"{d.get('plan')} → {d.get('legend')}" for d in (differences or []))


def write_integrity_html(report: dict[str, Any], path: str | Path) -> Path:
    path = Path(path)

    rows = []
    for blot in report["blots"]:
        src = blot["source_image"]
        ops = blot["operations"]
        overlay = blot["overlay"]

        bit_depth_cell, warning_text = _bit_depth_cells(src)
        gamma_cell = _gamma_cell(blot.get("gamma_warning") or "")
        saturation_cell = _saturation_cell(src)
        acq_cell = _acquisition_cell(src)

        scale = blot.get("physical_scale") or {}
        scale_parts = []
        if scale.get("pixel_size_um") is not None:
            scale_parts.append(
                f"Pixel size: {float(scale['pixel_size_um']):.1f} µm ({scale.get('pixel_size_source')})"
            )
        else:
            scale_parts.append("Pixel size: unknown (not scaled)")
        if scale.get("reference_pixel_size_um") is not None:
            scale_parts.append(f"Reference: {float(scale['reference_pixel_size_um']):.1f} µm")
        if scale:
            scale_parts.append(
                f"f = {float(scale.get('scale_factor_f', 1.0)):.4f} "
                f"(display scale {float(scale.get('display_scale', 1.0)):.4f})"
            )
            scale_parts.append(f"Interpolation: {scale.get('display_interpolation', '')}")
        for note in scale.get("notes") or []:
            scale_parts.append(f"Note: {note}")
        for warning in scale.get("warnings") or []:
            scale_parts.append(f"⚠ {warning}")
        scale_style = (
            "background:#fef3c7;color:#92400e;font-weight:bold;" if scale.get("warnings") else ""
        )
        scale_cell = (
            f'<td style="font-size:11px;{scale_style}">'
            f'{"<br>".join(_esc(part) for part in scale_parts)}</td>'
        )
        native = scale.get("native_crop_px") or {}
        crop_size = (
            f'w={native["w"]}, h={native["h"]}' if native
            else f'w={ops["crop"]["w"]}, h={ops["crop"]["h"]}'
        )

        rows.append(f"""
        <tr>
          <td>{_esc(blot["blot_id"])}</td>
          <td>{_esc(blot["protein_label"]["text"])}</td>
          <td><code>{_esc(src["sha256"])}</code></td>
          {bit_depth_cell}
          <td>{warning_text}</td>
          {gamma_cell}
          {saturation_cell}
          {acq_cell}
          <td>{_esc(src["width_px"])} × {_esc(src["height_px"])}</td>
          {scale_cell}
          <td>x={_esc(ops["crop"]["x"])}, y={_esc(ops["crop"]["y"])}, {_esc(crop_size)}</td>
          <td>{_esc(ops["rotation_deg"])}{_esc(_flip_suffix(ops))}</td>
          {_levels_cell(ops["levels"], ops.get("levels_clipping"))}
          <td>{_esc(overlay["present"])}</td>
        </tr>
        """)
        rows.append(_lossy_row(f'{blot["blot_id"]} source', src))
        rows.append(_lossy_row(f'{blot["blot_id"]} membrane overlay', overlay.get("asset")))

        for ch in blot.get("channels") or []:
            rows.append(_channel_row(blot["blot_id"], ch))
            rows.append(_lossy_row(
                f'{blot["blot_id"]} channel {ch["channel_index"]} source', ch["source_image"],
            ))

    operation_rows = []
    for entry in report.get("operation_log", []):
        operation_rows.append(f"""
        <tr>
          <td>{_esc(entry.get("timestamp_utc", ""))}</td>
          <td>{_esc(entry.get("operation", ""))}</td>
          <td>{_esc(entry.get("target_type", "") or "")}</td>
          <td>{_esc(entry.get("target_id", "") or "")}</td>
          <td>{_esc(entry.get("field", "") or "")}</td>
          <td><code>{_esc(json.dumps(entry.get("old_value", None), ensure_ascii=False))}</code></td>
          <td><code>{_esc(json.dumps(entry.get("new_value", None), ensure_ascii=False))}</code></td>
          <td>{_esc(entry.get("note", "") or "")}</td>
        </tr>
        """)

    chain = report.get("operation_log_chain") or {}
    chain_status = chain.get("status")
    chain_message = chain.get("message", "")
    chain_style = {
        "ok": "background:#dcfce7;color:#166534;font-weight:bold;",
        "not_chained": "background:#f3f4f6;color:#4b5563;",
        "partial": "background:#fef3c7;color:#92400e;font-weight:bold;",
        "broken": "background:#fee2e2;color:#991b1b;font-weight:bold;",
    }.get(chain_status, "")
    chain_line = (
        f'<p style="{chain_style}padding:6px;">{_esc(chain_message)}</p>' if chain_message else ""
    )

    operation_section = ""
    if operation_rows:
        operation_section = f"""
<h2>Chronological operation log</h2>
{chain_line}
<table>
<thead>
<tr>
<th>Time UTC</th>
<th>Operation</th>
<th>Target type</th>
<th>Target ID</th>
<th>Field</th>
<th>Old value</th>
<th>New value</th>
<th>Note</th>
</tr>
</thead>
<tbody>
{''.join(operation_rows)}
</tbody>
</table>
"""

    exports_section = _canvas_html(report.get("panel") or {}) + _exports_html(report.get("exports") or [])
    lab_book_section = _lab_book_html(report.get("lab_book") or {})

    panel_scale_warnings = (report.get("panel") or {}).get("physical_scale_warnings") or []
    scale_warnings_html = "".join(
        f'<p style="background:#fef3c7;color:#92400e;font-weight:bold;padding:6px;">⚠ {_esc(w)}</p>'
        for w in panel_scale_warnings
    )

    # Only when set, so a report without one is unchanged.
    figure_reference = (report.get("panel") or {}).get("figure_reference")
    figure_reference_html = (
        f"<p><strong>Figure reference:</strong> {_esc(figure_reference)}</p>\n"
        if figure_reference else ""
    )

    html = f"""<!doctype html>
<html>
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="{REPORT_CSP}">
<title>Pystern Blot integrity report</title>
<style>
body {{ font-family: Arial, sans-serif; margin: 32px; color: #222; }}
h1, h2 {{ margin-bottom: 0.3em; }}
table {{ border-collapse: collapse; width: 100%; font-size: 13px; }}
th, td {{ border: 1px solid #ccc; padding: 6px; vertical-align: top; }}
th {{ background: #eee; }}
code {{ font-size: 11px; word-break: break-all; }}
.summary {{ background: #f7f7f7; padding: 12px; border: 1px solid #ddd; }}
</style>
</head>
<body>
<h1>Pystern Blot integrity report</h1>

<div class="summary">
<p><strong>Project:</strong> {_esc(report["project"]["name"])}</p>
{figure_reference_html}<p><strong>Project ID:</strong> {_esc(report["project"]["id"])}</p>
<p><strong>Created UTC:</strong> {_esc(report["created_utc"])}</p>
<p><strong>Pystern Blot version:</strong> {_esc(report["pysternblot_version"])}</p>
<p><strong>Schema:</strong> {_esc(report["schema"])}</p>
</div>
{scale_warnings_html}

<h2>Blot provenance</h2>
<table>
<thead>
<tr>
<th>Blot</th>
<th>Protein</th>
<th>Source SHA256</th>
<th>Bit depth</th>
<th>Bit depth warning</th>
<th>Gamma warning</th>
<th>Saturation</th>
<th>Acquisition</th>
<th>Source size</th>
<th>Physical scale</th>
<th>Crop (native px)</th>
<th>Rotation</th>
<th>Levels</th>
<th>Overlay</th>
</tr>
</thead>
<tbody>
{''.join(rows)}
</tbody>
</table>

{exports_section}
{lab_book_section}
{operation_section}

<h2>Machine-readable report</h2>
<p>The companion JSON file contains the complete project, panel, legend, ladder, crop, overlay and export provenance{" including the chronological operation log" if operation_rows else ""}.</p>

</body>
</html>
"""

    path.write_text(html, encoding="utf-8")
    return path


def build_detailed_integrity_report(
    project: Project,
    workspace: Workspace,
    project_json_path: str | Path | None = None,
    exported_files: list[str | Path] | None = None,
) -> dict[str, Any]:
    report = build_integrity_report(
        project=project,
        workspace=workspace,
        project_json_path=project_json_path,
        exported_files=exported_files,
    )

    report["schema"] = DETAILED_REPORT_SCHEMA
    report["operation_log"] = [
        entry.model_dump()
        for entry in getattr(project, "operation_log", [])
    ]

    return report