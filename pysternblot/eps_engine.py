# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, version 3 of the License.

"""Encapsulated PostScript output for a QPainter: EpsPaintDevice and its
EpsPaintEngine.

Qt 6 has no PostScript output, so the final-figure EPS is drawn through this
Python QPaintEngine: the export calls scene.render() exactly as the PDF export
does, with the same painter setup, and the engine turns each paint call into
PostScript (LanguageLevel 3).

  - Text is drawn as OUTLINES: drawTextItem is left to QPaintEngine's default,
    which turns each text run into a filled drawPath of its glyphs. No font is
    embedded or referenced, so the file never depends on fonts. (Editable
    text is the job of the PDF and SVG exports; Affinity converts EPS text to
    curves whatever the file contains.)
  - Images are lossless, at their own pixel size, 8 bits per component:
    /FlateDecode + /ASCII85Decode in an image dictionary, /DeviceGray when
    every pixel is grey, else /DeviceRGB. Never DCT. Images with an alpha
    channel are composited onto white.
  - PostScript has no transparency. Anything this engine cannot represent
    faithfully (opacity or a colour alpha below 1, any brush but a solid
    colour, a composition mode other than SourceOver, a perspective
    transform, tiled pixmaps) is recorded as a problem, and write() then
    raises EpsUnsupportedError: such an export fails, it never degrades.

Coordinates: the engine works in device pixels (resolution dpi, y down, as
QPainter sees the device); the page's base matrix maps them to points with y
up. Each draw is emitted as gsave, the clip paths (device space), the item's
transform, the drawing, grestore. Cosmetic pens are stroked after resetting
the matrix to the device's, so their width is in device pixels (a zero width
is one device pixel), as in Qt's PDF engine at the same resolution.

A Python exception cannot cross back through Qt's C++ painter code, so every
engine method catches its own errors and records them as a problem too.
"""

from __future__ import annotations

import base64
import math
import os
import zlib
from datetime import datetime
from pathlib import Path

import numpy as np
from PySide6.QtCore import QLineF, QPointF, QRectF, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QImage,
    QPaintDevice,
    QPaintEngine,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
    QTransform,
)

__all__ = ["EpsPaintDevice", "EpsPaintEngine", "EpsUnsupportedError"]

DEFAULT_RESOLUTION = 300
_ADVICE = "Export PDF or SVG instead."


class EpsUnsupportedError(RuntimeError):
    """The drawing uses something EPS cannot represent faithfully."""


def _n(v: float) -> str:
    """A PostScript number: at most 4 decimals, no trailing zeros."""
    s = f"{float(v):.4f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "", "-") else s


def _m(v: float) -> str:
    """A matrix entry: 8 decimals (300 / 72 to well under 1e-6 pt per pt)."""
    s = f"{float(v):.8f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "", "-") else s


def _ps_text(text: str) -> str:
    """A DSC text value as a PostScript string: ASCII printable kept,
    everything else (UTF-8 bytes) as octal escapes."""
    out = []
    for b in text.encode("utf-8"):
        c = chr(b)
        if c in "()\\":
            out.append("\\" + c)
        elif 32 <= b < 127:
            out.append(c)
        else:
            out.append(f"\\{b:03o}")
    return "(" + "".join(out) + ")"


def _ascii85(data: bytes) -> str:
    """ASCII85 for a currentfile filter: no '<~', ends '~>', and no line
    starts with '%' (a DSC reader would take it for a comment)."""
    enc = base64.a85encode(data, adobe=False).decode("ascii") + "~>"
    lines = []
    for i in range(0, len(enc), 76):
        line = enc[i:i + 76]
        lines.append(" " + line if line.startswith("%") else line)
    return "\n".join(lines)


def _image_array(img: QImage) -> np.ndarray:
    """A copy of the image's pixels as (h, bytesPerLine) uint8 rows (a copy:
    the QImage may be a temporary, freed once this returns)."""
    h, bpl = img.height(), img.bytesPerLine()
    return np.frombuffer(img.constBits(), np.uint8, count=img.sizeInBytes()).reshape(h, bpl).copy()


def image_samples(img: QImage) -> tuple[str, bytes]:
    """("DeviceGray" | "DeviceRGB", 8-bit samples, rows top to bottom) of
    an image, at its own pixel size: 16-bit grey reduced by Qt's conversion,
    alpha composited onto white, DeviceGray whenever r = g = b everywhere."""
    w, h = img.width(), img.height()
    fmt = img.format()
    if fmt == QImage.Format_Grayscale8:
        return "DeviceGray", _image_array(img)[:, :w].tobytes()
    if fmt == QImage.Format_Grayscale16:
        g8 = img.convertToFormat(QImage.Format_Grayscale8)
        return "DeviceGray", _image_array(g8)[:, :w].tobytes()
    if img.hasAlphaChannel():
        pm = _image_array(img.convertToFormat(QImage.Format_ARGB32_Premultiplied))
        px = pm[:, :w * 4].reshape(h, w, 4).astype(np.int32)
        # Little-endian ARGB32 words: bytes are B, G, R, A. Over white:
        # C * a + 255 * (1 - a) = premultiplied C + 255 - A, exactly.
        a = px[:, :, 3:4]
        rgb = (px[:, :, 2::-1] + 255 - a).clip(0, 255).astype(np.uint8)
    else:
        rgb888 = img.convertToFormat(QImage.Format_RGB888)
        rgb = _image_array(rgb888)[:, :w * 3].reshape(h, w, 3)
    if np.array_equal(rgb[:, :, 0], rgb[:, :, 1]) and np.array_equal(rgb[:, :, 0], rgb[:, :, 2]):
        return "DeviceGray", np.ascontiguousarray(rgb[:, :, 0]).tobytes()
    return "DeviceRGB", np.ascontiguousarray(rgb).tobytes()


_PROLOG = """\
/PysternBlotEPS 24 dict def
PysternBlotEPS begin
/m {moveto} bind def
/l {lineto} bind def
/c {curveto} bind def
/h {closepath} bind def
/q {gsave} bind def
/Q {grestore} bind def
/f {fill} bind def
/f* {eofill} bind def
/S {stroke} bind def
/W {clip newpath} bind def
/W* {eoclip newpath} bind def
/cm {concat} bind def
/w {setlinewidth} bind def
/J {setlinecap} bind def
/j {setlinejoin} bind def
/M {setmiterlimit} bind def
/d {setdash} bind def
/g {setgray} bind def
/rg {setrgbcolor} bind def
end"""

_CAPS = {Qt.FlatCap: 0, Qt.RoundCap: 1, Qt.SquareCap: 2}
_JOINS = {Qt.MiterJoin: 0, Qt.SvgMiterJoin: 0, Qt.RoundJoin: 1, Qt.BevelJoin: 2}


class EpsPaintEngine(QPaintEngine):
    """Turns paint calls into PostScript (see the module docstring)."""

    def __init__(self):
        super().__init__(QPaintEngine.PaintEngineFeature.AllFeatures)
        self._reset()

    # -- state ------------------------------------------------------------

    def _reset(self) -> None:
        self.body: list[str] = []
        self.problem: str | None = None
        self._t = QTransform()
        self._pen = QPen()
        self._brush = QBrush()
        self._opacity = 1.0
        self._composition_ok = True
        self._smooth = False
        self._clips: list[QPainterPath] = []   # device space, intersected
        self._clip_enabled = False

    def _fail(self, message: str) -> None:
        if self.problem is None:
            self.problem = message

    def begin(self, pdev) -> bool:
        self._reset()
        return True

    def end(self) -> bool:
        return True

    def type(self):
        return QPaintEngine.Type.User

    def updateState(self, state) -> None:
        try:
            flags = state.state()
            D = QPaintEngine.DirtyFlag
            # The transform first: a clip set in the same update is mapped
            # with it (as QPdfEngine::updateState does).
            if flags & D.DirtyTransform:
                self._t = QTransform(state.transform())
            if flags & D.DirtyPen:
                self._pen = QPen(state.pen())
            if flags & D.DirtyBrush:
                self._brush = QBrush(state.brush())
            if flags & D.DirtyOpacity:
                self._opacity = float(state.opacity())
            if flags & D.DirtyCompositionMode:
                self._composition_ok = (state.compositionMode()
                                        == QPainter.CompositionMode.CompositionMode_SourceOver)
            if flags & D.DirtyHints:
                self._smooth = bool(state.renderHints() & QPainter.SmoothPixmapTransform)
            if flags & D.DirtyClipPath:
                self._update_clip(state.clipPath(), state.clipOperation())
            if flags & D.DirtyClipRegion:
                path = QPainterPath()
                path.addRegion(state.clipRegion())
                self._update_clip(path, state.clipOperation())
            if flags & D.DirtyClipEnabled:
                self._clip_enabled = bool(state.isClipEnabled())
        except Exception as e:  # noqa: BLE001 - must not cross into C++
            self._fail(f"EPS export failed while reading the painter state: {e}")

    def _update_clip(self, path: QPainterPath, op) -> None:
        if op == Qt.ClipOperation.NoClip:
            self._clip_enabled = False
            self._clips = []
            return
        device = self._t.map(path)
        if op == Qt.ClipOperation.ReplaceClip:
            self._clips = [device]
        else:                                   # IntersectClip
            self._clips.append(device)
        self._clip_enabled = True

    # -- checks -------------------------------------------------------------

    def _check_common(self) -> bool:
        if self._opacity < 1.0:
            self._fail(f"EPS cannot represent semi-transparent drawing (opacity {self._opacity:.2f}). "
                       + _ADVICE)
            return False
        if not self._composition_ok:
            self._fail("EPS cannot represent blend (composition) modes. " + _ADVICE)
            return False
        if not self._t.isAffine():
            self._fail("EPS cannot represent perspective transforms. " + _ADVICE)
            return False
        return self._t.isInvertible()           # a degenerate transform draws nothing

    def _color_ok(self, color: QColor, what: str) -> bool:
        if color.alpha() < 255:
            self._fail(f"EPS cannot represent a semi-transparent {what} "
                       f"(alpha {color.alphaF():.2f}). " + _ADVICE)
            return False
        return True

    def _has_fill(self) -> bool:
        style = self._brush.style()
        if style == Qt.NoBrush:
            return False
        if style != Qt.SolidPattern:
            self._fail(f"EPS export supports solid fills only, not {style.name}. " + _ADVICE)
            return False
        return self._color_ok(self._brush.color(), "fill")

    def _has_stroke(self) -> bool:
        pen = self._pen
        if pen.style() == Qt.NoPen:
            return False
        style = pen.brush().style()
        if style != Qt.SolidPattern:
            self._fail(f"EPS export supports solid lines only, not {style.name}. " + _ADVICE)
            return False
        return self._color_ok(pen.color(), "line")

    # -- emission helpers ------------------------------------------------------

    @staticmethod
    def _path_ops(path: QPainterPath) -> list[str]:
        """moveto / lineto / curveto / closepath of a path, as Qt's PDF
        engine closes subpaths: when the last point is the first."""
        ops: list[str] = []
        n = path.elementCount()
        i = 0
        start = last = None
        Et = QPainterPath.ElementType

        def close_if_needed():
            if start is not None and last is not None and start == last and len(ops) and ops[-1] != "h":
                ops.append("h")

        while i < n:
            e = path.elementAt(i)
            if e.type == Et.MoveToElement:
                close_if_needed()
                start = last = (e.x, e.y)
                ops.append(f"{_n(e.x)} {_n(e.y)} m")
                i += 1
            elif e.type == Et.LineToElement:
                last = (e.x, e.y)
                ops.append(f"{_n(e.x)} {_n(e.y)} l")
                i += 1
            elif e.type == Et.CurveToElement:
                c2 = path.elementAt(i + 1)
                p = path.elementAt(i + 2)
                last = (p.x, p.y)
                ops.append(f"{_n(e.x)} {_n(e.y)} {_n(c2.x)} {_n(c2.y)} {_n(p.x)} {_n(p.y)} c")
                i += 3
            else:                                    # stray CurveToDataElement
                i += 1
        close_if_needed()
        return ops

    @staticmethod
    def _color(color: QColor) -> str:
        c = color.toRgb()
        r, g, b = c.red(), c.green(), c.blue()
        if r == g == b:
            return f"{_n(r / 255)} g"
        return f"{_n(r / 255)} {_n(g / 255)} {_n(b / 255)} rg"

    def _open(self) -> list[str]:
        """gsave, the clip paths (device space), the current transform."""
        out = ["q"]
        if self._clip_enabled:
            for clip in self._clips:
                out += self._path_ops(clip)
                out.append("W*" if clip.fillRule() == Qt.OddEvenFill else "W")
        t = self._t
        if not t.isIdentity():
            out.append(f"[{_m(t.m11())} {_m(t.m12())} {_m(t.m21())} {_m(t.m22())} "
                       f"{_m(t.dx())} {_m(t.dy())}] cm")
        return out

    def _stroke_ops(self) -> list[str]:
        pen = self._pen
        out = [self._color(pen.color())]
        width = pen.widthF()
        cosmetic = pen.isCosmetic() or width == 0
        if cosmetic:
            out.append("pbDev setmatrix")          # width and dashes in device pixels
            width = width if width > 0 else 1.0
        out.append(f"{_n(width)} w {_CAPS.get(pen.capStyle(), 2)} J {_JOINS.get(pen.joinStyle(), 2)} j")
        if pen.joinStyle() in (Qt.MiterJoin, Qt.SvgMiterJoin):
            out.append(f"{_n(max(1.0, pen.miterLimit()))} M")
        if pen.style() not in (Qt.SolidLine, Qt.NoPen):
            unit = width if width > 0 else 1.0
            dashes = " ".join(_n(v * unit) for v in pen.dashPattern())
            out.append(f"[{dashes}] {_n(pen.dashOffset() * unit)} d")
        out.append("S")
        return out

    def _emit_path(self, path: QPainterPath, *, fill: bool = True, stroke: bool = True) -> None:
        if not self._check_common():
            return
        do_fill = fill and self._has_fill()
        do_stroke = stroke and self._has_stroke()
        if self.problem is not None or not (do_fill or do_stroke):
            return
        ops = self._path_ops(path)
        if not ops:
            return
        out = self._open() + ops
        if do_fill:
            op = "f*" if path.fillRule() == Qt.OddEvenFill else "f"
            if do_stroke:
                out += ["q", self._color(self._brush.color()), op, "Q"]
            else:
                out += [self._color(self._brush.color()), op]
        if do_stroke:
            out += self._stroke_ops()
        out.append("Q")
        self.body.append("\n".join(out))

    # -- drawing --------------------------------------------------------------

    def drawPath(self, path) -> None:
        try:
            self._emit_path(QPainterPath(path))
        except Exception as e:  # noqa: BLE001
            self._fail(f"EPS export failed while drawing a path: {e}")

    def drawLines(self, lines, *rest) -> None:
        try:
            path = QPainterPath()
            for line in self._seq(lines):
                ln = QLineF(line)
                path.moveTo(ln.p1())
                path.lineTo(ln.p2())
            self._emit_path(path, fill=False)
        except Exception as e:  # noqa: BLE001
            self._fail(f"EPS export failed while drawing lines: {e}")

    def drawRects(self, rects, *rest) -> None:
        try:
            path = QPainterPath()
            for r in self._seq(rects):
                path.addRect(QRectF(r))
            self._emit_path(path)
        except Exception as e:  # noqa: BLE001
            self._fail(f"EPS export failed while drawing rectangles: {e}")

    def drawPolygon(self, points, *rest) -> None:
        try:
            mode = rest[-1] if rest else QPaintEngine.PolygonDrawMode.OddEvenMode
            pts = [QPointF(p) for p in self._seq(points)]
            if not pts:
                return
            path = QPainterPath()
            path.addPolygon(QPolygonF(pts))
            M = QPaintEngine.PolygonDrawMode
            if mode == M.PolylineMode:
                self._emit_path(path, fill=False)
                return
            path.closeSubpath()
            path.setFillRule(Qt.OddEvenFill if mode == M.OddEvenMode else Qt.WindingFill)
            self._emit_path(path)
        except Exception as e:  # noqa: BLE001
            self._fail(f"EPS export failed while drawing a polygon: {e}")

    def drawEllipse(self, rect) -> None:
        try:
            path = QPainterPath()
            path.addEllipse(QRectF(rect))
            self._emit_path(path)
        except Exception as e:  # noqa: BLE001
            self._fail(f"EPS export failed while drawing an ellipse: {e}")

    def drawPoints(self, points, *rest) -> None:
        # Qt's default draws each point as a short line (drawLines).
        try:
            super().drawPoints(points, *rest)
        except Exception as e:  # noqa: BLE001
            self._fail(f"EPS export failed while drawing points: {e}")

    def drawTextItem(self, p, text_item) -> None:
        # Qt's default: each text run becomes one filled drawPath of its
        # glyph outlines (pen NoPen, brush = the text colour).
        try:
            super().drawTextItem(p, text_item)
        except Exception as e:  # noqa: BLE001
            self._fail(f"EPS export failed while drawing text: {e}")

    def drawPixmap(self, r, pm, sr) -> None:
        try:
            self._emit_image(QRectF(r), pm.toImage(), QRectF(sr))
        except Exception as e:  # noqa: BLE001
            self._fail(f"EPS export failed while drawing an image: {e}")

    def drawImage(self, r, image, sr, flags=None) -> None:
        try:
            self._emit_image(QRectF(r), QImage(image), QRectF(sr))
        except Exception as e:  # noqa: BLE001
            self._fail(f"EPS export failed while drawing an image: {e}")

    def drawTiledPixmap(self, r, pm, p) -> None:
        self._fail("EPS export does not support tiled images. " + _ADVICE)

    @staticmethod
    def _seq(arg):
        if isinstance(arg, (list, tuple)):
            return list(arg)
        return [arg]

    def _emit_image(self, r: QRectF, img: QImage, sr: QRectF) -> None:
        if not self._check_common() or self.problem is not None:
            return
        if img.isNull() or r.isEmpty() or sr.isEmpty():
            return
        w, h = img.width(), img.height()
        space, samples = image_samples(img)
        sx, sy = r.width() / sr.width(), r.height() / sr.height()
        out = self._open()
        full = QRectF(0, 0, w, h)
        if sr != full:
            out.append(f"{_n(r.x())} {_n(r.y())} {_n(r.width())} {_n(r.height())} rectclip")
        ox, oy = r.x() - sr.x() * sx, r.y() - sr.y() * sy
        out.append(f"{_m(ox)} {_m(oy)} translate {_m(w * sx)} {_m(h * sy)} scale")
        out.append(f"/{space} setcolorspace")
        decode = "[0 1]" if space == "DeviceGray" else "[0 1 0 1 0 1]"
        out.append(f"<< /ImageType 1 /Width {w} /Height {h} /BitsPerComponent 8 "
                   f"/Decode {decode} /Interpolate {'true' if self._smooth else 'false'}")
        out.append(f"   /ImageMatrix [{w} 0 0 {h} 0 0]")
        out.append("   /DataSource currentfile /ASCII85Decode filter /FlateDecode filter")
        out.append(">> image")
        out.append(_ascii85(zlib.compress(samples, 6)))
        out.append("Q")
        self.body.append("\n".join(out))


class EpsPaintDevice(QPaintDevice):
    """A page of width_pt x height_pt points, painted at `resolution` dpi
    (device pixels, y down). Paint it with a QPainter, then write()."""

    def __init__(self, width_pt: float, height_pt: float, resolution: int = DEFAULT_RESOLUTION):
        super().__init__()
        self.width_pt = float(width_pt)
        self.height_pt = float(height_pt)
        self.resolution = int(resolution)
        self._engine = EpsPaintEngine()          # kept referenced from Python

    def paintEngine(self):
        return self._engine

    def metric(self, m):
        M = QPaintDevice.PaintDeviceMetric
        px = self.resolution / 72.0
        table = {
            M.PdmWidth: max(1, math.ceil(self.width_pt * px - 1e-9)),
            M.PdmHeight: max(1, math.ceil(self.height_pt * px - 1e-9)),
            M.PdmWidthMM: round(self.width_pt * 25.4 / 72.0),
            M.PdmHeightMM: round(self.height_pt * 25.4 / 72.0),
            M.PdmDpiX: self.resolution,
            M.PdmDpiY: self.resolution,
            M.PdmPhysicalDpiX: self.resolution,
            M.PdmPhysicalDpiY: self.resolution,
            M.PdmDepth: 32,
            M.PdmNumColors: 0x7FFFFFFF,
            M.PdmDevicePixelRatio: 1,
            M.PdmDevicePixelRatioScaled: int(QPaintDevice.devicePixelRatioFScale()),
        }
        if m in table:
            return table[m]
        return super().metric(m)

    @property
    def problem(self) -> str | None:
        return self._engine.problem

    def eps_text(self, *, title: str, creator: str, created: datetime | None = None) -> str:
        """The EPS document. Raises EpsUnsupportedError if the drawing used
        something EPS cannot represent."""
        if self._engine.problem is not None:
            raise EpsUnsupportedError(self._engine.problem)
        when = (created or datetime.now().astimezone()).isoformat(timespec="seconds")
        k = 72.0 / self.resolution
        head = [
            "%!PS-Adobe-3.0 EPSF-3.0",
            f"%%BoundingBox: 0 0 {math.ceil(self.width_pt - 1e-9)} {math.ceil(self.height_pt - 1e-9)}",
            f"%%HiResBoundingBox: 0 0 {self.width_pt:.6f} {self.height_pt:.6f}",
            f"%%Creator: {_ps_text(creator)[1:-1]}",
            f"%%Title: {_ps_text(title)}",
            f"%%CreationDate: {when}",
            "%%DocumentData: Clean7Bit",
            "%%LanguageLevel: 3",
            "%%Pages: 1",
            "%%EndComments",
            "%%BeginProlog",
            _PROLOG,
            "%%EndProlog",
            "%%BeginSetup",
            "%%EndSetup",
            "%%Page: 1 1",
            "PysternBlotEPS begin",
            "gsave",
            f"[{_m(k)} 0 0 {_m(-k)} 0 {_m(self.height_pt)}] concat",
            "/pbDev matrix currentmatrix def",
        ]
        tail = ["grestore", "end", "showpage", "%%Trailer", "%%EOF"]
        return "\n".join(head + self._engine.body + tail) + "\n"

    def write(self, path, *, title: str, creator: str) -> None:
        """Write the EPS to path through a temp file in the same folder
        (replaced atomically). Raises EpsUnsupportedError (nothing written)
        or OSError."""
        text = self.eps_text(title=title, creator=creator)
        target = Path(path)
        tmp = target.parent / f".{target.name}.eps.part"
        try:
            with open(tmp, "w", encoding="ascii", newline="\n") as fh:
                fh.write(text)
            os.replace(tmp, target)
        finally:
            try:
                os.unlink(tmp)
            except OSError:
                pass
