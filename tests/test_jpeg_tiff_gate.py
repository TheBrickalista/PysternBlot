# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only

"""
JPEG is hard-rejected at all import entry points, including JPEG data
hidden inside a TIFF container (Compression 6, 7 or 34892).

  - detect_lossy_jpeg (pysternblot/image_utils.py): checks only the pages
    the loaders read as image data -- never SubIFDs or reduced-resolution
    pyramid levels, so tiled, pyramidal LI-COR exports still pass.
  - _ProjectIOMixin._check_jpeg_and_8bit: refuses such a file, names what
    was detected, and never reaches the 8-bit check.

imagecodecs is not installed, so tifffile cannot write JPEG data. Real JPEG
data comes from Pillow's libtiff writer (8-bit only: libtiff refuses 16-bit
JPEG). Every other case is an uncompressed tifffile TIFF whose Compression
tag is patched in place; the gate must reject before any decoding, so the
pixel data never needs to be valid JPEG.
"""

from __future__ import annotations

import os
import struct
import sys
from pathlib import Path

import numpy as np
import pytest
import tifffile
from PIL import Image

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

from pysternblot import image_utils
from pysternblot.image_utils import JPEG_FILE, detect_lossy_jpeg
from pysternblot.ui import project_io_mixin as project_io_mixin_module
from pysternblot.ui.project_io_mixin import _ProjectIOMixin

TESTS_DIR = Path(__file__).parent


# ---------------------------------------------------------------------------
# Fixture builders
# ---------------------------------------------------------------------------

def _patch_compression(path: Path, page_index: int, value: int) -> None:
    """Overwrite the Compression tag (259) of main-chain IFD page_index."""
    with tifffile.TiffFile(str(path)) as tif:
        tag = tif.pages[page_index].tags[259]
        offset, byteorder = tag.valueoffset, tif.byteorder
    with open(path, "r+b") as f:
        f.seek(offset)
        f.write(struct.pack(byteorder + "H", value))
    with tifffile.TiffFile(str(path)) as tif:
        assert int(tif.pages[page_index].tags[259].value) == value


def _patch_subifd_compression(path: Path, level: int, value: int) -> None:
    """Overwrite the Compression tag of pyramid level `level` (a SubIFD)."""
    with tifffile.TiffFile(str(path)) as tif:
        tag = tif.series[0].levels[level].pages[0].tags[259]
        offset, byteorder = tag.valueoffset, tif.byteorder
    with open(path, "r+b") as f:
        f.seek(offset)
        f.write(struct.pack(byteorder + "H", value))


def _plain_tiff(path: Path, dtype=np.uint16) -> Path:
    tifffile.imwrite(str(path), np.full((32, 32), 100, dtype=dtype))
    return path


def _real_jpeg_tiff_8bit(path: Path) -> Path:
    arr = np.random.default_rng(0).integers(0, 255, (64, 64), dtype=np.uint8)
    Image.fromarray(arr).save(str(path), compression="jpeg")
    with tifffile.TiffFile(str(path)) as tif:
        assert int(tif.pages[0].tags[259].value) == 7  # genuine JPEG data
    return path


def _multipage(path: Path, n: int = 3) -> Path:
    with tifffile.TiffWriter(str(path)) as tf:
        for i in range(n):
            tf.write(np.full((32, 32), 100 * (i + 1), dtype=np.uint16),
                     photometric="minisblack")
    return path


def _subifd_pyramid(path: Path) -> Path:
    base = np.zeros((256, 256), dtype=np.uint16)
    with tifffile.TiffWriter(str(path)) as tf:
        tf.write(base, tile=(64, 64), subifds=2, photometric="minisblack")
        tf.write(base[::2, ::2], tile=(64, 64), subfiletype=1, photometric="minisblack")
        tf.write(base[::4, ::4], tile=(64, 64), subfiletype=1, photometric="minisblack")
    return path


def _main_chain_pyramid(path: Path, dtype=np.float16) -> Path:
    """LI-COR Image Studio layout: tiled, reduced levels in the main chain."""
    full = np.zeros((256, 256), dtype=dtype)
    with tifffile.TiffWriter(str(path)) as tf:
        for level in range(4):
            step = 2 ** level
            tf.write(full[::step, ::step], tile=(128, 128), photometric="minisblack",
                     subfiletype=1 if level > 0 else 0)
    return path


# ---------------------------------------------------------------------------
# detect_lossy_jpeg: rejected
# ---------------------------------------------------------------------------

def test_plain_jpeg_rejected(tmp_path):
    p = tmp_path / "blot.jpg"
    Image.new("L", (16, 16)).save(str(p), format="JPEG")
    assert detect_lossy_jpeg(p) == JPEG_FILE


def test_plain_jpeg_with_tif_extension_rejected(tmp_path):
    p = tmp_path / "blot.tif"
    Image.new("L", (16, 16)).save(str(p), format="JPEG")
    assert detect_lossy_jpeg(p) == JPEG_FILE


def test_8bit_tiff_with_real_jpeg_data_rejected(tmp_path):
    p = _real_jpeg_tiff_8bit(tmp_path / "j8.tif")
    assert detect_lossy_jpeg(p) == "TIFF with JPEG compression (Compression = 7)"


@pytest.mark.parametrize("value, name", [
    (6, "old-style JPEG"),
    (7, "JPEG"),
    (34892, "lossy JPEG"),
])
@pytest.mark.parametrize("dtype", [np.uint8, np.uint16])
def test_tiff_with_jpeg_compression_tag_rejected(tmp_path, dtype, value, name):
    p = _plain_tiff(tmp_path / "patched.tif", dtype)
    _patch_compression(p, 0, value)
    assert detect_lossy_jpeg(p) == f"TIFF with {name} compression (Compression = {value})"


@pytest.mark.parametrize("page", [0, 1, 2])
def test_multipage_with_one_jpeg_page_rejected(tmp_path, page):
    p = _multipage(tmp_path / "multi.tif")
    _patch_compression(p, page, 7)
    result = detect_lossy_jpeg(p)
    assert result == f"TIFF with JPEG compression (Compression = 7, page {page + 1} of 3)"


@pytest.mark.parametrize("kind", ["imagej", "ome"])
def test_imagej_and_ome_multipage_with_jpeg_page2_rejected(tmp_path, kind):
    # Series detection on these files can turn cached pages 1+ into
    # tag-less TiffFrames; the helper must still read page 2 as a full page.
    p = tmp_path / ("stack.ome.tif" if kind == "ome" else "stack.tif")
    stack = np.full((3, 32, 32), 100, dtype=np.uint16)
    tifffile.imwrite(str(p), stack, **{kind: True})
    with tifffile.TiffFile(str(p)) as tif:
        assert len(tif.pages) == 3
        assert getattr(tif, f"is_{kind}")
    _patch_compression(p, 1, 7)
    assert detect_lossy_jpeg(p) == "TIFF with JPEG compression (Compression = 7, page 2 of 3)"


def test_programming_error_is_not_swallowed(tmp_path, monkeypatch):
    p = _plain_tiff(tmp_path / "plain.tif")

    def _broken(*_a, **_k):
        raise AttributeError("bug in the helper")
    monkeypatch.setattr(image_utils, "_tag_int", _broken)
    with pytest.raises(AttributeError, match="bug in the helper"):
        detect_lossy_jpeg(p)


def test_main_chain_pyramid_with_jpeg_level0_rejected(tmp_path):
    p = _main_chain_pyramid(tmp_path / "licor.tif")
    _patch_compression(p, 0, 7)
    assert detect_lossy_jpeg(p) is not None


def test_subifd_pyramid_with_jpeg_level0_rejected(tmp_path):
    p = _subifd_pyramid(tmp_path / "pyr.tif")
    _patch_compression(p, 0, 7)
    assert detect_lossy_jpeg(p) is not None


# ---------------------------------------------------------------------------
# detect_lossy_jpeg: accepted
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("level", [1, 2])
def test_subifd_pyramid_with_jpeg_reduced_level_accepted(tmp_path, level):
    p = _subifd_pyramid(tmp_path / "pyr.tif")
    _patch_subifd_compression(p, level, 7)
    assert detect_lossy_jpeg(p) is None


@pytest.mark.parametrize("dtype", [np.float16, np.uint16])
@pytest.mark.parametrize("level", [1, 3])
def test_main_chain_pyramid_with_jpeg_reduced_level_accepted(tmp_path, level, dtype):
    p = _main_chain_pyramid(tmp_path / "licor.tif", dtype)
    _patch_compression(p, level, 7)
    assert detect_lossy_jpeg(p) is None


@pytest.mark.parametrize("dtype", [np.uint8, np.uint16, np.float32])
def test_uncompressed_tiff_accepted(tmp_path, dtype):
    assert detect_lossy_jpeg(_plain_tiff(tmp_path / "plain.tif", dtype)) is None


def test_deflate_tiff_tifffile_accepted(tmp_path):
    p = tmp_path / "deflate.tif"
    tifffile.imwrite(str(p), np.full((32, 32), 100, np.uint16), compression="zlib")
    assert detect_lossy_jpeg(p) is None


@pytest.mark.parametrize("compression, tag", [("tiff_lzw", 5), ("tiff_adobe_deflate", 8)])
@pytest.mark.parametrize("dtype", [np.uint8, np.uint16])
def test_lzw_and_deflate_tiff_accepted(tmp_path, compression, tag, dtype):
    p = tmp_path / f"{compression}.tif"
    Image.fromarray(np.full((32, 32), 100, dtype=dtype)).save(
        str(p), compression=compression)
    with tifffile.TiffFile(str(p)) as tif:
        assert int(tif.pages[0].tags[259].value) == tag
    assert detect_lossy_jpeg(p) is None


def test_png_accepted(tmp_path):
    p = tmp_path / "blot.png"
    Image.new("I;16", (16, 16)).save(str(p))
    assert detect_lossy_jpeg(p) is None


def test_unparseable_tiff_left_to_the_loader(tmp_path):
    p = tmp_path / "truncated.tif"
    p.write_bytes(b"II*\x00\xff\xff\xff\x7f")
    assert detect_lossy_jpeg(p) is None


@pytest.mark.parametrize("name", [
    "20260507-142651-[IRlong].tif",
    "20260507-142651-[IRshort].tif",
    "rhoa 20260220_131003_Ch_Chemi.tif",
])
def test_instrument_fixtures_accepted(name):
    assert detect_lossy_jpeg(TESTS_DIR / name) is None


# ---------------------------------------------------------------------------
# Gate level: _check_jpeg_and_8bit
# ---------------------------------------------------------------------------

_REAL_CRITICAL = QMessageBox.critical


@pytest.fixture(autouse=True)
def _real_critical(monkeypatch):
    # tests/conftest.py guards modal dialogs; these tests drive the critical
    # box for real.
    monkeypatch.setattr(QMessageBox, "critical", _REAL_CRITICAL)


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv)
    return app


class _ImportHost(QWidget, _ProjectIOMixin):
    pass


def _run_and_dismiss(path: Path) -> tuple[bool, list[str]]:
    """Run the gate; read and accept the critical box it shows."""
    shown: list[str] = []

    def fire():
        dlg = QApplication.activeModalWidget()
        if not isinstance(dlg, QMessageBox):
            QTimer.singleShot(10, fire)
            return
        QTimer.singleShot(10_000, lambda: dlg.isVisible() and dlg.done(-1))
        shown.append(dlg.text())
        dlg.accept()

    QTimer.singleShot(0, fire)
    result = _ImportHost()._check_jpeg_and_8bit(str(path))
    return result, shown


@pytest.fixture
def no_bit_depth_check(monkeypatch):
    calls: list = []
    monkeypatch.setattr(
        project_io_mixin_module, "get_bit_depth",
        lambda p: calls.append(p) or pytest.fail("8-bit check ran for a JPEG source"),
    )
    return calls


def test_gate_rejects_jpeg_compressed_tiff(qapp, tmp_path, no_bit_depth_check):
    p = _real_jpeg_tiff_8bit(tmp_path / "j8.tif")
    result, shown = _run_and_dismiss(p)
    assert result is False
    assert len(shown) == 1
    text = shown[0]
    assert "Detected: TIFF with JPEG compression (Compression = 7)." in text
    assert "JPEG-compressed inside the TIFF container" in text
    assert "uncompressed (or LZW/Deflate) TIFF" in text
    assert no_bit_depth_check == []


def test_gate_rejects_16bit_tiff_with_jpeg_tag(qapp, tmp_path, no_bit_depth_check):
    p = _plain_tiff(tmp_path / "j16.tif", np.uint16)
    _patch_compression(p, 0, 34892)
    result, shown = _run_and_dismiss(p)
    assert result is False
    assert len(shown) == 1 and "(Compression = 34892)" in shown[0]
    assert no_bit_depth_check == []


def test_gate_plain_jpeg_keeps_message(qapp, tmp_path, no_bit_depth_check):
    p = tmp_path / "blot.jpg"
    Image.new("L", (16, 16)).save(str(p), format="JPEG")
    result, shown = _run_and_dismiss(p)
    assert result is False
    assert len(shown) == 1
    assert "JPEG is not accepted as a blot source" in shown[0]
    assert f"Detected: {JPEG_FILE}." in shown[0]
    assert "TIFF container" not in shown[0]


def test_gate_accepts_pyramid_with_jpeg_reduced_level(qapp, tmp_path, monkeypatch):
    p = _main_chain_pyramid(tmp_path / "licor.tif")
    _patch_compression(p, 2, 7)

    def _fail(*a, **k):
        raise AssertionError("unexpected dialog")
    monkeypatch.setattr(QMessageBox, "critical", _fail)
    monkeypatch.setattr(QMessageBox, "exec", _fail)
    assert _ImportHost()._check_jpeg_and_8bit(str(p)) is True
