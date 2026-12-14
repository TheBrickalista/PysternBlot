# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only

"""
Crop-region geometry and levels clipping (1.5.0):

  - image_utils.source_crop_window: the source pixel under each displayed
    crop pixel (the renderer's inverse transform, nearest neighbour), with a
    validity mask for Pillow's out-of-source fill;
  - crop-region saturation in the integrity report follows rotation and
    flips (regression: it used to read the unrotated, unflipped rectangle);
  - levels clipping of the displayed crop: counts, solid counts, the source
    values under clipped pixels, the warning rule and its neutral wording,
    the HTML Saturation cell;
  - the live readout next to the levels controls: display-only.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).parent))

from test_integrity_report_v4 import _entry, _project, _tiff_bytes, _workspace
from test_source_export import _minimal_ladder, _write_asset

from pysternblot.image_utils import (
    compute_saturation_stats,
    get_bit_depth,
    levels_rotate_flip_crop_uint16,
    load_image_as_uint16,
    source_crop_window,
)
from pysternblot.integrity import (
    build_integrity_report,
    levels_clipping_warning,
    levels_clipping_warns,
    write_integrity_html,
)
from pysternblot.models import (
    AssetEntry,
    Blot,
    BlotChannel,
    Crop,
    DisplaySettings,
    ProteinLabel,
)
from pysternblot.storage import crop_render_args, levels_clipping_counts

TEMPLATE_W, TEMPLATE_H = 200, 150


# ---------------------------------------------------------------------------
# A. source_crop_window
# ---------------------------------------------------------------------------

def _identity_render(img, deg, fh, fv, x, y, w, h):
    """The renderer with identity levels: displayed value == source value
    (round(v / 65535 * 65535) == v) wherever no interpolation happens."""
    return levels_rotate_flip_crop_uint16(img, 0, 65535, 1.0, False, deg, fh, fv, x, y, w, h)


def _independent_window(img, deg, fh, fv, x, y, w, h):
    """Inverse mapping written from first principles (not from Pillow's
    matrix): undo the crop, undo the flips, rotate the pixel centre back
    about the image centre, take the containing source pixel."""
    ih, iw = img.shape
    t = np.radians(deg)
    cx, cy = iw / 2.0, ih / 2.0
    j, i = np.mgrid[0:h, 0:w]
    X = x + i
    Y = y + j
    if fh:
        X = iw - 1 - X
    if fv:
        Y = ih - 1 - Y
    dx, dy = X + 0.5 - cx, Y + 0.5 - cy
    sx = np.cos(t) * dx - np.sin(t) * dy + cx
    sy = np.sin(t) * dx + np.cos(t) * dy + cy
    valid = (sx >= 0) & (sx < iw) & (sy >= 0) & (sy < ih)
    xi = np.clip(np.floor(sx).astype(int), 0, iw - 1)
    yi = np.clip(np.floor(sy).astype(int), 0, ih - 1)
    values = np.where(valid, img[yi, xi], 0)
    # Sample points within 1e-9 of a pixel edge: floor may legitimately
    # differ between two correct implementations.
    edge = (np.abs(sx - np.round(sx)) < 1e-9) | (np.abs(sy - np.round(sy)) < 1e-9)
    return values, valid, edge


class TestSourceCropWindow:

    @pytest.mark.parametrize("shape", [(120, 120), (120, 160), (90, 150)])  # square, even-sum
    @pytest.mark.parametrize("deg", [0.0, 90.0, 180.0, 270.0, -90.0])
    @pytest.mark.parametrize("fh,fv", [(False, False), (True, False), (False, True), (True, True)])
    def test_exact_at_right_angles(self, shape, deg, fh, fv):
        img = np.random.default_rng(3).integers(1, 65535, shape, dtype=np.uint16)
        x, y, w, h = 10, 7, 50, 40
        values, valid = source_crop_window(img, deg, fh, fv, x, y, w, h)
        rendered = _identity_render(img, deg, fh, fv, x, y, w, h)
        # The renderer shows exactly these source pixels...
        np.testing.assert_array_equal(np.where(valid, rendered, 0), values)
        # ...and the fill (0) exactly where the window leaves the source.
        assert ((rendered == 0) == ~valid).all()
        if shape[0] == shape[1]:
            assert valid.all()
            ref = np.rot90(img, k=int(deg % 360) // 90)
            if fh:
                ref = ref[:, ::-1]
            if fv:
                ref = ref[::-1]
            np.testing.assert_array_equal(values, ref[y:y + h, x:x + w])

    @pytest.mark.parametrize("deg", [7.0, -12.5, 33.3, 181.0])
    @pytest.mark.parametrize("fh,fv", [(False, False), (True, False), (True, True)])
    def test_matches_an_independent_inverse_mapping_off_grid(self, deg, fh, fv):
        img = np.random.default_rng(4).integers(0, 65535, (300, 400), dtype=np.uint16)
        x, y, w, h = 0, 0, 400, 300             # the full frame: corners leave the source
        values, valid = source_crop_window(img, deg, fh, fv, x, y, w, h)
        ref_values, ref_valid, edge = _independent_window(img, deg, fh, fv, x, y, w, h)
        assert (~valid).any()                    # the case covers out-of-source fill
        keep = ~edge
        np.testing.assert_array_equal(valid[keep], ref_valid[keep])
        np.testing.assert_array_equal(values[keep], ref_values[keep])

    @pytest.mark.parametrize("deg", [3.0, 7.0, 45.0, 90.0, 200.0])
    @pytest.mark.parametrize("fh,fv", [(False, False), (True, True)])
    def test_validity_is_pillows_fill(self, deg, fh, fv):
        img = np.full((210, 330), 30000, dtype=np.uint16)
        x, y, w, h = 0, 0, 330, 210
        _values, valid = source_crop_window(img, deg, fh, fv, x, y, w, h)
        rendered = _identity_render(img, deg, fh, fv, x, y, w, h)
        assert ((rendered == 0) == ~valid).all()

    def test_any_dtype(self):
        img = np.arange(12, dtype=np.float32).reshape(3, 4)
        values, valid = source_crop_window(img, 180.0, False, False, 0, 0, 4, 3)
        assert values.dtype == np.float32 and valid.all()
        np.testing.assert_array_equal(values, img[::-1, ::-1])


# ---------------------------------------------------------------------------
# B. Regression: crop-region saturation follows rotation and flip
# ---------------------------------------------------------------------------

CROP_X, CROP_Y = 200, 200
DISPLAY = {"rotation_deg": 7.0, "flip_horizontal": True}


def _block_under_display(shape, rows=slice(40, 60), cols=slice(40, 60)):
    """Source indices of the pixels the renderer shows at displayed crop
    pixels [rows, cols], at 7° + horizontal flip."""
    index = np.arange(shape[0] * shape[1], dtype=np.int64).reshape(shape)
    under, valid = source_crop_window(index, 7.0, True, False, CROP_X, CROP_Y,
                                      TEMPLATE_W, TEMPLATE_H)
    assert valid[rows, cols].all()
    return np.unravel_index(under[rows, cols].ravel(), shape)


def _source_with_blocks():
    """1000 everywhere; a saturated block under the DISPLAYED crop; another
    in the unrotated, unflipped rectangle at the same x/y (what the old code
    read), which the displayed crop does not show."""
    arr = np.full((600, 800), 1000, dtype=np.uint16)
    arr[_block_under_display(arr.shape)] = 65535
    hidden = (slice(CROP_Y + 20, CROP_Y + 40), slice(CROP_X + 20, CROP_X + 40))
    arr[hidden] = 65535
    index = np.arange(arr.size).reshape(arr.shape)
    under, _ = source_crop_window(index, 7.0, True, False, CROP_X, CROP_Y, TEMPLATE_W, TEMPLATE_H)
    assert not np.isin(index[hidden], under).any()        # really not displayed
    # The old, unrotated reading would see only the hidden block.
    old = arr[CROP_Y:CROP_Y + TEMPLATE_H, CROP_X:CROP_X + TEMPLATE_W]
    assert (old == 65535).sum() == 400
    return arr


def _expected(arr):
    values, valid = source_crop_window(arr, 7.0, True, False, CROP_X, CROP_Y,
                                       TEMPLATE_W, TEMPLATE_H)
    return compute_saturation_stats(values, 16, valid=valid).model_dump()


class TestCropSaturationGeometry:

    def test_ecl_blot_at_7_degrees_with_flip(self, tmp_path):
        ws = _workspace(tmp_path)
        arr = _source_with_blocks()
        sha = _write_asset(ws.root, _tiff_bytes(arr), ".tif")
        blot = Blot(
            id="blot_01", asset_sha256=sha,
            crop=Crop(x=CROP_X, y=CROP_Y, w=TEMPLATE_W, h=TEMPLATE_H),
            ladder=_minimal_ladder(), protein_label=ProteinLabel(text="X"),
            display=DisplaySettings(**DISPLAY),
        )
        record = build_integrity_report(_project([blot], {sha: _entry(ws.root, sha)}), ws)["blots"][0]
        region = record["source_image"]["saturation_crop_region"]
        assert region == _expected(arr)
        assert region["solid_saturated_count"] > 0
        assert region["total_pixels"] == TEMPLATE_W * TEMPLATE_H \
            - record["operations"]["levels_clipping"]["out_of_source_count"]

    def test_nir_channel_at_7_degrees_with_flip(self, tmp_path):
        ws = _workspace(tmp_path)
        arr = _source_with_blocks()
        clean = np.full_like(arr, 1000)
        sha_a = _write_asset(ws.root, _tiff_bytes(arr), ".tif")
        sha_b = _write_asset(ws.root, _tiff_bytes(clean), ".tif")
        blot = Blot(
            id="blot_nir", asset_sha256=sha_b,
            crop=Crop(x=CROP_X, y=CROP_Y, w=TEMPLATE_W, h=TEMPLATE_H),
            ladder=_minimal_ladder(), protein_label=ProteinLabel(text="N"),
            modality="nir_fluorescence",
            channels=[
                BlotChannel(channel_index=0, asset_sha256=sha_b),
                BlotChannel(channel_index=1, asset_sha256=sha_a,
                            display=DisplaySettings(**DISPLAY),
                            crop=Crop(x=CROP_X, y=CROP_Y, w=TEMPLATE_W, h=TEMPLATE_H)),
            ],
        )
        assets = {s: _entry(ws.root, s) for s in (sha_a, sha_b)}
        record = build_integrity_report(_project([blot], assets), ws)["blots"][0]
        ch0, ch1 = record["channels"]
        assert ch1["source_image"]["saturation_crop_region"] == _expected(arr)
        assert ch1["source_image"]["saturation_crop_region"]["solid_saturated_count"] > 0
        assert ch0["source_image"]["saturation_crop_region"]["saturated_count"] == 0
        assert record["operations"]["levels_clipping"] is None       # NIR blot level


# ---------------------------------------------------------------------------
# C. Levels clipping
# ---------------------------------------------------------------------------

def _ecl(ws, arr, *, ext=".tif", bits=16, data=None, **display):
    sha = _write_asset(ws.root, data if data is not None else _tiff_bytes(arr), ext)
    blot = Blot(
        id="blot_01", asset_sha256=sha,
        crop=Crop(x=0, y=0, w=TEMPLATE_W, h=TEMPLATE_H),
        ladder=_minimal_ladder(), protein_label=ProteinLabel(text="X"),
        display=DisplaySettings(**display),
    )
    project = _project([blot], {sha: _entry(ws.root, sha, ext=ext, bits=bits)})
    return project, blot


def _clipping(ws, project, blot):
    args = crop_render_args(blot, project.panel, -1, project=project)
    path = ws.asset_original_file(args.sha256)
    return levels_clipping_counts(load_image_as_uint16(path), get_bit_depth(path), args)


def _synthetic():
    """150 x 200 (the template): 30000 background; a 10x10 block at 60000;
    an isolated pixel at 60000; a 12x12 block at 500; one pixel at 65535
    inside the bright block; one pixel at 0 inside the dark block."""
    arr = np.full((TEMPLATE_H, TEMPLATE_W), 30000, dtype=np.uint16)
    arr[20:30, 20:30] = 60000
    arr[100, 150] = 60000
    arr[60:72, 60:72] = 500
    arr[25, 25] = 65535
    arr[65, 65] = 0
    return arr


class TestLevelsClipping:

    def test_exact_counts_solid_and_source_values(self, tmp_path):
        ws = _workspace(tmp_path)
        project, blot = _ecl(ws, _synthetic(), levels_black=1000, levels_white=50000)
        c = _clipping(ws, project, blot)
        total = TEMPLATE_W * TEMPLATE_H
        assert c["total_pixels"] == total and c["out_of_source_count"] == 0
        assert c["white_count"] == 101                   # block + isolated pixel
        assert c["white_solid_count"] == 64              # 8x8 interior; isolated: 0
        assert c["black_count"] == 144
        assert c["black_solid_count"] == 100
        assert c["white_fraction"] == pytest.approx(101 / total)
        assert c["source_at_full_scale_count"] == 1
        assert c["source_at_zero_count"] == 1
        assert levels_clipping_warns(c)

    def test_invert_swaps_white_and_black(self, tmp_path):
        ws = _workspace(tmp_path)
        project, blot = _ecl(ws, _synthetic(), levels_black=1000, levels_white=50000, invert=True)
        c = _clipping(ws, project, blot)
        assert (c["white_count"], c["black_count"]) == (144, 101)
        assert (c["white_solid_count"], c["black_solid_count"]) == (100, 64)

    def test_isolated_pixels_do_not_warn(self, tmp_path):
        ws = _workspace(tmp_path)
        arr = np.full((TEMPLATE_H, TEMPLATE_W), 30000, dtype=np.uint16)
        arr[10:140:4, 10:190:4] = 65535                   # never two adjacent
        project, blot = _ecl(ws, arr)
        c = _clipping(ws, project, blot)
        assert c["white_count"] == arr[arr == 65535].size and c["white_solid_count"] == 0
        assert not levels_clipping_warns(c)
        assert levels_clipping_warning(c) is None

    def test_defaults_on_an_unclipped_image(self, tmp_path):
        ws = _workspace(tmp_path)
        arr = np.random.default_rng(5).integers(1, 65535, (TEMPLATE_H, TEMPLATE_W), dtype=np.uint16)
        project, blot = _ecl(ws, arr)
        c = _clipping(ws, project, blot)
        assert c["white_count"] == c["black_count"] == 0

    def test_out_of_source_fill_is_not_black(self, tmp_path):
        ws = _workspace(tmp_path)
        arr = np.full((TEMPLATE_H, TEMPLATE_W), 30000, dtype=np.uint16)
        project, blot = _ecl(ws, arr, rotation_deg=7.0, flip_vertical=True)
        c = _clipping(ws, project, blot)
        assert c["out_of_source_count"] > 0
        assert c["total_pixels"] == TEMPLATE_W * TEMPLATE_H - c["out_of_source_count"]
        assert c["black_count"] == 0                      # the fill (0) is excluded

    def test_8_bit_full_scale_is_255(self, tmp_path):
        ws = _workspace(tmp_path)
        arr = np.full((TEMPLATE_H, TEMPLATE_W), 120, dtype=np.uint8)
        arr[40:60, 40:60] = 255
        project, blot = _ecl(ws, arr, bits=8, levels_white=255)
        c = _clipping(ws, project, blot)
        assert c["white_count"] == 400
        assert c["source_at_full_scale_count"] == 400

    def test_float_source_counts_the_bridged_display(self, tmp_path):
        ws = _workspace(tmp_path)
        arr = np.full((TEMPLATE_H, TEMPLATE_W), 0.25, dtype=np.float32)
        arr[30:50, 30:50] = 1.0
        project, blot = _ecl(ws, arr, bits=32)
        c = _clipping(ws, project, blot)
        assert c["white_count"] == 400 and c["white_solid_count"] == 324
        assert c["source_at_full_scale_count"] is None and c["source_at_zero_count"] is None
        text = levels_clipping_warning(c)
        assert "not assessable" in text and "Of these pixels" not in text

    def test_warning_wording_is_neutral_and_factual(self, tmp_path):
        ws = _workspace(tmp_path)
        project, blot = _ecl(ws, _synthetic(), levels_black=1000, levels_white=50000)
        c = _clipping(ws, project, blot)
        assert levels_clipping_warning(c) == (
            "0.3 % of the displayed crop (101 px) is pure white, including solid regions, "
            "and 0.5 % (144 px) is pure black, including solid regions. "
            "Of these pixels, 1 was already at full scale and 1 at zero in the source. "
            "Some journals, such as Journal of Cell Science, do not accept high-contrast "
            "blot images."
        )

    def test_inverted_channel_with_zero_background_at_default_levels(self, tmp_path):
        """NIR channels are inverted by default: a source background of 0
        displays as pure white. It is counted as white clipping, all of it
        at zero in the source, and nothing says the levels did it."""
        ws = _workspace(tmp_path)
        arr = np.zeros((TEMPLATE_H, TEMPLATE_W), dtype=np.uint16)
        arr[60:80, 20:180] = 20000                          # one band
        sha = _write_asset(ws.root, _tiff_bytes(arr), ".tif")
        blot = Blot(
            id="blot_nir", asset_sha256=sha,
            crop=Crop(x=0, y=0, w=TEMPLATE_W, h=TEMPLATE_H),
            ladder=_minimal_ladder(), protein_label=ProteinLabel(text="N"),
            modality="nir_fluorescence",
            channels=[BlotChannel(channel_index=0, asset_sha256=sha,
                                  display=DisplaySettings(invert=True))],
        )
        report = build_integrity_report(_project([blot], {sha: _entry(ws.root, sha)}), ws)
        c = report["blots"][0]["channels"][0]["levels_clipping"]
        background = TEMPLATE_W * TEMPLATE_H - 20 * 160
        assert c["white_count"] == background
        assert c["source_at_zero_count"] == background
        assert c["source_at_full_scale_count"] == 0
        assert c["black_count"] == 0
        assert c["warning"].startswith(f"{background / (TEMPLATE_W * TEMPLATE_H) * 100:.1f} %"
                                       f" of the displayed crop ({background:,} px) is pure white")
        assert f"0 were already at full scale and {background:,} at zero in the source" \
            in c["warning"]
        assert "Levels push" not in c["warning"] and "push" not in c["warning"].lower()

    def test_report_and_html(self, tmp_path):
        ws = _workspace(tmp_path)
        project, _blot = _ecl(ws, _synthetic(), levels_black=1000, levels_white=50000)
        report = build_integrity_report(project, ws)
        c = report["blots"][0]["operations"]["levels_clipping"]
        assert c["white_count"] == 101 and c["warning"].startswith("0.3 %")
        html = write_integrity_html(report, tmp_path / "r.html").read_text()
        amber = '<td style="background:#fef3c7;color:#92400e;font-weight:bold;">'
        # The Levels cell carries the clipping line and its warning, amber.
        assert (f"{amber}1000–50000, γ=1.0<br>Levels clipping: white 101 px (0.3 %), "
                "64 solid; black 144 px (0.5 %), 100 solid; source at full scale 1, "
                "at zero 1<br>⚠ 0.3 % of the displayed crop (101 px) is pure white") in html
        # The Saturation cell keeps source saturation only, and is not amber
        # for clipping (the source here is not saturated in solid regions).
        assert '<td style="">Whole image:' in html
        assert f"{amber}Whole image:" not in html
        sat_cell = html.split('<td style="">Whole image:')[1].split("</td>")[0]
        assert "Levels clipping" not in sat_cell

    def test_html_without_clipping_is_not_amber(self, tmp_path):
        ws = _workspace(tmp_path)
        arr = np.full((TEMPLATE_H, TEMPLATE_W), 30000, dtype=np.uint16)
        project, _blot = _ecl(ws, arr)
        html = write_integrity_html(build_integrity_report(project, ws), tmp_path / "r.html").read_text()
        assert ("<td>0–65535, γ=1.0<br>Levels clipping: white 0 px (0.0 %), 0 solid; "
                "black 0 px (0.0 %), 0 solid; source at full scale 0, at zero 0</td>") in html
        assert "is pure white" not in html


# ---------------------------------------------------------------------------
# D. Live readout (Qt, offscreen)
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication(sys.argv)


def _window(tmp_path, arr):
    from test_source_export import _minimal_project

    from pysternblot.storage import Workspace
    from pysternblot.ui.main_window import MainWindow

    ws_dir = tmp_path / "ws"
    sha = _write_asset(ws_dir, _tiff_bytes(arr), ".tif")
    asset = AssetEntry(sha256=sha, stored_original_path=str(ws_dir / "assets" / sha / "original.tif"))
    blots = [
        Blot(id="blot_01", asset_sha256=sha, crop=Crop(x=0, y=0, w=TEMPLATE_W, h=TEMPLATE_H),
             ladder=_minimal_ladder(), protein_label=ProteinLabel(text="A")),
        Blot(id="blot_02", asset_sha256=sha, crop=Crop(x=0, y=0, w=TEMPLATE_W, h=TEMPLATE_H),
             ladder=_minimal_ladder(), protein_label=ProteinLabel(text="B"),
             display=DisplaySettings(levels_white=40000)),
    ]
    from pysternblot.models import CropTemplate
    project = _minimal_project(blots, assets={sha: asset})
    project.panel.crop_template = CropTemplate(w=float(TEMPLATE_W), h=float(TEMPLATE_H))
    ws = Workspace(root=ws_dir)
    ws.ensure()
    win = MainWindow(ws)
    win.current_project = project
    win.active_blot_id = "blot_01"
    ws.save_project(project)
    win.refresh_previews()
    return win


def _bright_block():
    arr = np.full((TEMPLATE_H, TEMPLATE_W), 30000, dtype=np.uint16)
    arr[20:50, 20:50] = 45000
    return arr


class TestReadout:

    def test_readout_follows_levels_with_no_extra_log_entry(self, qapp, tmp_path):
        win = _window(tmp_path, _bright_block())
        lbl = win.levels_clipping_lbl
        assert lbl.text() == "Clipped: 0.0 % white, 0.0 % black"
        assert "b45309" not in lbl.styleSheet()

        log = win.current_project.operation_log
        n = len(log)
        win.white_value_edit.setText("40000")
        win._on_white_value_edited()            # a typed edit: one logged levels change
        new = log[n:]
        assert len(new) == 1 and new[0].field.startswith("display.levels")
        assert lbl.text() == "Clipped: 3.0 % white (solid), 0.0 % black"
        assert "b45309" in lbl.styleSheet()
        assert "900 px (3.0 %), 784 in solid regions" in lbl.toolTip()
        assert "0 were already at full scale and 0 at zero in the source" in lbl.toolTip()

    def test_readout_refresh_is_display_only(self, qapp, tmp_path):
        win = _window(tmp_path, _bright_block())
        project_file = win.workspace.projects_dir / win.current_project.project.id / "project.json"
        before_log = list(win.current_project.operation_log)
        before_json = win.current_project.model_dump_json()
        before_bytes = project_file.read_bytes()
        mtime = project_file.stat().st_mtime_ns
        win._levels_clipping_cache.clear()      # force the computed (uncached) path
        win._update_levels_clipping_readout()
        assert win.current_project.operation_log == before_log
        assert win.current_project.model_dump_json() == before_json
        assert project_file.read_bytes() == before_bytes
        assert project_file.stat().st_mtime_ns == mtime

    def test_readout_follows_the_active_blot(self, qapp, tmp_path):
        win = _window(tmp_path, _bright_block())
        win.prov_blot_combo.setCurrentIndex(win.prov_blot_combo.findData("blot_02"))
        assert win.active_blot_id == "blot_02"
        assert win.levels_clipping_lbl.text() == "Clipped: 3.0 % white (solid), 0.0 % black"

    def test_cached_readout_equals_a_fresh_measurement(self, qapp, tmp_path):
        win = _window(tmp_path, _bright_block())
        win.active_blot_id = "blot_02"
        cached = win._active_levels_clipping()
        win._levels_clipping_cache.clear()
        assert win._active_levels_clipping() == cached


# ---------------------------------------------------------------------------
# Grammar and the readout's error path
# ---------------------------------------------------------------------------

def _counts(white, black, full, zero, white_solid=9, black_solid=0, total=1000):
    return {
        "total_pixels": total, "out_of_source_count": 0,
        "white_count": white, "white_fraction": white / total, "white_solid_count": white_solid,
        "black_count": black, "black_fraction": black / total, "black_solid_count": black_solid,
        "source_at_full_scale_count": full, "source_at_zero_count": zero,
    }


class TestGrammar:

    @pytest.mark.parametrize("white,black,full,zero,sentence", [
        (12, 0, 1, 0, "Of these pixels, 1 was already at full scale and 0 at zero in the source."),
        (12, 3, 0, 1, "Of these pixels, 0 were already at full scale and 1 at zero in the source."),
        (12, 0, 12, 0, "Of these pixels, 12 were already at full scale and 0 at zero in the source."),
    ])
    def test_warning_source_sentence(self, white, black, full, zero, sentence):
        assert sentence in levels_clipping_warning(_counts(white, black, full, zero))

    def test_tooltip_single_clipped_pixel(self):
        from pysternblot.ui.main_window import levels_clipping_readout
        _text, tooltip, warns = levels_clipping_readout(_counts(1, 0, 1, 0, white_solid=0))
        assert "Of this pixel, 1 was already at full scale and 0 at zero in the source." in tooltip
        assert not warns

    def test_tooltip_without_clipping_has_no_source_sentence(self):
        from pysternblot.ui.main_window import levels_clipping_readout
        _text, tooltip, _warns = levels_clipping_readout(_counts(0, 0, 0, 0, white_solid=0))
        assert "Of these" not in tooltip and "Of this" not in tooltip


class TestReadoutErrors:

    def test_failure_is_logged_and_the_readout_blanked(self, qapp, tmp_path, caplog, monkeypatch):
        win = _window(tmp_path, _bright_block())
        assert win.levels_clipping_lbl.text()

        def boom():
            raise RuntimeError("measurement failed")
        monkeypatch.setattr(win, "_active_levels_clipping", boom)
        with caplog.at_level("ERROR", logger="pysternblot.ui.main_window"):
            win._update_levels_clipping_readout()
        assert win.levels_clipping_lbl.text() == "" and win.levels_clipping_lbl.toolTip() == ""
        (record,) = [r for r in caplog.records if r.name == "pysternblot.ui.main_window"]
        assert record.exc_info and "measurement failed" in str(record.exc_info[1])
