# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only

"""
Integrity report schema v4:

  - per-channel NIR records ("channels" on every blot record; [] for ECL),
    each with its own asset, EFFECTIVE crop (own or blot fallback), display
    and crop-region saturation computed on that channel's source and crop;
  - the lossy-source flag ("lossy_jpeg", "lossy_jpeg_warning") in every
    asset record, for JPEG and JPEG-compressed TIFF sources that bypassed
    the import gate (1.0.x projects, .pbarchive imports);
  - blot-level "modality", "display_name", "antibody_name", and the flips in
    "operations";
  - every v3 field unchanged in value.

No Qt window: projects are built directly, sources written straight into
the content-addressed asset store.
"""

from __future__ import annotations

import io
import sys
from pathlib import Path

import numpy as np
import pytest
import tifffile
from PIL import Image

sys.path.insert(0, str(Path(__file__).parent))

from test_source_export import _minimal_ladder, _minimal_project, _write_asset

from pysternblot.image_utils import (
    compute_saturation_stats,
    load_image_as_uint16,
    source_crop_window,
)
from pysternblot.integrity import (
    DETAILED_REPORT_SCHEMA,
    REPORT_SCHEMA,
    build_detailed_integrity_report,
    build_integrity_report,
    write_integrity_html,
)
from pysternblot.models import (
    AssetEntry,
    Blot,
    BlotChannel,
    Crop,
    CropTemplate,
    DisplaySettings,
    ProteinLabel,
)
from pysternblot.storage import Workspace

TESTS_DIR = Path(__file__).parent
IRLONG = TESTS_DIR / "20260507-142651-[IRlong].tif"     # Scan number 1/2
IRSHORT = TESTS_DIR / "20260507-142651-[IRshort].tif"   # Scan number 2/2

TEMPLATE_W, TEMPLATE_H = 200.0, 150.0


# ---------------------------------------------------------------------------
# Builders
# ---------------------------------------------------------------------------

def _tiff_bytes(arr: np.ndarray) -> bytes:
    buf = io.BytesIO()
    tifffile.imwrite(buf, arr)
    return buf.getvalue()


def _jpeg_bytes() -> bytes:
    buf = io.BytesIO()
    arr = np.random.default_rng(1).integers(0, 255, (120, 160), dtype=np.uint8)
    Image.fromarray(arr).save(buf, format="JPEG")
    return buf.getvalue()


def _jpeg_tiff_bytes(tmp_path: Path) -> bytes:
    """A real JPEG-compressed TIFF (Compression = 7), via Pillow's libtiff."""
    p = tmp_path / "jpeg_in_tiff.tif"
    arr = np.random.default_rng(2).integers(0, 255, (120, 160), dtype=np.uint8)
    Image.fromarray(arr).save(str(p), compression="jpeg")
    return p.read_bytes()


def _entry(ws_root: Path, sha: str, ext: str = ".tif", bits: int = 16) -> AssetEntry:
    path = ws_root / "assets" / sha / f"original{ext}"
    return AssetEntry(
        sha256=sha,
        stored_original_path=str(path),
        saturation=compute_saturation_stats(load_image_as_uint16(path), bits),
    )


def _workspace(tmp_path: Path) -> Workspace:
    ws = Workspace(root=tmp_path / "ws")
    ws.ensure()
    return ws


def _project(blots, assets):
    project = _minimal_project(blots, assets=assets)
    project.panel.crop_template = CropTemplate(w=TEMPLATE_W, h=TEMPLATE_H)
    return project


def _expected_crop_saturation(ws: Workspace, sha: str, x: float, y: float,
                              rotation_deg: float = 0.0, flip_h: bool = False,
                              flip_v: bool = False) -> dict:
    """The source pixels under the DISPLAYED crop (rotation and flips
    applied), out-of-source fill excluded."""
    arr = load_image_as_uint16(ws.asset_original_file(sha))
    values, valid = source_crop_window(arr, rotation_deg, flip_h, flip_v,
                                       round(x), round(y), int(TEMPLATE_W), int(TEMPLATE_H))
    return compute_saturation_stats(values, 16, valid=valid).model_dump()


# ---------------------------------------------------------------------------
# NIR: per-channel records
# ---------------------------------------------------------------------------

BLOT_CROP = (500.0, 900.0)       # channel 1 falls back to this
CH0_CROP = (100.0, 300.0)        # channel 0's own crop


def _nir_project(ws: Workspace, sources: tuple[bytes, bytes]):
    shas = [_write_asset(ws.root, data, ".tif") for data in sources]
    assets = {s: _entry(ws.root, s) for s in shas}
    channels = [
        BlotChannel(
            channel_index=0, asset_sha256=shas[0],
            wavelength_nm=785, filter_name="IRlong 835BP50",
            fluorophore="IRDye 800CW", antibody_name="anti-actin",
            protein_label=ProteinLabel(text="Actin", font_size_pt=7.5),
            display=DisplaySettings(levels_black=800, levels_white=30000, levels_gamma=1.4,
                                    invert=True, rotation_deg=90.0, flip_horizontal=True),
            crop=Crop(x=CH0_CROP[0], y=CH0_CROP[1], w=TEMPLATE_W, h=TEMPLATE_H),
        ),
        BlotChannel(
            channel_index=1, asset_sha256=shas[1],
            wavelength_nm=685, filter_name="IRshort 720BP20",
            antibody_name="anti-tubulin",
            protein_label=ProteinLabel(text="Tubulin"),
            display=DisplaySettings(levels_black=200, levels_white=12000),
            crop=None,                         # falls back to blot.crop
            included_in_final=False,
        ),
    ]
    blot = Blot(
        id="blot_nir", asset_sha256=shas[0],
        crop=Crop(x=BLOT_CROP[0], y=BLOT_CROP[1], w=TEMPLATE_W, h=TEMPLATE_H),
        ladder=_minimal_ladder(), protein_label=ProteinLabel(text="NIR blot"),
        modality="nir_fluorescence", display_name="Membrane 3", antibody_name="",
        channels=channels,
    )
    return _project([blot], assets), shas


class TestNirChannels:

    def test_each_channel_reports_its_own_asset_crop_levels_and_saturation(self, tmp_path):
        ws = _workspace(tmp_path)
        project, shas = _nir_project(ws, (IRLONG.read_bytes(), IRSHORT.read_bytes()))

        record = build_integrity_report(project, ws)["blots"][0]
        assert record["modality"] == "nir_fluorescence"
        assert record["display_name"] == "Membrane 3"
        assert record["antibody_name"] == ""

        ch0, ch1 = record["channels"]
        assert [ch0["channel_index"], ch1["channel_index"]] == [0, 1]   # model order

        # Own asset per channel.
        assert ch0["source_image"]["sha256"] == shas[0]
        assert ch1["source_image"]["sha256"] == shas[1]
        assert ch0["source_image"]["stored_original_sha256_check"] == shas[0]
        assert ch1["source_image"]["stored_original_sha256_check"] == shas[1]

        # Effective crop and where it comes from.
        assert ch0["crop_source"] == "channel"
        assert (ch0["crop"]["x"], ch0["crop"]["y"]) == CH0_CROP
        assert ch1["crop_source"] == "blot_fallback"
        assert (ch1["crop"]["x"], ch1["crop"]["y"]) == BLOT_CROP
        for ch in (ch0, ch1):
            assert set(ch["crop"]) == {"x", "y", "w", "h", "mode", "ladder_anchor"}
            assert ch["native_crop_px"] == {"w": int(TEMPLATE_W), "h": int(TEMPLATE_H)}

        # Own display per channel.
        assert ch0["levels"] == {"black": 800, "white": 30000, "gamma": 1.4}
        assert ch1["levels"] == {"black": 200, "white": 12000, "gamma": 1.0}
        assert (ch0["invert"], ch0["rotation_deg"], ch0["flip_horizontal"], ch0["flip_vertical"]) \
            == (True, 90.0, True, False)
        assert (ch1["invert"], ch1["rotation_deg"], ch1["flip_horizontal"], ch1["flip_vertical"]) \
            == (False, 0.0, False, False)
        assert ch0["auto_contrast"] is True and ch1["auto_contrast"] is True
        assert "γ = 1.40" in ch0["gamma_warning"]
        assert ch1["gamma_warning"] is None

        # Labels.
        assert ch0["wavelength_nm"] == 785 and ch1["wavelength_nm"] == 685
        assert ch0["filter_name"] == "IRlong 835BP50"
        assert ch0["fluorophore"] == "IRDye 800CW" and ch1["fluorophore"] is None
        assert ch0["channel_label"] is None
        assert ch0["antibody_name"] == "anti-actin" and ch1["antibody_name"] == "anti-tubulin"
        assert ch0["protein_label"] == {"text": "Actin", "font_size_pt": 7.5}
        assert ch1["protein_label"] == {"text": "Tubulin", "font_size_pt": None}
        assert ch0["included_in_final"] is True and ch1["included_in_final"] is False

        # Crop-region saturation: that channel's source, that channel's crop.
        assert ch0["source_image"]["saturation_crop_region"] == \
            _expected_crop_saturation(ws, shas[0], *CH0_CROP, 90.0, True)
        assert ch1["source_image"]["saturation_crop_region"] == \
            _expected_crop_saturation(ws, shas[1], *BLOT_CROP)

        # The combined blot-level NIR gamma warning is still there.
        assert "Nonlinear gamma on NIR channel(s): ch0 (γ=1.40)" in record["gamma_warning"]

    def test_crop_saturation_follows_each_channels_own_source_and_crop(self, tmp_path):
        """A solid saturated block inside channel 0's own DISPLAYED crop (90°,
        flipped horizontally), on both sources: channel 0 warns, channel 1
        (other source, fallback crop, no rotation) stays clean -- and would
        not, were it read through ch0's crop."""
        ws = _workspace(tmp_path)
        a = np.full((1200, 900), 1000, dtype=np.uint16)
        b = np.full((1200, 900), 1000, dtype=np.uint16)
        # Source positions of displayed crop pixels (20..40, 20..40) of ch0.
        index = np.arange(a.size, dtype=np.int64).reshape(a.shape)
        under, valid = source_crop_window(index, 90.0, True, False, int(CH0_CROP[0]),
                                          int(CH0_CROP[1]), int(TEMPLATE_W), int(TEMPLATE_H))
        assert valid[20:40, 20:40].all()
        block = np.unravel_index(under[20:40, 20:40].ravel(), a.shape)
        a[block] = 65535
        b[block] = 65535
        bx, by = int(BLOT_CROP[0]), int(BLOT_CROP[1])  # ch1's fallback crop, unrotated
        assert (b[by:by + int(TEMPLATE_H), bx:bx + int(TEMPLATE_W)] != 65535).all()
        project, _ = _nir_project(ws, (_tiff_bytes(a), _tiff_bytes(b)))

        ch0, ch1 = build_integrity_report(project, ws)["blots"][0]["channels"]
        assert ch0["source_image"]["saturation_crop_region"]["solid_saturated_count"] > 0
        assert ch1["source_image"]["saturation_crop_region"]["saturated_count"] == 0
        # Whole-image saturation is each source's own (both have the block).
        assert ch1["source_image"]["saturation"]["saturated_count"] == 400

    def test_html_has_one_sub_row_per_channel(self, tmp_path):
        ws = _workspace(tmp_path)
        project, shas = _nir_project(ws, (IRLONG.read_bytes(), IRSHORT.read_bytes()))
        html = write_integrity_html(
            build_integrity_report(project, ws), tmp_path / "r.html").read_text()

        assert html.count("↳ blot_nir ch") == 2
        assert "↳ blot_nir ch0 · 785 nm" in html
        assert "↳ blot_nir ch1 · 685 nm<br>(not in final figure)" in html
        assert "Actin<br>Antibody: anti-actin" in html
        assert "Tubulin<br>Antibody: anti-tubulin" in html
        for sha in shas:
            assert f"<code>{sha}</code>" in html
        assert "x=100.0, y=300.0, w=200, h=150</td>" in html
        assert "x=500.0, y=900.0, w=200, h=150 (fallback: blot crop)</td>" in html
        assert "<td>90.0; flip: horizontal</td>" in html
        # Levels cell: the levels, then the channel's levels-clipping line.
        assert ">800–30000, γ=1.4<br>Levels clipping: white " in html
        assert ">200–12000, γ=1.0<br>Levels clipping: white " in html
        assert "Crop region:" in html

    def test_detailed_report_carries_the_same_records(self, tmp_path):
        ws = _workspace(tmp_path)
        project, _ = _nir_project(ws, (IRLONG.read_bytes(), IRSHORT.read_bytes()))
        report = build_integrity_report(project, ws)
        detailed = build_detailed_integrity_report(project, ws)

        assert report["schema"] == REPORT_SCHEMA == "pysternblot.integrity_report.v5"
        assert detailed["schema"] == DETAILED_REPORT_SCHEMA == "pysternblot.detailed_integrity_report.v5"
        assert detailed["blots"] == report["blots"]
        assert len(detailed["blots"][0]["channels"]) == 2


# ---------------------------------------------------------------------------
# ECL: channels == [], every v3 field unchanged, flips
# ---------------------------------------------------------------------------

def _ecl_project(ws: Workspace, **display):
    arr = np.full((300, 400), 1000, dtype=np.uint16)
    arr[10:20, 10:20] = 65535
    sha = _write_asset(ws.root, _tiff_bytes(arr), ".tif")
    blot = Blot(
        id="blot_01", asset_sha256=sha,
        crop=Crop(x=5.0, y=6.0, w=TEMPLATE_W, h=TEMPLATE_H),
        ladder=_minimal_ladder(),
        protein_label=ProteinLabel(text="GAPDH", font_size_pt=8.0),
        display=DisplaySettings(levels_black=100, levels_white=50000, levels_gamma=1.0,
                                rotation_deg=90.0, **display),
        antibody_name="anti-GAPDH",
    )
    return _project([blot], {sha: _entry(ws.root, sha)}), sha


class TestEcl:

    def test_channels_empty_and_v3_fields_unchanged(self, tmp_path):
        ws = _workspace(tmp_path)
        project, sha = _ecl_project(ws)
        record = build_integrity_report(project, ws)["blots"][0]

        assert record["channels"] == []
        assert record["modality"] == "ecl"
        assert record["display_name"] is None
        assert record["antibody_name"] == "anti-GAPDH"

        # v3 fields, by value.
        assert record["blot_id"] == "blot_01"
        assert record["protein_label"] == {"text": "GAPDH", "font_size_pt": 8.0}
        assert record["gamma_warning"] is None
        ops = dict(record["operations"])
        assert ops.pop("flip_horizontal") is False      # v4 additions
        assert ops.pop("flip_vertical") is False
        assert ops.pop("levels_clipping")["warning"] is None
        assert ops.pop("native_crop_px") == {"w": TEMPLATE_W, "h": TEMPLATE_H}
        assert ops == {
            "crop": {"x": 5.0, "y": 6.0, "w": TEMPLATE_W, "h": TEMPLATE_H,
                     "mode": "absolute", "ladder_anchor": None},
            "rotation_deg": 90.0,
            "levels": {"black": 100, "white": 50000, "gamma": 1.0},
            "invert": False,
            "auto_contrast": True,
        }
        assert record["overlay"]["present"] is False and record["overlay"]["asset"] is None
        src = dict(record["source_image"])
        assert src.pop("lossy_jpeg") is None               # v4 additions
        assert src.pop("lossy_jpeg_warning") is None
        assert set(src) == {
            "sha256", "stored_original_path", "stored_original_sha256_check",
            "original_source_path", "filename", "image_mode", "bit_depth",
            "bit_depth_warning", "sample_format", "source_bits", "width_px",
            "height_px", "acquisition_metadata", "saturation",
            "saturation_crop_region", "float_display_scale", "float_scale_warning",
        }
        assert src["sha256"] == src["stored_original_sha256_check"] == sha
        assert (src["bit_depth"], src["width_px"], src["height_px"]) == (16, 400, 300)
        assert src["saturation_crop_region"] == \
            _expected_crop_saturation(ws, sha, 5.0, 6.0, 90.0)

    def test_unflipped_rotation_cell_unchanged(self, tmp_path):
        ws = _workspace(tmp_path)
        project, _ = _ecl_project(ws)
        html = write_integrity_html(
            build_integrity_report(project, ws), tmp_path / "r.html").read_text()
        assert "<td>90.0</td>" in html
        assert "flip:" not in html
        assert "↳" not in html             # no channel sub-rows for ECL

    @pytest.mark.parametrize("flips, text", [
        ({"flip_horizontal": True}, "90.0; flip: horizontal"),
        ({"flip_vertical": True}, "90.0; flip: vertical"),
        ({"flip_horizontal": True, "flip_vertical": True}, "90.0; flip: horizontal + vertical"),
    ])
    def test_flips_in_json_and_rotation_cell(self, tmp_path, flips, text):
        ws = _workspace(tmp_path)
        project, _ = _ecl_project(ws, **flips)
        report = build_integrity_report(project, ws)
        ops = report["blots"][0]["operations"]
        assert ops["flip_horizontal"] is flips.get("flip_horizontal", False)
        assert ops["flip_vertical"] is flips.get("flip_vertical", False)
        html = write_integrity_html(report, tmp_path / "r.html").read_text()
        assert f"<td>{text}</td>" in html


# ---------------------------------------------------------------------------
# Lossy-source flag
# ---------------------------------------------------------------------------

def _all_asset_records(report: dict) -> list[dict]:
    out = []
    for blot in report["blots"]:
        out.append(blot["source_image"])
        if blot["overlay"]["asset"] is not None:
            out.append(blot["overlay"]["asset"])
        out.extend(ch["source_image"] for ch in blot["channels"])
    return out


def _single_blot_project(ws: Workspace, data: bytes, ext: str, *,
                         overlay: bytes | None = None, overlay_ext: str = ".jpg"):
    sha = _write_asset(ws.root, data, ext)
    assets = {sha: _entry(ws.root, sha, ext, bits=8)}
    overlay_sha = None
    if overlay is not None:
        overlay_sha = _write_asset(ws.root, overlay, overlay_ext)
        assets[overlay_sha] = _entry(ws.root, overlay_sha, overlay_ext, bits=8)
    blot = Blot(
        id="blot_old", asset_sha256=sha, overlay_asset_sha256=overlay_sha,
        crop=Crop(x=0.0, y=0.0, w=100.0, h=80.0),
        ladder=_minimal_ladder(), protein_label=ProteinLabel(text="Old"),
    )
    project = _minimal_project([blot], assets=assets)
    project.panel.crop_template = CropTemplate(w=100.0, h=80.0)
    return project


class TestLossySource:

    @pytest.mark.parametrize("kind", ["jpeg", "jpeg_tiff"])
    def test_stored_lossy_source_flagged_in_json_and_html(self, tmp_path, kind):
        ws = _workspace(tmp_path)
        if kind == "jpeg":
            data, ext, expected = _jpeg_bytes(), ".jpg", "JPEG file"
        else:
            data, ext = _jpeg_tiff_bytes(tmp_path), ".tif"
            expected = "TIFF with JPEG compression (Compression = 7)"
        project = _single_blot_project(ws, data, ext)

        report = build_integrity_report(project, ws)
        src = report["blots"][0]["source_image"]
        assert src["lossy_jpeg"] == expected
        assert src["lossy_jpeg_warning"] == (
            f"The stored source image is JPEG-coded ({expected}): its intensities "
            f"carry lossy compression artefacts, so it is unsuitable for quantification."
        )

        html = write_integrity_html(report, tmp_path / "r.html").read_text()
        assert 'colspan="14"' in html
        assert f"⚠ blot_old source: The stored source image is JPEG-coded ({expected})" in html

        detailed = build_detailed_integrity_report(project, ws)
        assert detailed["blots"][0]["source_image"]["lossy_jpeg"] == expected

    def test_lossy_overlay_flagged(self, tmp_path):
        ws = _workspace(tmp_path)
        clean = _tiff_bytes(np.full((80, 100), 1000, dtype=np.uint16))
        project = _single_blot_project(ws, clean, ".tif", overlay=_jpeg_bytes())

        report = build_integrity_report(project, ws)
        blot = report["blots"][0]
        assert blot["source_image"]["lossy_jpeg"] is None
        assert blot["overlay"]["asset"]["lossy_jpeg"] == "JPEG file"
        html = write_integrity_html(report, tmp_path / "r.html").read_text()
        assert "⚠ blot_old membrane overlay: The stored source image is JPEG-coded" in html
        assert "⚠ blot_old source:" not in html

    def test_lossy_nir_channel_flagged(self, tmp_path):
        ws = _workspace(tmp_path)
        project, _ = _nir_project(ws, (IRLONG.read_bytes(), _jpeg_tiff_bytes(tmp_path)))
        report = build_integrity_report(project, ws)
        ch0, ch1 = report["blots"][0]["channels"]
        assert ch0["source_image"]["lossy_jpeg"] is None
        assert ch1["source_image"]["lossy_jpeg"] == "TIFF with JPEG compression (Compression = 7)"
        html = write_integrity_html(report, tmp_path / "r.html").read_text()
        assert "⚠ blot_nir channel 1 source: The stored source image is JPEG-coded" in html
        assert "⚠ blot_nir channel 0 source" not in html

    def test_clean_project_has_null_everywhere(self, tmp_path):
        ws = _workspace(tmp_path)
        nir, _ = _nir_project(ws, (IRLONG.read_bytes(), IRSHORT.read_bytes()))
        ecl, _ = _ecl_project(ws)
        clean_overlay = _single_blot_project(
            ws, _tiff_bytes(np.full((80, 100), 1000, dtype=np.uint16)), ".tif",
            overlay=_tiff_bytes(np.full((80, 100), 2000, dtype=np.uint16)), overlay_ext=".tif")
        assert clean_overlay.panel.blots[0].overlay_asset_sha256 is not None
        for project in (nir, ecl, clean_overlay):
            report = build_integrity_report(project, ws)
            records = _all_asset_records(report)
            assert records
            assert all(r["lossy_jpeg"] is None for r in records)
            assert all(r["lossy_jpeg_warning"] is None for r in records)
            html = write_integrity_html(report, tmp_path / "r.html").read_text()
            assert "JPEG-coded" not in html
