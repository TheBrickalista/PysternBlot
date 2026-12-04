# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only

"""Shared fixtures for the canvas / true-size tests (not a test module).

- rich_window(): a MainWindow on a temporary workspace with one ECL blot
  that has an overlay ladder (three bands, labels shown), a protein label
  and a two-row legend: every kind of text and line the figure draws.
- nature_canvas() / custom_canvas(): a canvas (page + panel) from the
  bundled journal presets, or a custom page.
- PDF content-stream reading without poppler: effective text sizes
  (Tf x current matrix) and stroke widths (w x current matrix), in pt.
"""

from __future__ import annotations

import math
import re
import sys
import zlib
from pathlib import Path
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

from pysternblot.journal_presets import load_catalog
from pysternblot.models import Canvas, CanvasPreset, LegendRow, LegendSettings, ProteinLabel
from pysternblot.ui import export_mixin as export_mixin_module

from test_licor_marker_channels import _project, _write_asset
from test_render_ladder import _ecl_blot
from test_source_export import _make_main_window


def qapp_instance():
    return QApplication.instance() or QApplication(sys.argv)


def rich_project(ws_root: Path):
    blot = _ecl_blot(_write_asset(ws_root, 30000))
    blot.protein_label = ProteinLabel(text="Actin")
    project = _project(blot)
    project.panel.legend = LegendSettings(upper_rows=[
        LegendRow(left="Cond.", cells=["Ctrl", "Drug"], right="Time", cell_groups=[1, 2]),
        LegendRow(cells=["a", "b", "c", "d"], cell_groups=[1, 1, 2, 2]),
    ])
    return project


def rich_window(tmp_path: Path):
    ws_root = tmp_path / "ws"
    project = rich_project(ws_root)
    win = _make_main_window(tmp_path, project)
    win.active_blot_id = project.panel.blots[0].id
    win.workspace.save_project(project)
    return win, project


def nature_canvas(name: str = "Nature double column", panel_width_mm: float | None = None,
                  panel_height_mm: float | None = None, **preset_overrides) -> Canvas:
    """A canvas on a preset's page (its width x maximum height); the panel
    full page width by default, fit to content unless panel_height_mm."""
    entry = load_catalog().get(name)
    snap = entry.snapshot()
    if preset_overrides:
        snap = CanvasPreset(**{**snap.model_dump(), **preset_overrides})
    return Canvas(preset=snap, page_width_mm=entry.width_mm, page_height_mm=entry.max_height_mm,
                  panel_width_mm=entry.width_mm if panel_width_mm is None else panel_width_mm,
                  panel_height_mm=panel_height_mm)


def custom_canvas(page_w: float, page_h: float, panel_w: float | None = None,
                  panel_h: float | None = None) -> Canvas:
    return Canvas(page_width_mm=page_w, page_height_mm=page_h,
                  panel_width_mm=page_w if panel_w is None else panel_w, panel_height_mm=panel_h)


def export(win, method: str, dest: Path):
    """Run an export handler headless; returns the QMessageBox mocks
    (information, critical, warning)."""
    with patch.object(export_mixin_module.QFileDialog, "getSaveFileName",
                      return_value=(str(dest), "")), \
         patch.object(export_mixin_module.QMessageBox, "information") as info, \
         patch.object(export_mixin_module.QMessageBox, "critical") as critical, \
         patch.object(export_mixin_module.QMessageBox, "warning") as warning:
        getattr(win, method)()
    return info, critical, warning


# ---------------------------------------------------------------------------
# PDF reading (Qt writes object dictionaries uncompressed; streams are Flate)
# ---------------------------------------------------------------------------

def content_streams(pdf: bytes) -> list[bytes]:
    out = []
    for m in re.finditer(rb"<<(?:[^<>]|<<[^<>]*>>)*>>\s*stream\r?\n", pdf):
        d = m.group(0)
        if re.search(rb"/Subtype\s*/Image\b", d) or b"/Length1" in d:
            continue
        end = pdf.index(b"endstream", m.end())
        raw = pdf[m.end():end]
        try:
            out.append(zlib.decompress(raw) if b"FlateDecode" in d else raw)
        except zlib.error:
            continue
    return out


_TOKEN = re.compile(rb"/[^\s/\[\]()<>]+|[-+]?\d*\.?\d+|[A-Za-z'\"*]+")


def _mul(a, b):
    a0, a1, a2, a3, a4, a5 = a
    b0, b1, b2, b3, b4, b5 = b
    return (a0 * b0 + a1 * b2, a0 * b1 + a1 * b3, a2 * b0 + a3 * b2, a2 * b1 + a3 * b3,
            a4 * b0 + a5 * b2 + b4, a4 * b1 + a5 * b3 + b5)


def _scale(m) -> float:
    return math.sqrt(abs(m[0] * m[3] - m[1] * m[2]))


def effective_sizes(pdf: bytes) -> tuple[list[float], list[float], list[tuple[float, ...]]]:
    """(text sizes, stroke widths, image matrices) in pt: each Tf times the
    scale of the current transformation and text matrices, the line width
    (w times the CTM scale when set) of every stroked path, and the CTM of
    every image drawn (Do). A pen width set but never stroked (Qt sets one
    before text) is not counted."""
    texts, widths, images = [], [], []
    for stream in content_streams(pdf):
        ctm = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
        stack = []
        nums: list[float] = []
        tm_scale = 1.0
        font_size = None
        width = None
        width_stack = []
        for tok in _TOKEN.findall(stream):
            if re.fullmatch(rb"[-+]?\d*\.?\d+", tok):
                nums.append(float(tok))
                continue
            if tok == b"q":
                stack.append(ctm)
                width_stack.append(width)
            elif tok == b"Q":
                ctm = stack.pop() if stack else ctm
                width = width_stack.pop() if width_stack else width
            elif tok == b"cm" and len(nums) >= 6:
                ctm = _mul(tuple(nums[-6:]), ctm)
            elif tok == b"Tm" and len(nums) >= 6:
                tm_scale = _scale(tuple(nums[-6:]))
            elif tok == b"BT":
                tm_scale = 1.0
            elif tok == b"Tf" and nums:
                font_size = nums[-1]
            elif tok in (b"Tj", b"TJ") and font_size is not None:
                texts.append(round(font_size * tm_scale * _scale(ctm), 3))
            elif tok == b"w" and nums:
                width = round(nums[-1] * _scale(ctm), 4)
            elif tok in (b"S", b"s", b"B", b"b", b"B*", b"b*") and width is not None:
                widths.append(width)
            elif tok == b"Do":
                images.append(ctm)
            if not tok.startswith(b"/"):
                nums = []
    return texts, widths, images


def box(pdf: bytes, name: bytes) -> list[tuple[float, ...]]:
    return [tuple(float(v) for v in m.group(1).split())
            for m in re.finditer(b"/" + name + rb"\s*\[([^\]]*)\]", pdf)]


def xref_is_valid(pdf: bytes) -> bool:
    """Every in-use cross-reference entry points at the start of its object."""
    m = re.search(rb"xref\s+(\d+)\s+(\d+)\s+((?:\d{10} \d{5} [nf]\s*)+)", pdf)
    if not m:
        return False
    first = int(m.group(1))
    for i, entry in enumerate(re.findall(rb"(\d{10}) (\d{5}) ([nf])", m.group(3))):
        offset, _gen, kind = entry
        if kind == b"n":
            num = first + i
            if not pdf[int(offset):].startswith(b"%d 0 obj" % num):
                return False
    return True
