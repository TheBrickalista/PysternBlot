# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, version 3 of the License.

"""The experiment sheet: one A4 portrait PDF for the project's lab book.

Per gel, the gel mock-up (drawn by the Gels page's own painter,
ui.gel_mockup.paint_gel), the lane table, the blots and channels it was
used for with their lane ranges and Methods data; then the blots without a
gel, the method presets and, only when asked, the notes. The content is
lab_book_exports.sheet_blocks (Qt-free); this module only draws it, with
the text flow of the Blot transparency pages."""

from __future__ import annotations

from datetime import tzinfo
from pathlib import Path

from PySide6.QtCore import QMarginsF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFontMetrics,
    QFontMetricsF,
    QPageLayout,
    QPageSize,
    QPdfWriter,
    QPen,
)

from . import gel_layout
from .lab_book_exports import Block, mockup_brackets, mockup_lanes, sheet_blocks
from .models import Project
from .transparency import MARGIN_PT, _begin, _Page
from .ui.gel_mockup import paint_gel

_CELL_PAD = 3.0


class _Sheet:
    def __init__(self, writer: QPdfWriter, painter, family: str):
        self.writer, self.p, self.family = writer, painter, family
        size = writer.pageLayout().fullRectPoints()
        self.width, self.height = float(size.width()), float(size.height())
        self.pages = 1
        self.page = _Page(painter, writer, self.width, self.height, family=family)
        self.bottom = self.height - MARGIN_PT
        self.fonts = {"title": self.page.font(18.0, bold=True), "h2": self.page.font(12.0, bold=True),
                      "h3": self.page.font(9.5, bold=True), "text": self.page.font(9.0),
                      "small": self.page.font(8.0), "cell": self.page.font(7.5),
                      "head": self.page.font(7.5, bold=True)}

    @property
    def avail(self) -> float:
        return self.page.right - self.page.left

    def new_page(self) -> None:
        self.writer.newPage()
        self.pages += 1
        self.page = _Page(self.p, self.writer, self.width, self.height, family=self.family)

    def fits(self, h: float) -> bool:
        return self.page.y + h <= self.bottom

    def text(self, kind: str, text: str) -> None:
        font = self.fonts[kind]
        h = self.page.text_height(text, font, self.avail)
        if not self.fits(h) and self.page.y > MARGIN_PT:
            self.new_page()
        gap = {"title": 10.0, "h2": 6.0, "h3": 4.0}.get(kind, 2.0)
        self.page.line(text, font, gap=gap)

    def mockup(self, project: Project, gel) -> None:
        lay = gel_layout.layout(max(1, len(gel.lanes)), self.avail, mockup_brackets(project, gel))
        if not self.fits(lay.height):
            self.new_page()
        font = self.fonts["small"]
        self.p.save()
        self.p.translate(self.page.left, self.page.y)
        self.p.setFont(font)
        paint_gel(self.p, lay, mockup_lanes(gel), QFontMetrics(font, self.writer))
        self.p.restore()
        self.page.y += lay.height + 6

    def table(self, header: list[str], rows: list[list[str]]) -> None:
        font, bold = self.fonts["cell"], self.fonts["head"]
        fm, fmb = QFontMetricsF(font, self.writer), QFontMetricsF(bold, self.writer)
        widths = []
        for i, h in enumerate(header):
            natural = max([fmb.horizontalAdvance(h)]
                          + [fm.horizontalAdvance(r[i]) for r in rows if i < len(r)])
            widths.append(min(natural, 160.0) + 2 * _CELL_PAD)
        total = sum(widths)
        if total > self.avail:
            widths = [w * self.avail / total for w in widths]

        def height(cells, f) -> float:
            return max(self.page.text_height(c, f, w - 2 * _CELL_PAD)
                       for c, w in zip(cells, widths)) + 2 * _CELL_PAD

        def draw(cells, f, fill: str | None) -> None:
            h = height(cells, f)
            x = self.page.left
            for c, w in zip(cells, widths):
                rect = QRectF(x, self.page.y, w, h)
                self.p.setPen(QPen(QColor("#9ca3af"), 0.5))
                self.p.setBrush(QColor(fill) if fill else Qt.NoBrush)
                self.p.drawRect(rect)
                self.page.draw(c, f, x=x + _CELL_PAD, y=self.page.y + _CELL_PAD,
                               width=w - 2 * _CELL_PAD)
                x += w
            self.page.y += h

        if not self.fits(height(header, bold) + (height(rows[0], font) if rows else 0)):
            self.new_page()
        draw(header, bold, "#f3f4f6")
        for row in rows:
            if not self.fits(height(row, font)):
                self.new_page()
                draw(header, bold, "#f3f4f6")
            draw(row, font, None)
        self.page.y += 8


def write_experiment_sheet_pdf(path: str | Path, project: Project, *, version: str,
                               exported_utc: str, include_notes: bool = False,
                               tz: tzinfo | None = None, workspace=None) -> int:
    """Write the sheet; return its page count. OSError if the file cannot
    be written; ValueError without a lab book."""
    if project.lab_book is None:
        raise ValueError("This project has no lab book.")
    blocks: list[Block] = sheet_blocks(project, version=version, exported_utc=exported_utc,
                                       include_notes=include_notes, tz=tz,
                                       workspace=workspace)
    writer = QPdfWriter(str(path))
    writer.setPageSize(QPageSize(QPageSize.A4))
    writer.setPageOrientation(QPageLayout.Portrait)
    writer.setPageMargins(QMarginsF(0, 0, 0, 0))
    writer.setResolution(72)
    writer.setTitle(f"Experiment sheet — {project.project.name or project.project.id}")
    writer.setCreator(f"PysternBlot {version}")
    painter = _begin(writer, path, "PDF")
    try:
        sheet = _Sheet(writer, painter, project.panel.style.font_family)
        for block in blocks:
            if block.kind == "page":
                sheet.new_page()
            elif block.kind == "gap":
                sheet.page.y += 8
            elif block.kind == "mockup":
                sheet.mockup(project, block.gel)
            elif block.kind == "table":
                sheet.table(block.header, block.rows)
            else:
                sheet.text(block.kind, block.text)
    finally:
        painter.end()
    return sheet.pages
