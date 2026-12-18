# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, version 3 of the License.

"""
The text of an "Original data for journals" export: the size note and the
<base>_<profile>_how_to_assemble.txt file, for one panel and one journal
profile (journal_source_data.py).

PysternBlot exports one panel at a time. The instructions say, for the
chosen journal, how the user combines these files with those of the other
panels, and which final name to use. Every requirement quoted comes from
the profile, which cites its sources and when they were checked.

No Qt: importable from headless code.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from .journal_source_data import OTHER_ID, Profile

ONE_PANEL_NOTE = "PysternBlot exports one panel at a time; it does not combine panels."

DELIVERY_TEXT = {
    "manuscript": "One file for all figures of the manuscript",
    "figure": "One file per figure",
    "figure_zip": "One zipped folder per figure",
    "figure_zip_panels": "One zipped folder per figure, one subfolder per panel",
}

_DELIVERY_LINE = {
    "manuscript": ("{name} wants one file for the whole manuscript: combine these pages "
                   "with those of every other panel, in figure order."),
    "figure": ("{name} wants one file per figure: combine these pages only with those of "
               "the other panels of the same figure."),
    "figure_zip": ("{name} wants one zipped folder per figure: put these files only with "
                   "those of the other panels of the same figure."),
    "figure_zip_panels": ("{name} wants one zipped folder per figure, with one subfolder per "
                          "panel: this panel's files are in “{figure}/{panel}”. Put the folders "
                          "of the other panels of the same figure into “{figure}” too, then zip "
                          "“{figure}”. This file and the files next to it are your records: "
                          "they do not go into the zip."),
}

ZIP_DELIVERIES = ("figure_zip", "figure_zip_panels")

GREEK_NAMES = {
    "α": "alpha", "β": "beta", "γ": "gamma", "δ": "delta", "ε": "epsilon", "ζ": "zeta",
    "η": "eta", "θ": "theta", "ι": "iota", "κ": "kappa", "λ": "lambda", "μ": "mu",
    "ν": "nu", "ξ": "xi", "ο": "omicron", "π": "pi", "ρ": "rho", "σ": "sigma", "ς": "sigma",
    "τ": "tau", "υ": "upsilon", "φ": "phi", "χ": "chi", "ψ": "psi", "ω": "omega",
}


def instructions_filename(base: str, profile: Profile) -> str:
    """E.g. "Fig2B_plos_how_to_assemble.txt": the figure reference keeps the
    files of several panels apart in one folder."""
    return f"{base}_{profile.id}_how_to_assemble.txt"


def format_mb(size_bytes: int) -> str:
    """Megabytes of 1,000,000 bytes, one decimal: "3.9 MB"."""
    return f"{size_bytes / 1_000_000:.1f} MB"


def size_limit_text(profile: Profile) -> str:
    """"20 MB for one file covering all figures", or "None stated"."""
    if profile.size_limit_mb is None:
        return "None stated"
    return f"{profile.size_limit_mb:g} MB for {profile.size_limit_scope}"


def size_note(profile: Profile, size_bytes: int) -> str | None:
    """How this panel's file(s) compare with the journal's limit; never a
    refusal. size_bytes: the combined PDF, plus the source files for a
    zipped folder per figure. None when the journal states no limit."""
    if profile.size_limit_mb is None:
        return None
    what = "files are" if profile.delivery in ZIP_DELIVERIES else "file is"
    return (f"This panel's {what} {format_mb(size_bytes)} of {profile.name}'s "
            f"{profile.size_limit_mb:g} MB limit for {profile.size_limit_scope}.")


def final_name_text(profile: Profile, final_name: str | None) -> str:
    """The final name as the instructions give it: with the profile's note
    for a fixed name (JCS: "Blot transparency (title of the supplementary
    figure)"), else "none set by the journal"."""
    if not final_name:
        return "none set by the journal"
    fn = profile.final_name
    if fn is not None and fn.fixed is not None and fn.note:
        return f"{final_name} ({fn.note})"
    return final_name


# ---------------------------------------------------------------------------
# File and folder names for a journal that wants one subfolder per panel
# (EMBO Press: "Figure 2/2B/western actin.tif")
# ---------------------------------------------------------------------------

FILE_NAME_MAX = 60
ASSAY = "western"
_WINDOWS_RESERVED = frozenset(
    {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)),
     *(f"LPT{i}" for i in range(1, 10))})


def safe_file_name(text: str | None) -> str:
    """A file or folder name readable on macOS and Windows, from free text:
    Greek letters by name (β -> beta), NFC, letters, digits, spaces and
    - _ ( ) . kept, anything else "_", runs of spaces collapsed, no leading
    or trailing space or dot, at most FILE_NAME_MAX characters, a Windows
    reserved name ("CON", "COM1.txt", ...) given "_" after its first part. "" when nothing is
    left."""
    text = "".join(GREEK_NAMES.get(c.lower(), c) for c in (text or ""))
    text = unicodedata.normalize("NFC", text)
    text = "".join(c if c.isalnum() or c in " -_()." else "_" for c in text)
    text = re.sub(r"\s+", " ", text).strip(" .")
    text = text[:FILE_NAME_MAX].strip(" .")
    stem, dot, rest = text.partition(".")
    if stem.upper() in _WINDOWS_RESERVED:     # reserved whatever the extension
        text = f"{stem}_{dot}{rest}"
    return text


def panel_file_stems(rows) -> list[str]:
    """One name per figure row (blot, channel or None), in row order:
    "western <protein label>" (an NIR channel's own label), else
    "western <antibody>", else "western row <i>"; sanitised (safe_file_name)
    and unique within the panel, ignoring case (macOS and Windows): names
    that clash get " row <i>"."""
    names = []
    for i, (blot, ch) in enumerate(rows, start=1):
        source = ch if ch is not None else blot
        label = (source.protein_label.text or "").strip() or (source.antibody_name or "").strip()
        name = safe_file_name(f"{ASSAY} {label}") if label else ""
        names.append(name if name and name != ASSAY else f"{ASSAY} row {i}")
    folded = [n.casefold() for n in names]
    names = [f"{n} row {i}" if folded.count(n.casefold()) > 1 else n
             for i, n in enumerate(names, start=1)]
    seen: set[str] = set()
    out = []
    for n in names:              # a typed label can still clash ("western x row 2")
        candidate, k = n, 2
        while candidate.casefold() in seen:
            candidate, k = f"{n} ({k})", k + 1
        seen.add(candidate.casefold())
        out.append(candidate)
    return out


def is_tiff(name: str) -> bool:
    return name.lower().endswith((".tif", ".tiff"))


NOT_TIFF_TEXT = "not TIFF: exported as it was imported"
SOURCE_DATA_README = "README.txt"


@dataclass(frozen=True)
class WrittenFile:
    name: str           # file name, in the export folder
    description: str    # e.g. "page, row 1 (PDF)"
    sha256: str


@dataclass(frozen=True)
class OnPages:
    """What the pages carry, for "On these pages: ..."."""
    markers: str = "none"     # "all" | "some" | "none" rows with molecular-weight markers
    lane_labels: bool = False
    capture: str = "none"     # "all" | "some" | "none" rows with a capture line
    # The lane-label choice of the export (loading_order.py): "none" (the
    # figure legend only), "x_marks", "figure_lanes" or "all_lanes";
    # loading_order_some: only some rows have a gel link.
    loading_order: str = "none"
    loading_order_some: bool = False

    def text(self) -> str:
        parts = ["figure reference and row", "the region used (red outline)"]
        if self.markers == "all":
            parts.append("molecular-weight markers")
        elif self.markers == "some":
            parts.append("molecular-weight markers (not on every row)")
        if self.lane_labels:
            parts.append("lane labels")
        if self.capture == "all":
            parts.append("capture method")
        elif self.capture == "some":
            parts.append("capture method (not on every row)")
        if self.loading_order != "none":
            part = _LOADING_ORDER_TEXT[self.loading_order]
            parts.append(part + (" (not on every row)" if self.loading_order_some else ""))
        return "On these pages: " + ", ".join(parts) + "."


_LOADING_ORDER_TEXT = {
    "x_marks": "gel lanes not in the figure marked X",
    "figure_lanes": "loading plan of the figure's lanes",
    "all_lanes": "full loading order (figure lanes marked)",
}


def instructions_text(
    profile: Profile,
    *,
    figure_reference: str | None,
    final_name: str | None,
    version: str,
    exported_utc: str,
    files: list[WrittenFile],
    size_bytes: int,
    on_pages: OnPages,
    panel_folder: str | None = None,
) -> str:
    """The how_to_assemble.txt text (ends with a newline). panel_folder:
    for a journal that wants one subfolder per panel, the panel's folder
    (inside the figure folder, final_name)."""
    name = profile.name
    other = profile.id == OTHER_ID
    ref = figure_reference or "figure reference not set"
    lines = [f"Original data for {name} — {ref}",
             f"Made by PysternBlot {version} on {exported_utc}."]
    if other:
        lines.append("No journal is chosen: check the journal's author guidelines.")
    else:
        dates = sorted({s.checked.isoformat() for s in profile.sources})
        lines.append(f"Journal requirements checked on {' and '.join(dates)}; "
                     "check the journal's current author guidelines:")
        lines += [f"  {s.url}" + (f" ({s.note})" if s.note else "") for s in profile.sources]

    lines += ["", f"What {name} asks for", f"  {profile.asks}",
              "", "How to assemble",
              f"  {profile.what_to_do.format(final_name=final_name or '')}"]
    if not other:
        lines.append("  " + _DELIVERY_LINE[profile.delivery].format(
            name=name, figure=final_name or "", panel=panel_folder or ""))
    lines.append(f"  Final file name: {final_name_text(profile, final_name)}")
    if profile.upload_as:
        lines.append(f"  Upload as: {profile.upload_as}")
    if profile.size_limit_mb is None:
        lines.append("  Size limit: none stated.")
    else:
        lines.append(f"  Size limit: {size_limit_text(profile)}. {size_note(profile, size_bytes)}")
    lines.append(f"  When: {profile.timing}")

    lines.append("")
    if profile.required_labels:
        lines.append(f"Labels {name} requires")
        lines += [f"  - {label}" for label in profile.required_labels]
    lines.append(on_pages.text())

    lines += ["", "Files written for this panel"]
    lines += [f"  {f.name} — {f.description} — SHA-256 {f.sha256}" for f in files]

    lines += ["", "Notes"]
    lines += [f"  - {n}" for n in profile.notes]
    lines.append(f"  - {ONE_PANEL_NOTE}")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# README.txt in the panel folder (for the journal)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ReadmeRow:
    """What the README says of one figure row: all from the project and
    its integrity report."""
    number: int
    total: int
    name: str                   # the row's file stem, e.g. "western GAPDH"
    header: str                 # "Protein: … · Antibody: … · Modality: …[ · Channel: …]"
    source_name: str            # the file name as imported, or "not recorded"
    crop: str                   # the page's crop line
    capture: str | None         # the page's "Captured with" line
    files: tuple[WrittenFile, ...]
    loading_order: str | None = None   # the page's loading-order line, when printed


def readme_text(*, figure_reference: str | None, version: str, exported_utc: str,
                rows: list[ReadmeRow], on_pages: OnPages) -> str:
    """The panel folder's README.txt (ends with a newline)."""
    ref = figure_reference or "figure reference not set"
    lines = [f"Source data for {ref} — western blot",
             f"Made by PysternBlot {version} on {exported_utc}.",
             "Files in this folder, by row of the figure (top to bottom):"]
    for r in rows:
        lines += ["", f"Row {r.number} of {r.total}: {r.name}",
                  f"  Assay: western blot · {r.header}",
                  f"  Source file as imported: {r.source_name}",
                  f"  {r.crop}"]
        if r.capture:
            lines.append(f"  {r.capture}")
        if r.loading_order:
            lines.append(f"  {r.loading_order}")
        lines += [f"  {f.name} — {f.description} — SHA-256 {f.sha256}" for f in r.files]
    lines += ["", on_pages.text()]
    return "\n".join(lines) + "\n"
