# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, version 3 of the License.

"""
Journal page presets (``resources/journal_presets.json``).

The file is a byte-identical copy of Pycrograph's
``pycrograph/resources/journal_presets.json``, the reference list shared by
the Pyblication suite (tests/test_journal_presets.py pins its SHA-256 and
compares it with a sibling Pycrograph checkout when there is one). This
module does not import Pycrograph: it validates the file the same way
(pycrograph/journal_presets.py) with its own models.

Each entry gives a final printed size (width, maximum height), a minimum
raster dpi, a default font and its journal range, a minimum line width,
and where the numbers come from (``status``, ``unverified``). A canvas
stores a snapshot of its preset (models.CanvasPreset), so a later
correction of this file never changes an existing project.

No Qt: importable from headless code.
"""

from __future__ import annotations

from functools import lru_cache
from importlib.resources import files
from typing import Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .models import CanvasPreset

SCHEMA = 1
RESOURCE = "journal_presets.json"
Status = Literal["official", "secondary", "mixed"]
CHECKABLE_FIELDS = ("width_mm", "max_height_mm", "dpi", "font_family", "font_size_pt",
                    "font_min_pt", "font_max_pt", "min_line_pt")


class JournalPreset(BaseModel):
    """One catalog entry: the page values plus their provenance."""
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(min_length=1)
    publisher: str = Field(min_length=1)
    width_mm: float = Field(gt=0)
    max_height_mm: float = Field(gt=0)
    dpi: int = Field(ge=72)
    font_family: str = Field(min_length=1)
    font_size_pt: float = Field(gt=0)
    font_min_pt: Optional[float] = Field(None, gt=0)
    font_max_pt: Optional[float] = Field(None, gt=0)
    min_line_pt: float = Field(gt=0)
    status: Status
    unverified: tuple[str, ...] = ()
    applies_to: tuple[str, ...] = ()
    source: str = Field(min_length=1)
    note: str = ""

    @model_validator(mode="after")
    def _coherent(self) -> "JournalPreset":
        bad = [f for f in self.unverified if f not in CHECKABLE_FIELDS]
        if bad:
            raise ValueError(f"{self.name}: unverified names unknown fields {bad}")
        lo, hi = self.font_min_pt, self.font_max_pt
        if lo is not None and hi is not None and lo > hi:
            raise ValueError(f"{self.name}: font_min_pt > font_max_pt")
        if (lo is not None and self.font_size_pt < lo) or (hi is not None and self.font_size_pt > hi):
            raise ValueError(f"{self.name}: font_size_pt outside the journal range")
        return self

    def snapshot(self) -> CanvasPreset:
        """The part a canvas stores (models.CanvasPreset)."""
        return CanvasPreset(
            name=self.name, publisher=self.publisher,
            width_mm=self.width_mm, max_height_mm=self.max_height_mm, dpi=self.dpi,
            font_family=self.font_family, font_size_pt=self.font_size_pt,
            font_min_pt=self.font_min_pt, font_max_pt=self.font_max_pt,
            min_line_pt=self.min_line_pt,
        )


class Catalog(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_: int = Field(alias="schema")
    checked: str
    legend: Dict[str, str] = Field(default_factory=dict)
    presets: tuple[JournalPreset, ...] = Field(min_length=1)
    not_included: Dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _unique(self) -> "Catalog":
        if self.schema_ != SCHEMA:
            raise ValueError(f"journal presets schema {self.schema_} (expected {SCHEMA})")
        names = [p.name for p in self.presets]
        dup = sorted({n for n in names if names.count(n) > 1})
        if dup:
            raise ValueError(f"duplicate preset names: {', '.join(dup)}")
        return self

    def get(self, name: str) -> Optional[JournalPreset]:
        return next((p for p in self.presets if p.name == name), None)

    def publishers(self) -> List[str]:
        """In catalog order."""
        return list(dict.fromkeys(p.publisher for p in self.presets))

    def by_publisher(self, publisher: str) -> List[JournalPreset]:
        return [p for p in self.presets if p.publisher == publisher]


def parse_catalog(text: str) -> Catalog:
    """Validate the catalog JSON; raises (pydantic ValidationError) if invalid."""
    return Catalog.model_validate_json(text)


def resource_text() -> str:
    return files("pysternblot").joinpath("resources", RESOURCE).read_text(encoding="utf-8")


@lru_cache(maxsize=1)
def load_catalog() -> Catalog:
    """The bundled catalog (validated once; raises if the file is invalid)."""
    return parse_catalog(resource_text())


def publisher_widths(publisher: Optional[str]) -> List[tuple[float, List[str]]]:
    """The distinct preset widths of a publisher, narrowest first, each with
    the names of its presets (the panel's quick widths and the page guides);
    [] for no or an unknown publisher."""
    if not publisher:
        return []
    widths: dict[float, List[str]] = {}
    for p in load_catalog().by_publisher(publisher):
        widths.setdefault(float(p.width_mm), []).append(p.name)
    return sorted(widths.items())


def narrowest_width_mm(publisher: Optional[str], fallback: float) -> float:
    """The narrowest preset width of a publisher (a new panel's default
    width); fallback if the publisher is unknown."""
    widths = publisher_widths(publisher)
    return widths[0][0] if widths else fallback
