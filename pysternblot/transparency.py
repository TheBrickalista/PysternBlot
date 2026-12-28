# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, version 3 of the License.

"""
Blot transparency PDF: the full, uncropped membrane of every blot row of the
figure (one page per included ECL blot and per included NIR channel), with
its molecular-weight markers and the region the figure shows, for the
Journal of Cell Science "Blot transparency" requirement and similar
raw-image requirements (Nature, PLOS).

Each page shows the membrane as in the figure (its levels, gamma, invert,
rotation, flips and overlay) and, when that differs from the acquired image
(levels not the defaults, or a rotation or flip), an "as acquired" view:
the full source in its original orientation with linear levels, the
figure's invert and overlay, and the figure's crop drawn on it as the
rotated, flipped quadrilateral it covers in the source.

Above each membrane, the panel legend's lane labels, drawn by the figure's
own renderer (render.draw_legend_into_scene) aligned with the crop's lanes;
on the "as acquired" view only in the figure's orientation, as the markers.

Every value printed on a page comes from the integrity report built for the
export (the report's v4 records), not recomputed here. Images are composited
in a raster first (Qt's PDF engine does not write the overlay's Multiply
blend mode), then embedded losslessly at their own pixel size: the writer
works at 72 dpi (1 device unit = 1 pt) with LosslessImageRendering, so each
view is one Flate-compressed RGB image, never JPEG. Text stays live, in the
panel style's font family.

write_row_pages() writes the same page for each row on its own, as a PDF
and as an SVG (images as lossless PNG data URIs at their own pixel size,
text as <text>), for the user to assemble across panels.

Display-only: nothing here changes the project or writes to its log.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from PySide6.QtCore import QMarginsF, QPoint, QPointF, QRectF, QSize, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QImage,
    QImageReader,
    QImageWriter,
    QPageLayout,
    QPageSize,
    QPainter,
    QPdfWriter,
    QPen,
    QPolygonF,
)
from PySide6.QtSvg import QSvgGenerator
from PySide6.QtWidgets import QGraphicsPixmapItem, QGraphicsScene

from .image_utils import crop_window_source_corners, displayed_source_mask
from .integrity import _levels_clipping_line, _saturation_crop_message
from .journal_instructions import GREEK_NAMES
from .labbook import attachment_file, attachments_for, lane_reference_rows
from .loading_order import FIGURE_LEGEND, figure_row_records, report_gel, row_line
from .loading_order import cover_lines as loading_plan_cover_lines
from .models import Blot, BlotChannel, DisplaySettings, Project
from .panel_rows import render_rows
from .render import (
    NATURAL,
    PROVENANCE_IMAGE_ORIGIN,
    MultiplyPixmapItem,
    _figure_marker_bands,
    _legend_row_pt,
    _render_rows,
    add_text,
    build_provenance_scene,
    draw_legend_into_scene,
    text_size,
)
from .storage import Workspace, crop_render_args
from .ui.crop_rect_item import CropRectItem

OUTLINE_COLOR = "#e11d48"     # the figure's crop on both views
OUTSIDE_SOURCE_GREY = 0xD9    # #d9d9d9: the renderer's out-of-source fill, on these pages
MARGIN_PT = 34.0              # 12 mm
VIEW_GAP_PT = 18.0
FIGURE_VIEW = "figure"
AS_ACQUIRED_VIEW = "as_acquired"
LANE_LABEL_PT = 7.0           # the legend's base font on the page, when the lanes allow
LANE_LABEL_MIN_PT = 4.0       # smallest it shrinks to, to fit the lanes
LANE_LABEL_GAP_PT = 3.0       # between the lane labels and the image

NO_LANE_LABELS_NOTE = "No lane labels: the panel's legend has no rows."
CROWDED_LANE_LABELS_NOTE = "Lane labels are crowded at this size; see the figure."


# ---------------------------------------------------------------------------
# Rows: the figure's rows, each with its report record
# ---------------------------------------------------------------------------

@dataclass
class TransparencyRow:
    """One row of the figure (render._render_rows): an included ECL blot, or
    one included channel of an included NIR blot, with the report record that
    describes it (the blot record, or that channel's record)."""
    number: int                     # 1-based, in the figure's stack order
    total: int
    blot: Blot
    channel: BlotChannel | None
    record: dict[str, Any]          # the ECL blot record, or the channel record
    blot_record: dict[str, Any]
    # The report's lab_book figure_rows gel link of the row (inherited from
    # the blot for a NIR channel without its own) and its gel record; None
    # without a link or lab book.
    gel_link: dict[str, Any] | None = None
    gel: dict[str, Any] | None = None


def blot_name(blot) -> str:
    return f"{blot.display_name} ({blot.id})" if blot.display_name else str(blot.id)


def channel_name(ch_record_or_channel) -> str:
    """The channel's name as the HTML report gives it: its label, else its
    wavelength, else its filter."""
    get = (ch_record_or_channel.get if isinstance(ch_record_or_channel, dict)
           else lambda k: getattr(ch_record_or_channel, k, None))
    if get("channel_label"):
        return str(get("channel_label"))
    if get("wavelength_nm") is not None:
        return f'{get("wavelength_nm")} nm'
    return str(get("filter_name") or "")


def figure_rows(project: Project, report: dict[str, Any]) -> list[TransparencyRow]:
    rows = _render_rows(project)
    records = {r["blot_id"]: r for r in report["blots"]}
    links = {(r["blot_id"], r["channel_index"]): r.get("gel_link")
             for r in figure_row_records(report)}
    out = []
    for i, (blot, ch) in enumerate(rows, start=1):
        blot_record = records[blot.id]
        if ch is None:
            record = blot_record
        else:
            # Channel records are in model order: pair by position, so a
            # project whose channels share a channel_index still pairs right.
            k = next(k for k, c in enumerate(blot.channels) if c is ch)
            record = blot_record["channels"][k]
        link = links.get((blot.id, ch.channel_index if ch is not None else None))
        gel = report_gel(report, link["gel_id"]) if link is not None else None
        out.append(TransparencyRow(i, len(rows), blot, ch, record, blot_record, link, gel))
    return out


def excluded_items(project: Project) -> list[str]:
    """Blots and channels with no row in the figure, by name, and why."""
    order = list(getattr(project.panel.layout, "order", []))
    included = [b for b in project.panel.blots if b.included_in_final]
    # The same selection as render._render_rows.
    in_layout = {b.id for b in included if b.id in order} or {b.id for b in included}
    out = []
    for blot in project.panel.blots:
        name = blot_name(blot)
        if not blot.included_in_final:
            out.append(f"{name}: not included in the final figure")
        elif blot.id not in in_layout:
            out.append(f"{name}: not in the figure layout")
        elif blot.is_nir():
            for ch in sorted(blot.channels, key=lambda c: c.channel_index):
                if not ch.included_in_final:
                    cname = channel_name(ch)
                    out.append(f"{name} ch{ch.channel_index}"
                               + (f" · {cname}" if cname else "")
                               + ": not included in the final figure")
    return out


# ---------------------------------------------------------------------------
# What a row shows: its display as reported, and the view rule
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class RowDisplay:
    """A row's display, from its report record."""
    black: int
    white: int
    gamma: float
    invert: bool
    rotation_deg: float
    flip_h: bool
    flip_v: bool
    full_scale: int                 # 255 for 8-bit sources, else 65535

    @property
    def default_levels(self) -> bool:
        return (int(self.black) == 0 and int(self.white) == self.full_scale
                and abs(float(self.gamma) - 1.0) < 1e-9)

    @property
    def original_orientation(self) -> bool:
        return float(self.rotation_deg or 0.0) % 360.0 == 0.0 and not self.flip_h and not self.flip_v

    @property
    def needs_as_acquired(self) -> bool:
        """The "as acquired" view is shown when the figure's view is not the
        acquired image itself: levels not the defaults, or a rotation or flip."""
        return not self.default_levels or not self.original_orientation


def row_display(row: TransparencyRow) -> RowDisplay:
    rec = row.record
    ops = rec if row.channel is not None else rec["operations"]
    levels = ops["levels"]
    bit_depth = rec["source_image"].get("bit_depth")
    return RowDisplay(
        black=int(levels["black"]), white=int(levels["white"]), gamma=float(levels["gamma"]),
        invert=bool(ops["invert"]), rotation_deg=float(ops["rotation_deg"] or 0.0),
        flip_h=bool(ops["flip_horizontal"]), flip_v=bool(ops["flip_vertical"]),
        full_scale=255 if bit_depth == 8 else 65535,
    )


def as_acquired_display(display: DisplaySettings, full_scale: int) -> DisplaySettings:
    """The figure's display with linear levels (0 .. full scale, gamma 1),
    no rotation and no flips; invert (and the overlay's own settings) kept.
    A copy: the project's display is never changed."""
    return display.model_copy(update={
        "levels_black": 0, "levels_white": int(full_scale), "levels_gamma": 1.0,
        "rotation_deg": 0.0, "flip_horizontal": False, "flip_vertical": False,
    })


# ---------------------------------------------------------------------------
# Views: composited membrane image, crop outline, markers
# ---------------------------------------------------------------------------

@dataclass
class MembraneView:
    kind: str                                   # FIGURE_VIEW | AS_ACQUIRED_VIEW
    image: QImage                               # RGB888, the view's own pixel size
    crop_corners: list[QPointF]                 # image pixels: TL, TR, BR, BL
    markers: list[tuple[float, str | None, bool]] = field(default_factory=list)
    marker_side: str = "left"
    caption: str = ""
    notes: list[str] = field(default_factory=list)
    # The panel legend's lane labels above the image: the crop's columns
    # (x, width) in image pixels that the lanes span, and the project whose
    # legend is drawn; None: no lane labels on this view.
    lane_crop: tuple[float, float] | None = None
    legend_project: Project | None = None


def _fmt_num(v) -> str:
    v = float(v)
    return f"{v:g}" if v != int(v) else f"{int(v)}"


def _flip_text(d: RowDisplay) -> str:
    if d.flip_h and d.flip_v:
        return "flipped horizontally and vertically"
    if d.flip_h:
        return "flipped horizontally"
    if d.flip_v:
        return "flipped vertically"
    return ""


def provenance_scene(project: Project, workspace: Workspace, row: TransparencyRow,
                     display_override: DisplaySettings | None = None):
    return build_provenance_scene(
        project, workspace.root, blot_id=row.blot.id, show_grid=False,
        nir_channel_index=row.channel.channel_index if row.channel is not None else 0,
        display_override=display_override,
    )


def scene_crop_rect(scene) -> QRectF:
    """The crop rectangle of a provenance scene, in image pixels."""
    (item,) = [i for i in scene.items() if isinstance(i, CropRectItem)]
    r = item.crop_scene_rect()
    x0, y0 = PROVENANCE_IMAGE_ORIGIN
    return QRectF(r.x() - x0, r.y() - y0, r.width(), r.height())


def _composite(scene) -> QImage:
    """The scene's membrane image with its overlay multiplied over it, at
    the image's own pixel size, in a raster (where Multiply is supported);
    every other item (crop rectangle, marker ticks, labels) left out."""
    pixmaps = [i for i in scene.items() if isinstance(i, QGraphicsPixmapItem)]
    base = [i for i in pixmaps if not isinstance(i, MultiplyPixmapItem)]
    if not base:
        raise RuntimeError(
            "Could not load the blot image from the workspace assets; "
            "check the integrity report.")
    image_item = base[0]
    for item in scene.items():
        if not isinstance(item, QGraphicsPixmapItem):
            item.setVisible(False)
    pm = image_item.pixmap()
    src = QRectF(image_item.pos(), QRectF(0, 0, pm.width(), pm.height()).size())
    img = QImage(pm.width(), pm.height(), QImage.Format_ARGB32_Premultiplied)
    img.fill(Qt.white)
    painter = QPainter(img)
    scene.render(painter, QRectF(0, 0, pm.width(), pm.height()), src)
    painter.end()
    return img.convertToFormat(QImage.Format_RGB888)


def _grey_outside_source(image: QImage, mask: np.ndarray) -> QImage:
    """A copy of an RGB888 view with every pixel where mask is False (the
    renderer's out-of-source fill) painted #d9d9d9, so it does not read as
    a black scan edge. The figure itself is not changed."""
    w, h, bpl = image.width(), image.height(), image.bytesPerLine()
    rgb = (np.frombuffer(image.constBits(), np.uint8, count=image.sizeInBytes())
           .reshape(h, bpl)[:, :w * 3].reshape(h, w, 3).copy())
    rgb[~mask] = OUTSIDE_SOURCE_GREY
    return QImage(rgb.data, w, h, w * 3, QImage.Format_RGB888).copy()


def build_row_views(project: Project, workspace: Workspace, row: TransparencyRow) -> list[MembraneView]:
    """The figure view, then the "as acquired" view when the rule asks for
    it. Never changes the project; logs nothing."""
    d = row_display(row)
    bands = list(_figure_marker_bands(project, row.blot, row.channel))
    markers = [(float(a.y_px), label, hl) for a, label, hl in bands]
    ladder = getattr(row.blot, "overlay_ladder", None)
    side = getattr(ladder, "side", "left") if ladder is not None else "left"

    # Figure view: the figure's own display; the scene's crop rectangle.
    scene = provenance_scene(project, workspace, row)
    rect = scene_crop_rect(scene)
    caption = (f"As in the figure: levels {d.black}–{d.white}, γ={_fmt_num(d.gamma)}"
               + (", inverted" if d.invert else "")
               + (f", rotated {_fmt_num(d.rotation_deg)}°" if d.rotation_deg else "")
               + (f", {_flip_text(d)}" if _flip_text(d) else "")
               + ". Outline: region shown in the figure.")
    image = _composite(scene)
    # Pixels of the displayed frame outside the source (a rotation other
    # than 180°, or 90/270 on a non-square image): grey on this page.
    inside = displayed_source_mask(image.width(), image.height(), d.rotation_deg, d.flip_h, d.flip_v)
    has_legend = legend_has_rows(project)
    notes = []
    if not markers:
        notes.append("No molecular-weight markers are assigned for this row.")
    if not has_legend:
        notes.append(NO_LANE_LABELS_NOTE)
    if not inside.all():
        image = _grey_outside_source(image, inside)
        notes.append(f"Rotated {_fmt_num(d.rotation_deg)}°: source corners outside the frame "
                     "are not shown; see the as-acquired view. Grey: outside the source image.")
    views = [MembraneView(
        kind=FIGURE_VIEW, image=image,
        crop_corners=[rect.topLeft(), rect.topRight(), rect.bottomRight(), rect.bottomLeft()],
        markers=markers, marker_side=side, caption=caption, notes=notes,
        lane_crop=(rect.x(), rect.width()) if has_legend else None,
        legend_project=project if has_legend else None,
    )]

    if d.needs_as_acquired:
        display = row.channel.display if row.channel is not None else row.blot.display
        scene = provenance_scene(project, workspace, row,
                                 as_acquired_display(display, d.full_scale))
        image = _composite(scene)
        args = crop_render_args(row.blot, project.panel, project=project, channel=row.channel)
        corners = crop_window_source_corners(image.width(), image.height(), *args.geometry)
        same = d.original_orientation
        caption = (f"As acquired: full source, linear levels (0–{d.full_scale}, γ=1), "
                   "original orientation" + (", inverted as in the figure" if d.invert else "")
                   + ". Outline: region shown in the figure.")
        if not same:
            if markers and has_legend:
                caption += " Molecular-weight markers and lane labels are shown on the figure view."
            elif markers:
                caption += " Molecular-weight markers are shown on the figure view."
            elif has_legend:
                caption += " Lane labels are shown on the figure view."
        xs = [x for x, _y in corners]
        # Lane labels only in the figure's orientation (as the markers): the
        # crop is then an upright rectangle on this view too.
        lanes = same and has_legend
        views.append(MembraneView(
            kind=AS_ACQUIRED_VIEW, image=image,
            crop_corners=[QPointF(x, y) for x, y in corners],
            markers=markers if same else [], marker_side=side, caption=caption,
            lane_crop=(min(xs), max(xs) - min(xs)) if lanes else None,
            legend_project=project if lanes else None,
        ))
    return views


# ---------------------------------------------------------------------------
# Lane labels: the panel legend, drawn by the figure's own renderer
# ---------------------------------------------------------------------------

def legend_has_rows(project: Project) -> bool:
    legend = getattr(project.panel, "legend", None)
    return bool(legend and (legend.upper_rows or legend.lower_rows))


def _lane_reference_rows(project: Project) -> list:
    """The rows whose cells sit one per lane (render.draw_legend_into_scene):
    every lower row, else the last upper row. The rule lives in
    labbook.lane_reference_rows (Qt-free), shared with the lab book's lane
    count."""
    return lane_reference_rows(project.panel.legend)


def _lane_label_widths(project: Project) -> list[tuple[float, int]]:
    """(width in legend units, lanes in its row) of every lane label."""
    style = project.panel.style
    scene = QGraphicsScene()
    out = []
    for row in _lane_reference_rows(project):
        cells = list(row.cells or [])
        n = max(1, len(cells))
        pt = _legend_row_pt(style, row)
        for text in cells:
            text = (text or "").strip()
            if text:
                item = add_text(scene, text, style.font_family, pt, doc_margin=NATURAL.doc_margin)
                out.append((text_size(item)[0], n))
    return out


@dataclass
class LaneLegend:
    """The panel legend for one view: drawn in legend units by
    render.draw_legend_into_scene, with the crop's columns at x = 0 ..
    lane_width_units, and printed at `scale` pt per unit."""
    scene: QGraphicsScene
    source: QRectF          # legend units: what is printed
    scale: float            # pt per legend unit
    crowded: bool           # below LANE_LABEL_MIN_PT: drawn at the minimum anyway

    @property
    def height_pt(self) -> float:
        return self.source.height() * self.scale


def _legend_scene(project: Project, crop_width_units: float) -> tuple[QGraphicsScene, QRectF]:
    style = project.panel.style
    scene = QGraphicsScene()
    ladder_w = float(style.ladder_col_width_px)
    # Left and right labels flank the crop, as the ladder and protein
    # columns flank the image in the figure.
    y_end = draw_legend_into_scene(scene, project, -ladder_w, 0.0, 0.0, crop_width_units)
    bounds = scene.itemsBoundingRect()
    bottom = max(bounds.bottom(), y_end - 10.0)       # without the gap before the image
    top = min(bounds.top(), 0.0)
    return scene, QRectF(bounds.left(), top, bounds.width(), bottom - top)


def legend_reserve_pt(project: Project) -> float:
    """The most height the lane labels take above an image (at
    LANE_LABEL_PT; shrinking to fit the lanes only lowers it), gap included."""
    _scene, source = _legend_scene(project, 100.0)    # height does not depend on the width
    base = float(project.panel.style.font_size_pt)
    return source.height() * LANE_LABEL_PT / base + LANE_LABEL_GAP_PT


def build_lane_legend(project: Project, crop_width_pt: float) -> LaneLegend:
    """The legend for a crop printed crop_width_pt wide: its base font at
    LANE_LABEL_PT, smaller if the widest lane label would not fit its lane,
    never below LANE_LABEL_MIN_PT (crowded then)."""
    base = float(project.panel.style.font_size_pt)
    scale = LANE_LABEL_PT / base
    fits = [crop_width_pt / (n * w) for w, n in _lane_label_widths(project) if w > 0]
    if fits:
        scale = min(scale, min(fits))
    crowded = scale * base < LANE_LABEL_MIN_PT - 1e-9
    if crowded:
        scale = LANE_LABEL_MIN_PT / base
    scene, source = _legend_scene(project, crop_width_pt / scale)
    return LaneLegend(scene, source, scale, crowded)


# ---------------------------------------------------------------------------
# Page text, from the report records
# ---------------------------------------------------------------------------

def row_header(row: TransparencyRow, figure_reference: str | None) -> tuple[str, str]:
    rec, br = row.record, row.blot_record
    ref = figure_reference or "Figure reference not set"
    name = br.get("display_name") or br["blot_id"]
    line1 = f"{ref} · row {row.number} of {row.total} · {name}"
    modality = "NIR fluorescence" if br.get("modality") == "nir_fluorescence" else "ECL"
    parts = [f"Protein: {rec['protein_label']['text'] or '—'}",
             f"Antibody: {rec.get('antibody_name') or '—'}",
             f"Modality: {modality}"]
    if row.channel is not None:
        cname = channel_name(rec)
        parts.append(f"Channel: ch{rec['channel_index']}" + (f" · {cname}" if cname else ""))
    return line1, " · ".join(parts)


def source_file_text(src: dict[str, Any]) -> str:
    """The instrument's own file name when known (original_source_path),
    with the stored copy's name; else the stored name."""
    original = src.get("original_source_path")
    if original:
        return f"{Path(str(original)).name} (stored as {src.get('filename')})"
    return str(src.get("filename"))


def _metadata_text(value) -> str:
    """A value of the free acquisition_metadata dict as text: numbers
    without trailing zeros, anything else as str()."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return format(value, "g")
    return str(value).strip()


def capture_line(src: dict[str, Any]) -> str | None:
    """"Captured with: <instrument>, <imaging mode>, exposure <s> s" from the
    source's acquisition metadata (the parts it has), or None without any.
    Never raises: the metadata is a free dict (an imported archive or a
    file's own tags can put anything there)."""
    acq = src.get("acquisition_metadata")
    if not isinstance(acq, dict):
        return None
    parts = []
    for key in ("model", "imaging_mode"):
        value = acq.get(key)
        if value is not None and _metadata_text(value):
            parts.append(_metadata_text(value))
    exposure = acq.get("exposure_s")
    if exposure is not None and _metadata_text(exposure):
        parts.append(f"exposure {_metadata_text(exposure)} s")
    return "Captured with: " + ", ".join(parts) if parts else None


def row_footer(row: TransparencyRow,
               loading_order: str = FIGURE_LEGEND) -> list[tuple[str, str]]:
    """(style, text) lines: style is "text", "mono", "warn" or "lossy".
    loading_order (loading_order.CHOICES): after the crop line, the row's
    loading-order line, for a row with a gel link and a choice other than
    the default (exactly 1.5.0's lines otherwise)."""
    rec, br = row.record, row.blot_record
    src = rec["source_image"]
    if row.channel is not None:
        crop, native, fallback = rec["crop"], rec["native_crop_px"], rec["crop_source"] == "blot_fallback"
        ops, clipping = rec, rec.get("levels_clipping")
    else:
        ops = rec["operations"]
        crop, native, fallback = ops["crop"], ops["native_crop_px"], False
        clipping = ops.get("levels_clipping")
    d = row_display(row)
    lines = [("text", f"Source file: {source_file_text(src)}")]
    captured = capture_line(src)
    if captured:
        lines.append(("text", captured))
    lines.append(("mono", f"SHA-256: {src.get('sha256')}"))
    geometry = (f"Crop (region cut): x={_fmt_num(crop['x'])}, y={_fmt_num(crop['y'])}, "
                f"{native['w']} × {native['h']} px" + (" (fallback: blot crop)" if fallback else "")
                + f" · Rotation: {_fmt_num(ops['rotation_deg'] or 0)}°"
                + (f" ({_flip_text(d)})" if _flip_text(d) else "")
                + f" · Levels: {d.black}–{d.white}, γ={_fmt_num(d.gamma)}"
                + (", inverted" if d.invert else ""))
    lines.append(("text", geometry))
    plan = row_line(loading_order, row.gel_link, row.gel)
    if plan:
        lines.append(("text", plan))
    _sev, sat_message = _saturation_crop_message(src.get("saturation_crop_region"))
    lines.append(("warn" if _sev == "warning" else "text", f"Crop-region saturation: {sat_message}"))
    if isinstance(clipping, dict):
        lines.append(("text", _levels_clipping_line(clipping)))
        if clipping.get("warning"):
            lines.append(("warn", f"⚠ {clipping['warning']}"))
    for key in ("gamma_warning",):
        if rec.get(key):
            lines.append(("warn", f"⚠ {rec[key]}"))
    for key in ("bit_depth_warning", "float_scale_warning"):
        if src.get(key):
            lines.append(("warn", f"⚠ {src[key]}"))
    overlay = br.get("overlay") or {}
    if overlay.get("present") and overlay.get("asset") and overlay.get("visible", True):
        asset = overlay["asset"]
        alpha = _fmt_num(overlay.get("alpha", 1))
        lines.append(("text", f"Membrane overlay (multiplied, opacity {alpha}): {source_file_text(asset)}"))
        lines.append(("mono", f"Overlay SHA-256: {asset.get('sha256')}"))
    if src.get("lossy_jpeg_warning"):
        lines.append(("lossy", f"⚠ {src['lossy_jpeg_warning']}"))
    return lines


# ---------------------------------------------------------------------------
# PDF
# ---------------------------------------------------------------------------

DEFAULT_FONT_FAMILY = "Arial"   # models.Style's default


def _font(family: str, size: float, *, bold: bool = False) -> QFont:
    """All page text is in the panel style's font family (Arial by
    default), hashes included."""
    f = QFont(family or DEFAULT_FONT_FAMILY)
    f.setPointSizeF(size)
    f.setBold(bold)
    # No OpenType shaping: the system font's contextual alternates otherwise
    # write a colon between digits ("10:00") and some spaces as glyphs whose
    # text, copied or extracted from the PDF, is wrong. Hashes, times and
    # names must copy out exactly as shown.
    f.setStyleStrategy(QFont.PreferNoShaping)
    return f


_STYLE_COLOR = {"text": "#222222", "mono": "#222222", "warn": "#92400e", "lossy": "#b91c1c"}


class _Page:
    """Text flow on a page, in pt (the writer works at 72 dpi)."""

    def __init__(self, painter: QPainter, writer, width: float, height: float,
                 *, family: str = DEFAULT_FONT_FAMILY, dry: bool = False):
        # writer: the paint device text is measured on (QPdfWriter or
        # QSvgGenerator), at 72 dpi.
        self.p, self.writer, self.dry = painter, writer, dry
        self.family = family
        self.width, self.height = width, height
        self.left, self.right = MARGIN_PT, width - MARGIN_PT
        self.y = MARGIN_PT
        # The native-scale TIFF (_write_row_tiff): each view's own fitted
        # scale is recorded in `scales`; `forced_scale` (pt per image pixel)
        # replaces it, and `snap` (device pixels per pt) puts each image on
        # whole device pixels. None: the PDF and SVG layout, unchanged.
        self.scales: list[float] = []
        self.forced_scale: float | None = None
        self.snap: float | None = None
        self.placed: list[QPoint] = []      # each image's top-left, device pixels

    def font(self, size: float, *, bold: bool = False) -> QFont:
        return _font(self.family, size, bold=bold)

    def text_height(self, text: str, font: QFont, width: float, wrap: bool = True) -> float:
        fm = QFontMetricsF(font, self.writer)
        flags = int(Qt.TextWordWrap) if wrap else 0
        return fm.boundingRect(QRectF(0, 0, width, 10_000), flags, text).height()

    def draw(self, text: str, font: QFont, *, x: float | None = None, y: float | None = None,
             width: float | None = None, color: str = "#222222", wrap: bool = True) -> float:
        x = self.left if x is None else x
        y = self.y if y is None else y
        width = (self.right - x) if width is None else width
        h = self.text_height(text, font, width, wrap)
        if self.dry:
            return h
        self.p.setFont(font)
        self.p.setPen(QColor(color))
        flags = int(Qt.AlignLeft | Qt.AlignTop) | (int(Qt.TextWordWrap) if wrap else 0)
        self.p.drawText(QRectF(x, y, width, h + 1), flags, text)
        return h

    def line(self, text: str, font: QFont, color: str = "#222222", gap: float = 2.0,
             wrap: bool = True) -> None:
        self.y += self.draw(text, font, color=color, wrap=wrap) + gap


def _line_font(page: _Page, style: str) -> QFont:
    return page.font(6.5) if style == "mono" else page.font(7.0)


def _draw_lane_legend(page: _Page, legend: LaneLegend, box: QRectF, *,
                      origin_x: float, bottom: float) -> None:
    """Print the legend scene with its x = 0 at origin_x (the crop's left
    edge on the page) and its bottom at `bottom`, clipped to the view's box.
    Text stays text (QGraphicsTextItem) in the PDF and the SVG."""
    if page.dry:
        return
    k = legend.scale
    top = bottom - legend.height_pt
    p = page.p
    p.save()
    p.setClipRect(box)
    p.translate(origin_x, top - legend.source.top() * k)
    p.scale(k, k)
    legend.scene.render(p, legend.source, legend.source, Qt.IgnoreAspectRatio)
    p.restore()


@dataclass
class ViewLayout:
    """Where a view goes in its box (pt): the image's top-left and scale (pt
    per image pixel), the lane labels (None without) with the page x of the
    legend's x = 0 (the crop's left edge), and the notes printed below."""
    caption_bottom: float
    ix: float
    iy: float
    scale: float
    legend: LaneLegend | None
    legend_origin_x: float
    notes: list[str]


def _view_layout(page: _Page, view: MembraneView, box: QRectF) -> ViewLayout:
    cap_font, note_font, label_font = page.font(7.5, bold=True), page.font(7.0), page.font(6.5, bold=True)
    y = box.top() + page.text_height(view.caption, cap_font, box.width()) + 4
    notes = list(view.notes)

    fm = QFontMetricsF(label_font, page.writer)
    labels = [lab for _y, lab, _h in view.markers if lab]
    tick, gap = 6.0, 2.0
    gutter = (max((fm.horizontalAdvance(lab) for lab in labels), default=0.0) + tick + 3 * gap
              if view.markers else 0.0)
    lanes = view.lane_crop is not None and view.legend_project is not None
    # Room for the lane labels above the image: their height at
    # LANE_LABEL_PT (shrinking to fit the lanes only lowers it).
    reserve = legend_reserve_pt(view.legend_project) if lanes else 0.0
    iw, ih = view.image.width(), view.image.height()
    legend = None
    for _attempt in range(2):          # again if the crowded note takes room
        notes_h = sum(page.text_height(n, note_font, box.width()) + 2 for n in notes)
        avail = QRectF(box.left(), y + reserve, box.width() - gutter,
                       box.bottom() - y - reserve - notes_h - 4)
        scale = min(avail.width() / iw, avail.height() / ih)
        if not lanes:
            break
        legend = build_lane_legend(view.legend_project, view.lane_crop[1] * scale)
        if not legend.crowded or CROWDED_LANE_LABELS_NOTE in notes:
            break
        notes.append(CROWDED_LANE_LABELS_NOTE)
    page.scales.append(scale)
    if page.forced_scale is not None:       # never larger than the fitted scale
        scale = page.forced_scale
        if lanes:
            legend = build_lane_legend(view.legend_project, view.lane_crop[1] * scale)
    w = iw * scale
    left_gutter = gutter if view.marker_side != "right" else 0.0
    ix = box.left() + left_gutter + (avail.width() - w) / 2.0
    iy = y + reserve
    if page.snap is not None:               # the image on whole device pixels
        ix, iy = round(ix * page.snap) / page.snap, round(iy * page.snap) / page.snap
    origin_x = ix + view.lane_crop[0] * scale if legend is not None else 0.0
    return ViewLayout(y, ix, iy, scale, legend, origin_x, notes)


def _draw_view(page: _Page, view: MembraneView, box: QRectF) -> None:
    p = page.p
    cap_font, note_font, label_font = page.font(7.5, bold=True), page.font(7.0), page.font(6.5, bold=True)
    page.draw(view.caption, cap_font, x=box.left(), y=box.top(), width=box.width())
    layout = _view_layout(page, view, box)
    ix, iy, scale = layout.ix, layout.iy, layout.scale
    w, h = view.image.width() * scale, view.image.height() * scale
    if layout.legend is not None:
        _draw_lane_legend(page, layout.legend, box, origin_x=layout.legend_origin_x,
                          bottom=iy - LANE_LABEL_GAP_PT)
    tick, gap = 6.0, 2.0
    target = QRectF(ix, iy, w, h)
    if page.snap is not None:
        # Native-scale TIFF: one device pixel per image pixel, copied as is.
        p.save()
        p.resetTransform()
        at = QPoint(round(ix * page.snap), round(iy * page.snap))
        page.placed.append(at)
        p.drawImage(at, view.image)
        p.restore()
    else:
        p.drawImage(target, view.image)      # embedded at its own pixel size
    p.setPen(QPen(QColor("#9ca3af"), 0.5))
    p.setBrush(Qt.NoBrush)
    p.drawRect(target)

    # The figure's crop: a rectangle on the figure view, the rotated,
    # flipped quadrilateral on the as-acquired view.
    p.setPen(QPen(QColor(OUTLINE_COLOR), 1.0))
    p.drawPolygon(QPolygonF([QPointF(ix + c.x() * scale, iy + c.y() * scale)
                             for c in view.crop_corners]))

    p.setFont(label_font)
    for y_px, label, highlighted in view.markers:
        yy = iy + y_px * scale
        if not (iy - 0.5 <= yy <= iy + h + 0.5):
            continue
        p.setPen(QPen(QColor("#000000"), 1.5 if highlighted else 0.75))
        if view.marker_side == "right":
            x0, x1 = ix + w + gap, ix + w + gap + tick
            p.drawLine(QPointF(x0, yy), QPointF(x1, yy))
            if label:
                p.drawText(QRectF(x1 + gap, yy - 6, 200, 12),
                           int(Qt.AlignLeft | Qt.AlignVCenter), label)
        else:
            x1, x0 = ix - gap, ix - gap - tick
            p.drawLine(QPointF(x0, yy), QPointF(x1, yy))
            if label:
                p.drawText(QRectF(x0 - gap - 200, yy - 6, 200, 12),
                           int(Qt.AlignRight | Qt.AlignVCenter), label)

    ny = iy + h + 4
    for n in layout.notes:
        ny += page.draw(n, note_font, x=box.left(), y=ny, width=box.width(), color="#4b5563") + 2


def _draw_row_page(page: _Page, row: TransparencyRow, views: list[MembraneView],
                   figure_reference: str | None,
                   extra_footer: list[tuple[str, str]] | None = None,
                   loading_order: str = FIGURE_LEGEND) -> None:
    line1, line2 = row_header(row, figure_reference)
    page.line(line1, page.font(11.0, bold=True), gap=3)
    page.line(line2, page.font(8.5), gap=5)
    page.p.setPen(QPen(QColor("#d1d5db"), 0.5))
    page.p.drawLine(QPointF(page.left, page.y), QPointF(page.right, page.y))
    page.y += 8

    footer = row_footer(row, loading_order) + list(extra_footer or [])
    width = page.right - page.left
    heights = [page.text_height(t, _line_font(page, s), width, wrap=s != "mono") + 1.5 for s, t in footer]
    footer_top = page.height - MARGIN_PT - sum(heights)

    n = len(views)
    box_w = (width - (n - 1) * VIEW_GAP_PT) / n
    for k, view in enumerate(views):
        box = QRectF(page.left + k * (box_w + VIEW_GAP_PT), page.y, box_w, footer_top - 10 - page.y)
        _draw_view(page, view, box)

    page.p.setPen(QPen(QColor("#d1d5db"), 0.5))
    page.p.drawLine(QPointF(page.left, footer_top - 5), QPointF(page.right, footer_top - 5))
    page.y = footer_top
    for (style, text), h in zip(footer, heights):
        page.draw(text, _line_font(page, style), color=_STYLE_COLOR[style], wrap=style != "mono")
        page.y += h


def _cover_lines(report: dict[str, Any], rows: list[TransparencyRow], excluded: list[str],
                 figure_reference: str | None, report_json_name: str,
                 report_json_sha256: str, exported_utc: str,
                 no_markers: list[int], cover_pages: int,
                 loading_order: str = FIGURE_LEGEND,
                 appendix: list[dict[str, Any]] | None = None) -> list[tuple[str, str]]:
    lines = [
        ("h2", f"Figure reference: {figure_reference or 'not set'}"),
        ("text", f"Project: {report['project']['name']}"),
        ("text", f"PysternBlot version: {report['pysternblot_version']}"),
        ("text", f"Exported (UTC): {exported_utc}"),
        ("text", f"Integrity report schema: {report['schema']}"),
        ("text", f"Integrity report exported with this PDF: {report_json_name}"),
        ("mono", f"Integrity report JSON SHA-256: {report_json_sha256}"),
        ("gap", ""),
        ("text", ("Full, uncropped membranes of every blot row in the figure, with their "
                  "molecular-weight markers and the region shown in the figure outlined in red. "
                  "Every value on the following pages comes from the integrity report above.")),
        ("gap", ""),
        ("h3", "Pages"),
    ]
    for row in rows:
        rec = row.record
        name = row.blot_record.get("display_name") or row.blot_record["blot_id"]
        text = (f"Page {row.number + cover_pages}: row {row.number} of {row.total} · {name} · "
                f"{rec['protein_label']['text'] or '—'}")
        if row.channel is not None:
            cname = channel_name(rec)
            text += f" · ch{rec['channel_index']}" + (f" · {cname}" if cname else "")
        lines.append(("text", text))
    plans = loading_plan_cover_lines(loading_order, report)
    if plans:
        lines += [("gap", ""), ("h3", "Loading plans")] + [("text", t) for t in plans]
    if appendix:
        first = cover_pages + len(rows) + 1
        last = first + len(appendix) - 1
        where = f"Page {first}" if first == last else f"Pages {first}–{last}"
        lines += [("gap", ""), ("h3", APPENDIX_TITLE),
                  ("text", (f"{where}: {len(appendix)} lab-book attachment(s) linked to "
                            f"the figure's rows. {APPENDIX_NOT_DATA}"))]
    lines += [("gap", ""), ("h3", "Not in the figure (no page)")]
    lines += [("text", e) for e in excluded] or [("text", "None.")]
    warnings = []
    if no_markers:
        warnings.append("No molecular-weight markers assigned: row(s) "
                        + ", ".join(str(n) for n in no_markers) + ".")
    lossy = [row.number for row in rows if row.record["source_image"].get("lossy_jpeg")]
    if lossy:
        warnings.append("JPEG-coded (lossy) source: row(s) " + ", ".join(map(str, lossy)) + ".")
    if warnings:
        lines += [("gap", ""), ("h3", "Warnings")] + [("warn", w) for w in warnings]
    return lines


APPENDIX_TITLE = "Documentation appendix"
APPENDIX_NOT_DATA = "Not part of the figure's data."
APPENDIX_DECODED = "Image decoded from the stored file; no further compression."
APPENDIX_PDF = "PDF: not reproduced here; identified by its SHA-256."
APPENDIX_MISSING = "file missing from workspace"
APPENDIX_UNREADABLE = "The image cannot be decoded here; identified by its SHA-256."
_KIND_TEXT = {"photo": "Photo", "ponceau": "Ponceau", "protocol": "Protocol", "other": "Other"}


def appendix_items(project: Project, report: dict[str, Any]) -> list[dict[str, Any]]:
    """The attachments linked to the figure's rows (their blot or channel,
    or the gel that row is linked to), in order of the first row: each the
    report's record plus "rows" (figure row numbers)."""
    records = {a["sha256"]: a for a in (report.get("lab_book") or {}).get("attachments") or []}
    rows_of: dict[str, list[int]] = {}
    for number, (blot, ch) in enumerate(render_rows(project), start=1):
        for ref in attachments_for(project, blot.id, ch.channel_index if ch is not None else None):
            rows_of.setdefault(ref.sha256, []).append(number)
    return [{**records[sha], "rows": rows} for sha, rows in rows_of.items() if sha in records]


def appendix_lines(item: dict[str, Any]) -> list[tuple[str, str]]:
    rows = item["rows"]
    lines = [("h3", item.get("name") or item["sha256"]),
             ("text", f"{_KIND_TEXT.get(item.get('kind'), item.get('kind'))} · "
                      f"{item.get('media_type')}"
                      + (f" · JPEG-coded ({item['lossy_jpeg']})" if item.get("lossy_jpeg") else "")),
             ("mono", f"SHA-256: {item['sha256']}"),
             ("text", ("Linked to figure row " if len(rows) == 1 else "Linked to figure rows ")
              + ", ".join(map(str, rows)))]
    return lines


def _draw_appendix_page(page: _Page, item: dict[str, Any], workspace: Workspace) -> None:
    page.line(APPENDIX_TITLE, page.font(14.0, bold=True), gap=2)
    page.line(f"{APPENDIX_NOT_DATA} A lab-book attachment linked to the figure's rows, "
              "as stored with the lab book.", page.font(8.0), color="#4b5563", gap=8)
    fonts = {"h3": page.font(10.0, bold=True), "text": page.font(9.0), "mono": page.font(8.0)}
    for style, text in appendix_lines(item):
        page.line(text, fonts[style], wrap=style != "mono")
    page.y += 6
    path = attachment_file(workspace, item["sha256"])
    if path is None or item.get("present_in_workspace") is False:
        page.line(f"⚠ {APPENDIX_MISSING}", page.font(9.0), color=_STYLE_COLOR["warn"])
        return
    if item.get("media_type") == "application/pdf":
        page.line(APPENDIX_PDF, page.font(9.0))
        return
    reader = QImageReader(str(path))
    reader.setAutoTransform(False)
    image = reader.read()
    if image.isNull():
        page.line(APPENDIX_UNREADABLE, page.font(9.0))
        return
    page.line(APPENDIX_DECODED, page.font(8.0), color="#4b5563", gap=6)
    box = QRectF(page.left, page.y, page.right - page.left, page.height - MARGIN_PT - page.y)
    scale = min(box.width() / image.width(), box.height() / image.height())
    target = QRectF(box.left(), box.top(), image.width() * scale, image.height() * scale)
    if not page.dry:
        page.p.drawImage(target, image)
    page.y += target.height()


def write_blot_transparency_pdf(
    path: str | Path,
    *,
    project: Project,
    workspace: Workspace,
    report: dict[str, Any],
    report_json_name: str,
    report_json_sha256: str,
    exported_utc: str,
    loading_order: str = FIGURE_LEGEND,
    documentation_appendix: bool = False,
) -> int:
    """Write the blot transparency PDF; return its page count. The cover,
    then one page per figure row; with documentation_appendix, one page per
    lab-book attachment linked to the figure's rows (appendix_items).
    Raises ValueError with no rows, OSError if the file cannot be written. loading_order: the lane-label choice
    (loading_order.CHOICES; the default prints exactly as 1.5.0)."""
    rows = figure_rows(project, report)
    if not rows:
        raise ValueError("No blot or channel is included in the final figure.")
    figure_reference = report["panel"].get("figure_reference")
    row_views = [build_row_views(project, workspace, row) for row in rows]
    no_markers = [row.number for row, views in zip(rows, row_views) if not views[0].markers]

    writer = _pdf_writer(path, f"Blot transparency — {figure_reference or report['project']['name']}",
                         report)
    painter = _begin(writer, path, "PDF")
    size = writer.pageLayout().fullRectPoints()
    width, height = float(size.width()), float(size.height())
    excluded = excluded_items(project)
    family = project.panel.style.font_family
    appendix = appendix_items(project, report) if documentation_appendix else []

    def cover(cover_pages: int, dry: bool) -> int:
        """Lay out (dry) or draw the cover; return the pages it takes."""
        page = _Page(painter, writer, width, height, family=family, dry=dry)
        page.line("Blot transparency", page.font(20.0, bold=True), gap=10)
        fonts = {"h2": page.font(12.0, bold=True), "h3": page.font(10.0, bold=True),
                 "text": page.font(9.0), "warn": page.font(9.0), "mono": page.font(8.0)}
        used = 1
        for style, text in _cover_lines(report, rows, excluded, figure_reference,
                                        report_json_name, report_json_sha256, exported_utc,
                                        no_markers, cover_pages, loading_order,
                                        appendix):
            if style == "gap":
                page.y += 6
                continue
            font = fonts[style]
            if page.y + page.text_height(text, font, page.right - page.left) > height - MARGIN_PT:
                if not dry:
                    writer.newPage()
                used += 1
                page = _Page(painter, writer, width, height, family=family, dry=dry)
                page.line("Blot transparency (continued)", page.font(12.0, bold=True), gap=8)
            page.line(text, font, color=_STYLE_COLOR.get(style, "#222222"),
                      wrap=style != "mono")
        return used

    try:
        # Page numbers on the cover depend on the cover's own length.
        cover_pages = cover(1, dry=True)
        cover_pages = cover(cover_pages, dry=True)
        pages = cover(cover_pages, dry=False)
        for row, views in zip(rows, row_views):
            writer.newPage()
            pages += 1
            _draw_row_page(_Page(painter, writer, width, height, family=family),
                           row, views, figure_reference, loading_order=loading_order)
        for item in appendix:
            writer.newPage()
            pages += 1
            _draw_appendix_page(_Page(painter, writer, width, height, family=family),
                                item, workspace)
    finally:
        painter.end()
    return pages


def _pdf_writer(path: str | Path, title: str, report: dict[str, Any]) -> QPdfWriter:
    """A4 landscape, no margins, 72 dpi (1 device unit = 1 pt)."""
    writer = QPdfWriter(str(path))
    writer.setPageSize(QPageSize(QPageSize.A4))
    writer.setPageOrientation(QPageLayout.Landscape)
    writer.setPageMargins(QMarginsF(0, 0, 0, 0))
    writer.setResolution(72)
    writer.setTitle(title)
    writer.setCreator(f"PysternBlot {report['pysternblot_version']}")
    return writer


def _begin(device, path: str | Path, what: str) -> QPainter:
    painter = QPainter(device)
    if not painter.isActive():
        raise OSError(f"Could not open the {what} for writing:\n{path}")
    painter.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing
                           | QPainter.LosslessImageRendering)
    return painter


# ---------------------------------------------------------------------------
# Per-row pages: one PDF and one SVG per figure row, to assemble
# ---------------------------------------------------------------------------

_GREEK = GREEK_NAMES
NAME_PART_MAX = 40


def safe_name_part(text: str | None) -> str:
    """A file-name part from free text: Greek letters by name (β -> beta),
    other characters folded to ASCII, anything outside [A-Za-z0-9-] as "_"
    (runs collapsed, none at the ends), at most NAME_PART_MAX characters;
    "" when nothing is left."""
    text = "".join(_GREEK.get(c.lower(), c) for c in (text or ""))
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    text = re.sub(r"[^A-Za-z0-9-]+", "_", text).strip("_-")
    return text[:NAME_PART_MAX].strip("_-")


def figure_reference_base(figure_reference: str | None, fallback: str) -> str:
    """The base of every file name of a journal export: the figure reference
    without spaces or dots ("Fig. 2B" -> "Fig2B"), else `fallback` (the
    project-name base)."""
    ref = re.sub(r"[\s.]+", "", figure_reference or "")
    return safe_name_part(ref) or fallback


def _row_stem(base: str, number: int, blot: Blot, channel: BlotChannel | None) -> str:
    parts = [base, f"row{number}"]
    label = channel.protein_label if channel is not None else blot.protein_label
    protein = safe_name_part(getattr(label, "text", ""))
    if protein:
        parts.append(protein)
    if channel is not None:
        nm = channel.wavelength_nm
        parts.append(f"{nm}nm" if nm is not None else f"ch{channel.channel_index}")
    parts.append("uncropped")
    return "_".join(parts)


def row_page_stem(base: str, row: TransparencyRow) -> str:
    """E.g. "Fig2B_row1_GAPDH_uncropped", "Fig2B_row3_Actin_785nm_uncropped"
    (NIR: the channel's wavelength, else ch<index>); no protein part when
    the row has no protein label. From the model, whose values the report
    records copy, so row_page_stems() gives the same names before any
    report is built."""
    return _row_stem(base, row.number, row.blot, row.channel)


def row_page_stems(project: Project, base: str) -> list[str]:
    """The per-row page names of the figure's rows, without a report (to
    confirm overwrites before the export writes anything)."""
    return [_row_stem(base, i, blot, ch)
            for i, (blot, ch) in enumerate(_render_rows(project), start=1)]


def row_page_footer(report_json_name: str, report_json_sha256: str,
                    exported_utc: str) -> tuple[str, str]:
    """The line a per-row page adds below the combined PDF's footer: these
    pages travel without the cover that cites the report."""
    text = (f"From {report_json_name} (integrity report JSON SHA-256 "
            f"{report_json_sha256}), exported {exported_utc}.")
    return ("text", text)


@dataclass
class RowPage:
    row: TransparencyRow
    pdf: Path
    svg: Path | None
    tiff: Path | None = None


TIFF_MAX_PX = 32_767     # the longest side of the annotated TIFF
_DPM_72 = round(72 / 0.0254)   # dots per metre: 72 dpi, 1 device pixel = 1 pt


def _tiff_canvas(width: int, height: int) -> QImage:
    image = QImage(width, height, QImage.Format_RGB32)
    image.fill(Qt.white)
    image.setDotsPerMeterX(_DPM_72)            # text measured in pt, as on the PDF
    image.setDotsPerMeterY(_DPM_72)
    return image


def tiff_page_scale(row: TransparencyRow, views: list[MembraneView],
                    figure_reference: str | None, extra: list[tuple[str, str]],
                    family: str, loading_order: str = FIGURE_LEGEND) -> float:
    """Device pixels per pt that put every view's image on the page at one
    device pixel per image pixel: the inverse of the smallest scale the PDF
    page fits a view at (the views then share that scale)."""
    width, height = _a4_landscape_pt()
    scratch = _tiff_canvas(round(width), round(height))
    painter = _begin(scratch, "the annotated TIFF", "TIFF")
    page = _Page(painter, scratch, width, height, family=family)
    try:
        _draw_row_page(page, row, views, figure_reference, extra, loading_order)
    finally:
        painter.end()
    return 1.0 / min(page.scales)


def _write_row_tiff(path: Path, row: TransparencyRow, views: list[MembraneView],
                    figure_reference: str | None, extra: list[tuple[str, str]],
                    family: str, loading_order: str = FIGURE_LEGEND) -> list[QPoint]:
    """The row's page as an RGB TIFF (LZW): the PDF page's layout, scaled so
    that each membrane image falls on one device pixel per image pixel (no
    resampling); text, lines and margins keep the page's proportions. Its
    resolution makes it print at the PDF's A4 size. Raises ValueError when a
    side would exceed TIFF_MAX_PX, OSError when it cannot be written.
    Returns where each view's image is, in TIFF pixels (top-left)."""
    k = tiff_page_scale(row, views, figure_reference, extra, family, loading_order)
    width, height = _a4_landscape_pt()
    w_px, h_px = round(width * k), round(height * k)
    if max(w_px, h_px) > TIFF_MAX_PX:
        raise ValueError(
            f"The annotated TIFF of row {row.number} would be {w_px} × {h_px} px, more than "
            f"{TIFF_MAX_PX:,} px a side, to show the membrane at its own pixel size.")
    image = _tiff_canvas(w_px, h_px)
    painter = _begin(image, path, "TIFF")
    try:
        painter.scale(k, k)
        page = _Page(painter, image, width, height, family=family)
        page.forced_scale, page.snap = 1.0 / k, k
        _draw_row_page(page, row, views, figure_reference, extra, loading_order)
    finally:
        painter.end()
    placed = list(page.placed)
    out = image.convertToFormat(QImage.Format_RGB888)
    dpm = round(72 * k / 0.0254)
    out.setDotsPerMeterX(dpm)
    out.setDotsPerMeterY(dpm)
    writer = QImageWriter(str(path), b"tiff")
    writer.setCompression(1)                   # Qt's TIFF plugin: 1 = LZW
    if not writer.write(out):
        raise OSError(f"Could not write the TIFF:\n{path}\n{writer.errorString()}")
    return placed


def _a4_landscape_pt() -> tuple[float, float]:
    size = QPageSize(QPageSize.A4).sizePoints()
    return float(max(size.width(), size.height())), float(min(size.width(), size.height()))


def write_row_pages(
    folder: str | Path,
    base: str,
    *,
    project: Project,
    workspace: Workspace,
    report: dict[str, Any],
    report_json_name: str,
    report_json_sha256: str,
    exported_utc: str,
    stems: list[str] | None = None,
    svg: bool = True,
    tiff: bool = False,
    loading_order: str = FIGURE_LEGEND,
) -> list[RowPage]:
    """One PDF and one SVG per figure row, named row_page_stem(base, row)
    (or `stems`, one per row; then `base` is unused); without the SVG when
    svg is False; with the native-scale TIFF (_write_row_tiff) when tiff,
    each the combined PDF's page for that row (same text, same views, same
    images embedded losslessly at their own pixel size) plus the line citing
    the report. Raises ValueError with no rows, OSError if a file cannot be
    written. Display-only: logs nothing (the caller logs each file).
    loading_order: as write_blot_transparency_pdf."""
    rows = figure_rows(project, report)
    if not rows:
        raise ValueError("No blot or channel is included in the final figure.")
    figure_reference = report["panel"].get("figure_reference")
    family = project.panel.style.font_family
    extra = [row_page_footer(report_json_name, report_json_sha256, exported_utc)]
    folder = Path(folder)
    out = []
    if stems is not None and len(stems) != len(rows):
        raise ValueError("One page name per figure row is needed.")
    for row in rows:
        views = build_row_views(project, workspace, row)
        stem = row_page_stem(base, row) if stems is None else stems[row.number - 1]
        title = (f"Blot transparency — {figure_reference or report['project']['name']} — "
                 f"row {row.number} of {row.total}")
        pdf, svg_path = folder / f"{stem}.pdf", folder / f"{stem}.svg"

        writer = _pdf_writer(pdf, title, report)
        painter = _begin(writer, pdf, "PDF")
        size = writer.pageLayout().fullRectPoints()
        try:
            _draw_row_page(_Page(painter, writer, float(size.width()), float(size.height()),
                                 family=family), row, views, figure_reference, extra,
                           loading_order)
        finally:
            painter.end()

        tiff_path = None
        if tiff:
            tiff_path = folder / f"{stem}.tif"
            _write_row_tiff(tiff_path, row, views, figure_reference, extra, family,
                            loading_order)
        if not svg:
            out.append(RowPage(row, pdf, None, tiff_path))
            continue
        width, height = _a4_landscape_pt()
        generator = QSvgGenerator()
        generator.setFileName(str(svg_path))
        generator.setSize(QSize(round(width), round(height)))
        generator.setViewBox(QRectF(0, 0, width, height))
        generator.setResolution(72)                   # 1 user unit = 1 pt
        generator.setTitle(title)
        generator.setDescription(f"PysternBlot {report['pysternblot_version']}")
        painter = _begin(generator, svg_path, "SVG")
        try:
            _draw_row_page(_Page(painter, generator, width, height, family=family),
                           row, views, figure_reference, extra, loading_order)
        finally:
            painter.end()
        if not svg_path.is_file():
            raise OSError(f"Could not write the SVG:\n{svg_path}")
        out.append(RowPage(row, pdf, svg_path, tiff_path))
    return out
