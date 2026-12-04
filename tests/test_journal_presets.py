# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only

"""
Journal page presets (pysternblot/resources/journal_presets.json).

The file is a byte-identical copy of Pycrograph's reference list:
  - its SHA-256 is pinned here (a deliberate update changes the pin, in
    both repositories);
  - when a sibling Pycrograph checkout exists, the two files must be equal
    (skipped otherwise, e.g. in CI);
  - the loader validates it like Pycrograph's, without importing Pycrograph.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import pytest
from pydantic import ValidationError

from pysternblot import journal_presets as jp
from pysternblot.models import CanvasPreset

# Pycrograph resources/journal_presets.json (schema 1, 57 presets, checked 2026-11-25).
PINNED_SHA256 = "c0a99d8f9f59865699ad9e154557679174ee4c568b854cc80ed3fa355ddfce73"

RESOURCE = Path(jp.__file__).parent / "resources" / jp.RESOURCE


def _sibling() -> Path:
    root = os.environ.get("PYCROGRAPH_REPO")
    base = Path(root).expanduser() if root else Path.home() / "GitHub" / "Pycrograph"
    return base / "pycrograph" / "resources" / "journal_presets.json"


def test_pinned_sha256():
    assert hashlib.sha256(RESOURCE.read_bytes()).hexdigest() == PINNED_SHA256


def test_identical_to_pycrograph_when_present():
    sibling = _sibling()
    if not sibling.is_file():
        pytest.skip(f"no Pycrograph checkout at {sibling}")
    assert RESOURCE.read_bytes() == sibling.read_bytes(), (
        "journal_presets.json differs from Pycrograph's: copy it byte for byte "
        "and update PINNED_SHA256")


def test_bundled_catalog_loads():
    cat = jp.load_catalog()
    assert cat.schema_ == jp.SCHEMA == 1
    assert len(cat.presets) == 57
    nature = cat.get("Nature double column")
    assert (nature.width_mm, nature.max_height_mm, nature.dpi) == (183, 170, 300)
    assert "Nature Portfolio" in cat.publishers()
    assert all(p.publisher == "Nature Portfolio" for p in cat.by_publisher("Nature Portfolio"))


def test_snapshot_keeps_the_rules():
    entry = jp.load_catalog().get("Nature single column")
    snap = entry.snapshot()
    assert isinstance(snap, CanvasPreset)
    assert snap.model_dump() == {
        "name": "Nature single column", "publisher": "Nature Portfolio",
        "width_mm": 89.0, "max_height_mm": 170.0, "dpi": 300, "font_family": "Arial",
        "font_size_pt": 7.0, "font_min_pt": 5.0, "font_max_pt": 7.0, "min_line_pt": 0.25,
    }


def test_publisher_widths():
    widths = jp.publisher_widths("Nature Portfolio")
    assert [w for w, _names in widths] == [89, 120, 136, 180, 183]      # distinct, narrowest first
    assert widths[0][1] == ["Nature single column"]
    cell = dict(jp.publisher_widths("Cell Press"))
    assert len(cell[114.0]) == 2                                        # two presets, one width
    assert jp.publisher_widths("No such publisher") == jp.publisher_widths(None) == []
    assert jp.narrowest_width_mm("Nature Portfolio", 1.0) == 89
    assert jp.narrowest_width_mm(None, 42.0) == 42.0


def _valid() -> dict:
    return json.loads(RESOURCE.read_text(encoding="utf-8"))


def _first(data: dict) -> dict:
    return data["presets"][0]


@pytest.mark.parametrize("mutate", [
    lambda d: d.__setitem__("schema", 2),
    lambda d: _first(d).__setitem__("surprise", 1),                    # unknown key
    lambda d: _first(d).pop("dpi"),                                     # missing field
    lambda d: _first(d).__setitem__("width_mm", 0),                     # size <= 0
    lambda d: d["presets"].append(dict(_first(d))),                     # duplicate name
    lambda d: _first(d).__setitem__("unverified", ["colour"]),          # not a field
    lambda d: _first(d).__setitem__("font_size_pt", 12),                # outside its range
    lambda d: _first(d).update(font_min_pt=8, font_max_pt=6, font_size_pt=7),
    lambda d: _first(d).__setitem__("status", "rumour"),
    lambda d: d.__setitem__("presets", []),
], ids=["schema", "unknown-key", "missing", "size", "duplicate", "unverified",
        "font-out-of-range", "font-range-inverted", "status", "empty"])
def test_invalid_catalog_is_refused(mutate):
    data = _valid()
    mutate(data)
    with pytest.raises(ValidationError):
        jp.parse_catalog(json.dumps(data))
