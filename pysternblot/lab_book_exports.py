# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, version 3 of the License.

"""The lab book's exports, Qt-free: the Methods table (CSV and DOCX), the
experiment sheet's content (experiment_sheet.py draws it) and the lab book
files (a notebook/ folder of open formats).

Methods table: only rows of the final figure (panel_rows.render_rows), each
with its own probe record. One row per distinct use of a primary antibody
(antibody, dilution, incubation), in order of the first figure row using
it; then the secondaries (antibody, dilution); then the blocking, transfer
and imaging presets. CSVs are UTF-8 with a BOM, so spreadsheet apps read µ,
° and accents right.

Lab book files never mix two exports: they go to <folder>/notebook/ only if
it is absent or empty, else to a new notebook_<local date>_<HHMM>/ (with
_2, _3… on a clash); files are opened exclusively, so nothing is ever
overwritten.
"""

from __future__ import annotations

import csv
import shutil
from dataclasses import dataclass, field
from datetime import UTC, datetime, tzinfo
from pathlib import Path
from typing import Any

from .attachments import extension
from .docx_table import Cell, write_docx_table
from .jsonsafe import dumps_strict
from .labbook import (
    AUTHOR_NOTE,
    CLOCK_NOTE,
    DuplicateKeyError,
    attachment_file,
    current_entries,
    effective_gel_link,
    entry_sha256,
    find_gel,
    find_probes,
    find_record,
    gel_links_to,
)
from .models import AntibodyRecord, GelPlan, NotebookEntry, Project
from .panel_rows import render_rows

ANTIBODY = "antibody"
METHOD = "method"

PRIMARY_TITLE = "Primary antibodies"
SECONDARY_TITLE = "Secondary antibodies"
METHODS_TITLE = "Methods"
ANTIBODY_COLUMNS = ("Figure rows", "Target", "Antibody", "Host", "Clonality/clone",
                    "Conjugate", "Supplier", "Cat. no.", "Lot", "RRID", "Dilution",
                    "Incubation")
METHOD_COLUMNS = ("Figure rows", "Kind", "Name", "Text")
FMT_METHODS_CSV = "methods_table_csv"
FMT_METHODS_DOCX = "methods_table_docx"
_METHOD_SLOTS = (("blocking_id", "Blocking"), ("transfer_id", "Transfer"),
                 ("imaging_id", "Imaging"))

NOT_VERIFIED = "(not verified)"
NOTES_NEVER_IN_JOURNALS = "Notes are never included in journal exports."


# ---------------------------------------------------------------------------
# Names and times
# ---------------------------------------------------------------------------

def blot_text(blot) -> str:
    return blot.display_name or blot.protein_label.text or blot.id


def row_text(blot, channel) -> str:
    """A figure row or probe target in words: "Blot 1", "Blot 2 · ch0 (800 nm)"."""
    if channel is None:
        return blot_text(blot)
    name = channel.channel_label or (f"{channel.wavelength_nm} nm" if channel.wavelength_nm
                                     else "")
    return f"{blot_text(blot)} · ch{channel.channel_index}" + (f" ({name})" if name else "")


def _target_text(project: Project, blot_id: str, channel_index: int | None) -> str:
    blot = next((b for b in project.panel.blots if b.id == blot_id), None)
    if blot is None:
        return f"missing (blot {blot_id})"
    if channel_index is None:
        return blot_text(blot) + (" (all channels)" if blot.is_nir() else "")
    ch = next((c for c in blot.channels if c.channel_index == channel_index), None)
    return row_text(blot, ch) if ch is not None else f"{blot_text(blot)} · ch{channel_index} (missing)"


def gel_text(gel: GelPlan) -> str:
    return gel.name or gel.id


def local_time_text(utc_iso: str | None, tz: tzinfo | None = None) -> str:
    """An ISO UTC time as local time with its offset: "2026-12-18 16:40
    (UTC+01:00)". tz: the zone to show (default: the computer's). Text that
    is not a time is returned as it is."""
    if not utc_iso:
        return ""
    try:
        when = datetime.fromisoformat(utc_iso)
    except ValueError:
        return utc_iso
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    local = when.astimezone(tz)
    offset = local.strftime("%z") or "+0000"
    return f"{local:%Y-%m-%d %H:%M} (UTC{offset[:3]}:{offset[3:5]})"


def _num(value: float | None) -> str:
    return "" if value is None else f"{value:g}"


_PROBE_CONTENT = ("primary_antibody_id", "secondary_antibody_id", "blocking_id", "transfer_id",
                  "imaging_id")


def _figure_row_probes(project: Project) -> tuple[list[tuple[int, Any, Any, Any]], list[str]]:
    """(rows, left_out): (row number, blot, channel, probe record) per
    figure row whose own record gives the Methods table something; and,
    for every other figure row, why it is not in the table (two records: a
    conflict, as the tab refuses to pick one)."""
    rows, left_out = [], []
    for number, (blot, ch) in enumerate(render_rows(project), start=1):
        found = find_probes(project.lab_book, blot.id, ch.channel_index if ch else None)
        if len(found) > 1:
            left_out.append(f"Row {number}: {len(found)} conflicting probe records, not included")
        elif not found:
            left_out.append(f"Row {number}: no probe record, not included")
        elif not any(getattr(found[0], f) for f in _PROBE_CONTENT):
            left_out.append(f"Row {number}: no antibody or method recorded, not included")
        else:
            rows.append((number, blot, ch, found[0]))
    return rows, left_out


# ---------------------------------------------------------------------------
# Methods table
# ---------------------------------------------------------------------------

@dataclass
class _Use:
    rows: list[int] = field(default_factory=list)
    cells: list[str] = field(default_factory=list)


@dataclass
class MethodsTable:
    primaries: list[list[str]]       # ANTIBODY_COLUMNS
    secondaries: list[list[str]]     # ANTIBODY_COLUMNS (incubation empty)
    methods: list[list[str]]         # METHOD_COLUMNS
    left_out: list[str] = field(default_factory=list)   # figure rows not in it, and why


def _antibody_cells(record: AntibodyRecord | None, record_id: str) -> list[str]:
    if record is None:
        return ["", f"missing ({record_id})", "", "", "", "", "", "", ""]
    clonality = ", ".join(x for x in (record.clonality or "",
                                       f"clone {record.clone}" if record.clone else "") if x)
    return [record.target, record.name or record.id, record.host, clonality, record.conjugate,
            record.supplier, record.catalog_number, record.lot, record.rrid or ""]


def _rows_text(rows: list[int]) -> str:
    return ", ".join(str(n) for n in rows)


def methods_table(project: Project) -> MethodsTable:
    lb = project.lab_book
    primaries: dict[tuple, _Use] = {}
    secondaries: dict[tuple, _Use] = {}
    methods: dict[tuple, _Use] = {}

    def use(table: dict[tuple, _Use], key: tuple, number: int, cells: list[str]) -> None:
        entry = table.setdefault(key, _Use(cells=cells))
        if number not in entry.rows:
            entry.rows.append(number)

    rows, left_out = _figure_row_probes(project)
    for number, _blot, _ch, probe in rows:
        if probe.primary_antibody_id:
            dilution, incubation = probe.primary_dilution.strip(), probe.primary_incubation.strip()
            ab_id = probe.primary_antibody_id
            use(primaries, (ab_id, dilution, incubation), number,
                _antibody_cells(find_record(lb, ANTIBODY, ab_id), ab_id) + [dilution, incubation])
        if probe.secondary_antibody_id:
            dilution = probe.secondary_dilution.strip()
            ab_id = probe.secondary_antibody_id
            use(secondaries, (ab_id, dilution), number,
                _antibody_cells(find_record(lb, ANTIBODY, ab_id), ab_id) + [dilution, ""])
        for slot, kind in _METHOD_SLOTS:
            preset_id = getattr(probe, slot)
            if preset_id:
                preset = find_record(lb, METHOD, preset_id)
                use(methods, (kind, preset_id), number,
                    [kind, (preset.name or preset.id) if preset else f"missing ({preset_id})",
                     preset.text if preset else ""])
    return MethodsTable(
        primaries=[[_rows_text(u.rows)] + u.cells for u in primaries.values()],
        secondaries=[[_rows_text(u.rows)] + u.cells for u in secondaries.values()],
        methods=[[_rows_text(u.rows)] + u.cells for u in methods.values()],
        left_out=left_out)


def methods_csv_rows(table: MethodsTable) -> list[list[str]]:
    """The CSV, row by row: each section's title, header and rows, the
    sections separated by an empty row."""
    return ([[PRIMARY_TITLE], list(ANTIBODY_COLUMNS), *table.primaries, [],
             [SECONDARY_TITLE], list(ANTIBODY_COLUMNS), *table.secondaries, [],
             [METHODS_TITLE], list(METHOD_COLUMNS), *table.methods])


def methods_docx_rows(table: MethodsTable) -> list[list[Cell]]:
    """The same content as one table of len(ANTIBODY_COLUMNS) columns:
    section titles span the table; a method's Text spans the rest."""
    n = len(ANTIBODY_COLUMNS)

    def section(title: str, header, rows) -> list[list[Cell]]:
        out = [[Cell(title, span=n, bold=True)]]
        if header is ANTIBODY_COLUMNS:
            out.append([Cell(h, bold=True) for h in header])
            out += [[Cell(c) for c in row] for row in rows]
        else:
            out.append([Cell(h, bold=True) for h in header[:-1]]
                       + [Cell(header[-1], span=n - 3, bold=True)])
            out += [[Cell(c) for c in row[:-1]] + [Cell(row[-1], span=n - 3)] for row in rows]
        return out

    return (section(PRIMARY_TITLE, ANTIBODY_COLUMNS, table.primaries)
            + section(SECONDARY_TITLE, ANTIBODY_COLUMNS, table.secondaries)
            + section(METHODS_TITLE, METHOD_COLUMNS, table.methods))


def write_csv(path: str | Path, rows: list[list[Any]], *, exclusive: bool = False) -> None:
    """UTF-8 with BOM (decision 6). exclusive: refuse an existing file."""
    with open(path, "x" if exclusive else "w", encoding="utf-8-sig", newline="") as f:
        csv.writer(f).writerows(rows)


def write_methods_table(project: Project, csv_path: str | Path, docx_path: str | Path,
                        written: list[tuple[Path, str]] | None = None) -> MethodsTable:
    """Write the CSV, then the DOCX; return the table. written: each file
    is appended, (path, format), once complete, so a caller knows what an
    error left behind."""
    written = [] if written is None else written
    table = methods_table(project)
    write_csv(csv_path, methods_csv_rows(table))
    written.append((Path(csv_path), FMT_METHODS_CSV))
    write_docx_table(docx_path, methods_docx_rows(table), len(ANTIBODY_COLUMNS))
    written.append((Path(docx_path), FMT_METHODS_DOCX))
    return table


# ---------------------------------------------------------------------------
# Experiment sheet content (drawn by experiment_sheet.py)
# ---------------------------------------------------------------------------

@dataclass
class Block:
    """One piece of the sheet: kind "title", "h2", "h3", "text", "small",
    "gap", "page" (a new page), "mockup" (gel), or "table" (header, rows)."""
    kind: str
    text: str = ""
    gel: GelPlan | None = None
    header: list[str] = field(default_factory=list)
    rows: list[list[str]] = field(default_factory=list)


def lane_table(project: Project, gel: GelPlan) -> tuple[list[str], list[list[str]]]:
    marker_sets = {m.id: m.name for m in project.marker_sets}
    header = (["Lane", "Sample"] + list(gel.categories)
              + ["Volume (µL)", "Protein (µg)", "Ladder", "Marker set", "Note"])
    rows = []
    for n, lane in enumerate(gel.lanes, start=1):
        values = list(lane.values) + [""] * (len(gel.categories) - len(lane.values))
        marker = (marker_sets.get(lane.marker_set_id, lane.marker_set_id)
                  if lane.marker_set_id else "")
        rows.append([str(n), lane.sample] + values[:len(gel.categories)]
                    + [_num(lane.volume_ul), _num(lane.protein_ug),
                       "yes" if lane.ladder else "", marker or "", lane.note])
    return header, rows


def mockup_lanes(gel: GelPlan) -> list[dict[str, Any]]:
    """GelMockup's lanes: {"label", "ladder", "empty"}, as the Gels page
    builds them."""
    out = []
    for lane in gel.lanes:
        label = lane.sample.strip() or ", ".join(v for v in lane.values if (v or "").strip())
        out.append({"label": label, "ladder": lane.ladder, "empty": not label and not lane.ladder})
    return out


def mockup_brackets(project: Project, gel: GelPlan) -> list[tuple[Any, str, int, int]]:
    return [((link.blot_id, link.channel_index), _target_text(project, link.blot_id,
                                                              link.channel_index),
             link.first_lane, link.last_lane)
            for link in gel_links_to(project.lab_book, gel.id)]


def probe_lines(project: Project, probe) -> list[str]:
    """A probe record's filled fields, one line each."""
    lb = project.lab_book
    lines = []

    def name(kind: str, record_id: str) -> str:
        record = find_record(lb, kind, record_id)
        return (record.name or record.id) if record is not None else f"missing ({record_id})"

    if probe.primary_antibody_id:
        lines.append("Primary: " + ", ".join(x for x in (
            name(ANTIBODY, probe.primary_antibody_id), probe.primary_dilution,
            probe.primary_incubation) if x))
    if probe.secondary_antibody_id:
        lines.append("Secondary: " + ", ".join(x for x in (
            name(ANTIBODY, probe.secondary_antibody_id), probe.secondary_dilution) if x))
    if probe.amount_loaded:
        lines.append(f"Amount loaded: {probe.amount_loaded}")
    for slot, kind in _METHOD_SLOTS:
        if getattr(probe, slot):
            lines.append(f"{kind}: {name(METHOD, getattr(probe, slot))}")
    if probe.imaging_note:
        lines.append(f"Imaging note: {probe.imaging_note}")
    return lines or ["No Methods data."]


def _targets(project: Project) -> list[tuple[str, int | None]]:
    """Every blot (ECL) and NIR channel of the project, in panel order."""
    out = []
    for blot in project.panel.blots:
        if blot.is_nir():
            out += [(blot.id, ch.channel_index)
                    for ch in sorted(blot.channels, key=lambda c: c.channel_index)]
        else:
            out.append((blot.id, None))
    return out


def _effective(project: Project, blot_id: str, channel_index: int | None):
    try:
        return effective_gel_link(project, blot_id, channel_index)
    except DuplicateKeyError:
        return None, False


def _probe_block(project: Project, blot_id: str, channel_index: int | None) -> list[str]:
    found = find_probes(project.lab_book, blot_id, channel_index)
    if len(found) > 1:
        return [f"Conflict: {len(found)} records (resolve it in the Lab book tab)."]
    return probe_lines(project, found[0]) if found else ["No Methods data."]


def note_header(project: Project, entry: NotebookEntry, tz: tzinfo | None = None) -> list[str]:
    """The lines above a note's text on the sheet: local times."""
    version = f"v{entry.version}" + (f" (corrects v{entry.version - 1})"
                                     if entry.version > 1 else "")
    lines = [f"Note {entry.entry_id} · {version}" + (" · withdrawn" if entry.withdrawn else ""),
             f"Experiment date: {entry.experiment_date or 'not set'}",
             f"Written: {local_time_text(entry.created_utc, tz)}",
             f"Author: {(entry.author + ' ' + NOT_VERIFIED) if entry.author else 'not set'}"]
    if entry.links:
        lines.append("Links: " + "; ".join(link_text(project, link) for link in entry.links))
    return lines


def link_text(project: Project, link) -> str:
    if link.kind == "gel":
        gel = find_gel(project.lab_book, link.gel_id)
        return f"gel {gel_text(gel)}" if gel else f"missing (gel {link.gel_id})"
    return _target_text(project, link.blot_id,
                        link.channel_index if link.kind == "channel" else None)


ATTACHMENT_MISSING = "file missing from workspace"
_KIND_TEXT = {"photo": "Photo", "ponceau": "Ponceau", "protocol": "Protocol", "other": "Other"}


def attachment_lines(project: Project, ref, workspace=None) -> list[str]:
    """An attachment on the sheet: name, kind and type; SHA-256; links;
    "file missing from workspace" when the workspace lacks it."""
    links = "; ".join(link_text(project, link) for link in ref.links) or "none"
    lines = [f"{ref.name} · {_KIND_TEXT.get(ref.kind, ref.kind)} · {ref.media_type}",
             f"SHA-256: {ref.sha256}", f"Links: {links}"]
    if workspace is not None and attachment_file(workspace, ref.sha256) is None:
        lines.append(ATTACHMENT_MISSING)
    return lines


def sheet_blocks(project: Project, *, version: str, exported_utc: str, include_notes: bool,
                 tz: tzinfo | None = None, workspace=None) -> list[Block]:
    """The experiment sheet, block by block. Times: local, with the offset
    (local_time_text); tz for tests. workspace: to say which attachments
    are missing from it (None: not checked)."""
    lb = project.lab_book
    blocks = [Block("title", "Experiment sheet"),
              Block("text", f"Project: {project.project.name or project.project.id}"),
              Block("text", f"PysternBlot version: {version}"),
              Block("text", f"Exported: {local_time_text(exported_utc, tz)}")]
    linked: set[tuple[str, int | None]] = set()
    for i, gel in enumerate(lb.gels):
        blocks.append(Block("page") if i else Block("gap"))
        blocks.append(Block("h2", f"Gel: {gel_text(gel)} ({len(gel.lanes)} lanes)"))
        blocks.append(Block("mockup", gel=gel))
        header, rows = lane_table(project, gel)
        blocks.append(Block("table", header=header, rows=rows))
        blocks.append(Block("h3", "Blots and channels from this gel"))
        entries = 0
        for blot_id, ch in _targets(project):
            link, inherited = _effective(project, blot_id, ch)
            if link is None or link.gel_id != gel.id:
                continue
            linked.add((blot_id, ch))
            entries += 1
            how = " (the blot's link)" if inherited else ""
            blocks.append(Block("text", f"{_target_text(project, blot_id, ch)}: lanes "
                                        f"{link.first_lane}–{link.last_lane}{how}"))
            blocks += [Block("small", "    " + line) for line in _probe_block(project, blot_id, ch)]
        if not entries:
            blocks.append(Block("text", "No blot or channel is linked to this gel."))
    unlinked = [(b, ch) for b, ch in _targets(project)
                if (b, ch) not in linked and find_probes(lb, b, ch)]
    if unlinked:
        blocks += [Block("gap"), Block("h2", "Blots without a gel")]
        for blot_id, ch in unlinked:
            blocks.append(Block("text", _target_text(project, blot_id, ch)))
            blocks += [Block("small", "    " + line) for line in _probe_block(project, blot_id, ch)]
    if lb.methods:
        blocks += [Block("gap"), Block("h2", "Method presets")]
        for preset in lb.methods:
            blocks.append(Block("text", f"{preset.kind.capitalize()}: {preset.name or preset.id}"))
            if preset.text:
                blocks.append(Block("small", "    " + preset.text))
    if lb.attachments:
        blocks += [Block("gap"), Block("h2", "Attachments")]
        for ref in lb.attachments:
            lines = attachment_lines(project, ref, workspace)
            blocks.append(Block("text", lines[0]))
            blocks += [Block("small", "    " + line) for line in lines[1:]]
    if include_notes:
        blocks += [Block("page"), Block("h2", "Notes")]
        entries = current_entries(lb)
        if not entries:
            blocks.append(Block("text", "No notes."))
        for entry in entries:
            blocks.append(Block("gap"))
            blocks += [Block("h3" if i == 0 else "small", line)
                       for i, line in enumerate(note_header(project, entry, tz))]
            blocks.append(Block("text", "(withdrawn)" if entry.withdrawn else entry.text))
        blocks += [Block("gap"), Block("small", CLOCK_NOTE), Block("small", AUTHOR_NOTE)]
    return blocks


# ---------------------------------------------------------------------------
# Lab book files
# ---------------------------------------------------------------------------

NOTEBOOK = "notebook"
ANTIBODY_CSV_COLUMNS = ("id", "kind", "name", "target", "host", "clonality", "clone",
                        "conjugate", "supplier", "catalog_number", "lot", "rrid",
                        "library_entry_id", "copied_utc", "library_sha256")

FMT_JSON = "lab_book_json"
FMT_ENTRY = "lab_book_entry_md"
FMT_ANTIBODIES = "lab_book_antibodies_csv"
FMT_GEL = "lab_book_gel_csv"
FMT_ATTACHMENT = "lab_book_attachment"


def _usable(path: Path) -> bool:
    """Absent, or an empty folder."""
    if not path.exists():
        return True
    return path.is_dir() and not any(path.iterdir())


def notebook_folder(parent: str | Path, now_local: datetime) -> Path:
    """<parent>/notebook if absent or empty; else the first absent or empty
    notebook_<YYYY-MM-DD>_<HHMM>, then _2, _3…"""
    parent = Path(parent)
    first = parent / NOTEBOOK
    if _usable(first):
        return first
    base = f"{NOTEBOOK}_{now_local:%Y-%m-%d}_{now_local:%H%M}"
    candidate, n = parent / base, 1
    while not _usable(candidate):
        n += 1
        candidate = parent / f"{base}_{n}"
    return candidate


def safe_file_name(text: str, fallback: str) -> str:
    """Letters (any script), digits, space, "-" and "_" kept; anything else
    "_"; fallback when nothing is left."""
    name = "".join(c if c.isalnum() or c in " -_" else "_" for c in text).strip()
    return name or fallback


def _unique(name: str, used: set[str]) -> str:
    """name, else name_2, name_3… (case-insensitive, as macOS and Windows
    folders are)."""
    candidate, n = name, 1
    while candidate.lower() in used:
        n += 1
        candidate = f"{name}_{n}"
    used.add(candidate.lower())
    return candidate


def entry_file_name(entry: NotebookEntry) -> str:
    date = safe_file_name(entry.experiment_date or "", "undated")
    return f"{date}_{safe_file_name(entry.entry_id, 'note')}_v{entry.version}.md"


def entry_markdown(project: Project, entry: NotebookEntry) -> str:
    """Plain header lines, a blank line, then the text as typed. Times as
    stored (UTC)."""
    lines = [f"Note: {entry.entry_id}",
             f"Version: {entry.version}",
             f"Experiment date: {entry.experiment_date or 'not set'}",
             f"Created (UTC): {entry.created_utc}",
             f"Author: {(entry.author + ' ' + NOT_VERIFIED) if entry.author else 'not set'}"]
    if entry.supersedes_sha256:
        lines.append(f"Supersedes (SHA-256): {entry.supersedes_sha256}")
    if entry.withdrawn:
        lines.append("Withdrawn: yes")
    lines.append("Links: " + ("; ".join(link_text(project, link) for link in entry.links)
                              or "none"))
    lines.append(f"SHA-256: {entry_sha256(entry)}")
    return "\n".join(lines) + "\n\n" + entry.text + ("\n" if entry.text else "")


def antibody_csv_rows(project: Project) -> list[list[Any]]:
    rows: list[list[Any]] = [list(ANTIBODY_CSV_COLUMNS)]
    for ab in project.lab_book.antibodies:
        origin = ab.origin
        rows.append([ab.id, ab.kind, ab.name, ab.target, ab.host, ab.clonality or "", ab.clone,
                     ab.conjugate, ab.supplier, ab.catalog_number, ab.lot, ab.rrid or "",
                     origin.library_entry_id if origin else "",
                     origin.copied_utc if origin else "",
                     origin.library_sha256 if origin else ""])
    return rows


def write_lab_book_files(folder: str | Path, project: Project,
                         written: list[tuple[Path, str]] | None = None, *,
                         workspace=None,
                         missing: list[str] | None = None) -> list[tuple[Path, str]]:
    """Write the lab book files into folder (created; it must be absent or
    empty: FileExistsError otherwise). Returns (path, format) per file, in
    the order written; `written`, when given, receives each one as soon as
    it is complete, so a caller knows what an error left behind. Files are
    opened exclusively: nothing is overwritten."""
    folder = Path(folder)
    if not _usable(folder):
        raise FileExistsError(f"The folder is not empty:\n{folder}")
    lb = project.lab_book
    written = [] if written is None else written
    folder.mkdir(parents=True, exist_ok=True)

    path = folder / "lab_book.json"
    with open(path, "x", encoding="utf-8") as f:
        f.write(dumps_strict(lb.model_dump(mode="json"), indent=2, ensure_ascii=False) + "\n")
    written.append((path, FMT_JSON))

    if lb.entries:
        (folder / "entries").mkdir()
    used: set[str] = set()
    for entry in lb.entries:
        name = entry_file_name(entry)
        stem = _unique(name.removesuffix(".md"), used)
        path = folder / "entries" / f"{stem}.md"
        with open(path, "x", encoding="utf-8", newline="\n") as f:
            f.write(entry_markdown(project, entry))
        written.append((path, FMT_ENTRY))

    path = folder / "antibodies.csv"
    write_csv(path, antibody_csv_rows(project), exclusive=True)
    written.append((path, FMT_ANTIBODIES))

    if lb.gels:
        (folder / "gels").mkdir()
    used = set()
    for gel in lb.gels:
        name = _unique(safe_file_name(gel.name, safe_file_name(gel.id, "gel")), used)
        header, rows = lane_table(project, gel)
        path = folder / "gels" / f"{name}.csv"
        write_csv(path, [header, *rows], exclusive=True)
        written.append((path, FMT_GEL))

    # Attachments, byte for byte, named by their SHA-256; one missing from
    # the workspace is skipped and named in `missing`.
    if workspace is not None and lb.attachments:
        (folder / "attachments").mkdir()
        for ref in lb.attachments:
            src = attachment_file(workspace, ref.sha256)
            if src is None:
                if missing is not None:
                    missing.append(ref.name)
                continue
            path = folder / "attachments" / f"{ref.sha256}{extension(ref.media_type, ref.name)}"
            with open(src, "rb") as fin, open(path, "xb") as fout:
                shutil.copyfileobj(fin, fout)
            written.append((path, FMT_ATTACHMENT))
    return written
