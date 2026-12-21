# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, version 3 of the License.

"""GelMockup: a drawing of one gel's wells, for the Gels page.

Lane numbers above the wells, each well's sample label (elided), ladder
lanes with marker ticks, empty lanes hatched, and one bracket per linked
blot or channel under the wells. Click selects a lane, shift-click a run
(for fill down); Left/Right move, Shift+Left/Right extend, Enter asks to
edit the lane. Dragging a bracket end moves it; range_changed is emitted
once, at release. The layout maths is in gel_layout.py (Qt-free)."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from .. import gel_layout


def paint_gel(p: QPainter, lay: gel_layout.GelLayout, lanes: list[dict[str, Any]],
              fm: QFontMetrics, *, selected=(), current: int = 0, focused: bool = False) -> None:
    """Draw the wells, labels and brackets of lay with painter p (the
    widget, and the experiment sheet's PDF): the same look everywhere."""
    for n, (well, (cx, cy)) in enumerate(zip(lay.wells, lay.numbers, strict=True), start=1):
        lane = lanes[n - 1] if n - 1 < len(lanes) else {}
        p.setPen(QColor("#374151"))
        p.drawText(QRectF(cx - lay.lane_w / 2, cy - 8, lay.lane_w, 16), Qt.AlignCenter, str(n))
        rect = QRectF(well.x, well.y, well.w, well.h)
        chosen = n in selected
        p.setBrush(QColor("#dbeafe") if chosen else QColor("#ffffff"))
        p.setPen(QPen(QColor("#2563eb") if n == current and focused
                      else QColor("#6b7280"), 2 if chosen else 1))
        p.drawRect(rect)
        if lane.get("empty"):
            p.setBrush(QBrush(QColor("#d1d5db"), Qt.BDiagPattern))
            p.setPen(Qt.NoPen)
            p.drawRect(rect.adjusted(1, 1, -1, -1))
        if lane.get("ladder"):
            p.setPen(QPen(QColor("#111827"), 1))
            for k in range(1, 6):
                y = well.y + well.h * k / 6
                p.drawLine(int(well.x + 3), int(y), int(well.x + well.w / 2), int(y))
        label = fm.elidedText(lane.get("label", ""), Qt.ElideRight, int(well.w - 4))
        p.setPen(QColor("#111827"))
        p.drawText(rect.adjusted(2, 2, -2, -2), Qt.AlignHCenter | Qt.AlignBottom, label)
    for b in lay.brackets:
        p.setPen(QPen(QColor("#7c3aed"), 2))
        y = b.y - 4
        p.drawLine(int(b.x0), int(y), int(b.x1), int(y))
        p.drawLine(int(b.x0), int(y - 5), int(b.x0), int(y))
        p.drawLine(int(b.x1), int(y - 5), int(b.x1), int(y))
        text = fm.elidedText(f"{b.label}: lanes {b.first}–{b.last}", Qt.ElideRight,
                             int(max(20, b.x1 - b.x0)))
        p.drawText(QRectF(b.x0, y, b.x1 - b.x0, 14), Qt.AlignHCenter | Qt.AlignTop, text)


class GelMockup(QWidget):
    selection_changed = Signal()          # selected_lanes() / current_lane()
    range_changed = Signal(object, int, int)   # bracket key, first, last (at release)
    lane_activated = Signal(int)          # Enter on a lane

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._lanes: list[dict[str, Any]] = []
        self._brackets: list[tuple[Any, str, int, int]] = []
        self._editable = False
        self._current = 1
        self._anchor = 1
        self._selected: list[int] = []
        self._drag: tuple[int, str] | None = None
        self._drag_range: tuple[int, int] | None = None
        self._layout = gel_layout.layout(1, 600)

    # ------------------------------------------------------------------
    def set_data(self, lanes: list[dict[str, Any]], brackets: list[tuple[Any, str, int, int]],
                 editable: bool) -> None:
        """lanes: {"label": str, "ladder": bool, "empty": bool} per lane;
        brackets: (key, label, first, last)."""
        self._lanes = lanes
        self._brackets = list(brackets)
        self._editable = editable
        self._drag = self._drag_range = None
        n = max(1, len(lanes))
        self._current = max(1, min(self._current, n))
        self._selected = [x for x in self._selected if x <= n] or [self._current]
        self._relayout()

    def set_editable(self, editable: bool) -> None:
        self._editable = editable
        self._drag = self._drag_range = None
        self.update()

    def layout_data(self) -> gel_layout.GelLayout:
        return self._layout

    def current_lane(self) -> int:
        return self._current

    def selected_lanes(self) -> list[int]:
        return sorted(self._selected)

    def select(self, lane: int, extend: bool = False) -> None:
        n = max(1, len(self._lanes))
        lane = max(1, min(lane, n))
        if extend:
            lo, hi = sorted((self._anchor, lane))
            self._selected = list(range(lo, hi + 1))
        else:
            self._anchor = lane
            self._selected = [lane]
        self._current = lane
        self.update()
        self.selection_changed.emit()

    # ------------------------------------------------------------------
    def _relayout(self) -> None:
        brackets = list(self._brackets)
        if self._drag is not None and self._drag_range is not None:
            i = self._drag[0]
            key, label, _f, _l = brackets[i]
            brackets[i] = (key, label, *self._drag_range)
        self._layout = gel_layout.layout(max(1, len(self._lanes)), max(200, self.width()),
                                         brackets)
        self.setFixedHeight(int(self._layout.height))
        self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._relayout()

    def sizeHint(self) -> QSize:
        return QSize(int(self._layout.width), int(self._layout.height))

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        paint_gel(p, self._layout, self._lanes, QFontMetrics(self.font()),
                  selected=self._selected, current=self._current, focused=self.hasFocus())
        p.end()

    # ------------------------------------------------------------------
    def mousePressEvent(self, event):
        x, y = event.position().x(), event.position().y()
        if self._editable:
            hit = gel_layout.bracket_end_at(self._layout, x, y)
            if hit is not None:
                i = hit[0]
                self._drag = hit
                self._drag_range = (self._brackets[i][2], self._brackets[i][3])
                return
        lane = gel_layout.lane_at(self._layout, x, y)
        if lane is not None:
            self.setFocus()
            self.select(lane, extend=bool(event.modifiers() & Qt.ShiftModifier))

    def mouseMoveEvent(self, event):
        if self._drag is None:
            return
        i, end = self._drag
        _key, _label, first, last = self._brackets[i]
        lane = gel_layout.lane_for_x(self._layout, event.position().x())
        self._drag_range = gel_layout.dragged_range(first, last, end, lane)
        self._relayout()

    def mouseReleaseEvent(self, _event):
        if self._drag is None:
            return
        i, _end = self._drag
        key, _label, first, last = self._brackets[i]
        new = self._drag_range
        self._drag = self._drag_range = None
        self._relayout()
        if new is not None and new != (first, last):
            self.range_changed.emit(key, *new)

    def keyPressEvent(self, event):
        key = event.key()
        extend = bool(event.modifiers() & Qt.ShiftModifier)
        if key in (Qt.Key_Left, Qt.Key_Right):
            self.select(self._current + (1 if key == Qt.Key_Right else -1), extend=extend)
        elif key in (Qt.Key_Return, Qt.Key_Enter):
            self.lane_activated.emit(self._current)
        else:
            super().keyPressEvent(event)
