# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only

"""
Text at its true point size, for every project (canvas or not).

Before: QFont(family, int(pt)) truncated 8.5 pt to 8, and Qt converted
points to scene units with the screen's logical DPI, so a 9 pt style
printed 9 pt on macOS (72 dpi) and 12 pt on Windows / Linux / offscreen
(96 dpi). Now (render.add_text):
  - a text of N pt is N scene units = N pt in the PDF, whatever the DPI:
    the figure, the Original Image view and the legend zone are identical
    at QT_FONT_DPI 72, 96 and 120 (subprocesses), i.e. what macOS drew;
  - fractional sizes are kept (8.5 stays 8.5);
  - the PDF stays live, embedded TrueType text.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QGraphicsScene, QGraphicsTextItem

from pysternblot.render import (
    FRACTIONAL_TEXT_SCALE,
    add_text,
    build_panel_scene,
    effective_pt,
    text_size,
)

from _canvas_fixtures import effective_sizes, export, qapp_instance, rich_window


@pytest.fixture(scope="session")
def qapp():
    return qapp_instance()


def test_whole_size_is_its_pixel_size(qapp):
    scene = QGraphicsScene()
    item = add_text(scene, "Actin", "Arial", 9)
    assert item.font().pixelSize() == 9
    assert item.scale() == 1.0
    assert effective_pt(item) == 9.0


def test_fractional_size_is_kept(qapp):
    scene = QGraphicsScene()
    item = add_text(scene, "Actin", "Arial", 8.5)
    assert item.font().pixelSize() == int(8.5 * FRACTIONAL_TEXT_SCALE)
    assert item.scale() == pytest.approx(1 / FRACTIONAL_TEXT_SCALE)
    assert effective_pt(item) == pytest.approx(8.5)
    whole = add_text(scene, "Actin", "Arial", 9)
    w85, h85 = text_size(item)
    w9, h9 = text_size(whole)
    assert w85 < w9 and h85 < h9 and h85 > 0.8 * h9      # scaled back to scene units


def test_document_margin_is_in_scene_units(qapp):
    scene = QGraphicsScene()
    default = add_text(scene, "Ag", "Arial", 8.5)
    tight = add_text(scene, "Ag", "Arial", 8.5, doc_margin=0.0)
    assert text_size(default)[1] - text_size(tight)[1] == pytest.approx(8.0, abs=0.01)


def _figure_text_sizes(scene) -> dict[str, float]:
    return {i.toPlainText(): effective_pt(i) for i in scene.items()
            if isinstance(i, QGraphicsTextItem) and i.toPlainText()}


def test_figure_texts_print_at_their_style_size(qapp, tmp_path):
    win, project = rich_window(tmp_path)
    project.panel.legend.upper_rows[0].font_size_pt = 8.5
    project.panel.style.kda_label_font_size_pt = 7
    sizes = _figure_text_sizes(build_panel_scene(project, win.workspace.root))
    assert sizes["Cond."] == pytest.approx(8.5)          # was int(8.5) = 8
    assert sizes["a"] == 9.0
    assert sizes["Actin"] == 9.0
    assert sizes["100 kDa"] == 7.0


def test_pdf_text_size_equals_the_style(qapp, tmp_path):
    """Offscreen runs at 96 dpi: the old code wrote 12 pt for a 9 pt style."""
    win, project = rich_window(tmp_path)
    project.panel.legend.upper_rows[0].font_size_pt = 8.5
    project.panel.style.kda_label_font_size_pt = 7
    dest = tmp_path / "figure.pdf"
    _info, critical, _warning = export(win, "export_final_pdf", dest)
    assert not critical.called
    pdf = dest.read_bytes()
    texts, _widths, _images = effective_sizes(pdf)
    assert sorted(set(texts)) == [7.0, 8.5, 9.0]
    assert b"/FontFile2" in pdf and b"/Type3" not in pdf and b"/FontFile3" not in pdf
    assert b"/ToUnicode" in pdf


_DUMP = r"""
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from PySide6.QtWidgets import QGraphicsScene
from _canvas_fixtures import qapp_instance, rich_project
from pysternblot.render import build_panel_scene, build_provenance_scene, draw_legend_into_scene
qapp_instance()
root = Path(sys.argv[2])
project = rich_project(root)
project.panel.legend.upper_rows[0].font_size_pt = 8.5

def dump(scene):
    out = []
    for it in scene.items():
        br = it.sceneBoundingRect()
        out.append([type(it).__name__, round(br.x(), 4), round(br.y(), 4),
                    round(br.width(), 4), round(br.height(), 4)])
    return sorted(out)

zone = QGraphicsScene()
draw_legend_into_scene(zone, project, 20.0, 20.0, 80.0, 300.0)
print(json.dumps({
    "figure": dump(build_panel_scene(project, root)),
    "provenance": dump(build_provenance_scene(project, root, blot_id=project.panel.blots[0].id)),
    "legend_zone": dump(zone),
}))
"""


def _dump_at(dpi: int, tmp_path: Path) -> dict:
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_FONT_DPI=str(dpi))
    root = tmp_path / f"dpi{dpi}"
    out = subprocess.run(
        [sys.executable, "-c", _DUMP, str(Path(__file__).parent), str(root)],
        env=env, capture_output=True, text=True, timeout=120,
    )
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_layout_does_not_depend_on_dpi(tmp_path):
    at72 = _dump_at(72, tmp_path)
    assert at72["figure"] and at72["provenance"] and at72["legend_zone"]
    assert _dump_at(96, tmp_path) == at72
    assert _dump_at(120, tmp_path) == at72
