# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, version 3 of the License.

"""
The project's lab book (models.LabBook), without Qt: hashes, append-only
notes, their verification, RRID parsing, reference and shape checks, and
the integrity report's lab_book section.

Canonical form of every lab-book hash (docs/concepts/provenance.md states it
for third parties):

    sha256( dumps_strict(obj, sort_keys=True, separators=(",", ":"),
                         ensure_ascii=False).encode("utf-8") ).hexdigest()

where obj is the object as stored in project.json (model_dump(mode="json"):
every field written, None as null, unknown fields included). dumps_strict
writes a non-finite float as null. A note version's hash covers its salt;
the salt is stored in project.json only, never in a log entry or a report.

Notes are append-only: add_entry() writes version 1, revise_entry() a new
version pointing to the previous one by hash; nothing here edits or removes
a version. Each call logs its change (logchain.append_log_entry) with the
version's hash, never its text or salt. verify_entries() is the one check of
the notes against themselves and against the log (reused by the CLI).

This module changes a project only through its mutation functions
(add_entry, revise_entry, copy_from_library, change_record, set_probe_field,
...), each logging one entry per call (plus lab_book_created the first
time). The UI adds its read-only and edit-lock checks before calling them
and saves after.
"""

from __future__ import annotations

import datetime
import hashlib
import re
import secrets
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel

from .jsonsafe import dumps_strict
from .logchain import append_log_entry
from .models import (
    LAB_BOOK_SCHEMA,
    AntibodyRecord,
    EntryLink,
    GelLane,
    GelLink,
    GelPlan,
    LabBook,
    LabLibrary,
    LibraryOrigin,
    MethodPreset,
    NotebookEntry,
    OperationLogEntry,
    ProbeRecord,
    Project,
)

ENTRY_ADDED = "lab_book_entry_added"
ENTRY_REVISED = "lab_book_entry_revised"
LAB_BOOK_CREATED = "lab_book_created"
ENTRY_OPERATIONS = (ENTRY_ADDED, ENTRY_REVISED)

CLOCK_NOTE = "Dates from the computer's clock; tamper-evident, not tamper-proof."
AUTHOR_NOTE = "Author as typed in Preferences: plain text, not verified."


# ---------------------------------------------------------------------------
# Hashes
# ---------------------------------------------------------------------------

def canonical_json(obj: Any) -> str:
    """The canonical JSON text every lab-book hash is computed over."""
    return dumps_strict(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def canonical_sha256(obj: Any) -> str:
    return hashlib.sha256(canonical_json(obj).encode("utf-8")).hexdigest()


def entry_sha256(entry: NotebookEntry) -> str:
    """One note version, every field included (salt too)."""
    return canonical_sha256(entry.model_dump(mode="json"))


def lab_book_sha256(lab_book: LabBook) -> str:
    """The whole lab book as stored (notes' text and salts included)."""
    return canonical_sha256(lab_book.model_dump(mode="json"))


def entries_sha256(lab_book: LabBook) -> str:
    """The list of note versions, in stored order."""
    return canonical_sha256([e.model_dump(mode="json") for e in lab_book.entries])


def gel_sha256(gel) -> str:
    return canonical_sha256(gel.model_dump(mode="json"))


def new_salt() -> str:
    """16 random bytes, hex: a new one for every note version."""
    return secrets.token_hex(16)


# ---------------------------------------------------------------------------
# Append-only notes
# ---------------------------------------------------------------------------

_KEEP: Any = object()


def _check_date(value: str | None) -> str | None:
    if value is None:
        return None
    datetime.date.fromisoformat(value)       # ValueError if not YYYY-MM-DD
    return value


def _links(links: Iterable[EntryLink | dict] | None) -> list[EntryLink]:
    return [EntryLink.model_validate(link) for link in (links or [])]


def ensure_lab_book(project: Project, timestamp_utc: str) -> LabBook:
    """The project's lab book; created (and lab_book_created logged) the
    first time."""
    if project.lab_book is None:
        project.lab_book = LabBook()
        append_log_entry(project, OperationLogEntry(
            timestamp_utc=timestamp_utc,
            operation=LAB_BOOK_CREATED,
            target_type="lab_book",
            target_id=project.project.id,
            field="lab_book",
            old_value=None,
            new_value={"schema_version": LAB_BOOK_SCHEMA},
        ))
    return project.lab_book


@dataclass(frozen=True)
class Snapshot:
    """The lab book and the log length before a change (snapshot())."""
    lab_book: LabBook | None
    log_length: int


def snapshot(project: Project) -> Snapshot:
    """Taken before a lab-book change, so roll_back() can undo it if the
    save that follows fails (the edit lock was lost): the screen then shows
    what is on disk, never a change as recorded when it is not."""
    lab_book = project.lab_book.model_copy(deep=True) if project.lab_book is not None else None
    return Snapshot(lab_book=lab_book, log_length=len(project.operation_log))


def roll_back(project: Project, snap: Snapshot) -> None:
    """Undo, in memory only, a change that was never saved: the lab book as
    it was and the log entries appended since, which were never written
    either. Nothing on disk changes."""
    project.lab_book = snap.lab_book
    del project.operation_log[snap.log_length:]


def _new_entry_id(lab_book: LabBook) -> str:
    used = {e.entry_id for e in lab_book.entries}
    while True:
        entry_id = "note_" + uuid.uuid4().hex[:10]
        if entry_id not in used:
            return entry_id


def versions_of(lab_book: LabBook, entry_id: str) -> list[NotebookEntry]:
    """The stored versions of one note, in stored order."""
    return [e for e in lab_book.entries if e.entry_id == entry_id]


def current_entries(lab_book: LabBook) -> list[NotebookEntry]:
    """The latest version of every note, in order of first appearance."""
    latest: dict[str, NotebookEntry] = {}
    for e in lab_book.entries:
        if e.entry_id not in latest or e.version >= latest[e.entry_id].version:
            latest[e.entry_id] = e
    return list(latest.values())


def _log_value(entry: NotebookEntry, sha: str) -> dict[str, Any]:
    """What a note's log entry records: never its text or its salt."""
    value = {
        "entry_id": entry.entry_id,
        "version": entry.version,
        "sha256": sha,
        "links": [link.model_dump(mode="json") for link in entry.links],
        "experiment_date": entry.experiment_date,
        "author": entry.author,
    }
    if entry.version > 1:
        value["supersedes_sha256"] = entry.supersedes_sha256
        value["withdrawn"] = entry.withdrawn
    return value


def add_entry(project: Project, text: str, *, timestamp_utc: str,
              author: str | None = None, experiment_date: str | None = None,
              links: Iterable[EntryLink | dict] | None = None) -> NotebookEntry:
    """Append version 1 of a new note and log lab_book_entry_added."""
    lab_book = ensure_lab_book(project, timestamp_utc)
    entry = NotebookEntry(
        entry_id=_new_entry_id(lab_book),
        version=1,
        created_utc=timestamp_utc,
        experiment_date=_check_date(experiment_date),
        text=text,
        author=(author or "").strip() or None,
        links=_links(links),
        salt=new_salt(),
    )
    sha = entry_sha256(entry)
    lab_book.entries.append(entry)
    append_log_entry(project, OperationLogEntry(
        timestamp_utc=timestamp_utc,
        operation=ENTRY_ADDED,
        target_type="lab_book",
        target_id=entry.entry_id,
        field="lab_book.entries",
        old_value=None,
        new_value=_log_value(entry, sha),
    ))
    return entry


def revise_entry(project: Project, entry_id: str, text: str, *, timestamp_utc: str,
                 author: str | None = None, experiment_date: Any = _KEEP,
                 links: Any = _KEEP, withdrawn: bool = False) -> NotebookEntry:
    """Append a new version of entry_id (a correction, or a withdrawal) that
    points to the latest stored version by hash, and log
    lab_book_entry_revised. experiment_date and links default to the
    latest version's. KeyError if there is no such note."""
    lab_book = project.lab_book
    previous = versions_of(lab_book, entry_id) if lab_book is not None else []
    if not previous:
        raise KeyError(f"No note {entry_id!r} in the lab book.")
    latest = max(previous, key=lambda e: e.version)
    prev_sha = entry_sha256(latest)
    entry = NotebookEntry(
        entry_id=entry_id,
        version=latest.version + 1,
        created_utc=timestamp_utc,
        experiment_date=(latest.experiment_date if experiment_date is _KEEP
                         else _check_date(experiment_date)),
        text=text,
        author=(author or "").strip() or None,
        links=list(latest.links) if links is _KEEP else _links(links),
        supersedes_sha256=prev_sha,
        withdrawn=withdrawn,
        salt=new_salt(),
    )
    sha = entry_sha256(entry)
    lab_book.entries.append(entry)
    append_log_entry(project, OperationLogEntry(
        timestamp_utc=timestamp_utc,
        operation=ENTRY_REVISED,
        target_type="lab_book",
        target_id=entry_id,
        field=f"lab_book.entries[{entry_id}]",
        old_value={"version": latest.version, "sha256": prev_sha},
        new_value=_log_value(entry, sha),
    ))
    return entry


def withdraw_entry(project: Project, entry_id: str, *, timestamp_utc: str,
                   author: str | None = None) -> NotebookEntry:
    """A version that retracts the note: empty text, withdrawn. Earlier
    versions keep their text."""
    return revise_entry(project, entry_id, "", timestamp_utc=timestamp_utc,
                        author=author, withdrawn=True)


# ---------------------------------------------------------------------------
# Verification
# ---------------------------------------------------------------------------

# Worst first: the overall status is the worst of the versions'.
VERIFY_STATUSES = ("broken", "changed", "missing", "unlogged", "ok")


class EntryCheck(BaseModel):
    entry_id: str
    version: int
    sha256: str | None = None          # None for a version the log records but the lab book lacks
    logged_sha256: str | None = None
    status: str
    message: str = ""


class EntriesVerification(BaseModel):
    status: str                           # one of VERIFY_STATUSES
    n_versions: int
    n_notes: int
    n_withdrawn: int
    items: list[EntryCheck]
    message: str


def _logged_hashes(project: Project) -> dict[tuple[str, int], list[str]]:
    out: dict[tuple[str, int], list[str]] = {}
    for entry in project.operation_log:
        if entry.operation not in ENTRY_OPERATIONS or not isinstance(entry.new_value, dict):
            continue
        value = entry.new_value
        entry_id, version, sha = value.get("entry_id"), value.get("version"), value.get("sha256")
        if isinstance(entry_id, str) and isinstance(version, int) and isinstance(sha, str):
            out.setdefault((entry_id, version), []).append(sha)
    return out


def verify_entries(project: Project) -> EntriesVerification:
    """Check the notes against themselves and the operation log.

    Per version:
      broken   - versions of a note are not 1, 2, ... in stored order, or
                 supersedes_sha256 is not the previous version's hash (None
                 for version 1);
      changed  - its hash differs from the one its log entry recorded
                 (edited outside PysternBlot);
      unlogged - no log entry records it;
      ok       - none of these.
    And one 'missing' item per version the log records but the lab book no
    longer holds (a removed version). The overall status is the worst."""
    lab_book = project.lab_book
    entries = lab_book.entries if lab_book is not None else []
    logged = _logged_hashes(project)
    items: list[EntryCheck] = []
    seen: set[tuple[str, int]] = set()
    previous: dict[str, NotebookEntry] = {}
    count: dict[str, int] = {}

    for e in entries:
        sha = entry_sha256(e)
        count[e.entry_id] = count.get(e.entry_id, 0) + 1
        prev = previous.get(e.entry_id)
        problems = []
        if e.version != count[e.entry_id]:
            problems.append(f"version {e.version} where {count[e.entry_id]} was expected")
        expected_super = entry_sha256(prev) if prev is not None else None
        if e.supersedes_sha256 != expected_super:
            problems.append("supersedes_sha256 is not the previous version's hash"
                            if prev is not None else "version 1 points to a previous version")
        recorded = logged.get((e.entry_id, e.version), [])
        logged_sha = recorded[0] if recorded else None
        if problems:
            status, message = "broken", "; ".join(problems)
        elif recorded and any(r != sha for r in recorded):
            status, message = "changed", "hash differs from the one logged"
        elif not recorded:
            status, message = "unlogged", "no log entry records this version"
        else:
            status, message = "ok", ""
        items.append(EntryCheck(entry_id=e.entry_id, version=e.version, sha256=sha,
                                logged_sha256=logged_sha, status=status, message=message))
        seen.add((e.entry_id, e.version))
        previous[e.entry_id] = e

    for (entry_id, version), shas in logged.items():
        if (entry_id, version) not in seen:
            items.append(EntryCheck(entry_id=entry_id, version=version, logged_sha256=shas[0],
                                    status="missing",
                                    message="logged, but not in the lab book"))

    statuses = {i.status for i in items}
    status = next((s for s in VERIFY_STATUSES if s in statuses), "ok")
    latest = current_entries(lab_book) if lab_book is not None else []
    n_withdrawn = sum(1 for e in latest if e.withdrawn)
    if not items:
        message = "No notes."
    elif status == "ok":
        message = f"Notes verified: {len(entries)} version(s) of {len(latest)} note(s)."
    else:
        n_bad = sum(1 for i in items if i.status != "ok")
        message = f"Notes not verified ({status}): {n_bad} of {len(items)} item(s)."
    return EntriesVerification(status=status, n_versions=len(entries), n_notes=len(latest),
                               n_withdrawn=n_withdrawn, items=items, message=message)


# ---------------------------------------------------------------------------
# RRID
# ---------------------------------------------------------------------------

_RRID_RE = re.compile(r"^(?:rrid\s*:\s*)?([A-Za-z]+)_([A-Za-z0-9_:.-]+)$", re.IGNORECASE)
_AB_ID_RE = re.compile(r"^\d{3,}$")


def parse_rrid(text: str | None) -> tuple[str | None, str | None]:
    """(normalised, status) for an RRID as typed or pasted.

    status: None (empty), "valid" (RRID:AB_<digits>), "not_antibody" (a
    well-formed RRID of another kind, e.g. RRID:CVCL_0030) or "invalid"
    (kept as typed, stripped). Format only: nothing is looked up."""
    raw = (text or "").strip()
    if not raw:
        return None, None
    m = _RRID_RE.match(raw)
    if not m:
        return raw, "invalid"
    prefix, ident = m.group(1).upper(), m.group(2)
    if prefix == "AB":
        if _AB_ID_RE.match(ident):
            return f"RRID:AB_{ident}", "valid"
        return raw, "invalid"
    return f"RRID:{prefix}_{ident}", "not_antibody"


# ---------------------------------------------------------------------------
# References and shape (reported, never repaired)
# ---------------------------------------------------------------------------

def _target_missing(project: Project, blot_id: str | None,
                    channel_index: int | None) -> str | None:
    blot = next((b for b in project.panel.blots if b.id == blot_id), None)
    if blot is None:
        return "blot_id"
    if channel_index is not None and not any(
            c.channel_index == channel_index for c in blot.channels):
        return "channel_index"
    return None


def probe_missing_references(project: Project, probe) -> list[str]:
    lab_book = project.lab_book
    antibodies = {a.id for a in lab_book.antibodies}
    methods = {m.id for m in lab_book.methods}
    out = []
    target = _target_missing(project, probe.blot_id, probe.channel_index)
    if target:
        out.append(target)
    for field in ("primary_antibody_id", "secondary_antibody_id"):
        value = getattr(probe, field)
        if value is not None and value not in antibodies:
            out.append(field)
    for field in ("blocking_id", "transfer_id", "imaging_id"):
        value = getattr(probe, field)
        if value is not None and value not in methods:
            out.append(field)
    return out


def link_missing_references(project: Project, link) -> list[str]:
    out = []
    target = _target_missing(project, link.blot_id, link.channel_index)
    if target:
        out.append(target)
    if link.gel_id not in {g.id for g in project.lab_book.gels}:
        out.append("gel_id")
    return out


def entry_link_missing(project: Project, link: EntryLink) -> bool:
    if link.kind == "gel":
        return link.gel_id not in {g.id for g in project.lab_book.gels}
    channel = link.channel_index if link.kind == "channel" else None
    return _target_missing(project, link.blot_id, channel) is not None


def problems(project: Project) -> list[str]:
    """Shape problems of the lab book, as sentences."""
    lab_book = project.lab_book
    if lab_book is None:
        return []
    out: list[str] = []
    for kind, ids in (("antibody", [a.id for a in lab_book.antibodies]),
                      ("method", [m.id for m in lab_book.methods]),
                      ("gel", [g.id for g in lab_book.gels])):
        dups = sorted({i for i in ids if ids.count(i) > 1})
        out += [f"Duplicate {kind} id {i}." for i in dups]
    methods = {m.id for m in lab_book.methods}
    for gel in lab_book.gels:
        if not gel.lanes:
            out.append(f"Gel {gel.id} has no lanes.")
        if gel.gel_preset_id is not None and gel.gel_preset_id not in methods:
            out.append(f"Gel {gel.id}: gel preset {gel.gel_preset_id} is not in the lab book.")
        for n, lane in enumerate(gel.lanes, start=1):
            if len(lane.values) != len(gel.categories):
                out.append(f"Gel {gel.id}, lane {n}: {len(lane.values)} value(s) for "
                           f"{len(gel.categories)} categories.")
            for field in ("volume_ul", "protein_ug"):
                value = getattr(lane, field)
                if value is not None and not value >= 0:
                    out.append(f"Gel {gel.id}, lane {n}: {field} is not a non-negative number.")
    for what, items in (("probe records", lab_book.probes),
                        ("gel links", lab_book.gel_links)):
        for (blot_id, channel_index), n in duplicate_keys(items).items():
            out.append(f"{n} {what} for blot {blot_id}"
                       + (f" channel {channel_index}" if channel_index is not None else "")
                       + ": edits to it are refused until all but one are removed.")
    gels = {g.id: g for g in lab_book.gels}
    for link in lab_book.gel_links:
        gel = gels.get(link.gel_id)
        n_lanes = len(gel.lanes) if gel is not None else None
        if link.first_lane < 1 or link.last_lane < link.first_lane or (
                n_lanes is not None and link.last_lane > n_lanes):
            out.append(f"Gel link of blot {link.blot_id}"
                       + (f" channel {link.channel_index}" if link.channel_index is not None else "")
                       + f": lanes {link.first_lane}-{link.last_lane} are not a range of the gel's "
                       + (f"{n_lanes} lanes." if n_lanes is not None else "lanes."))
    return out


# ---------------------------------------------------------------------------
# Integrity report section (integrity.build_integrity_report)
# ---------------------------------------------------------------------------

_ANTIBODY_FIELDS = ("id", "kind", "name", "target", "host", "clonality", "clone",
                    "conjugate", "supplier", "catalog_number", "lot", "rrid")
_METHOD_FIELDS = ("id", "kind", "name", "text")
_PROBE_FIELDS = ("blot_id", "channel_index", "primary_antibody_id", "primary_dilution",
                 "primary_incubation", "secondary_antibody_id", "secondary_dilution",
                 "amount_loaded", "blocking_id", "transfer_id", "imaging_id", "imaging_note")
_LANE_FIELDS = ("sample", "values", "volume_ul", "protein_ug", "ladder", "marker_set_id", "note")
_LINK_FIELDS = ("blot_id", "channel_index", "gel_id", "first_lane", "last_lane")
_ORIGIN_FIELDS = ("library_entry_id", "copied_utc", "library_sha256")
_ATTACHMENT_FIELDS = ("sha256", "name", "media_type", "kind", "added_utc")


def _pick(model, fields: tuple[str, ...]) -> dict[str, Any]:
    """Only the named fields: unknown fields (a newer app's) never reach the
    report, so nothing private can arrive through them."""
    return {f: getattr(model, f) for f in fields}


def _origin(origin) -> dict[str, Any] | None:
    return _pick(origin, _ORIGIN_FIELDS) if origin is not None else None


def _entry_links(project: Project, links) -> list[dict[str, Any]]:
    return [{**link.model_dump(mode="json", include={"kind", "blot_id", "channel_index", "gel_id"}),
             "missing": entry_link_missing(project, link)} for link in links]


def lab_book_report(project: Project) -> dict[str, Any]:
    """The integrity report's lab_book section (schema v5).

    In clear: the Methods data (antibodies, methods, probes, gel plans,
    gel links) and each note version's metadata. Never a note's text or
    salt: a version appears only as its hash."""
    lab_book = project.lab_book
    if lab_book is None:
        return {"present": False}
    verification = verify_entries(project)
    # verify_entries lists one item per stored version, in stored order,
    # then the missing ones.
    checks = verification.items[:len(lab_book.entries)]
    antibodies = []
    for ab in lab_book.antibodies:
        record = _pick(ab, _ANTIBODY_FIELDS)
        _normalised, record["rrid_status"] = parse_rrid(ab.rrid)
        record["origin"] = _origin(ab.origin)
        antibodies.append(record)
    return {
        "present": True,
        "schema_version": lab_book.schema_version,
        "sha256": lab_book_sha256(lab_book),
        "antibodies": antibodies,
        "methods": [{**_pick(m, _METHOD_FIELDS), "origin": _origin(m.origin)}
                    for m in lab_book.methods],
        "probes": [{**_pick(p, _PROBE_FIELDS),
                    "missing_references": probe_missing_references(project, p)}
                   for p in lab_book.probes],
        "gels": [{"gel_id": g.id, "name": g.name, "gel_preset_id": g.gel_preset_id,
                  "categories": list(g.categories),
                  "lanes": [_pick(lane, _LANE_FIELDS) for lane in g.lanes],
                  "sha256": gel_sha256(g)}
                 for g in lab_book.gels],
        "gel_links": [{**_pick(link, _LINK_FIELDS),
                       "missing_references": link_missing_references(project, link)}
                      for link in lab_book.gel_links],
        "entries": {
            "versions": verification.n_versions,
            "notes": verification.n_notes,
            "withdrawn": verification.n_withdrawn,
            "sha256": entries_sha256(lab_book),
            "verification": verification.status,
            "verification_message": verification.message,
            "items": [{
                "entry_id": e.entry_id,
                "version": e.version,
                "created_utc": e.created_utc,
                "experiment_date": e.experiment_date,
                "author": e.author,
                "sha256": check.sha256,
                "supersedes_sha256": e.supersedes_sha256,
                "withdrawn": e.withdrawn,
                "links": _entry_links(project, e.links),
                "status": check.status,
            } for e, check in zip(lab_book.entries, checks)],
            "missing": [{"entry_id": c.entry_id, "version": c.version,
                         "logged_sha256": c.logged_sha256}
                        for c in verification.items if c.status == "missing"],
        },
        "attachments": [{**_pick(a, _ATTACHMENT_FIELDS),
                         "links": _entry_links(project, a.links)}
                        for a in lab_book.attachments],
        "problems": problems(project),
        "clock_note": CLOCK_NOTE,
    }


# ---------------------------------------------------------------------------
# Methods records (antibodies, method presets) and the library
# ---------------------------------------------------------------------------

RECORD_ADDED = "lab_book_record_added"
RECORD_CHANGED = "lab_book_record_changed"
RECORD_REMOVED = "lab_book_record_removed"
PROBE_CHANGED = "probe_record_changed"
PROBE_REMOVED = "probe_record_removed"
LINKS_REMAPPED = "lab_book_links_remapped"

ANTIBODY, METHOD = "antibody", "method"
_KINDS = {
    ANTIBODY: ("antibodies", AntibodyRecord, "ab_"),
    METHOD: ("methods", MethodPreset, "meth_"),
}
# Fields a user edits (never id or origin).
RECORD_FIELDS = {
    ANTIBODY: ("kind", "name", "target", "host", "clonality", "clone", "conjugate",
               "supplier", "catalog_number", "lot", "rrid"),
    METHOD: ("kind", "name", "text"),
}
PROBE_FIELDS = ("primary_antibody_id", "primary_dilution", "primary_incubation",
                "secondary_antibody_id", "secondary_dilution", "amount_loaded",
                "blocking_id", "transfer_id", "imaging_id", "imaging_note")
_PROBE_ANTIBODY_FIELDS = ("primary_antibody_id", "secondary_antibody_id")
_PROBE_METHOD_FIELDS = ("blocking_id", "transfer_id", "imaging_id")


class DuplicateKeyError(LookupError):
    """More than one probe record (or gel link) for one blot or channel
    (e.g. a hand-edited project.json). Never resolved by picking one: the
    user removes one."""

    def __init__(self, blot_id: str, channel_index: int | None, records: list,
                 what: str = "probe records"):
        self.blot_id, self.channel_index, self.records = blot_id, channel_index, records
        super().__init__(f"{len(records)} {what} for {probe_key(blot_id, channel_index)}.")


class RecordInUseError(ValueError):
    """A record cannot be removed: probe records or gel plans use it."""

    def __init__(self, users: list[str]):
        self.users = users
        super().__init__("Used by " + "; ".join(users) + ".")


def _records(container, kind: str) -> list:
    return getattr(container, _KINDS[kind][0])


def _new_record_id(kind: str, *taken: Iterable[str]) -> str:
    used = {i for ids in taken for i in ids}
    prefix = _KINDS[kind][2]
    while True:
        rid = prefix + uuid.uuid4().hex[:10]
        if rid not in used:
            return rid


def find_record(lab_book: LabBook | LabLibrary | None, kind: str, record_id: str | None):
    if lab_book is None or record_id is None:
        return None
    return next((r for r in _records(lab_book, kind) if r.id == record_id), None)


def library_entry_sha256(entry) -> str:
    """A library entry as copied: every field but origin."""
    return canonical_sha256(entry.model_dump(mode="json", exclude={"origin"}))


def _content(record) -> dict[str, Any]:
    return record.model_dump(mode="json", exclude={"id", "origin"})


def _record_field(kind: str) -> str:
    return f"lab_book.{_KINDS[kind][0]}"


def _normalise(kind: str, field: str, value: Any) -> Any:
    if kind == ANTIBODY and field == "rrid":
        # Normalised when well formed; otherwise kept as typed (stripped).
        return parse_rrid(value)[0]
    if isinstance(value, str) and field not in ("text",):
        return value.strip()
    return value


def _log_record(project: Project, operation: str, kind: str, record_id: str, *,
                field: str, old: Any, new: Any, timestamp_utc: str,
                note: str | None = None) -> None:
    append_log_entry(project, OperationLogEntry(
        timestamp_utc=timestamp_utc, operation=operation, target_type="lab_book",
        target_id=record_id, field=field, old_value=old, new_value=new, note=note,
    ))


def add_record(project: Project, kind: str, /, *, timestamp_utc: str, name: str = "",
               **fields: Any):
    """A new record of kind ANTIBODY or METHOD (positional: the record's own
    "kind" field can be given in fields); logged lab_book_record_added."""
    lab_book = ensure_lab_book(project, timestamp_utc)
    _attr, model, _prefix = _KINDS[kind]
    record = model(id=_new_record_id(kind, (r.id for r in _records(lab_book, kind))),
                   name=name, **fields)
    _records(lab_book, kind).append(record)
    _log_record(project, RECORD_ADDED, kind, record.id, field=_record_field(kind),
                old=None, new=record.model_dump(mode="json"), timestamp_utc=timestamp_utc)
    return record


def copy_from_library(project: Project, kind: str, entry, *, timestamp_utc: str):
    """Copy one library entry into the project (only that entry), with its
    origin; logged lab_book_record_added. The copy gets its own project id."""
    lab_book = ensure_lab_book(project, timestamp_utc)
    data = entry.model_dump(mode="json", exclude={"origin"})
    data["id"] = _new_record_id(kind, (r.id for r in _records(lab_book, kind)))
    data["origin"] = LibraryOrigin(library_entry_id=entry.id, copied_utc=timestamp_utc,
                                   library_sha256=library_entry_sha256(entry)).model_dump()
    record = _KINDS[kind][1].model_validate(data)
    _records(lab_book, kind).append(record)
    _log_record(project, RECORD_ADDED, kind, record.id, field=_record_field(kind),
                old=None, new=record.model_dump(mode="json"), timestamp_utc=timestamp_utc,
                note=f"Copied from library entry {entry.id}")
    return record


def change_record(project: Project, kind: str, record_id: str, field: str, value: Any, *,
                  timestamp_utc: str) -> bool:
    """Set one field of a project record; one lab_book_record_changed entry
    (the whole record before and after, the field in the note). False, and
    nothing logged, when the value does not change. An RRID is stored
    normalised when parse_rrid accepts it, else as typed."""
    if field not in RECORD_FIELDS[kind]:
        raise ValueError(f"Not an editable {kind} field: {field!r}")
    record = find_record(project.lab_book, kind, record_id)
    if record is None:
        raise KeyError(f"No {kind} {record_id!r} in the lab book.")
    value = _normalise(kind, field, value)
    if kind == ANTIBODY and field == "clonality" and value == "":
        value = None
    if getattr(record, field) == value:
        return False
    old = record.model_dump(mode="json")
    candidate = type(record).model_validate({**old, field: value})   # ValueError if invalid
    setattr(record, field, getattr(candidate, field))
    _log_record(project, RECORD_CHANGED, kind, record_id,
                field=f"{_record_field(kind)}[{record_id}]", old=old,
                new=record.model_dump(mode="json"), timestamp_utc=timestamp_utc,
                note=f"field: {field}")
    return True


def record_drift(record, library: LabLibrary, kind: str) -> str | None:
    """None (no origin, or in step), "changed" (the library entry changed
    since the copy and now differs from the record) or "gone" (no such
    library entry any more)."""
    origin = getattr(record, "origin", None)
    if origin is None:
        return None
    entry = find_record(library, kind, origin.library_entry_id)
    if entry is None:
        return "gone"
    if library_entry_sha256(entry) == origin.library_sha256:
        return None
    return "changed" if _content(entry) != _content(record) else None


def update_differences(record, entry) -> list[tuple[str, Any, Any]]:
    """(field, project value, library value) for every field that differs."""
    mine, theirs = _content(record), _content(entry)
    return [(k, mine.get(k), theirs.get(k)) for k in theirs if mine.get(k) != theirs.get(k)]


def update_from_library(project: Project, kind: str, record_id: str, entry, *,
                        timestamp_utc: str) -> bool:
    """Replace a record's content with its library entry's (id kept, origin
    renewed); one lab_book_record_changed. False if nothing would change."""
    record = find_record(project.lab_book, kind, record_id)
    if record is None:
        raise KeyError(f"No {kind} {record_id!r} in the lab book.")
    old = record.model_dump(mode="json")
    data = {**entry.model_dump(mode="json", exclude={"origin"}), "id": record_id,
            "origin": LibraryOrigin(library_entry_id=entry.id, copied_utc=timestamp_utc,
                                    library_sha256=library_entry_sha256(entry)).model_dump()}
    updated = type(record).model_validate(data)
    same_origin = (record.origin is not None
                   and record.origin.library_entry_id == entry.id
                   and record.origin.library_sha256 == updated.origin.library_sha256)
    if same_origin and _content(updated) == _content(record):
        return False
    records = _records(project.lab_book, kind)
    records[records.index(record)] = updated
    _log_record(project, RECORD_CHANGED, kind, record_id,
                field=f"{_record_field(kind)}[{record_id}]", old=old,
                new=updated.model_dump(mode="json"), timestamp_utc=timestamp_utc,
                note=f"Updated from library entry {entry.id}")
    return True


def record_users(project: Project, kind: str, record_id: str) -> list[str]:
    """What uses a record, as phrases ("probe of blot b1 (primary)")."""
    lab_book = project.lab_book
    if lab_book is None:
        return []
    fields = _PROBE_ANTIBODY_FIELDS if kind == ANTIBODY else _PROBE_METHOD_FIELDS
    users = []
    for probe in lab_book.probes:
        for f in fields:
            if getattr(probe, f) == record_id:
                where = f"blot {probe.blot_id}" + (
                    f" ch{probe.channel_index}" if probe.channel_index is not None else "")
                users.append(f"{where} ({f.removesuffix('_id').replace('_antibody', '')})")
    if kind == METHOD:
        users += [f"gel {g.name or g.id} (gel preset)" for g in lab_book.gels
                  if g.gel_preset_id == record_id]
    return users


def remove_record(project: Project, kind: str, record_id: str, *, timestamp_utc: str) -> None:
    """Remove a record no probe record or gel uses (RecordInUseError
    otherwise); logged lab_book_record_removed with the whole old value."""
    record = find_record(project.lab_book, kind, record_id)
    if record is None:
        raise KeyError(f"No {kind} {record_id!r} in the lab book.")
    users = record_users(project, kind, record_id)
    if users:
        raise RecordInUseError(users)
    _records(project.lab_book, kind).remove(record)
    _log_record(project, RECORD_REMOVED, kind, record_id,
                field=f"{_record_field(kind)}[{record_id}]",
                old=record.model_dump(mode="json"), new=None, timestamp_utc=timestamp_utc)


def library_copy(record, library: LabLibrary, kind: str):
    """A library entry made from a project record ("Save to library"): a
    new library id, no origin. Touches neither the project nor its log."""
    data = record.model_dump(mode="json", exclude={"origin"})
    data["id"] = _new_record_id(kind, (r.id for r in _records(library, kind)))
    return _KINDS[kind][1].model_validate(data)


def replacing_library_entry(record, library: LabLibrary, kind: str):
    """The record's content under an existing library entry's id (Save to
    library, Replace)."""
    data = record.model_dump(mode="json", exclude={"origin"})
    data["id"] = record.origin.library_entry_id
    return _KINDS[kind][1].model_validate(data)


# ---------------------------------------------------------------------------
# Probe records (per ECL blot or NIR channel)
# ---------------------------------------------------------------------------

def probe_key(blot_id: str, channel_index: int | None) -> str:
    return blot_id if channel_index is None else f"{blot_id}/ch{channel_index}"


def duplicate_keys(items) -> dict[tuple[str, int | None], int]:
    """{(blot_id, channel_index): count} for keys held by more than one of
    items (probe records or gel links), in first-occurrence order."""
    counts: dict[tuple[str, int | None], int] = {}
    for r in items:
        key = (r.blot_id, r.channel_index)
        counts[key] = counts.get(key, 0) + 1
    return {k: n for k, n in counts.items() if n > 1}


def find_probes(lab_book: LabBook | None, blot_id: str, channel_index: int | None) -> list:
    """Every probe record for this blot or channel (normally zero or one)."""
    if lab_book is None:
        return []
    return [p for p in lab_book.probes
            if p.blot_id == blot_id and p.channel_index == channel_index]


def find_probe(lab_book: LabBook | None, blot_id: str, channel_index: int | None):
    """The probe record for this blot or channel, or None. Raises
    DuplicateKeyError if there are several: one is never picked silently."""
    found = find_probes(lab_book, blot_id, channel_index)
    if len(found) > 1:
        raise DuplicateKeyError(blot_id, channel_index, found)
    return found[0] if found else None


def probe_summary(lab_book: LabBook, probe) -> str:
    """The probe record's filled fields in words (antibody and method ids
    by name), to tell conflicting records apart; "empty" if none is set."""
    parts = []
    for field in PROBE_FIELDS:
        value = getattr(probe, field)
        if value in (None, ""):
            continue
        if field in _PROBE_ANTIBODY_FIELDS or field in _PROBE_METHOD_FIELDS:
            kind = ANTIBODY if field in _PROBE_ANTIBODY_FIELDS else METHOD
            record = find_record(lab_book, kind, value)
            value = (record.name or record.id) if record is not None else f"{value} (missing)"
        parts.append(f"{field.removesuffix('_id').replace('_', ' ')}: {value}")
    return "; ".join(parts) or "empty"


def remove_probe(project: Project, blot_id: str, channel_index: int | None, position: int,
                 *, timestamp_utc: str):
    """Remove one of several probe records for the same blot or channel
    (position among find_probes(), from 0), logged probe_record_removed with
    the removed record as old value. Only for a duplicate key: a single
    record is edited, never removed. Returns the removed record."""
    found = find_probes(project.lab_book, blot_id, channel_index)
    if len(found) < 2:
        raise ValueError(f"No conflict to resolve for {probe_key(blot_id, channel_index)}.")
    probe = found[position]
    project.lab_book.probes.remove(probe)
    append_log_entry(project, OperationLogEntry(
        timestamp_utc=timestamp_utc, operation=PROBE_REMOVED, target_type="lab_book",
        target_id=blot_id, field=f"lab_book.probes[{probe_key(blot_id, channel_index)}]",
        old_value=probe.model_dump(mode="json"), new_value=None,
        note=f"Duplicate key: removed record {position + 1} of {len(found)}.",
    ))
    return probe


def set_probe_field(project: Project, blot_id: str, channel_index: int | None, field: str,
                    value: Any, *, timestamp_utc: str) -> bool:
    """Set one field of a blot's (channel_index None) or NIR channel's probe
    record, creating the record on first use; one probe_record_changed entry
    (record before, null if new, and after). False, nothing logged, if the
    value does not change. Raises DuplicateKeyError, nothing changed, if the
    blot or channel has several records."""
    if field not in PROBE_FIELDS:
        raise ValueError(f"Not a probe record field: {field!r}")
    if isinstance(value, str):
        value = value.strip()
    if field.endswith("_id") and value == "":
        value = None
    existing = find_probe(project.lab_book, blot_id, channel_index)
    current = getattr(existing, field) if existing is not None else ProbeRecord(
        blot_id=blot_id).model_dump()[field]
    if current == value:
        return False
    lab_book = ensure_lab_book(project, timestamp_utc)
    probe = find_probe(lab_book, blot_id, channel_index)
    old = probe.model_dump(mode="json") if probe is not None else None
    if probe is None:
        probe = ProbeRecord(blot_id=blot_id, channel_index=channel_index)
        lab_book.probes.append(probe)
    setattr(probe, field, value)
    append_log_entry(project, OperationLogEntry(
        timestamp_utc=timestamp_utc, operation=PROBE_CHANGED, target_type="lab_book",
        target_id=blot_id, field=f"lab_book.probes[{probe_key(blot_id, channel_index)}]",
        old_value=old, new_value=probe.model_dump(mode="json"), note=f"field: {field}",
    ))
    return True


def remap_channel_links(project: Project, blot_id: str, old_indices: list[int],
                        new_indices: list[int], *, timestamp_utc: str) -> bool:
    """After Blot.renumber_channels_in_file_order (old_indices -> new_indices,
    by channel position), move this blot's probe records and gel links to
    their channels' new indices, logged once as lab_book_links_remapped.

    Each old index follows the first channel that had it (as
    Blot.resolve_channel picks). A record on an index no channel had stays
    missing: if the renumbering gave its index to a channel, it moves to an
    index no channel and no other record has (above the new ones), records
    that shared an index still sharing one, so it never attaches to a
    channel it did not describe. Duplicate keys are kept, never merged.
    Notes are append-only and keep their links. Every move is listed in the
    entry's note. Nothing happens, and False is returned, if the lab book
    has no probe record or gel link on one of this blot's channels."""
    lab_book = project.lab_book
    if lab_book is None:
        return False
    mapping: dict[int, int] = {}
    for old, new in zip(old_indices, new_indices):
        mapping.setdefault(old, new)
    records = [r for r in (*lab_book.probes, *lab_book.gel_links)
               if r.blot_id == blot_id and r.channel_index is not None]
    if not records:
        return False
    channels_now = set(new_indices)
    taken = channels_now | {r.channel_index for r in records}
    candidate = max(new_indices, default=-1) + 1
    for old in sorted({r.channel_index for r in records}):
        if old not in mapping and old in channels_now:
            while candidate in taken:
                candidate += 1
            mapping[old] = candidate
            taken.add(candidate)
    moves = [(r, r.channel_index, mapping.get(r.channel_index)) for r in records]
    moved = []
    for r, old, new in moves:
        if new is not None and new != old:
            reason = "" if old in old_indices else f" (no channel had ch{old})"
            moved.append(f"{type(r).__name__} ch{old} -> ch{new}{reason}")
            r.channel_index = new
    append_log_entry(project, OperationLogEntry(
        timestamp_utc=timestamp_utc, operation=LINKS_REMAPPED, target_type="lab_book",
        target_id=blot_id, field="lab_book",
        old_value={"blot_id": blot_id, "channel_indices": list(old_indices)},
        new_value={"blot_id": blot_id, "channel_indices": list(new_indices)},
        note=("Follows nir_channels_renumbered: " + ", ".join(moved)) if moved
        else "Follows nir_channels_renumbered: no record moved.",
    ))
    return True


def acquisition_lines(metadata: Any) -> list[str]:
    """Read-only "key: value" lines for an asset's acquisition metadata
    (nested values flattened one level); [] when there is none."""
    if not isinstance(metadata, dict) or not metadata:
        return []
    lines = []
    for key in sorted(metadata, key=str):
        value = metadata[key]
        if isinstance(value, dict):
            value = ", ".join(f"{k}={v}" for k, v in value.items())
        elif isinstance(value, (list, tuple)):
            value = ", ".join(str(v) for v in value)
        lines.append(f"{key}: {value}")
    return lines


# ---------------------------------------------------------------------------
# Legend lanes (shared with transparency.py)
# ---------------------------------------------------------------------------

def lane_reference_rows(legend) -> list:
    """The legend rows whose cells sit one per lane
    (render.draw_legend_into_scene): every lower row, else the last upper
    row. transparency._lane_reference_rows calls this."""
    if legend.lower_rows:
        return list(legend.lower_rows)
    return [legend.upper_rows[-1]] if legend.upper_rows else []


def legend_categories(legend) -> list[str]:
    """A new loading plan's categories: the left labels of the legend's
    rows (upper, then lower), in order, trimmed, skipping blanks and
    duplicates (case-insensitive)."""
    out: list[str] = []
    seen: set[str] = set()
    for row in [*legend.upper_rows, *legend.lower_rows]:
        label = (row.left or "").strip()
        if label and label.casefold() not in seen:
            seen.add(label.casefold())
            out.append(label)
    return out


def legend_lane_count(project: Project) -> int:
    """N, the lanes the figure's legend shows: the cells of its lane
    reference rows (the longest, should they differ); 0 without a legend."""
    rows = lane_reference_rows(project.panel.legend)
    return max((len(row.cells or []) for row in rows), default=0)


# ---------------------------------------------------------------------------
# Loading plans (one per gel) and gel links
# ---------------------------------------------------------------------------

GEL_ADDED = "gel_plan_added"
GEL_REMOVED = "gel_plan_removed"
GEL_RENAMED = "gel_plan_renamed"
GEL_PRESET_CHANGED = "gel_plan_preset_changed"
GEL_CATEGORIES_CHANGED = "gel_categories_changed"
GEL_LANES_RESIZED = "gel_lanes_resized"
GEL_LANE_CHANGED = "gel_lane_changed"
GEL_LINK_CHANGED = "gel_link_changed"

MAX_LANES = 50
LANE_FIELDS = ("sample", "volume_ul", "protein_ug", "ladder", "marker_set_id", "note")
_AMOUNT_FIELDS = ("volume_ul", "protein_ug")


class GelInUseError(ValueError):
    """A gel change refused because gel links or notes point to the gel (or
    to lanes a smaller gel would no longer have)."""

    def __init__(self, message: str, users: list[str]):
        self.users = users
        super().__init__(message + " " + "; ".join(users) + ".")


def find_gel(lab_book: LabBook | None, gel_id: str | None) -> GelPlan | None:
    if lab_book is None or gel_id is None:
        return None
    return next((g for g in lab_book.gels if g.id == gel_id), None)


def _gel(project: Project, gel_id: str) -> GelPlan:
    gel = find_gel(project.lab_book, gel_id)
    if gel is None:
        raise KeyError(f"No gel {gel_id!r} in the lab book.")
    return gel


def _new_gel_id(lab_book: LabBook) -> str:
    used = {g.id for g in lab_book.gels}
    while True:
        gel_id = "gel_" + uuid.uuid4().hex[:10]
        if gel_id not in used:
            return gel_id


def _log_gel(project: Project, operation: str, gel_id: str, field: str, old: Any, new: Any,
             timestamp_utc: str, note: str | None = None) -> None:
    append_log_entry(project, OperationLogEntry(
        timestamp_utc=timestamp_utc, operation=operation, target_type="lab_book",
        target_id=gel_id, field=field, old_value=old, new_value=new, note=note))


def _dump_lanes(gel: GelPlan) -> list[dict[str, Any]]:
    return [lane.model_dump(mode="json") for lane in gel.lanes]


def _ranges(numbers: list[int]) -> str:
    """[2, 3, 4, 7] -> "2–4, 7"."""
    out, numbers = [], sorted(numbers)
    i = 0
    while i < len(numbers):
        j = i
        while j + 1 < len(numbers) and numbers[j + 1] == numbers[j] + 1:
            j += 1
        out.append(str(numbers[i]) if i == j else f"{numbers[i]}–{numbers[j]}")
        i = j + 1
    return ", ".join(out)


def add_gel(project: Project, *, timestamp_utc: str, name: str | None = None,
            n_lanes: int = 10) -> GelPlan:
    """A new loading plan with n_lanes empty lanes and the legend's row
    labels as categories (legend_categories; none without legend rows),
    logged gel_plan_added with the whole plan."""
    if not 1 <= n_lanes <= MAX_LANES:
        raise ValueError(f"A gel has 1 to {MAX_LANES} lanes.")
    lab_book = ensure_lab_book(project, timestamp_utc)
    categories = legend_categories(project.panel.legend)
    gel = GelPlan(id=_new_gel_id(lab_book),
                  name=(name or "").strip() or f"Gel {len(lab_book.gels) + 1}",
                  categories=categories,
                  lanes=[GelLane(values=[""] * len(categories)) for _ in range(n_lanes)])
    lab_book.gels.append(gel)
    _log_gel(project, GEL_ADDED, gel.id, "lab_book.gels", None, gel.model_dump(mode="json"),
             timestamp_utc)
    return gel


def rename_gel(project: Project, gel_id: str, name: str, *, timestamp_utc: str) -> bool:
    gel = _gel(project, gel_id)
    name = (name or "").strip()
    if not name:
        raise ValueError("A gel needs a name.")
    if name == gel.name:
        return False
    old, gel.name = gel.name, name
    _log_gel(project, GEL_RENAMED, gel_id, f"lab_book.gels[{gel_id}].name", old, name,
             timestamp_utc)
    return True


def set_gel_preset(project: Project, gel_id: str, preset_id: str | None, *,
                   timestamp_utc: str) -> bool:
    """The gel's method preset (kind "gel"), or None."""
    gel = _gel(project, gel_id)
    preset_id = preset_id or None
    if preset_id is not None and find_record(project.lab_book, METHOD, preset_id) is None:
        raise ValueError(f"No method preset {preset_id!r} in the lab book.")
    if preset_id == gel.gel_preset_id:
        return False
    old, gel.gel_preset_id = gel.gel_preset_id, preset_id
    _log_gel(project, GEL_PRESET_CHANGED, gel_id, f"lab_book.gels[{gel_id}].gel_preset_id",
             old, preset_id, timestamp_utc)
    return True


def gel_links_to(lab_book: LabBook | None, gel_id: str) -> list[GelLink]:
    return [link for link in (lab_book.gel_links if lab_book else []) if link.gel_id == gel_id]


def _link_where(link) -> str:
    return f"blot {link.blot_id}" + (
        f" ch{link.channel_index}" if link.channel_index is not None else "")


def gel_users(project: Project, gel_id: str) -> list[str]:
    """What points to a gel, as phrases: its gel links, and notes whose
    latest version (withdrawn or not) links to it. Earlier versions do not
    count: they keep their link, shown as missing."""
    lab_book = project.lab_book
    users = [f"{_link_where(link)} (lanes {link.first_lane}–{link.last_lane})"
             for link in gel_links_to(lab_book, gel_id)]
    for entry in (current_entries(lab_book) if lab_book is not None else []):
        if any(link.kind == "gel" and link.gel_id == gel_id for link in entry.links):
            users.append(f"the note of {entry.experiment_date}" if entry.experiment_date
                         else f"note {entry.entry_id}")
    return users


def remove_gel(project: Project, gel_id: str, *, timestamp_utc: str) -> GelPlan:
    """Remove a gel nothing points to, logged gel_plan_removed with the
    whole plan; GelInUseError (nothing changed) otherwise."""
    gel = _gel(project, gel_id)
    users = gel_users(project, gel_id)
    if users:
        raise GelInUseError(f"“{gel.name or gel.id}” is used by:", users)
    project.lab_book.gels.remove(gel)
    _log_gel(project, GEL_REMOVED, gel_id, "lab_book.gels", gel.model_dump(mode="json"), None,
             timestamp_utc)
    return gel


def category_lanes(gel: GelPlan, category: str) -> list[int]:
    """Lanes (from 1) holding a value for category."""
    if category not in gel.categories:
        return []
    i = gel.categories.index(category)
    return [n for n, lane in enumerate(gel.lanes, start=1)
            if i < len(lane.values) and (lane.values[i] or "").strip()]


def set_categories(project: Project, gel_id: str, categories: list[str], *,
                   renames: dict[str, str] | None = None, timestamp_utc: str) -> bool:
    """Set the plan's categories (legend row labels), in order, in one
    gel_categories_changed entry (whole {categories, lanes} before and
    after). Values follow their category by name: a reordered category
    keeps its values, a renamed one (renames: old -> new) carries them, a
    removed one's values go (the caller asks first: category_lanes), a new
    one starts empty."""
    gel = _gel(project, gel_id)
    renames = {o: n for o, n in (renames or {}).items() if o != n}
    new = [c.strip() for c in categories]
    if any(not c for c in new):
        raise ValueError("A category needs a name.")
    if len({c.casefold() for c in new}) != len(new):
        raise ValueError("Two categories have the same name.")
    source_of = {n: o for o, n in renames.items()}
    old_index = {c: i for i, c in enumerate(gel.categories)}
    if new == gel.categories and not renames:
        return False
    old = {"categories": list(gel.categories), "lanes": _dump_lanes(gel)}
    for lane in gel.lanes:
        values = list(lane.values) + [""] * (len(gel.categories) - len(lane.values))
        lane.values = [values[old_index[source_of.get(c, c)]]
                       if source_of.get(c, c) in old_index else "" for c in new]
    removed = [c for c in gel.categories if c not in renames and c not in new]
    added = [c for c in new if c not in source_of and c not in old_index]
    gel.categories = new
    parts = [f"renamed {o} -> {n}" for o, n in renames.items()]
    parts += [f"removed {c}" for c in removed] + [f"added {c}" for c in added]
    _log_gel(project, GEL_CATEGORIES_CHANGED, gel_id, f"lab_book.gels[{gel_id}].categories",
             old, {"categories": list(new), "lanes": _dump_lanes(gel)}, timestamp_utc,
             note="; ".join(parts) or "reordered")
    return True


def _lane_empty(lane: GelLane) -> bool:
    return lane == GelLane(values=[""] * len(lane.values))


def lanes_with_content(gel: GelPlan, from_lane: int) -> list[int]:
    """Lanes from from_lane (from 1) on that hold anything."""
    return [n for n, lane in enumerate(gel.lanes, start=1)
            if n >= from_lane and not _lane_empty(lane)]


def resize_lanes(project: Project, gel_id: str, n_lanes: int, *, timestamp_utc: str) -> bool:
    """1 to MAX_LANES lanes, logged gel_lanes_resized (lanes before and
    after). Refused (GelInUseError) while a gel link's range would end past
    the last lane; trimmed lanes' content goes (the caller asks first:
    lanes_with_content)."""
    gel = _gel(project, gel_id)
    if not 1 <= n_lanes <= MAX_LANES:
        raise ValueError(f"A gel has 1 to {MAX_LANES} lanes.")
    if n_lanes == len(gel.lanes):
        return False
    beyond = [f"{_link_where(link)} (lanes {link.first_lane}–{link.last_lane})"
              for link in gel_links_to(project.lab_book, gel_id) if link.last_lane > n_lanes]
    if beyond:
        raise GelInUseError(f"{gel.name or gel.id} cannot have {n_lanes} lanes: the range of",
                            beyond)
    old = _dump_lanes(gel)
    if n_lanes < len(gel.lanes):
        del gel.lanes[n_lanes:]
    else:
        gel.lanes += [GelLane(values=[""] * len(gel.categories))
                      for _ in range(n_lanes - len(gel.lanes))]
    _log_gel(project, GEL_LANES_RESIZED, gel_id, f"lab_book.gels[{gel_id}].lanes", old,
             _dump_lanes(gel), timestamp_utc, note=f"{len(old)} -> {n_lanes} lanes")
    return True


def parse_amount(value: Any) -> float | None:
    """A volume or protein amount: None for blank; ValueError if it is not a
    number >= 0 (the field then keeps its text, outlined, uncommitted)."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    try:
        number = float(str(value).strip().replace(",", "."))
    except ValueError:
        raise ValueError(f"{value!r} is not a number.") from None
    if not number >= 0 or number == float("inf"):
        raise ValueError(f"{value!r} is not a number >= 0.")
    return number


def ladder_marker_default(project: Project, gel_id: str) -> str | None:
    """The marker set every blot linked to the gel uses for its ladder, when
    they all agree (and there is one); else None."""
    blots = {b.id: b for b in project.panel.blots}
    ids = {blots[link.blot_id].ladder.marker_set_id
           for link in gel_links_to(project.lab_book, gel_id) if link.blot_id in blots}
    return ids.pop() if len(ids) == 1 else None


def _lane_value(project: Project, gel_id: str, field: str, value: Any) -> Any:
    if field in _AMOUNT_FIELDS:
        return parse_amount(value)
    if field == "ladder":
        return bool(value)
    if field == "marker_set_id":
        return value or None
    return (value or "").strip()


def set_lane_field(project: Project, gel_id: str, lane: int, field: str, value: Any, *,
                   timestamp_utc: str) -> bool:
    """One field of one lane (lane from 1), logged gel_lane_changed (the lane
    before and after). Ticking ladder defaults its marker set to the linked
    blots' common one; unticking clears it; both in the same entry."""
    if field not in LANE_FIELDS:
        raise ValueError(f"Not a lane field: {field!r}")
    gel = _gel(project, gel_id)
    target = gel.lanes[lane - 1]
    value = _lane_value(project, gel_id, field, value)
    if getattr(target, field) == value:
        return False
    old = target.model_dump(mode="json")
    setattr(target, field, value)
    if field == "ladder":
        target.marker_set_id = ladder_marker_default(project, gel_id) if value else None
    _log_gel(project, GEL_LANE_CHANGED, gel_id, f"lab_book.gels[{gel_id}].lanes[{lane}]", old,
             target.model_dump(mode="json"), timestamp_utc, note=f"lane {lane}: {field}")
    return True


def set_lane_value(project: Project, gel_id: str, lane: int, category: str, value: str, *,
                   timestamp_utc: str) -> bool:
    """One category value of one lane, logged gel_lane_changed."""
    gel = _gel(project, gel_id)
    i = gel.categories.index(category)
    target = gel.lanes[lane - 1]
    value = (value or "").strip()
    values = list(target.values) + [""] * (len(gel.categories) - len(target.values))
    if values[i] == value and len(target.values) == len(values):
        return False
    old = target.model_dump(mode="json")
    values[i] = value
    target.values = values
    _log_gel(project, GEL_LANE_CHANGED, gel_id, f"lab_book.gels[{gel_id}].lanes[{lane}]", old,
             target.model_dump(mode="json"), timestamp_utc, note=f"lane {lane}: {category}")
    return True


def fill_down(project: Project, gel_id: str, lanes: list[int], *, field: str | None = None,
              category: str | None = None, timestamp_utc: str) -> bool:
    """Copy the first lane's field (or category value) to the other lanes:
    one gesture, one gel_lane_changed entry with every lane changed."""
    gel = _gel(project, gel_id)
    lanes = sorted(set(lanes))
    if len(lanes) < 2:
        return False
    source = gel.lanes[lanes[0] - 1]
    if category is not None:
        i = gel.categories.index(category)
        value = source.values[i] if i < len(source.values) else ""
        label = category
    elif field in LANE_FIELDS:
        value, label = getattr(source, field), field
    else:
        raise ValueError(f"Not a lane field: {field!r}")
    changed, before, after = [], [], []
    for n in lanes[1:]:
        target = gel.lanes[n - 1]
        old = target.model_dump(mode="json")
        if category is not None:
            values = list(target.values) + [""] * (len(gel.categories) - len(target.values))
            values[i] = value
            target.values = values
        else:
            setattr(target, field, value)
            if field == "ladder":
                target.marker_set_id = source.marker_set_id
        if target.model_dump(mode="json") != old:
            changed.append(n)
            before.append(old)
            after.append(target.model_dump(mode="json"))
    if not changed:
        return False
    _log_gel(project, GEL_LANE_CHANGED, gel_id,
             f"lab_book.gels[{gel_id}].lanes[{_ranges(changed)}]",
             {"lanes": changed, "records": before}, {"lanes": changed, "records": after},
             timestamp_utc,
             note=f"fill down from lane {lanes[0]}: {label} = {value!r}, lanes {_ranges(changed)}")
    return True


def find_gel_links(lab_book: LabBook | None, blot_id: str, channel_index: int | None) -> list:
    """Every gel link for this blot (channel_index None) or channel."""
    if lab_book is None:
        return []
    return [g for g in lab_book.gel_links
            if g.blot_id == blot_id and g.channel_index == channel_index]


def find_gel_link(lab_book: LabBook | None, blot_id: str, channel_index: int | None):
    """The gel link for this blot or channel itself (not inherited), or None;
    DuplicateKeyError if there are several."""
    found = find_gel_links(lab_book, blot_id, channel_index)
    if len(found) > 1:
        raise DuplicateKeyError(blot_id, channel_index, found, "gel links")
    return found[0] if found else None


def effective_gel_link(project: Project, blot_id: str,
                       channel_index: int | None) -> tuple[GelLink | None, bool]:
    """(link, inherited): a channel without its own link uses its blot's."""
    own = find_gel_link(project.lab_book, blot_id, channel_index)
    if own is not None or channel_index is None:
        return own, False
    blot_link = find_gel_link(project.lab_book, blot_id, None)
    return blot_link, blot_link is not None


def default_range(project: Project, gel: GelPlan) -> tuple[int, int]:
    """When linking: lanes 1..N if the gel has the legend's N lanes, else
    1..min(N, gel lanes) (the lane-count warning says so); all the gel's
    lanes when there is no legend."""
    n, lanes = legend_lane_count(project), len(gel.lanes)
    return (1, lanes) if n == 0 else (1, min(n, lanes))


def check_range(gel: GelPlan, first: int, last: int) -> None:
    if not (1 <= first <= last <= len(gel.lanes)):
        raise ValueError(f"Lanes {first}–{last} are not a range of the gel's "
                         f"{len(gel.lanes)} lanes.")


def set_gel_link(project: Project, blot_id: str, channel_index: int | None, gel_id: str | None,
                 first: int | None = None, last: int | None = None, *,
                 timestamp_utc: str) -> bool:
    """Link a blot (channel_index None) or channel to a gel's lanes
    first..last (the default range when not given), or remove its link
    (gel_id None). One gel_link_changed entry (link before and after, null
    when created or removed). DuplicateKeyError if it has several links."""
    current = find_gel_link(project.lab_book, blot_id, channel_index)
    old = current.model_dump(mode="json") if current is not None else None
    key = probe_key(blot_id, channel_index)
    if gel_id is None:
        if current is None:
            return False
        project.lab_book.gel_links.remove(current)
        new = None
    else:
        gel = _gel(project, gel_id)
        if first is None or last is None:
            if current is not None and current.gel_id == gel_id:
                first, last = current.first_lane, current.last_lane
            else:
                first, last = default_range(project, gel)
        check_range(gel, first, last)
        link = GelLink(blot_id=blot_id, channel_index=channel_index, gel_id=gel_id,
                       first_lane=first, last_lane=last)
        if current is not None and current.model_dump() == link.model_dump():
            return False
        if current is None:
            project.lab_book.gel_links.append(link)
        else:
            current.gel_id, current.first_lane, current.last_lane = gel_id, first, last
            link = current
        new = link.model_dump(mode="json")
    append_log_entry(project, OperationLogEntry(
        timestamp_utc=timestamp_utc, operation=GEL_LINK_CHANGED, target_type="lab_book",
        target_id=blot_id, field=f"lab_book.gel_links[{key}]", old_value=old, new_value=new))
    return True


def remove_gel_link(project: Project, blot_id: str, channel_index: int | None, position: int,
                    *, timestamp_utc: str):
    """Remove one of several gel links for the same blot or channel
    (position among find_gel_links(), from 0), logged gel_link_changed with
    the removed link as old value and null as new. Only for a duplicate key."""
    found = find_gel_links(project.lab_book, blot_id, channel_index)
    if len(found) < 2:
        raise ValueError(f"No conflict to resolve for {probe_key(blot_id, channel_index)}.")
    link = found[position]
    project.lab_book.gel_links.remove(link)
    append_log_entry(project, OperationLogEntry(
        timestamp_utc=timestamp_utc, operation=GEL_LINK_CHANGED, target_type="lab_book",
        target_id=blot_id, field=f"lab_book.gel_links[{probe_key(blot_id, channel_index)}]",
        old_value=link.model_dump(mode="json"), new_value=None,
        note=f"Duplicate key: removed record {position + 1} of {len(found)}."))
    return link


def gel_link_summary(lab_book: LabBook, link) -> str:
    gel = find_gel(lab_book, link.gel_id)
    name = (gel.name or gel.id) if gel is not None else f"{link.gel_id} (missing)"
    return f"{name}, lanes {link.first_lane}–{link.last_lane}"


def _number(x: float) -> str:
    return f"{x:g}"


def amount_summary(gel: GelPlan, first: int, last: int) -> str:
    """The amount loaded in lanes first..last, from the plan (decision 9):
    "20 µg, lanes 2–9" when all sample lanes agree, else per lane; protein
    when any lane has it, else volume. Ladder lanes are named apart."""
    numbered = list(enumerate(gel.lanes, start=1))[first - 1:last]
    samples = [(n, lane) for n, lane in numbered if not lane.ladder]
    ladders = [n for n, lane in numbered if lane.ladder]
    field, unit = (("protein_ug", "µg") if any(lane.protein_ug is not None for _, lane in samples)
                   else ("volume_ul", "µL"))
    amounts = [(n, getattr(lane, field)) for n, lane in samples]
    span = f"lanes {first}–{last}" if first != last else f"lane {first}"
    if not any(a is not None for _, a in amounts):
        text = f"Not set in the plan ({span})"
    elif len({a for _, a in amounts}) == 1:
        text = f"{_number(amounts[0][1])} {unit}, {span}"
    else:
        text = " · ".join(f"lane {n}: " + (f"{_number(a)} {unit}" if a is not None else "—")
                          for n, a in amounts)
    if ladders:
        text += " · " + ", ".join(f"lane {n}: ladder" for n in ladders)
    return text


def lane_count_warning(project: Project, link) -> str | None:
    """"The figure shows N lanes, the range covers M." when they differ."""
    n = legend_lane_count(project)
    m = link.last_lane - link.first_lane + 1
    if n and m != n:
        return f"The figure shows {n} lanes, the range covers {m}."
    return None


def marker_set_warnings(project: Project, gel: GelPlan,
                        blot_id: str | None = None) -> list[str]:
    """A ladder lane's marker set against each linked blot's ladder and
    overlay ladder (only blot_id's when given): a link, not a sync, so
    differences are only reported. Lanes without a marker set are not
    compared."""
    names = {m.id: m.name for m in project.marker_sets}
    blots = {b.id: b for b in project.panel.blots}
    out: list[str] = []
    blot_ids = list(dict.fromkeys(link.blot_id for link in gel_links_to(project.lab_book, gel.id)
                                  if blot_id is None or link.blot_id == blot_id))
    for n, lane in enumerate(gel.lanes, start=1):
        if not lane.ladder or lane.marker_set_id is None:
            continue
        for linked_id in blot_ids:
            blot = blots.get(linked_id)
            if blot is None:
                continue
            for what, used in (("ladder", blot.ladder.marker_set_id),
                               ("overlay ladder", blot.overlay_ladder.marker_set_id
                                if blot.overlay_ladder is not None else None)):
                if used is not None and used != lane.marker_set_id:
                    out.append(f"Lane {n} is {names.get(lane.marker_set_id, lane.marker_set_id)}"
                               f", but blot {blot.display_name or blot.id}'s {what} uses "
                               f"{names.get(used, used)}.")
    return out
