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

Every value printed on a page comes from the integrity report built for the
export (the report's v4 records), not recomputed here. Images are composited
in a raster first (Qt's PDF engine does not write the overlay's Multiply
blend mode), then embedded losslessly at their own pixel size: the writer
works at 72 dpi (1 device unit = 1 pt) with LosslessImageRendering, so each
view is one Flate-compressed RGB image, never JPEG. Text stays live.

Display-only: nothing here changes the project or writes to its log.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from PySide6.QtCore import QMarginsF, QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontDatabase,
    QFontMetricsF,
    QImage,
    QPageLayout,
    QPageSize,
    QPainter,
    QPdfWriter,
    QPen,
    QPolygonF,
)
from PySide6.QtWidgets import QGraphicsPixmapItem

from .image_utils import crop_window_source_corners, displayed_source_mask
from .integrity import _levels_clipping_line, _saturation_crop_message
from .models import Blot, BlotChannel, DisplaySettings, Project
from .render import (
    PROVENANCE_IMAGE_ORIGIN,
    MultiplyPixmapItem,
    _figure_marker_bands,
    _render_rows,
    build_provenance_scene,
)
from .storage import Workspace, crop_render_args
from .ui.crop_rect_item import CropRectItem

OUTLINE_COLOR = "#e11d48"     # the figure's crop on both views
OUTSIDE_SOURCE_GREY = 0xD9    # #d9d9d9: the renderer's out-of-source fill, on these pages
MARGIN_PT = 34.0              # 12 mm
VIEW_GAP_PT = 18.0
FIGURE_VIEW = "figure"
AS_ACQUIRED_VIEW = "as_acquired"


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
        out.append(TransparencyRow(i, len(rows), blot, ch, record, blot_record))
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
    notes = []
    if not markers:
        notes.append("No molecular-weight markers are assigned for this row.")
    if not inside.all():
        image = _grey_outside_source(image, inside)
        notes.append(f"Rotated {_fmt_num(d.rotation_deg)}°: source corners outside the frame "
                     "are not shown; see the as-acquired view. Grey: outside the source image.")
    views = [MembraneView(
        kind=FIGURE_VIEW, image=image,
        crop_corners=[rect.topLeft(), rect.topRight(), rect.bottomRight(), rect.bottomLeft()],
        markers=markers, marker_side=side, caption=caption, notes=notes,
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
        if markers and not same:
            caption += " Molecular-weight markers are shown on the figure view."
        views.append(MembraneView(
            kind=AS_ACQUIRED_VIEW, image=image,
            crop_corners=[QPointF(x, y) for x, y in corners],
            markers=markers if same else [], marker_side=side, caption=caption,
        ))
    return views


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


def row_footer(row: TransparencyRow) -> list[tuple[str, str]]:
    """(style, text) lines: style is "text", "mono", "warn" or "lossy"."""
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
    lines = [("text", f"Source file: {source_file_text(src)}"),
             ("mono", f"SHA-256: {src.get('sha256')}")]
    geometry = (f"Crop (region cut): x={_fmt_num(crop['x'])}, y={_fmt_num(crop['y'])}, "
                f"{native['w']} × {native['h']} px" + (" (fallback: blot crop)" if fallback else "")
                + f" · Rotation: {_fmt_num(ops['rotation_deg'] or 0)}°"
                + (f" ({_flip_text(d)})" if _flip_text(d) else "")
                + f" · Levels: {d.black}–{d.white}, γ={_fmt_num(d.gamma)}"
                + (", inverted" if d.invert else ""))
    lines.append(("text", geometry))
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

def _font(size: float, *, bold: bool = False, mono: bool = False) -> QFont:
    f = QFontDatabase.systemFont(QFontDatabase.FixedFont) if mono else QFont()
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

    def __init__(self, painter: QPainter, writer: QPdfWriter, width: float, height: float,
                 *, dry: bool = False):
        self.p, self.writer, self.dry = painter, writer, dry
        self.width, self.height = width, height
        self.left, self.right = MARGIN_PT, width - MARGIN_PT
        self.y = MARGIN_PT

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


def _line_font(style: str) -> QFont:
    return _font(6.5, mono=True) if style == "mono" else _font(7.0)


def _draw_view(page: _Page, view: MembraneView, box: QRectF) -> None:
    p = page.p
    cap_font, note_font, label_font = _font(7.5, bold=True), _font(7.0), _font(6.5, bold=True)
    y = box.top()
    y += page.draw(view.caption, cap_font, x=box.left(), y=y, width=box.width()) + 4
    notes_h = sum(page.text_height(n, note_font, box.width()) + 2 for n in view.notes)

    fm = QFontMetricsF(label_font, page.writer)
    labels = [lab for _y, lab, _h in view.markers if lab]
    tick, gap = 6.0, 2.0
    gutter = (max((fm.horizontalAdvance(lab) for lab in labels), default=0.0) + tick + 3 * gap
              if view.markers else 0.0)
    avail = QRectF(box.left(), y, box.width() - gutter, box.bottom() - y - notes_h - 4)
    iw, ih = view.image.width(), view.image.height()
    scale = min(avail.width() / iw, avail.height() / ih)
    w, h = iw * scale, ih * scale
    left_gutter = gutter if view.marker_side != "right" else 0.0
    ix = box.left() + left_gutter + (avail.width() - w) / 2.0
    iy = y
    target = QRectF(ix, iy, w, h)
    p.drawImage(target, view.image)          # embedded at its own pixel size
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
    for n in view.notes:
        ny += page.draw(n, note_font, x=box.left(), y=ny, width=box.width(), color="#4b5563") + 2


def _draw_row_page(page: _Page, row: TransparencyRow, views: list[MembraneView],
                   figure_reference: str | None) -> None:
    line1, line2 = row_header(row, figure_reference)
    page.line(line1, _font(11.0, bold=True), gap=3)
    page.line(line2, _font(8.5), gap=5)
    page.p.setPen(QPen(QColor("#d1d5db"), 0.5))
    page.p.drawLine(QPointF(page.left, page.y), QPointF(page.right, page.y))
    page.y += 8

    footer = row_footer(row)
    width = page.right - page.left
    heights = [page.text_height(t, _line_font(s), width, wrap=s != "mono") + 1.5 for s, t in footer]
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
        page.draw(text, _line_font(style), color=_STYLE_COLOR[style], wrap=style != "mono")
        page.y += h


def _cover_lines(report: dict[str, Any], rows: list[TransparencyRow], excluded: list[str],
                 figure_reference: str | None, report_json_name: str,
                 report_json_sha256: str, exported_utc: str,
                 no_markers: list[int], cover_pages: int) -> list[tuple[str, str]]:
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


def write_blot_transparency_pdf(
    path: str | Path,
    *,
    project: Project,
    workspace: Workspace,
    report: dict[str, Any],
    report_json_name: str,
    report_json_sha256: str,
    exported_utc: str,
) -> int:
    """Write the blot transparency PDF; return its page count. The cover,
    then one page per figure row. Raises ValueError with no rows, OSError if
    the file cannot be written."""
    rows = figure_rows(project, report)
    if not rows:
        raise ValueError("No blot or channel is included in the final figure.")
    figure_reference = report["panel"].get("figure_reference")
    row_views = [build_row_views(project, workspace, row) for row in rows]
    no_markers = [row.number for row, views in zip(rows, row_views) if not views[0].markers]

    writer = QPdfWriter(str(path))
    writer.setPageSize(QPageSize(QPageSize.A4))
    writer.setPageOrientation(QPageLayout.Landscape)
    writer.setPageMargins(QMarginsF(0, 0, 0, 0))
    writer.setResolution(72)                     # 1 device unit = 1 pt
    writer.setTitle(f"Blot transparency — {figure_reference or report['project']['name']}")
    writer.setCreator(f"PysternBlot {report['pysternblot_version']}")
    painter = QPainter(writer)
    if not painter.isActive():
        raise OSError(f"Could not open the PDF for writing:\n{path}")
    painter.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing
                           | QPainter.LosslessImageRendering)
    size = writer.pageLayout().fullRectPoints()
    width, height = float(size.width()), float(size.height())
    excluded = excluded_items(project)

    def cover(cover_pages: int, dry: bool) -> int:
        """Lay out (dry) or draw the cover; return the pages it takes."""
        page = _Page(painter, writer, width, height, dry=dry)
        page.line("Blot transparency", _font(20.0, bold=True), gap=10)
        fonts = {"h2": _font(12.0, bold=True), "h3": _font(10.0, bold=True),
                 "text": _font(9.0), "warn": _font(9.0), "mono": _font(8.0, mono=True)}
        used = 1
        for style, text in _cover_lines(report, rows, excluded, figure_reference,
                                        report_json_name, report_json_sha256, exported_utc,
                                        no_markers, cover_pages):
            if style == "gap":
                page.y += 6
                continue
            font = fonts[style]
            if page.y + page.text_height(text, font, page.right - page.left) > height - MARGIN_PT:
                if not dry:
                    writer.newPage()
                used += 1
                page = _Page(painter, writer, width, height, dry=dry)
                page.line("Blot transparency (continued)", _font(12.0, bold=True), gap=8)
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
            _draw_row_page(_Page(painter, writer, width, height), row, views, figure_reference)
    finally:
        painter.end()
    return pages
