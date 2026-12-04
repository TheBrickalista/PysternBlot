# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only

"""
Canvases written by development builds (migrations.normalize_canvas):

  - the first dev build's {preset, width_mm, height_mm} (one exported page)
    loads as a page (the preset's width x maximum height, or the old size
    without a preset) with a FIXED panel of the old size, so exports keep
    their size;
  - the conversion is logged once (canvas_changed, "Canvas converted from the
    first dev format", old = the stored dict, new = the converted one) at the
    first save or logged operation, before anything else; loading alone, or
    read-only mode, leaves the file as it is;
  - any other shape still loads: the canvas is None in memory, the stored
    value stays unchanged in project.json until the user sets or removes the
    canvas, a warning shows once per open, the status line says so, and every
    export records it as canvas_unrecognized;
  - every reader repairs it: Workspace.load_project (Library, Open), archive
    import, the Pyblication plugin's log-chain check.

Temporary workspaces only.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QMessageBox

from pysternblot import canvas as cv
from pysternblot import plugin
from pysternblot.integrity import build_integrity_report, write_integrity_html
from pysternblot.logchain import verify_log_chain
from pysternblot.migrations import CONVERSION_NOTE, CONVERTED, UNRECOGNIZED, unrecognized_canvas
from pysternblot.models import Canvas
from pysternblot.storage import Workspace

from _canvas_fixtures import box, export, nature_canvas, qapp_instance, rich_window

NATURE = nature_canvas().preset.model_dump()
FIRST_DEV = {"preset": NATURE, "width_mm": 120.0, "height_mm": 60.0}


@pytest.fixture(scope="session")
def qapp():
    return qapp_instance()


@pytest.fixture
def warnings(monkeypatch):
    """Records QMessageBox.warning; information (e.g. the read-only notice)
    is silenced so no modal dialog blocks a test."""
    shown = []
    monkeypatch.setattr(QMessageBox, "warning",
                        staticmethod(lambda _parent, title, text, *a, **k: shown.append((title, text))))
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: QMessageBox.Ok))
    return shown


def _path(win, project) -> Path:
    return win.workspace.projects_dir / project.project.id / "project.json"


def _store(win, project, raw_canvas) -> Path:
    """project.json as a dev build wrote it: format 2 with raw_canvas."""
    path = _path(win, project)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["project"]["format_version"] = 2
    data["panel"]["canvas"] = raw_canvas
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return path


def _open(win, path):
    project = win.workspace.load_project(str(path))
    assert win._begin_editing(project)
    win.refresh_previews(fit_figure=True)
    return project


def _canvas_ops(project):
    return [e for e in project.operation_log if e.operation == "canvas_changed"]


def _disk(path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# Conversion of the first dev format
# ---------------------------------------------------------------------------

def test_conversion_with_a_preset(qapp, tmp_path):
    win, project = rich_window(tmp_path)
    loaded = win.workspace.load_project(str(_store(win, project, FIRST_DEV)))
    assert loaded.panel.canvas == Canvas(
        preset=NATURE, page_width_mm=183, page_height_mm=170,
        panel_width_mm=120, panel_height_mm=60)
    repair = loaded._canvas_repair
    assert (repair.kind, repair.old, repair.pending) == (CONVERTED, FIRST_DEV, True)


@pytest.mark.parametrize("raw", [
    {"preset": None, "width_mm": 85, "height_mm": 60},
    {"width_mm": 85, "height_mm": 60},
], ids=["preset-null", "no-preset-key"])
def test_conversion_without_a_preset(qapp, tmp_path, raw):
    win, project = rich_window(tmp_path)
    loaded = win.workspace.load_project(str(_store(win, project, raw)))
    assert loaded.panel.canvas == Canvas(page_width_mm=85, page_height_mm=60,
                                         panel_width_mm=85, panel_height_mm=60)


def test_exported_size_is_unchanged(qapp, tmp_path, warnings):
    win, project = rich_window(tmp_path)
    loaded = _open(win, _store(win, project, FIRST_DEV))
    assert warnings == []                                      # converted: no warning
    dest = tmp_path / "figure.pdf"
    _info, critical, _warning = export(win, "export_final_pdf", dest)
    assert not critical.called
    (media,) = box(dest.read_bytes(), b"MediaBox")
    assert media[2:] == (pytest.approx(cv.mm_to_pt(120), abs=0.01),
                         pytest.approx(cv.mm_to_pt(60), abs=0.01))
    # Laid out exactly as a fixed 120 x 60 mm panel made directly.
    assert loaded.panel.canvas.panel_height_mm == 60.0
    assert "Nature double column 183 × 170 mm · panel 120 × 60 mm (fixed)" in win.canvas_status_label.text()


def test_conversion_logged_once_on_the_first_save(qapp, tmp_path):
    win, project = rich_window(tmp_path)
    path = _store(win, project, FIRST_DEV)
    before = path.read_bytes()
    loaded = win.workspace.load_project(str(path))
    n = len(loaded.operation_log)
    assert path.read_bytes() == before                         # loading writes nothing
    win.workspace.save_project(loaded)
    (entry,) = _canvas_ops(loaded)
    assert len(loaded.operation_log) == n + 1
    assert (entry.target_type, entry.target_id, entry.field) == ("panel", loaded.project.id, "panel.canvas")
    assert entry.note == CONVERSION_NOTE
    assert entry.old_value == FIRST_DEV
    assert entry.new_value == loaded.panel.canvas.model_dump()
    assert verify_log_chain(loaded).status == "ok"
    data = _disk(path)
    assert data["panel"]["canvas"] == loaded.panel.canvas.model_dump()
    assert data["project"]["format_version"] == 2
    win.workspace.save_project(loaded)
    assert len(_canvas_ops(loaded)) == 1                       # once
    reloaded = win.workspace.load_project(str(path))
    assert reloaded._canvas_repair is None and reloaded.panel.canvas == loaded.panel.canvas


def test_conversion_entry_comes_before_the_first_change(qapp, tmp_path, warnings):
    win, project = rich_window(tmp_path)
    loaded = _open(win, _store(win, project, FIRST_DEV))
    assert win.set_canvas(nature_canvas(panel_width_mm=89))
    first, second = _canvas_ops(loaded)
    assert first.note == CONVERSION_NOTE and first.old_value == FIRST_DEV
    assert second.old_value == first.new_value
    assert second.new_value["panel_width_mm"] == 89.0
    assert verify_log_chain(loaded).status == "ok"


def test_read_only_leaves_the_file_as_it_is(qapp, tmp_path, warnings):
    win, project = rich_window(tmp_path)
    path = _store(win, project, FIRST_DEV)
    before = path.read_bytes()
    loaded = _open(win, path)
    win._set_read_only(loaded, True)
    win.set_canvas(nature_canvas(panel_width_mm=89))
    assert _canvas_ops(loaded) == [] and loaded._canvas_repair.pending
    assert path.read_bytes() == before


# ---------------------------------------------------------------------------
# Unrecognised shapes
# ---------------------------------------------------------------------------

UNEXPECTED = [
    "A4",
    [183, 170],
    {},
    {"width_mm": 120},                                         # no height
    {"width_mm": 1, "height_mm": 1},                           # out of range
    {"preset": NATURE, "width_mm": 120, "height_mm": 60, "bleed_mm": 3},
    {"page_width_mm": 183, "page_height_mm": 170},             # no panel width
]


@pytest.mark.parametrize("raw", UNEXPECTED, ids=[
    "string", "list", "empty", "no-height", "out-of-range", "extra-key", "partial-new"])
def test_unexpected_shape_loads_and_is_kept_on_disk(qapp, tmp_path, raw):
    win, project = rich_window(tmp_path)
    path = _store(win, project, raw)
    loaded = win.workspace.load_project(str(path))
    assert loaded.panel.canvas is None
    assert unrecognized_canvas(loaded) == raw
    n = len(loaded.operation_log)
    win.workspace.save_project(loaded)
    data = _disk(path)
    assert data["panel"]["canvas"] == raw                      # kept unchanged
    assert data["project"]["format_version"] == 2
    assert len(loaded.operation_log) == n                      # nothing logged
    assert win.workspace.load_project(str(path))._canvas_repair.kind == UNRECOGNIZED


def test_unrecognised_canvas_warning_status_and_exports(qapp, tmp_path, warnings):
    raw = {"page": "A4", "margin": 3}
    win, project = rich_window(tmp_path)
    loaded = _open(win, _store(win, project, raw))
    assert [title for title, _text in warnings] == ["Canvas not recognised"]
    assert "kept unchanged in project.json" in warnings[0][1]
    assert win.canvas_status_label.text() == win.UNRECOGNIZED_CANVAS_STATUS
    assert win._current_figure_panel().page_rect is None       # drawn without a canvas

    for method, name in (("export_final_pdf", "f.pdf"), ("export_final_png", "f.png"),
                         ("export_final_svg", "f.svg")):
        _info, critical, _warning = export(win, method, tmp_path / name)
        assert not critical.called
    exports = [e for e in loaded.operation_log if e.operation == "export_generated"]
    assert len(exports) == 3
    assert all(e.new_value["canvas_unrecognized"] == raw for e in exports)
    assert all("canvas" not in e.new_value for e in exports)

    report = build_integrity_report(loaded, win.workspace)
    assert report["panel"]["canvas_unrecognized"] == raw
    assert all(rec["canvas_unrecognized"] == raw for rec in report["exports"])
    html = write_integrity_html(report, tmp_path / "r.html").read_text(encoding="utf-8")
    assert "does not recognise" in html and "Made without the stored canvas" in html

    # Opening it again warns again (once per open).
    assert win._begin_editing(win.workspace.load_project(str(_path(win, loaded))))
    assert len(warnings) == 2


def test_replacing_an_unrecognised_canvas(qapp, tmp_path, warnings):
    raw = {"page": "A4"}
    win, project = rich_window(tmp_path)
    path = _store(win, project, raw)
    loaded = _open(win, path)
    canvas = nature_canvas(panel_width_mm=89)
    assert win.set_canvas(canvas)
    (entry,) = _canvas_ops(loaded)
    assert (entry.old_value, entry.new_value) == (raw, canvas.model_dump())
    assert _disk(path)["panel"]["canvas"] == canvas.model_dump()
    assert unrecognized_canvas(loaded) is None
    export(win, "export_final_pdf", tmp_path / "f.pdf")
    assert "canvas_unrecognized" not in loaded.operation_log[-1].new_value


def test_removing_an_unrecognised_canvas(qapp, tmp_path, warnings):
    raw = {"page": "A4"}
    win, project = rich_window(tmp_path)
    path = _store(win, project, raw)
    loaded = _open(win, path)
    assert win.set_canvas(None)                                # "No canvas" is a change here
    (entry,) = _canvas_ops(loaded)
    assert (entry.old_value, entry.new_value) == (raw, None)
    data = _disk(path)
    assert data["panel"]["canvas"] is None and data["project"]["format_version"] == 1
    assert not win.set_canvas(None)                            # now unchanged


# ---------------------------------------------------------------------------
# Other readers
# ---------------------------------------------------------------------------

def test_plugin_log_chain_reads_a_first_dev_project(qapp, tmp_path):
    win, project = rich_window(tmp_path)
    data = _disk(_store(win, project, FIRST_DEV))
    assert plugin._log_chain(data)["status"] == "ok"
    data["panel"]["canvas"] = "A4"
    assert plugin._log_chain(data)["status"] == "ok"


def test_archive_import_converts_and_logs(qapp, tmp_path):
    win, project = rich_window(tmp_path)
    path = _store(win, project, FIRST_DEV)
    before = path.read_bytes()
    archive = tmp_path / "p.pbarchive"
    win.workspace.export_archive([project.project.id], archive, "0.1.0")
    assert path.read_bytes() == before                         # exporting never writes the project
    dest = Workspace(root=tmp_path / "dest")
    dest.ensure()
    result = dest.import_archive(archive, "0.1.0")
    assert result.imported_project_ids == [project.project.id]
    imported = dest.load_project(str(dest.projects_dir / project.project.id / "project.json"))
    assert imported.panel.canvas.panel_width_mm == 120.0
    assert imported._canvas_repair is None                     # converted on import, saved
    (entry,) = _canvas_ops(imported)
    assert entry.note == CONVERSION_NOTE
    assert verify_log_chain(imported).status == "ok"


def test_archive_keeps_an_unrecognised_canvas(qapp, tmp_path):
    raw = {"page": "A4"}
    win, project = rich_window(tmp_path)
    path = _store(win, project, raw)
    before = path.read_bytes()
    archive = tmp_path / "p.pbarchive"
    win.workspace.export_archive([project.project.id], archive, "0.1.0")
    assert path.read_bytes() == before                         # exporting never writes the project
    dest = Workspace(root=tmp_path / "dest")
    dest.ensure()
    dest.import_archive(archive, "0.1.0")
    imported_path = dest.projects_dir / project.project.id / "project.json"
    assert _disk(imported_path)["panel"]["canvas"] == raw      # not dropped
    assert unrecognized_canvas(dest.load_project(str(imported_path))) == raw
