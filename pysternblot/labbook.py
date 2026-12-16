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

This module changes a project only through add_entry / revise_entry; the
UI adds its read-only and edit-lock checks before calling them.
"""

from __future__ import annotations

import datetime
import hashlib
import re
import secrets
import uuid
from collections.abc import Iterable
from typing import Any

from pydantic import BaseModel

from .jsonsafe import dumps_strict
from .logchain import append_log_entry
from .models import (
    LAB_BOOK_SCHEMA,
    EntryLink,
    LabBook,
    NotebookEntry,
    OperationLogEntry,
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
