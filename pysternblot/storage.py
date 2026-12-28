# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, version 3 of the License.

from __future__ import annotations
import hashlib, json, os, re, tempfile, zipfile

try:
    from pysternblot import __version__ as _pysternblot_version
except ImportError:
    _pysternblot_version = "unknown"
from dataclasses import dataclass, field
from pathlib import Path
from .models import (
    AssetEntry,
    BlotChannel,
    CropTemplate,
    LabLibrary,
    MarkerBand,
    MarkerSet,
    MarkerSetLibrary,
    OperationLogEntry,
    Project,
)
from .logchain import append_log_entry
from .migrations import (
    ProjectFormatTooNewError,
    check_supported,
    flush_canvas_conversion,
    project_from_dict,
    read_format_version,
    required_format_version,
    unrecognized_canvas,
)
from .models import PROJECT_FORMAT_VERSION, check_attachment_isolation
from . import project_lock
from .jsonsafe import dumps_strict
from .physical_scale import native_crop_size, reconcile_reference_pixel_size
import datetime, uuid
from PIL import Image


def _utc_now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat()


def project_json_text(project: Project) -> str:
    """project.json as written to disk (save_project, archive export).

    - A canvas converted on load from the first development format is
      logged first (migrations.flush_canvas_conversion), so it is never
      written without its canvas_changed entry.
    - The format is the lowest that describes the project (3 only with
      lab-book attachments, 2 only with a canvas), so a project without one stays readable by a PysternBlot that
      knows format 1. In memory the project keeps this app's format, as
      loading (migrate_project_dict) gives it.
    - A stored canvas this version does not recognise is written back
      unchanged at panel.canvas until the user sets or removes the canvas.
    - Without a lab book (lab_book None) the key is left out, so the
      project is written exactly as before lab books existed.
    - A project whose canvas would draw a lab-book attachment is never
      written (models.check_attachment_isolation raises).
    """
    check_attachment_isolation(project)
    flush_canvas_conversion(project, _utc_now_iso())
    in_memory = project.project.format_version
    project.project.format_version = required_format_version(project)
    exclude = {"lab_book"} if project.lab_book is None else None
    try:
        raw_canvas = unrecognized_canvas(project)
        if raw_canvas is None:
            return project.model_dump_json(indent=2, exclude=exclude)
        data = project.model_dump(mode="json", exclude=exclude)
        data["panel"]["canvas"] = raw_canvas
        return json.dumps(data, indent=2, ensure_ascii=False)
    finally:
        project.project.format_version = in_memory
import tifffile


@dataclass
class ImportArchiveResult:
    imported_project_ids: list[str] = field(default_factory=list)
    skipped_project_ids: list[str] = field(default_factory=list)
    imported_asset_count: int = 0
    skipped_asset_count: int = 0
    integrity_errors: list[str] = field(default_factory=list)
    project_integrity_verified: bool = False
    archive_format_version: int = 0

from .image_utils import (
    compute_levels_clipping,
    load_image_as_uint16,
    levels_rotate_flip_crop_uint16,
    save_uint16_tiff,
    source_crop_window,
)


@dataclass(frozen=True)
class CropRenderArgs:
    """Everything the crop renderer uses for one blot (ECL) or NIR channel:
    the asset, levels, rotation, flips and the crop window. The single
    source of these values for the preview cache, the integrity report and
    the UI clipping readout, so all three describe the same pixels."""
    sha256: str
    black: int
    white: int
    gamma: float
    invert: bool
    rotation_deg: float
    flip_h: bool
    flip_v: bool
    x: int
    y: int
    w: int
    h: int
    cache_name: str

    @property
    def geometry(self) -> tuple:
        return (self.rotation_deg, self.flip_h, self.flip_v, self.x, self.y, self.w, self.h)

    def render(self, img):
        """levels_rotate_flip_crop_uint16 with these arguments."""
        return levels_rotate_flip_crop_uint16(
            img, self.black, self.white, self.gamma, self.invert, *self.geometry,
        )


def crop_render_args(
    blot, panel, channel_index: int = -1, *, project=None, channel=None,
) -> CropRenderArgs:
    """
    The renderer's arguments for a blot (channel_index -1: ECL path, blot's
    own asset, display and crop) or for one NIR channel (its own asset and
    display, its effective crop: own, or blot.crop as fallback).

    Crop position comes from the crop's x/y; size from panel.crop_template,
    converted to this blot's native pixels (template x f, see
    physical_scale) when `project` is given.

    channel: the BlotChannel itself, when the caller already holds it (the
    report's per-channel records), so a project whose channels share a
    channel_index (written before such imports were refused) still
    describes each channel's own asset and display. Default: looked up by
    channel_index, as the preview cache does.
    """
    if channel is not None:
        channel_index = channel.channel_index
    # blot.id (and, defensively, the channel index) can arrive from an
    # imported project.json rather than the internal id generator, so
    # they are sanitised before being interpolated into a filesystem
    # path — see _safe_cache_component.
    safe_blot_id = _safe_cache_component(str(blot.id))

    if channel_index >= 0:
        ch = channel if channel is not None else next(
            (c for c in blot.channels if c.channel_index == channel_index), None)
        if ch is None:
            raise IndexError(
                f"No channel with channel_index={channel_index} in blot {blot.id!r}"
            )
        sha256 = ch.asset_sha256
        display = ch.display
        safe_channel = _safe_cache_component(str(channel_index))
        cache_name = f"preview_crop_{safe_blot_id}_ch{safe_channel}.tif"
        c = blot.get_channel_crop(channel_index)
    else:
        sha256 = blot.asset_sha256
        display = getattr(blot, "display", None)
        cache_name = f"preview_crop_{safe_blot_id}.tif"
        c = blot.crop

    # w/h come from the shared crop template (in this blot's native
    # pixels), not the per-blot crop
    if project is not None:
        native_w, native_h = native_crop_size(project, blot)
    else:
        native_w, native_h = float(panel.crop_template.w), float(panel.crop_template.h)

    return CropRenderArgs(
        sha256=sha256,
        black=int(getattr(display, "levels_black", 0)),
        white=int(getattr(display, "levels_white", 65535)),
        gamma=float(getattr(display, "levels_gamma", 1.0)),
        invert=bool(getattr(display, "invert", False)),
        rotation_deg=float(getattr(display, "rotation_deg", 0.0) or 0.0),
        flip_h=bool(getattr(display, "flip_horizontal", False)),
        flip_v=bool(getattr(display, "flip_vertical", False)),
        x=int(round(float(c.x))),
        y=int(round(float(c.y))),
        w=int(round(native_w)),
        h=int(round(native_h)),
        cache_name=cache_name,
    )


def levels_clipping_counts(img, bit_depth: int, args: CropRenderArgs, rendered=None) -> dict:
    """
    compute_levels_clipping for the crop `args` renders from `img` (the
    source as load_image_as_uint16 returns it). `rendered` may be passed
    when the caller has already rendered it (the preview path), so nothing
    is rendered twice. bit_depth 32 (float source): the display is a bridged
    image, so the source-value counts are None.
    """
    if rendered is None:
        rendered = args.render(img)
    source_values, valid = source_crop_window(img, *args.geometry)
    full_scale = None if bit_depth == 32 else (255 if bit_depth == 8 else 65535)
    return compute_levels_clipping(rendered, valid, source_values, full_scale)


def parse_typhoon_tag270(tag_text: str) -> dict:
    """
    Parse the key=value metadata from TIFF Tag 270 produced by Cytiva Typhoon /
    Amersham TYPHOON scanners.

    Lines are delimited by CRLF, CR, or bare LF.  The string may end with a
    null terminator.  Never raises — malformed input returns whatever was
    successfully parsed, with remaining keys set to None.

    Keys returned:
        serial_number   str   e.g. "36651188"
        datetime        str   e.g. "Thu May  7 14:32:30 2026"
        laser_nm        int   e.g. 785  (from "Laser name=785 nm")
        filter_name     str   e.g. "IRlong 825BP30"  (strips "Through + " prefix)
        scan_number     str   e.g. "1/2"
        channel_index   int   0-based  (derived from scan_number numerator − 1)
        channel_total   int   e.g. 2   (denominator of scan_number)
        pixel_size_um   float e.g. 50.0
        pmt_hv_v        int   e.g. 399
        software        str   e.g. "Amersham TYPHOON Scanner Control Software 4.0.0.4"
    """
    result: dict = {
        "serial_number": None,
        "datetime": None,
        "laser_nm": None,
        "filter_name": None,
        "scan_number": None,
        "channel_index": None,
        "channel_total": None,
        "pixel_size_um": None,
        "pmt_hv_v": None,
        "software": None,
    }
    try:
        text = tag_text.replace("\r\n", "\n").replace("\r", "\n").rstrip("\x00").strip()
        for line in text.split("\n"):
            line = line.strip()
            if "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip()
            value = value.strip()
            try:
                if key == "Serial number":
                    result["serial_number"] = value
                elif key == "Date time":
                    result["datetime"] = value
                elif key == "Laser name":
                    m = re.search(r"(\d+)", value)
                    if m:
                        result["laser_nm"] = int(m.group(1))
                elif key == "Filter name":
                    stripped = re.sub(r"^[Tt]hrough\s*\+\s*", "", value).strip()
                    result["filter_name"] = stripped
                elif key == "Scan number":
                    result["scan_number"] = value
                    parts = value.split("/")
                    if len(parts) == 2:
                        result["channel_index"] = int(parts[0]) - 1
                        result["channel_total"] = int(parts[1])
                elif key == "Pixel size":
                    m = re.search(r"([\d.]+)", value)
                    if m:
                        result["pixel_size_um"] = float(m.group(1))
                elif key == "PMT HV":
                    m = re.search(r"(\d+)", value)
                    if m:
                        result["pmt_hv_v"] = int(m.group(1))
                elif key == "Software":
                    result["software"] = value
            except Exception:
                pass
    except Exception:
        pass
    return result


def _read_tag270_meta(path: str | Path) -> dict:
    """parse_typhoon_tag270 of a file's TIFF Tag 270, or {} if unreadable."""
    try:
        with Image.open(str(path)) as im:
            tag270 = im.tag_v2.get(270, "")
        return parse_typhoon_tag270(tag270)
    except Exception:
        return {}


def nir_channel_assignment(file_paths) -> list[tuple[Path, int, str | None]]:
    """(path, channel_index, scan_number) for each file, exactly as
    Workspace.import_nir_blot_typhoon assigns them: channel_index from the
    Tag 270 "Scan number" (numerator - 1), or the file's position in
    file_paths when there is none (scan_number is then None)."""
    out = []
    for i, fp in enumerate(file_paths):
        meta = _read_tag270_meta(fp)
        idx = meta.get("channel_index")
        out.append((Path(fp), i if idx is None else int(idx), meta.get("scan_number")))
    return out


class DuplicateNirChannelError(ValueError):
    """Two files of one NIR import would become the same channel."""

    def __init__(self, first: tuple, second: tuple):
        (self.first_path, self.channel_index, self.first_scan) = first
        (self.second_path, _idx, self.second_scan) = second
        super().__init__(
            f"{self.first_path.name} and {self.second_path.name} would both be "
            f"channel {self.channel_index + 1} (Scan number "
            f"{self.first_scan or 'missing'} / {self.second_scan or 'missing'})"
        )


def check_nir_channel_indices(file_paths) -> list[tuple[Path, int, str | None]]:
    """nir_channel_assignment, or DuplicateNirChannelError if two files would
    get the same channel_index. Reads metadata only: nothing is copied."""
    assigned = nir_channel_assignment(file_paths)
    seen: dict[int, tuple] = {}
    for entry in assigned:
        if entry[1] in seen:
            raise DuplicateNirChannelError(seen[entry[1]], entry)
        seen[entry[1]] = entry
    return assigned


def parse_typhoon_inf(inf_path: Path) -> dict:
    """Parse an Amersham Typhoon .inf sidecar.

    The file has an optional header block of bare values, then a
    '*** more info ***' separator, then key=value lines prefixed with
    'S,' or 'H,' (e.g. 'H,ScaleType=Linear', 'S,V=399').

    Returns a dict of selected acquisition-provenance fields, or {} if
    the file is absent, unreadable, or yields no parseable data.
    """
    try:
        if not inf_path.exists():
            return {}
        text = inf_path.read_text(encoding="utf-8", errors="replace")
        text = text.replace("\r\n", "\n").replace("\r", "\n")

        # Only parse the structured key=value section.
        if "*** more info ***" in text:
            _, _, kv_section = text.partition("*** more info ***")
        else:
            kv_section = text

        raw: dict[str, str] = {}
        for line in kv_section.split("\n"):
            line = line.strip()
            if not line:
                continue
            # Strip the optional 'S,' / 'H,' type prefix.
            if len(line) >= 2 and line[1] == "," and line[0].upper() in ("S", "H"):
                line = line[2:]
            if "=" not in line:
                continue
            key, _, value = line.partition("=")
            raw[key.strip()] = value.strip()

        if not raw:
            return {}

        def _get(k: str):
            v = raw.get(k)
            return v if v else None

        result: dict = {}

        if _get("ScaleType"):
            result["scale_type"] = _get("ScaleType")
        if _get("ScanMode"):
            result["scan_mode"] = _get("ScanMode")
        if _get("ScanSpeed"):
            result["scan_speed"] = _get("ScanSpeed")
        if _get("LaserName"):
            result["laser_name"] = _get("LaserName")
        if _get("FilterName"):
            result["filter_name"] = _get("FilterName")
        if _get("V"):
            try:
                result["pmt_voltage"] = int(raw["V"])
            except (ValueError, TypeError):
                result["pmt_voltage"] = raw["V"]
        if _get("LaserPowerMode"):
            result["laser_power_mode"] = _get("LaserPowerMode")
        if _get("Hash"):
            result["instrument_hash"] = _get("Hash")
        if _get("Software"):
            result["software"] = _get("Software")
        if _get("SerialNumber"):
            result["serial_number"] = _get("SerialNumber")

        corrections = {
            k: v for k, v in raw.items()
            if re.match(r"Correction\d+|Shading\d*", k)
        }
        if corrections:
            result["corrections"] = corrections

        signal_process = {
            k: v for k, v in raw.items()
            if re.match(r"SignalProcess\d*$", k)
        }
        if signal_process:
            result["signal_process"] = signal_process

        return result
    except Exception:
        return {}


def parse_licor_metadata(path: str | Path) -> dict:
    """
    Parse LI-COR Image Studio / Odyssey instrument metadata from a TIFF's
    baseline tags, via tifffile (works whether or not Pillow can decode the
    file's pixel data -- LI-COR's own float16 tiled/pyramid TIFFs cannot be
    opened by Pillow at all, but their tags read fine).

    Gated on the Make tag (271) containing "LI-COR"; returns {} for any
    non-LI-COR, unreadable, or non-TIFF file, and never raises. Safe to call
    unconditionally on any imported file, the same way parse_typhoon_tag270
    and parse_typhoon_inf already are.

    Applies equally to float and legacy uint16 LI-COR files -- whichever
    tags a given file happens to carry.

    Keys returned (only when the underlying tag is present and parseable;
    an absent or unparseable tag simply leaves that key out):
        channel           int    e.g. 700   (from DocumentName "Channel: 700")
        model             str    e.g. "Odyssey CLx 1.0.11"
        software          str    e.g. "Image Studio 3.1.4"
        instrument_serial str    e.g. "CLX-0684"           (Artist tag)
        datetime          str    raw DateTime tag value
        pixel_size_um     float  derived from XResolution + ResolutionUnit
                                 (handles both CENTIMETER and INCH)
    """
    try:
        with tifffile.TiffFile(str(path)) as tif:
            tags = tif.pages[0].tags

            make_tag = tags.get(271)
            make_value = str(make_tag.value) if make_tag is not None else ""
            if "LI-COR" not in make_value.upper():
                return {}

            result: dict = {}

            doc_name = tags.get(269)
            if doc_name is not None:
                m = re.search(r"Channel:\s*(\d+)", str(doc_name.value))
                if m:
                    result["channel"] = int(m.group(1))

            model = tags.get(272)
            if model is not None:
                result["model"] = str(model.value)

            software = tags.get(305)
            if software is not None:
                result["software"] = str(software.value)

            artist = tags.get(315)
            if artist is not None:
                result["instrument_serial"] = str(artist.value)

            dt = tags.get(306)
            if dt is not None:
                result["datetime"] = str(dt.value)

            pixel_size_um = _tiff_pixel_size_um(tags)
            if pixel_size_um is not None:
                result["pixel_size_um"] = pixel_size_um

            return result
    except Exception:
        return {}


def _tiff_pixel_size_um(tags) -> float | None:
    """Pixel size in µm from a tifffile page's XResolution + ResolutionUnit
    tags (CENTIMETER or INCH), or None if either is missing or unusable."""
    xres_tag = tags.get(282)
    unit_tag = tags.get(296)
    if xres_tag is None or unit_tag is None:
        return None

    px_per_unit = None
    xres_value = xres_tag.value
    try:
        if isinstance(xres_value, (tuple, list)) and len(xres_value) == 2:
            num, den = xres_value
            px_per_unit = (num / den) if den else None
        elif isinstance(xres_value, (int, float)):
            px_per_unit = float(xres_value)
    except (TypeError, ValueError, ZeroDivisionError):
        px_per_unit = None

    if not px_per_unit:
        return None

    # tifffile represents ResolutionUnit as a RESUNIT enum
    # member whose str() is just the bare numeric code in
    # some tifffile versions (e.g. "3", not "CENTIMETER") --
    # read .name when present, and also accept the raw TIFF
    # spec codes (2 = INCH, 3 = CENTIMETER) as a fallback.
    unit_value = unit_tag.value
    unit_name = str(getattr(unit_value, "name", unit_value)).upper()
    if "CENTIMETER" in unit_name or unit_value == 3:
        return 10000.0 / px_per_unit
    if "INCH" in unit_name or unit_value == 2:
        return 25400.0 / px_per_unit
    return None


# The ImageQuant 800 cross-check: the recorded "Image Area" (mm) must agree
# with pixel count x pixel size. Real files agree within ~2.5%; beyond this
# the pixel size is kept as metadata but never drives display scaling.
_IQ800_AREA_TOLERANCE = 0.10
_IQ800_NAME = "imagequant 800"


def _parse_key_value_description(text: str) -> dict[str, str]:
    """CRLF-separated `Key = Value` lines (ImageQuant 800 ImageDescription).
    Lines without '=' are skipped; never raises."""
    out: dict[str, str] = {}
    for line in re.split(r"\r\n|\r|\n", text or ""):
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if key:
            out[key] = value
    return out


def _parse_area_mm(value: str) -> list[float] | None:
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*[xX×]\s*(\d+(?:\.\d+)?)\s*(?:mm)?\s*", value or "")
    if not m:
        return None
    nums = [float(m.group(1)), float(m.group(2))]
    return [int(n) if n.is_integer() else n for n in nums]


def _parse_seconds(value: str) -> float | None:
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*(ms|s|sec|min)?\s*", value or "", re.IGNORECASE)
    if not m:
        return None
    n = float(m.group(1))
    unit = (m.group(2) or "s").lower()
    return n / 1000.0 if unit == "ms" else n * 60.0 if unit == "min" else n


def parse_iq800_metadata(path: str | Path) -> dict:
    """
    Parse Amersham ImageQuant 800 acquisition metadata from a TIFF.

    Identified by the Model tag (272) or the ImageDescription "Instrument"
    line containing "ImageQuant 800"; returns {} for any other, unreadable or
    non-TIFF file, and never raises.

    The IQ800 always exports a fixed 2400 x 3296 px grid whatever "Image
    Area" was imaged, so the physical pixel size (XResolution) varies per
    file. It is cross-checked against Image Area: if they disagree by more
    than 10% on either axis, pixel_size_trusted is False and the size never
    drives display scaling (see physical_scale.scaling_pixel_size_um).
    Binning is only recorded: the instrument software re-interpolates binned
    images back onto the same grid with unchanged XResolution.

    Keys (each only when present and parseable): instrument, model,
    software, serial_number, datetime, binning, image_area_mm ([w, h]),
    exposure_s, imaging_mode, pixel_size_um, pixel_size_source
    ("iq800_xresolution"), pixel_size_trusted, image_area_check.
    """
    try:
        with tifffile.TiffFile(str(path)) as tif:
            page = tif.pages[0]
            tags = page.tags

            model_tag = tags.get(272)
            model = str(model_tag.value).strip() if model_tag is not None else ""
            desc_tag = tags.get(270)
            desc = desc_tag.value if desc_tag is not None else ""
            if isinstance(desc, bytes):
                desc = desc.decode("utf-8", "replace")
            fields = _parse_key_value_description(str(desc))
            instrument = fields.get("Instrument", "")

            if _IQ800_NAME not in model.lower() and _IQ800_NAME not in instrument.lower():
                return {}

            result: dict = {"instrument": "Amersham ImageQuant 800"}
            result["model"] = model or instrument

            software = fields.get("Software")
            if not software and tags.get(305) is not None:
                software = str(tags.get(305).value)
            if software:
                result["software"] = software
            if fields.get("Serial number"):
                result["serial_number"] = fields["Serial number"]
            if tags.get(306) is not None:
                result["datetime"] = str(tags.get(306).value)
            if fields.get("Binning"):
                result["binning"] = fields["Binning"]
            area = _parse_area_mm(fields.get("Image Area", ""))
            if area is not None:
                result["image_area_mm"] = area
            exposure = _parse_seconds(fields.get("Exposure time", ""))
            if exposure is not None:
                result["exposure_s"] = exposure
            if fields.get("Imaging mode"):
                result["imaging_mode"] = fields["Imaging mode"]

            pixel_size_um = _tiff_pixel_size_um(tags)
            if pixel_size_um is not None:
                result["pixel_size_um"] = pixel_size_um
                result["pixel_size_source"] = "iq800_xresolution"
                trusted = True
                if area is not None:
                    width_px, height_px = int(page.imagewidth), int(page.imagelength)
                    computed = [width_px * pixel_size_um / 1000.0, height_px * pixel_size_um / 1000.0]
                    rel = max(abs(c - float(n)) / float(n) for c, n in zip(computed, area))
                    trusted = rel <= _IQ800_AREA_TOLERANCE
                    result["image_area_check"] = {
                        "computed_mm": [round(c, 2) for c in computed],
                        "max_relative_difference": round(rel, 4),
                    }
                result["pixel_size_trusted"] = trusted

            return result
    except Exception:
        return {}


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


_SAFE_COMPONENT_RE = re.compile(r"^[A-Za-z0-9._-]+$")


def _safe_component(value: str) -> bool:
    """
    True only if *value* is safe to use as a single filesystem path
    component: non-empty, at most 64 characters, drawn only from
    [A-Za-z0-9._-], and not exactly "." or "..".

    Deliberately not tied to any particular id format (e.g. the
    proj_<10 hex> generator) — a future id scheme must not break import.
    """
    if not value or len(value) > 64:
        return False
    if value in (".", ".."):
        return False
    return bool(_SAFE_COMPONENT_RE.match(value))


def _safe_member_name(name: str) -> bool:
    """
    True only if *name* is a well-formed, relative zip member path: no
    leading "/", no backslash, and no "", "." or ".." path component.
    """
    if not name or name.startswith("/") or "\\" in name:
        return False
    return all(part not in ("", ".", "..") for part in name.split("/"))


def _resolve_contained(base_dir: Path, *components: str) -> Path | None:
    """
    Join base_dir with components and return the resolved path only if it
    is still inside base_dir. Returns None if it would escape — defence in
    depth on top of _safe_component, not a substitute for it.
    """
    dest = base_dir.joinpath(*components).resolve()
    if not dest.is_relative_to(base_dir.resolve()):
        return None
    return dest


def _safe_cache_component(value: str) -> str:
    """
    Return *value* unchanged if it is safe to interpolate into a cache
    filename (same rules as _safe_component); otherwise return a stable,
    deterministic fallback derived from its SHA-256 digest.

    A fallback rather than a rejection is deliberate: a malformed id (e.g.
    one that arrived via a Stage-2-hardened but not otherwise hostile
    project.json) must not make an otherwise valid project unopenable. The
    cache is derived data, regenerated on demand, and can safely be keyed on
    a sanitised name — nothing depends on the cache filename matching the
    id verbatim.
    """
    if _safe_component(value):
        return value
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]


# --- .pbarchive resource limits -----------------------------------------
# Archives are untrusted input in the ordinary case: .pbarchive exists so
# projects can move between labs, so a malicious or merely corrupt archive
# is expected traffic, not an edge case. These bound how much memory a
# single import_archive() call can be made to allocate.
#
# A 2000x1500 16-bit Typhoon scan is about 6 MB, so 512 MB per member is
# generous for any single acquisition; 4 GB total covers a large
# multi-blot project. MAX_ARCHIVE_MEMBERS bounds the member-count scan
# itself.
#
# MAX_COMPRESSION_RATIO applies to binary assets only (see check_ratio on
# _read_member_limited) — manifest.json and project.json are exempt.
# Measured: a real 2000x1500 16-bit Typhoon TIFF compresses at ~1.7:1 (image
# data is near-incompressible, nowhere near the cap), but a realistic
# project.json with 4,000 operation-log entries compresses at ~201:1 —
# repeated field names, repeated timestamp prefixes, and two 64-char hex
# hashes per entry make log-heavy JSON legitimately, not suspiciously,
# compressible, and a long-running project could climb several times
# higher. The ratio heuristic exists to flag content that is suspiciously
# compressible; applying it to JSON risks rejecting a valid archive for no
# security gain, since MAX_MEMBER_UNCOMPRESSED_BYTES and
# MAX_TOTAL_UNCOMPRESSED_BYTES already bound every member's absolute size —
# those are the checks that actually stop a decompression bomb.
MAX_MEMBER_UNCOMPRESSED_BYTES = 512 * 1024 * 1024   # a single source TIFF
MAX_TOTAL_UNCOMPRESSED_BYTES = 4 * 1024 * 1024 * 1024
MAX_ARCHIVE_MEMBERS = 10_000
MAX_COMPRESSION_RATIO = 1000                # per member, uncompressed / compressed; binary assets only
MAX_MANIFEST_BYTES = 16 * 1024 * 1024


def _read_member_limited(
    zf: "zipfile.ZipFile", name: str, max_bytes: int, check_ratio: bool = True,
) -> bytes:
    """
    Read a zip member's contents under hard size and (optionally) compression-
    ratio caps.

    ZipInfo.file_size (the declared uncompressed size) is attacker-controlled
    and can understate the real payload, so it is checked up front only as
    an early exit — the actual guarantee is the running total accumulated
    while streaming the member via zf.open(), which aborts the moment it
    would exceed max_bytes regardless of what the header claimed. Both
    checks are required; neither alone is sufficient.

    check_ratio=False skips only the compression-ratio test; the declared-
    size early exit, the streaming running-total cap, and the BadZipFile
    rejection path below are unaffected. Callers pass False for JSON
    members (manifest.json, project.json), where legitimate content is
    routinely far more compressible than the ratio heuristic assumes — see
    the comment on MAX_COMPRESSION_RATIO.

    Raises ValueError if the declared size, the compression ratio (when
    checked), or the actual streamed size exceeds its limit.
    """
    info = zf.getinfo(name)

    if info.file_size > max_bytes:
        raise ValueError(
            f"declared uncompressed size {info.file_size} exceeds the {max_bytes}-byte limit"
        )

    if check_ratio:
        ratio = info.file_size / max(info.compress_size, 1)
        if ratio > MAX_COMPRESSION_RATIO:
            raise ValueError(
                f"compression ratio {ratio:.0f}:1 exceeds the {MAX_COMPRESSION_RATIO}:1 limit"
            )

    chunks: list[bytes] = []
    total = 0
    try:
        with zf.open(name) as fh:
            while True:
                chunk = fh.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise ValueError(
                        f"actual uncompressed size exceeds the {max_bytes}-byte limit "
                        f"(declared size understated the real payload)"
                    )
                chunks.append(chunk)
    except zipfile.BadZipFile as exc:
        # CPython's ZipExtFile caps a read at the DECLARED file_size (it
        # cannot itself be tricked into over-reading), so a lied-small
        # file_size does not let more bytes through — it instead truncates
        # the read and raises a CRC mismatch here, since the truncated data
        # no longer matches the header's recorded checksum of the full
        # payload. That is exactly the "declared size understates the real
        # payload" case surfacing through a different door; it must be
        # treated as a rejection too, not left to crash the whole import.
        raise ValueError(
            f"corrupt or inconsistent member (declared size does not match "
            f"the actual data): {exc}"
        ) from exc

    return b"".join(chunks)


class ProjectReadOnlyError(RuntimeError):
    """A save was refused: the project is open read-only in this window."""


def atomic_write_text(path: Path, text: str) -> None:
    """Write text to path atomically: a temp file in the same folder,
    flushed and fsynced, then os.replace()d over path. A crash or error
    mid-write leaves the previous file intact, and a reader never sees a
    half-written file. The temp file (".<name>.*.tmp") is removed on any
    failure; it never matches a "*/project.json" glob."""
    path = Path(path)
    fd, tmp = tempfile.mkstemp(
        prefix=f".{path.stem}.", suffix=f"{path.suffix}.tmp", dir=path.parent,
    )
    try:
        # mkstemp creates 0600; keep the mode the file had (or the usual 0644).
        try:
            mode = path.stat().st_mode & 0o777
        except OSError:
            mode = 0o644
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            os.chmod(tmp, mode)
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _on_disk_format_version(path: Path) -> int | None:
    """format_version of an existing project.json, None if absent/unreadable."""
    try:
        return read_format_version(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, UnicodeDecodeError, ValueError):
        return None


def _lab_library_text(library: LabLibrary) -> str:
    return dumps_strict(library.model_dump(mode="json"), indent=2, ensure_ascii=False) + "\n"


@dataclass
class Workspace:
    root: Path
    # Projects open read-only in this window: save_project refuses them.
    read_only_ids: set[str] = field(default_factory=set)
    # Edit locks this process holds: project id -> lock token.
    held_locks: dict[str, str] = field(default_factory=dict)

    @property
    def assets_dir(self) -> Path: return self.root / "assets"
    @property
    def projects_dir(self) -> Path: return self.root / "projects"
    @property
    def presets_dir(self) -> Path: return self.root / "presets"

    def ensure(self) -> None:
        self.assets_dir.mkdir(parents=True, exist_ok=True)
        self.projects_dir.mkdir(parents=True, exist_ok=True)
        self.presets_dir.mkdir(parents=True, exist_ok=True)

        # Legend suggestions history (editable dropdown memory)
        sugg = self.presets_dir / "legend_suggestions.json"
        if not sugg.exists():
            sugg.write_text('{"items":[]}\n', encoding="utf-8")

        # Protein label suggestions history (editable dropdown memory)
        protein_sugg = self.presets_dir / "protein_label_suggestions.json"
        if not protein_sugg.exists():
            protein_sugg.write_text('{"items":[]}\n', encoding="utf-8")

        marker_sets = self.presets_dir / "protein_ladders.json"
        if not marker_sets.exists():
            default = MarkerSetLibrary(items=[
                MarkerSet(
                    id="pageruler_plus_prestained",
                    name="PageRuler Plus Prestained",
                    unit="kDa",
                    bands=[
                        MarkerBand(kda=250, label="250"),
                        MarkerBand(kda=130, label="130"),
                        MarkerBand(kda=100, label="100", highlight=True),
                        MarkerBand(kda=70, label="70"),
                        MarkerBand(kda=55, label="55", highlight=True),
                        MarkerBand(kda=35, label="35"),
                        MarkerBand(kda=25, label="25"),
                        MarkerBand(kda=15, label="15"),
                        MarkerBand(kda=10, label="10"),
                    ],
                )
            ])
            marker_sets.write_text(default.model_dump_json(indent=2) + "\n", encoding="utf-8")

        # Lab book library (antibodies, method presets): created empty.
        lab_library = self.lab_library_file
        if not lab_library.exists():
            atomic_write_text(lab_library, _lab_library_text(LabLibrary()))

    @property
    def lab_library_file(self) -> Path:
        return self.presets_dir / "lab_library.json"

    def read_lab_library(self) -> tuple[LabLibrary, str | None]:
        """(library, None), or (empty library, why) if the file cannot be
        read or is not a valid library. The file is never overwritten here:
        a library that does not load is left as it is, for the user to fix."""
        self.ensure()
        path = self.lab_library_file
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return LabLibrary.model_validate(data), None
        except (OSError, UnicodeDecodeError, ValueError) as e:   # ValidationError is a ValueError
            return LabLibrary(), f"{path} could not be read: {e}"

    def load_lab_library(self) -> LabLibrary:
        """The library; empty if its file cannot be read (see read_lab_library)."""
        return self.read_lab_library()[0]

    def save_lab_library(self, library: LabLibrary) -> None:
        self.ensure()
        atomic_write_text(self.lab_library_file, _lab_library_text(library))

    def import_asset(self, src_path: str) -> tuple[str, Path]:
        self.ensure()
        src = Path(src_path)
        digest = sha256_file(str(src))
        dest_dir = self.assets_dir / digest
        dest_dir.mkdir(parents=True, exist_ok=True)
        ext = src.suffix.lower() or ".bin"
        dest_file = dest_dir / f"original{ext}"
        if not dest_file.exists():
            dest_file.write_bytes(src.read_bytes())
        return digest, dest_file

    def save_project(self, project: Project) -> Path:
        self.ensure()
        proj_dir = self.projects_dir / project.project.id
        proj_dir.mkdir(parents=True, exist_ok=True)
        path = proj_dir / "project.json"
        if project.project.id in self.read_only_ids:
            raise ProjectReadOnlyError(
                f"Project {project.project.name!r} is open read-only; it was not saved."
            )
        # Never save over a project written by a newer PysternBlot (e.g. one
        # opened with "Open anyway" and upgraded by the other app meanwhile).
        on_disk = _on_disk_format_version(path)
        if on_disk is not None and on_disk > PROJECT_FORMAT_VERSION:
            raise ProjectFormatTooNewError(on_disk, path)
        # project_json_text: the conversion entry, the lowest format, an
        # unrecognised canvas kept as stored.
        atomic_write_text(path, project_json_text(project))
        return path

    # ------------------------------------------------------------------
    # Edit locks (project_lock.py). Reading never needs one.
    # ------------------------------------------------------------------
    def project_dir(self, project_id: str) -> Path:
        return self.projects_dir / project_id

    def acquire_lock(self, project_id: str) -> project_lock.LockResult:
        result = project_lock.acquire(
            self.project_dir(project_id), frozenset(self.held_locks.values()),
        )
        if result.acquired:
            self.held_locks[project_id] = result.token
        return result

    def force_lock(self, project_id: str) -> str:
        token = project_lock.force(self.project_dir(project_id))
        self.held_locks[project_id] = token
        return token

    def release_lock(self, project_id: str) -> None:
        token = self.held_locks.pop(project_id, None)
        project_dir = self.project_dir(project_id)
        if project_lock.release(project_dir, token):
            # A project opened from outside the workspace and never saved
            # leaves a folder holding only the lock: remove it if now empty,
            # so it does not look like an existing project (archive import).
            # os.rmdir only, never rmtree: it removes nothing but an empty
            # folder, and fails (ignored) if any file or folder is left in it.
            try:
                project_dir.rmdir()
            except OSError:
                pass

    def release_all_locks(self) -> None:
        for project_id in list(self.held_locks):
            self.release_lock(project_id)

    def still_holds_lock(self, project_id: str) -> bool:
        token = self.held_locks.get(project_id)
        return bool(token) and project_lock.still_ours(self.project_dir(project_id), token)

    def locked_by_other(self, project_id: str) -> project_lock.LockInfo | None:
        """The live holder of another process's lock on this project, else
        None (no lock, our own lock, or a stale one). An unreadable lock is
        reported as held, by an unknown holder."""
        path = project_lock.lock_path(self.project_dir(project_id))
        if not path.exists():
            return None
        holder = project_lock.LockInfo.from_file(path)
        own = frozenset(self.held_locks.values())
        if holder is None:
            return project_lock.LockInfo("unknown host", 0, "", "", "unknown time")
        if holder.token in own or project_lock.is_stale(holder, own):
            return None
        return holder

    def _refuse_if_locked_by_other(self, project_id: str) -> None:
        holder = self.locked_by_other(project_id)
        if holder is not None:
            raise ProjectReadOnlyError(
                "This project is being edited in another PysternBlot "
                f"({holder.describe()}); it was not changed."
            )

    def set_project_archived(self, project_path: str, archived: bool) -> None:
        """Flip the is_archived flag on a project and persist it to disk."""
        project = self.load_project(project_path)
        old_value = project.project.is_archived
        if old_value != archived:
            self._refuse_if_locked_by_other(project.project.id)
        elif self.locked_by_other(project.project.id) is not None:
            return   # nothing to change, and the other window owns the file
        project.project.is_archived = archived
        now = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat()
        append_log_entry(
            project,
            OperationLogEntry(
                timestamp_utc=now,
                operation="archived" if archived else "unarchived",
                target_type="project",
                target_id=project.project.id,
                field="project.is_archived",
                old_value=old_value,
                new_value=archived,
            ),
        )
        self.save_project(project)

    def rename_project(self, project: Project, new_name: str) -> Path:
        self._refuse_if_locked_by_other(project.project.id)
        old_name = project.project.name
        now = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat()
        project.project.name = new_name
        project.project.modified_utc = now
        append_log_entry(
            project,
            OperationLogEntry(
                timestamp_utc=now,
                operation="project_renamed",
                target_type="project",
                target_id=project.project.id,
                field="project.name",
                old_value=old_name,
                new_value=new_name,
            ),
        )
        return self.save_project(project)

    def load_project(self, project_json_path: str) -> Project:
        raw = json.loads(Path(project_json_path).read_text(encoding="utf-8"))
        # Refuse a newer format before building anything: never half-loaded.
        check_supported(raw, project_json_path)
        data = raw
        # Migrated, panel.canvas repaired (migrations.normalize_canvas).
        project = project_from_dict(raw)
        # Migrate old projects that pre-date crop_template: seed from first blot's crop w/h.
        if "crop_template" not in data.get("panel", {}) and project.panel.blots:
            first = project.panel.blots[0]
            project.panel.crop_template = CropTemplate(w=first.crop.w, h=first.crop.h)
        # Migrate projects that pre-date physical scaling: read ImageQuant 800
        # metadata from the stored originals, then set the reference pixel
        # size. Every change is logged; for a project whose images share one
        # pixel size the scale factor is 1 everywhere and nothing renders
        # differently.
        self._backfill_iq800_metadata(project)
        reconcile_reference_pixel_size(project)
        return project

    def _backfill_iq800_metadata(self, project: Project) -> None:
        """Fill in ImageQuant 800 acquisition metadata for blot and overlay
        assets that have none, by re-parsing the stored original. Overlay
        assets without an AssetEntry get one, but only when they are IQ800
        files (so other projects are left untouched)."""
        now = (
            datetime.datetime.now(datetime.timezone.utc)
            .replace(microsecond=0)
            .isoformat()
        )

        def _log(sha: str, meta: dict) -> None:
            append_log_entry(
                project,
                OperationLogEntry(
                    timestamp_utc=now,
                    operation="iq800_metadata_backfilled",
                    target_type="asset",
                    target_id=sha,
                    asset_sha256=sha,
                    field="acquisition_metadata",
                    old_value=None,
                    new_value=meta,
                    note="ImageQuant 800 metadata read from the stored original on project load.",
                ),
            )

        for sha, asset in project.assets.items():
            if asset.acquisition_metadata:
                continue
            try:
                meta = parse_iq800_metadata(self.asset_original_file(sha))
            except FileNotFoundError:
                continue
            if meta:
                asset.acquisition_metadata = meta
                _log(sha, meta)

        for blot in project.panel.blots:
            sha = blot.overlay_asset_sha256
            if not sha or sha in project.assets:
                continue
            try:
                path = self.asset_original_file(sha)
            except FileNotFoundError:
                continue
            meta = parse_iq800_metadata(path)
            if meta:
                project.assets[sha] = AssetEntry(
                    sha256=sha, stored_original_path=str(path), acquisition_metadata=meta,
                )
                _log(sha, meta)
    
    def load_legend_suggestions(self) -> list[str]:
        self.ensure()
        path = self.presets_dir / "legend_suggestions.json"
        if not path.exists():
            path.write_text('{"items":[]}\n', encoding="utf-8")
            return []
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            items = data.get("items", [])
            # unique + stable order
            seen = set()
            out = []
            for s in items:
                s = str(s).strip()
                if s and s not in seen:
                    out.append(s)
                    seen.add(s)
            return out
        except Exception:
            return []

    def save_legend_suggestions(self, items: list[str]) -> None:
        self.ensure()
        path = self.presets_dir / "legend_suggestions.json"
        seen = set()
        out = []
        for s in items:
            s = str(s).strip()
            if s and s not in seen:
                out.append(s)
                seen.add(s)
        path.write_text(dumps_strict({"items": out}, indent=2) + "\n", encoding="utf-8")

    def load_protein_label_suggestions(self) -> list[str]:
        self.ensure()
        path = self.presets_dir / "protein_label_suggestions.json"
        if not path.exists():
            path.write_text('{"items":[]}\n', encoding="utf-8")
            return []
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            items = data.get("items", [])
            seen = set()
            out = []
            for s in items:
                s = str(s).strip()
                if s and s not in seen:
                    out.append(s)
                    seen.add(s)
            return out
        except Exception:
            return []

    def save_protein_label_suggestions(self, items: list[str]) -> None:
        self.ensure()
        path = self.presets_dir / "protein_label_suggestions.json"
        seen = set()
        out = []
        for s in items:
            s = str(s).strip()
            if s and s not in seen:
                out.append(s)
                seen.add(s)
        path.write_text(dumps_strict({"items": out}, indent=2) + "\n", encoding="utf-8")

    def load_antibody_name_suggestions(self) -> list[str]:
        self.ensure()
        path = self.presets_dir / "antibody_name_suggestions.json"
        if not path.exists():
            path.write_text('{"items":[]}\n', encoding="utf-8")
            return []
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            items = data.get("items", [])
            seen = set()
            out = []
            for s in items:
                s = str(s).strip()
                if s and s not in seen:
                    out.append(s)
                    seen.add(s)
            return out
        except Exception:
            return []

    def save_antibody_name_suggestions(self, items: list[str]) -> None:
        self.ensure()
        path = self.presets_dir / "antibody_name_suggestions.json"
        seen = set()
        out = []
        for s in items:
            s = str(s).strip()
            if s and s not in seen:
                out.append(s)
                seen.add(s)
        path.write_text(dumps_strict({"items": out}, indent=2) + "\n", encoding="utf-8")

    def create_new_project(self, name: str, app_version: str = _pysternblot_version) -> Path:
        """
        Create a new project folder and a minimal project.json, return its path.
        """
        self.ensure()
        project_id = "proj_" + uuid.uuid4().hex[:10]
        now = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")

        # Minimal but valid-ish structure for our current code paths.
        project_data = {
            "project": {
                "id": project_id,
                "name": name,
                "created_utc": now,
                "modified_utc": now,
                "app_version": app_version,
                "license": "GPL-3.0-only",
                # A new project has no canvas: the lowest format that
                # describes it (migrations.required_format_version).
                "format_version": 1,
            },
            "assets": {},
            "marker_sets": [],
            "panel": {
                "style": {
                    "font_family": "Arial",
                    "font_size_pt": 10,
                    "top_header_height_px": 80,
                    "ladder_col_width_px": 60,
                    "protein_col_width_px": 120,
                    "gap_between_blots_px": 12,
                    "border_enabled": True,
                    "border_width_px": 1,
                },
                "lane_layout": {
                    "mode": "manual_n_lanes",
                    "n_lanes_manual": 2,
                    "header_block": {
                        "left_title": "",
                        "groups": [{"label": "", "n_lanes": 2, "underline": True}],
                        "condition_rows": [{"values": ["", ""], "unit_right": ""}],
                        "span_rows": [],
                    },
                },
                "blots": [],
                "layout": {"stack_mode": "vertical_stack", "order": []},
                "legend": {"mode": "protein", "upper_rows": [], "lower_rows": []},
                "crop_template": {"w": 300.0, "h": 200.0},
            },
        }

        proj_dir = self.projects_dir / project_id
        proj_dir.mkdir(parents=True, exist_ok=True)
        path = proj_dir / "project.json"
        atomic_write_text(path, dumps_strict(project_data, indent=2))
        return path
    
    def asset_original_file(self, sha256: str) -> Path:
        """
        Return the stored original file path for an asset sha256.
        We store as assets/<sha>/original.<ext>
        """
        d = self.assets_dir / sha256
        if not d.exists():
            raise FileNotFoundError(f"Asset folder not found: {d}")
        # find original.*
        matches = list(d.glob("original.*"))
        if not matches:
            raise FileNotFoundError(f"No original.* found in {d}")
        return matches[0]

    def ensure_blot_crop_preview(self, blot, panel, channel_index: int = -1, *, project=None,
                                 on_render=None) -> Path:
        """
        Generate/update a 16-bit crop preview TIFF from blot settings.

        channel_index == -1 (default): ECL path — uses blot.asset_sha256 and blot.display.
            Cache: assets/<blot.asset_sha256>/preview_crop_<blot.id>.tif
        channel_index >= 0: NIR path — uses blot.channels[channel_index].asset_sha256 and .display.
            Cache: assets/<channel.asset_sha256>/preview_crop_<blot.id>_ch<channel_index>.tif

        The renderer's arguments come from crop_render_args (position from
        the crop's x/y, size from panel.crop_template in this blot's native
        pixels when `project` is given). The cached TIFF is always in
        native pixels: source data is never resampled.
        Levels → rotation → flip → crop, all in 16-bit. The work is done by
        levels_rotate_flip_crop_uint16, which processes only the crop window
        and is bit-identical to running that sequence on the full image.

        on_render, if given, is called as on_render(args, img, cropped) after
        the preview is saved: the CropRenderArgs, the loaded original and the
        rendered crop, so a caller can measure the render (e.g. the levels
        readout, via levels_clipping_counts) without loading or rendering
        twice.
        """
        path, img, args, cropped = self._render_crop_preview(
            blot, panel, channel_index, project=project,
        )
        if on_render is not None:
            on_render(args, img, cropped)
        return path

    def _render_crop_preview(self, blot, panel, channel_index: int, *, project=None):
        self.ensure()
        args = crop_render_args(blot, panel, channel_index, project=project)
        original_path = self.asset_original_file(args.sha256)
        img = load_image_as_uint16(original_path)

        # Levels -> rotate -> flip -> crop, processing only the pixels the
        # crop window needs; identical to the full-image sequence.
        cropped = args.render(img)

        out_path = self.assets_dir / args.sha256 / args.cache_name
        save_uint16_tiff(cropped, out_path)

        return out_path, img, args, cropped

    def marker_sets_file(self) -> Path:
        self.ensure()
        return self.presets_dir / "protein_ladders.json"

    def load_marker_sets(self) -> MarkerSetLibrary:
        self.ensure()
        path = self.presets_dir / "protein_ladders.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return MarkerSetLibrary.model_validate(data)
        except Exception:
            return MarkerSetLibrary(items=[])

    def save_marker_sets(self, library: MarkerSetLibrary) -> None:
        self.ensure()
        path = self.presets_dir / "protein_ladders.json"
        path.write_text(library.model_dump_json(indent=2) + "\n", encoding="utf-8")

    def import_nir_blot_typhoon(
        self,
        file_paths: list[Path],
        project: Project,
    ) -> tuple[list[BlotChannel], dict[str, dict]]:
        """
        Import 1 or 2 Typhoon NIR channel files into the workspace and return
        a (channels, sha_to_inf_meta) tuple.

        channels           — BlotChannel objects sorted by channel_index ascending.
        sha_to_inf_meta    — {sha256: acquisition_metadata} for any channel whose
                             sibling .inf sidecar was found and parsed; empty dict
                             when no .inf is present (clean no-op).

        Each file is hashed and stored via import_asset (SHA256-deduplicated).
        Metadata is read from TIFF Tag 270 via parse_typhoon_tag270 and from the
        sibling .inf sidecar (same stem, .inf extension) via parse_typhoon_inf.
        The .inf lookup is performed here against the original source path fp,
        before the caller creates AssetEntry objects; the asset store holds only
        the .tif.
        One OperationLogEntry is appended to project.operation_log per channel.
        The caller is responsible for attaching the returned channels to a Blot,
        populating project.assets, and saving the project.
        """
        # Refuse duplicate channel indices before anything is stored.
        check_nir_channel_indices(file_paths)

        # Collect (channel_index, sha256, tag270_meta, inf_meta) per file.
        entries: list[tuple[int, str, dict, dict]] = []
        for i, fp in enumerate(file_paths):
            sha, _ = self.import_asset(str(fp))
            meta: dict = {}
            try:
                with Image.open(str(fp)) as im:
                    tag270 = im.tag_v2.get(270, "")
                meta = parse_typhoon_tag270(tag270)
            except Exception:
                pass

            # .inf sidecar: same stem, .inf extension — fp.with_suffix handles
            # the bracketed channel names (e.g. [IRlong].tif → [IRlong].inf).
            inf_meta: dict = {}
            inf_path = fp.with_suffix(".inf")
            if inf_path.exists():
                inf_meta = parse_typhoon_inf(inf_path)

            # LI-COR files carry no .inf sidecar and no Typhoon Tag 270, so
            # this never conflicts with the above — it only ever adds keys.
            licor_meta = parse_licor_metadata(str(fp))
            if licor_meta:
                inf_meta = {**inf_meta, **licor_meta}

            # Fall back to file order if channel_index is not in metadata.
            idx = meta.get("channel_index")
            if idx is None:
                idx = i
            entries.append((idx, sha, meta, inf_meta))

        entries.sort(key=lambda e: e[0])

        now = (
            datetime.datetime.now(datetime.timezone.utc)
            .replace(microsecond=0)
            .isoformat()
        )
        channels: list[BlotChannel] = []
        sha_to_inf: dict[str, dict] = {}

        for channel_index, sha, meta, inf_meta in entries:
            filter_name = meta.get("filter_name") or ""
            wavelength_nm = meta.get("laser_nm")
            channel_total = meta.get("channel_total") or len(file_paths)

            licor_channel = inf_meta.get("channel")
            channel_label = str(licor_channel) if licor_channel is not None else None
            if channel_label is not None:
                note = f"LI-COR: channel {channel_label}, file {channel_index + 1}/{channel_total}"
            else:
                note = (
                    f"Typhoon: {filter_name}, {wavelength_nm}nm, "
                    f"channel {channel_index + 1}/{channel_total}"
                )
            if inf_meta.get("scale_type"):
                note += f", scale={inf_meta['scale_type']}"

            append_log_entry(
                project,
                OperationLogEntry(
                    timestamp_utc=now,
                    operation="nir_channel_imported",
                    target_type="blot",
                    asset_sha256=sha,
                    note=note,
                ),
            )
            channels.append(
                BlotChannel(
                    asset_sha256=sha,
                    channel_index=channel_index,
                    wavelength_nm=wavelength_nm,
                    filter_name=filter_name or None,
                    channel_label=channel_label,
                )
            )
            if inf_meta:
                sha_to_inf[sha] = inf_meta

        return channels, sha_to_inf

    def export_archive(
        self,
        project_ids: list[str],
        dest_path: Path,
        app_version: str,
    ) -> None:
        self.ensure()

        for pid in project_ids:
            if not (self.projects_dir / pid / "project.json").exists():
                raise FileNotFoundError(f"Project not found in workspace: {pid}")

        # Load projects and collect every referenced asset SHA256.
        projects: dict[str, Project] = {}
        all_sha256s: set[str] = set()

        for pid in project_ids:
            project = self.load_project(str(self.projects_dir / pid / "project.json"))
            projects[pid] = project

            for sha in project.assets:
                all_sha256s.add(sha)

            for blot in project.panel.blots:
                all_sha256s.add(blot.asset_sha256)
                if blot.overlay_asset_sha256:
                    all_sha256s.add(blot.overlay_asset_sha256)

            # Lab-book attachments: stored as assets, referenced only from
            # the lab book; checked on import like every asset member.
            if project.lab_book is not None:
                all_sha256s.update(a.sha256 for a in project.lab_book.attachments)

        # Verify every asset exists on disk before touching the destination file.
        asset_files: dict[str, Path] = {}
        for sha in all_sha256s:
            try:
                asset_files[sha] = self.asset_original_file(sha)
            except FileNotFoundError:
                raise FileNotFoundError(
                    f"Asset {sha} is referenced by a project but is missing from the workspace."
                )

        # Serialise each project exactly once — the bytes written to the zip
        # and the bytes hashed into the manifest must be identical, or the
        # manifest hash could describe content that was never actually
        # written.
        project_json_bytes: dict[str, bytes] = {
            pid: project_json_text(project).encode("utf-8")
            for pid, project in projects.items()
        }
        project_sha256s = {
            pid: hashlib.sha256(data).hexdigest()
            for pid, data in project_json_bytes.items()
        }

        now = (
            datetime.datetime.now(datetime.timezone.utc)
            .replace(microsecond=0)
            .isoformat()
        )
        manifest = {
            "format": "pbarchive",
            "format_version": 2,
            "created_utc": now,
            "app_version": app_version,
            "project_ids": list(project_ids),
            "asset_sha256s": list(all_sha256s),
            "project_sha256s": project_sha256s,
        }

        with zipfile.ZipFile(dest_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("pbarchive/manifest.json", json.dumps(manifest, indent=2))

            for pid, data in project_json_bytes.items():
                zf.writestr(f"pbarchive/projects/{pid}/project.json", data)

            for sha, asset_path in asset_files.items():
                zf.write(str(asset_path), f"pbarchive/assets/{sha}/{asset_path.name}")

    def import_archive(
        self,
        src_path: Path,
        app_version: str,
    ) -> ImportArchiveResult:
        self.ensure()
        result = ImportArchiveResult()

        with zipfile.ZipFile(src_path, "r") as zf:
            # --- Validate manifest ---
            try:
                manifest_bytes = _read_member_limited(
                    zf, "pbarchive/manifest.json", MAX_MANIFEST_BYTES, check_ratio=False,
                )
            except KeyError:
                raise ValueError(
                    "Not a valid .pbarchive file: missing pbarchive/manifest.json"
                )
            except ValueError as exc:
                raise ValueError(f"Invalid .pbarchive manifest: {exc}") from exc

            manifest = json.loads(manifest_bytes.decode("utf-8"))
            if manifest.get("format") != "pbarchive":
                raise ValueError(
                    f"Unknown archive format: {manifest.get('format')!r}"
                )

            format_version = manifest.get("format_version")
            if format_version not in (1, 2):
                raise ValueError(
                    f"Unsupported archive version: {format_version}"
                )
            result.archive_format_version = format_version

            manifest_asset_shas = set(manifest.get("asset_sha256s", []))
            manifest_project_ids = set(manifest.get("project_ids", []))
            manifest_project_hashes: dict[str, str] = manifest.get("project_sha256s") or {}

            # Reject outright before any member is read — a member count this
            # high is itself the attack, independent of any single member's size.
            all_names = zf.namelist()
            if len(all_names) > MAX_ARCHIVE_MEMBERS:
                raise ValueError(
                    f"Archive contains too many members ({len(all_names)} > "
                    f"{MAX_ARCHIVE_MEMBERS}); refusing to import."
                )

            # _safe_member_name is applied to every member up front, before any
            # member is dispatched by prefix — an absolute or backslash-laced
            # name must never reach the loops below, whether or not it happens
            # to also match a "pbarchive/..." prefix.
            names: list[str] = []
            for raw_name in all_names:
                if _safe_member_name(raw_name):
                    names.append(raw_name)
                else:
                    result.integrity_errors.append(
                        f"Rejected archive member with an unsafe path: {raw_name!r}"
                    )

            # ================================================================
            # PASS 1 — validate everything; nothing is written below this
            # point until every member has been checked.
            # ================================================================

            # Running total across every member actually read in this pass —
            # independent of any single member's own cap, since many
            # individually-legal members can still exhaust memory in
            # aggregate. Once exceeded, the whole import is aborted: pass 2
            # is skipped entirely, so nothing already-validated is written.
            running_total_bytes = 0
            total_exceeded = False

            # --- Assets ---
            valid_assets: dict[str, tuple[str, bytes]] = {}  # sha256 -> (filename, data)
            archive_asset_shas: set[str] = set()

            for name in names:
                if total_exceeded:
                    break
                if not name.startswith("pbarchive/assets/"):
                    continue

                parts = name.split("/")
                # Expected: pbarchive / assets / <sha256> / original.<ext>
                if len(parts) != 4 or not parts[3].startswith("original."):
                    continue

                sha256_in_path, filename = parts[2], parts[3]

                if not _safe_component(sha256_in_path) or not _safe_component(filename):
                    result.integrity_errors.append(
                        f"Rejected asset member with an unsafe component: {name!r}"
                    )
                    continue

                if _resolve_contained(self.assets_dir, sha256_in_path, filename) is None:
                    result.integrity_errors.append(
                        f"Rejected asset member escaping the workspace: {name!r}"
                    )
                    continue

                archive_asset_shas.add(sha256_in_path)

                try:
                    data = _read_member_limited(zf, name, MAX_MEMBER_UNCOMPRESSED_BYTES)
                except ValueError as exc:
                    result.integrity_errors.append(
                        f"Rejected asset member exceeding size limits: {name!r} ({exc})"
                    )
                    continue

                running_total_bytes += len(data)
                if running_total_bytes > MAX_TOTAL_UNCOMPRESSED_BYTES:
                    result.integrity_errors.append(
                        f"Archive exceeds the total uncompressed size limit "
                        f"({MAX_TOTAL_UNCOMPRESSED_BYTES} bytes); import aborted."
                    )
                    total_exceeded = True
                    break

                computed = hashlib.sha256(data).hexdigest()

                if computed != sha256_in_path:
                    result.integrity_errors.append(
                        f"SHA256 mismatch for asset at {name}: "
                        f"path says {sha256_in_path[:12]}…, "
                        f"content hashes to {computed[:12]}…"
                    )
                    continue

                valid_assets[sha256_in_path] = (filename, data)

            # --- Projects ---
            valid_projects: dict[str, Project] = {}
            already_present_project_ids: list[str] = []
            archive_project_ids: set[str] = set()
            all_project_hashes_ok = True

            for name in names:
                if total_exceeded:
                    break
                if not name.startswith("pbarchive/projects/"):
                    continue

                parts = name.split("/")
                # Expected: pbarchive / projects / <project_id> / project.json
                if len(parts) != 4 or parts[3] != "project.json":
                    continue

                project_id, json_name = parts[2], parts[3]

                if not _safe_component(project_id) or not _safe_component(json_name):
                    result.integrity_errors.append(
                        f"Rejected project member with an unsafe component: {name!r}"
                    )
                    continue

                if _resolve_contained(self.projects_dir, project_id) is None:
                    result.integrity_errors.append(
                        f"Rejected project member escaping the workspace: {name!r}"
                    )
                    continue

                archive_project_ids.add(project_id)

                if (self.projects_dir / project_id).exists():
                    already_present_project_ids.append(project_id)
                    continue

                # Hash the bytes exactly as read from the zip — before
                # json.loads, before model validation, and before the
                # imported_from_archive entry is appended. The manifest hash
                # describes the archive's contents, never the imported result.
                try:
                    raw_bytes = _read_member_limited(
                        zf, name, MAX_MEMBER_UNCOMPRESSED_BYTES, check_ratio=False,
                    )
                except ValueError as exc:
                    result.integrity_errors.append(
                        f"Rejected project member exceeding size limits: {name!r} ({exc})"
                    )
                    continue

                running_total_bytes += len(raw_bytes)
                if running_total_bytes > MAX_TOTAL_UNCOMPRESSED_BYTES:
                    result.integrity_errors.append(
                        f"Archive exceeds the total uncompressed size limit "
                        f"({MAX_TOTAL_UNCOMPRESSED_BYTES} bytes); import aborted."
                    )
                    total_exceeded = True
                    break

                if format_version >= 2:
                    expected_hash = manifest_project_hashes.get(project_id)
                    if expected_hash is None:
                        result.integrity_errors.append(
                            f"No manifest hash recorded for project {project_id}; skipped."
                        )
                        all_project_hashes_ok = False
                        continue
                    computed = hashlib.sha256(raw_bytes).hexdigest()
                    if computed != expected_hash:
                        result.integrity_errors.append(
                            f"SHA256 mismatch for project.json at {name}: "
                            f"manifest says {expected_hash[:12]}…, "
                            f"content hashes to {computed[:12]}…"
                        )
                        all_project_hashes_ok = False
                        continue

                try:
                    proj_data = json.loads(raw_bytes.decode("utf-8"))
                    check_supported(proj_data)
                    project = project_from_dict(proj_data)
                except ProjectFormatTooNewError:
                    result.integrity_errors.append(
                        f"Project {project_id} was saved by a newer PysternBlot "
                        f"(format {read_format_version(proj_data)}); skipped. "
                        "Please update PysternBlot to import it."
                    )
                    continue
                except Exception as exc:
                    result.integrity_errors.append(
                        f"Failed to parse project.json for {project_id}: {exc}"
                    )
                    continue

                # save_project() writes to a directory derived from
                # project.project.id, not from the (already-validated) zip
                # path — so the two must agree, or a safely-named archive
                # member could still smuggle a traversal id through the
                # JSON payload itself.
                if project.project.id != project_id:
                    result.integrity_errors.append(
                        f"Project ID mismatch for {name}: archive path says "
                        f"{project_id!r}, JSON declares {project.project.id!r}"
                    )
                    continue

                valid_projects[project_id] = project

            # --- Cross-check manifest inventory against actual archive contents ---
            for sha in sorted(manifest_asset_shas - archive_asset_shas):
                result.integrity_errors.append(
                    f"Asset {sha[:12]}… is listed in the manifest but not found in the archive."
                )
            for sha in sorted(archive_asset_shas - manifest_asset_shas):
                result.integrity_errors.append(
                    f"Asset {sha[:12]}… is present in the archive but not listed in the manifest."
                )
            for pid in sorted(manifest_project_ids - archive_project_ids):
                result.integrity_errors.append(
                    f"Project {pid} is listed in the manifest but not found in the archive."
                )
            for pid in sorted(archive_project_ids - manifest_project_ids):
                result.integrity_errors.append(
                    f"Project {pid} is present in the archive but not listed in the manifest."
                )

            result.project_integrity_verified = format_version >= 2 and all_project_hashes_ok

            # ================================================================
            # PASS 2 — write only what validated cleanly above. If the total
            # size budget was exceeded, the whole import is aborted: even
            # members that individually validated earlier in this pass are
            # discarded, so nothing from this archive touches disk.
            # ================================================================

            if not total_exceeded:
                for sha, (filename, data) in valid_assets.items():
                    dest_dir = self.assets_dir / sha
                    if dest_dir.exists():
                        result.skipped_asset_count += 1
                    else:
                        dest_dir.mkdir(parents=True, exist_ok=True)
                        (dest_dir / filename).write_bytes(data)
                        result.imported_asset_count += 1

                result.skipped_project_ids.extend(already_present_project_ids)

                for project_id, project in valid_projects.items():
                    now = (
                        datetime.datetime.now(datetime.timezone.utc)
                        .replace(microsecond=0)
                        .isoformat()
                    )
                    append_log_entry(
                        project,
                        OperationLogEntry(
                            timestamp_utc=now,
                            operation="imported_from_archive",
                            target_type="project",
                            target_id=project_id,
                            note=f"Imported from archive: {src_path.name}",
                        ),
                    )

                    self.save_project(project)
                    result.imported_project_ids.append(project_id)

        return result
