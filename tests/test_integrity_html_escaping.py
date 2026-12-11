# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only

"""
The HTML integrity report must never turn a report value into markup.

Values reach the report from an imported .pbarchive (labels, names, ids,
the operation log) and from a crafted source file's tags (acquisition
metadata). Every one is escaped (integrity._esc), the report forbids all
script and external loads (Content-Security-Policy), and the acquisition
cell never raises on a malformed value: it shows it as text.

The HTML is checked by parsing it (html.parser): no <script>, no on*
attribute, no element type the report template does not itself use, and
every rendered payload present as text.
"""

from __future__ import annotations

import io
import json
import sys
from html.parser import HTMLParser
from pathlib import Path

import numpy as np
import pytest
import tifffile

sys.path.insert(0, str(Path(__file__).parent))

from test_source_export import _minimal_ladder, _minimal_project, _write_asset

from pysternblot.integrity import (
    REPORT_CSP,
    build_detailed_integrity_report,
    build_integrity_report,
    write_integrity_html,
)
from pysternblot.logchain import append_log_entry
from pysternblot.models import (
    AssetEntry,
    Blot,
    BlotChannel,
    Crop,
    CropTemplate,
    LegendRow,
    MarkerBand,
    MarkerSet,
    OperationLogEntry,
    ProteinLabel,
)
from pysternblot.storage import Workspace

PAYLOAD = "<img src=x onerror=alert(1)><script>alert(1)</script>\"'&"

# Element types the report template itself writes.
TEMPLATE_TAGS = {
    "html", "head", "meta", "title", "style", "body", "h1", "h2", "div", "p",
    "strong", "table", "thead", "tbody", "tr", "th", "td", "code", "b", "br", "pre",
}


def P(tag: str) -> str:
    """The payload, tagged so each field's copy can be found."""
    return f"{PAYLOAD}#{tag}"


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------

class _Collector(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tags: list[str] = []
        self.attrs: list[tuple[str, str | None]] = []
        self.text: list[str] = []
        self.metas: list[dict] = []

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        self.attrs.extend(attrs)
        if tag == "meta":
            self.metas.append(dict(attrs))

    handle_startendtag = handle_starttag

    def handle_data(self, data):
        self.text.append(data)


def _parse(html: str) -> _Collector:
    c = _Collector()
    c.feed(html)
    c.close()
    return c


def _assert_inert(html: str) -> _Collector:
    c = _parse(html)
    assert "script" not in c.tags
    assert [name for name, _ in c.attrs if name.lower().startswith("on")] == []
    assert set(c.tags) <= TEMPLATE_TAGS, set(c.tags) - TEMPLATE_TAGS
    # Belt and braces on the raw text: no live tag from a payload.
    assert "<script" not in html.lower() and "<img" not in html.lower()
    csp = [m for m in c.metas if m.get("http-equiv") == "Content-Security-Policy"]
    assert len(csp) == 1 and csp[0]["content"] == REPORT_CSP
    return c


# ---------------------------------------------------------------------------
# A project with a payload in every user-, archive- and file-controlled field
# ---------------------------------------------------------------------------

def _tiff(value: int) -> bytes:
    buf = io.BytesIO()
    tifffile.imwrite(buf, np.full((60, 80), value, dtype=np.uint16))
    return buf.getvalue()


def _acq(tag: str, *, iq800_um: float | None = None) -> dict:
    meta = {
        "channel": P(f"{tag}.channel"),
        "model": P(f"{tag}.model"),
        "instrument_serial": P(f"{tag}.instrument_serial"),
        "serial_number": P(f"{tag}.serial_number"),
        "imaging_mode": P(f"{tag}.imaging_mode"),
        "exposure_s": P(f"{tag}.exposure_s"),
        "binning": P(f"{tag}.binning"),
        "image_area_mm": [P(f"{tag}.area0"), P(f"{tag}.area1")],
        "software": P(f"{tag}.software"),
        "datetime": P(f"{tag}.datetime"),
        "scale_type": P(f"{tag}.scale_type"),
        "scan_mode": P(f"{tag}.scan_mode"),
        "scan_speed": P(f"{tag}.scan_speed"),
        "laser_name": P(f"{tag}.laser_name"),
        "pmt_voltage": P(f"{tag}.pmt_voltage"),
        "laser_power_mode": P(f"{tag}.laser_power_mode"),
        "corrections": {P(f"{tag}.corr_key"): P(f"{tag}.corr_val")},
        "signal_process": {P(f"{tag}.sig_key"): P(f"{tag}.sig_val")},
    }
    if iq800_um is not None:
        # Trusted ImageQuant 800 pixel size: drives physical scaling, so the
        # mixed-scale warning (which names blot ids) is rendered.
        meta.update(pixel_size_source="iq800_xresolution", pixel_size_trusted=True,
                    pixel_size_um=iq800_um)
    else:
        meta["pixel_size_um"] = P(f"{tag}.pixel_size_um")
    return meta


ECL_ID = P("blot_id.ecl")
NIR_ID = P("blot_id.nir")


def _payload_project(ws: Workspace):
    s_ecl = _write_asset(ws.root, _tiff(1000), ".tif")
    s_ch0 = _write_asset(ws.root, _tiff(2000), ".tif")
    s_ch1 = _write_asset(ws.root, _tiff(3000), ".tif")
    assets = {
        s_ecl: AssetEntry(sha256=s_ecl, stored_original_path="x",
                          original_source_path=P("original_source_path.ecl"),
                          acquisition_metadata=_acq("ecl", iq800_um=50.0)),
        s_ch0: AssetEntry(sha256=s_ch0, stored_original_path="x",
                          original_source_path=P("original_source_path.ch0"),
                          acquisition_metadata=_acq("ch0")),
        s_ch1: AssetEntry(sha256=s_ch1, stored_original_path="x",
                          acquisition_metadata=_acq("ch1")),
    }
    ladder = _minimal_ladder()
    ladder.marker_set_id = "ms_payload"
    ecl = Blot(
        id=ECL_ID, asset_sha256=s_ecl, crop=Crop(x=0, y=0, w=40, h=30), ladder=ladder,
        protein_label=ProteinLabel(text=P("protein.ecl")),
        antibody_name=P("antibody.ecl"), display_name=P("display_name.ecl"),
    )
    nir = Blot(
        id=NIR_ID, asset_sha256=s_ch0, crop=Crop(x=0, y=0, w=40, h=30), ladder=_minimal_ladder(),
        protein_label=ProteinLabel(text=P("protein.nir")),
        antibody_name=P("antibody.nir"), display_name=P("display_name.nir"),
        modality="nir_fluorescence",
        channels=[
            BlotChannel(channel_index=0, asset_sha256=s_ch0,
                        channel_label=P("channel_label.ch0"),
                        fluorophore=P("fluorophore.ch0"), filter_name=P("filter.ch0"),
                        antibody_name=P("antibody.ch0"),
                        protein_label=ProteinLabel(text=P("protein.ch0"))),
            # No label, no wavelength: the sub-row title shows the filter name.
            BlotChannel(channel_index=1, asset_sha256=s_ch1,
                        filter_name=P("filter.ch1"), fluorophore=P("fluorophore.ch1"),
                        antibody_name=P("antibody.ch1"),
                        protein_label=ProteinLabel(text=P("protein.ch1"))),
        ],
    )
    project = _minimal_project([ecl, nir], assets=assets)
    project.project.name = P("project.name")
    project.project.id = P("project.id")
    project.panel.crop_template = CropTemplate(w=40.0, h=30.0)
    project.panel.reference_pixel_size_um = 50.0
    project.marker_sets = [MarkerSet(id="ms_payload", name=P("marker_set.name"),
                                     bands=[MarkerBand(kda=50, label=P("marker_band.label"))])]
    project.panel.legend.upper_rows = [LegendRow(left=P("legend.left"), cells=[P("legend.cell")],
                                                 right=P("legend.right"))]
    project.panel.lane_layout.header_block.left_title = P("lane.left_title")
    project.panel.lane_layout.header_block.groups[0].label = P("lane.group")
    project.panel.lane_layout.header_block.condition_rows[0].values = [P("lane.condition")] * 2

    append_log_entry(project, OperationLogEntry(
        timestamp_utc=P("log.timestamp"), operation=P("log.operation"),
        target_type=P("log.target_type"), target_id=P("log.target_id"),
        field=P("log.field"), old_value=P("log.old"), new_value={"text": P("log.new")},
        note=P("log.note"),
    ))
    append_log_entry(project, OperationLogEntry(
        timestamp_utc="2026-01-01T00:00:00+00:00", operation="export_generated",
        target_type="export", target_id=P("export.target"), field="final_png",
        new_value={"path": P("export.path"), "format": "png", "sha256": "0" * 64, "size_bytes": 1},
    ))
    return project


# Payload tags that the HTML report renders (the others are JSON-only).
RENDERED = [
    "project.name", "project.id", "blot_id.ecl", "blot_id.nir",
    "protein.ecl", "protein.nir", "protein.ch0", "protein.ch1",
    "antibody.ch0", "antibody.ch1", "channel_label.ch0", "filter.ch1",
    "export.path", "export.target",
] + [f"{src}.{k}" for src in ("ecl", "ch0", "ch1") for k in (
    "channel", "model", "instrument_serial", "serial_number", "imaging_mode",
    "exposure_s", "binning", "area0", "area1", "software", "datetime",
    "scale_type", "scan_mode", "scan_speed", "laser_name", "pmt_voltage",
    "laser_power_mode", "corr_key", "corr_val", "sig_key", "sig_val",
)] + ["ch0.pixel_size_um", "ch1.pixel_size_um"]

LOG_RENDERED = ["log.timestamp", "log.operation", "log.target_type", "log.target_id",
                "log.field", "log.note"]

JSON_ONLY = ["display_name.ecl", "display_name.nir", "antibody.ecl", "antibody.nir",
             "fluorophore.ch0", "fluorophore.ch1", "filter.ch0", "marker_set.name",
             "legend.left", "legend.cell", "legend.right", "lane.left_title",
             "lane.group", "lane.condition", "original_source_path.ecl",
             "original_source_path.ch0"]


@pytest.mark.parametrize("detailed", [False, True], ids=["report", "detailed"])
def test_every_payload_is_inert_text(tmp_path, detailed):
    ws = Workspace(root=tmp_path / "ws")
    ws.ensure()
    project = _payload_project(ws)
    build = build_detailed_integrity_report if detailed else build_integrity_report
    report = build(project, ws)
    html = write_integrity_html(report, tmp_path / "r.html").read_text(encoding="utf-8")

    c = _assert_inert(html)
    text = "".join(c.text)
    expected = RENDERED + (LOG_RENDERED if detailed else [])
    missing = [t for t in expected if P(t) not in text]
    assert missing == [], missing
    if detailed:
        # Old/new values are shown as JSON, as text.
        assert json.dumps(P("log.old"), ensure_ascii=False) in text
        assert json.dumps({"text": P("log.new")}, ensure_ascii=False) in text

    # Blot ids reach the warning paragraphs (mixed physical scale) and the
    # channel sub-row titles.
    assert f"⚠ Mixed physical scale: {NIR_ID} has no known pixel size" in text
    assert f"↳ {NIR_ID} ch0 · {P('channel_label.ch0')}" in text
    assert f"↳ {NIR_ID} ch1 · {P('filter.ch1')}" in text

    # The JSON-only fields really are in the report data (or, for legend,
    # lane and marker-set texts, in the project the report describes), and
    # never in the HTML.
    strings = set(_strings(report)) | set(_strings(project.model_dump()))
    for t in JSON_ONLY:
        assert P(t) in strings, t
        assert P(t) not in text, t


def _strings(obj):
    """Every string (keys included) in a nested dict/list structure."""
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield from _strings(k)
            yield from _strings(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            yield from _strings(v)


# ---------------------------------------------------------------------------
# Malformed acquisition metadata: never raises, shown as escaped text
# ---------------------------------------------------------------------------

def _project_with_acq(ws: Workspace, acq: dict | None):
    sha = _write_asset(ws.root, _tiff(1000), ".tif")
    blot = Blot(id="blot_01", asset_sha256=sha, crop=Crop(x=0, y=0, w=40, h=30),
                ladder=_minimal_ladder(), protein_label=ProteinLabel(text="Actin"))
    project = _minimal_project(
        [blot], assets={sha: AssetEntry(sha256=sha, stored_original_path="x", acquisition_metadata=acq)})
    project.panel.crop_template = CropTemplate(w=40.0, h=30.0)
    return project


@pytest.mark.parametrize("acq, shown, absent", [
    ({"exposure_s": "x"}, ["Exposure: x s"], []),
    ({"pixel_size_um": "x"}, ["Pixel size: x µm"], []),
    ({"image_area_mm": 5}, ["Image area: 5 mm"], []),
    ({"corrections": "x"}, ["Corrections: x"], []),
    ({"exposure_s": None, "pixel_size_um": None, "corrections": None, "model": None},
     [], ["Exposure:", "Pixel size: None", "Corrections:", "Instrument:"]),
    (None, [], ["Exposure:"]),
    ({"corrections": {"flat": {"<i>nested</i>": [1, "<u>2</u>"]}},
      "model": {"<b>maker</b>": "<s>x</s>"},
      "image_area_mm": [{"w": "<em>80</em>"}, 60]},
     ["Corrections: flat={'<i>nested</i>': [1, '<u>2</u>']}",
      "Instrument: {'<b>maker</b>': '<s>x</s>'}",
      "Image area: {'w': '<em>80</em>'} × 60 mm"], []),
    ({"exposure_s": "<script>alert(1)</script>", "image_area_mm": [80.0],
      "pixel_size_um": [1, 2], "signal_process": ["<b>x</b>"]},
     ["Exposure: <script>alert(1)</script> s", "Image area: [80.0] mm",
      "Pixel size: [1, 2] µm", "Signal: ['<b>x</b>']"], []),
], ids=["exposure_str", "pixel_size_str", "area_scalar", "corrections_str",
        "none_values", "no_metadata", "nested_dicts", "mixed"])
def test_malformed_acquisition_metadata(tmp_path, acq, shown, absent):
    ws = Workspace(root=tmp_path / "ws")
    ws.ensure()
    project = _project_with_acq(ws, acq)
    for build in (build_integrity_report, build_detailed_integrity_report):
        report = build(project, ws)
        html = write_integrity_html(report, tmp_path / "r.html").read_text(encoding="utf-8")
        text = "".join(_assert_inert(html).text)
        for s in shown:
            assert s in text, s
        for s in absent:
            assert s not in text, s


def test_well_typed_acquisition_metadata_renders_as_before(tmp_path):
    ws = Workspace(root=tmp_path / "ws")
    ws.ensure()
    project = _project_with_acq(ws, {
        "channel": 800, "exposure_s": 1.5, "pixel_size_um": 50, "image_area_mm": [80.0, 60.0],
        "corrections": {"flat": "on", "dark": 1}, "signal_process": {"bg": "off"}, "pmt_voltage": 500,
    })
    html = write_integrity_html(build_integrity_report(project, ws), tmp_path / "r.html").read_text(
        encoding="utf-8")
    assert ('<td style="font-size:11px;"><b>Channel: 800</b><br>Exposure: 1.5 s<br>'
            "Image area: 80.0 × 60.0 mm<br>Pixel size: 50.0 µm<br>PMT: 500 V<br>"
            "Corrections: flat=on, dark=1<br>Signal: bg=off</td>") in html
