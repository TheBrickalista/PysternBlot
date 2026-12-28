# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only

"""Lab-book attachments in project archives and in the Pyblication
plugin: stored byte for byte under assets/<sha256>/, carried and verified
like every asset, and listed by identify() as sidecars."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest
import test_pyblication_plugin as base
from test_lab_book import T0, make_project
from test_lab_book_attachments import _attach, _jpeg, _pdf
from test_pyblication_conformance import check_identification

from pysternblot import labbook, plugin
from pysternblot.storage import Workspace, sha256_file


def _ws(root: Path) -> Workspace:
    ws = Workspace(root=root)
    ws.ensure()
    return ws


def _with_attachments(tmp_path):
    ws = _ws(tmp_path / "ws")
    project = make_project([])
    photo = _jpeg(tmp_path / "gel photo.jpg", gps=True)
    protocol = _pdf(tmp_path / "protocol.pdf")
    refs = [_attach(project, ws, photo), _attach(project, ws, protocol, kind="protocol")]
    ws.save_project(project)
    return ws, project, refs, (photo, protocol)


def test_stored_byte_exact_under_its_hash(tmp_path):
    ws, _project, refs, files = _with_attachments(tmp_path)
    for ref, src in zip(refs, files):
        stored = labbook.attachment_file(ws, ref.sha256)
        assert stored.parent == ws.assets_dir / ref.sha256
        assert stored.name.startswith("original.")
        assert stored.read_bytes() == src.read_bytes()
        assert sha256_file(str(stored)) == ref.sha256


def test_archive_round_trip(tmp_path):
    ws, project, refs, files = _with_attachments(tmp_path)
    archive = tmp_path / "p.pbarchive"
    ws.export_archive([project.project.id], archive, "test")
    with zipfile.ZipFile(archive) as zf:
        manifest = json.loads(zf.read("pbarchive/manifest.json"))
        assert {r.sha256 for r in refs} <= set(manifest["asset_sha256s"])
        names = zf.namelist()
    for ref in refs:
        assert any(n.startswith(f"pbarchive/assets/{ref.sha256}/original.") for n in names)

    other = _ws(tmp_path / "other")
    result = other.import_archive(archive, "test")
    assert result.integrity_errors == []
    assert result.imported_project_ids == [project.project.id]
    loaded = other.load_project(str(other.projects_dir / project.project.id / "project.json"))
    assert [a.sha256 for a in loaded.lab_book.attachments] == [r.sha256 for r in refs]
    for ref, src in zip(refs, files):
        assert labbook.attachment_file(other, ref.sha256).read_bytes() == src.read_bytes()
    assert loaded.assets == {}
    report = labbook.lab_book_report(loaded, other)
    assert [a["present_in_workspace"] for a in report["attachments"]] == [True, True]


def test_changed_attachment_detected_on_import(tmp_path):
    ws, project, refs, _files = _with_attachments(tmp_path)
    archive = tmp_path / "p.pbarchive"
    ws.export_archive([project.project.id], archive, "test")
    tampered = tmp_path / "tampered.pbarchive"
    target = refs[0].sha256
    with zipfile.ZipFile(archive) as src, zipfile.ZipFile(tampered, "w") as dst:
        for info in src.infolist():
            data = src.read(info)
            if info.filename.startswith(f"pbarchive/assets/{target}/"):
                data = data[:-2] + b"\x00\xd9"         # one byte changed
            dst.writestr(info, data)
    other = _ws(tmp_path / "other")
    result = other.import_archive(tampered, "test")
    assert any("SHA256 mismatch" in e and target[:12] in e for e in result.integrity_errors)
    assert not (other.assets_dir / target).exists()


def test_archive_of_a_project_missing_an_attachment_is_refused(tmp_path):
    ws, project, refs, _files = _with_attachments(tmp_path)
    labbook.attachment_file(ws, refs[1].sha256).unlink()
    with pytest.raises(FileNotFoundError, match=refs[1].sha256):
        ws.export_archive([project.project.id], tmp_path / "p.pbarchive", "test")
    assert not (tmp_path / "p.pbarchive").exists()


# ---------------------------------------------------------------------------
# Pyblication plugin
# ---------------------------------------------------------------------------

ws = base.ws


def test_plugin_lists_attachments_as_sidecars(ws, tmp_path):
    a1 = base._asset(ws, b"blot one pixels")
    project = base._project("proj_att", "Attachments", [base._blot("b1", a1)])
    workspace = Workspace(root=ws)
    photo = _jpeg(tmp_path / "photo.jpg")
    ref = _attach(project, workspace, photo, when=T0)
    export = tmp_path / "out" / "figure.svg"
    export.parent.mkdir()
    export.write_text("<svg>figure</svg>")
    base._log_export(project, export, "2026-12-20T09:00:00+00:00")
    base._save(ws, project)

    r = plugin.identify(str(export))
    check_identification(r)
    sidecars = [m for m in r["members"] if m["role"] == "sidecar"]
    assert sidecars == [{
        "path": str((ws / "assets" / ref.sha256 / "original.jpg").absolute()),
        "role": "sidecar",
        "name": f"attachments/{ref.sha256}/original.jpg",
        "sha256": ref.sha256,
    }]
    assert ref.sha256 not in {m.get("sha256") for m in r["members"] if m["role"] != "sidecar"}
