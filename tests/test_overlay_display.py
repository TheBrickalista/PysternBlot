# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, version 3 of the License.

"""
The membrane overlay's own display settings (overlay_display.py) and its
Multiply blend:

  - overlay_auto_levels on MinIsWhite- and MinIsBlack-like overlays (membrane
    white, markers black), its fallback without a usable region, the
    MinIsWhite detection on TIFFs written with tifffile, and the crop region
    mapped back to raw overlay pixels;
  - stored and logged at import, on the first editable open of an older
    project (one entry per blot, hash chain intact; nothing in read-only
    mode), by the Auto button (one entry per changed field) and by the
    controls (one entry per gesture and field);
  - an 8-bit overlay: levels within 0..255, sliders up to 255;
  - rendering: blot and overlay pixmaps independent, Multiply on screen and
    in the annotated context TIFF, the unsaved fallback memoised;
  - the integrity report's overlay block.
"""

from __future__ import annotations

import json
import os
import sys

import numpy as np
import pytest
import tifffile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QGraphicsPixmapItem, QGraphicsScene
from test_project_lock import _write_other_lock
from test_source_export import _minimal_ladder, _minimal_project, _write_asset

from pysternblot import overlay_display
from pysternblot.image_utils import (
    apply_levels_uint16,
    overlay_auto_levels,
    overlay_region_in_original,
    rotate_uint16,
    tiff_is_min_is_white,
)
from pysternblot.integrity import build_integrity_report
from pysternblot.logchain import verify_log_chain
from pysternblot.models import (
    AssetEntry,
    Blot,
    Crop,
    CropTemplate,
    DisplaySettings,
    ProteinLabel,
)
from pysternblot.render import MultiplyPixmapItem
from pysternblot.storage import Workspace
from pysternblot.ui import project_io_mixin
from pysternblot.ui.main_window import MainWindow

H, W = 200, 300
CROP = Crop(x=60, y=60, w=100, h=40)
MARKERS = (slice(None), slice(5, 15))          # a vertical marker stripe, 10 of 300 columns
WHITE_EDGE, BLACK_EDGE = 0.95 * 65535, 0.05 * 65535
UNSET = {"overlay_levels_black": None, "overlay_levels_white": None,
         "overlay_levels_gamma": 1.0, "overlay_invert": None}   # as an older project loads


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance()
    return app if app is not None else QApplication(sys.argv)


@pytest.fixture(autouse=True)
def _fresh_memo():
    overlay_display._memo.clear()
    yield
    overlay_display._memo.clear()


def _membrane(value, marker_value, *, dtype=np.uint16, noise=300, seed=0):
    rng = np.random.default_rng(seed)
    arr = value + rng.integers(-noise, noise + 1, size=(H, W))
    arr[MARKERS] = marker_value
    return np.clip(arr, 0, np.iinfo(dtype).max).astype(dtype)


def _min_is_white():
    """IQ800 Ch-Marker-like: membrane ~31000, markers high raw values."""
    return _membrane(31000, 60000)


def _min_is_black():
    """White-light photo: membrane 50000, markers 8000."""
    return _membrane(50000, 8000)


def _region():
    return overlay_region_in_original(CROP.x, CROP.y, CROP.w, CROP.h, (H, W))


def _shown(arr, levels):
    black, white, invert = levels
    return apply_levels_uint16(arr, black, white, 1.0, invert)


# ---------------------------------------------------------------------------
# 1-4. overlay_auto_levels, photometric detection, region mapping
# ---------------------------------------------------------------------------

def test_auto_levels_min_is_white():
    arr = _min_is_white()
    levels = overlay_auto_levels(arr, True, _region())
    assert levels[2] is True
    shown = _shown(arr, levels)
    membrane = np.ones(arr.shape, bool)
    membrane[MARKERS] = False
    assert np.percentile(shown[membrane], 1) >= WHITE_EDGE
    assert shown[MARKERS].max() <= BLACK_EDGE


def test_auto_levels_min_is_black():
    arr = _min_is_black()
    levels = overlay_auto_levels(arr, False, _region())
    assert levels[2] is False
    shown = _shown(arr, levels)
    membrane = np.ones(arr.shape, bool)
    membrane[MARKERS] = False
    assert np.percentile(shown[membrane], 1) >= WHITE_EDGE
    assert shown[MARKERS].max() <= BLACK_EDGE


@pytest.mark.parametrize("region", [None, (1000, 1000, 50, 50), (10, 10, 0, 0)],
                         ids=["none", "outside", "empty"])
def test_auto_levels_fallback_without_a_usable_region(region):
    arr = _min_is_white()
    black, white, invert = overlay_auto_levels(arr, True, region)
    assert (black, invert) == (round(np.percentile(arr, 80)), True)
    assert white == round(np.percentile(arr, 99.9))
    arr = _min_is_black()
    black, white, invert = overlay_auto_levels(arr, False, region)
    assert (black, white, invert) == (round(np.percentile(arr, 0.1)),
                                      round(np.percentile(arr, 20)), False)


def test_auto_levels_white_above_black_and_clamped():
    flat = np.full((20, 20), 65535, np.uint16)
    assert overlay_auto_levels(flat, True, None) == (65534, 65535, True)
    zero = np.zeros((20, 20), np.uint16)
    assert overlay_auto_levels(zero, False, None) == (0, 1, False)


def test_photometric_detection(tmp_path):
    arr = _min_is_white()
    tifffile.imwrite(tmp_path / "white.tif", arr, photometric="miniswhite")
    tifffile.imwrite(tmp_path / "black.tif", arr, photometric="minisblack")
    QImage(20, 20, QImage.Format_Grayscale8).save(str(tmp_path / "photo.png"))
    assert tiff_is_min_is_white(tmp_path / "white.tif") is True
    assert tiff_is_min_is_white(tmp_path / "black.tif") is False
    assert tiff_is_min_is_white(tmp_path / "photo.png") is False
    assert tiff_is_min_is_white(tmp_path / "missing.tif") is False


@pytest.mark.parametrize("rotation", [0.0, 5.0, -12.0, 30.0])
@pytest.mark.parametrize("flip_h,flip_v", [(False, False), (True, False), (False, True), (True, True)])
def test_region_maps_back_to_the_raw_spot(rotation, flip_h, flip_v):
    raw = np.zeros((H, W), np.uint16)
    rx, ry = 190, 70
    raw[ry - 1:ry + 2, rx - 1:rx + 2] = 65535
    shown = rotate_uint16(raw, rotation)
    if flip_h:
        shown = shown[:, ::-1]
    if flip_v:
        shown = shown[::-1, :]
    ys, xs = np.nonzero(shown > 30000)
    cx, cy = xs.mean() + 0.5, ys.mean() + 0.5          # pixel centre of the spot
    x, y, w, h = overlay_region_in_original(cx - 20, cy - 10, 40, 20, raw.shape,
                                            rotation, flip_h, flip_v)
    assert (w, h) == (40, 20)
    assert abs(x + w / 2 - (rx + 0.5)) <= 1.5 and abs(y + h / 2 - (ry + 0.5)) <= 1.5


# ---------------------------------------------------------------------------
# Windows on a small project
# ---------------------------------------------------------------------------

def _blot_image():
    arr = np.full((H, W), 52000, np.uint16)
    arr[100:110, :] = 0                                  # a black band
    return arr


def _tiff_bytes(tmp_path, name, arr, photometric="minisblack"):
    path = tmp_path / name
    tifffile.imwrite(path, arr, photometric=photometric)
    return path.read_bytes()


def _project_on_disk(tmp_path, *, overlay=True, overlay_arr=None, photometric="miniswhite",
                     n_blots=2, overlay_on=None, alpha=0.35):
    """A saved project made before overlays had their own display (fields
    None, alpha 0.35, the earlier default); returns (workspace,
    project.json path, overlay sha)."""
    ws = Workspace(root=tmp_path / "ws")
    ws.ensure()
    blot_sha = _write_asset(ws.root, _tiff_bytes(tmp_path, "blot.tif", _blot_image()), ".tif")
    overlay_arr = _min_is_white() if overlay_arr is None else overlay_arr
    ov_sha = _write_asset(ws.root, _tiff_bytes(tmp_path, "overlay.tif", overlay_arr, photometric),
                          ".tif")
    overlay_on = range(n_blots) if overlay_on is None else overlay_on
    blots = [
        Blot(id=f"blot_0{i + 1}", asset_sha256=blot_sha,
             overlay_asset_sha256=ov_sha if overlay and i in overlay_on else None,
             crop=CROP.model_copy(), ladder=_minimal_ladder(),
             protein_label=ProteinLabel(text=f"P{i}"),
             display=DisplaySettings(overlay_visible=True, overlay_alpha=alpha))
        for i in range(n_blots)
    ]
    assets = {sha: AssetEntry(sha256=sha, stored_original_path=str(ws.root / "assets" / sha / "original.tif"))
              for sha in {blot_sha, ov_sha}}
    project = _minimal_project(blots, assets=assets)
    project.panel.crop_template = CropTemplate(w=float(CROP.w), h=float(CROP.h))
    path = ws.save_project(project)
    return ws, path, ov_sha


@pytest.fixture
def windows(qapp):
    made = []

    def _make(ws):
        win = MainWindow(ws)
        made.append(win)
        return win
    yield _make
    for win in made:
        win.close()


def _entries(project, operation):
    return [e for e in project.operation_log if e.operation == operation]


def _saved_log(path):
    return json.loads(path.read_text(encoding="utf-8"))["operation_log"]


def _opened(tmp_path, windows, **kw):
    ws, path, ov_sha = _project_on_disk(tmp_path, **kw)
    win = windows(ws)
    win.open_project_at(str(path))
    return win, path, ov_sha


# -- 5. migration ------------------------------------------------------------

def test_old_project_is_initialised_once_per_blot_on_open(qapp, tmp_path, windows):
    ws, path, _ov = _project_on_disk(tmp_path, n_blots=3, overlay_on=(0, 2))
    raw = json.loads(path.read_text(encoding="utf-8"))
    for blot in raw["panel"]["blots"]:                   # as an older version wrote it
        for field in overlay_display.FIELDS:
            blot["display"].pop(field, None)
    path.write_text(json.dumps(raw), encoding="utf-8")

    win = windows(ws)
    win.open_project_at(str(path))
    project = win.current_project
    entries = _entries(project, "overlay_display_initialized")
    assert [e.target_id for e in entries] == ["blot_01", "blot_03"]
    expected = overlay_auto_levels(_min_is_white(), True, _region())
    for entry, blot in zip(entries, (project.panel.blots[0], project.panel.blots[2])):
        assert entry.target_type == "blot" and entry.field == "display.overlay_display"
        assert entry.old_value == {**UNSET, "overlay_alpha": 0.35}
        assert entry.new_value == {**overlay_display.record(blot.display), "overlay_alpha": 1.0}
        assert blot.display.overlay_alpha == 1.0
        assert (blot.display.overlay_levels_black, blot.display.overlay_levels_white,
                blot.display.overlay_invert) == expected
        assert blot.display.overlay_levels_gamma == 1.0
    assert not overlay_display.is_initialised(project.panel.blots[1].display)
    assert project.panel.blots[1].display.overlay_alpha == 0.35    # no overlay: untouched
    assert verify_log_chain(project).status == "ok"
    assert win.alpha_slider.value() == 100 and win.alpha_value_lbl.text() == "100"

    saved = _saved_log(path)                             # saved
    assert [e["operation"] for e in saved].count("overlay_display_initialized") == 2
    saved_blots = json.loads(path.read_text(encoding="utf-8"))["panel"]["blots"]
    assert [b["display"]["overlay_alpha"] for b in saved_blots] == [1.0, 0.35, 1.0]
    win.close()

    again = windows(ws)                                  # nothing more on the next open
    again.open_project_at(str(path))
    assert len(_entries(again.current_project, "overlay_display_initialized")) == 2


def test_read_only_open_writes_nothing_and_renders_the_automatic_levels(qapp, tmp_path, windows,
                                                                       monkeypatch):
    ws, path, _ov = _project_on_disk(tmp_path)
    shown = []
    monkeypatch.setattr(project_io_mixin.QMessageBox, "information",
                        staticmethod(lambda *a, **k: shown.append(a)))
    _write_other_lock(path.parent, pid=os.getppid())
    before = path.read_bytes()
    win = windows(ws)
    win._ask_lock_choice = lambda holder: "read_only"
    win.open_project_at(str(path))
    assert win._is_read_only()
    blot = win.current_project.panel.blots[0]
    assert not overlay_display.is_initialised(blot.display)
    assert _entries(win.current_project, "overlay_display_initialized") == []
    assert path.read_bytes() == before
    expected = overlay_auto_levels(_min_is_white(), True, _region())
    assert overlay_display.display_values(win.current_project, blot, ws.root)[:2] == expected[:2]


# -- import --------------------------------------------------------------------

def test_import_logs_initialisation_right_after_overlay_imported(qapp, tmp_path, windows,
                                                                monkeypatch):
    win, path, _ov = _opened(tmp_path, windows, overlay=False)
    source = tmp_path / "Ch-Marker.tif"
    tifffile.imwrite(source, _membrane(31000, 60000, seed=4), photometric="miniswhite")
    monkeypatch.setattr(project_io_mixin.QFileDialog, "getOpenFileName",
                        staticmethod(lambda *a, **k: (str(source), "")))
    monkeypatch.setattr(project_io_mixin.QMessageBox, "information", staticmethod(lambda *a, **k: None))
    win.import_membrane()
    ops = [e.operation for e in win.current_project.operation_log]
    i = ops.index("overlay_imported")
    assert ops[i + 1] == "overlay_display_initialized"
    entry = win.current_project.operation_log[i + 1]
    blot = win._get_active_blot()
    assert entry.target_id == blot.id
    assert entry.old_value == {**UNSET, "overlay_alpha": 0.35}
    assert entry.new_value == {**overlay_display.record(blot.display), "overlay_alpha": 1.0}
    assert blot.display.overlay_alpha == 1.0
    assert win.alpha_slider.value() == 100 and win.alpha_value_lbl.text() == "100"
    assert blot.display.overlay_invert is True
    assert overlay_display.is_initialised(blot.display)
    assert "overlay_display_initialized" in [e["operation"] for e in _saved_log(path)]
    assert verify_log_chain(win.current_project).status == "ok"



def test_reimport_resets_a_changed_alpha_and_records_it(qapp, tmp_path, windows, monkeypatch):
    win, _path, _ov = _opened(tmp_path, windows, n_blots=1)
    blot = win.current_project.panel.blots[0]
    blot.display.overlay_alpha = 0.6                      # set by the user since
    previous = overlay_display.record(blot.display)
    source = tmp_path / "Ch-Marker-2.tif"
    tifffile.imwrite(source, _membrane(30000, 61000, seed=9), photometric="miniswhite")
    monkeypatch.setattr(project_io_mixin.QFileDialog, "getOpenFileName",
                        staticmethod(lambda *a, **k: (str(source), "")))
    monkeypatch.setattr(project_io_mixin.QMessageBox, "information", staticmethod(lambda *a, **k: None))
    win.import_membrane()
    entry = _entries(win.current_project, "overlay_display_initialized")[-1]
    assert entry.old_value == {**previous, "overlay_alpha": 0.6}
    assert entry.new_value["overlay_alpha"] == 1.0
    assert blot.display.overlay_alpha == 1.0
    assert verify_log_chain(win.current_project).status == "ok"


def test_new_blot_and_model_default_alpha_is_one():
    assert DisplaySettings().overlay_alpha == 1.0
    assert DisplaySettings.model_validate({}).overlay_alpha == 1.0


def test_initialised_project_keeps_its_alpha_on_reopen(qapp, tmp_path, windows):
    win, path, _ov = _opened(tmp_path, windows, n_blots=1)
    win._sync_controls_from_project()
    win.alpha_slider.setValue(60)                         # logged gesture
    win._flush_gesture()
    n_log = len(win.current_project.operation_log)
    win.close()

    again = windows(win.workspace)
    again.open_project_at(str(path))
    project = again.current_project
    assert project.panel.blots[0].display.overlay_alpha == pytest.approx(0.6)
    assert len(project.operation_log) == n_log            # nothing initialised again
    assert len(_entries(project, "overlay_display_initialized")) == 1
    assert again.alpha_slider.value() == 60 and again.alpha_value_lbl.text() == "60"
    assert verify_log_chain(project).status == "ok"


def test_first_edit_after_unset_fields_keeps_the_alpha(qapp, tmp_path, windows, monkeypatch):
    # The overlay could not be read when the project was opened: its fields
    # stay unset. The first edit initialises them (logged) but keeps the
    # alpha the user sees.
    ws, path, _ov = _project_on_disk(tmp_path, n_blots=1)
    real = overlay_display.auto_display
    monkeypatch.setattr(overlay_display, "auto_display", lambda *a, **k: None)
    win = windows(ws)
    win.open_project_at(str(path))
    assert _entries(win.current_project, "overlay_display_initialized") == []
    monkeypatch.setattr(overlay_display, "auto_display", real)
    win.overlay_gamma_slider.setValue(150)
    win._flush_gesture()
    (entry,) = _entries(win.current_project, "overlay_display_initialized")
    assert entry.old_value["overlay_alpha"] == entry.new_value["overlay_alpha"] == 0.35
    assert win.current_project.panel.blots[0].display.overlay_alpha == 0.35
    (gamma,) = _entries(win.current_project, "overlay_levels_changed")
    assert gamma.new_value == 1.5
    assert verify_log_chain(win.current_project).status == "ok"

# -- controls and Auto ----------------------------------------------------------------

def test_controls_follow_the_overlay_and_are_disabled_without_one(qapp, tmp_path, windows):
    win, _path, _ov = _opened(tmp_path, windows, n_blots=2, overlay_on=(0,))
    blot = win.current_project.panel.blots[0]
    win.active_blot_id = blot.id
    win._sync_controls_from_project()
    assert win.overlay_black_slider.isEnabled() and win.overlay_auto_btn.isEnabled()
    assert win.overlay_black_slider.maximum() == 65535
    assert win.overlay_black_slider.value() == blot.display.overlay_levels_black
    assert win.overlay_white_edit.text() == str(blot.display.overlay_levels_white)
    assert win.overlay_invert_cb.isChecked() is True
    win.active_blot_id = "blot_02"
    win._sync_controls_from_project()
    assert not win.overlay_black_slider.isEnabled()
    assert not win.overlay_invert_cb.isEnabled() and not win.overlay_auto_btn.isEnabled()


def test_each_gesture_logs_one_entry_per_field(qapp, tmp_path, windows):
    win, path, _ov = _opened(tmp_path, windows, n_blots=1)
    blot = win.current_project.panel.blots[0]
    d = blot.display
    black0, white0 = d.overlay_levels_black, d.overlay_levels_white
    win._sync_controls_from_project()

    for v in (black0 + 100, black0 + 200, black0 + 300):
        win.overlay_black_slider.setValue(v)
    win._flush_gesture()
    for v in (120, 150):
        win.overlay_gamma_slider.setValue(v)
    win._flush_gesture()
    win.overlay_invert_cb.setChecked(False)              # logged at once
    win.overlay_white_edit.setText(str(white0 - 50))
    win.overlay_white_edit.editingFinished.emit()        # typed: logged at once

    changed = _entries(win.current_project, "overlay_levels_changed")
    assert [(e.field, e.old_value, e.new_value) for e in changed] == [
        ("display.overlay_levels_black", black0, black0 + 300),
        ("display.overlay_levels_gamma", 1.0, 1.5),
        ("display.overlay_levels_white", white0, white0 - 50),
    ]
    (inv,) = _entries(win.current_project, "overlay_invert_changed")
    assert (inv.field, inv.old_value, inv.new_value) == ("display.overlay_invert", True, False)
    assert all(e.target_type == "blot" and e.target_id == blot.id for e in changed + [inv])
    assert (d.overlay_levels_black, d.overlay_levels_white, d.overlay_levels_gamma,
            d.overlay_invert) == (black0 + 300, white0 - 50, 1.5, False)
    saved = json.loads(path.read_text(encoding="utf-8"))["panel"]["blots"][0]["display"]
    assert saved["overlay_levels_white"] == white0 - 50 and saved["overlay_invert"] is False
    assert verify_log_chain(win.current_project).status == "ok"


def test_min_stays_below_max(qapp, tmp_path, windows):
    win, _path, _ov = _opened(tmp_path, windows, n_blots=1)
    d = win.current_project.panel.blots[0].display
    win._sync_controls_from_project()
    white = d.overlay_levels_white
    win.overlay_black_slider.setValue(white + 500)
    assert d.overlay_levels_black == white - 1 and d.overlay_levels_white == white
    assert win.overlay_black_slider.value() == white - 1
    win.overlay_white_edit.setText("0")
    win.overlay_white_edit.editingFinished.emit()
    assert d.overlay_levels_white == white                # already one above Min: unchanged
    win._flush_gesture()


def test_auto_logs_only_the_changed_fields(qapp, tmp_path, windows):
    win, _path, _ov = _opened(tmp_path, windows, n_blots=1)
    d = win.current_project.panel.blots[0].display
    auto = overlay_display.record(d)
    win._sync_controls_from_project()
    win.overlay_black_slider.setValue(d.overlay_levels_black - 1000)
    win.overlay_gamma_slider.setValue(200)
    win._flush_gesture()

    win.overlay_auto_btn.click()
    entries = _entries(win.current_project, "overlay_levels_auto")
    assert [(e.field, e.new_value) for e in entries] == [
        ("display.overlay_levels_black", auto["overlay_levels_black"]),
        ("display.overlay_levels_gamma", 1.0),
    ]
    assert overlay_display.record(d) == auto
    assert win.overlay_gamma_slider.value() == 100
    win.overlay_auto_btn.click()                          # nothing left to change
    assert len(_entries(win.current_project, "overlay_levels_auto")) == 2


# -- 8-bit overlay -----------------------------------------------------------------------

def test_eight_bit_overlay(qapp, tmp_path, windows):
    arr = _membrane(200, 30, dtype=np.uint8, noise=3)
    win, _path, ov_sha = _opened(tmp_path, windows, n_blots=1, overlay_arr=arr,
                                 photometric="minisblack")
    blot = win.current_project.panel.blots[0]
    assert overlay_display.overlay_bit_depth(win.workspace.root, ov_sha) == 8
    d = blot.display
    assert d.overlay_invert is False
    assert 0 <= d.overlay_levels_black < d.overlay_levels_white <= 255
    assert d.overlay_levels_black <= 31 and d.overlay_levels_white >= 199
    win._sync_controls_from_project()
    assert win.overlay_black_slider.maximum() == win.overlay_white_slider.maximum() == 255
    win.overlay_white_edit.setText("4000")
    win.overlay_white_edit.editingFinished.emit()
    assert d.overlay_levels_white == 255


# ---------------------------------------------------------------------------
# 6-7. Rendering
# ---------------------------------------------------------------------------

def _pixmap_items(scene):
    items = [i for i in scene.items() if isinstance(i, QGraphicsPixmapItem)]
    overlay = [i for i in items if isinstance(i, MultiplyPixmapItem)]
    image = [i for i in items if not isinstance(i, MultiplyPixmapItem)]
    assert len(overlay) == 1 and len(image) == 1
    return image[0], overlay[0]


def test_blot_and_overlay_pixmaps_are_independent(qapp, tmp_path, windows):
    win, _path, ov_sha = _opened(tmp_path, windows, n_blots=1)
    blot = win.current_project.panel.blots[0]
    def images():
        scene = win._build_provenance_scene_for_view()      # kept alive while read
        image, overlay = _pixmap_items(scene)
        return image.pixmap().toImage(), overlay.pixmap().toImage(), overlay.opacity()

    image0, overlay0, opacity = images()
    assert opacity == pytest.approx(1.0)
    keys = list(win._prov_pixmap_cache._items)
    assert {k[0] for k in keys} == {blot.asset_sha256, ov_sha}
    (ov_key,) = [k for k in keys if k[0] == ov_sha]
    d = blot.display
    assert ov_key[2:6] == (d.overlay_levels_black, d.overlay_levels_white,
                           d.overlay_levels_gamma, d.overlay_invert)

    d.overlay_levels_black += 2000                        # overlay only
    image1, overlay1, _ = images()
    assert image1 == image0 and overlay1 != overlay0

    d.levels_white = 30000                                # blot only
    d.invert = True
    image2, overlay2, _ = images()
    assert image2 != image0 and overlay2 == overlay1


def _render(scene, rect):
    img = QImage(int(rect.width()), int(rect.height()), QImage.Format_ARGB32_Premultiplied)
    img.fill(Qt.white)
    painter = QPainter(img)
    scene.render(painter, QRectF(img.rect()), rect)
    painter.end()
    return img


def test_multiply_item_multiplies(qapp):
    scene = QGraphicsScene()
    base, top = QPixmap(10, 10), QPixmap(10, 10)
    base.fill(QColor(100, 100, 100))
    top.fill(QColor(128, 128, 128))
    scene.addItem(QGraphicsPixmapItem(base))
    item = MultiplyPixmapItem(top)
    scene.addItem(item)
    img = _render(scene, QRectF(0, 0, 10, 10))
    assert abs(QColor(img.pixel(5, 5)).red() - round(100 * 128 / 255)) <= 1
    item.setOpacity(0.5)                                   # alpha: mix of base and multiply
    img = _render(scene, QRectF(0, 0, 10, 10))
    assert abs(QColor(img.pixel(5, 5)).red() - round(0.5 * 100 + 0.5 * 100 * 128 / 255)) <= 1


def _gray(img: QImage) -> np.ndarray:
    img = img.convertToFormat(QImage.Format_RGB888)
    w, h, bpl = img.width(), img.height(), img.bytesPerLine()
    rgb = np.frombuffer(img.constBits(), np.uint8).reshape(h, bpl)[:, : w * 3].reshape(h, w, 3)
    return rgb.astype(np.int32).max(axis=2)


def test_context_tiff_is_multiplied(qapp, tmp_path, windows):
    win, _path, _ov = _opened(tmp_path, windows, n_blots=1)
    blot = win.current_project.panel.blots[0]
    win._export_provenance_scene_to_tiff(blot.id, str(tmp_path / "with.tif"))
    with_overlay = _gray(QImage(str(tmp_path / "with.tif")))
    ov = blot.overlay_asset_sha256
    blot.overlay_asset_sha256 = None
    win._export_provenance_scene_to_tiff(blot.id, str(tmp_path / "without.tif"))
    without = _gray(QImage(str(tmp_path / "without.tif")))
    blot.overlay_asset_sha256 = ov
    assert with_overlay.shape == without.shape

    # Multiply never lightens; the black band under the white membrane stays
    # black (an alpha blend of white at 0.5 would make it mid grey).
    assert (with_overlay <= without + 1).all()
    band = without <= 2
    assert band.sum() > 1000
    assert with_overlay[band].max() <= 2
    # The markers darken the image (alpha 1.0: to black).
    assert ((without - with_overlay) > 60).sum() > 500


def test_fallback_is_memoised_and_never_persisted(qapp, tmp_path, monkeypatch):
    ws, path, _ov = _project_on_disk(tmp_path, n_blots=1)
    project = ws.load_project(str(path))
    blot = project.panel.blots[0]
    loads = []
    real = overlay_display.load_image_as_uint16
    monkeypatch.setattr(overlay_display, "load_image_as_uint16",
                        lambda p: loads.append(p) or real(p))
    first = overlay_display.display_values(project, blot, ws.root)
    second = overlay_display.display_values(project, blot, ws.root)
    assert first == second and len(loads) == 1
    assert first[:2] == overlay_auto_levels(_min_is_white(), True, _region())[:2]
    assert not overlay_display.is_initialised(blot.display)
    blot.crop.x += 5                                      # a different region: computed again
    overlay_display.display_values(project, blot, ws.root)
    assert len(loads) == 2
    assert project.operation_log == []


# ---------------------------------------------------------------------------
# 8. Integrity
# ---------------------------------------------------------------------------

def test_integrity_overlay_block(qapp, tmp_path, windows):
    win, _path, _ov = _opened(tmp_path, windows, n_blots=1)
    blot = win.current_project.panel.blots[0]
    report = build_integrity_report(win.current_project, win.workspace)
    overlay = report["blots"][0]["overlay"]
    d = blot.display
    assert overlay["levels"] == {"black": d.overlay_levels_black, "white": d.overlay_levels_white,
                                 "gamma": d.overlay_levels_gamma}
    assert overlay["invert"] is True
    assert overlay["blend"] == "multiply"
    assert overlay["alpha"] == 1.0 and overlay["visible"] is True
