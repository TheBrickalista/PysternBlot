# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, version 3 of the License.

"""
What journals ask for the original (uncropped) blot and gel images behind a
figure (``resources/journal_source_data.json``), and the figure number of a
figure reference ("Fig. 2B" -> main figure 2).

PysternBlot works on one panel at a time (one project = one panel, e.g.
"Fig. 2B"). It never combines panels: a profile says how the user assembles
the files of all panels into what the journal wants, and which final file
name to use. Each profile cites its sources and the date they were checked;
nothing is claimed for a journal that is not listed. "Other journal"
(other_profile) is defined here, not in the file: it has no source.

No Qt: importable from headless code.
"""

from __future__ import annotations

import re
import string
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from importlib.resources import files
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

SCHEMA = 1
RESOURCE = "journal_source_data.json"
OTHER_ID = "other"

Delivery = Literal["manuscript", "figure", "figure_zip", "figure_zip_panels"]
FigureKind = Literal["main", "supplementary", "extended_data", "figure_supplement",
                     "expanded_view"]

# Placeholders a final-name template may use: {n} figure number, {m}
# figure-supplement number.
TEMPLATE_FIELDS = frozenset({"n", "m"})

NO_FINAL_NAME = "None set by the journal"
_KIND_LABEL = {
    "main": "main figure",
    "supplementary": "supplementary figure",
    "extended_data": "Extended Data figure",
    "figure_supplement": "figure supplement",
    "expanded_view": "Expanded View figure",
}
_KINDS: tuple[FigureKind, ...] = ("main", "supplementary", "extended_data", "figure_supplement",
                                  "expanded_view")


def _template_fields(template: str) -> set[str]:
    return {name for _lit, name, _spec, _conv in string.Formatter().parse(template)
            if name is not None}


class Source(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    url: str = Field(pattern=r"^https://\S+$")
    checked: date
    note: str = ""


class FinalName(BaseModel):
    """The file name the journal wants for the assembled file: `fixed`
    whatever the figure (PLOS's S1_raw_images), else a template per kind of
    figure ({n}, {m}); a kind without a template has no name."""
    model_config = ConfigDict(extra="forbid", frozen=True)

    fixed: str | None = None
    main: str | None = None
    supplementary: str | None = None
    extended_data: str | None = None
    figure_supplement: str | None = None
    expanded_view: str | None = None      # EMBO Press "Figure EV2"
    note: str = ""

    @model_validator(mode="after")
    def _coherent(self) -> FinalName:
        templates = [getattr(self, k) for k in _KINDS]
        if self.fixed is not None:
            if any(t is not None for t in templates):
                raise ValueError("final_name: fixed excludes per-kind templates")
            if _template_fields(self.fixed):
                raise ValueError("final_name: a fixed name has no placeholders")
        elif not any(t is not None for t in templates):
            raise ValueError("final_name: give fixed or at least one template (or null)")
        for kind in _KINDS:
            t = getattr(self, kind)
            if t is None:
                continue
            fields = _template_fields(t)
            if not fields <= TEMPLATE_FIELDS:
                raise ValueError(f"final_name.{kind}: unknown placeholders {sorted(fields - TEMPLATE_FIELDS)}")
            if "n" not in fields:
                raise ValueError(f"final_name.{kind}: a template needs {{n}}")
            if ("m" in fields) != (kind == "figure_supplement"):
                raise ValueError(f"final_name.{kind}: {{m}} only, and always, for a figure supplement")
        return self

    def template(self, kind: FigureKind) -> str | None:
        return getattr(self, kind)


class Profile(BaseModel):
    """One journal (or group of journals sharing the same rules)."""
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    name: str = Field(min_length=1)
    publisher: str = Field(min_length=1)
    journals: tuple[str, ...] = Field(min_length=1)
    delivery: Delivery
    accepted_formats: tuple[str, ...] = Field(min_length=1)
    final_name: FinalName | None = None
    upload_as: str | None = None
    required_labels: tuple[str, ...] = ()
    size_limit_mb: float | None = Field(None, gt=0)
    size_limit_scope: str | None = None
    timing: str = Field(min_length=1)
    asks: str = Field(min_length=1)
    what_to_do: str = Field(min_length=1)
    notes: tuple[str, ...] = ()
    requires_sources: bool = False
    sources: tuple[Source, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _coherent(self) -> Profile:
        if (self.size_limit_mb is None) != (self.size_limit_scope is None):
            raise ValueError(f"{self.id}: size_limit_mb and size_limit_scope go together")
        fields = _template_fields(self.what_to_do)
        if not fields <= {"final_name"}:
            raise ValueError(f"{self.id}: what_to_do may only use {{final_name}}")
        if "final_name" in fields and self.final_name is None:
            raise ValueError(f"{self.id}: what_to_do uses {{final_name}} but there is none")
        return self

    @property
    def checked(self) -> date:
        """The most recent check of its sources."""
        return max(s.checked for s in self.sources)


class Catalog(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_: int = Field(alias="schema")
    legend: dict[str, str] = Field(default_factory=dict)
    profiles: tuple[Profile, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _unique(self) -> Catalog:
        if self.schema_ != SCHEMA:
            raise ValueError(f"journal source data schema {self.schema_} (expected {SCHEMA})")
        ids = [p.id for p in self.profiles]
        dup = sorted({i for i in ids if ids.count(i) > 1})
        if dup:
            raise ValueError(f"duplicate profile ids: {', '.join(dup)}")
        if OTHER_ID in ids:
            raise ValueError(f"'{OTHER_ID}' is reserved for the built-in Other journal")
        return self

    def get(self, profile_id: str) -> Profile | None:
        if profile_id == OTHER_ID:
            return other_profile()
        return next((p for p in self.profiles if p.id == profile_id), None)

    def with_other(self) -> list[Profile]:
        """The profiles in file order, then Other journal (the picker's list)."""
        return [*self.profiles, other_profile()]


def parse_catalog(text: str) -> Catalog:
    """Validate the JSON; raises (pydantic ValidationError) if invalid."""
    return Catalog.model_validate_json(text)


def resource_text() -> str:
    return files("pysternblot").joinpath("resources", RESOURCE).read_text(encoding="utf-8")


@lru_cache(maxsize=1)
def load_catalog() -> Catalog:
    """The bundled profiles (validated once; raises if the file is invalid)."""
    return parse_catalog(resource_text())


@lru_cache(maxsize=1)
def other_profile() -> Profile:
    """Other journal: the same files, generic instructions, no source (so
    built without the sourced-profile validation)."""
    return Profile.model_construct(
        id=OTHER_ID, name="Other journal", publisher="", journals=(),
        delivery="manuscript", accepted_formats=(), final_name=None, upload_as=None,
        required_labels=(), size_limit_mb=None, size_limit_scope=None,
        timing="Check the journal's author guidelines",
        asks=("Requirements vary: check the journal's author guidelines for what to send, "
              "its format, file name and size limit."),
        what_to_do=("Combine the pages as the journal asks: often one PDF for all figures, "
                    "or one file per figure."),
        notes=(), requires_sources=False, sources=(),
    )


# ---------------------------------------------------------------------------
# Figure numbers
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class FigureNumber:
    kind: FigureKind
    number: int
    supplement: int | None = None     # figure_supplement only
    panel: str = ""                   # as written: "B", "bc", "E-F"

    @property
    def label(self) -> str:
        """E.g. "2", "S3", "Extended Data 1", "2—figure supplement 1"."""
        if self.kind == "supplementary":
            return f"S{self.number}"
        if self.kind == "extended_data":
            return f"Extended Data {self.number}"
        if self.kind == "figure_supplement":
            return f"{self.number}—figure supplement {self.supplement}"
        if self.kind == "expanded_view":
            return f"EV{self.number}"
        return str(self.number)


_FIG = r"fig(?:ure)?s??\.?"   # lazy plural: "FigS3" is S3, not "Figs" 3
_FIGURE_SUPPLEMENT = re.compile(
    rf"^\s*{_FIG}\s*(?P<n>\d+)\s*[-‐-―]\s*figure\s+supplement\s+(?P<m>\d+)\b",
    re.IGNORECASE)
_DASH = "-‐-―"           # hyphen-minus, hyphen, figure dash to horizontal bar
_FIGURE = re.compile(
    rf"^\s*(?P<prefix>supplementary|supplemental|extended\s+data)?\s*{_FIG}\s*"
    r"(?:(?P<ev>ev)|(?P<s>s))?(?P<n>\d+)"
    # A panel, or a range of panels ("E-F", "E–F": EMBO's "1E-F").
    rf"(?P<panel>(?:[a-z]+(?:\s*[{_DASH}]\s*[a-z]{{1,3}}\b)?)?)\b",
    re.IGNORECASE)


def parse_figure_reference(text: str | None) -> FigureNumber | None:
    """The figure number of a figure reference, or None when there is none
    to read (empty, or not of the form "Fig. 2B", "Figure 2", "Fig. S3A",
    "Supplementary Fig. 3", "Extended Data Fig. 1",
    "Figure 2—figure supplement 1", "Fig. EV2B", "Fig. 1E-F")."""
    if not text:
        return None
    m = _FIGURE_SUPPLEMENT.match(text)
    if m:
        return FigureNumber("figure_supplement", int(m["n"]), int(m["m"]))
    m = _FIGURE.match(text)
    if not m:
        return None
    prefix = (m["prefix"] or "").lower()
    if m["ev"]:
        if prefix:                     # "Supplementary Fig. EV2": not a figure kind
            return None
        kind: FigureKind = "expanded_view"
    elif prefix.startswith("extended"):
        kind = "extended_data"
    elif prefix or m["s"]:
        kind = "supplementary"
    else:
        kind = "main"
    return FigureNumber(kind, int(m["n"]), None, m["panel"] or "")


def panel_folder_name(profile: Profile, figure_reference: str | None) -> str | None:
    """The panel's subfolder for a journal that wants one per panel (EMBO
    Press: "Fig. 2B" -> "2B", "Fig. EV2B" -> "EV2B", "Fig. 1E-F" -> "1E-F"):
    the figure's label and the panel in capitals, any dash as "-". None when
    the journal names no folder for this kind of figure (final_name() is
    None). Without a panel letter, the figure's label alone ("2")."""
    if not needs_figure_number(profile) or final_name(profile, figure_reference) is None:
        return None
    number = parse_figure_reference(figure_reference)
    panel = re.sub(rf"\s*[{_DASH}]\s*", "-", number.panel).upper()
    return f"{number.label}{panel}"


def final_name(profile: Profile, figure_reference: str | None) -> str | None:
    """The journal's name for the assembled file, for this figure reference;
    None when the journal sets none, or when it needs a figure number that
    cannot be read (the export then asks for it)."""
    fn = profile.final_name
    if fn is None:
        return None
    if fn.fixed is not None:
        return fn.fixed
    number = parse_figure_reference(figure_reference)
    if number is None:
        return None
    template = fn.template(number.kind)
    if template is None:
        return None
    return template.format(n=number.number, m=number.supplement)


def needs_figure_number(profile: Profile) -> bool:
    """True when the final name depends on the figure number."""
    return profile.final_name is not None and profile.final_name.fixed is None


def describe_final_name(profile: Profile) -> str:
    """The final name as the Export window shows it, e.g. "SourceDataF#
    (main figure) or SourceDataFS# (supplementary figure)", "Blot
    transparency (title of the supplementary figure)"."""
    fn = profile.final_name
    if fn is None:
        return NO_FINAL_NAME
    if fn.fixed is not None:
        return f"{fn.fixed} ({fn.note})" if fn.note else fn.fixed
    parts = [f"{t.format(n='#', m='#')} ({_KIND_LABEL[kind]})"
             for kind in _KINDS if (t := fn.template(kind)) is not None]
    text = " or ".join(parts)
    return f"{text}; {fn.note}" if fn.note else text
