# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only

"""The text of the original-data pages for fixed fixtures (row footers,
cover lines, OnPages, README and instructions), as one JSON-able dict.

tests/data/lab_book_pages_golden.json holds it as 1.5.0's functions gave it
(written before the lab book reached the pages); test_lab_book_pages checks
that projects without a lab book, and option A ("figure_legend"), still
give exactly that. **kw (e.g. loading_order=...) is passed to the
functions only when given, so the same builder runs on the old code."""

from __future__ import annotations

import itertools
from pathlib import Path

import test_blot_transparency as tb

from pysternblot.integrity import build_integrity_report
from pysternblot.journal_instructions import (
    NOT_TIFF_TEXT,
    OnPages,
    ReadmeRow,
    WrittenFile,
    instructions_text,
    readme_text,
)
from pysternblot.journal_source_data import load_catalog
from pysternblot.storage import Workspace
from pysternblot.transparency import (
    _cover_lines,
    excluded_items,
    figure_rows,
    row_footer,
)

GOLDEN = Path(__file__).resolve().parent / "data" / "lab_book_pages_golden.json"


def mixed_project(root: Path):
    ws = Workspace(root=root / "ws")
    ws.ensure()
    project, _shas = tb._mixed(ws)
    project.panel.figure_reference = "Fig. 2B"
    return ws, project


def page_texts(ws, project, **kw) -> dict:
    report = build_integrity_report(project, ws)
    rows = figure_rows(project, report)
    out = {"row_footer": [[list(line) for line in row_footer(row, **kw)] for row in rows]}
    out["cover"] = [list(line) for line in _cover_lines(
        report, rows, excluded_items(project), "Fig. 2B", "r.json", "a" * 64,
        tb.EXPORTED_UTC, [2], 1, **kw)]
    out["on_pages"] = [OnPages(markers=m, lane_labels=lane, capture=c).text()
                       for m, lane, c in itertools.product(("all", "some", "none"), (True, False),
                                                           ("all", "some", "none"))]
    readme_rows = [ReadmeRow(
        number=row.number, total=row.total, name=f"western row {row.number}",
        header="Protein: GAPDH · Antibody: anti-GAPDH · Modality: ECL",
        source_name="Chemi_16.tif",
        crop=next(t for _s, t in row_footer(row, **kw) if t.startswith("Crop")),
        capture=None,
        files=(WrittenFile("western.png", f"source file ({NOT_TIFF_TEXT})", "a" * 64),))
        for row in rows]
    on_pages = OnPages(markers="some", lane_labels=True, capture="none")
    out["readme"] = readme_text(figure_reference="Fig. 2B", version="1.5.0",
                                exported_utc=tb.EXPORTED_UTC, rows=readme_rows,
                                on_pages=on_pages)
    files = [WrittenFile("Fig2B_blot_transparency.pdf", "Blot transparency PDF", "b" * 64)]
    out["instructions"] = {
        p.id: instructions_text(p, figure_reference="Fig. 2B", final_name="Figure 2",
                                version="1.5.0", exported_utc=tb.EXPORTED_UTC, files=files,
                                size_bytes=3_900_000, on_pages=on_pages,
                                panel_folder="2B" if p.delivery == "figure_zip_panels" else None)
        for p in load_catalog().profiles}
    return out
