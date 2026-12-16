# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only

"""The lab book lives in project.json, so the .pbarchive manifest's
project_sha256s binds it: a changed note is caught on import."""

from __future__ import annotations

import hashlib
import json
import zipfile
from pathlib import Path

from test_lab_book import T1, make_full_lab_book, make_project

from pysternblot import labbook
from pysternblot.storage import Workspace

NOTE = "Ponceau looked even across lanes."


def _archive(tmp_path: Path) -> tuple[Path, str]:
    ws = Workspace(root=tmp_path / "src")
    ws.ensure()
    project = make_project()
    make_full_lab_book(project)
    labbook.add_entry(project, NOTE, timestamp_utc=T1, author="E.B.")
    ws.save_project(project)
    dest = tmp_path / "lab.pbarchive"
    ws.export_archive([project.project.id], dest, "test")
    return dest, project.project.id


def _rewrite(src: Path, dest: Path, pid: str, *, fix_manifest: bool) -> None:
    """Copy the archive with one character of the note changed in
    project.json; the manifest hash recomputed only if fix_manifest."""
    member = f"pbarchive/projects/{pid}/project.json"
    with zipfile.ZipFile(src) as zin:
        contents = {name: zin.read(name) for name in zin.namelist()}
    changed = contents[member].replace(NOTE.encode(), NOTE.replace("even", "evem").encode())
    assert changed != contents[member]
    contents[member] = changed
    if fix_manifest:
        manifest = json.loads(contents["pbarchive/manifest.json"])
        manifest["project_sha256s"][pid] = hashlib.sha256(changed).hexdigest()
        contents["pbarchive/manifest.json"] = json.dumps(manifest).encode()
    with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as zout:
        for name, data in contents.items():
            zout.writestr(name, data)


def _target(tmp_path: Path) -> Workspace:
    ws = Workspace(root=tmp_path / "dst")
    ws.ensure()
    return ws


def test_unchanged_archive_imports_with_the_lab_book(tmp_path):
    src, pid = _archive(tmp_path)
    ws = _target(tmp_path)
    result = ws.import_archive(src, "test")
    assert result.imported_project_ids == [pid] and result.project_integrity_verified
    project = ws.load_project(str(ws.projects_dir / pid / "project.json"))
    assert project.lab_book.entries[0].text == NOTE
    assert labbook.verify_entries(project).status == "ok"


def test_changed_note_skips_the_project(tmp_path):
    src, pid = _archive(tmp_path)
    tampered = tmp_path / "tampered.pbarchive"
    _rewrite(src, tampered, pid, fix_manifest=False)
    result = _target(tmp_path).import_archive(tampered, "test")
    assert result.imported_project_ids == []
    assert not result.project_integrity_verified
    assert any("SHA256 mismatch for project.json" in e for e in result.integrity_errors)


def test_changed_note_with_recomputed_manifest_is_caught_by_the_log(tmp_path):
    src, pid = _archive(tmp_path)
    tampered = tmp_path / "tampered.pbarchive"
    _rewrite(src, tampered, pid, fix_manifest=True)
    ws = _target(tmp_path)
    result = ws.import_archive(tampered, "test")
    assert result.imported_project_ids == [pid]
    project = ws.load_project(str(ws.projects_dir / pid / "project.json"))
    assert labbook.verify_entries(project).status == "changed"
