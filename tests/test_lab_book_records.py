# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only

"""Lab book Methods records (labbook.py, Qt-free): copies of library
entries, field edits, library drift, removal, probe records, and the remap
of channel-keyed records when NIR channels are renumbered."""

from __future__ import annotations

import pytest
from test_lab_book import T0, T1, T2, _blot, make_project

from pysternblot import labbook
from pysternblot.labbook import ANTIBODY, METHOD
from pysternblot.live_link import render_key
from pysternblot.logchain import verify_log_chain
from pysternblot.models import (
    AntibodyRecord,
    BlotChannel,
    GelLane,
    GelLink,
    GelPlan,
    LabLibrary,
    MethodPreset,
    ProbeRecord,
)
from pysternblot.storage import project_json_text


def _library() -> LabLibrary:
    return LabLibrary(
        antibodies=[AntibodyRecord(id="lib_ab_1", name="anti-GAPDH", supplier="CST",
                                   catalog_number="2118", rrid="RRID:AB_561053"),
                    AntibodyRecord(id="lib_ab_2", kind="secondary", name="anti-rabbit HRP")],
        methods=[MethodPreset(id="lib_m_1", kind="blocking", name="5 % milk")],
    )


def _ops(project) -> list[str]:
    return [e.operation for e in project.operation_log]


class TestCopyAndEdit:
    def test_copy_only_the_entry_with_origin_and_one_entry(self):
        project, library = make_project(), _library()
        record = labbook.copy_from_library(project, ANTIBODY, library.antibodies[0],
                                           timestamp_utc=T0)
        assert [a.name for a in project.lab_book.antibodies] == ["anti-GAPDH"]
        assert project.lab_book.methods == []
        assert record.id != "lib_ab_1" and record.id.startswith("ab_")
        assert record.origin.library_entry_id == "lib_ab_1"
        assert record.origin.copied_utc == T0
        assert record.origin.library_sha256 == labbook.library_entry_sha256(library.antibodies[0])
        assert _ops(project) == ["lab_book_created", "lab_book_record_added"]
        added = project.operation_log[-1]
        assert added.new_value == record.model_dump(mode="json") and added.old_value is None
        assert verify_log_chain(project).status == "ok"

    def test_lab_book_created_only_once(self):
        project = make_project()
        labbook.add_record(project, ANTIBODY, timestamp_utc=T0, name="a")
        labbook.add_record(project, METHOD, timestamp_utc=T1, name="m")
        assert _ops(project).count("lab_book_created") == 1

    def test_one_entry_per_changed_field_none_when_unchanged(self):
        project = make_project()
        record = labbook.add_record(project, ANTIBODY, timestamp_utc=T0, name="a")
        n = len(project.operation_log)
        assert labbook.change_record(project, ANTIBODY, record.id, "supplier", " Abcam ",
                                     timestamp_utc=T1)
        assert not labbook.change_record(project, ANTIBODY, record.id, "supplier", "Abcam",
                                         timestamp_utc=T1)
        assert len(project.operation_log) == n + 1
        entry = project.operation_log[-1]
        assert (entry.operation, entry.field, entry.note) == (
            "lab_book_record_changed", f"lab_book.antibodies[{record.id}]", "field: supplier")
        assert entry.old_value["supplier"] == "" and entry.new_value["supplier"] == "Abcam"

    @pytest.mark.parametrize(("typed", "stored"), [
        ("ab_2533977", "RRID:AB_2533977"),
        ("RRID:CVCL_0030", "RRID:CVCL_0030"),
        (" AB_12 ", "AB_12"),                 # invalid: kept as typed
        ("", None),
    ])
    def test_rrid_stored_normalised_or_as_typed(self, typed, stored):
        project = make_project()
        record = labbook.add_record(project, ANTIBODY, timestamp_utc=T0, rrid="x")
        labbook.change_record(project, ANTIBODY, record.id, "rrid", typed, timestamp_utc=T1)
        assert record.rrid == stored

    def test_bad_field_or_value(self):
        project = make_project()
        record = labbook.add_record(project, ANTIBODY, timestamp_utc=T0)
        with pytest.raises(ValueError):
            labbook.change_record(project, ANTIBODY, record.id, "id", "x", timestamp_utc=T1)
        with pytest.raises(ValueError):
            labbook.change_record(project, ANTIBODY, record.id, "clonality", "chimeric",
                                  timestamp_utc=T1)
        assert record.clonality is None


class TestLibraryDrift:
    def test_library_edit_never_changes_a_project(self):
        project, library = make_project(), _library()
        labbook.copy_from_library(project, ANTIBODY, library.antibodies[0], timestamp_utc=T0)
        before = project_json_text(project)
        library.antibodies[0].supplier = "Cell Signaling Technology"
        library.antibodies.pop(1)
        assert project_json_text(project) == before

    def test_drift_detected_then_cleared_by_update(self):
        project, library = make_project(), _library()
        record = labbook.copy_from_library(project, ANTIBODY, library.antibodies[0],
                                           timestamp_utc=T0)
        assert labbook.record_drift(record, library, ANTIBODY) is None
        library.antibodies[0].lot = "12"
        assert labbook.record_drift(record, library, ANTIBODY) == "changed"
        assert labbook.update_differences(record, library.antibodies[0]) == [("lot", "", "12")]
        assert labbook.update_from_library(project, ANTIBODY, record.id, library.antibodies[0],
                                           timestamp_utc=T1)
        updated = labbook.find_record(project.lab_book, ANTIBODY, record.id)
        assert (updated.lot, updated.id) == ("12", record.id)
        assert labbook.record_drift(updated, library, ANTIBODY) is None
        entry = project.operation_log[-1]
        assert entry.operation == "lab_book_record_changed"
        assert entry.old_value["lot"] == "" and entry.new_value["lot"] == "12"
        assert not labbook.update_from_library(project, ANTIBODY, record.id,
                                               library.antibodies[0], timestamp_utc=T2)

    def test_same_content_after_library_change_is_not_drift(self):
        project, library = make_project(), _library()
        record = labbook.copy_from_library(project, ANTIBODY, library.antibodies[0],
                                           timestamp_utc=T0)
        labbook.change_record(project, ANTIBODY, record.id, "lot", "7", timestamp_utc=T1)
        library.antibodies[0] = labbook.replacing_library_entry(record, library, ANTIBODY)
        assert labbook.record_drift(record, library, ANTIBODY) is None

    def test_gone(self):
        project, library = make_project(), _library()
        record = labbook.copy_from_library(project, ANTIBODY, library.antibodies[0],
                                           timestamp_utc=T0)
        library.antibodies.pop(0)
        assert labbook.record_drift(record, library, ANTIBODY) == "gone"

    def test_save_to_library_copies_out_without_a_log_entry(self):
        project, library = make_project(), LabLibrary()
        record = labbook.add_record(project, METHOD, timestamp_utc=T0, name="Semi-dry")
        n = len(project.operation_log)
        entry = labbook.library_copy(record, library, METHOD)
        assert entry.origin is None and entry.name == "Semi-dry" and entry.id != record.id
        assert len(project.operation_log) == n


class TestRemoval:
    def test_refused_while_a_probe_uses_it(self):
        project = make_project([_blot("b1")])
        ab = labbook.add_record(project, ANTIBODY, timestamp_utc=T0, name="a")
        meth = labbook.add_record(project, METHOD, timestamp_utc=T0, name="m", kind="imaging")
        labbook.set_probe_field(project, "b1", None, "secondary_antibody_id", ab.id,
                                timestamp_utc=T1)
        labbook.set_probe_field(project, "b1", None, "imaging_id", meth.id, timestamp_utc=T1)
        n = len(project.operation_log)
        with pytest.raises(labbook.RecordInUseError) as e:
            labbook.remove_record(project, ANTIBODY, ab.id, timestamp_utc=T2)
        assert e.value.users == ["blot b1 (secondary)"]
        with pytest.raises(labbook.RecordInUseError):
            labbook.remove_record(project, METHOD, meth.id, timestamp_utc=T2)
        assert len(project.operation_log) == n
        assert len(project.lab_book.antibodies) == 1

    def test_refused_while_a_gel_uses_a_method(self):
        project = make_project()
        meth = labbook.add_record(project, METHOD, timestamp_utc=T0, kind="gel")
        project.lab_book.gels.append(GelPlan(id="gel_1", name="Gel 1", gel_preset_id=meth.id,
                                             lanes=[GelLane()]))
        with pytest.raises(labbook.RecordInUseError):
            labbook.remove_record(project, METHOD, meth.id, timestamp_utc=T1)

    def test_logged_with_the_whole_old_value(self):
        project = make_project()
        ab = labbook.add_record(project, ANTIBODY, timestamp_utc=T0, name="a", lot="9")
        old = ab.model_dump(mode="json")
        labbook.remove_record(project, ANTIBODY, ab.id, timestamp_utc=T1)
        entry = project.operation_log[-1]
        assert (entry.operation, entry.old_value, entry.new_value) == (
            "lab_book_record_removed", old, None)
        assert project.lab_book.antibodies == []


class TestProbes:
    def test_created_on_first_use_one_entry_per_field(self):
        project = make_project([_blot("n1", nir=True)])
        assert labbook.set_probe_field(project, "n1", 1, "primary_dilution", "1:1000",
                                       timestamp_utc=T0)
        assert not labbook.set_probe_field(project, "n1", 1, "primary_dilution", " 1:1000 ",
                                           timestamp_utc=T1)
        assert labbook.set_probe_field(project, "n1", 1, "imaging_note", "2 min",
                                       timestamp_utc=T1)
        assert _ops(project) == ["lab_book_created", "probe_record_changed",
                                 "probe_record_changed"]
        first, second = project.operation_log[1], project.operation_log[2]
        assert first.old_value is None and first.field == "lab_book.probes[n1/ch1]"
        assert first.new_value["primary_dilution"] == "1:1000"
        assert second.old_value == first.new_value
        assert labbook.find_probe(project.lab_book, "n1", 1).imaging_note == "2 min"

    def test_no_lab_book_created_for_a_no_op(self):
        project = make_project([_blot("b1")])
        assert not labbook.set_probe_field(project, "b1", None, "blocking_id", "",
                                           timestamp_utc=T0)
        assert project.lab_book is None and project.operation_log == []

    def test_unknown_field(self):
        with pytest.raises(ValueError):
            labbook.set_probe_field(make_project(), "b1", None, "blot_id", "x", timestamp_utc=T0)

    def test_missing_references_kept(self):
        project = make_project([_blot("b1")])
        labbook.set_probe_field(project, "gone", None, "primary_antibody_id", "ab_gone",
                                timestamp_utc=T0)
        probe = project.lab_book.probes[0]
        assert labbook.probe_missing_references(project, probe) == [
            "blot_id", "primary_antibody_id"]
        assert len(project.lab_book.probes) == 1


def test_render_key_unchanged_by_records_and_probes(tmp_path):
    project = make_project([_blot("b1")])
    key = render_key(project, tmp_path)
    library = _library()
    ab = labbook.copy_from_library(project, ANTIBODY, library.antibodies[0], timestamp_utc=T0)
    labbook.change_record(project, ANTIBODY, ab.id, "lot", "1", timestamp_utc=T0)
    labbook.set_probe_field(project, "b1", None, "primary_antibody_id", ab.id, timestamp_utc=T0)
    labbook.set_probe_field(project, "b1", None, "primary_dilution", "1:500", timestamp_utc=T0)
    library.antibodies[0].lot = "2"
    labbook.update_from_library(project, ANTIBODY, ab.id, library.antibodies[0],
                                timestamp_utc=T1)
    labbook.set_probe_field(project, "b1", None, "primary_antibody_id", None, timestamp_utc=T1)
    labbook.remove_record(project, ANTIBODY, ab.id, timestamp_utc=T2)
    assert render_key(project, tmp_path) == key


class TestRemap:
    def _project(self):
        blot = _blot("n1", nir=True)
        # Written before duplicate indices were refused: file order 1, 1, 3.
        blot.channels = [BlotChannel(asset_sha256=c * 64, channel_index=i)
                         for c, i in (("b", 1), ("c", 1), ("d", 3))]
        project = make_project([blot, _blot("b2")])
        labbook.set_probe_field(project, "n1", 1, "primary_dilution", "1:1000", timestamp_utc=T0)
        labbook.set_probe_field(project, "n1", 3, "primary_dilution", "1:5000", timestamp_utc=T0)
        labbook.set_probe_field(project, "b2", None, "primary_dilution", "1:200", timestamp_utc=T0)
        return project, blot

    def test_records_follow_their_channels_one_entry(self):
        project, blot = self._project()
        n = len(project.operation_log)
        old, new = blot.renumber_channels_in_file_order()
        assert (old, new) == ([1, 1, 3], [0, 1, 2])
        assert labbook.remap_channel_links(project, "n1", old, new, timestamp_utc=T1)
        assert len(project.operation_log) == n + 1
        entry = project.operation_log[-1]
        assert entry.operation == "lab_book_links_remapped"
        assert entry.old_value == {"blot_id": "n1", "channel_indices": [1, 1, 3]}
        assert entry.new_value == {"blot_id": "n1", "channel_indices": [0, 1, 2]}
        # ch1 was the first channel's index (resolve_channel), ch3 the third's.
        assert labbook.find_probe(project.lab_book, "n1", 0).primary_dilution == "1:1000"
        assert labbook.find_probe(project.lab_book, "n1", 2).primary_dilution == "1:5000"
        assert labbook.find_probe(project.lab_book, "b2", None).primary_dilution == "1:200"
        assert verify_log_chain(project).status == "ok"

    def test_duplicated_index_follows_first_channel_keys_stay_unique(self):
        # Before renumbering, ch1 names two channels; the record follows the
        # first (the one Blot.resolve_channel, hence 1.4/1.5, use).
        project, blot = self._project()
        assert blot.resolve_channel(1) is blot.channels[0]
        first, second = blot.channels[0], blot.channels[1]
        old, new = blot.renumber_channels_in_file_order()
        labbook.remap_channel_links(project, "n1", old, new, timestamp_utc=T1)
        record = labbook.find_probe(project.lab_book, "n1", first.channel_index)
        assert record.primary_dilution == "1:1000"
        assert labbook.find_probe(project.lab_book, "n1", second.channel_index) is None
        keys = [(r.blot_id, r.channel_index) for r in project.lab_book.probes]
        assert len(keys) == len(set(keys))
        assert verify_log_chain(project).status == "ok"

    def test_record_no_channel_had_never_attaches_to_a_channel(self):
        # The collide.py case: channels [1, 1] become [0, 1]; a kept record on
        # ch0 (no channel had it) must not land on ch0 beside the moved ch1
        # record, nor describe the channel now numbered 0. Probe records and
        # gel links alike.
        blot = _blot("n1", nir=True)
        blot.channels = [BlotChannel(asset_sha256=c * 64, channel_index=1) for c in "bc"]
        project = make_project([blot])
        labbook.set_probe_field(project, "n1", 1, "primary_dilution", "1:1000", timestamp_utc=T0)
        labbook.set_probe_field(project, "n1", 0, "primary_dilution", "1:50", timestamp_utc=T0)
        lb = project.lab_book
        lb.gels.append(GelPlan(id="gel_1", lanes=[GelLane(sample="A"), GelLane(sample="B")]))
        lb.gel_links += [GelLink(blot_id="n1", channel_index=1, gel_id="gel_1",
                                 first_lane=1, last_lane=2),
                         GelLink(blot_id="n1", channel_index=0, gel_id="gel_1",
                                 first_lane=1, last_lane=1)]
        n = len(project.operation_log)
        old, new = blot.renumber_channels_in_file_order()
        assert (old, new) == ([1, 1], [0, 1])
        assert labbook.remap_channel_links(project, "n1", old, new, timestamp_utc=T1)
        assert [(p.channel_index, p.primary_dilution) for p in lb.probes] == \
            [(0, "1:1000"), (2, "1:50")]
        assert [(g.channel_index, g.last_lane) for g in lb.gel_links] == [(0, 2), (2, 1)]
        for items in (lb.probes, lb.gel_links):
            keys = [(r.blot_id, r.channel_index) for r in items]
            assert len(keys) == len(set(keys))
        # ch2 is no channel's: the record stays shown as missing.
        assert labbook.probe_missing_references(project, lb.probes[1]) == ["channel_index"]
        assert len(project.operation_log) == n + 1
        note = project.operation_log[-1].note
        assert "ProbeRecord ch1 -> ch0" in note
        assert "ProbeRecord ch0 -> ch2 (no channel had ch0)" in note
        assert "GelLink ch1 -> ch0" in note
        assert "GelLink ch0 -> ch2 (no channel had ch0)" in note
        assert labbook.problems(project) == []
        assert verify_log_chain(project).status == "ok"

    def test_existing_duplicates_are_kept_not_merged(self):
        blot = _blot("n1", nir=True)
        blot.channels = [BlotChannel(asset_sha256=c * 64, channel_index=1) for c in "bc"]
        project = make_project([blot])
        labbook.set_probe_field(project, "n1", 0, "primary_dilution", "1:50", timestamp_utc=T0)
        project.lab_book.probes.append(ProbeRecord(blot_id="n1", channel_index=0,
                                                   primary_dilution="1:60"))
        old, new = blot.renumber_channels_in_file_order()
        labbook.remap_channel_links(project, "n1", old, new, timestamp_utc=T1)
        assert [p.channel_index for p in project.lab_book.probes] == [2, 2]
        assert labbook.problems(project) == [
            ("2 probe records for blot n1 channel 2: edits to it are refused until all but "
             "one are removed.")]

    def test_nothing_when_no_record_on_that_blot(self):
        project, _blot_n1 = self._project()
        n = len(project.operation_log)
        assert not labbook.remap_channel_links(project, "b2", [0], [0], timestamp_utc=T1)
        assert not labbook.remap_channel_links(make_project(), "n1", [1], [0], timestamp_utc=T1)
        assert len(project.operation_log) == n


class TestDuplicateKeys:
    """Two probe records (or gel links) for one (blot, channel), e.g. from a
    hand-edited project.json: reported, never resolved by picking one."""

    def _project(self):
        project = make_project([_blot("b1"), _blot("n1", nir=True)])
        labbook.set_probe_field(project, "n1", 1, "primary_dilution", "1:1000", timestamp_utc=T0)
        lb = project.lab_book
        lb.probes.append(ProbeRecord(blot_id="n1", channel_index=1, primary_dilution="1:500"))
        lb.gels.append(GelPlan(id="gel_1", lanes=[GelLane(sample="A")]))
        lb.gel_links += [GelLink(blot_id="b1", gel_id="gel_1", first_lane=1, last_lane=1)] * 2
        return project

    def test_reported_as_problems(self):
        assert labbook.problems(self._project()) == [
            ("2 probe records for blot n1 channel 1: edits to it are refused until all but "
             "one are removed."),
            "2 gel links for blot b1: edits to it are refused until all but one are removed.",
        ]

    def test_find_probe_never_picks_one(self):
        project = self._project()
        with pytest.raises(labbook.DuplicateKeyError) as e:
            labbook.find_probe(project.lab_book, "n1", 1)
        assert [r.primary_dilution for r in e.value.records] == ["1:1000", "1:500"]
        assert len(labbook.find_probes(project.lab_book, "n1", 1)) == 2

    def test_edit_refused_nothing_logged(self):
        project = self._project()
        n = len(project.operation_log)
        with pytest.raises(labbook.DuplicateKeyError):
            labbook.set_probe_field(project, "n1", 1, "primary_dilution", "1:2", timestamp_utc=T1)
        assert len(project.operation_log) == n
        assert [p.primary_dilution for p in project.lab_book.probes] == ["1:1000", "1:500"]

    def test_remove_one_logged(self):
        project = self._project()
        removed = labbook.remove_probe(project, "n1", 1, 0, timestamp_utc=T1)
        assert removed.primary_dilution == "1:1000"
        entry = project.operation_log[-1]
        assert entry.operation == "probe_record_removed"
        assert entry.field == "lab_book.probes[n1/ch1]"
        assert entry.old_value["primary_dilution"] == "1:1000"
        assert entry.new_value is None
        assert labbook.find_probe(project.lab_book, "n1", 1).primary_dilution == "1:500"
        assert verify_log_chain(project).status == "ok"
        with pytest.raises(ValueError):
            labbook.remove_probe(project, "n1", 1, 0, timestamp_utc=T1)

    def test_summary_names_records(self):
        project = make_project([_blot("b1")])
        ab = labbook.add_record(project, ANTIBODY, timestamp_utc=T0, name="anti-GAPDH")
        probe = ProbeRecord(blot_id="b1", primary_antibody_id=ab.id, primary_dilution="1:1000",
                            blocking_id="meth_gone")
        assert labbook.probe_summary(project.lab_book, probe) == (
            "primary antibody: anti-GAPDH; primary dilution: 1:1000; blocking: meth_gone (missing)")
        assert labbook.probe_summary(project.lab_book, ProbeRecord(blot_id="b1")) == "empty"


def test_acquisition_lines():
    assert labbook.acquisition_lines(None) == []
    assert labbook.acquisition_lines({"exposure_s": 2.5, "area_mm": [10, 20],
                                      "instrument": {"model": "IQ800"}}) == [
        "area_mm: 10, 20", "exposure_s: 2.5", "instrument: model=IQ800"]
