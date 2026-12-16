# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only

"""presets/lab_library.json: the application-level lab book library."""

from __future__ import annotations

import json

from pysternblot.models import AntibodyRecord, LabLibrary, MethodPreset
from pysternblot.storage import Workspace


def _ws(tmp_path) -> Workspace:
    ws = Workspace(root=tmp_path / "ws")
    ws.ensure()
    return ws


def test_ensure_creates_an_empty_library(tmp_path):
    ws = _ws(tmp_path)
    data = json.loads(ws.lab_library_file.read_text(encoding="utf-8"))
    assert data == {"schema_version": 1, "antibodies": [], "methods": []}
    assert ws.read_lab_library() == (LabLibrary(), None)


def test_round_trip_strict_json(tmp_path):
    ws = _ws(tmp_path)
    library = LabLibrary(
        antibodies=[AntibodyRecord(id="ab_1", name="anti-β-actin", rrid="RRID:AB_2223172")],
        methods=[MethodPreset(id="meth_1", kind="transfer", name="Wet, 100 V, 1 h",
                              text="Towbin, 20 % methanol, 4 °C")],
    )
    ws.save_lab_library(library)
    text = ws.lab_library_file.read_text(encoding="utf-8")
    assert "β" in text and "°" in text                  # UTF-8, not \\u escapes
    json.loads(text, parse_constant=lambda c: (_ for _ in ()).throw(ValueError(c)))
    assert ws.load_lab_library() == library


def test_existing_file_is_not_replaced_by_ensure(tmp_path):
    ws = _ws(tmp_path)
    ws.save_lab_library(LabLibrary(antibodies=[AntibodyRecord(id="ab_1", name="x")]))
    ws.ensure()
    assert ws.load_lab_library().antibodies[0].name == "x"


def test_missing_file_is_recreated(tmp_path):
    ws = _ws(tmp_path)
    ws.lab_library_file.unlink()
    assert ws.read_lab_library() == (LabLibrary(), None)
    assert ws.lab_library_file.exists()


def test_corrupt_file_loads_empty_and_is_left_as_it_is(tmp_path):
    ws = _ws(tmp_path)
    for broken in (b"{not json", b'{"antibodies": [{"name": "no id"}]}', b"\xff\xfe\x00"):
        ws.lab_library_file.write_bytes(broken)
        library, error = ws.read_lab_library()
        assert library == LabLibrary()
        assert error is not None and "lab_library.json" in error
        assert ws.load_lab_library() == LabLibrary()
        assert ws.lab_library_file.read_bytes() == broken
