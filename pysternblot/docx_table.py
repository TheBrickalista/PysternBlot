# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, version 3 of the License.

"""A Word document holding one table, written with the standard library.

A .docx is a ZIP of WordprocessingML parts. Three are enough for Word and
LibreOffice: [Content_Types].xml, _rels/.rels and word/document.xml. The
table's look (borders, bold cells, column spans) is set inline, so no
styles part is needed. Qt-free; no dependency.

Text is escaped with xml.sax.saxutils.escape; characters XML 1.0 cannot
carry (control characters other than tab and newline) are dropped; a
newline in a cell becomes a line break.
"""

from __future__ import annotations

import re
import zipfile
from dataclasses import dataclass
from pathlib import Path
from xml.sax.saxutils import escape

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"

CONTENT_TYPES = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" '
    'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Override PartName="/word/document.xml" ContentType="application/'
    'vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
    '</Types>')

RELS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
    'relationships/officeDocument" Target="word/document.xml"/>'
    '</Relationships>')

MEMBERS = ("[Content_Types].xml", "_rels/.rels", "word/document.xml")

# A4 in twentieths of a point; 1.5 cm margins.
_A4_SHORT, _A4_LONG, _MARGIN = 11906, 16838, 850
_FIXED_TIME = (1980, 1, 1, 0, 0, 0)   # ZIP member dates: same bytes for the same content
_INVALID_XML = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f￾￿]")


@dataclass(frozen=True)
class Cell:
    text: str = ""
    span: int = 1          # columns this cell covers
    bold: bool = False


def _clean(text: str) -> str:
    return _INVALID_XML.sub("", str(text).replace("\r\n", "\n").replace("\r", "\n"))


def _runs(text: str, bold: bool) -> str:
    rpr = "<w:rPr><w:b/></w:rPr>" if bold else ""
    parts = []
    for i, line in enumerate(_clean(text).split("\n")):
        if i:
            parts.append(f"<w:r>{rpr}<w:br/></w:r>")
        if line:
            parts.append(f'<w:r>{rpr}<w:t xml:space="preserve">{escape(line)}</w:t></w:r>')
    return "".join(parts)


def _cell(cell: Cell, width: int) -> str:
    span = f'<w:gridSpan w:val="{cell.span}"/>' if cell.span > 1 else ""
    return (f'<w:tc><w:tcPr><w:tcW w:w="{width * cell.span}" w:type="dxa"/>{span}</w:tcPr>'
            f"<w:p>{_runs(cell.text, cell.bold)}</w:p></w:tc>")


def document_xml(rows: list[list[Cell | str]], n_cols: int, *, landscape: bool = True) -> str:
    """word/document.xml: one table of n_cols columns. Each row's cells
    (str or Cell) must span exactly n_cols columns."""
    page_w, page_h = (_A4_LONG, _A4_SHORT) if landscape else (_A4_SHORT, _A4_LONG)
    col_w = (page_w - 2 * _MARGIN) // n_cols
    border = "".join(f'<w:{side} w:val="single" w:sz="4" w:space="0" w:color="808080"/>'
                     for side in ("top", "left", "bottom", "right", "insideH", "insideV"))
    out = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n',
        f'<w:document xmlns:w="{W_NS}" xmlns:r="{R_NS}"><w:body>',
        (f'<w:tbl><w:tblPr><w:tblW w:w="{col_w * n_cols}" w:type="dxa"/>'
         f'<w:tblBorders>{border}</w:tblBorders><w:tblLayout w:type="fixed"/></w:tblPr>'),
        "<w:tblGrid>" + f'<w:gridCol w:w="{col_w}"/>' * n_cols + "</w:tblGrid>",
    ]
    for row in rows:
        cells = [c if isinstance(c, Cell) else Cell(str(c)) for c in row]
        if sum(c.span for c in cells) != n_cols:
            raise ValueError(f"A row spans {sum(c.span for c in cells)} columns, not {n_cols}.")
        out.append("<w:tr>" + "".join(_cell(c, col_w) for c in cells) + "</w:tr>")
    orient = ' w:orient="landscape"' if landscape else ""
    out.append(
        "</w:tbl><w:p/>"
        f'<w:sectPr><w:pgSz w:w="{page_w}" w:h="{page_h}"{orient}/>'
        f'<w:pgMar w:top="{_MARGIN}" w:right="{_MARGIN}" w:bottom="{_MARGIN}" '
        f'w:left="{_MARGIN}" w:header="0" w:footer="0" w:gutter="0"/></w:sectPr>'
        "</w:body></w:document>")
    return "".join(out)


def write_docx_table(path: str | Path, rows: list[list[Cell | str]], n_cols: int, *,
                     landscape: bool = True) -> None:
    """Write the .docx; OSError if it cannot be written."""
    parts = {"[Content_Types].xml": CONTENT_TYPES, "_rels/.rels": RELS,
             "word/document.xml": document_xml(rows, n_cols, landscape=landscape)}
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name in MEMBERS:
            info = zipfile.ZipInfo(name, date_time=_FIXED_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, parts[name].encode("utf-8"))
