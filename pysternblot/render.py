# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, version 3 of the License.

from __future__ import annotations

import numpy as np
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from PySide6.QtWidgets import QGraphicsPixmapItem, QGraphicsScene, QGraphicsTextItem
from PySide6.QtGui import QFont, QPainter, QPixmap, QPen, QColor
from PySide6.QtCore import QRectF, Qt

from .canvas import (
    CanvasWarning,
    PlacedImage,
    canvas_warnings,
    mm_to_pt,
    page_size_pt,
    pt_to_mm,
)
from .models import BlotChannel, Canvas, Crop, DisplaySettings, MarkerBand, Project, LegendRow, LegendZone
from .ui.crop_rect_item import CropRectItem
from . import overlay_display
from .physical_scale import blot_display_scale, native_crop_size, template_size_from_native

from .image_utils import (
    load_image_as_uint16,
    apply_levels_uint16,
    apply_levels_uint16_lut,
    rotate_uint16,
    uint16_to_qpixmap,
)


# Scene position of the image's top-left pixel in the Original Image view
# (build_provenance_scene). Image pixel (x, y) is at scene (x0 + x, y0 + y);
# code mapping scene clicks back to image pixels must use this constant.
PROVENANCE_IMAGE_ORIGIN: tuple[float, float] = (10.0, 10.0)

# Size of the legend export zone used when a blot has none stored.
DEFAULT_LEGEND_ZONE_SIZE: tuple[float, float] = (300.0, 200.0)


# ---------------------------------------------------------------------------
# Text at its true point size
# ---------------------------------------------------------------------------
#
# Every scene is drawn with 1 scene unit = 1 pt in the exported page, so a
# font of N pt must be N scene units tall. QFont(family, pt) does not give
# that: Qt converts points to pixels with the screen's logical DPI (72 on
# macOS, 96 on Windows, Linux and offscreen), so the same project printed
# 9 pt text on a Mac and 12 pt elsewhere. Qt also rounds every font to a
# whole pixel size (8.5 pt drew as 9). The helpers below set the pixel size
# directly (DPI-independent; for a whole size this is exactly what macOS
# drew before), and draw a fractional size at FRACTIONAL_TEXT_SCALE times
# its size on an item scaled back down, so 8.5 pt stays 8.5 pt (in the PDF:
# 850 Tf under a 0.01 scale, still live, embedded text).

FRACTIONAL_TEXT_SCALE = 100.0
QT_DOCUMENT_MARGIN = 4.0      # QTextDocument's default margin, in item units


def _is_whole(pt: float) -> bool:
    return abs(pt - round(pt)) < 1e-9


def scene_font(family: str, pt: float, *, bold: bool = False) -> tuple[QFont, float]:
    """(font, item scale) drawing `pt` points as `pt` scene units."""
    pt = max(float(pt), 0.01)
    font = QFont(family)
    if _is_whole(pt):
        font.setPixelSize(max(1, round(pt)))
        scale = 1.0
    else:
        font.setPixelSize(max(1, round(pt * FRACTIONAL_TEXT_SCALE)))
        scale = 1.0 / FRACTIONAL_TEXT_SCALE
    font.setBold(bold)
    return font, scale


def add_text(scene: QGraphicsScene, text: str, family: str, pt: float, *,
             bold: bool = False, doc_margin: Optional[float] = None,
             role: Optional[str] = None) -> QGraphicsTextItem:
    """A black text item at `pt` points. doc_margin: the document margin in
    scene units (None = Qt's default, as before). role tags the item
    (TEXT_ROLES) for the canvas checks."""
    font, scale = scene_font(family, pt, bold=bold)
    item = scene.addText(text, font)
    item.setDefaultTextColor(Qt.black)
    if scale != 1.0 or doc_margin is not None:
        margin = QT_DOCUMENT_MARGIN if doc_margin is None else float(doc_margin)
        item.document().setDocumentMargin(margin / scale)
    if scale != 1.0:
        item.setScale(scale)
    if role is not None:
        item.setData(ROLE_KEY, role)
    return item


def text_size(item: QGraphicsTextItem) -> tuple[float, float]:
    """(width, height) of a text item in scene units (its scale applied)."""
    br = item.boundingRect()
    k = item.scale()
    return br.width() * k, br.height() * k


def effective_pt(item: QGraphicsTextItem) -> float:
    """The size a text item prints at, in pt (= scene units)."""
    font = item.font()
    px = font.pixelSize() if font.pixelSize() > 0 else font.pointSizeF()
    return float(px) * item.scale()


# Item roles (QGraphicsItem.data(ROLE_KEY)) of what a figure draws; the
# canvas warnings read fonts and line widths back from the scene by role.
ROLE_KEY = 0
TEXT_ROLES = {"legend": "legend text", "kda_label": "kDa labels", "protein_label": "protein labels"}
LINE_ROLES = {"border": "image borders", "marker": "marker ticks",
              "marker_highlight": "highlighted marker ticks", "underline": "legend underlines"}


def _tag(item, role: str):
    item.setData(ROLE_KEY, role)
    return item


# ---------------------------------------------------------------------------
# Layout metrics: natural (image pixels, as before) and true size (pt)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class LayoutMetrics:
    """Every fixed distance and line width of the figure layout.

    NATURAL reproduces the layout as it was before canvases, in image
    pixels with cosmetic pens; TRUE_SIZE is the canvas layout, in pt with
    pens of a true width (canvas.py)."""
    true_size: bool
    margin: float                   # x0 = y0 of the content
    col_gap: float                  # image column -> right (protein) column
    legend_gap: float               # legend <-> first / last blot, upper <-> lower
    row_extra: float                # space below a legend row
    row_extra_underlined: float     # ... when its underline is below the text
    underline_above: float          # underline this far above the row's text
    underline_below: float          # ... or this far below its bottom
    underline_pad: float            # underline shortened by this at each end
    underline_width: float
    doc_margin: Optional[float]     # text document margin (None = Qt's default)
    tick_x0_from_left: Optional[float]  # marker tick start from the column's left (NATURAL)
    tick_len: float                 # ... else its length (TRUE_SIZE)
    tick_gap: float                 # marker tick end -> image
    label_gap: float                # kDa label -> tick
    marker_width: float
    marker_highlight_width: float
    border_per_unit: float          # border width per Style.border_width_px
    cosmetic_pens: bool


NATURAL = LayoutMetrics(
    true_size=False, margin=20.0, col_gap=10.0, legend_gap=10.0,
    row_extra=8.0, row_extra_underlined=14.0,
    underline_above=6.0, underline_below=4.0, underline_pad=20.0, underline_width=2.0,
    doc_margin=None, tick_x0_from_left=45.0, tick_len=7.0, tick_gap=8.0, label_gap=4.0,
    marker_width=5.0, marker_highlight_width=8.0, border_per_unit=1.0, cosmetic_pens=True,
)

# Canvas layout, in pt. Line widths respect the thinnest journal minimum in
# the presets (0.25-0.5 pt); gaps are small because Pyblication places the
# panel 1:1 and spaces panels itself.
TRUE_SIZE = LayoutMetrics(
    true_size=True, margin=1.0, col_gap=3.0, legend_gap=3.0,
    row_extra=2.0, row_extra_underlined=4.0,
    underline_above=1.5, underline_below=1.5, underline_pad=2.0, underline_width=0.5,
    doc_margin=0.0, tick_x0_from_left=None, tick_len=4.0, tick_gap=1.5, label_gap=1.5,
    marker_width=0.5, marker_highlight_width=1.0, border_per_unit=0.5, cosmetic_pens=False,
)
TRUE_SIZE_BLOT_GAP = 3.0


def _pen(width: float, cosmetic: bool) -> QPen:
    pen = QPen(Qt.black)
    pen.setWidthF(float(width))
    pen.setCosmetic(cosmetic)
    return pen


def default_legend_zone(image_w: float, image_h: float) -> LegendZone:
    """The legend export zone shown (and exported) for a blot with no stored
    zone: DEFAULT_LEGEND_ZONE_SIZE, centred on the displayed image. Pure: it
    never touches the model. The zone is stored, and logged, only when the
    user first moves, resizes or configures it."""
    w, h = DEFAULT_LEGEND_ZONE_SIZE
    return LegendZone(
        x=max(0.0, (float(image_w) - w) / 2.0),
        y=max(0.0, (float(image_h) - h) / 2.0),
        w=w,
        h=h,
    )


# LI-COR channel name -> excitation laser (nm), matching the Typhoon band keys.
_LICOR_CHANNEL_EXCITATION_NM = {"700": 685, "800": 785}


def _marker_channel_key(ch: BlotChannel) -> Optional[int]:
    """Returns the key a channel is matched on against MarkerBand.channels.

    Typhoon channels use their wavelength_nm (the excitation laser). The LI-COR
    Odyssey CLx excites its 700 and 800 channels with 685 nm and 785 nm lasers,
    so a channel_label of "700"/"800" maps onto the existing Typhoon band keys
    685/785. This is for marker visibility only: wavelength_nm is deliberately
    not set for LI-COR channels because it is not read from the file.

    Anything else (an unknown LI-COR channel such as "600", or no label)
    returns None, which shows the band on every row.
    """
    if ch.wavelength_nm is not None:
        return ch.wavelength_nm
    return _LICOR_CHANNEL_EXCITATION_NM.get(ch.channel_label or "")


def _band_visible_on_channel(band: MarkerBand, wavelength_nm: Optional[int]) -> bool:
    """Returns True if the band should be rendered on a channel with the given wavelength.
    Empty channels list means visible everywhere (ECL and all NIR channels)."""
    if not band.channels:
        return True
    if wavelength_nm is None:
        return True
    return wavelength_nm in band.channels


def _load_original_pixmap(workspace_root: Path, sha256: str) -> QPixmap:
    """
    Load assets/<sha256>/original.* as grayscale (16-bit or 8-bit source).
    """
    asset_dir = workspace_root / "assets" / sha256
    for p in asset_dir.glob("original.*"):
        try:
            arr = load_image_as_uint16(p)
            return uint16_to_qpixmap(arr)
        except Exception:
            continue
    return QPixmap()



class ProvenancePixmapCache:
    """Small LRU of Original Image view pixmaps (screen only).

    Keyed on (sha256, rotation_deg, levels_black, levels_white, levels_gamma,
    invert, flip_h, flip_v). Assets are content-addressed, so the sha covers
    the file contents. Exports never pass a cache.
    """

    def __init__(self, maxsize: int = 4):
        # Capped by entry count, not bytes: very large NIR scans could make 4
        # entries heavy; a byte cap would be the fix if memory becomes an issue.
        self.maxsize = int(maxsize)
        self._items: "OrderedDict[tuple, QPixmap]" = OrderedDict()

    def __len__(self) -> int:
        return len(self._items)

    def get(self, key: tuple) -> Optional[QPixmap]:
        pm = self._items.get(key)
        if pm is not None:
            self._items.move_to_end(key)
        return pm

    def put(self, key: tuple, pm: QPixmap) -> None:
        self._items[key] = pm
        self._items.move_to_end(key)
        while len(self._items) > self.maxsize:
            self._items.popitem(last=False)

    def clear(self) -> None:
        self._items.clear()


def _load_rotated_display_pixmap(
    workspace_root: Path,
    sha256: str,
    rotation_deg: float = 0.0,
    black: int = 0,
    white: int = 65535,
    gamma: float = 1.0,
    invert: bool = False,
    flip_horizontal: bool = False,
    flip_vertical: bool = False,
    pixmap_cache: Optional[ProvenancePixmapCache] = None,
) -> QPixmap:
    """
    Load original image, apply levels → rotate → flip in 16-bit.

    pixmap_cache (Original Image view only): reuse a pixmap built from the
    same asset and display settings, and build new ones with the
    lookup-table levels (identical values). Without it (every export), the
    code path is unchanged.
    """
    key = None
    if pixmap_cache is not None:
        key = (
            sha256, float(rotation_deg), int(black), int(white), float(gamma),
            bool(invert), bool(flip_horizontal), bool(flip_vertical),
        )
        cached = pixmap_cache.get(key)
        if cached is not None:
            return cached

    asset_dir = workspace_root / "assets" / sha256
    original_path = None
    for p in asset_dir.glob("original.*"):
        original_path = p
        break

    if original_path is None:
        return QPixmap()

    try:
        img = load_image_as_uint16(original_path)
        if pixmap_cache is None:
            img = apply_levels_uint16(img, black, white, gamma, invert)
        else:
            img = apply_levels_uint16_lut(img, black, white, gamma, invert)
        img = rotate_uint16(img, rotation_deg, expand=False)
        if flip_horizontal:
            img = np.fliplr(img)
        if flip_vertical:
            img = np.flipud(img)
        pm = uint16_to_qpixmap(np.ascontiguousarray(img))
    except Exception:
        return QPixmap()
    if key is not None and not pm.isNull():
        pixmap_cache.put(key, pm)
    return pm

def _load_preview_crop_pixmap(workspace_root: Path, sha256: str, blot_id: str) -> QPixmap:
    """
    Loads assets/<sha256>/preview_crop_<blot_id>.tif as true 16-bit grayscale.
    """
    p = workspace_root / "assets" / sha256 / f"preview_crop_{blot_id}.tif"
    return _load_pixmap_from_path(p)


def _load_pixmap_from_path(path: Path) -> QPixmap:
    if not path.exists():
        return QPixmap()
    try:
        arr = load_image_as_uint16(path)
        return uint16_to_qpixmap(arr)
    except Exception:
        return QPixmap()


def derive_lane_groups(
    cell_groups: list[int],
) -> tuple[dict[int, tuple[int, int]], set[int]]:
    """Given per-lane group ids (0 = ungrouped), return:
      spans  — {group_id: (start_lane, end_lane)} for valid groups
               (contiguous run of >=2 lanes sharing that id).
      errors — set of group_ids whose occurrences are non-contiguous.

    Rules:
      - id 0 is always ignored.
      - Contiguous run of exactly 1 lane: valid but not in spans, not in errors.
      - Contiguous run of >=2 lanes: in spans.
      - Non-contiguous occurrences: in errors, not in spans.
    """
    spans: dict[int, tuple[int, int]] = {}
    errors: set[int] = set()
    ids = {g for g in cell_groups if g != 0}
    for gid in ids:
        positions = [i for i, g in enumerate(cell_groups) if g == gid]
        contiguous = positions[-1] - positions[0] == len(positions) - 1
        if not contiguous:
            errors.add(gid)
        elif len(positions) >= 2:
            spans[gid] = (positions[0], positions[-1])
    return spans, errors


def _legend_row_pt(style, row: LegendRow) -> float:
    size = getattr(row, "font_size_pt", None)
    return float(size) if size is not None else float(style.font_size_pt)


def _measure_text_h(scene: QGraphicsScene, family: str, pt: float,
                    m: LayoutMetrics = NATURAL) -> float:
    tmp = add_text(scene, "Ag", family, pt, doc_margin=m.doc_margin)
    text_h = text_size(tmp)[1]
    scene.removeItem(tmp)
    return text_h


def _lane_geometry(lane_row: LegendRow, img_col_w: float):
    """(n_lanes, lane_w, spans, errors) of the lane-reference row."""
    n_lanes = max(1, len(lane_row.cells)) if lane_row.cells else 1
    lane_w = img_col_w / float(n_lanes)
    raw = list(getattr(lane_row, "cell_groups", []) or [])
    spans, errors = derive_lane_groups((raw + [0] * n_lanes)[:n_lanes])
    return n_lanes, lane_w, spans, errors


def _padded(ids, n: int) -> list[int]:
    return (list(ids or []) + [0] * n)[:n]


def _draw_legend_row_texts(
    scene: QGraphicsScene,
    row: LegendRow,
    family: str,
    pt: float,
    y: float,
    centers: list[float],
    left_col_x: float,
    ladder_w: float,
    right_col_x: float,
    m: LayoutMetrics = NATURAL,
) -> None:
    """Left label (centred in the ladder column), cell texts (centred on
    `centers`), right label (left-aligned in the protein column)."""

    def _text(text: str):
        return add_text(scene, text, family, pt, doc_margin=m.doc_margin, role="legend")

    def _centered(text: str, cx: float) -> None:
        t = _text(text)
        t.setPos(cx - text_size(t)[0] / 2.0, y)

    if row.left:
        t = _text(row.left)
        t.setPos(left_col_x + (ladder_w - text_size(t)[0]) / 2.0, y)

    for cx, txt in zip(centers, list(row.cells or [])):
        txt = (txt or "").strip()
        if txt:
            _centered(txt, cx)

    if row.right:
        t = _text(row.right)
        t.setPos(right_col_x, y)


def _underline_segments(extents, runs, pad: float) -> list[tuple[float, float]]:
    """One (x1, x2) per run (a, b) spanning extents[a][0]..extents[b][1],
    shortened by `pad` on each side; skipped if too short to draw."""
    segments = []
    for a, b in runs:
        x1 = extents[a][0] + pad
        x2 = extents[b][1] - pad
        if x2 > x1 + 1.0:
            segments.append((x1, x2))
    return segments


_UNDERLINE_GAP_PX = 40.0


def _draw_legend_row_core(
    scene: QGraphicsScene,
    style,
    row: LegendRow,
    y: float,
    left_col_x: float,
    ladder_w: float,
    img_col_x: float,
    img_col_w: float,
    right_col_x: float,
    lane_row: LegendRow | None = None,
    underline_above: bool = False,
    m: LayoutMetrics = NATURAL,
) -> float:
    """
    Draws a single legend row into `scene`. Returns next y.

    Used for lower rows (lane_row is row) and, through the same text and
    underline helpers, by _draw_upper_legend_block for upper rows; behaviour
    is unchanged from the original nested implementation.

    lane_row: the row that provides lane geometry (cell count, cell_groups).
      - Lower rows: pass lane_row=row (self-referential).
      - A single row grouped over another row's lanes: pass that row.

    underline_above: when True the underline sits above this row's text (y - 6),
      placing it between group-label rows above and per-lane labels below.
      When False (default / lower-rows path) it sits below (y + text_h + 4).

    Underlines fire only when lane_row is row (i.e. this IS the lane_ref row).
    """
    pt = _legend_row_pt(style, row)
    text_h = _measure_text_h(scene, style.font_family, pt, m)

    _lr = lane_row if lane_row is not None else row
    _n_lanes, lane_w, spans, _errors = _lane_geometry(_lr, img_col_w)

    cells = list(row.cells or [])
    n_cells = len(cells)
    cell_group_ids = _padded(getattr(row, "cell_groups", []), n_cells)

    # Lane-reference row: every cell sits at its own per-lane position so that
    # per-lane labels (e.g. "Control"/"PNGase F") do not collapse to the group
    # center and overprint.  Group ids on this row drive the underline only.
    # Non-lane-ref rows (group-label rows above): span-center when grouped.
    is_lane_ref_row = (row is _lr)
    own_step = img_col_w / float(n_cells) if n_cells > 0 else img_col_w
    centers: list[float] = []
    for i in range(n_cells):
        gid = cell_group_ids[i]
        if (not is_lane_ref_row) and gid != 0 and gid in spans:
            a, b = spans[gid]
            cx = img_col_x + (a + b + 1) / 2.0 * lane_w
        else:
            cx = img_col_x + (i + 0.5) * (lane_w if is_lane_ref_row else own_step)
        centers.append(cx)

    _draw_legend_row_texts(scene, row, style.font_family, pt, y, centers,
                           left_col_x, ladder_w, right_col_x, m)

    # ----- underlines: lane-reference row only -----
    underline_drawn = False
    if lane_row is row and spans:
        underline_y = (y - m.underline_above) if underline_above else (y + text_h + m.underline_below)
        lane_extents = [(img_col_x + i * lane_w, img_col_x + (i + 1) * lane_w) for i in range(_n_lanes)]
        for x1, x2 in _underline_segments(lane_extents, spans.values(), m.underline_pad):
            _add_underline(scene, x1, x2, underline_y, m)
            underline_drawn = True

    # When the underline is above our text it is already in the preceding gap,
    # so no extra trailing space is needed.  Only inflate spacing for the
    # original below-text case.
    extra = m.row_extra_underlined if (underline_drawn and not underline_above) else m.row_extra
    return y + text_h + extra


def _add_underline(scene: QGraphicsScene, x1: float, x2: float, y: float,
                   m: LayoutMetrics = NATURAL) -> None:
    pen = QPen(Qt.black, m.underline_width)
    pen.setCapStyle(Qt.FlatCap)
    _tag(scene.addLine(x1, y, x2, y, pen), "underline")


# ---------------------------------------------------------------------------
# Upper legend block: multi-level headers (#202)
# ---------------------------------------------------------------------------

@dataclass
class UpperRowLayout:
    centers: list[float]
    extents: list[tuple[float, float]]
    lane_underlines: list[tuple[float, float]] = field(default_factory=list)
    parent_underlines: list[tuple[float, float]] = field(default_factory=list)
    parent_errors: set[int] = field(default_factory=set)


@dataclass
class UpperLegendLayout:
    rows: list[UpperRowLayout]
    lane_w: float


def _contiguous_runs(ids: list[int]) -> tuple[dict[int, tuple[int, int]], set[int]]:
    """Like derive_lane_groups, but single-cell runs count too: {id: (a, b)}
    for every non-zero id whose cells are contiguous, plus the ids that are not."""
    runs: dict[int, tuple[int, int]] = {}
    errors: set[int] = set()
    for gid in {g for g in ids if g != 0}:
        positions = [i for i, g in enumerate(ids) if g == gid]
        if positions[-1] - positions[0] == len(positions) - 1:
            runs[gid] = (positions[0], positions[-1])
        else:
            errors.add(gid)
    return runs, errors


def compute_upper_legend_layout(
    upper_rows: list[LegendRow],
    lane_ref: LegendRow,
    img_col_x: float,
    img_col_w: float,
    pad: float = _UNDERLINE_GAP_PX / 2.0,
) -> UpperLegendLayout:
    """Horizontal layout of the upper legend rows (pure, no Qt).

    upper_rows is the chain top -> bottom. In upper-only mode the lane
    reference is upper_rows[-1] (part of the chain); in mixed mode it is
    lower_rows[0] (below the chain). Every cell gets an x-extent: a lane for
    lane-reference cells; otherwise, resolved bottom-up for id g in row k:
      1. row k+1 is a non-lane-ref row whose parent_groups has a contiguous
         run of g -> the union of those cells' extents;
      2. g is a lane group of the lane reference -> that lane span;
      3. otherwise the cell's even slot (own_step).
    With every parent_groups empty, step 1 never matches and the layout is
    exactly the two-level one.

    Underlines: lane-group underlines on the lane-reference row (unchanged),
    plus, for each non-lane-ref row with a row above, one underline per
    contiguous run of >= 2 cells sharing a parent id that the row above uses.
    """
    n_lanes, lane_w, spans, _lane_errors = _lane_geometry(lane_ref, img_col_w)
    lane_extents = [(img_col_x + i * lane_w, img_col_x + (i + 1) * lane_w) for i in range(n_lanes)]
    n_rows = len(upper_rows)
    rows: list[UpperRowLayout | None] = [None] * n_rows

    def is_lane_ref(k: int) -> bool:
        return upper_rows[k] is lane_ref

    def parent_runs(k: int):
        row = upper_rows[k]
        return _contiguous_runs(_padded(getattr(row, "parent_groups", []), len(row.cells or [])))

    for k in range(n_rows - 1, -1, -1):
        row = upper_rows[k]
        n_cells = len(row.cells or [])
        if is_lane_ref(k):
            centers = [img_col_x + (i + 0.5) * lane_w for i in range(n_cells)]
            extents = [(img_col_x + i * lane_w, img_col_x + (i + 1) * lane_w) for i in range(n_cells)]
            rows[k] = UpperRowLayout(
                centers, extents,
                lane_underlines=_underline_segments(lane_extents, spans.values(), pad) if spans else [],
            )
            continue

        below_runs: dict[int, tuple[int, int]] = {}
        if k + 1 < n_rows and not is_lane_ref(k + 1):
            below_runs, _ = parent_runs(k + 1)
        below = rows[k + 1] if k + 1 < n_rows else None

        ids = _padded(getattr(row, "cell_groups", []), n_cells)
        own_step = img_col_w / float(n_cells) if n_cells > 0 else img_col_w
        centers, extents = [], []
        for i in range(n_cells):
            gid = ids[i]
            if gid != 0 and gid in below_runs and below is not None:
                a, b = below_runs[gid]
                x0 = min(e[0] for e in below.extents[a:b + 1])
                x1 = max(e[1] for e in below.extents[a:b + 1])
                centers.append((x0 + x1) / 2.0)
                extents.append((x0, x1))
            elif gid != 0 and gid in spans:
                a, b = spans[gid]
                centers.append(img_col_x + (a + b + 1) / 2.0 * lane_w)
                extents.append((img_col_x + a * lane_w, img_col_x + (b + 1) * lane_w))
            else:
                centers.append(img_col_x + (i + 0.5) * own_step)
                extents.append((img_col_x + i * own_step, img_col_x + (i + 1) * own_step))
        rows[k] = UpperRowLayout(centers, extents)

    # Parent-level underlines and non-contiguous parent ids, now that every
    # row's extents are known.
    for k in range(1, n_rows):
        if is_lane_ref(k):
            continue
        runs, errors = parent_runs(k)
        rows[k].parent_errors = errors
        above = upper_rows[k - 1]
        used_above = {g for g in _padded(getattr(above, "cell_groups", []), len(above.cells or [])) if g != 0}
        multi = [run for gid, run in sorted(runs.items()) if run[1] > run[0] and gid in used_above]
        rows[k].parent_underlines = _underline_segments(rows[k].extents, multi, pad)

    return UpperLegendLayout(rows=rows, lane_w=lane_w)


def _draw_upper_legend_block(
    scene: QGraphicsScene,
    style,
    legend_upper: list[LegendRow],
    lane_ref: LegendRow,
    y: float,
    left_col_x: float,
    ladder_w: float,
    img_col_x: float,
    img_col_w: float,
    right_col_x: float,
    underline_above: bool,
    m: LayoutMetrics = NATURAL,
) -> float:
    """Draws the upper legend rows; the single path used by the Figure tab
    (build_panel_scene) and the Legend export zone (draw_legend_into_scene).
    Returns the y below the last row."""
    layout = compute_upper_legend_layout(legend_upper, lane_ref, img_col_x, img_col_w,
                                         pad=m.underline_pad)
    for row, row_layout in zip(legend_upper, layout.rows):
        pt = _legend_row_pt(style, row)
        text_h = _measure_text_h(scene, style.font_family, pt, m)
        _draw_legend_row_texts(scene, row, style.font_family, pt, y, row_layout.centers,
                               left_col_x, ladder_w, right_col_x, m)

        underline_drawn = False
        if row_layout.lane_underlines:
            underline_y = (y - m.underline_above) if underline_above else (y + text_h + m.underline_below)
            for x1, x2 in row_layout.lane_underlines:
                _add_underline(scene, x1, x2, underline_y, m)
            underline_drawn = True
        for x1, x2 in row_layout.parent_underlines:
            _add_underline(scene, x1, x2, y - m.underline_above, m)

        extra = m.row_extra_underlined if (underline_drawn and not underline_above) else m.row_extra
        y = y + text_h + extra
    return y


def draw_legend_into_scene(
    scene: QGraphicsScene,
    project: Project,
    x0: float,
    y0: float,
    img_col_x: float,
    img_col_w: float,
) -> float:
    """
    Draws project.panel.legend (upper_rows then lower_rows, stacked) into `scene`
    starting at y0, spanning img_col_w. Returns the y position just below the
    last row drawn (y0 unchanged if there is no legend).

    Reuses the same per-row renderer as the Figure tab (build_panel_scene) so
    an exported legend zone matches the figure legend styling exactly. Used by
    the "Export Zone + Legend" action to draw the legend above a cropped region
    of the original image.
    """
    s = project.panel.style
    legend = getattr(project.panel, "legend", None)
    if not legend:
        return y0

    ladder_w = float(s.ladder_col_width_px)
    left_col_x = x0
    col_gap = 10.0
    right_col_x = img_col_x + img_col_w + col_gap

    def _row(row, y, lane_row=None, underline_above=False):
        return _draw_legend_row_core(
            scene, s, row, y, left_col_x, ladder_w, img_col_x, img_col_w, right_col_x,
            lane_row=lane_row, underline_above=underline_above,
        )

    y = y0
    has_upper = bool(getattr(legend, "upper_rows", None))
    has_lower = bool(getattr(legend, "lower_rows", None))

    if has_upper:
        upper = legend.upper_rows
        _lane_ref = legend.lower_rows[0] if has_lower else upper[-1]
        y = _draw_upper_legend_block(
            scene, s, upper, _lane_ref, y, left_col_x, ladder_w, img_col_x, img_col_w, right_col_x,
            underline_above=(not has_lower and len(upper) > 1),
        )

    if has_lower:
        if has_upper:
            y += 10.0
        for row in legend.lower_rows:
            y = _row(row, y, lane_row=row)

    if has_upper or has_lower:
        y += 10.0  # gap before the image

    return y


@dataclass
class PanelRender:
    """The figure as build_panel laid it out.

    panel_rect: the canvas panel in scene units (pt), at (0, 0): what an
    export contains. page_rect: the canvas page around it (on screen only,
    never exported). Both None without a canvas (the figure then has no
    page: its exports are cut to its items).
    scale: s, the canvas scale of the blot images (None without a canvas).
    images: each placed image with its effective resolution (canvas only).
    warnings: the canvas warnings (canvas.py), [] without a canvas."""
    scene: QGraphicsScene
    canvas: Optional[Canvas] = None
    page_rect: Optional[QRectF] = None
    panel_rect: Optional[QRectF] = None
    scale: Optional[float] = None
    images: list[PlacedImage] = field(default_factory=list)
    warnings: list[CanvasWarning] = field(default_factory=list)

    @property
    def export_rect(self) -> QRectF:
        """What an export draws: the canvas panel, else the items' bounds."""
        if self.panel_rect is not None:
            return QRectF(self.panel_rect)
        return self.scene.itemsBoundingRect()

    @property
    def panel_height_mm(self) -> Optional[float]:
        """The panel's height as laid out (computed in fit mode)."""
        return pt_to_mm(self.panel_rect.height()) if self.panel_rect is not None else None


def build_panel_scene(project: Project, workspace_root: Path) -> QGraphicsScene:
    """The Final Result scene (build_panel(...).scene)."""
    return build_panel(project, workspace_root).scene


def _render_rows(project: Project) -> list[tuple]:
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


def _load_row_pixmap(workspace_root: Path, blot, ch) -> QPixmap:
    if ch is not None:
        # NIR channel: load from per-channel cache
        p = workspace_root / "assets" / ch.asset_sha256 / f"preview_crop_{blot.id}_ch{ch.channel_index}.tif"
        pm = _load_pixmap_from_path(p)
        if pm.isNull():
            pm = _load_original_pixmap(workspace_root, ch.asset_sha256)
    else:
        pm = _load_preview_crop_pixmap(workspace_root, blot.asset_sha256, blot.id)
        if pm.isNull():
            pm = _load_original_pixmap(workspace_root, blot.asset_sha256)
    return pm


def _figure_marker_bands(project: Project, blot, ch):
    """(assignment, label or None, highlighted) of every overlay-ladder band
    the figure draws on a row: show_in_final, show_only_highlighted and the
    per-channel wavelength filter applied. label is None when labels are off."""
    ladder = getattr(blot, "overlay_ladder", None)
    if ladder is None or not getattr(ladder, "bands", None):
        return
    marker_library = getattr(project, "marker_sets", []) or []
    marker_set = next((ms for ms in marker_library if ms.id == ladder.marker_set_id), None)
    show_labels = bool(getattr(ladder, "show_labels", True))

    for assignment in ladder.bands:
        if not bool(getattr(assignment, "show_in_final", True)):
            continue
        kda = float(assignment.kda)
        preset_band = None
        if marker_set is not None:
            preset_band = next(
                (b for b in marker_set.bands if abs(float(b.kda) - kda) < 0.001),
                None
            )
        # If marker_set is missing, do NOT silently hide everything.
        if bool(getattr(ladder, "show_only_highlighted", False)) and marker_set is not None:
            if preset_band is None or not bool(getattr(preset_band, "highlight", False)):
                continue
        # Per-channel filter: NIR rows only show bands whose channels list includes
        # this channel's wavelength (empty channels list = visible everywhere).
        if ch is not None and preset_band is not None:
            if not _band_visible_on_channel(preset_band, _marker_channel_key(ch)):
                continue
        is_highlighted = bool(getattr(preset_band, "highlight", False)) if preset_band else False
        label = None
        if show_labels:
            label = getattr(preset_band, "label", None) if preset_band else None
            if not label:
                label = f"{kda:g}"
            label = f"{label} kDa"
        yield assignment, label, is_highlighted


def _protein_label(blot, ch):
    """(text, pt or None) of a row's protein label (per channel for NIR)."""
    protein_label = ch.protein_label if ch is not None else getattr(blot, "protein_label", None)
    return getattr(protein_label, "text", ""), getattr(protein_label, "font_size_pt", None)


def _compose_panel(
    project: Project,
    render_rows: list[tuple],
    pixmaps: list[QPixmap],
    scales: list[float],
    m: LayoutMetrics,
    *,
    image_scale: float,
    x0: float,
    y0: float,
    ladder_w: float,
    blot_gap: float,
    col_gap: float,
) -> tuple[QGraphicsScene, float]:
    """Draw the figure: (optional) legend + stacked crops + markers + protein
    labels. Returns (scene, y of the layout's bottom edge).

    Alignment rules:
      - left legend text centered in ladder column
      - legend cells centered on lane centers across the image column
      - right legend text left-aligned in protein column
      - positions use QGraphicsTextItem.boundingRect() (more accurate than QFontMetrics)

    Each row's crop is drawn at scales[i] * image_scale: scales are the
    physical-scale display factors (physical_scale), image_scale is 1 without
    a canvas and the canvas factor s with one."""
    scene = QGraphicsScene()
    s = project.panel.style
    family = s.font_family

    row_k = [k * image_scale for k in scales]
    max_w = max((pm.width() * k for pm, k in zip(pixmaps, row_k) if not pm.isNull()), default=0)

    left_col_x = x0
    img_col_x = x0 + ladder_w
    img_col_w = float(max_w)
    right_col_x = img_col_x + img_col_w + col_gap

    def _draw_legend_row(row: LegendRow, y: float, lane_row: LegendRow | None = None,
                         underline_above: bool = False) -> float:
        return _draw_legend_row_core(
            scene, s, row, y, left_col_x, ladder_w, img_col_x, img_col_w, right_col_x,
            lane_row=lane_row, underline_above=underline_above, m=m,
        )

    y = y0

    # ---- upper legend ----
    legend = getattr(project.panel, "legend", None)
    if legend and getattr(legend, "upper_rows", None):
        upper = legend.upper_rows
        has_lower = bool(getattr(legend, "lower_rows", None))
        # Mixed: upper rows reference the first lower row for lane geometry.
        # Upper-only (common case): the last upper row is the per-lane
        # reference; its underline draws above its text only when there are
        # group-label rows above it. Same helper as the legend export zone.
        _lane_ref = legend.lower_rows[0] if has_lower else upper[-1]
        y = _draw_upper_legend_block(
            scene, s, upper, _lane_ref, y, left_col_x, ladder_w, img_col_x, img_col_w, right_col_x,
            underline_above=(not has_lower and len(upper) > 1), m=m,
        )
        y += m.legend_gap  # gap before first blot

    border_pen = _pen(float(getattr(s, "border_width_px", 1)) * m.border_per_unit, m.cosmetic_pens)
    marker_pen = _pen(m.marker_width, m.cosmetic_pens)
    marker_highlight_pen = _pen(m.marker_highlight_width, m.cosmetic_pens)
    tick_x1 = img_col_x - m.tick_gap
    tick_x0 = (left_col_x + m.tick_x0_from_left if m.tick_x0_from_left is not None
               else tick_x1 - m.tick_len)

    # ---- render rows ----
    for (blot, ch), pm, display_scale in zip(render_rows, pixmaps, row_k):
        if pm.isNull():
            t = add_text(scene, f"Could not load image for blot: {blot.id}", family,
                         s.font_size_pt, doc_margin=m.doc_margin)
            t.setPos(x0, y)
            y += text_size(t)[1] + 8.0
            continue

        img_item = scene.addPixmap(pm)
        img_item.setPos(img_col_x, y)
        if display_scale != 1.0:
            img_item.setTransformationMode(Qt.SmoothTransformation)
            img_item.setScale(display_scale)
        disp_w = pm.width() * display_scale
        disp_h = pm.height() * display_scale

        if getattr(s, "border_enabled", True):
            _tag(scene.addRect(img_col_x, y, disp_w, disp_h, border_pen), "border")

        # --- MW marker annotations — per-band filter controls which rows each band appears on ---
        _row_crop = blot.get_channel_crop(ch.channel_index) if ch is not None else blot.crop
        crop_y = float(getattr(_row_crop, "y", 0.0))
        for assignment, label, is_highlighted in _figure_marker_bands(project, blot, ch):
            # y_px and crop_y are native pixels of this blot; the crop is
            # drawn at display_scale, so a native offset maps to
            # offset * display_scale.
            # Do not skip: show MW marker position relative to crop,
            # even if it falls slightly outside the cropped image.
            yy = y + (float(assignment.y_px) - crop_y) * display_scale
            pen = marker_highlight_pen if is_highlighted else marker_pen
            _tag(scene.addLine(tick_x0, yy, tick_x1, yy, pen),
                 "marker_highlight" if is_highlighted else "marker")
            if label is not None:
                text_item = add_text(scene, label, family, s.kda_label_font_size_pt,
                                     doc_margin=m.doc_margin, role="kda_label")
                w, h = text_size(text_item)
                text_item.setPos(tick_x0 - m.label_gap - w, yy - h / 2.0)

        # Protein label on the right (vertically centered) — per-channel for NIR
        label, protein_pt = _protein_label(blot, ch)
        if label:
            t = add_text(scene, label, family,
                         s.font_size_pt if protein_pt is None else protein_pt,
                         doc_margin=m.doc_margin, role="protein_label")
            t.setPos(right_col_x, y + disp_h / 2.0 - text_size(t)[1] / 2.0)

        y += disp_h + blot_gap

    # ---- lower legend ----
    if legend and getattr(legend, "lower_rows", None):
        y += m.legend_gap
        for row in legend.lower_rows:
            y = _draw_legend_row(row, y, lane_row=row)
        bottom = y - m.row_extra
    else:
        bottom = y - blot_gap
    return scene, bottom


def _message_panel(project: Project, text: str, at: tuple[float, float] | None = None) -> PanelRender:
    s = project.panel.style
    canvas = project.panel.canvas
    scene = QGraphicsScene()
    item = add_text(scene, text, s.font_family, s.font_size_pt,
                    doc_margin=None if canvas is None else TRUE_SIZE.doc_margin)
    item.setDefaultTextColor(QColor())   # as scene.addText drew it before
    if at is not None:
        item.setPos(*at)
    page = panel = None
    if canvas is not None:
        w, h = page_size_pt(canvas)
        page = QRectF(0.0, 0.0, w, h)
        panel_h = (mm_to_pt(canvas.panel_height_mm) if canvas.panel_height_mm is not None
                   else item.sceneBoundingRect().bottom() + TRUE_SIZE.margin)
        panel = QRectF(0.0, 0.0, mm_to_pt(canvas.panel_width_mm), panel_h)
    return PanelRender(scene=scene, canvas=canvas, page_rect=page, panel_rect=panel)


def build_panel(project: Project, workspace_root: Path) -> PanelRender:
    """Lay out the Final Result figure.

    Without a canvas: in image pixels, exactly as before canvases existed
    (fonts aside: see add_text). With project.panel.canvas: in pt on a page
    of exactly the canvas size (canvas.py), every image scaled by one
    factor s so the layout fits the page, aligned top-left."""
    s = project.panel.style
    if not project.panel.blots:
        return _message_panel(project, "No blots in this project.")

    render_rows = _render_rows(project)
    # ---- preload pixmaps (and compute max image width for consistent column layout) ----
    pixmaps = [_load_row_pixmap(workspace_root, blot, ch) for blot, ch in render_rows]
    if not render_rows:
        return _message_panel(project, "No blots in this project.")

    # Display scale per row (physical_scale): crops are cut in native pixels
    # (template x f) and drawn at 1 / f, so every blot shows the same physical
    # size. 1.0 whenever all images share one pixel size (no transform is set).
    scales = [blot_display_scale(project, blot) for blot, _ch in render_rows]
    natural_w = max((pm.width() * k for pm, k in zip(pixmaps, scales) if not pm.isNull()), default=0)
    natural_h = max((pm.height() * k for pm, k in zip(pixmaps, scales) if not pm.isNull()), default=0)
    if natural_w <= 0 or natural_h <= 0:
        return _message_panel(project, "Could not load blot previews.",
                              at=(NATURAL.margin, NATURAL.margin) if project.panel.canvas is None
                              else (TRUE_SIZE.margin, TRUE_SIZE.margin))

    canvas = project.panel.canvas
    if canvas is None:
        scene, _bottom = _compose_panel(
            project, render_rows, pixmaps, scales, NATURAL,
            image_scale=1.0, x0=NATURAL.margin, y0=NATURAL.margin,
            ladder_w=float(s.ladder_col_width_px),
            blot_gap=float(s.gap_between_blots_px), col_gap=NATURAL.col_gap,
        )
        return PanelRender(scene=scene)
    return _build_on_canvas(project, canvas, render_rows, pixmaps, scales)


# Smallest canvas image scale: used when the fixed-size content alone does
# not fit the page (content_overflow), so the images never vanish.
MIN_CANVAS_SCALE = 0.01
_FIT_PASSES = 4


def _text_width(family: str, pt: float, text: str, m: LayoutMetrics) -> float:
    scene = QGraphicsScene()
    return text_size(add_text(scene, text, family, pt, doc_margin=m.doc_margin))[0]


def _canvas_columns(project: Project, render_rows: list[tuple], m: LayoutMetrics) -> tuple[float, float]:
    """(left, right) label column widths in pt, from their content: the left
    column holds the kDa labels and marker ticks, and the legend's left
    labels; the right one the protein labels and the legend's right labels."""
    s = project.panel.style
    family = s.font_family
    left = 0.0
    right = 0.0
    for blot, ch in render_rows:
        bands = list(_figure_marker_bands(project, blot, ch))
        if bands:
            labels = [label for _a, label, _h in bands if label is not None]
            widest = max((_text_width(family, s.kda_label_font_size_pt, lb, m) for lb in labels),
                         default=0.0)
            need = m.tick_len + m.tick_gap + ((widest + m.label_gap) if labels else 0.0)
            left = max(left, need)
        text, pt = _protein_label(blot, ch)
        if text:
            right = max(right, _text_width(family, s.font_size_pt if pt is None else pt, text, m))
    legend = getattr(project.panel, "legend", None)
    for row in list(getattr(legend, "upper_rows", []) or []) + list(getattr(legend, "lower_rows", []) or []):
        pt = _legend_row_pt(s, row)
        if row.left:
            left = max(left, _text_width(family, pt, row.left, m))
        if row.right:
            right = max(right, _text_width(family, pt, row.right, m))
    return left, right


def _scene_fonts_and_lines(scene: QGraphicsScene) -> tuple[list[tuple[str, float]], list[tuple[str, float]]]:
    fonts, lines = [], []
    for item in scene.items():
        role = item.data(ROLE_KEY)
        if role in TEXT_ROLES and isinstance(item, QGraphicsTextItem):
            fonts.append((TEXT_ROLES[role], round(effective_pt(item), 3)))
        elif role in LINE_ROLES:
            lines.append((LINE_ROLES[role], round(item.pen().widthF(), 3)))
    return fonts, lines


def _build_on_canvas(project: Project, canvas: Canvas, render_rows, pixmaps, scales) -> PanelRender:
    """The canvas layout, inside the panel box (panel at the page's
    top-left, (0, 0)). Fixed pt parts (label columns sized from their text,
    gaps, legend rows) plus the images at k_i * s, with

        fit to content:  s = (W - fixed width) / natural image column width,
                         and the panel's height is the layout's;
        fixed height:    s = min((W - fixed width) / natural column width,
                                 (H - fixed height) / sum of natural row heights),

    where W x H is the panel and the natural sizes are those drawn without a
    canvas (native pixels x display scale), so the crops keep their relative
    scales. Labels can overhang their row (a kDa label at a crop's edge, a
    protein label taller than its row): up to _FIT_PASSES passes then move
    the origin and reduce s until everything is inside the panel. Content
    aligned top-left; spare space (fixed height) is left white. The page is
    only a reference: it does not limit the layout."""
    m = TRUE_SIZE
    page_w, page_h = page_size_pt(canvas)
    page = QRectF(0.0, 0.0, page_w, page_h)
    panel_w = mm_to_pt(canvas.panel_width_mm)
    fixed_height = canvas.panel_height_mm is not None
    panel_h = mm_to_pt(canvas.panel_height_mm) if fixed_height else None

    left_w, right_w = _canvas_columns(project, render_rows, m)
    col_gap = m.col_gap if right_w > 0 else 0.0
    ladder_w = left_w

    valid = [(pm, k) for pm, k in zip(pixmaps, scales) if not pm.isNull()]
    natural_w = max(pm.width() * k for pm, k in valid)
    natural_h = sum(pm.height() * k for pm, k in valid)

    def compose(scale: float, ox: float, oy: float):
        return _compose_panel(
            project, render_rows, pixmaps, scales, m,
            image_scale=scale, x0=ox, y0=oy, ladder_w=ladder_w,
            blot_gap=TRUE_SIZE_BLOT_GAP, col_gap=col_gap,
        )

    ox = oy = m.margin
    fixed_w = ladder_w + col_gap + right_w
    candidates = [(panel_w - 2 * m.margin - fixed_w) / natural_w]
    if fixed_height:
        # Fixed height: the layout height at s = 1 minus the images' (rows
        # are linear in s: legend rows and gaps do not depend on it).
        _scene1, bottom1 = compose(1.0, ox, oy)
        fixed_h = (bottom1 - oy) - natural_h
        candidates.append((panel_h - 2 * m.margin - fixed_h) / natural_h)
    overflow = any(c <= 0 for c in candidates)
    scale = max(min(candidates), MIN_CANVAS_SCALE)

    eps = 1e-3
    for _ in range(_FIT_PASSES):
        scene, _bottom = compose(scale, ox, oy)
        bbox = scene.itemsBoundingRect()
        over_l = max(0.0, -bbox.left())
        over_t = max(0.0, -bbox.top())
        over_r = max(0.0, bbox.right() - panel_w)
        over_b = max(0.0, bbox.bottom() - panel_h) if fixed_height else 0.0
        if max(over_l, over_t, over_r, over_b) <= eps:
            break
        ox += over_l
        oy += over_t
        new_scale = scale
        if over_l + over_r > eps:
            new_scale = min(new_scale, scale - (over_l + over_r) / natural_w)
        if over_t + over_b > eps and fixed_height:
            new_scale = min(new_scale, scale - (over_t + over_b) / natural_h)
        if new_scale < MIN_CANVAS_SCALE:
            new_scale = MIN_CANVAS_SCALE
            overflow = True
        scale = new_scale
    else:
        scene, _bottom = compose(scale, ox, oy)

    bbox = scene.itemsBoundingRect()
    if not fixed_height:
        panel_h = max(bbox.bottom(), 0.0) + m.margin    # fit to content
    panel = QRectF(0.0, 0.0, panel_w, panel_h)
    if not panel.adjusted(-eps, -eps, eps, eps).contains(bbox):
        overflow = True
    overflow_mm = None
    if overflow:
        need = bbox.united(panel)
        overflow_mm = (pt_to_mm(need.width()), pt_to_mm(need.height()))

    images = [
        PlacedImage(blot.id, ch.channel_index if ch is not None else None,
                    pm.width(), pm.height(), k * scale)
        for (blot, ch), pm, k in zip(render_rows, pixmaps, scales) if not pm.isNull()
    ]
    fonts, lines = _scene_fonts_and_lines(scene)
    warnings = canvas_warnings(canvas, panel_height_mm=pt_to_mm(panel_h), images=images,
                               fonts=fonts, lines=lines, overflow_mm=overflow_mm)
    return PanelRender(scene=scene, canvas=canvas, page_rect=page, panel_rect=panel,
                       scale=scale, images=images, warnings=warnings)


class MultiplyPixmapItem(QGraphicsPixmapItem):
    """A pixmap drawn with QPainter.CompositionMode_Multiply (the membrane
    overlay in the Original Image view and the annotated context TIFF)."""

    def paint(self, painter, option, widget=None):
        mode = painter.compositionMode()
        painter.setCompositionMode(QPainter.CompositionMode_Multiply)
        try:
            super().paint(painter, option, widget)
        finally:
            painter.setCompositionMode(mode)


def build_provenance_scene(
    project: Project,
    workspace_root: Path,
    blot_id: str | None = None,
    on_crop_commit=None,
    on_crop_resize_commit=None,
    show_grid: bool = False,
    nir_channel_index: int = 0,
    show_legend_zone: bool = False,
    on_legend_zone_commit=None,
    pixmap_cache: Optional[ProvenancePixmapCache] = None,
    on_crop_press=None,
    on_legend_zone_press=None,
    display_override: DisplaySettings | None = None,
) -> QGraphicsScene:
    """
    Provenance view = full original blot + optional membrane overlay + interactive crop rectangle.
    Uses blot_id if provided; falls back to the first blot in the project.

    For NIR blots, nir_channel_index selects which channel's image and display settings to show.
    Default 0 means existing ECL callers are unaffected.

    When show_legend_zone is True, a second CropRectItem (visually distinct — blue
    dashed pen) is added for blot.legend_zone, an optional per-blot export zone used
    by "Export Zone + Legend". A default LegendZone centered on the image is created
    if blot.legend_zone is None. on_legend_zone_commit(blot) fires after a move or
    resize commit, mirroring on_crop_commit but without touching crop state.

    pixmap_cache: only the on-screen view passes one (see
    _load_rotated_display_pixmap); exports call without it.

    on_crop_press(blot) / on_legend_zone_press(blot) fire on mouse press on
    the crop / legend zone rectangle, before it moves, so the caller can
    record the value before the interaction (the log's old_value).

    display_override, if given, replaces the image's display (the blot's,
    or the selected NIR channel's): levels, gamma, invert, rotation and
    flips. The membrane overlay keeps its own settings (blot.display). The
    project is never changed and nothing is logged (the blot transparency
    export's "as acquired" view). None: as before.
    """
    scene = QGraphicsScene()
    s = project.panel.style

    def _message(text: str) -> QGraphicsScene:
        item = add_text(scene, text, s.font_family, s.font_size_pt)
        item.setDefaultTextColor(QColor())   # palette colour, as before
        return scene

    if not project.panel.blots:
        return _message("No blots in this project.")

    blot = None
    if blot_id:
        for b in project.panel.blots:
            if b.id == blot_id:
                blot = b
                break
    if blot is None:
        blot = project.panel.blots[0]

    # For NIR blots, the selected channel (Blot.resolve_channel: by
    # channel_index, lowest index if none matches) gives the image, display
    # settings and crop; every use below goes through active_index.
    _active_ch = blot.resolve_channel(nir_channel_index)
    if _active_ch is not None:
        sha256, display = _active_ch.asset_sha256, _active_ch.display
        active_index = _active_ch.channel_index
    else:
        sha256, display = blot.asset_sha256, blot.display
        active_index = nir_channel_index
    if display_override is not None:
        display = display_override

    rotation_deg = float(getattr(display, "rotation_deg", 0.0) or 0.0)
    black = int(getattr(display, "levels_black", 0))
    white = int(getattr(display, "levels_white", 65535))
    gamma = float(getattr(display, "levels_gamma", 1.0))
    invert = bool(getattr(display, "invert", False))
    flip_h = bool(getattr(display, "flip_horizontal", False))
    flip_v = bool(getattr(display, "flip_vertical", False))

    pm = _load_rotated_display_pixmap(
        workspace_root,
        sha256,
        rotation_deg,
        black=black,
        white=white,
        gamma=gamma,
        invert=invert,
        flip_horizontal=flip_h,
        flip_vertical=flip_v,
        pixmap_cache=pixmap_cache,
    )
    if pm.isNull():
        return _message(
            "Could not load blot image from workspace assets.\n"
            "The stored source image may be missing or unreadable; "
            "check the integrity report."
        )

    # Full blot image
    x0, y0 = PROVENANCE_IMAGE_ORIGIN
    img_item = scene.addPixmap(pm)
    img_item.setPos(x0, y0)

    # Optional membrane overlay (same size/alignment expected)
    overlay_sha = getattr(blot, "overlay_asset_sha256", None)
    overlay_visible = getattr(getattr(blot, "display", None), "overlay_visible", True)
    overlay_alpha = float(getattr(getattr(blot, "display", None), "overlay_alpha", 1.0))

    if overlay_sha and overlay_visible:
        # The overlay's own levels, gamma and invert (blot.display.overlay_*;
        # automatic until stored), never the image's: it is another image
        # with another intensity range. The cache key holds them, so changing
        # one image's levels never rebuilds the other's pixmap.
        ov_black, ov_white, ov_gamma, ov_invert = overlay_display.display_values(
            project, blot, workspace_root, active_index)
        ov = _load_rotated_display_pixmap(
            workspace_root,
            overlay_sha,
            rotation_deg,
            black=ov_black,
            white=ov_white,
            gamma=ov_gamma,
            invert=ov_invert,
            # Same rotation and flips as the blot image, so the overlay stays aligned.
            flip_horizontal=flip_h,
            flip_vertical=flip_v,
            pixmap_cache=pixmap_cache,
        )
        if not ov.isNull():
            # Multiplied over the image, as imager software composites the
            # marker image: white membrane leaves the image as it is, dark
            # markers darken it. overlay_alpha is the layer's opacity.
            ov_item = MultiplyPixmapItem(ov)
            scene.addItem(ov_item)
            ov_item.setOpacity(overlay_alpha)
            ov_item.setPos(x0, y0)

    # Optional grid overlay
    if show_grid:
        grid_step = 50.0
        grid_pen = QPen(Qt.lightGray, 1, Qt.SolidLine)
        grid_pen.setCosmetic(True)

        gx = x0
        while gx <= x0 + pm.width():
            scene.addLine(gx, y0, gx, y0 + pm.height(), grid_pen)
            gx += grid_step

        gy = y0
        while gy <= y0 + pm.height():
            scene.addLine(x0, gy, x0 + pm.width(), gy, grid_pen)
            gy += grid_step
            
    # Crop box overlay (crop coords are in image pixel space). The shared
    # template is in reference pixels; this image shows it at its own native
    # size (template x f, see physical_scale), i.e. the region actually cut.
    c = blot.get_channel_crop(active_index)
    ct = project.panel.crop_template
    native_w, native_h = native_crop_size(project, blot)

    def _clamped_image_rect(scene_rect: QRectF) -> tuple[float, float, float, float]:
        # Convert scene coords -> image pixel coords
        x = float(scene_rect.x() - x0)
        y = float(scene_rect.y() - y0)
        w = float(scene_rect.width())
        h = float(scene_rect.height())

        if w < 1: w = 1
        if h < 1: h = 1
        if x < 0: x = 0
        if y < 0: y = 0
        if x + w > pm.width():  x = max(0.0, float(pm.width()) - w)
        if y + h > pm.height(): y = max(0.0, float(pm.height()) - h)
        return x, y, w, h

    def _apply_position(scene_rect: QRectF) -> tuple[float, float]:
        # Per-channel crop position: each NIR channel stores its own x/y.
        # ECL blots always update blot.crop directly. Never touches the
        # template: a move must not rewrite crop_template (with f != 1 the
        # native -> template round trip would drift).
        x, y, w, h = _clamped_image_rect(scene_rect)
        _cur = blot.get_channel_crop(active_index)
        blot.set_channel_crop(
            active_index,
            Crop(x=x, y=y, w=_cur.w, h=_cur.h, mode=_cur.mode),
        )
        return w, h

    def _on_move_commit(scene_rect: QRectF) -> None:
        _apply_position(scene_rect)
        if callable(on_crop_commit):
            on_crop_commit(blot)

    def _on_resize_commit(scene_rect: QRectF) -> None:
        w, h = _apply_position(scene_rect)
        # w/h (native pixels of this image) go to the shared template, in
        # reference pixels, so all blots resize together to the same
        # physical size.
        ct.w, ct.h = template_size_from_native(project, blot, w, h)
        if callable(on_crop_resize_commit):
            on_crop_resize_commit()

    crop_rect = QRectF(
        x0 + float(c.x),
        y0 + float(c.y),
        native_w,
        native_h,
    )

    rect_item = CropRectItem(
        crop_rect,
        on_change=_apply_position,
        on_move_commit=_on_move_commit,
        on_resize_commit=_on_resize_commit,
        on_press=(lambda: on_crop_press(blot)) if callable(on_crop_press) else None,
    )
    scene.addItem(rect_item)

    # --- Optional legend export zone (second, visually distinct rect) ---
    if show_legend_zone:
        # Rendering never changes the model: with no stored zone, the default
        # is only displayed. It is stored when the user first moves or resizes
        # it (below), and logged then (MainWindow._on_legend_zone_commit).
        shown_zone = (blot.legend_zone if blot.legend_zone is not None
                      else default_legend_zone(pm.width(), pm.height()))

        def _apply_legend_zone_from_scene_rect(scene_rect: QRectF) -> None:
            # Convert scene coords -> image pixel coords (same pattern as the crop rect)
            x = float(scene_rect.x() - x0)
            y = float(scene_rect.y() - y0)
            w = float(scene_rect.width())
            h = float(scene_rect.height())

            if w < 1: w = 1
            if h < 1: h = 1
            if x < 0: x = 0
            if y < 0: y = 0
            if x + w > pm.width():  x = max(0.0, float(pm.width()) - w)
            if y + h > pm.height(): y = max(0.0, float(pm.height()) - h)

            if blot.legend_zone is None:
                if (x, y, w, h) == (shown_zone.x, shown_zone.y, shown_zone.w, shown_zone.h):
                    return          # not moved: the default stays implicit
                blot.legend_zone = shown_zone.model_copy()   # first move / resize
            blot.legend_zone.x = x
            blot.legend_zone.y = y
            blot.legend_zone.w = w
            blot.legend_zone.h = h

        def _on_legend_zone_move_commit(scene_rect: QRectF) -> None:
            _apply_legend_zone_from_scene_rect(scene_rect)
            if callable(on_legend_zone_commit):
                on_legend_zone_commit(blot)

        def _on_legend_zone_resize_commit(scene_rect: QRectF) -> None:
            _apply_legend_zone_from_scene_rect(scene_rect)
            if callable(on_legend_zone_commit):
                on_legend_zone_commit(blot)

        lz = shown_zone
        legend_zone_rect = QRectF(
            x0 + float(lz.x),
            y0 + float(lz.y),
            float(lz.w),
            float(lz.h),
        )

        legend_item = CropRectItem(
            legend_zone_rect,
            on_change=_apply_legend_zone_from_scene_rect,
            on_move_commit=_on_legend_zone_move_commit,
            on_resize_commit=_on_legend_zone_resize_commit,
            on_press=(lambda: on_legend_zone_press(blot)) if callable(on_legend_zone_press) else None,
        )
        legend_item.setPen(QPen(QColor("#1e88e5"), 2, Qt.DashLine))  # blue vs black crop
        scene.addItem(legend_item)

    # --- Overlay ladder annotations ---
    ladder = getattr(blot, "overlay_ladder", None)

    if ladder is not None and getattr(ladder, "bands", None):
        marker_library = getattr(project, "marker_sets", []) or []

        marker_set = next(
            (ms for ms in marker_library if ms.id == ladder.marker_set_id),
            None
        )

        # Determine active channel wavelength for NIR per-channel filtering.
        _active_wavelength: Optional[int] = None
        if _active_ch is not None:
            _active_wavelength = _marker_channel_key(_active_ch)

        tick_pen = QPen(Qt.black)
        tick_pen.setWidth(5)
        tick_pen.setCosmetic(True)

        highlight_pen = QPen(Qt.black)
        highlight_pen.setWidth(8)
        highlight_pen.setCosmetic(True)


        TICK_LENGTH = 50.0
        TICK_GAP    = 15.0
        LABEL_GAP   =  4.0

        img_right = x0 + float(pm.width())

        if getattr(ladder, "side", "left") == "right":
            tick_x0 = img_right + TICK_GAP
            tick_x1 = img_right + TICK_GAP + TICK_LENGTH
        else:
            tick_x1 = x0 - TICK_GAP
            tick_x0 = x0 - TICK_GAP - TICK_LENGTH

        for assignment in ladder.bands:
            y = y0 + float(assignment.y_px)
            kda = float(assignment.kda)

            preset_band = None
            if marker_set is not None:
                preset_band = next(
                    (b for b in marker_set.bands if abs(float(b.kda) - kda) < 0.001),
                    None
                )

            if bool(getattr(ladder, "show_only_highlighted", False)):
                if preset_band is None or not bool(getattr(preset_band, "highlight", False)):
                    continue

            # Per-channel filter: for NIR blots only show bands matching the active channel.
            if blot.is_nir() and preset_band is not None:
                if not _band_visible_on_channel(preset_band, _active_wavelength):
                    continue

            is_highlighted = bool(getattr(preset_band, "highlight", False)) if preset_band else False
            pen = highlight_pen if is_highlighted else tick_pen

            scene.addLine(tick_x0, y, tick_x1, y, pen)

            if bool(getattr(ladder, "show_labels", True)):
                label = getattr(preset_band, "label", None) if preset_band else None
                if not label:
                    label = f"{kda:g}"
                label = f"{label} kDa"

                text_item = add_text(scene, label, s.font_family, s.kda_label_font_size_pt, bold=True)
                label_w, label_h = text_size(text_item)

                if getattr(ladder, "side", "left") == "right":
                    text_item.setPos(tick_x1 + LABEL_GAP, y - label_h / 2.0)
                else:
                    text_item.setPos(tick_x0 - label_w - LABEL_GAP, y - label_h / 2.0)

    return scene