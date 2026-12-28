# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, version 3 of the License.

from __future__ import annotations

import math
import os
import re
import shutil
import sys
from dataclasses import dataclass
from datetime import UTC, datetime

from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QMessageBox, QGraphicsScene
from PySide6.QtGui import QPainter, QImage, QImageWriter, QPdfWriter, QPageSize, QPen
from PySide6.QtCore import Qt, QMarginsF, QRectF, QRect, QSize, QSizeF
from PySide6.QtSvg import QSvgGenerator

from pathlib import Path

from .. import __version__
from ..canvas import MM_PER_INCH, PT_PER_INCH, page_record, panel_record, raster_dpi
from ..migrations import unrecognized_canvas
from ..eps_engine import EpsPaintDevice, EpsUnsupportedError
from ..image_utils import get_bit_depth
from ..render import (
    PanelRender,
    add_text,
    build_panel,
    build_provenance_scene,
    default_legend_zone,
    draw_legend_into_scene,
    _load_rotated_display_pixmap,
    _render_rows,
    _band_visible_on_channel,
    _figure_marker_bands,
    _marker_channel_key,
    text_size,
)
from ..integrity import (
    build_integrity_report,
    build_detailed_integrity_report,
    write_integrity_json,
    write_integrity_html,
)
from ..models import CropTemplate
from ..physical_scale import native_crop_size
from ..storage import sha256_file
from ..journal_instructions import (
    NOT_TIFF_TEXT,
    SOURCE_DATA_README,
    OnPages,
    ReadmeRow,
    WrittenFile,
    instructions_filename,
    instructions_text,
    is_tiff,
    panel_file_stems,
    readme_text,
    safe_file_name,
    size_note,
)
from ..journal_source_data import load_catalog
from ..labbook import DuplicateKeyError, attachments_for, effective_gel_link
from ..loading_order import FIGURE_LEGEND, on_pages_value, row_line
from ..transparency import (
    capture_line,
    figure_reference_base,
    figure_rows,
    legend_has_rows,
    row_footer,
    row_header,
    row_page_stems,
    write_blot_transparency_pdf,
    write_row_pages,
)
from .transparency_dialog import BlotTransparencyDialog


# Final-figure PDF, EPS and SVG share one size, 1 scene unit = 1 pt
# (QSvgGenerator's 72 dpi):
#   - without a canvas, the scene rect rounded up to whole points, because Qt
#     writes the PDF /MediaBox in whole points. The scene is drawn 1:1 at the
#     origin, so any slack (< 1 pt) is white at the right / bottom; nothing is
#     stretched;
#   - with a canvas, exactly the canvas panel (fractional points): Qt's whole-
#     point page is cut down by rewriting its /MediaBox (_exact_media_box);
#     the EPS states the exact size in its %%HiResBoundingBox.
# _PDF_RESOLUTION is the PDF painter's device resolution, and the EPS
# device's (_figure_painter_setup), so both draw cosmetic pens alike. Images and normal
# pens do not depend on it, but cosmetic pens (the figure without a canvas)
# are measured in its device units: a 1 px cosmetic border prints at
# 72 / 300 = 0.24 pt, and the 5 / 8 px marker pens at 1.2 / 1.92 pt. A canvas
# figure uses pens of a true width in pt instead (render.TRUE_SIZE).
_PDF_RESOLUTION = 300


def _figure_size_pt(rect: QRectF) -> tuple[int, int]:
    return max(1, math.ceil(rect.width())), max(1, math.ceil(rect.height()))


def _figure_painter_setup(painter: QPainter) -> None:
    """The final-figure PDF and EPS painter: antialiasing, lossless images,
    and 1 scene unit = 1 pt on a device of _PDF_RESOLUTION dpi."""
    painter.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing
                           | QPainter.LosslessImageRendering)
    painter.scale(_PDF_RESOLUTION / 72.0, _PDF_RESOLUTION / 72.0)   # 1 scene unit = 1 pt


# SHARED-CORE candidate (from Pycrograph: pycrograph/export.py _pdf) — adapted:
# single page sized in points from the scene rect, no XMP / info page.
def _write_scene_pdf(scene, rect: QRectF, path: str) -> bool:
    """Write the scene's rect to a one-page PDF of exactly that size, with
    zero margins. LosslessImageRendering is what keeps Qt's PDF engine from
    JPEG-encoding images (QPdfEnginePrivate::addImage uses DCT unless it is
    set): every image is stored Flate-compressed, 8-bit RGB, at its own pixel
    size. Text stays live (embedded TrueType). False if the file cannot be
    opened for writing."""
    w_pt, h_pt = _figure_size_pt(rect)
    writer = QPdfWriter(path)
    writer.setPageSize(QPageSize(QSizeF(w_pt, h_pt), QPageSize.Point, "", QPageSize.ExactMatch))
    writer.setPageMargins(QMarginsF(0, 0, 0, 0))
    writer.setResolution(_PDF_RESOLUTION)
    painter = QPainter(writer)
    if not painter.isActive():
        return False
    _figure_painter_setup(painter)
    scene.render(painter, QRectF(0, 0, rect.width(), rect.height()), rect)
    painter.end()  # the file is complete on disk once end() returns
    return True


class PdfPageBoxError(RuntimeError):
    """The PDF's page box could not be set to the exact canvas size."""


def _box_re(name: bytes) -> re.Pattern:
    num = rb"([-\d.]+)"
    return re.compile(b"/" + name + rb"\s*\[\s*" + num + rb"\s+" + num + rb"\s+" + num + rb"\s+" + num + rb"\s*\]")


_MEDIA_BOX_RE = _box_re(b"MediaBox")
_TRIM_BOX_RE = _box_re(b"TrimBox")
_REFUSED_PAGE_BOXES = (b"/CropBox", b"/BleedBox", b"/ArtBox")


def _box_values(match: re.Match) -> tuple[float, ...]:
    return tuple(float(v) for v in match.groups())


def _exact_media_box(pdf: bytes, w_pt: float, h_pt: float) -> bytes:
    """pdf with its page box set to [0 0 w_pt h_pt], at the same byte length
    (padded with spaces), so the cross-reference offsets stay valid.

    Qt writes the page box in whole points; the page is drawn at
    ceil(w) x ceil(h) with the content at its top-left corner, and this
    cuts it to the exact size. Qt writes a /MediaBox and a /TrimBox equal to
    it; both are rewritten, so they keep agreeing. Raises PdfPageBoxError,
    returning nothing (so nothing partly patched is ever written), if the
    file has not exactly one /MediaBox, has more than one /TrimBox or one
    that differs from the /MediaBox, has a /CropBox, /BleedBox or /ArtBox,
    or if an exact box would not fit in place of Qt's."""
    media = list(_MEDIA_BOX_RE.finditer(pdf))
    if len(media) != 1 or pdf.count(b"/MediaBox") != 1:
        raise PdfPageBoxError(f"Expected exactly one /MediaBox in the PDF, found {pdf.count(b'/MediaBox')}.")
    refused = [b.decode() for b in _REFUSED_PAGE_BOXES if b in pdf]
    if refused:
        raise PdfPageBoxError(f"Unexpected page boxes in the PDF: {', '.join(refused)}.")
    trim = list(_TRIM_BOX_RE.finditer(pdf))
    if len(trim) != pdf.count(b"/TrimBox") or len(trim) > 1:
        raise PdfPageBoxError(f"Expected at most one /TrimBox in the PDF, found {pdf.count(b'/TrimBox')}.")
    if trim and _box_values(trim[0]) != _box_values(media[0]):
        raise PdfPageBoxError("The PDF's /TrimBox differs from its /MediaBox.")

    patched = pdf
    # Right to left, so earlier offsets stay valid while patching.
    for match, name in sorted([(media[0], b"MediaBox")] + [(t, b"TrimBox") for t in trim],
                              key=lambda mn: mn[0].start(), reverse=True):
        new = b"/%s [0 0 %.6f %.6f]" % (name, w_pt, h_pt)
        old_len = match.end() - match.start()
        if len(new) > old_len:
            raise PdfPageBoxError("The exact page box does not fit in place of Qt's.")
        new = new[:-1] + b" " * (old_len - len(new)) + b"]"
        patched = patched[:match.start()] + new + patched[match.end():]
    return patched


def _write_canvas_pdf(scene, box: QRectF, path: str) -> bool:
    """Write the canvas panel box (scene coordinates, pt) to a one-page PDF
    of exactly its size: rendered by Qt on a page of whole points with the
    content at the top-left, then the /MediaBox rewritten in memory and the
    file written once, through a temp file in the same folder. False if the
    file cannot be opened for writing; PdfPageBoxError if the page box
    cannot be set (nothing is written then)."""
    w_pt, h_pt = box.width(), box.height()
    page_w, page_h = math.ceil(w_pt - 1e-9), math.ceil(h_pt - 1e-9)
    target = Path(path)
    tmp = target.parent / f".{target.name}.canvas.part"
    try:
        writer = QPdfWriter(str(tmp))
        writer.setPageSize(QPageSize(QSizeF(page_w, page_h), QPageSize.Point, "", QPageSize.ExactMatch))
        writer.setPageMargins(QMarginsF(0, 0, 0, 0))
        writer.setResolution(_PDF_RESOLUTION)
        painter = QPainter(writer)
        if not painter.isActive():
            return False
        _figure_painter_setup(painter)
        # PDF y runs up from the page's bottom: put the content against the
        # top of the whole-point page, which is the top of the exact box.
        painter.translate(0.0, page_h - h_pt)
        scene.render(painter, QRectF(0, 0, w_pt, h_pt), box)
        painter.end()
        data = _exact_media_box(tmp.read_bytes(), w_pt, h_pt)
        tmp.write_bytes(data)
        os.replace(tmp, target)
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass
    return True


def _write_eps(scene, source: QRectF, w_pt: float, h_pt: float, path: str) -> bool:
    """Draw the scene's source rect at the top-left of a w_pt x h_pt page
    through the EPS engine (eps_engine), with the PDF's painter setup, and
    write it (temp file, then replaced). Text as outlines, no fonts. False if
    the painter cannot start; EpsUnsupportedError (nothing written) if the
    drawing uses what EPS cannot represent; OSError if it cannot be written."""
    device = EpsPaintDevice(w_pt, h_pt, _PDF_RESOLUTION)
    painter = QPainter(device)
    if not painter.isActive():
        return False
    _figure_painter_setup(painter)
    scene.render(painter, QRectF(0, 0, source.width(), source.height()), source)
    painter.end()
    device.write(path, title=Path(path).name, creator=f"PysternBlot {__version__}")
    return True


def _write_scene_eps(scene, rect: QRectF, path: str) -> bool:
    """The figure without a canvas: the PDF's page, rect rounded up to whole
    points, content at the top-left."""
    w_pt, h_pt = _figure_size_pt(rect)
    return _write_eps(scene, rect, w_pt, h_pt, path)


def _write_canvas_eps(scene, box: QRectF, path: str) -> bool:
    """The canvas panel box, exactly its size in points (fractional)."""
    return _write_eps(scene, box, box.width(), box.height(), path)


def _write_scene_svg(scene, rect: QRectF, path: str) -> bool:
    """Write the scene's rect to an SVG of the same physical size as the PDF
    (width/height in mm = points x 25.4 / 72, viewBox in points)."""
    w_pt, h_pt = _figure_size_pt(rect)
    generator = QSvgGenerator()
    generator.setFileName(path)
    generator.setSize(QSize(w_pt, h_pt))
    generator.setViewBox(QRectF(0, 0, w_pt, h_pt))
    generator.setResolution(72)
    generator.setTitle("Pystern Blot Final Result")
    generator.setDescription("Exported from Pystern Blot")
    painter = QPainter(generator)
    if not painter.isActive():
        return False
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setRenderHint(QPainter.TextAntialiasing, True)
    scene.render(painter, QRectF(0, 0, rect.width(), rect.height()), rect)
    painter.end()  # the file is complete on disk once end() returns
    return True


# The SVG of a canvas declares its size in mm through QSvgGenerator's integer
# size / resolution: 1/100 pt steps (7200 dpi) keep it within 0.004 mm.
_SVG_CANVAS_STEPS_PER_PT = 100


def _write_canvas_svg(scene, box: QRectF, path: str) -> bool:
    """Write the canvas panel box to an SVG whose width / height are its
    size in mm (viewBox in pt, fractional)."""
    w_pt, h_pt = box.width(), box.height()
    generator = QSvgGenerator()
    generator.setFileName(path)
    generator.setSize(QSize(round(w_pt * _SVG_CANVAS_STEPS_PER_PT),
                            round(h_pt * _SVG_CANVAS_STEPS_PER_PT)))
    generator.setResolution(int(72 * _SVG_CANVAS_STEPS_PER_PT))
    generator.setViewBox(QRectF(0, 0, w_pt, h_pt))
    generator.setTitle("Pystern Blot Final Result")
    generator.setDescription("Exported from Pystern Blot")
    painter = QPainter(generator)
    if not painter.isActive():
        return False
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setRenderHint(QPainter.TextAntialiasing, True)
    scene.render(painter, QRectF(0, 0, w_pt, h_pt), box)
    painter.end()
    return True


def _canvas_png_image(scene, box: QRectF, dpi: int) -> QImage:
    """The canvas panel box as an image of box x dpi pixels (white background),
    with its resolution recorded, so it opens at the canvas size."""
    w_px = max(1, round(box.width() / PT_PER_INCH * dpi))
    h_px = max(1, round(box.height() / PT_PER_INCH * dpi))
    img = QImage(w_px, h_px, QImage.Format_ARGB32)
    img.fill(Qt.white)
    dots_per_meter = round(dpi / MM_PER_INCH * 1000.0)
    img.setDotsPerMeterX(dots_per_meter)
    img.setDotsPerMeterY(dots_per_meter)
    painter = QPainter(img)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setRenderHint(QPainter.TextAntialiasing, True)
    painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
    scene.render(painter, QRectF(0, 0, w_px, h_px), box)
    painter.end()
    return img


def canvas_provenance(panel: PanelRender, *, png_dpi: int | None = None) -> dict:
    """What a canvas export adds to its export_generated entry's new_value:
    the page (preset, size: the reference), the panel (set width and height,
    height mode, the height exported at), the image scale s, each image's
    effective resolution and the active warnings ({code, message},
    canvas.WARNING_CODES)."""
    extra = {
        "canvas": page_record(panel.canvas),
        "panel": panel_record(panel.canvas, panel.panel_height_mm),
        "scale": round(float(panel.scale), 6),
        "images": [im.record() for im in panel.images],
        "warnings": [w.as_dict() for w in panel.warnings],
    }
    if png_dpi is not None:
        extra["png_dpi"] = int(png_dpi)
    return extra


class KeepRefused(RuntimeError):
    """Keep this version declined to overwrite the target file."""


# Kept for compatibility: the name from when the action was "Send to Pyblication".
SendRefused = KeepRefused


@dataclass
class KeepResult:
    """The outcome of Keep this version. ok: the file was written, logged
    (export_generated with its sha256) and the project saved. Otherwise
    reason is one of live_link.KEEP_REASONS and detail says why. canvas and
    panel: as in the export_generated entry (None without a canvas)."""
    ok: bool
    reason: str | None = None
    detail: str = ""
    path: str | None = None
    sha256: str | None = None
    size: int | None = None
    canvas: dict | None = None
    panel: dict | None = None


def _fsync_file(path: Path) -> None:
    """Flush a written file to disk (export and live preview). Opened
    read-write: on Windows, fsync (_commit) needs a handle with write access;
    a read-only one fails or does nothing."""
    fd = os.open(path, os.O_RDWR | getattr(os, "O_BINARY", 0))
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _fsync_dir(path: Path) -> None:
    """Persist a rename on POSIX; Windows has no directory fsync."""
    if sys.platform == "win32":
        return
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _write_scene_pdf_atomic(scene, rect: QRectF, path: Path, may_replace, *,
                            exact_page: bool = False) -> None:
    """Write the scene as a PDF to path without ever exposing a half-written
    file: render to ".<name>.part" in the same folder (Pyblication's watcher
    ignores dot-files and .part files), fsync it, check may_replace(path)
    once more, os.replace it onto path, then fsync the folder (POSIX).
    may_replace raises KeepRefused if path changed meanwhile. On any failure
    the temp file is removed and path is left as it was. exact_page: rect is
    a canvas panel, written at its exact size (_write_canvas_pdf)."""
    tmp = path.parent / f".{path.name}.part"
    try:
        written = (_write_canvas_pdf(scene, rect, str(tmp)) if exact_page
                   else _write_scene_pdf(scene, rect, str(tmp)))
        if not written:
            raise OSError(f"Could not write PDF:\n{tmp}")
        _fsync_file(tmp)
        may_replace(path)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    _fsync_dir(path.parent)


def _nir_channel_path(base_path: str, channel_index: int, wavelength_nm: int | None) -> str:
    """Build a per-channel TIFF path by inserting a channel suffix before the extension."""
    p = Path(base_path)
    ext = p.suffix if p.suffix.lower() in (".tif", ".tiff") else ".tif"
    if wavelength_nm is not None:
        suffix = f"_ch{channel_index}_{wavelength_nm}nm"
    else:
        suffix = f"_ch{channel_index}"
    return str(p.parent / f"{p.stem}{suffix}{ext}")


_UNSAFE_STEM_CHARS_RE = re.compile(r"[^A-Za-z0-9._-]+")


def _sanitize_stem(value: str) -> str:
    """Replace every character outside [A-Za-z0-9._-] with '_'."""
    sanitized = _UNSAFE_STEM_CHARS_RE.sub("_", value)
    return sanitized or "source"


def _source_export_basename(blot_id: str, original_source_path: str | None) -> str:
    """Prefer the instrument's own filename stem, sanitised; fall back to the blot id."""
    if original_source_path:
        return _sanitize_stem(Path(original_source_path).stem)
    return blot_id


def _copy_verified_source_asset(workspace, sha256: str, dest_path: str) -> str:
    """
    Copy the stored source asset for *sha256* to *dest_path* byte for byte —
    shutil.copyfile only, no library ever opens or reinterprets the bytes —
    then re-hash the written copy and compare against *sha256*.

    On mismatch the written file is deleted and a ValueError is raised: a
    source export that silently corrupted its output would be worse than no
    feature at all.

    Returns the verified SHA-256 (== sha256) on success.
    """
    src_path = workspace.asset_original_file(sha256)
    shutil.copyfile(str(src_path), dest_path)

    computed = sha256_file(dest_path)
    if computed != sha256:
        Path(dest_path).unlink(missing_ok=True)
        raise ValueError(
            f"Source export verification failed for {dest_path}: "
            f"expected {sha256[:12]}…, got {computed[:12]}…"
        )

    return computed


def _compute_export_geometry(
    lz, crop, crop_template, pm_w: float, pm_h: float,
) -> tuple[float, float, float, float, float, float]:
    """Pure geometry helper for the legend-zone export (no Qt required).

    The legend zone (lz) and the figure crop box (crop.x/crop.y with
    crop_template.w/h) are independent rectangles in the same original-image
    pixel space. crop_template must already be in this image's native pixels
    (physical_scale.native_crop_size), not reference pixels. This computes their union — clamped to the pixmap bounds —
    so the exported crop always fully contains the figure crop box, plus the
    crop box's offset within that union (used to align the legend to the
    crop box rather than to the raw zone width).

    Returns (ex, ey, ew, eh, crop_off_x, crop_off_y).
    """
    cx, cy = float(crop.x), float(crop.y)
    cw, ch_ = float(crop_template.w), float(crop_template.h)

    ux = min(float(lz.x), cx)
    uy = min(float(lz.y), cy)
    ux2 = max(float(lz.x) + float(lz.w), cx + cw)
    uy2 = max(float(lz.y) + float(lz.h), cy + ch_)

    ux = max(0.0, min(ux, float(pm_w)))
    uy = max(0.0, min(uy, float(pm_h)))
    ux2 = max(0.0, min(ux2, float(pm_w)))
    uy2 = max(0.0, min(uy2, float(pm_h)))

    ex, ey = ux, uy
    ew, eh = max(0.0, ux2 - ux), max(0.0, uy2 - uy)

    crop_off_x = cx - ex
    crop_off_y = cy - ey

    return ex, ey, ew, eh, crop_off_x, crop_off_y


class _ExportMixin:
    def _has_8bit_blots(self) -> bool:
        if not self.current_project:
            return False
        for blot in self.current_project.panel.blots:
            try:
                path = self.workspace.asset_original_file(blot.asset_sha256)
                if get_bit_depth(path) == 8:
                    return True
            except Exception:
                pass
        return False

    def _warn_8bit_export(self) -> bool:
        """Show pre-export warning if any blot is from an 8-bit source. Returns True to proceed."""
        if not self._has_8bit_blots():
            return True
        msg, proceed_btn = self._make_8bit_box()
        msg.exec()
        return msg.clickedButton() is proceed_btn

    def _make_8bit_box(self):
        """(the 8-bit warning box, its Proceed button)."""
        msg = QMessageBox(self)
        msg.setIcon(QMessageBox.Warning)
        msg.setWindowTitle("8-bit source images detected")
        msg.setText(
            "One or more blots in this figure were generated from 8-bit source "
            "images.\n\n"
            "8-bit images have limited dynamic range and are not recommended for "
            "quantification purposes. Please disclose the bit depth of source "
            "images if submitting this figure to a journal.\n\n"
            "This warning is recorded in the integrity report."
        )
        proceed_btn = msg.addButton("Proceed with export", QMessageBox.AcceptRole)
        msg.addButton("Cancel", QMessageBox.RejectRole)
        return msg, proceed_btn

    def _final_panel(self) -> PanelRender | None:
        """The final figure, laid out for export (render.build_panel), or
        None after saying why. The rect it is exported at is
        panel.export_rect: the canvas page, else the items' bounds."""
        panel, problem = self._build_final_panel()
        if problem is not None:
            kind, title, text = problem
            getattr(QMessageBox, kind)(self, title, text)
        return panel

    def _build_final_panel(self):
        """(panel, None), or (None, (QMessageBox kind, title, text)): what
        _final_panel does, without showing anything."""
        if not self.current_project:
            return None, ("information", "No project", "Create or open a project first.")

        # build_panel reads the cached preview_crop_*.tif files and does not
        # regenerate them. Rebuild every blot's crops from the model first,
        # so an export never contains a stale cache, whatever the on-screen
        # refresh scope was. This is the only output path that reads those
        # caches (the legend-zone export renders from the full original).
        self._regenerate_crop_previews(self.current_project.panel.blots)
        panel = build_panel(self.current_project, self.workspace.root)
        if panel is None or panel.scene is None:
            return None, ("critical", "Export error", "Could not build final result scene.")

        rect = panel.export_rect
        if not rect.isValid() or rect.isNull() or panel.scene.itemsBoundingRect().isNull():
            return None, ("critical", "Export error", "Final result scene is empty.")

        return panel, None

    def _final_scene_and_rect(self):
        """(scene, rect) of _final_panel(), or (None, None)."""
        panel = self._final_panel()
        if panel is None:
            return None, None
        return panel.scene, panel.export_rect

    def _log_export(self, path: str, *, fmt: str, field: str,
                    target_id: str | None, asset_sha256: str | None = None,
                    extra: dict | None = None) -> str:
        """Hash the file just written to *path*, log export_generated with
        new_value={"path", "format", "sha256", "size_bytes"} (plus `extra`,
        the canvas provenance of a canvas export, and canvas_unrecognized
        while a stored canvas this version does not recognise is kept),
        return the sha256.

        Raises OSError (FileNotFoundError if the file is not there) without
        logging anything: an export is never recorded without its hash.
        """
        if not Path(path).is_file():
            raise FileNotFoundError(f"Exported file not found after writing:\n{path}")
        sha = sha256_file(str(path))
        size_bytes = os.path.getsize(path)
        new_value = {"path": str(path), "format": fmt, "sha256": sha, "size_bytes": size_bytes}
        if extra:
            new_value.update(extra)
        raw_canvas = unrecognized_canvas(self.current_project) if self.current_project else None
        if raw_canvas is not None:
            # Made without the stored canvas this version does not recognise.
            new_value["canvas_unrecognized"] = raw_canvas
        self.log_operation(
            "export_generated",
            target_type="export",
            target_id=target_id,
            asset_sha256=asset_sha256,
            field=field,
            old_value=None,
            new_value=new_value,
        )
        return sha

    def export_final_png(self):
        if self._refuse_if_read_only("export from it"):
            return
        self._flush_gesture()   # export the committed state, after its log entry
        panel = self._final_panel()
        if panel is None:
            return
        scene, rect = panel.scene, panel.export_rect

        if not self._warn_8bit_export():
            return

        path, _ = QFileDialog.getSaveFileName(
            self,
            "Export Final Result as PNG",
            "",
            "PNG (*.png)"
        )
        if not path:
            return

        if not path.lower().endswith(".png"):
            path += ".png"

        extra = None
        if panel.canvas is not None:
            # The canvas page at its preset's dpi (canvas.raster_dpi).
            dpi = raster_dpi(panel.canvas)
            img = _canvas_png_image(scene, rect, dpi)
            extra = canvas_provenance(panel, png_dpi=dpi)
        else:
            margin = 20
            scale = 2.0  # higher resolution export

            img = QImage(
                int((rect.width() + 2 * margin) * scale),
                int((rect.height() + 2 * margin) * scale),
                QImage.Format_ARGB32
            )
            img.fill(Qt.white)

            painter = QPainter(img)
            painter.setRenderHint(QPainter.Antialiasing, True)
            painter.setRenderHint(QPainter.TextAntialiasing, True)
            painter.scale(scale, scale)

            target = QRectF(
                margin,
                margin,
                rect.width(),
                rect.height()
            )

            scene.render(painter, target, rect)
            painter.end()

        if not img.save(path):
            QMessageBox.critical(self, "Export error", "Could not save PNG.")
            return

        try:
            sha = self._log_export(
                path, fmt="png", field="final_png",
                target_id=self.current_project.project.id if self.current_project else None,
                extra=extra,
            )
        except OSError as e:
            QMessageBox.critical(self, "Export error", f"Could not verify the exported PNG:\n{e}")
            return

        self._save_project()

        QMessageBox.information(self, "Exported", f"Saved PNG:\n{path}\nSHA-256: {sha[:12]}…")

    def export_final_pdf(self):
        if self._refuse_if_read_only("export from it"):
            return
        self._flush_gesture()   # export the committed state, after its log entry
        panel = self._final_panel()
        if panel is None:
            return
        scene, rect = panel.scene, panel.export_rect

        if not self._warn_8bit_export():
            return

        path, _ = QFileDialog.getSaveFileName(
            self,
            "Export Final Result as PDF",
            "",
            "PDF (*.pdf)"
        )
        if not path:
            return

        if not path.lower().endswith(".pdf"):
            path += ".pdf"

        extra = None
        try:
            if panel.canvas is not None:
                written = _write_canvas_pdf(scene, rect, path)
                extra = canvas_provenance(panel)
            else:
                written = _write_scene_pdf(scene, rect, path)
        except (OSError, PdfPageBoxError) as e:
            QMessageBox.critical(self, "Export error", f"Could not write PDF:\n{path}\n{e}")
            return
        if not written:
            QMessageBox.critical(self, "Export error", f"Could not write PDF:\n{path}")
            return

        try:
            sha = self._log_export(
                path, fmt="pdf", field="final_pdf",
                target_id=self.current_project.project.id if self.current_project else None,
                extra=extra,
            )
        except OSError as e:
            QMessageBox.critical(self, "Export error", f"Could not verify the exported PDF:\n{e}")
            return
        self._save_project()

        QMessageBox.information(self, "Exported", f"Saved PDF:\n{path}\nSHA-256: {sha[:12]}…")

    # ------------------------------------------------------------------
    # Keep this version (--export-to): the final PDF, written to the path
    # Pyblication watches for this panel. From the button and toolbar
    # (interactive: dialogs as for an export) or from the live link
    # (ui/live_link.py: no dialog but the 8-bit question, a reply instead).
    # ------------------------------------------------------------------

    def _is_previous_export(self, path: Path) -> bool:
        """True if path is missing, or its SHA-256 is recorded by an
        export_generated entry of the current project (a previous export of
        this project). Legacy string entries carry no hash and never match."""
        if not path.exists():
            return True
        digest = sha256_file(str(path))
        for entry in self.current_project.operation_log:
            value = entry.new_value
            if (entry.operation == "export_generated" and isinstance(value, dict)
                    and value.get("sha256") == digest):
                return True
        return False

    def keep_this_version(self):
        """The Keep this version button and toolbar action."""
        self.keep_version(interactive=True)

    # Kept for compatibility: the action was "Send to Pyblication".
    def send_to_pyblication(self):
        self.keep_this_version()

    def keep_version(self, *, interactive: bool = True, on_done=None) -> KeepResult | None:
        """What export_final_pdf does, without the file dialog: the PDF goes
        to the --export-to path, written atomically (only over a previous
        export of this project), logged as a final_pdf export and followed
        by a save. Confirmed in the status bar, where the last Keep stays.

        interactive (the button): refusals and errors are shown in dialogs,
        as for an export, and the 8-bit warning waits (exec). Otherwise (a
        keep request on the live link) nothing is shown but the 8-bit
        warning, opened without blocking after raising the window; failures
        go to the status bar. on_done(KeepResult) is called once, when the
        Keep has finished; the result is also returned when that happens
        before keep_version returns (always, when interactive), else None.
        Without --export-to, an interactive call does nothing at all."""
        if not getattr(self, "_export_to", None):
            result = KeepResult(False, "error", "Keep this version is not available "
                                "(PysternBlot was not opened with --export-to).")
            if not interactive and on_done is not None:
                on_done(result)
            return None if interactive else result
        if getattr(self, "_keeping", False):
            result = KeepResult(False, "busy", "A Keep is already in progress.")
            if on_done is not None:
                on_done(result)
            return result
        self._keeping = True
        state = {"result": None}

        def finish(result: KeepResult) -> KeepResult:
            self._keeping = False
            state["result"] = result
            if not interactive and not result.ok and result.reason != "cancelled":
                self.statusBar().showMessage(
                    f"Keep this version (requested by Pyblication) failed: {result.detail}", 15000)
            if on_done is not None:
                on_done(result)
            return result

        try:
            refused = self._keep_checks(interactive)
            if refused is not None:
                return finish(refused)
            if interactive:
                panel = self._final_panel()
                if panel is None:
                    return finish(KeepResult(False, "error", "Could not build the final figure."))
                if not self._warn_8bit_export():
                    return finish(KeepResult(False, "cancelled", "8-bit warning cancelled."))
                return finish(self._keep_write(panel, interactive=True))
            if not self._has_8bit_blots():
                return finish(self._keep_build_and_write())

            def answered(proceed: bool) -> None:
                if not proceed:
                    finish(KeepResult(False, "cancelled",
                                      "The 8-bit warning was cancelled in PysternBlot."))
                    return
                try:
                    finish(self._keep_build_and_write())
                except Exception as e:  # noqa: BLE001 (never leave _keeping set)
                    finish(KeepResult(False, "error", f"Unexpected error: {e}"))
            self._ask_8bit_without_blocking(answered)
            return state["result"]
        except Exception:
            self._keeping = False
            raise

    def _ask_8bit_without_blocking(self, answered) -> None:
        """The 8-bit warning for a Keep requested on the live link: raise
        the window, open the box (window-modal, no nested event loop) and
        call answered(proceed) when the user has answered."""
        msg, proceed_btn = self._make_8bit_box()
        self._keep_question = msg

        def done(_code: int) -> None:
            self._keep_question = None
            proceed = msg.clickedButton() is proceed_btn
            msg.deleteLater()
            answered(proceed)

        msg.finished.connect(done)
        if self.isMinimized():
            self.showNormal()
        self.show()
        self.raise_()
        self.activateWindow()
        msg.open()

    def _keep_checks(self, interactive: bool) -> KeepResult | None:
        """None if the Keep may go on, else why not (shown when interactive)."""
        if self._is_read_only():
            if interactive:
                self._refuse_if_read_only("keep this version")
            return KeepResult(False, "read_only", "The project is open read-only in PysternBlot.")
        self._flush_gesture()   # keep the committed state, after its log entry
        bound = getattr(self, "_send_project_id", None)
        if not self.current_project:
            if interactive:
                QMessageBox.information(self, "No project", "Create or open a project first.")
            return KeepResult(False, "error", f"Project {bound} is not open in PysternBlot "
                              "(no project is open).")
        if self.current_project.project.id != bound:
            if interactive:
                QMessageBox.warning(
                    self, "Keep this version",
                    f"Only project {bound}, which Pyblication opened, can be kept to this panel.",
                )
            return KeepResult(False, "error", f"Project {bound} is not the current project in "
                              f"PysternBlot ({self.current_project.project.id} is open).")
        path = Path(self._export_to)
        try:
            if not self._is_previous_export(path):
                raise KeepRefused(f"{path} exists and wasn't exported from this project; "
                                  "not overwritten.")
        except KeepRefused as e:
            if interactive:
                QMessageBox.warning(self, "Not kept", str(e))
            return KeepResult(False, "refused", str(e))
        except OSError as e:
            if interactive:
                QMessageBox.critical(self, "Keep error", f"Could not read {path}:\n{e}")
            return KeepResult(False, "error", f"Could not read {path}: {e}")
        return None

    def _keep_build_and_write(self) -> KeepResult:
        """The live link's Keep after its checks: build, then write. The
        project is checked again (the 8-bit question may have been open)."""
        refused = self._keep_checks(False)
        if refused is not None:
            return refused
        panel, problem = self._build_final_panel()
        if panel is None:
            return KeepResult(False, "error", problem[2])
        return self._keep_write(panel, interactive=False)

    def _keep_write(self, panel: PanelRender, *, interactive: bool) -> KeepResult:
        path = Path(self._export_to)

        def may_replace(target: Path) -> None:
            if not self._is_previous_export(target):
                raise KeepRefused(f"{target} changed while keeping; not overwritten.")

        try:
            _write_scene_pdf_atomic(panel.scene, panel.export_rect, path, may_replace,
                                    exact_page=panel.canvas is not None)
        except KeepRefused as e:
            if interactive:
                QMessageBox.warning(self, "Not kept", str(e))
            return KeepResult(False, "refused", str(e))
        except (OSError, PdfPageBoxError) as e:
            if interactive:
                QMessageBox.critical(self, "Keep error", f"Could not write {path}:\n{e}")
            return KeepResult(False, "error", f"Could not write {path}: {e}")

        extra = canvas_provenance(panel) if panel.canvas is not None else None
        try:
            sha = self._log_export(
                str(path), fmt="pdf", field="final_pdf",
                target_id=self.current_project.project.id, extra=extra,
            )
        except OSError as e:
            if interactive:
                QMessageBox.critical(self, "Keep error", f"Could not verify the kept PDF:\n{e}")
            return KeepResult(False, "error", f"Could not verify the written PDF: {e}")
        self._save_project()

        size = path.stat().st_size
        when = datetime.now(UTC).replace(microsecond=0)
        self._last_kept = {"sha256": sha, "path": str(path), "timestamp_utc": when.isoformat()}
        self._show_kept(path, sha, when)
        live = getattr(self, "_live_link", None)
        if live is not None:
            live.after_keep()
        return KeepResult(
            True, path=str(path), sha256=sha, size=size,
            canvas=extra["canvas"] if extra else None,
            panel=extra["panel"] if extra else None,
        )

    def _show_kept(self, path: Path, sha: str, when: datetime) -> None:
        """The confirmation: a status message, and a label that stays in the
        status bar until the next Keep."""
        self.statusBar().showMessage(f"Kept this version: {path.name}", 10000)
        label = getattr(self, "keep_status_label", None)
        if label is not None:
            local = when.astimezone().strftime("%H:%M:%S")
            label.setText(f"Kept {local} · {path.name} · {sha[:8]}…")
            label.setToolTip(f"Last kept version: {path}\nSHA-256 {sha}")
            label.setVisible(True)

    def export_final_svg(self):
        if self._refuse_if_read_only("export from it"):
            return
        self._flush_gesture()   # export the committed state, after its log entry
        panel = self._final_panel()
        if panel is None:
            return
        scene, rect = panel.scene, panel.export_rect

        if not self._warn_8bit_export():
            return

        path, _ = QFileDialog.getSaveFileName(
            self,
            "Export Final Result as SVG",
            "",
            "SVG (*.svg)"
        )
        if not path:
            return

        if not path.lower().endswith(".svg"):
            path += ".svg"

        canvas = panel.canvas
        written = (_write_canvas_svg(scene, rect, path) if canvas is not None
                   else _write_scene_svg(scene, rect, path))
        if not written:
            QMessageBox.critical(self, "Export error", f"Could not write SVG:\n{path}")
            return

        try:
            sha = self._log_export(
                path, fmt="svg", field="final_svg",
                target_id=self.current_project.project.id if self.current_project else None,
                extra=canvas_provenance(panel) if canvas is not None else None,
            )
        except OSError as e:
            QMessageBox.critical(self, "Export error", f"Could not verify the exported SVG:\n{e}")
            return
        self._save_project()

        QMessageBox.information(self, "Exported", f"Saved SVG:\n{path}\nSHA-256: {sha[:12]}…")

    def export_final_eps(self):
        """The final figure as EPS for journals that require it: the PDF's
        page, text as outlines (no fonts), images lossless."""
        if self._refuse_if_read_only("export from it"):
            return
        self._flush_gesture()   # export the committed state, after its log entry
        panel = self._final_panel()
        if panel is None:
            return
        scene, rect = panel.scene, panel.export_rect

        if not self._warn_8bit_export():
            return

        path, _ = QFileDialog.getSaveFileName(
            self,
            "Export Final Result as EPS",
            "",
            "EPS (*.eps)"
        )
        if not path:
            return

        if not path.lower().endswith(".eps"):
            path += ".eps"

        canvas = panel.canvas
        try:
            written = (_write_canvas_eps(scene, rect, path) if canvas is not None
                       else _write_scene_eps(scene, rect, path))
        except (OSError, EpsUnsupportedError) as e:
            QMessageBox.critical(self, "Export error", f"Could not write EPS:\n{path}\n{e}")
            return
        if not written:
            QMessageBox.critical(self, "Export error", f"Could not write EPS:\n{path}")
            return

        try:
            sha = self._log_export(
                path, fmt="eps", field="final_eps",
                target_id=self.current_project.project.id if self.current_project else None,
                extra=canvas_provenance(panel) if canvas is not None else None,
            )
        except OSError as e:
            QMessageBox.critical(self, "Export error", f"Could not verify the exported EPS:\n{e}")
            return
        self._save_project()

        QMessageBox.information(self, "Exported", f"Saved EPS:\n{path}\nSHA-256: {sha[:12]}…")

    def _export_provenance_scene_to_tiff(self, blot_id: str, path: str, nir_channel_index: int = 0):
        if b"tiff" not in QImageWriter.supportedImageFormats():
            raise RuntimeError(
                "The Qt TIFF plugin is not available on this system, so the annotated "
                "context TIFF cannot be written. On Linux this usually means PySide6 is "
                "older than 6.11.2 — earlier versions link the TIFF plugin against a "
                "system libtiff version that current distributions no longer provide. "
                "Upgrading PySide6 (pip install --upgrade 'PySide6>=6.11.2') resolves it; "
                "see 'System requirements' in the installation guide. The source file "
                "export (a byte-exact copy of the original file) does not use this plugin "
                "and is unaffected."
            )

        scene = build_provenance_scene(
            self.current_project,
            self.workspace.root,
            blot_id=blot_id,
            on_crop_commit=None,
            show_grid=False,
            nir_channel_index=nir_channel_index,
        )

        rect = scene.itemsBoundingRect()
        if not rect.isValid() or rect.isNull():
            raise RuntimeError("Original image scene is empty.")

        margin = 40

        # Rendered in ARGB32 premultiplied, where QPainter supports the
        # membrane overlay's Multiply composition, then saved as RGB888 as
        # before.
        img = QImage(
            int(rect.width() + 2 * margin),
            int(rect.height() + 2 * margin),
            QImage.Format_ARGB32_Premultiplied,
        )
        img.fill(Qt.white)

        painter = QPainter(img)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)

        target = QRectF(
            margin,
            margin,
            rect.width(),
            rect.height(),
        )

        scene.render(painter, target, rect)
        painter.end()

        img = img.convertToFormat(QImage.Format_RGB888)
        if not img.save(path, "TIFF"):
            raise RuntimeError(f"Could not save TIFF:\n{path}")

    def export_current_original_tiff(self):
        if self._refuse_if_read_only("export from it"):
            return
        self._flush_gesture()   # export the committed state, after its log entry
        if not self.current_project:
            QMessageBox.information(self, "No project", "Create or open a project first.")
            return

        blot = self._get_active_blot()
        if blot is None:
            QMessageBox.information(self, "No blot", "No active blot to export.")
            return

        path, _ = QFileDialog.getSaveFileName(
            self,
            "Export Original Image TIFF",
            f"{blot.id}_original_annotated.tif",
            "TIFF (*.tif *.tiff)",
        )

        if not path:
            return

        if not path.lower().endswith((".tif", ".tiff")):
            path += ".tif"

        try:
            if blot.is_nir():
                written: list[str] = []
                for ch in sorted(blot.channels, key=lambda c: c.channel_index):
                    ch_path = _nir_channel_path(path, ch.channel_index, ch.wavelength_nm)
                    self._export_provenance_scene_to_tiff(blot.id, ch_path, nir_channel_index=ch.channel_index)
                    sha = self._log_export(
                        ch_path, fmt="tiff", field="original_annotated_tiff",
                        target_id=blot.id, asset_sha256=ch.asset_sha256,
                    )
                    written.append(f"{ch_path}\nSHA-256: {sha[:12]}…")
                self._save_project()
                QMessageBox.information(self, "Exported", "Saved TIFFs:\n" + "\n".join(written))
            else:
                self._export_provenance_scene_to_tiff(blot.id, path)
                sha = self._log_export(
                    path, fmt="tiff", field="original_annotated_tiff",
                    target_id=blot.id, asset_sha256=blot.asset_sha256,
                )
                self._save_project()
                QMessageBox.information(self, "Exported", f"Saved TIFF:\n{path}\nSHA-256: {sha[:12]}…")
        except Exception as e:
            QMessageBox.critical(self, "Export error", str(e))

    def export_all_original_tiffs(self):
        if self._refuse_if_read_only("export from it"):
            return
        self._flush_gesture()   # export the committed state, after its log entry
        if not self.current_project:
            QMessageBox.information(self, "No project", "Create or open a project first.")
            return

        folder = QFileDialog.getExistingDirectory(
            self,
            "Choose folder for Original Image TIFF exports",
        )

        if not folder:
            return

        try:
            written: list[str] = []
            for blot in self.current_project.panel.blots:
                if blot.is_nir():
                    for ch in sorted(blot.channels, key=lambda c: c.channel_index):
                        base = str(Path(folder) / f"{blot.id}_original_annotated.tif")
                        path = _nir_channel_path(base, ch.channel_index, ch.wavelength_nm)
                        self._export_provenance_scene_to_tiff(blot.id, path, nir_channel_index=ch.channel_index)
                        sha = self._log_export(
                            path, fmt="tiff", field="original_annotated_tiff",
                            target_id=blot.id, asset_sha256=ch.asset_sha256,
                        )
                        written.append(f"{Path(path).name}  SHA-256: {sha[:12]}…")
                else:
                    path = str(Path(folder) / f"{blot.id}_original_annotated.tif")
                    self._export_provenance_scene_to_tiff(blot.id, path)
                    sha = self._log_export(
                        path, fmt="tiff", field="original_annotated_tiff",
                        target_id=blot.id, asset_sha256=blot.asset_sha256,
                    )
                    written.append(f"{Path(path).name}  SHA-256: {sha[:12]}…")
            self._save_project()

            QMessageBox.information(
                self, "Exported", f"Saved TIFFs to:\n{folder}\n\n" + "\n".join(written)
            )

        except Exception as e:
            QMessageBox.critical(self, "Export error", str(e))

    def export_current_source_asset(self):
        if self._refuse_if_read_only("export from it"):
            return
        self._flush_gesture()   # export the committed state, after its log entry
        if not self.current_project:
            QMessageBox.information(self, "No project", "Create or open a project first.")
            return

        blot = self._get_active_blot()
        if blot is None:
            QMessageBox.information(self, "No blot", "No active blot to export.")
            return

        # Resolve a representative source path up front, for the default
        # filename/extension the save dialog offers.
        try:
            if blot.is_nir():
                rep_sha = sorted(blot.channels, key=lambda c: c.channel_index)[0].asset_sha256
            else:
                rep_sha = blot.asset_sha256
            rep_src_path = self.workspace.asset_original_file(rep_sha)
            rep_asset = self.current_project.assets.get(rep_sha)
            original_source_path = rep_asset.original_source_path if rep_asset else None
        except Exception as e:
            QMessageBox.critical(self, "Export error", str(e))
            return

        basename = _source_export_basename(blot.id, original_source_path)
        default_name = f"{basename}_source{rep_src_path.suffix or '.bin'}"

        path, _ = QFileDialog.getSaveFileName(
            self, "Export Source File", default_name, "All Files (*)"
        )
        if not path:
            return

        try:
            if blot.is_nir():
                written: list[str] = []
                for ch in sorted(blot.channels, key=lambda c: c.channel_index):
                    ch_path = _nir_channel_path(path, ch.channel_index, ch.wavelength_nm)
                    _copy_verified_source_asset(self.workspace, ch.asset_sha256, ch_path)
                    self.log_operation(
                        "source_asset_exported",
                        target_type="export",
                        target_id=blot.id,
                        asset_sha256=ch.asset_sha256,
                        field="source_asset",
                        old_value=None,
                        new_value=ch_path,
                    )
                    written.append(ch_path)
                self._save_project()
                QMessageBox.information(
                    self, "Exported",
                    "Saved source files (SHA-256 verified):\n" + "\n".join(written),
                )
            else:
                verified_hash = _copy_verified_source_asset(self.workspace, blot.asset_sha256, path)
                self.log_operation(
                    "source_asset_exported",
                    target_type="export",
                    target_id=blot.id,
                    asset_sha256=blot.asset_sha256,
                    field="source_asset",
                    old_value=None,
                    new_value=str(path),
                )
                self._save_project()
                QMessageBox.information(
                    self, "Exported",
                    f"Source file exported (SHA-256 verified: {verified_hash[:8]}…).",
                )
        except Exception as e:
            QMessageBox.critical(self, "Export error", str(e))

    def export_all_source_assets(self):
        if self._refuse_if_read_only("export from it"):
            return
        self._flush_gesture()   # export the committed state, after its log entry
        if not self.current_project:
            QMessageBox.information(self, "No project", "Create or open a project first.")
            return

        folder = QFileDialog.getExistingDirectory(
            self,
            "Choose folder for Source File exports",
        )

        if not folder:
            return

        try:
            rows = []
            for blot in self.current_project.panel.blots:
                if blot.is_nir():
                    rows += [(blot, ch) for ch in sorted(blot.channels, key=lambda c: c.channel_index)]
                else:
                    rows.append((blot, None))
            self._export_source_rows(folder, rows)
            self._save_project()

            QMessageBox.information(self, "Exported", f"Saved source files to:\n{folder}")

        except Exception as e:
            QMessageBox.critical(self, "Export error", str(e))

    def _source_export_dest(self, folder, blot, ch) -> str:
        """Where the source export writes the source of an ECL blot (ch
        None) or of one NIR channel."""
        sha = ch.asset_sha256 if ch is not None else blot.asset_sha256
        asset = self.current_project.assets.get(sha)
        original_source_path = asset.original_source_path if asset else None
        src_path = self.workspace.asset_original_file(sha)
        basename = _source_export_basename(blot.id, original_source_path)
        if ch is not None:
            base = str(Path(folder) / f"{basename}_source{src_path.suffix or '.tif'}")
            return _nir_channel_path(base, ch.channel_index, ch.wavelength_nm)
        return str(Path(folder) / f"{basename}_source{src_path.suffix or '.bin'}")

    def _export_source_rows(self, folder, rows, dests=None) -> list[str]:
        """Copy the source of each (blot, channel or None) byte for byte into
        folder (or to dests, one path per row), verified, each logged as
        source_asset_exported. Returns the written paths. The caller saves."""
        written = []
        for i, (blot, ch) in enumerate(rows):
            sha = ch.asset_sha256 if ch is not None else blot.asset_sha256
            dest = (self._source_export_dest(folder, blot, ch) if dests is None
                    else str(dests[i]))
            try:
                _copy_verified_source_asset(self.workspace, sha, dest)
            except Exception as e:
                where = f"Blot {blot.id} (channel {ch.channel_index})" if ch is not None else f"Blot {blot.id}"
                raise RuntimeError(f"{where}: {e}") from e
            self.log_operation(
                "source_asset_exported",
                target_type="export",
                target_id=blot.id,
                asset_sha256=sha,
                field="source_asset",
                old_value=None,
                new_value=dest,
            )
            written.append(dest)
        return written

    # ------------------------------------------------------------------
    # Blot transparency (transparency.py): the PDF and the integrity report
    # it cites, written together.
    # ------------------------------------------------------------------

    def _source_extension(self, blot, ch) -> str:
        """The extension the source was imported with (as written, e.g.
        ".TIF"), else the stored file's, else ".bin"."""
        sha = ch.asset_sha256 if ch is not None else blot.asset_sha256
        asset = self.current_project.assets.get(sha)
        original = asset.original_source_path if asset else None
        return ((Path(original).suffix if original else "")
                or self.workspace.asset_original_file(sha).suffix or ".bin")

    def _panel_folder_paths(self, panel_dir: Path) -> list[dict]:
        """Per figure row, the files a journal that wants one subfolder per
        panel gets (EMBO Press): {"source", "pdf", "tiff"}, named from the
        row's label (journal_instructions.panel_file_stems)."""
        rows = _render_rows(self.current_project)
        out = []
        for stem, (blot, ch) in zip(panel_file_stems(rows), rows, strict=True):
            out.append({"source": panel_dir / f"{stem}{self._source_extension(blot, ch)}",
                        "pdf": panel_dir / f"{stem} annotated.pdf",
                        "tiff": panel_dir / f"{stem} annotated.tif",
                        "stem": stem})
        return out

    def _blot_transparency_problem(self) -> str | None:
        """Why there is nothing to export, or None."""
        if not self.current_project:
            return "Create or open a project first."
        if not self.current_project.panel.blots:
            return "This project has no blots, so there is nothing to export."
        if not _render_rows(self.current_project):
            return ("No blot or channel is included in the final figure, "
                    "so there is nothing to export.")
        return None

    def _blot_transparency_base(self) -> str:
        """The file-name base of the plain transparency export: the project
        name (or id) with anything but letters, digits, - and _ as "_"."""
        base = self.current_project.project.name.strip() or self.current_project.project.id
        return "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in base)

    def _blot_transparency_paths(self, folder, base: str | None = None) -> dict[str, Path]:
        """The combined PDF and its report; `base` (a journal export's
        figure-reference base) replaces the project-name base."""
        safe_base = base if base is not None else self._blot_transparency_base()
        folder = Path(folder)
        return {
            "pdf": folder / f"{safe_base}_blot_transparency.pdf",
            "json": folder / f"{safe_base}_blot_transparency_report.json",
            "html": folder / f"{safe_base}_blot_transparency_report.html",
        }

    def export_blot_transparency(self):
        if self._refuse_if_read_only("export from it"):
            return
        self._flush_gesture()   # export the committed state, after its log entry
        problem = self._blot_transparency_problem()
        if problem is not None:
            QMessageBox.information(self, "Blot transparency", problem)
            return

        # The lane-label choice only when a figure row is linked to a gel;
        # otherwise the dialog is called as in 1.5.0.
        linked = self._figure_rows_linked()
        offer_appendix = self._figure_rows_have_attachments()
        dialog = BlotTransparencyDialog(self, self.current_project.panel.figure_reference or "",
                                        **({"lane_labels": True} if linked else {}),
                                        **({"appendix": True} if offer_appendix else {}))
        if dialog.exec() != QDialog.Accepted:
            return
        figure_reference, folder, include_sources = dialog.values()
        loading_order = dialog.loading_order() if linked else FIGURE_LEGEND
        appendix = dialog.documentation_appendix() if offer_appendix else False
        if not folder or not Path(folder).is_dir():
            QMessageBox.information(self, "Blot transparency", f"Not a folder:\n{folder}")
            return

        # One confirmation for every file this export would replace.
        targets = list(self._blot_transparency_paths(folder).values())
        if include_sources:
            try:
                targets += [Path(self._source_export_dest(folder, b, ch))
                            for b, ch in _render_rows(self.current_project)]
            except OSError as e:          # a stored source missing from the workspace
                QMessageBox.critical(self, "Blot transparency", str(e))
                return
        existing = [p for p in targets if p.exists()]
        if existing:
            answer = QMessageBox.question(
                self, "Replace files?",
                "These files already exist in the folder and will be replaced:\n\n"
                + "\n".join(p.name for p in existing) + "\n\nReplace them?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            )
            if answer != QMessageBox.Yes:
                return

        self._run_blot_transparency_export(figure_reference, folder, include_sources,
                                           loading_order=loading_order,
                                           documentation_appendix=appendix)

    def _figure_rows_have_attachments(self) -> bool:
        """Whether lab-book attachments are linked to the figure's rows: the
        export dialogs then offer the documentation appendix (off by
        default)."""
        project = self.current_project
        return any(attachments_for(project, blot.id, ch.channel_index if ch is not None else None)
                   for blot, ch in _render_rows(project))

    def _figure_rows_linked(self) -> bool:
        """Whether a figure row has a gel link (its own or its blot's): the
        export dialogs then offer the lane-label choice."""
        project = self.current_project
        for blot, ch in _render_rows(project):
            try:
                link, _inherited = effective_gel_link(
                    project, blot.id, ch.channel_index if ch is not None else None)
            except DuplicateKeyError:
                continue
            if link is not None:
                return True
        return False

    def _run_blot_transparency_export(self, figure_reference: str, folder,
                                      include_sources: bool, *, announce: bool = True,
                                      base: str | None = None,
                                      error_title: str = "Blot transparency export error",
                                      loading_order: str = FIGURE_LEGEND,
                                      documentation_appendix: bool = False,
                                      ) -> dict | None:
        """Figure reference (logged if changed), then the integrity report
        (JSON + HTML), then the PDF citing the JSON's SHA-256, then the
        source files if asked: each file logged with its hash
        (export_generated / source_asset_exported), then a save. Returns
        {"pdf", "json", "html", "sources", "pdf_sha256", "json_sha256",
        "html_sha256", "pages", "report", "exported_utc", "loading_order"}, or None
        after saying why it stopped. loading_order: the lane-label choice
        (loading_order.CHOICES), on the pages and in each file's log entry
        ("lane_labels"). documentation_appendix: add the lab-book attachments
        linked to the figure's rows after the row pages (logged as
        "documentation_appendix": true; the key is absent otherwise).
        announce=False: no message when it succeeds (the journal export
        says what it wrote once, at its end); `base` names the files
        (see _blot_transparency_paths)."""
        project = self.current_project
        pid = project.project.id
        paths = self._blot_transparency_paths(folder, base)
        step = "figure reference"
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self.set_figure_reference(figure_reference)

            step = "integrity report"
            project_json_path = self._save_project()
            report = build_integrity_report(project, self.workspace, project_json_path=project_json_path)
            write_integrity_json(report, paths["json"])
            write_integrity_html(report, paths["html"])
            lane_labels = {"lane_labels": loading_order}
            if documentation_appendix:
                lane_labels["documentation_appendix"] = True
            json_sha = self._log_export(str(paths["json"]), fmt="integrity_report_json",
                                        field="blot_transparency_report", target_id=pid,
                                        extra=lane_labels)
            html_sha = self._log_export(str(paths["html"]), fmt="integrity_report_html",
                                        field="blot_transparency_report", target_id=pid,
                                        extra=lane_labels)

            step = "PDF"
            exported_utc = datetime.now(UTC).replace(microsecond=0).isoformat()
            pages = write_blot_transparency_pdf(
                paths["pdf"], project=project, workspace=self.workspace, report=report,
                report_json_name=paths["json"].name, report_json_sha256=json_sha,
                exported_utc=exported_utc, loading_order=loading_order,
                documentation_appendix=documentation_appendix,
            )
            pdf_sha = self._log_export(str(paths["pdf"]), fmt="blot_transparency_pdf",
                                       field="blot_transparency_pdf", target_id=pid,
                                       extra=lane_labels)

            sources = []
            if include_sources:
                step = "source files"
                sources = self._export_source_rows(folder, _render_rows(project))
        except Exception as e:
            self._save_project()        # keep what was written and logged
            QApplication.restoreOverrideCursor()
            QMessageBox.critical(
                self, error_title,
                f"The export stopped at the {step}:\n{e}\n\n"
                "Files already written are recorded in the project's log.")
            return None
        self._save_project()
        QApplication.restoreOverrideCursor()

        result = {"pdf": paths["pdf"], "json": paths["json"], "html": paths["html"],
                  "sources": sources, "pdf_sha256": pdf_sha, "json_sha256": json_sha,
                  "html_sha256": html_sha, "pages": pages, "report": report,
                  "exported_utc": exported_utc, "loading_order": loading_order}
        if not announce:
            return result
        listed = "\n".join(str(p) for p in (paths["pdf"], paths["json"], paths["html"]))
        if sources:
            listed += f"\n{len(sources)} source file(s)"
        QMessageBox.information(
            self, "Blot transparency exported",
            f"Saved:\n{listed}\n\nPDF: {pages} pages, SHA-256 {pdf_sha[:12]}…")
        return result

    # ------------------------------------------------------------------
    # Original data for journals: the transparency export above, plus one
    # PDF and one SVG page per figure row and the how_to_assemble.txt for
    # the chosen journal profile (journal_source_data.py), every file logged.
    # ------------------------------------------------------------------

    def export_original_data_for_journal(self, profile_id: str):
        title = "Original data for journals"
        if self._refuse_if_read_only("export from it"):
            return
        self._flush_gesture()   # export the committed state, after its log entry
        profile = load_catalog().get(profile_id)
        if profile is None:
            QMessageBox.information(self, title, f"Unknown journal profile: {profile_id}")
            return
        problem = self._blot_transparency_problem()
        if problem is not None:
            QMessageBox.information(self, title, problem)
            return

        linked = self._figure_rows_linked()
        offer_appendix = self._figure_rows_have_attachments()
        dialog = BlotTransparencyDialog(
            self, self.current_project.panel.figure_reference or "", profile=profile,
            **({"lane_labels": True} if linked else {}),
            **({"appendix": True} if offer_appendix else {}))
        if dialog.exec() != QDialog.Accepted:
            return
        figure_reference, folder, include_sources = dialog.values()
        loading_order = dialog.loading_order() if linked else FIGURE_LEGEND
        appendix = dialog.documentation_appendix() if offer_appendix else False
        final_name = dialog.final_name()
        include_sources = include_sources or profile.requires_sources
        if not folder or not Path(folder).is_dir():
            QMessageBox.information(self, title, f"Not a folder:\n{folder}")
            return
        panel_dir = None
        if profile.delivery == "figure_zip_panels":
            # Folder names readable on macOS and Windows.
            final_name = safe_file_name(final_name)
            panel = safe_file_name(dialog.panel_folder())
            if not final_name or not panel:
                QMessageBox.information(
                    self, title, "The figure folder and the panel folder need a name.")
                return
            panel_dir = Path(folder) / final_name / panel

        # One confirmation for every file this export would replace.
        base = figure_reference_base(figure_reference, self._blot_transparency_base())
        targets = list(self._blot_transparency_paths(folder, base).values())
        targets.append(Path(folder) / instructions_filename(base, profile))
        if panel_dir is not None:
            try:
                for paths in self._panel_folder_paths(panel_dir):
                    targets += [paths["source"], paths["pdf"], paths["tiff"]]
            except OSError as e:          # a stored source missing from the workspace
                QMessageBox.critical(self, title, str(e))
                return
            targets.append(panel_dir / SOURCE_DATA_README)
        else:
            for stem in row_page_stems(self.current_project, base):
                targets += [Path(folder) / f"{stem}.pdf", Path(folder) / f"{stem}.svg"]
        if include_sources and panel_dir is None:
            try:
                targets += [Path(self._source_export_dest(folder, b, ch))
                            for b, ch in _render_rows(self.current_project)]
            except OSError as e:          # a stored source missing from the workspace
                QMessageBox.critical(self, title, str(e))
                return
        existing = [p for p in targets if p.exists()]
        if existing:
            answer = QMessageBox.question(
                self, "Replace files?",
                "These files already exist in the folder and will be replaced:\n\n"
                + "\n".join(p.relative_to(folder).as_posix() for p in existing)
                + "\n\nReplace them?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            )
            if answer != QMessageBox.Yes:
                return

        self._run_original_data_export(profile, figure_reference, final_name, folder,
                                       include_sources, base, panel_dir=panel_dir,
                                       loading_order=loading_order,
                                       documentation_appendix=appendix)

    def _run_original_data_export(self, profile, figure_reference: str,
                                  final_name: str | None, folder, include_sources: bool,
                                  base: str, panel_dir: Path | None = None,
                                  loading_order: str = FIGURE_LEGEND,
                                  documentation_appendix: bool = False) -> dict | None:
        """The transparency export (no message of its own), then the row
        pages and the instructions, each file logged; then a save and one
        message. With panel_dir (a journal that wants one subfolder per
        panel), the panel's files go there instead (_write_panel_folder).
        Returns {"files": [Path, ...], "instructions": Path,
        "size_note": str | None}, or None after saying why it stopped."""
        error_title = "Original data export error"
        done = self._run_blot_transparency_export(
            figure_reference, folder, include_sources and panel_dir is None,
            announce=False, base=base, error_title=error_title, loading_order=loading_order,
            documentation_appendix=documentation_appendix)
        if done is None:
            return None
        project = self.current_project
        pid = project.project.id
        report = done["report"]
        folder = Path(folder)
        files = [WrittenFile(done["pdf"].name, "Blot transparency PDF", done["pdf_sha256"]),
                 WrittenFile(done["json"].name, "integrity report (JSON)", done["json_sha256"]),
                 WrittenFile(done["html"].name, "integrity report (HTML)", done["html_sha256"])]
        state = {"step": "row pages"}
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            if panel_dir is not None:
                size_bytes = self._write_panel_folder(profile, panel_dir, folder, done,
                                                      files, state)
            else:
                size_bytes = self._write_flat_pages(profile, base, folder, done, files)
            note = size_note(profile, size_bytes)

            state["step"] = "instructions"
            instructions = folder / instructions_filename(base, profile)
            instructions.write_text(instructions_text(
                profile, figure_reference=figure_reference or None, final_name=final_name,
                version=__version__, exported_utc=done["exported_utc"], files=files,
                size_bytes=size_bytes,
                on_pages=self._journal_on_pages(report, loading_order),
                panel_folder=panel_dir.name if panel_dir is not None else None,
            ), encoding="utf-8")
            self._log_export(
                str(instructions), fmt="assembly_instructions_txt",
                field="journal_assembly_instructions", target_id=pid,
                extra={"journal_profile": profile.id,
                       "profile_checked": (profile.checked.isoformat()
                                           if profile.sources else None),
                       "lane_labels": loading_order})
        except Exception as e:  # noqa: BLE001 - say where it stopped, keep the log
            self._save_project()        # keep what was written and logged
            QApplication.restoreOverrideCursor()
            QMessageBox.critical(
                self, error_title,
                f"The export stopped at the {state['step']}:\n{e}\n\n"
                "Files already written are recorded in the project's log.")
            return None
        self._save_project()
        QApplication.restoreOverrideCursor()

        # File names are relative to the export folder ("Figure 2/2B/…").
        written = [folder / f.name for f in files] + [instructions]
        body = f"Saved for {profile.name}:\n" + "\n".join(
            p.relative_to(folder).as_posix() for p in written)
        if note:
            body += f"\n\n{note}"
        body += (f"\n\nNext: open {instructions.name} for how to assemble the files "
                 "of all panels.")
        QMessageBox.information(self, "Original data exported", body)
        return {"files": written, "instructions": instructions, "size_note": note}

    def _write_flat_pages(self, profile, base: str, folder: Path, done: dict,
                          files: list) -> int:
        """Every journal but one-subfolder-per-panel: the PDF and SVG page of
        each row next to the combined PDF, each logged; the sources the
        transparency export wrote are listed. Returns the bytes the size
        note counts: the combined PDF, plus the sources for a zipped folder
        per figure."""
        project = self.current_project
        row_pages = write_row_pages(
            folder, base, project=project, workspace=self.workspace, report=done["report"],
            report_json_name=done["json"].name, report_json_sha256=done["json_sha256"],
            exported_utc=done["exported_utc"], loading_order=done["loading_order"])
        for page in row_pages:
            for path, kind in ((page.pdf, "pdf"), (page.svg, "svg")):
                sha = self._log_row_page(page.row, path, kind, profile, done["loading_order"])
                files.append(WrittenFile(
                    path.name, f"page, row {page.row.number} ({kind.upper()})", sha))
        if done["sources"]:          # one per figure row, in row order
            for number, (dest, (blot, ch)) in enumerate(
                    zip(done["sources"], _render_rows(project), strict=True), start=1):
                sha = ch.asset_sha256 if ch is not None else blot.asset_sha256
                files.append(WrittenFile(Path(dest).name, f"source file, row {number}", sha))
        size_bytes = os.path.getsize(done["pdf"])
        if profile.delivery == "figure_zip":
            size_bytes += sum(os.path.getsize(p) for p in done["sources"])
        return size_bytes

    def _log_row_page(self, row, path: Path, kind: str, profile,
                      loading_order: str = FIGURE_LEGEND) -> str:
        ch = row.channel
        return self._log_export(
            str(path), fmt=f"blot_transparency_page_{kind}",
            field="blot_transparency_page", target_id=row.blot.id,
            asset_sha256=ch.asset_sha256 if ch is not None else row.blot.asset_sha256,
            extra={"row": row.number,
                   "channel_index": ch.channel_index if ch is not None else None,
                   "journal_profile": profile.id, "lane_labels": loading_order})

    def _write_panel_folder(self, profile, panel_dir: Path, folder: Path, done: dict,
                            files: list, state: dict) -> int:
        """One subfolder per panel (EMBO Press): in panel_dir, per figure row,
        the source (byte-exact, renamed "western <label>"), the annotated
        page as PDF and as native-scale TIFF, then README.txt; each file
        logged. Appends to `files` (names relative to the export folder) and
        returns the bytes of the panel folder's files (the size note)."""
        project = self.current_project
        report = done["report"]
        panel_dir.mkdir(parents=True, exist_ok=True)
        paths = self._panel_folder_paths(panel_dir)

        def rel(path: Path) -> str:          # as the instructions list it
            return path.relative_to(folder).as_posix()

        state["step"] = "row pages"
        row_pages = write_row_pages(
            panel_dir, "", project=project, workspace=self.workspace, report=report,
            report_json_name=done["json"].name, report_json_sha256=done["json_sha256"],
            exported_utc=done["exported_utc"],
            stems=[p["pdf"].stem for p in paths], svg=False, tiff=True,
            loading_order=done["loading_order"])
        page_sha = [(self._log_row_page(pg.row, pg.pdf, "pdf", profile, done["loading_order"]),
                     self._log_row_page(pg.row, pg.tiff, "tiff", profile, done["loading_order"]))
                    for pg in row_pages]

        state["step"] = "source files"
        rows = _render_rows(project)
        self._export_source_rows(panel_dir, rows, dests=[p["source"] for p in paths])

        state["step"] = "README"
        readme_rows, written = [], []
        for page, p, (pdf_sha, tiff_sha), (blot, ch) in zip(
                row_pages, paths, page_sha, rows, strict=True):
            row = page.row
            source = p["source"].name
            what = "source file as acquired, byte-exact copy"
            if not is_tiff(source):
                what += f" ({NOT_TIFF_TEXT})"
            sha = ch.asset_sha256 if ch is not None else blot.asset_sha256
            asset = project.assets.get(sha)
            original = asset.original_source_path if asset else None
            row_files = (
                WrittenFile(source, what, sha),
                WrittenFile(p["pdf"].name, "annotated page (PDF)", pdf_sha),
                WrittenFile(p["tiff"].name, "annotated page (TIFF, the membrane at the "
                            "source's own pixel size)", tiff_sha))
            readme_rows.append(ReadmeRow(
                number=row.number, total=row.total, name=p["stem"],
                header=row_header(row, report["panel"].get("figure_reference"))[1],
                source_name=Path(original).name if original else "not recorded",
                crop=next(t for _s, t in row_footer(row) if t.startswith("Crop")),
                capture=capture_line(row.record["source_image"]),
                files=row_files,
                loading_order=row_line(done["loading_order"], row.gel_link, row.gel)))
            n = row.number
            src_what = f"source file, row {n}" + ("" if is_tiff(source) else f" ({NOT_TIFF_TEXT})")
            files += [WrittenFile(rel(p["source"]), src_what, sha),
                      WrittenFile(rel(p["pdf"]), f"annotated page, row {n} (PDF)", pdf_sha),
                      WrittenFile(rel(p["tiff"]), f"annotated page, row {n} (TIFF)", tiff_sha)]
            written += [p["source"], p["pdf"], p["tiff"]]
        readme = panel_dir / SOURCE_DATA_README
        readme.write_text(readme_text(
            figure_reference=report["panel"].get("figure_reference"), version=__version__,
            exported_utc=done["exported_utc"], rows=readme_rows,
            on_pages=self._journal_on_pages(report, done["loading_order"])), encoding="utf-8")
        readme_sha = self._log_export(
            str(readme), fmt="source_data_readme_txt", field="journal_panel_readme",
            target_id=project.project.id,
            extra={"journal_profile": profile.id, "lane_labels": done["loading_order"]})
        files.append(WrittenFile(rel(readme), "README for the journal", readme_sha))
        written.append(readme)
        return sum(os.path.getsize(p) for p in written)

    def _journal_on_pages(self, report: dict, loading_order: str = FIGURE_LEGEND) -> OnPages:
        """What the row pages carry: markers and capture lines on all, some
        or none of the rows, whether the lane labels are drawn, and the
        loading order (for the rows with a gel link)."""
        project = self.current_project
        rows = figure_rows(project, report)

        def share(flags: list[bool]) -> str:
            if flags and all(flags):
                return "all"
            return "some" if any(flags) else "none"

        markers = [bool(list(_figure_marker_bands(project, r.blot, r.channel))) for r in rows]
        captured = [capture_line(r.record["source_image"]) is not None for r in rows]
        order, some = on_pages_value(
            loading_order, [row_line(loading_order, r.gel_link, r.gel) is not None for r in rows])
        return OnPages(markers=share(markers), lane_labels=legend_has_rows(project),
                       capture=share(captured), loading_order=order, loading_order_some=some)

    def _draw_legend_zone_markers(self, scene, blot, lz, image_x: float, image_w: float, y_img: float, ey: float) -> int:
        """Draws MW marker ticks/labels for the legend-zone export, reusing the same
        band-lookup/label/highlight-pen logic as build_panel_scene's marker block —
        but WITHOUT the figure's per-band curation filters (show_in_final,
        show_only_highlighted). The zone export always shows the complete assigned
        ladder, since it's a provenance/reference export, not the curated figure.
        The per-channel wavelength filter (_band_visible_on_channel) is kept: a band
        tagged to a different NIR channel genuinely doesn't belong on this image.

        Markers always render (never clipped to the drawn zone) — their y is derived
        directly from assignment.y_px relative to the expanded crop's origin (ey), and
        the crop box is always fully contained in that expanded crop by construction.

        Returns the number of bands actually drawn (for testability).
        """
        if not bool(getattr(lz, "show_markers", True)):
            return 0

        ladder = getattr(blot, "overlay_ladder", None)
        if ladder is None or not getattr(ladder, "bands", None):
            return 0

        style = self.current_project.panel.style
        marker_library = getattr(self.current_project, "marker_sets", []) or []
        marker_set = next(
            (ms for ms in marker_library if ms.id == ladder.marker_set_id), None
        )

        active_wavelength = None
        active_ch = blot.resolve_channel(self._active_nir_channel)   # = MainWindow._active_channel
        if active_ch is not None:
            active_wavelength = _marker_channel_key(active_ch)

        marker_pen = QPen(Qt.black)
        marker_pen.setWidth(5)
        marker_pen.setCosmetic(True)

        marker_highlight_pen = QPen(Qt.black)
        marker_highlight_pen.setWidth(8)
        marker_highlight_pen.setCosmetic(True)

        TICK_LEN = 50.0
        GAP = 4.0
        side = getattr(lz, "marker_side", "left")

        if side == "right":
            tick_x0 = image_x + image_w + GAP
            tick_x1 = tick_x0 + TICK_LEN
        else:
            tick_x1 = image_x - GAP
            tick_x0 = tick_x1 - TICK_LEN

        drawn_count = 0

        for assignment in ladder.bands:
            # NOTE: no show_in_final / show_only_highlighted filtering here — the
            # zone export always shows the complete assigned ladder (see docstring).
            kda = float(assignment.kda)

            preset_band = None
            if marker_set is not None:
                preset_band = next(
                    (b for b in marker_set.bands if abs(float(b.kda) - kda) < 0.001), None
                )

            if blot.is_nir() and preset_band is not None:
                if not _band_visible_on_channel(preset_band, active_wavelength):
                    continue

            is_highlighted = bool(getattr(preset_band, "highlight", False)) if preset_band else False
            pen = marker_highlight_pen if is_highlighted else marker_pen

            marker_y = y_img + (float(assignment.y_px) - ey)

            scene.addLine(tick_x0, marker_y, tick_x1, marker_y, pen)
            drawn_count += 1

            if bool(getattr(ladder, "show_labels", True)):
                label = getattr(preset_band, "label", None) if preset_band else None
                if not label:
                    label = f"{kda:g}"
                label = f"{label} kDa"

                text_item = add_text(scene, label, style.font_family, style.kda_label_font_size_pt)
                label_w, label_h = text_size(text_item)

                if side == "right":
                    text_item.setPos(tick_x1 + GAP, marker_y - label_h / 2.0)
                else:
                    text_item.setPos(tick_x0 - GAP - label_w, marker_y - label_h / 2.0)

        return drawn_count

    def export_legend_zone_png(self):
        if self._refuse_if_read_only("export from it"):
            return
        self._flush_gesture()   # export the committed state, after its log entry
        if not self.current_project:
            QMessageBox.information(self, "No project", "Create or open a project first.")
            return

        blot = self._get_active_blot()
        if blot is None:
            QMessageBox.information(self, "No blot", "No active blot to export.")
            return

        if not self.legend_zone_cb.isChecked():
            QMessageBox.information(
                self,
                "Legend export zone not set",
                "Enable and position the Legend export zone on the Original Image "
                "tab first (checkbox above the canvas).",
            )
            return

        active_ch = blot.resolve_channel(self._active_nir_channel)   # = MainWindow._active_channel
        if active_ch is not None:
            sha256, display = active_ch.asset_sha256, active_ch.display
        else:
            sha256, display = blot.asset_sha256, blot.display

        pm_full = _load_rotated_display_pixmap(
            self.workspace.root,
            sha256,
            float(getattr(display, "rotation_deg", 0.0) or 0.0),
            black=int(getattr(display, "levels_black", 0)),
            white=int(getattr(display, "levels_white", 65535)),
            gamma=float(getattr(display, "levels_gamma", 1.0)),
            invert=bool(getattr(display, "invert", False)),
            flip_horizontal=bool(getattr(display, "flip_horizontal", False)),
            flip_vertical=bool(getattr(display, "flip_vertical", False)),
        )
        if pm_full.isNull():
            QMessageBox.critical(self, "Export error", "Could not load blot image.")
            return

        # The stored zone, or the same default the Original Image view shows
        # (same image, same size), so what is shown is what is exported. A
        # default is stored and logged once the PNG is written (below), so an
        # export never uses a zone that is not stored.
        lz = getattr(blot, "legend_zone", None)
        default_zone = None
        if lz is None:
            lz = default_zone = default_legend_zone(pm_full.width(), pm_full.height())

        crop = blot.get_channel_crop(active_ch.channel_index if active_ch is not None
                                     else self._active_nir_channel)
        # The zone export draws this one image at its native resolution, so
        # the crop box is the template converted to its native pixels.
        native_w, native_h = native_crop_size(self.current_project, blot)
        crop_template = CropTemplate(w=native_w, h=native_h)

        ex, ey, ew, eh, crop_off_x, crop_off_y = _compute_export_geometry(
            lz, crop, crop_template, float(pm_full.width()), float(pm_full.height())
        )

        cropped = pm_full.copy(QRect(int(round(ex)), int(round(ey)), int(round(ew)), int(round(eh))))
        if cropped.isNull() or cropped.width() == 0 or cropped.height() == 0:
            QMessageBox.critical(self, "Export error", "Legend export zone is empty or out of bounds.")
            return

        scene = QGraphicsScene()
        x0, y0 = 20.0, 20.0
        ladder_w = float(self.current_project.panel.style.ladder_col_width_px)
        image_x = x0 + ladder_w
        img_col_x = image_x + crop_off_x
        img_col_w = float(crop_template.w)

        y_img = draw_legend_into_scene(scene, self.current_project, x0, y0, img_col_x, img_col_w)

        img_item = scene.addPixmap(cropped)
        img_item.setPos(image_x, y_img)

        self._draw_legend_zone_markers(scene, blot, lz, image_x, float(cropped.width()), y_img, ey)

        rect = scene.itemsBoundingRect()
        if not rect.isValid() or rect.isNull():
            QMessageBox.critical(self, "Export error", "Legend export zone scene is empty.")
            return

        if not self._warn_8bit_export():
            return

        path, _ = QFileDialog.getSaveFileName(
            self,
            "Export Zone + Legend as PNG",
            f"{blot.id}_legend_zone.png",
            "PNG (*.png)",
        )
        if not path:
            return

        if not path.lower().endswith(".png"):
            path += ".png"

        margin = 20
        scale = 2.0

        img = QImage(
            int((rect.width() + 2 * margin) * scale),
            int((rect.height() + 2 * margin) * scale),
            QImage.Format_ARGB32,
        )
        img.fill(Qt.white)

        painter = QPainter(img)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)
        painter.scale(scale, scale)

        target = QRectF(margin, margin, rect.width(), rect.height())
        scene.render(painter, target, rect)
        painter.end()

        if not img.save(path):
            QMessageBox.critical(self, "Export error", "Could not save PNG.")
            return

        if default_zone is not None:
            # Store and log the zone just exported, before the export entry.
            # (Not earlier: a cancelled dialog or a failed write stores nothing.)
            self._store_default_legend_zone(
                blot, default_zone, "Default legend export zone stored for its first export.")

        try:
            # sha256 is the image actually drawn: for an NIR blot, the active
            # channel's asset (get_display_channel above), not blot.asset_sha256.
            out_sha = self._log_export(
                path, fmt="png", field="legend_zone_png",
                target_id=blot.id, asset_sha256=sha256,
            )
        except OSError as e:
            QMessageBox.critical(self, "Export error", f"Could not verify the exported PNG:\n{e}")
            return
        self._save_project()

        QMessageBox.information(self, "Exported", f"Saved PNG:\n{path}\nSHA-256: {out_sha[:12]}…")

    def _current_project_json_path(self) -> Path | None:
        if not self.current_project:
            return None
        path = self.workspace.projects_dir / self.current_project.project.id / "project.json"
        return path if path.exists() else None

    def export_integrity_report(self):
        if self._refuse_if_read_only("export from it"):
            return
        self._flush_gesture()   # export the committed state, after its log entry
        if not self.current_project:
            QMessageBox.information(self, "No project", "Create or open a project first.")
            return

        folder = QFileDialog.getExistingDirectory(
            self,
            "Choose folder for Integrity Report export",
        )

        if not folder:
            return

        try:
            # Save current project state first, so the project hash matches the report.
            project_json_path = self._save_project()

            out_dir = Path(folder)
            base = self.current_project.project.name.strip() or self.current_project.project.id
            safe_base = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in base)

            json_path = out_dir / f"{safe_base}_integrity_report.json"
            html_path = out_dir / f"{safe_base}_integrity_report.html"

            report = build_integrity_report(
                self.current_project,
                self.workspace,
                project_json_path=project_json_path,
            )

            write_integrity_json(report, json_path)
            write_integrity_html(report, html_path)

            pid = self.current_project.project.id
            self.log_operation(
                "integrity_report_generated",
                target_type="export",
                target_id=pid,
                field="integrity_report",
                old_value=None,
                new_value={
                    "json": str(json_path),
                    "html": str(html_path),
                },
            )
            # Each file with its hash, so the next report can verify it.
            self._log_export(str(json_path), fmt="integrity_report_json",
                             field="integrity_report", target_id=pid)
            self._log_export(str(html_path), fmt="integrity_report_html",
                             field="integrity_report", target_id=pid)
            self._save_project()

            QMessageBox.information(
                self,
                "Integrity report exported",
                f"Saved:\n{json_path}\n{html_path}"
            )

        except Exception as e:
            self._save_project()        # keep what was written and logged
            QMessageBox.critical(self, "Integrity report error", str(e))

    def export_detailed_integrity_report(self):
        if self._refuse_if_read_only("export from it"):
            return
        self._flush_gesture()   # export the committed state, after its log entry
        if not self.current_project:
            QMessageBox.information(self, "No project", "Create or open a project first.")
            return

        folder = QFileDialog.getExistingDirectory(
            self,
            "Choose folder for Detailed Integrity Report export",
        )

        if not folder:
            return

        try:
            out_dir = Path(folder)
            base = self.current_project.project.name.strip() or self.current_project.project.id
            safe_base = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in base)

            json_path = out_dir / f"{safe_base}_detailed_integrity_report.json"
            html_path = out_dir / f"{safe_base}_detailed_integrity_report.html"

            # Log first, so the detailed report contains its own generation event.
            self.log_operation(
                "detailed_integrity_report_generated",
                target_type="export",
                target_id=self.current_project.project.id,
                field="detailed_integrity_report",
                old_value=None,
                new_value={
                    "json": str(json_path),
                    "html": str(html_path),
                },
            )

            project_json_path = self._save_project()

            report = build_detailed_integrity_report(
                self.current_project,
                self.workspace,
                project_json_path=project_json_path,
            )

            write_integrity_json(report, json_path)
            write_integrity_html(report, html_path)

            # Each file with its hash (after writing it, so the detailed
            # report itself names only its generation event above).
            pid = self.current_project.project.id
            self._log_export(str(json_path), fmt="integrity_report_json",
                             field="detailed_integrity_report", target_id=pid)
            self._log_export(str(html_path), fmt="integrity_report_html",
                             field="detailed_integrity_report", target_id=pid)
            self._save_project()

            QMessageBox.information(
                self,
                "Detailed integrity report exported",
                f"Saved:\n{json_path}\n{html_path}"
            )

        except Exception as e:
            self._save_project()        # keep what was written and logged
            QMessageBox.critical(self, "Detailed integrity report error", str(e))
