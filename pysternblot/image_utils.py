# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only

from __future__ import annotations

import math
import re
import struct
from pathlib import Path
from typing import Literal, NamedTuple

import numpy as np
import tifffile
from PIL import Image, UnidentifiedImageError
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtCore import Qt

from .models import SaturationStats

# The TRUE on-disk sample format, as reported by load_tiff_source /
# get_bit_depth's internal detection. float16 is always promoted to float32
# in the returned array, but the source_dtype string still says "float16" --
# that distinction only matters for provenance (get_source_bits), never for
# in-memory arithmetic, which always sees float32.
SourceDtype = Literal["uint8", "uint16", "float16", "float32"]


def is_float_source(source_dtype: str) -> bool:
    return source_dtype in ("float16", "float32")


def _detect_source_dtype_lazy(path: str) -> SourceDtype | None:
    """
    Cheaply determine the source dtype WITHOUT decoding pixel data --
    Image.open() is lazy (reads only the header) and TiffPage.dtype is a
    metadata-only property, so this stays cheap enough to call on every UI
    refresh (levels-slider sync, badge visibility, histogram gating).

    Returns None if the format/mode is not recognised by either reader.
    """
    try:
        with Image.open(path) as im:
            mode = im.mode
        if mode in ("I;16", "I;16L", "I;16B"):
            return "uint16"
        if mode in ("L", "P", "RGB", "RGBA", "LA"):
            return "uint8"
        if mode == "F":
            return "float32"
        return None  # Pillow opened it but the mode is not one we handle
    except (UnidentifiedImageError, OSError):
        pass

    try:
        with tifffile.TiffFile(path) as tif:
            dtype = tif.series[0].levels[0].pages[0].dtype
    except Exception:
        return None

    if dtype == np.float16:
        return "float16"
    if dtype == np.float32:
        return "float32"
    if dtype == np.uint8:
        return "uint8"
    if dtype == np.uint16:
        return "uint16"
    return None


def load_tiff_source(path: str | Path) -> tuple[np.ndarray, SourceDtype]:
    """
    The single shared reader for both import paths ("Import blot" and NIR
    import) and for get_bit_depth's full-decode fallback. Routes on
    FORMAT, not on exceptions:

    - Pillow opens the file successfully: dispatch on im.mode. Modes
      I;16/I;16L/I;16B, L, P, RGB, RGBA, LA behave exactly as the pre-existing
      loader did -- existing uint8/uint16 imports are unaffected. Mode "F"
      (Pillow's own 32-bit float mode) goes to the float path too.
    - Pillow raises UnidentifiedImageError or OSError -- it cannot open the
      file at all, e.g. a tiled, multi-page float16 TIFF -- and ONLY then:
      fall back to tifffile, reading exclusively series[0].levels[0].pages[0],
      the full-resolution page. Pyramid levels 1+ are never read, and
      pages[-1] is never read. float16 is promoted to float32 in the
      returned array; uint8/uint16 pass through unchanged.

    Any other Pillow-openable mode, or any other tifffile sample format,
    raises ValueError -- the same "unsupported mode" contract the previous
    loader had, just now also covering the tifffile fallback path.

    Returns (array, source_dtype). source_dtype is the TRUE on-disk dtype
    ("float16" is reported even though the array itself is always float32 in
    memory for float sources -- see SourceDtype).
    """
    path = str(path)

    try:
        with Image.open(path) as im:
            mode = im.mode
            if mode in ("I;16", "I;16L", "I;16B"):
                arr = np.array(im, dtype=np.uint16)
                return np.ascontiguousarray(arr), "uint16"
            if mode == "L":
                arr = np.array(im, dtype=np.uint8)
                return np.ascontiguousarray(arr), "uint8"
            if mode in ("P", "RGB", "RGBA", "LA"):
                grey = im.convert("L")
                arr = np.array(grey, dtype=np.uint8)
                return np.ascontiguousarray(arr), "uint8"
            if mode == "F":
                arr = np.array(im, dtype=np.float32)
                return np.ascontiguousarray(arr), "float32"
            raise ValueError(
                f"Unsupported image mode {mode!r} for {path}. "
                "Accepted: 16-bit grayscale (I;16 family), 8-bit grayscale (L), "
                "palette (P), colour (RGB/RGBA/LA), and 32-bit float (F) modes."
            )
    except (UnidentifiedImageError, OSError):
        pass  # Pillow cannot open this file at all -- try tifffile below.

    with tifffile.TiffFile(path) as tif:
        page = tif.series[0].levels[0].pages[0]
        arr = page.asarray()

    if arr.ndim != 2:
        raise ValueError(
            f"Expected a 2D grayscale image for {path}, got shape {arr.shape}."
        )

    if arr.dtype == np.float16:
        return np.ascontiguousarray(arr.astype(np.float32)), "float16"
    if arr.dtype == np.float32:
        return np.ascontiguousarray(arr), "float32"
    if arr.dtype == np.uint8:
        return np.ascontiguousarray(arr), "uint8"
    if arr.dtype == np.uint16:
        return np.ascontiguousarray(arr), "uint16"

    raise ValueError(
        f"Unsupported TIFF sample format {arr.dtype} for {path} (read via the tifffile fallback)."
    )


def bridge_float_to_uint16(arr: np.ndarray, source_dtype: str = "float32") -> tuple[np.ndarray, dict]:
    """
    Explicit, disclosed linear rescale of a float32 source into uint16, for
    the existing display/crop/preview pipeline -- which is uint16
    throughout and is not being rewritten to be dtype-polymorphic here.

    uint16 = round(v * 65535 / source_max); 0 stays 0. Deliberately NOT a
    percentile stretch: tested on a real LI-COR file, a 0.1-99.9 percentile
    clip lost 183 band-peak pixels irreversibly, while this scale-only
    mapping clips nothing and preserves proportionality exactly. Initial
    display contrast is instead produced by the caller setting
    DisplaySettings.levels_black/white to the 0.1/99.9 percentiles of *this*
    bridged array -- an adjustable, non-destructive display parameter, not a
    step baked into the data itself.

    Edge cases -- never silent, always recorded in the returned dict:
    - source max <= 0 (all-zero or all-negative source): no division;
      scale_factor is None and every pixel maps to 0.
    - NaN/Inf: mapped to 0; their count is recorded (nonfinite_count).
    - negative values: clipped to 0 (uint16 cannot represent negative), but
      never silently -- source_min and the clipped-pixel count are recorded.

    Returns (uint16_array, scale_info). scale_info always has the same keys
    (method, source_dtype, source_min, source_max, scale_factor,
    nonfinite_count, negative_clipped_count), so its shape is predictable
    regardless of which edge cases fired.
    """
    if arr.dtype != np.float32:
        raise TypeError(f"Expected float32 source, got {arr.dtype}")

    finite_mask = np.isfinite(arr)
    nonfinite_count = int(arr.size - np.count_nonzero(finite_mask))

    if finite_mask.any():
        finite_vals = arr[finite_mask]
        source_min = float(finite_vals.min())
        source_max = float(finite_vals.max())
    else:
        source_min = None
        source_max = None

    # Nonfinite pixels carry no usable signal and must never enter the
    # scale-factor computation -- treat them as 0 from here on.
    work = np.where(finite_mask, arr, 0.0).astype(np.float64)

    negative_clipped_count = 0
    if source_min is not None and source_min < 0.0:
        negative_clipped_count = int(np.count_nonzero(finite_mask & (arr < 0.0)))
        work = np.clip(work, 0.0, None)

    if source_max is not None and source_max > 0.0:
        scale_factor = 65535.0 / source_max
        out = np.round(work * scale_factor)
    else:
        scale_factor = None
        out = np.zeros_like(work)

    out = np.clip(out, 0, 65535).astype(np.uint16)

    scale_info = {
        "method": "linear_scale_to_max",
        "source_dtype": source_dtype,
        "source_min": source_min,
        "source_max": source_max,
        "scale_factor": scale_factor,
        "nonfinite_count": nonfinite_count,
        "negative_clipped_count": negative_clipped_count,
    }
    return np.ascontiguousarray(out), scale_info


def get_source_bits(path: str | Path) -> int | None:
    """
    Return the TIFF BitsPerSample tag value for the source's full-resolution
    page, or None if unavailable (not a TIFF, tag absent, unreadable).

    For a float16 LI-COR source this is 16 -- the true on-disk sample width
    -- never the 32 that get_bit_depth() reports after promoting float16 to
    float32 in memory. Metadata-only: does not decode pixel data.
    """
    path = str(path)
    try:
        with tifffile.TiffFile(path) as tif:
            page = tif.series[0].levels[0].pages[0]
            tag = page.tags.get(258)  # BitsPerSample
            if tag is None:
                return None
            value = tag.value
            if isinstance(value, (tuple, list)):
                value = value[0]
            return int(value)
    except Exception:
        return None


def load_image_uint16(path: str | Path) -> np.ndarray:
    """
    Load an image as native grayscale uint16.

    Strict rules:
    - accepts only native 16-bit grayscale images
    - rejects 8-bit, RGB, RGBA, palette, and other modes
    - performs no bit-depth promotion and no color conversion
    """
    path = str(path)

    with Image.open(path) as im:
        if im.mode not in ("I;16", "I;16L", "I;16B"):
            raise ValueError(
                f"Unsupported image mode {im.mode!r} for {path}. "
                "Only native 16-bit grayscale images are accepted."
            )

        arr = np.array(im, dtype=np.uint16)

    if arr.ndim != 2:
        raise ValueError(
            f"Expected a 2D grayscale image for {path}, got shape {arr.shape}."
        )

    return np.ascontiguousarray(arr)


def apply_levels_uint16(
    img: np.ndarray,
    black: int,
    white: int,
    gamma: float,
    invert: bool,
) -> np.ndarray:
    """
    Apply black/white/gamma/invert in 16-bit space.
    Returns uint16.
    """
    if img.dtype != np.uint16:
        raise TypeError(f"Expected uint16 image, got {img.dtype}")

    black = int(black)
    white = int(white)
    gamma = float(gamma)

    if white <= black:
        white = black + 1
    if gamma <= 0:
        gamma = 1.0

    arr = img.astype(np.float32)
    arr = (arr - black) / float(white - black)
    arr = np.clip(arr, 0.0, 1.0)

    inv_gamma = 1.0 / gamma
    arr = np.power(arr, inv_gamma)

    if invert:
        arr = 1.0 - arr

    out = np.round(arr * 65535.0).astype(np.uint16)
    return np.ascontiguousarray(out)


def apply_levels_uint16_lut(
    img: np.ndarray,
    black: int,
    white: int,
    gamma: float,
    invert: bool,
) -> np.ndarray:
    """
    Same result as apply_levels_uint16, via a 65536-entry lookup table.

    The table is built with apply_levels_uint16 itself (levels are pointwise),
    so every value maps exactly as it would there. Faster on full images; used
    by the Original Image view only, exports keep apply_levels_uint16.
    """
    if img.dtype != np.uint16:
        raise TypeError(f"Expected uint16 image, got {img.dtype}")
    lut = apply_levels_uint16(np.arange(65536, dtype=np.uint16), black, white, gamma, invert)
    return np.ascontiguousarray(lut[img])


Region = tuple[int, int, int, int]   # (x, y, w, h) in image pixels


def overlay_auto_levels(
    arr_u16: np.ndarray,
    photometric_min_is_white: bool,
    background_region: Region | None,
) -> tuple[int, int, bool]:
    """Return (black, white, invert) so that the membrane maps to white and
    the markers to black after apply_levels_uint16.

    - invert = photometric_min_is_white: in a MinIsWhite marker image the
      markers are the high raw values; in a MinIsBlack white-light photo,
      the low ones.
    - Background anchor: the median inside background_region (the blot's
      crop, which always sits on the membrane, in raw overlay pixels),
      clipped to the image; without a usable region, the 80th percentile
      (invert) or the 20th (no invert).
    - Marker anchor: p99.9 (invert) or p0.1.
    - invert: black = background, white = p99.9; otherwise black = p0.1,
      white = background. white > black always; both within 0..65535.
    """
    arr = np.asarray(arr_u16)
    if arr.ndim > 2:
        arr = arr[..., 0]
    invert = bool(photometric_min_is_white)
    bg = None
    if background_region is not None and arr.size:
        x, y, w, h = (round(v) for v in background_region)
        x0, y0 = max(0, x), max(0, y)
        x1, y1 = min(arr.shape[1], x + w), min(arr.shape[0], y + h)
        if x1 > x0 and y1 > y0:
            bg = float(np.median(arr[y0:y1, x0:x1]))
    if bg is None:
        bg = float(np.percentile(arr, 80 if invert else 20)) if arr.size else 0.0
    if invert:
        black, white = bg, float(np.percentile(arr, 99.9)) if arr.size else 65535.0
    else:
        black, white = float(np.percentile(arr, 0.1)) if arr.size else 0.0, bg
    black = int(min(max(round(black), 0), 65534))
    white = int(min(max(round(white), 0), 65535))
    if white <= black:
        white = black + 1
    return black, white, invert


def tiff_is_min_is_white(path: str | Path) -> bool:
    """True if path is a TIFF whose first page is PhotometricInterpretation
    = MinIsWhite. Anything else (MinIsBlack, RGB, not a TIFF, unreadable):
    False. Used only to choose the membrane overlay's default polarity;
    pixel loading is unaffected."""
    try:
        with tifffile.TiffFile(str(path)) as tif:
            return tif.pages[0].photometric == tifffile.PHOTOMETRIC.MINISWHITE
    except (tifffile.TiffFileError, OSError, ValueError, IndexError):   # not a TIFF, unreadable
        return False


def overlay_region_in_original(
    crop_x: float, crop_y: float, crop_w: float, crop_h: float,
    shape: tuple[int, ...],
    rotation_deg: float = 0.0,
    flip_horizontal: bool = False,
    flip_vertical: bool = False,
) -> Region:
    """The crop rectangle, given in the displayed image (levels -> rotate
    (rotate_uint16, expand=False) -> flips), as a rectangle of the same size
    in the raw image: its centre mapped back (flips undone, rotation undone
    about the image centre). Exact without rotation; at an angle, a box of
    the crop's size around the same spot."""
    h_img, w_img = int(shape[0]), int(shape[1])
    cx, cy = float(crop_x) + crop_w / 2.0, float(crop_y) + crop_h / 2.0
    if flip_horizontal:
        cx = w_img - cx
    if flip_vertical:
        cy = h_img - cy
    t = math.radians(float(rotation_deg))
    dx, dy = cx - w_img / 2.0, cy - h_img / 2.0
    # rotate_uint16 turns the content counter-clockwise on screen (y down):
    # display = R(t) raw about the centre, so raw = R(-t) display.
    rx = math.cos(t) * dx - math.sin(t) * dy + w_img / 2.0
    ry = math.sin(t) * dx + math.cos(t) * dy + h_img / 2.0
    return (round(rx - crop_w / 2.0), round(ry - crop_h / 2.0),
            round(crop_w), round(crop_h))


def rotate_uint16(
    img: np.ndarray,
    rotation_deg: float,
    expand: bool = False,
) -> np.ndarray:
    """
    Rotate a uint16 grayscale image while preserving high bit depth.

    Uses Pillow in 32-bit integer mode ("I") for the transform, then clips
    back to uint16. No 8-bit conversion is involved.

    Parameters
    ----------
    img : np.ndarray
        2D uint16 grayscale image.
    rotation_deg : float
        Rotation angle in degrees.
    expand : bool
        If True, Pillow expands the output canvas to contain the whole rotated
        image. If False, the output canvas keeps the original width/height and
        overflowing corners are clipped.
    """
    if img.dtype != np.uint16:
        raise TypeError(f"Expected uint16 image, got {img.dtype}")

    if abs(float(rotation_deg)) < 1e-6:
        return np.ascontiguousarray(img)

    pil = Image.fromarray(img.astype(np.int32), mode="I")

    rotated = pil.rotate(
        float(rotation_deg),
        resample=Image.Resampling.BICUBIC,
        expand=bool(expand),
        fillcolor=0,
    )

    arr = np.array(rotated, dtype=np.int32)
    arr = np.clip(arr, 0, 65535).astype(np.uint16)

    return np.ascontiguousarray(arr)


def crop_uint16(img: np.ndarray, x: int, y: int, w: int, h: int) -> np.ndarray:
    """
    Crop a uint16 image with clamping.
    """
    ih, iw = img.shape[:2]

    x = max(0, min(int(x), max(0, iw - 1)))
    y = max(0, min(int(y), max(0, ih - 1)))
    w = max(1, min(int(w), iw - x))
    h = max(1, min(int(h), ih - y))

    return np.ascontiguousarray(img[y:y + h, x:x + w])


# Pillow's rotate() fast paths (copy / transpose) for these angles; the
# crop-window path below only reproduces its affine-transform path.
_ROTATE_FAST_PATH_ANGLES = (0.0, 90.0, 180.0, 270.0)
# Bicubic samples a 4x4 neighbourhood; 4 px of margin around the source
# bounding box keeps every sample (and Pillow's edge clamping) identical.
_BICUBIC_PAD = 4


class _RotationWindow(NamedTuple):
    """The displayed crop window and Pillow's destination->source matrix."""
    x: int          # window, clamped exactly like crop_uint16 (displayed frame)
    y: int
    w: int
    h: int
    rx: int         # the same window in the rotated, unflipped frame
    ry: int
    matrix: tuple[float, float, float, float, float, float]   # (a, b, c, d, e, f)


def _rotation_window(
    iw: int, ih: int, rotation_deg: float, flip_h: bool, flip_v: bool,
    x: int, y: int, w: int, h: int,
) -> _RotationWindow:
    """
    Geometry of the renderer's rotate (expand=False) -> flip -> crop for an
    iw x ih image: the clamped window, its position before the flips, and
    the destination->source affine matrix Pillow uses for the rotation.
    (a, b, c, d, e, f) maps a destination point (X, Y) of the rotated full
    image to source (a*X + b*Y + c, d*X + e*Y + f).
    """
    # Clamp exactly like crop_uint16 (expand=False keeps the image size).
    x = max(0, min(int(x), max(0, iw - 1)))
    y = max(0, min(int(y), max(0, ih - 1)))
    w = max(1, min(int(w), iw - x))
    h = max(1, min(int(h), ih - y))

    # The same window in the rotated, unflipped frame.
    rx = iw - x - w if flip_h else x
    ry = ih - y - h if flip_v else y

    # Destination->source affine matrix, built exactly as Pillow 13.0.0's
    # Image.rotate builds it for expand=False, center=None, translate=None
    # (checked against the installed source: angle % 360, -radians,
    # round(..., 15), centre (w/2, h/2), post_trans (0, 0)).
    angle = -math.radians(float(rotation_deg) % 360.0)
    m = [
        round(math.cos(angle), 15),
        round(math.sin(angle), 15),
        0.0,
        round(-math.sin(angle), 15),
        round(math.cos(angle), 15),
        0.0,
    ]
    cx, cy = iw / 2, ih / 2
    a, b, c, d, e, f = m
    m[2], m[5] = a * -cx + b * -cy + c, d * -cx + e * -cy + f
    m[2] += cx
    m[5] += cy
    return _RotationWindow(x, y, w, h, rx, ry, tuple(m))


def crop_window_source_corners(
    iw: int,
    ih: int,
    rotation_deg: float,
    flip_h: bool,
    flip_v: bool,
    x: int,
    y: int,
    w: int,
    h: int,
) -> list[tuple[float, float]]:
    """
    The four corners of the displayed crop window (the renderer's rotate
    (expand=False) -> flip -> crop, these exact arguments), mapped back to
    continuous SOURCE coordinates through the same transform as
    source_crop_window (_rotation_window's matrix): the region shown in the
    figure, as a quadrilateral on the unrotated, unflipped source.

    Order: the displayed window's top-left, top-right, bottom-right,
    bottom-left. Corners are pixel edges, not centres. A corner may lie
    outside [0, iw] x [0, ih] where the rotated window leaves the source.
    """
    rw = _rotation_window(iw, ih, rotation_deg, flip_h, flip_v, x, y, w, h)
    a, b, c, d, e, f = rw.matrix
    corners = []
    for X, Y in ((rw.x, rw.y), (rw.x + rw.w, rw.y),
                 (rw.x + rw.w, rw.y + rw.h), (rw.x, rw.y + rw.h)):
        # Displayed (flipped) frame -> rotated, unflipped frame: a flip
        # mirrors edge coordinates about the image size.
        rx = iw - X if flip_h else X
        ry = ih - Y if flip_v else Y
        corners.append((a * rx + b * ry + c, d * rx + e * ry + f))
    return corners


def _window_source_points(
    iw: int, ih: int, rotation_deg: float, flip_h: bool, flip_v: bool,
    x: int, y: int, w: int, h: int,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(sx, sy, valid) for the pixel centres of the displayed window, before
    the flips are applied (the rotated, unflipped frame): the source point
    each maps to through _rotation_window's matrix, and whether it lies in
    the source (where it does not, Pillow fills the pixel with 0)."""
    win = _rotation_window(iw, ih, rotation_deg, flip_h, flip_v, x, y, w, h)
    a, b, c, d, e, f = win.matrix
    px = np.arange(win.w, dtype=np.float64)[None, :] + (win.rx + 0.5)
    py = np.arange(win.h, dtype=np.float64)[:, None] + (win.ry + 0.5)
    sx = a * px + b * py + c
    sy = d * px + e * py + f
    valid = (sx >= 0.0) & (sx < iw) & (sy >= 0.0) & (sy < ih)
    return sx, sy, valid


def displayed_source_mask(
    iw: int, ih: int, rotation_deg: float, flip_h: bool, flip_v: bool,
) -> np.ndarray:
    """(ih, iw) bool: True where the full displayed frame (rotate with
    expand=False, then flip) shows a source pixel, False where it shows
    Pillow's out-of-source fill. The same mapping as source_crop_window."""
    _sx, _sy, valid = _window_source_points(iw, ih, rotation_deg, flip_h, flip_v, 0, 0, iw, ih)
    if flip_h:
        valid = valid[:, ::-1]
    if flip_v:
        valid = valid[::-1]
    return np.ascontiguousarray(valid)


def source_crop_window(
    img: np.ndarray,
    rotation_deg: float,
    flip_h: bool,
    flip_v: bool,
    x: int,
    y: int,
    w: int,
    h: int,
) -> tuple[np.ndarray, np.ndarray]:
    """
    For the crop window the renderer displays (levels -> rotate
    (expand=False) -> flip -> crop, with these exact rotation, flips and
    x, y, w, h), return (values, valid):

    - values[j, i]: the SOURCE value under displayed pixel (i, j), found by
      mapping the pixel centre back through the inverse of the renderer's
      transform (the same matrix, _rotation_window) and taking the source
      pixel that contains it (nearest neighbour, floor -- Pillow's own
      pixel-containment rule). Nearest neighbour is deliberate: bicubic
      interpolation would pull saturated values below full scale and hide
      them. 0 where valid is False.
    - valid[j, i]: the pixel centre maps inside the source. Where it does
      not, Pillow fills the displayed pixel with 0 (out-of-source fill).

    Any dtype (uint16, uint8, float32). Qt-free.

    At 0/90/180/270 degrees the values are exactly the source pixels the
    renderer shows (np.rot90 + flips + crop), with one exception from
    Pillow itself: a NON-SQUARE image at 90/270 whose width + height is odd
    is rotated by Pillow's affine path, whose sample points then fall
    exactly between two source pixels, so the displayed value is a blend of
    the two; this helper returns one of them (the floor).
    """
    ih, iw = img.shape[:2]
    sx, sy, valid = _window_source_points(iw, ih, rotation_deg, flip_h, flip_v, x, y, w, h)
    xi = np.clip(np.floor(sx), 0, iw - 1).astype(np.intp)
    yi = np.clip(np.floor(sy), 0, ih - 1).astype(np.intp)
    values = np.where(valid, img[yi, xi], 0).astype(img.dtype, copy=False)

    if flip_h:
        values, valid = values[:, ::-1], valid[:, ::-1]
    if flip_v:
        values, valid = values[::-1], valid[::-1]
    return np.ascontiguousarray(values), np.ascontiguousarray(valid)


def levels_rotate_flip_crop_uint16(
    img: np.ndarray,
    black: int,
    white: int,
    gamma: float,
    invert: bool,
    rotation_deg: float,
    flip_h: bool,
    flip_v: bool,
    x: int,
    y: int,
    w: int,
    h: int,
) -> np.ndarray:
    """
    Levels, rotate (expand=False), flip, then crop, processing only the
    source pixels the crop window needs.

    Returns exactly what the full-image sequence returns:
        crop_uint16(flip(rotate_uint16(apply_levels_uint16(img, ...),
                                       rotation_deg, expand=False)), x, y, w, h)
    (verified bit-identical in tests/test_crop_window_rotation.py).
    Levels are pointwise, so applying them to a sub-image is identical; the
    rotation is the same Pillow affine transform, offset to the sub-image.
    """
    if img.dtype != np.uint16:
        raise TypeError(f"Expected uint16 image, got {img.dtype}")

    deg = float(rotation_deg)

    if abs(deg) < 1e-6 or (deg % 360.0) in _ROTATE_FAST_PATH_ANGLES:
        # rotate_uint16 returns the image unchanged, or Pillow uses copy /
        # transpose: run the original full sequence.
        out = apply_levels_uint16(img, black, white, gamma, invert)
        out = rotate_uint16(out, deg, expand=False)
        if flip_h:
            out = np.fliplr(out)
        if flip_v:
            out = np.flipud(out)
        return crop_uint16(out, x, y, w, h)

    ih, iw = img.shape[:2]

    # a-d. Clamped window, its unflipped position and Pillow's matrix.
    x, y, w, h, rx, ry, (a, b, c, d, e, f) = _rotation_window(
        iw, ih, deg, flip_h, flip_v, x, y, w, h,
    )

    # e. Source bounding box of the window, padded for bicubic, clamped.
    corners = ((rx, ry), (rx + w, ry), (rx, ry + h), (rx + w, ry + h))
    sx = [a * px + b * py + c for px, py in corners]
    sy = [d * px + e * py + f for px, py in corners]
    bx0 = max(0, math.floor(min(sx)) - _BICUBIC_PAD)
    by0 = max(0, math.floor(min(sy)) - _BICUBIC_PAD)
    bx1 = min(iw, math.ceil(max(sx)) + _BICUBIC_PAD)
    by1 = min(ih, math.ceil(max(sy)) + _BICUBIC_PAD)

    if bx1 <= bx0 or by1 <= by0:
        # The whole window maps outside the source: Pillow fills with 0.
        out = np.zeros((h, w), dtype=np.uint16)
    else:
        # f. Same levels function, same arguments, on the sub-image only.
        sub = apply_levels_uint16(img[by0:by1, bx0:bx1], black, white, gamma, invert)
        # g. Same transform as rotate(), offset to the window and sub-image.
        pil = Image.fromarray(sub.astype(np.int32), mode="I")
        rotated = pil.transform(
            (w, h),
            Image.Transform.AFFINE,
            (a, b, c + a * rx + b * ry - bx0, d, e, f + d * rx + e * ry - by0),
            resample=Image.Resampling.BICUBIC,
            fillcolor=0,
        )
        out = np.clip(np.array(rotated, dtype=np.int32), 0, 65535).astype(np.uint16)

    # h. Flips.
    if flip_h:
        out = np.fliplr(out)
    if flip_v:
        out = np.flipud(out)
    return np.ascontiguousarray(out)


def save_uint16_tiff(img: np.ndarray, path: str | Path) -> None:
    """
    Save uint16 grayscale TIFF.
    """
    if img.dtype != np.uint16:
        raise TypeError(f"Expected uint16 image, got {img.dtype}")

    h, w = img.shape
    pil = Image.frombuffer("I;16", (w, h), img.tobytes(), "raw", "I;16", 0, 1)
    pil.save(str(path), format="TIFF")


def uint16_to_qimage(img: np.ndarray) -> QImage:
    """
    Wrap a uint16 grayscale NumPy array as QImage.Format_Grayscale16.
    Caller must keep the NumPy array alive while the QImage is in use.
    """
    if img.dtype != np.uint16:
        raise TypeError(f"Expected uint16 image, got {img.dtype}")
    if img.ndim != 2:
        raise ValueError(f"Expected 2D grayscale image, got shape {img.shape}")

    h, w = img.shape
    bytes_per_line = w * 2

    qimg = QImage(
        img.data,
        w,
        h,
        bytes_per_line,
        QImage.Format_Grayscale16,
    )
    return qimg


def detect_tiff_channel_encoding(
    path: str | Path,
) -> Literal["multipage", "rgb_interleaved", "single"]:
    """
    Inspect a TIFF and return how its channels are encoded.

    - "multipage"       — multiple frames, one page per channel
    - "rgb_interleaved" — single-frame RGB/RGBA (some composite exports)
    - "single"          — single-frame grayscale (ECL, single-channel NIR)
    """
    with Image.open(str(path)) as im:
        n_frames = getattr(im, "n_frames", 1)
        if n_frames > 1:
            return "multipage"
        if im.mode in ("RGB", "RGBA"):
            return "rgb_interleaved"
        return "single"


def load_multichannel_tiff(path: str | Path) -> list[np.ndarray]:
    """
    Load a TIFF and return one uint16 ndarray per channel.

    Dispatch is based on detect_tiff_channel_encoding:
    - "multipage"       — one array per frame
    - "rgb_interleaved" — R and G bands returned as two arrays (NIR dual-channel)
    - "single"          — delegates to load_image_uint16; returns a one-element list
    """
    encoding = detect_tiff_channel_encoding(path)
    path_str = str(path)

    if encoding == "multipage":
        channels: list[np.ndarray] = []
        with Image.open(path_str) as im:
            for i in range(im.n_frames):
                im.seek(i)
                arr = np.array(im, dtype=np.uint16)
                channels.append(np.ascontiguousarray(arr))
        return channels

    if encoding == "rgb_interleaved":
        with Image.open(path_str) as im:
            bands = im.split()
        return [
            np.ascontiguousarray(np.array(b, dtype=np.uint16))
            for b in bands[:2]
        ]

    # "single"
    return [load_image_uint16(path_str)]


def parse_typhoon_channel_id(filename: str) -> str | None:
    """
    Extract a channel identifier from a Typhoon / ImageQuant TIFF filename.

    Two conventions are recognised:
    - Bracket notation: "20260507-142651-[IRlong].tif"  → "IRlong"
    - Wavelength suffix: "scan_700nm_ch1.tif"           → "700nm"

    Returns None if neither pattern is found.
    """
    m = re.search(r'\[([^\]]+)\]', filename)
    if m:
        return m.group(1)
    m = re.search(r'(\d+nm)', filename, re.IGNORECASE)
    if m:
        return m.group(1)
    return None


def uint16_to_qpixmap(img: np.ndarray) -> QPixmap:
    """
    Convert uint16 grayscale NumPy array to QPixmap through Grayscale16 QImage.
    """
    qimg = uint16_to_qimage(img)
    return QPixmap.fromImage(qimg, Qt.NoFormatConversion)


def load_image_as_uint16(path: str | Path) -> np.ndarray:
    """
    Load a grayscale image as uint16, accepting 8-bit, 16-bit, and float
    (16- or 32-bit) sources.

    - uint8/uint16 sources behave exactly as before: loaded directly, no
      promotion, no rescale. Existing imports are unaffected.
    - float sources are bridged into uint16 via bridge_float_to_uint16 (a
      linear scale to the source's own maximum). This is a DISPLAY-ONLY
      representation for the existing uint16 pipeline (levels, rotate, crop,
      preview cache, panel rendering, histogram); the true float values
      never reach this return value. Callers that need the true float array
      -- saturation assessment, provenance -- must call load_tiff_source
      directly and must not call this function.

    Always call on the original asset file, never on a preview or working copy.
    """
    arr, source_dtype = load_tiff_source(path)
    if is_float_source(source_dtype):
        bridged, _scale_info = bridge_float_to_uint16(arr, source_dtype)
        return bridged
    return arr if arr.dtype == np.uint16 else arr.astype(np.uint16)


def is_jpeg(path: str | Path) -> bool:
    """Return True if the file starts with JPEG magic bytes (FF D8), regardless of extension."""
    with open(str(path), "rb") as f:
        header = f.read(2)
    return header == b'\xff\xd8'


# What detect_lossy_jpeg returns for a file that is itself a JPEG (FF D8).
JPEG_FILE = "JPEG file"

# TIFF Compression (tag 259) values whose image data is JPEG-coded.
_JPEG_TIFF_COMPRESSIONS = {
    6: "old-style JPEG",
    7: "JPEG",
    34892: "lossy JPEG",
}

# Classic TIFF and BigTIFF headers, little- and big-endian.
_TIFF_MAGICS = (b"II*\x00", b"MM\x00*", b"II+\x00", b"MM\x00+")

# What tifffile raises while parsing a malformed header or IFD, in
# TiffFile(path) (which parses IFD 0) and in TiffPages.get(i): its own
# TiffFileError, plus ValueError, TypeError, IndexError and struct.error
# from decoding corrupt tag data in TiffPage.__init__; OverflowError for a
# corrupt offset too large to seek to; OSError for an unreadable file.
# (Established by fuzzing truncated and corrupted TIFF, BigTIFF, ImageJ,
# OME and pyramidal files.) Each try that catches these holds a single
# tifffile call and nothing else.
_TIFF_PARSE_ERRORS = (
    tifffile.TiffFileError, OSError, struct.error, ValueError, TypeError,
    IndexError, OverflowError,
)

# What tifffile's series detection raises for a malformed file: the parse
# errors above (it parses IFDs again: ImageJ and OME series load the whole
# chain; IndexError also covers a file with no series), plus KeyError,
# ZeroDivisionError and RuntimeError from inconsistent shape metadata
# (ImageJ/OME/shaped descriptions). The try that catches these holds a
# single tifffile expression, so no error of this module can be caught by it.
_TIFF_SERIES_ERRORS = _TIFF_PARSE_ERRORS + (
    KeyError, ZeroDivisionError, RuntimeError,
)


def _tag_int(page: tifffile.TiffPage, code: int) -> int | None:
    """
    The first value of tag `code` of a full TiffPage, as an int; None if the
    tag is absent or its value is not an integer (a corrupt tag, e.g. stored
    as UNDEFINED bytes, which no TIFF reader interprets as a compression).
    """
    tag = page.tags.get(code)
    if tag is None:
        return None
    value = tag.value
    if isinstance(value, (tuple, list)):
        if not value:
            return None
        value = value[0]
    if not isinstance(value, (int, np.integer)):
        return None
    return int(value)


def detect_lossy_jpeg(path: str | Path) -> str | None:
    """
    Return None if the file is acceptable, or a short description of the
    JPEG coding found (JPEG_FILE, "TIFF with JPEG compression
    (Compression = 7)", ...).

    Metadata only: no pixel data is decoded. Qt-free.

    For a TIFF, only the pages the loaders actually read as image data are
    checked:
    - the first IFD of the main chain (Pillow frame 0: load_tiff_source,
      load_image_uint16, load_multichannel_tiff for single/RGB files);
    - tifffile's series[0].levels[0].pages[0] (load_tiff_source fallback);
    - every main-chain IFD that is not flagged reduced-resolution
      (NewSubfileType bit 0): the frames load_multichannel_tiff reads as
      channels.
    SubIFDs (which Pillow never follows) and reduced-resolution main-chain
    pages (thumbnails, pyramid levels) are not checked, so a tiled,
    pyramidal LI-COR export is not rejected because of its lower levels.

    Every checked page is a full TiffPage: the main-chain IFDs are read with
    aspage=True BEFORE tif.series is touched (series detection may replace
    cached pages with tag-less TiffFrames, e.g. for OME-TIFF), and the
    series is used only to learn which index it reads.

    Malformed files: if tifffile cannot open the file, None (the loader
    reports it as before). An individual IFD tifffile cannot parse is
    skipped, and the remaining pages are still checked; if series detection
    fails, no loader can read the file through the tifffile fallback either,
    so only the main-chain pages are checked. Any other exception propagates.
    """
    if is_jpeg(path):
        return JPEG_FILE

    with open(str(path), "rb") as f:
        header = f.read(4)
    if header not in _TIFF_MAGICS:
        return None

    try:
        tif = tifffile.TiffFile(str(path))
    except _TIFF_PARSE_ERRORS:
        return None

    with tif:
        main: dict[int, tifffile.TiffPage] = {}
        for i in range(len(tif.pages)):
            try:
                main[i] = tif.pages.get(i, aspage=True)
            except _TIFF_PARSE_ERRORS:
                continue  # tifffile cannot parse this IFD: skip it, check the rest

        indices = {0}
        for i, page in main.items():
            subfile = _tag_int(page, 254)  # NewSubfileType
            if subfile is None or not (subfile & 1):
                indices.add(i)

        try:
            series_page = tif.series[0].levels[0].pages[0]
        except _TIFF_SERIES_ERRORS:
            series_page = None
        series_index = getattr(series_page, "index", None)
        if isinstance(series_index, int):
            indices.add(series_index)

        n_main = len(tif.pages)
        for i in sorted(indices):
            page = main.get(i)
            if page is None:
                continue
            value = _tag_int(page, 259)  # Compression
            if value in _JPEG_TIFF_COMPRESSIONS:
                where = f", page {i + 1} of {n_main}" if n_main > 1 else ""
                return (
                    f"TIFF with {_JPEG_TIFF_COMPRESSIONS[value]} compression "
                    f"(Compression = {value}{where})"
                )

    return None


def get_bit_depth(path: str | Path) -> int:
    """
    Return the bit depth of the image at path: 8, 16, 32 (any float source,
    after float16 is promoted to float32 in memory), or 0 for unknown.

    Metadata-only -- does not decode pixel data, so this stays cheap enough
    to call on every UI refresh. For a float source's true on-disk sample
    width (16 for float16), see get_source_bits instead.

    Always call on the original asset file, never on a preview or working copy.
    """
    source_dtype = _detect_source_dtype_lazy(str(path))
    if source_dtype == "uint8":
        return 8
    if source_dtype == "uint16":
        return 16
    if source_dtype is not None and is_float_source(source_dtype):
        return 32
    return 0


def _shift_mask(mask: np.ndarray, dy: int, dx: int) -> np.ndarray:
    """Shift a boolean mask by (dy, dx); pixels shifted in from outside the
    array are False. out[y, x] == mask[y + dy, x + dx] wherever that index is
    in bounds, else False — so a pixel at the image edge always "sees" a
    False neighbor off-canvas, exactly like a real out-of-bounds read would."""
    h, w = mask.shape
    out = np.zeros_like(mask)

    y_dst_start, y_dst_end = max(0, -dy), min(h, h - dy)
    x_dst_start, x_dst_end = max(0, -dx), min(w, w - dx)
    if y_dst_start >= y_dst_end or x_dst_start >= x_dst_end:
        return out

    out[y_dst_start:y_dst_end, x_dst_start:x_dst_end] = mask[
        y_dst_start + dy:y_dst_end + dy,
        x_dst_start + dx:x_dst_end + dx,
    ]
    return out


def _erode3x3(mask: np.ndarray) -> np.ndarray:
    """3x3 binary erosion: a pixel survives only if it and all 8 neighbours
    are set; off-canvas neighbours count as unset."""
    eroded = mask.copy()
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            if dy == 0 and dx == 0:
                continue
            eroded &= _shift_mask(mask, dy, dx)
    return eroded


def compute_saturation_stats(
    img: np.ndarray, bit_depth: int, valid: np.ndarray | None = None,
) -> SaturationStats:
    """
    Detect clipped (saturated) signal in a source image, distinguishing a
    saturated band (a solid contiguous region) from a dust speck (isolated
    hot pixels) via 3x3 binary erosion of the saturation mask.

    Must be called on source values exactly as imported — before any
    levels, gamma, rotation, or flip. Saturation is a property of the
    acquisition, not of the display.

    valid (optional, same shape): only these pixels are assessed -- e.g. a
    displayed crop window from source_crop_window, whose out-of-source
    pixels must not count. Invalid pixels are never saturated, so a pixel
    next to them cannot be solid. None: the whole array, as before.
    """
    full_scale = 255 if bit_depth == 8 else 65535
    mask = img == full_scale
    if valid is not None:
        mask &= valid
        total_pixels = int(np.count_nonzero(valid))
        max_value = int(img[valid].max()) if total_pixels else 0
    else:
        total_pixels = int(img.size)
        max_value = int(img.max()) if img.size else 0

    saturated_count = int(np.count_nonzero(mask))

    solid_saturated_count = 0
    if saturated_count > 0:
        # Short-circuit above: with no saturated pixels the mask is all-False
        # and erosion is pointless work for the common case.
        solid_saturated_count = int(np.count_nonzero(_erode3x3(mask)))

    return SaturationStats(
        max_value=max_value,
        full_scale=full_scale,
        saturated_count=saturated_count,
        total_pixels=total_pixels,
        saturated_fraction=(saturated_count / total_pixels) if total_pixels else 0.0,
        solid_saturated_count=solid_saturated_count,
    )


def compute_levels_clipping(
    rendered: np.ndarray,
    valid: np.ndarray,
    source_values: np.ndarray,
    source_full_scale: int | None,
) -> dict:
    """
    Clipping in what the figure shows: displayed pixels at pure white
    (65535) and pure black (0) in `rendered` -- the crop as rendered by
    levels_rotate_flip_crop_uint16, i.e. in DISPLAY terms, after invert --
    counting only `valid` pixels (source_crop_window: Pillow's
    out-of-source fill is excluded and reported as out_of_source_count).

    Solid counts use the same 3x3 erosion as source saturation. Of the
    clipped displayed pixels (white or black), source_at_full_scale_count
    and source_at_zero_count say how many sat at the source's full scale or
    at 0 (source_values from source_crop_window); both are None for a float
    source (source_full_scale None), whose display is a bridged image.

    Counts only; the warning rule and wording live in integrity.py.
    """
    total = int(np.count_nonzero(valid))
    white = (rendered == 65535) & valid
    black = (rendered == 0) & valid
    white_count = int(np.count_nonzero(white))
    black_count = int(np.count_nonzero(black))
    clipped = white | black

    if source_full_scale is None:
        at_full = at_zero = None
    else:
        at_full = int(np.count_nonzero(clipped & (source_values == source_full_scale)))
        at_zero = int(np.count_nonzero(clipped & (source_values == 0)))

    return {
        "total_pixels": total,
        "white_count": white_count,
        "white_fraction": (white_count / total) if total else 0.0,
        "white_solid_count": int(np.count_nonzero(_erode3x3(white))) if white_count else 0,
        "black_count": black_count,
        "black_fraction": (black_count / total) if total else 0.0,
        "black_solid_count": int(np.count_nonzero(_erode3x3(black))) if black_count else 0,
        "source_at_full_scale_count": at_full,
        "source_at_zero_count": at_zero,
        "out_of_source_count": int(valid.size - total),
    }
