# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only

"""
panel.canvas in the model, on disk and in the operation log:

  - Canvas validation (page and panel sizes; panel height None = fit to
    content); save / load round trip;
  - format: written at 2 only with a canvas, else 1 (an older PysternBlot
    still opens it); removing the canvas goes back to 1; an older
    PysternBlot (supports 1) refuses a canvas project; old projects load
    unchanged;
  - MainWindow.set_canvas, the single entry point: one canvas_changed entry
    (old -> new, None = no canvas), a save, refused in read-only mode,
    nothing when unchanged;
  - apply_preset_font_size: one entry per changed field, through the same
    operations as the font controls.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from pydantic import ValidationError

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pysternblot import migrations
from pysternblot.logchain import verify_log_chain
from pysternblot.migrations import ProjectFormatTooNewError
from pysternblot.models import Canvas, PROJECT_FORMAT_VERSION
from pysternblot.storage import Workspace
from pysternblot.ui import project_io_mixin

from _canvas_fixtures import custom_canvas, nature_canvas, qapp_instance, rich_window

FIXTURE = Path(__file__).parent / "fixtures" / "chained_log_project_1.2.2.json"


@pytest.fixture(scope="session")
def qapp():
    return qapp_instance()


@pytest.fixture
def rich(qapp, tmp_path):
    return rich_window(tmp_path)


def _path(win, project) -> Path:
    return win.workspace.projects_dir / project.project.id / "project.json"


def _on_disk(win, project) -> dict:
    return json.loads(_path(win, project).read_text(encoding="utf-8"))


def _ops(project, operation):
    return [e for e in project.operation_log if e.operation == operation]


# ---------------------------------------------------------------------------
# Model and format
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("field,value", [
    ("page_width_mm", 9.99), ("page_height_mm", 2000.01), ("panel_width_mm", 0),
    ("panel_width_mm", -1), ("panel_height_mm", 9.99), ("panel_height_mm", 2001),
])
def test_canvas_size_is_validated(field, value):
    good = {"page_width_mm": 183, "page_height_mm": 170, "panel_width_mm": 89}
    with pytest.raises(ValidationError):
        Canvas(**{**good, field: value})


def test_panel_height_defaults_to_fit():
    canvas = Canvas(page_width_mm=183, page_height_mm=170, panel_width_mm=89)
    assert canvas.panel_height_mm is None and canvas.height_mode == "fit"
    assert custom_canvas(183, 170, 89, 40).height_mode == "fixed"
    with pytest.raises(ValidationError):
        Canvas(page_width_mm=183, page_height_mm=170)            # the panel width is required


def test_round_trip_and_format_version(rich):
    win, project = rich
    assert PROJECT_FORMAT_VERSION == 2
    assert _on_disk(win, project)["project"]["format_version"] == 1     # no canvas

    canvas = nature_canvas(panel_width_mm=120.5, panel_height_mm=80.25)
    project.panel.canvas = canvas
    win.workspace.save_project(project)
    data = _on_disk(win, project)
    assert data["project"]["format_version"] == 2
    loaded = win.workspace.load_project(str(_path(win, project)))
    assert loaded.panel.canvas == canvas
    assert loaded.panel.canvas.preset.name == "Nature double column"
    assert data["panel"]["canvas"]["page_width_mm"] == 183
    project.panel.canvas = nature_canvas(panel_width_mm=89)          # fit: height stored as null
    win.workspace.save_project(project)
    assert _on_disk(win, project)["panel"]["canvas"]["panel_height_mm"] is None

    project.panel.canvas = None
    win.workspace.save_project(project)
    assert _on_disk(win, project)["project"]["format_version"] == 1


def test_an_older_pysternblot_refuses_a_canvas_project(rich, monkeypatch):
    win, project = rich
    project.panel.canvas = nature_canvas()
    win.workspace.save_project(project)
    monkeypatch.setattr(migrations, "PROJECT_FORMAT_VERSION", 1)    # as PysternBlot <= this release
    with pytest.raises(ProjectFormatTooNewError):
        win.workspace.load_project(str(_path(win, project)))
    project.panel.canvas = None
    monkeypatch.undo()
    win.workspace.save_project(project)
    monkeypatch.setattr(migrations, "PROJECT_FORMAT_VERSION", 1)
    assert win.workspace.load_project(str(_path(win, project))).panel.canvas is None


def test_old_projects_load_unchanged(tmp_path):
    ws = Workspace(root=tmp_path / "ws")
    ws.ensure()
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    path = ws.projects_dir / data["project"]["id"] / "project.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(data), encoding="utf-8")
    project = ws.load_project(str(path))
    assert project.panel.canvas is None
    assert verify_log_chain(project).status == "ok"
    ws.save_project(project)
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["project"]["format_version"] == 1
    assert saved["panel"]["canvas"] is None


# ---------------------------------------------------------------------------
# set_canvas
# ---------------------------------------------------------------------------

def test_set_canvas_logs_once_and_saves(rich):
    win, project = rich
    canvas = nature_canvas()
    assert win.set_canvas(canvas)
    (entry,) = _ops(project, "canvas_changed")
    assert (entry.target_type, entry.target_id, entry.field) == ("panel", project.project.id, "panel.canvas")
    assert entry.old_value is None
    assert entry.new_value == canvas.model_dump()
    assert _on_disk(win, project)["panel"]["canvas"] == canvas.model_dump()
    assert verify_log_chain(project).status == "ok"

    assert not win.set_canvas(nature_canvas())                 # unchanged: nothing logged
    assert len(_ops(project, "canvas_changed")) == 1

    custom = custom_canvas(85, 60)
    assert win.set_canvas(custom)
    assert win.set_canvas(None)
    changes = [(e.old_value, e.new_value) for e in _ops(project, "canvas_changed")]
    assert changes[1:] == [(canvas.model_dump(), custom.model_dump()), (custom.model_dump(), None)]
    assert project.panel.canvas is None
    assert _on_disk(win, project)["project"]["format_version"] == 1


def test_set_canvas_redraws_the_page(rich):
    win, _project = rich
    win.set_canvas(nature_canvas())
    panel = win._current_figure_panel()
    assert panel is not None and panel.page_rect is not None
    assert win.view.scene() is panel.scene
    assert win.canvas_status_label.text().startswith("Nature double column 183 × 170 mm · panel 183 × ")
    assert "(fit) · images at" in win.canvas_status_label.text()
    assert win.scale_warning_label.isVisibleTo(win) or win.scale_warning_label.text()
    win.set_canvas(None)
    assert win._current_figure_panel().page_rect is None
    assert win.canvas_status_label.text() == "No canvas"


def test_set_canvas_refused_read_only(rich, monkeypatch):
    win, project = rich
    shown = []
    monkeypatch.setattr(project_io_mixin.QMessageBox, "information",
                        lambda *a, **k: shown.append(a[1]))
    win._set_read_only(project, True)
    assert not win.set_canvas(nature_canvas())
    assert project.panel.canvas is None
    assert _ops(project, "canvas_changed") == []
    assert shown == ["Read-only"]


# ---------------------------------------------------------------------------
# Preset font size
# ---------------------------------------------------------------------------

def test_apply_preset_font_size_logs_each_changed_field(rich):
    win, project = rich
    project.panel.legend.upper_rows[0].font_size_pt = 10.0       # its own size
    project.panel.blots[0].protein_label.font_size_pt = 11.0
    n = win.apply_preset_font_size(7, "Nature double column")
    assert n == 4
    style = project.panel.style
    assert (style.font_size_pt, style.kda_label_font_size_pt) == (7.0, 7.0)
    assert project.panel.blots[0].protein_label.font_size_pt == 7.0
    assert project.panel.legend.upper_rows[0].font_size_pt == 7.0
    assert project.panel.legend.upper_rows[1].font_size_pt is None    # follows the style
    fields = sorted((e.operation, e.field, e.old_value, e.new_value) for e in project.operation_log
                    if e.new_value == 7.0)
    assert fields == [
        ("kda_label_font_size_changed", "panel.style.kda_label_font_size_pt", 24.0, 7.0),
        ("legend_row_font_size_changed", "panel.legend.upper_rows[0].font_size_pt", 10.0, 7.0),
        ("protein_font_size_changed", "protein_label.font_size_pt", 11.0, 7.0),
        ("style_font_size_changed", "panel.style.font_size_pt", 9.0, 7.0),
    ]
    assert all("Nature double column" in e.note for e in project.operation_log if e.new_value == 7.0)
    assert _on_disk(win, project)["panel"]["style"]["font_size_pt"] == 7.0
    assert win.apply_preset_font_size(7, "Nature double column") == 0     # nothing left to change
