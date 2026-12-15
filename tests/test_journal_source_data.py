# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, version 3 of the License.

"""The journal source-data profiles (resources/journal_source_data.json) and
the figure-number parser (journal_source_data.py)."""

from __future__ import annotations

import json
from datetime import date

import pytest
from pydantic import ValidationError

from pysternblot import journal_source_data as jsd
from pysternblot.journal_source_data import (
    FigureNumber,
    describe_final_name,
    final_name,
    load_catalog,
    needs_figure_number,
    other_profile,
    parse_catalog,
    parse_figure_reference,
)

SEVEN = ["jcs", "plos", "rup", "nature", "cellmet", "elife", "jci", "embo"]   # + EMBO Press


def _raw() -> dict:
    return json.loads(jsd.resource_text())


def _with(change) -> str:
    """The bundled JSON with change(data) applied, as text."""
    data = _raw()
    change(data)
    return json.dumps(data)


# ---------------------------------------------------------------------------
# The bundled profiles
# ---------------------------------------------------------------------------

def test_the_seven_profiles_in_order():
    assert [p.id for p in load_catalog().profiles] == SEVEN


def test_every_profile_is_sourced_and_dated():
    for p in load_catalog().profiles:
        assert p.sources, p.id
        for s in p.sources:
            assert s.url.startswith("https://"), (p.id, s.url)
            assert isinstance(s.checked, date), p.id
            assert s.checked <= date.today(), (p.id, s.checked)


def test_checked_dates_as_given():
    cat = load_catalog()
    assert {s.checked for s in cat.get("jcs").sources} == {date(2026, 12, 14)}
    rup = {s.url: s.checked for s in cat.get("rup").sources}
    assert rup == {"https://rupress.org/jcb/pages/submission-guidelines": date(2026, 12, 14),
                   "https://rupress.org/jem/pages/submission-guidelines": date(2026, 12, 15),
                   "https://rupress.org/jhi/pages/submission-guidelines": date(2026, 12, 15)}
    plos = {s.url: s.checked for s in cat.get("plos").sources}
    assert plos["https://journals.plos.org/globalpublichealth/s/figures"] == date(2026, 10, 25)
    assert plos["https://journals.plos.org/plosone/s/data-availability"] == date(2026, 12, 15)
    for pid in ("nature", "cellmet", "elife", "jci"):
        assert {s.checked for s in cat.get(pid).sources} == {date(2026, 12, 15)}, pid


def test_the_profiles_say_what_the_brief_decided():
    cat = load_catalog()
    delivery = {p.id: p.delivery for p in cat.profiles}
    assert delivery == {"jcs": "manuscript", "plos": "manuscript", "rup": "figure",
                        "nature": "figure", "cellmet": "manuscript", "elife": "figure_zip",
                        "jci": "manuscript", "embo": "figure_zip_panels"}
    limits = {p.id: (p.size_limit_mb, p.size_limit_scope) for p in cat.profiles}
    assert limits["jcs"] == (50, "all supplementary data")
    assert limits["plos"] == (20, "one file covering all figures")
    assert limits["elife"] == (100, "each source data file")
    assert all(limits[i] == (None, None) for i in ("rup", "nature", "cellmet", "jci"))
    assert [p.id for p in cat.profiles if p.requires_sources] == ["elife", "embo"]
    assert cat.get("rup").journals == (
        "Journal of Cell Biology", "Journal of Experimental Medicine", "Journal of Human Immunity")
    jci = cat.get("jci")
    assert jci.name == "JCI" and jci.journals == ("The Journal of Clinical Investigation",)
    assert "JCI Insight is not covered by this source; check its instructions." in jci.notes


def test_wording_never_claims_beyond_examples():
    """Approved strings that must stay as reviewed."""
    cat = load_catalog()
    assert cat.get("plos").what_to_do == (
        "Combine the pages of all panels into one PDF named S1_raw_images, in figure order. "
        "If lanes shown on these pages were left out of the figure, mark them with an X. "
        "Add any labels the pages lack, without covering the data.")
    assert "check eLife's current author guidelines" in cat.get("elife").notes[0]
    assert "check your journal's final-submission instructions" in cat.get("nature").notes[0]
    jcs = cat.get("jcs")
    assert jcs.asks.startswith("Strongly recommended, not a requirement: ")
    assert jcs.timing == "Not stated on the page"
    rup = cat.get("rup")
    assert ("Aim for at least 300 dpi (the page: ‘endeavor to retain a minimum "
            "resolution of 300 dpi’)") in rup.required_labels
    assert "Source data must not be uploaded as supplemental figure files." in rup.notes
    assert "“Full unedited blot/gel for Figure 2B”" in cat.get("jci").asks
    assert ("The page asks for a single PDF in one place and lists PDF, PPT or PPTX "
            "in another.") in cat.get("jci").asks
    elife = cat.get("elife")
    assert elife.timing == "Not stated in the source"
    assert "-" not in elife.final_name.main and "–" in elife.final_name.main
    assert any("sign in" in n for n in cat.get("nature").notes)
    assert any("blocks automated access" in n for n in cat.get("cellmet").notes)


def test_resource_is_packaged_with_the_other_resources():
    assert jsd.resource_text() == jsd.files("pysternblot").joinpath(
        "resources", "journal_source_data.json").read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# Schema: what the loader refuses
# ---------------------------------------------------------------------------

def _first(data):
    return data["profiles"][0]


@pytest.mark.parametrize("change", [
    lambda d: _first(d).update(sources=[]),
    lambda d: _first(d)["sources"][0].pop("checked"),
    lambda d: _first(d)["sources"][0].update(checked="14/12/2026"),
    lambda d: _first(d)["sources"][0].update(url="http://example.org/x"),
    lambda d: _first(d).update(delivery="per_panel"),
    lambda d: _first(d).update(size_limit_scope=None),             # limit without scope
    lambda d: _first(d).update(unknown_field=1),
    lambda d: d["profiles"].append(dict(_first(d))),                # duplicate id
    lambda d: d.update(schema=2),
    lambda d: _first(d).update(id="other"),                         # reserved
    lambda d: _first(d).update(final_name={"main": "SourceDataF{x}"}),
    lambda d: _first(d).update(final_name={"main": "SourceData"}),  # template without {n}
    lambda d: _first(d).update(final_name={"fixed": "A", "main": "B{n}"}),
    lambda d: _first(d).update(final_name={"main": "F{n}-{m}"}),    # {m} outside a supplement
    lambda d: _first(d).update(final_name={}),
    lambda d: _first(d).update(final_name=None, what_to_do="Name it {final_name}."),
    lambda d: _first(d).update(what_to_do="Name it {n}."),
])
def test_invalid_profiles_are_refused(change):
    with pytest.raises(ValidationError):
        parse_catalog(_with(change))


def test_the_bundled_file_is_valid_as_is():
    assert parse_catalog(_with(lambda d: None)) == load_catalog()


# ---------------------------------------------------------------------------
# Other journal
# ---------------------------------------------------------------------------

def test_other_journal_is_built_in_and_last():
    cat = load_catalog()
    other = other_profile()
    assert cat.with_other()[-1] is other and cat.get("other") is other
    assert [p.id for p in cat.with_other()] == [*SEVEN, "other"]
    assert other.name == "Other journal" and other.final_name is None
    assert other.sources == () and other.size_limit_mb is None
    assert final_name(other, "Fig. 2B") is None
    assert describe_final_name(other) == "None set by the journal"


# ---------------------------------------------------------------------------
# Figure numbers
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("text,expected", [
    ("Fig. 2B", FigureNumber("main", 2, None, "B")),
    ("Figure 2", FigureNumber("main", 2)),
    ("fig 12", FigureNumber("main", 12)),
    ("Fig.2B", FigureNumber("main", 2, None, "B")),
    ("Fig. 2B, left", FigureNumber("main", 2, None, "B")),
    ("Fig. S3A", FigureNumber("supplementary", 3, None, "A")),
    ("FigS3", FigureNumber("supplementary", 3)),
    ("Figure S1", FigureNumber("supplementary", 1)),
    ("Supplementary Fig. 3", FigureNumber("supplementary", 3)),
    ("Supplemental Figure 4C", FigureNumber("supplementary", 4, None, "C")),
    ("Extended Data Fig. 1", FigureNumber("extended_data", 1)),
    ("Extended Data Figure 10b", FigureNumber("extended_data", 10, None, "b")),
    ("Figure 2—figure supplement 1", FigureNumber("figure_supplement", 2, 1)),
    ("Figure 2-figure supplement 3", FigureNumber("figure_supplement", 2, 3)),
    ("", None),
    (None, None),
    ("   ", None),
    ("nonsense", None),
    ("2B", None),
    ("Table 1", None),
    ("Figure", None),
    ("Fig. B", None),
])
def test_parse_figure_reference(text, expected):
    assert parse_figure_reference(text) == expected


@pytest.mark.parametrize("number,label", [
    (FigureNumber("main", 2, None, "B"), "2"),
    (FigureNumber("supplementary", 3), "S3"),
    (FigureNumber("extended_data", 1), "Extended Data 1"),
    (FigureNumber("figure_supplement", 2, 1), "2—figure supplement 1"),
])
def test_figure_number_label(number, label):
    assert number.label == label


@pytest.mark.parametrize("pid,ref,expected", [
    ("rup", "Fig. 2B", "SourceDataF2"),
    ("rup", "Fig. S3A", "SourceDataFS3"),
    ("rup", "Extended Data Fig. 1", None),              # no template: ask
    ("rup", "", None),
    ("rup", "nonsense", None),
    ("elife", "Figure 4", "Figure 4–Source Data 1"),
    ("elife", "Figure 2—figure supplement 1",
     "Figure 2–Figure Supplement 1–Source Data 1"),
    ("elife", "Fig. S3", None),
    ("plos", "", "S1_raw_images"),                       # fixed: whatever the figure
    ("plos", "Fig. 2B", "S1_raw_images"),
    ("jcs", "nonsense", "Blot transparency"),
    ("cellmet", "Fig. 1", "Data S1 - Source Data"),
    ("nature", "Fig. 2B", None),
    ("jci", "Fig. 2B", None),
])
def test_final_name(pid, ref, expected):
    assert final_name(load_catalog().get(pid), ref) == expected


def test_needs_figure_number():
    cat = load_catalog()
    assert {p.id for p in cat.with_other() if needs_figure_number(p)} == {"rup", "elife", "embo"}


@pytest.mark.parametrize("pid,text", [
    ("rup", "SourceDataF# (main figure) or SourceDataFS# (supplementary figure)"),
    ("elife", ("Figure #–Source Data 1 (main figure) or "
               "Figure #–Figure Supplement #–Source Data 1 (figure supplement)")),
    ("jcs", "Blot transparency (title of the supplementary figure)"),
    ("plos", "S1_raw_images"),
    ("cellmet", "Data S1 - Source Data"),
    ("nature", "None set by the journal"),
    ("jci", "None set by the journal"),
])
def test_describe_final_name(pid, text):
    assert describe_final_name(load_catalog().get(pid)) == text


def test_no_qt():
    import ast
    with open(jsd.__file__, encoding="utf-8") as f:
        tree = ast.parse(f.read())
    modules = {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    modules |= {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    assert not any(m.startswith("PySide6") for m in modules)
