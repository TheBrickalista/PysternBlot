# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only

"""Lab book (1.6.0, PR 1): models, storage without a lab book, append-only
notes and their verification, salted hashes, RRID parsing, reference and
shape checks, and the live-link render key."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from pydantic import create_model

from pysternblot import labbook
from pysternblot.live_link import render_key
from pysternblot.logchain import verify_log_chain
from pysternblot.migrations import project_from_dict
from pysternblot.models import (
    AntibodyRecord,
    Blot,
    BlotChannel,
    CalibrationPoint,
    ConditionRow,
    Crop,
    GelLane,
    GelLink,
    GelPlan,
    Group,
    HeaderBlock,
    LabBook,
    Ladder,
    LaneLayout,
    Layout,
    MethodPreset,
    NotebookEntry,
    Panel,
    ProbeRecord,
    Project,
    ProjectMeta,
    ProteinLabel,
    _Model,
)
from pysternblot.storage import project_json_text

FIXTURES = Path(__file__).resolve().parent / "fixtures"
T0 = "2026-12-16T10:00:00+00:00"
T1 = "2026-12-16T11:00:00+00:00"
T2 = "2026-12-16T12:00:00+00:00"


# ---------------------------------------------------------------------------
# Builders (also used by test_lab_book_report and test_lab_book_archive)
# ---------------------------------------------------------------------------

def _blot(blot_id: str, *, nir: bool = False) -> Blot:
    return Blot(
        id=blot_id,
        asset_sha256="a" * 64,
        crop=Crop(x=0, y=0, w=100, h=50),
        ladder=Ladder(lane_index=0, marker_set_id="ms1", calibration_points=[
            CalibrationPoint(y_px=10, kda=55), CalibrationPoint(y_px=40, kda=36)]),
        protein_label=ProteinLabel(text="GAPDH"),
        modality="nir_fluorescence" if nir else "ecl",
        channels=[BlotChannel(asset_sha256="b" * 64, channel_index=0),
                  BlotChannel(asset_sha256="c" * 64, channel_index=1)] if nir else [],
    )


def make_project(blots=None, project_id: str = "proj_labbook1") -> Project:
    blots = list(blots or [])
    header = HeaderBlock(left_title="", groups=[Group(label="", n_lanes=2)],
                         condition_rows=[ConditionRow(values=["", ""])])
    return Project(
        project=ProjectMeta(id=project_id, name="Lab book test",
                            created_utc="2026-12-16T09:00:00Z", app_version="test"),
        panel=Panel(lane_layout=LaneLayout(header_block=header), blots=blots,
                    layout=Layout(order=[b.id for b in blots])),
    )


def make_full_lab_book(project: Project) -> None:
    """Methods records, a plan and a link, written directly (their editing
    helpers come with their UI)."""
    lb = labbook.ensure_lab_book(project, T0)
    lb.antibodies.append(AntibodyRecord(id="ab_1", name="anti-GAPDH (14C10)", target="GAPDH",
                                        host="rabbit", clonality="monoclonal", supplier="CST",
                                        catalog_number="2118", rrid="RRID:AB_561053"))
    lb.methods.append(MethodPreset(id="meth_1", kind="blocking", name="5 % milk, TBST, 1 h"))
    lb.probes.append(ProbeRecord(blot_id="b1", primary_antibody_id="ab_1",
                                 primary_dilution="1:1000", primary_incubation="overnight, 4 °C",
                                 blocking_id="meth_1"))
    lb.gels.append(GelPlan(id="gel_1", name="Gel 1", categories=["siRNA"], lanes=[
        GelLane(sample="Ladder", values=[""], ladder=True, marker_set_id="ms1"),
        GelLane(sample="HeLa 1", values=["siCtrl"], volume_ul=15.0, protein_ug=20.0),
        GelLane(sample="HeLa 2", values=["siKD"], volume_ul=15.0, protein_ug=20.0),
    ]))
    lb.gel_links.append(GelLink(blot_id="b1", gel_id="gel_1", first_lane=2, last_lane=3))


def _saved(project: Project) -> dict:
    return json.loads(project_json_text(project))


def _independent_sha256(obj) -> str:
    """The documented canonical form (docs/concepts/provenance.md), written
    with hashlib and json only: not labbook.canonical_sha256."""
    text = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Models and storage
# ---------------------------------------------------------------------------

class TestStorage:
    def test_no_lab_book_by_default_and_no_key_on_save(self):
        project = make_project()
        assert project.lab_book is None
        assert "lab_book" not in _saved(project)

    def test_saved_exactly_as_1_5_0_saved_it(self):
        """The golden file is 1.5.0's project_json_text of the same fixture
        (generated before lab books existed): byte for byte the same."""
        raw = json.loads((FIXTURES / "crop_log_project_1.2.4.json").read_text(encoding="utf-8"))
        expected = (FIXTURES / "crop_log_project_1.2.4.saved_by_1.5.0.json").read_text(encoding="utf-8")
        assert project_json_text(project_from_dict(raw)) == expected

    def test_round_trip_with_lab_book(self):
        project = make_project([_blot("b1")])
        make_full_lab_book(project)
        labbook.add_entry(project, "Ponceau even.", timestamp_utc=T1, author="E.B.")
        data = _saved(project)
        assert data["lab_book"]["schema_version"] == 1
        again = project_from_dict(data)
        assert again.lab_book.model_dump(mode="json") == project.lab_book.model_dump(mode="json")
        assert project_json_text(again) == project_json_text(project)

    def test_unknown_fields_inside_the_lab_book_are_kept(self):
        project = make_project()
        data = json.loads(project_json_text(project))
        data["lab_book"] = {
            "schema_version": 1, "future_section": {"x": 1},
            "gels": [{"id": "gel_1", "lanes": [{"sample": "a", "future_lane_key": 2}]}],
        }
        saved = _saved(project_from_dict(data))
        assert saved["lab_book"]["future_section"] == {"x": 1}
        assert saved["lab_book"]["gels"][0]["lanes"][0]["future_lane_key"] == 2

    def test_a_1_5_0_model_keeps_the_lab_book(self):
        """1.5.0's Project has no lab_book field: it keeps the key as an
        unknown field (_Model, extra="allow") and writes it back unchanged."""
        fields = {name: (f.annotation, f) for name, f in Project.model_fields.items()
                  if name != "lab_book"}
        OldProject = create_model("OldProject", __base__=_Model, **fields)
        project = make_project([_blot("b1")])
        make_full_lab_book(project)
        labbook.add_entry(project, "kept by 1.5.0", timestamp_utc=T1)
        data = _saved(project)
        old = OldProject.model_validate(data)
        assert json.loads(old.model_dump_json())["lab_book"] == data["lab_book"]

    def test_shape_problems_load_and_are_reported(self):
        project = make_project()
        data = _saved(project)
        data["lab_book"] = {
            "gels": [{"id": "gel_1", "categories": ["siRNA"], "lanes": [{"values": []}]},
                     {"id": "gel_2", "lanes": []}],
            "gel_links": [{"blot_id": "b9", "gel_id": "gel_1", "first_lane": 2, "last_lane": 1}],
        }
        problems = labbook.problems(project_from_dict(data))
        assert any("lane 1: 0 value(s) for 1 categories" in p for p in problems)
        assert any("gel_2 has no lanes" in p for p in problems)
        assert any("lanes 2-1" in p for p in problems)


# ---------------------------------------------------------------------------
# Append-only notes
# ---------------------------------------------------------------------------

class TestNotes:
    def test_versions_chain_by_hash(self):
        project = make_project()
        v1 = labbook.add_entry(project, "first", timestamp_utc=T0, author=" E.B. ",
                               experiment_date="2026-12-15")
        v2 = labbook.revise_entry(project, v1.entry_id, "corrected", timestamp_utc=T1,
                                  author="X.Y.")
        v3 = labbook.withdraw_entry(project, v1.entry_id, timestamp_utc=T2)
        assert [e.version for e in project.lab_book.entries] == [1, 2, 3]
        assert v1.supersedes_sha256 is None
        assert v2.supersedes_sha256 == labbook.entry_sha256(v1)
        assert v3.supersedes_sha256 == labbook.entry_sha256(v2)
        assert (v1.author, v2.author, v3.author) == ("E.B.", "X.Y.", None)
        assert v2.experiment_date == "2026-12-15"            # kept by default
        assert v3.withdrawn and v3.text == "" and v1.text == "first"
        assert labbook.current_entries(project.lab_book) == [v3]

    def test_each_version_has_its_own_salt(self):
        project = make_project()
        v1 = labbook.add_entry(project, "same", timestamp_utc=T0)
        v2 = labbook.revise_entry(project, v1.entry_id, "same", timestamp_utc=T0)
        salts = [v1.salt, v2.salt]
        assert all(len(s) == 32 and int(s, 16) >= 0 for s in salts)
        assert salts[0] != salts[1]

    def test_lab_book_created_logged_once_and_chain_verifies(self):
        project = make_project()
        labbook.add_entry(project, "a", timestamp_utc=T0)
        labbook.add_entry(project, "b", timestamp_utc=T1)
        ops = [e.operation for e in project.operation_log]
        assert ops == ["lab_book_created", "lab_book_entry_added", "lab_book_entry_added"]
        assert verify_log_chain(project).status == "ok"

    def test_log_records_hash_and_author_never_text_or_salt(self):
        project = make_project()
        v1 = labbook.add_entry(project, "secret words", timestamp_utc=T0, author="E.B.")
        v2 = labbook.revise_entry(project, v1.entry_id, "more secret", timestamp_utc=T1)
        added, revised = project.operation_log[1], project.operation_log[2]
        assert added.new_value == {
            "entry_id": v1.entry_id, "version": 1, "sha256": labbook.entry_sha256(v1),
            "links": [], "experiment_date": None, "author": "E.B."}
        assert revised.old_value == {"version": 1, "sha256": labbook.entry_sha256(v1)}
        assert revised.new_value["supersedes_sha256"] == labbook.entry_sha256(v1)
        assert revised.new_value["sha256"] == labbook.entry_sha256(v2)
        log_text = json.dumps([e.model_dump(mode="json") for e in project.operation_log])
        for secret in ("secret words", "more secret", v1.salt, v2.salt):
            assert secret not in log_text

    def test_errors(self):
        project = make_project()
        with pytest.raises(KeyError):
            labbook.revise_entry(project, "note_none", "x", timestamp_utc=T0)
        with pytest.raises(ValueError):
            labbook.add_entry(project, "x", timestamp_utc=T0, experiment_date="16/12/2026")


# ---------------------------------------------------------------------------
# Hashes
# ---------------------------------------------------------------------------

class TestHashes:
    def test_entry_hash_is_deterministic(self):
        entry = NotebookEntry(entry_id="note_1", version=1, created_utc=T0, text="µg, 4 °C",
                              salt="00" * 16)
        assert labbook.entry_sha256(entry) == labbook.entry_sha256(entry.model_copy())
        assert labbook.entry_sha256(entry) == _independent_sha256(entry.model_dump(mode="json"))

    def test_documented_form_recomputes_version_and_lab_book_hashes(self):
        """From project.json alone, with hashlib and json only."""
        project = make_project([_blot("b1")])
        make_full_lab_book(project)
        entry = labbook.add_entry(project, "Transfer 30 min at 25 V, µ-sign ok.",
                                  timestamp_utc=T1, author="É.B.")
        stored = json.loads(project_json_text(project))["lab_book"]
        assert _independent_sha256(stored["entries"][0]) == labbook.entry_sha256(entry)
        assert _independent_sha256(stored) == labbook.lab_book_sha256(project.lab_book)
        assert _independent_sha256(stored["entries"]) == labbook.entries_sha256(project.lab_book)
        assert _independent_sha256(stored["gels"][0]) == labbook.gel_sha256(project.lab_book.gels[0])

    def test_published_hash_of_a_short_text_needs_the_salt(self):
        project = make_project()
        entry = labbook.add_entry(project, "ok", timestamp_utc=T0)
        published = project.operation_log[-1].new_value["sha256"]
        dump = entry.model_dump(mode="json")
        assert _independent_sha256(dump) == published
        without = {k: v for k, v in dump.items() if k != "salt"}
        assert _independent_sha256(without) != published
        for salt in ("", "00" * 16, labbook.new_salt()):
            assert _independent_sha256({**dump, "salt": salt}) != published


# ---------------------------------------------------------------------------
# verify_entries
# ---------------------------------------------------------------------------

class TestVerifyEntries:
    def _three_versions(self):
        project = make_project()
        v1 = labbook.add_entry(project, "a", timestamp_utc=T0)
        labbook.revise_entry(project, v1.entry_id, "b", timestamp_utc=T1)
        labbook.add_entry(project, "other note", timestamp_utc=T2)
        return project

    def test_no_lab_book(self):
        result = labbook.verify_entries(make_project())
        assert (result.status, result.n_versions, result.message) == ("ok", 0, "No notes.")

    def test_ok(self):
        project = self._three_versions()
        labbook.withdraw_entry(project, project.lab_book.entries[0].entry_id, timestamp_utc=T2)
        result = labbook.verify_entries(project)
        assert result.status == "ok"
        assert (result.n_versions, result.n_notes, result.n_withdrawn) == (4, 2, 1)
        assert all(i.status == "ok" for i in result.items)

    def test_changed(self):
        project = self._three_versions()
        project.lab_book.entries[-1].text = "edited outside the app"
        result = labbook.verify_entries(project)
        assert result.status == "changed"
        assert [i.status for i in result.items] == ["ok", "ok", "changed"]

    def test_broken_supersedes(self):
        project = self._three_versions()
        project.lab_book.entries[0].text = "edited version 1"
        result = labbook.verify_entries(project)
        assert result.status == "broken"
        assert [i.status for i in result.items] == ["changed", "broken", "ok"]

    def test_broken_numbering(self):
        project = self._three_versions()
        project.lab_book.entries[1].version = 3
        assert labbook.verify_entries(project).items[1].status == "broken"

    def test_unlogged(self):
        project = self._three_versions()
        project.lab_book.entries.append(NotebookEntry(
            entry_id="note_hand", version=1, created_utc=T2, text="typed in", salt="11" * 16))
        result = labbook.verify_entries(project)
        assert result.status == "unlogged"
        assert result.items[-1].status == "unlogged"

    def test_missing(self):
        project = self._three_versions()
        removed = project.lab_book.entries.pop(1)
        result = labbook.verify_entries(project)
        assert result.status == "missing"
        missing = [i for i in result.items if i.status == "missing"]
        assert [(m.entry_id, m.version) for m in missing] == [(removed.entry_id, 2)]


# ---------------------------------------------------------------------------
# RRID, references
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(("text", "expected"), [
    (None, (None, None)),
    ("  ", (None, None)),
    ("RRID:AB_2533977", ("RRID:AB_2533977", "valid")),
    ("ab_2533977", ("RRID:AB_2533977", "valid")),
    ("rrid: ab_2533977", ("RRID:AB_2533977", "valid")),
    (" AB_561053 ", ("RRID:AB_561053", "valid")),
    ("RRID:AB_12", ("RRID:AB_12", "invalid")),
    ("AB_x12345", ("AB_x12345", "invalid")),
    ("RRID:CVCL_0030", ("RRID:CVCL_0030", "not_antibody")),
    ("scr_002798", ("RRID:SCR_002798", "not_antibody")),
    ("2533977", ("2533977", "invalid")),
    ("RRID: AB 2533977", ("RRID: AB 2533977", "invalid")),
])
def test_parse_rrid(text, expected):
    assert labbook.parse_rrid(text) == expected


def test_missing_references_are_reported_not_dropped():
    project = make_project([_blot("b1"), _blot("n1", nir=True)])
    make_full_lab_book(project)
    lb = project.lab_book
    lb.probes.append(ProbeRecord(blot_id="n1", channel_index=5, secondary_antibody_id="ab_gone",
                                 imaging_id="meth_gone"))
    lb.probes.append(ProbeRecord(blot_id="removed_blot"))
    lb.gel_links.append(GelLink(blot_id="n1", channel_index=1, gel_id="gel_gone",
                                first_lane=1, last_lane=1))
    assert labbook.probe_missing_references(project, lb.probes[0]) == []
    assert labbook.probe_missing_references(project, lb.probes[1]) == [
        "channel_index", "secondary_antibody_id", "imaging_id"]
    assert labbook.probe_missing_references(project, lb.probes[2]) == ["blot_id"]
    assert labbook.link_missing_references(project, lb.gel_links[0]) == []
    assert labbook.link_missing_references(project, lb.gel_links[1]) == ["gel_id"]
    assert len(lb.probes) == 3 and len(lb.gel_links) == 2


# ---------------------------------------------------------------------------
# Live link
# ---------------------------------------------------------------------------

def test_render_key_ignores_the_lab_book(tmp_path):
    project = make_project()
    before = render_key(project, tmp_path)
    make_full_lab_book(project)
    entry = labbook.add_entry(project, "note", timestamp_utc=T1)
    labbook.revise_entry(project, entry.entry_id, "note 2", timestamp_utc=T2)
    assert render_key(project, tmp_path) == before
    assert isinstance(project.lab_book, LabBook)
