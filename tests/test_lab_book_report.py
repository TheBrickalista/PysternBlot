# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only

"""Integrity report v5: the lab_book section. Methods data in clear; notes
only as hashes, never their text or salt, in the JSON, the HTML, the
detailed report or the log."""

from __future__ import annotations

import json

from test_lab_book import T1, T2, _blot, make_full_lab_book, make_project

from pysternblot import labbook
from pysternblot.integrity import (
    build_detailed_integrity_report,
    build_integrity_report,
    write_integrity_html,
    write_integrity_json,
)
from pysternblot.models import AntibodyRecord
from pysternblot.storage import Workspace

SENTINEL = "SENTINEL-7f3a lab note text, private"
SENTINEL_2 = "SENTINEL-c41d corrected text"


def _ws(tmp_path) -> Workspace:
    ws = Workspace(root=tmp_path / "ws")
    ws.ensure()
    return ws


def _project_with_notes():
    project = make_project()
    make_full_lab_book(project)
    v1 = labbook.add_entry(project, SENTINEL, timestamp_utc=T1, author="E.B.",
                           experiment_date="2026-12-15", links=[{"kind": "blot", "blot_id": "b1"}])
    labbook.revise_entry(project, v1.entry_id, SENTINEL_2, timestamp_utc=T2, author="X.Y.")
    return project


def _outputs(tmp_path, project) -> dict[str, str]:
    ws = _ws(tmp_path)
    report = build_integrity_report(project, ws)
    detailed = build_detailed_integrity_report(project, ws)
    json_path = write_integrity_json(report, tmp_path / "report.json")
    html_path = write_integrity_html(report, tmp_path / "report.html")
    detailed_path = write_integrity_json(detailed, tmp_path / "detailed.json")
    detailed_html = write_integrity_html(detailed, tmp_path / "detailed.html")
    return {
        "json": json_path.read_text(encoding="utf-8"),
        "html": html_path.read_text(encoding="utf-8"),
        "detailed": detailed_path.read_text(encoding="utf-8"),
        "detailed_html": detailed_html.read_text(encoding="utf-8"),
        "log": json.dumps([e.model_dump(mode="json") for e in project.operation_log],
                          ensure_ascii=False),
    }


def test_without_lab_book(tmp_path):
    project = make_project()
    ws = _ws(tmp_path)
    report = build_integrity_report(project, ws)
    assert report["schema"] == "pysternblot.integrity_report.v5"
    assert report["lab_book"] == {"present": False}
    html = write_integrity_html(report, tmp_path / "r.html").read_text(encoding="utf-8")
    assert "<h2>Lab book</h2>" not in html


def test_section_shape(tmp_path):
    project = _project_with_notes()
    section = build_integrity_report(project, _ws(tmp_path))["lab_book"]
    assert section["present"] is True
    assert section["sha256"] == labbook.lab_book_sha256(project.lab_book)
    assert set(section) == {"present", "schema_version", "sha256", "antibodies", "methods",
                            "probes", "gels", "gel_links", "entries", "attachments",
                            "problems", "clock_note", "figure_rows"}
    ab = section["antibodies"][0]
    assert (ab["catalog_number"], ab["rrid"], ab["rrid_status"]) == ("2118", "RRID:AB_561053", "valid")
    assert section["probes"][0]["primary_dilution"] == "1:1000"
    assert section["probes"][0]["missing_references"] == ["blot_id"]   # no blot b1 in this panel
    gel = section["gels"][0]
    assert gel["lanes"][1] == {"sample": "HeLa 1", "values": ["siCtrl"], "volume_ul": 15.0,
                               "protein_ug": 20.0, "ladder": False, "marker_set_id": None,
                               "note": ""}
    assert section["gel_links"][0]["first_lane"] == 2
    entries = section["entries"]
    assert (entries["versions"], entries["notes"], entries["verification"]) == (2, 1, "ok")
    item = entries["items"][1]
    assert set(item) == {"entry_id", "version", "created_utc", "experiment_date", "author",
                         "sha256", "supersedes_sha256", "withdrawn", "links", "status"}
    assert (item["author"], item["experiment_date"], item["status"]) == ("X.Y.", "2026-12-15", "ok")
    assert item["links"] == [{"kind": "blot", "blot_id": "b1", "channel_index": None,
                              "gel_id": None, "missing": True}]


def test_present_blot_is_not_missing(tmp_path):
    project = make_project([_blot("b1")])
    make_full_lab_book(project)
    section = build_integrity_report(project, _ws_with_asset(tmp_path))["lab_book"]
    assert section["probes"][0]["missing_references"] == []


def _ws_with_asset(tmp_path) -> Workspace:
    """_blot's asset, so the blot record can be built."""
    import io

    import numpy as np
    import tifffile
    ws = _ws(tmp_path)
    buf = io.BytesIO()
    tifffile.imwrite(buf, np.zeros((60, 120), dtype=np.uint16))
    d = ws.assets_dir / ("a" * 64)
    d.mkdir(parents=True)
    (d / "original.tif").write_bytes(buf.getvalue())
    return ws


def test_note_text_and_salts_never_published(tmp_path):
    project = _project_with_notes()
    outputs = _outputs(tmp_path, project)
    salts = [e.salt for e in project.lab_book.entries]
    for name, text in outputs.items():
        for secret in (SENTINEL, SENTINEL_2, "SENTINEL", *salts):
            assert secret not in text, (name, secret)
    # ...while the hashes and authors are published.
    for e in project.lab_book.entries:
        assert labbook.entry_sha256(e) in outputs["json"]
        assert labbook.entry_sha256(e) in outputs["html"]
    assert "X.Y." in outputs["html"] and "Author (as typed, not verified)" in outputs["html"]


def test_html_states_the_clock_and_escapes(tmp_path):
    project = _project_with_notes()
    project.lab_book.antibodies.append(AntibodyRecord(id="ab_x", name="<script>alert(1)</script>"))
    html = _outputs(tmp_path, project)["html"]
    assert "Dates from the computer&#x27;s clock; tamper-evident, not tamper-proof." in html
    assert "<script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html


def test_verification_problem_shown(tmp_path):
    project = _project_with_notes()
    project.lab_book.entries[-1].text = "edited outside"
    section = build_integrity_report(project, _ws(tmp_path))["lab_book"]
    assert section["entries"]["verification"] == "changed"
    assert section["entries"]["items"][-1]["status"] == "changed"
