# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, version 3 of the License.

"""
Canvas: the panel's place in the final figure (models.Canvas, panel.canvas).

Two sizes:
  - the page (page_width_mm x page_height_mm): a journal page from a preset
    (its width and maximum height) or a custom size. A reference only, drawn
    on screen with the publisher's other widths as guides; never exported;
  - the panel (panel_width_mm x panel_height_mm, at the page's top-left):
    the box the blot block takes in the final figure, and all that exports
    contain. panel_height_mm None = fit to content.

Without a canvas the figure is laid out in image pixels, 1 scene unit =
1 pt in the exported page, and its size follows the images, as before.
With one, render.build_panel lays the figure out in pt inside the panel:
fonts, line widths, gaps and label columns are fixed pt values, and every
blot image is scaled by one factor s (keeping the relative scales between
crops): s fills the panel width, or fits width and height when the height
is fixed.

This module holds the pure (no Qt) part: unit conversion, records, the
effective resolution of a placed image, and the warnings a canvas raises.
Warnings never refuse anything; each has a stable code, logged with canvas
exports so that a preflight (Pyblication) can read them:

  low_ppi            an image's effective resolution is below the preset's
                     dpi (CUSTOM_DPI for a custom page);
  too_tall           the panel is taller than the page, or than the
                     preset's maximum height;
  too_wide           the panel is wider than the page;
  content_overflow   the fixed-size content (labels, gaps) does not fit the
                     panel;
  font_out_of_range  a font size is outside the preset's font range;
  line_too_thin      a line is thinner than the preset's minimum.

The rules come from the canvas's preset snapshot; a custom page (no preset)
is checked for low_ppi (at CUSTOM_DPI), the page size and overflow only.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Optional

from .models import Canvas

MM_PER_INCH = 25.4
PT_PER_INCH = 72.0
# Raster resolution of a custom canvas: the ppi warning threshold and the
# PNG export resolution (a preset uses its own dpi).
CUSTOM_DPI = 300

LOW_PPI = "low_ppi"
TOO_TALL = "too_tall"
TOO_WIDE = "too_wide"
CONTENT_OVERFLOW = "content_overflow"
FONT_OUT_OF_RANGE = "font_out_of_range"
LINE_TOO_THIN = "line_too_thin"
WARNING_CODES = (LOW_PPI, TOO_TALL, TOO_WIDE, CONTENT_OVERFLOW, FONT_OUT_OF_RANGE, LINE_TOO_THIN)

_EPS = 1e-6


def mm_to_pt(mm: float) -> float:
    return float(mm) * PT_PER_INCH / MM_PER_INCH


def pt_to_mm(pt: float) -> float:
    return float(pt) * MM_PER_INCH / PT_PER_INCH


def page_size_pt(canvas: Canvas) -> tuple[float, float]:
    return mm_to_pt(canvas.page_width_mm), mm_to_pt(canvas.page_height_mm)


def raster_dpi(canvas: Canvas) -> int:
    """The preset's dpi, CUSTOM_DPI for a custom page."""
    return int(canvas.preset.dpi) if canvas.preset is not None else CUSTOM_DPI


def effective_ppi(pt_per_pixel: float) -> float:
    """Pixels per inch of an image whose native pixel spans pt_per_pixel pt."""
    return PT_PER_INCH / pt_per_pixel if pt_per_pixel > 0 else float("inf")


def page_record(canvas: Canvas) -> dict[str, Any]:
    """The page as provenance records it (preset = its name, None for a
    custom page)."""
    return {
        "preset": canvas.preset.name if canvas.preset is not None else None,
        "page_width_mm": canvas.page_width_mm,
        "page_height_mm": canvas.page_height_mm,
    }


def panel_record(canvas: Canvas, computed_height_mm: float) -> dict[str, Any]:
    """The panel as provenance records it: its set size, the height mode and
    the height it was exported at (the layout's in fit mode)."""
    return {
        "width_mm": canvas.panel_width_mm,
        "height_mm": canvas.panel_height_mm,
        "height_mode": canvas.height_mode,
        "computed_height_mm": round(float(computed_height_mm), 2),
    }


def _mm(v: float) -> str:
    return f"{round(float(v), 1):g}"


def describe(canvas: Optional[Canvas], computed_height_mm: Optional[float] = None) -> str:
    """E.g. "Nature double column 183 × 170 mm · panel 89 × 47.3 mm (fit)"."""
    if canvas is None:
        return "No canvas"
    name = canvas.preset.name if canvas.preset is not None else "Custom"
    text = f"{name} {_mm(canvas.page_width_mm)} × {_mm(canvas.page_height_mm)} mm"
    if canvas.panel_height_mm is not None:
        return text + f" · panel {_mm(canvas.panel_width_mm)} × {_mm(canvas.panel_height_mm)} mm (fixed)"
    height = "…" if computed_height_mm is None else _mm(computed_height_mm)
    return text + f" · panel {_mm(canvas.panel_width_mm)} × {height} mm (fit)"


@dataclass(frozen=True)
class CanvasWarning:
    code: str
    message: str

    def as_dict(self) -> dict[str, str]:
        return {"code": self.code, "message": self.message}


@dataclass(frozen=True)
class PlacedImage:
    """One blot image (one NIR channel) as placed on a canvas page."""
    blot_id: str
    channel_index: Optional[int]
    native_w: int
    native_h: int
    pt_per_pixel: float

    @property
    def effective_ppi(self) -> float:
        return effective_ppi(self.pt_per_pixel)

    @property
    def label(self) -> str:
        return self.blot_id if self.channel_index is None else f"{self.blot_id} ch{self.channel_index}"

    def record(self) -> dict[str, Any]:
        return {
            "blot_id": self.blot_id,
            "channel_index": self.channel_index,
            "native_px": [self.native_w, self.native_h],
            "effective_ppi": round(self.effective_ppi, 1),
        }


def _fmt(v: float) -> str:
    return f"{v:g}"


def canvas_warnings(
    canvas: Canvas,
    *,
    panel_height_mm: Optional[float] = None,
    images: Iterable[PlacedImage] = (),
    fonts: Iterable[tuple[str, float]] = (),
    lines: Iterable[tuple[str, float]] = (),
    overflow_mm: Optional[tuple[float, float]] = None,
) -> list[CanvasWarning]:
    """The warnings of a laid-out canvas, in WARNING_CODES order.

    panel_height_mm: the panel's height as laid out (computed in fit mode);
    canvas.panel_height_mm, else no height check, when None.
    fonts / lines: (where, size in pt) of what the panel draws.
    overflow_mm: (width, height) the content needs when it does not fit."""
    out: list[CanvasWarning] = []
    preset = canvas.preset
    dpi = raster_dpi(canvas)
    if panel_height_mm is None:
        panel_height_mm = canvas.panel_height_mm

    low = [im for im in images if im.effective_ppi < dpi - _EPS]
    if low:
        worst = ", ".join(f"{im.label} {im.effective_ppi:.0f} ppi" for im in low)
        out.append(CanvasWarning(
            LOW_PPI, f"Below {dpi} ppi at final size: {worst}."))

    if panel_height_mm is not None:
        limits = []
        if panel_height_mm > canvas.page_height_mm + _EPS:
            limits.append(f"the page ({_fmt(canvas.page_height_mm)} mm)")
        if preset is not None and panel_height_mm > preset.max_height_mm + _EPS \
                and abs(preset.max_height_mm - canvas.page_height_mm) > _EPS:
            limits.append(f"the {_fmt(preset.max_height_mm)} mm maximum height of {preset.name}")
        if limits:
            out.append(CanvasWarning(
                TOO_TALL,
                f"The panel ({_mm(panel_height_mm)} mm) is taller than {' and '.join(limits)}."))

    if canvas.panel_width_mm > canvas.page_width_mm + _EPS:
        out.append(CanvasWarning(
            TOO_WIDE,
            f"The panel ({_fmt(canvas.panel_width_mm)} mm) is wider than the page "
            f"({_fmt(canvas.page_width_mm)} mm)."))

    if overflow_mm is not None:
        need_w, need_h = overflow_mm
        if canvas.panel_height_mm is None:
            box = f"{_fmt(canvas.panel_width_mm)} mm wide panel"
        else:
            box = f"{_fmt(canvas.panel_width_mm)} × {_fmt(canvas.panel_height_mm)} mm panel"
        out.append(CanvasWarning(
            CONTENT_OVERFLOW,
            f"The content does not fit the {box}: labels and gaps alone need about "
            f"{need_w:.0f} × {need_h:.0f} mm; what lies outside the panel is cut off in exports."))

    if preset is not None:
        lo, hi = preset.font_min_pt, preset.font_max_pt
        bad: dict[str, set[float]] = {}
        for where, pt in fonts:
            if (lo is not None and pt < lo - _EPS) or (hi is not None and pt > hi + _EPS):
                bad.setdefault(where, set()).add(float(pt))
        if bad:
            rng = (f"{_fmt(lo)}–{_fmt(hi)} pt" if lo is not None and hi is not None
                   else f"≥ {_fmt(lo)} pt" if lo is not None else f"≤ {_fmt(hi)} pt")
            what = "; ".join(f"{where} {', '.join(_fmt(v) for v in sorted(sizes))} pt"
                             for where, sizes in bad.items())
            out.append(CanvasWarning(
                FONT_OUT_OF_RANGE, f"Font sizes outside {preset.name}'s {rng}: {what}."))

        thin: dict[str, float] = {}
        for where, pt in lines:
            if pt < preset.min_line_pt - _EPS:
                thin[where] = min(pt, thin.get(where, pt))
        if thin:
            what = "; ".join(f"{where} {_fmt(v)} pt" for where, v in thin.items())
            out.append(CanvasWarning(
                LINE_TOO_THIN,
                f"Lines thinner than {preset.name}'s {_fmt(preset.min_line_pt)} pt minimum: {what}."))
    return out
