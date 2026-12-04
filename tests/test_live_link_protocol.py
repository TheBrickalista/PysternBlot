# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only

"""
pysternblot/live_link.py, without Qt: framing (newline-separated UTF-8
JSON, 64 KiB per line), request validation, replies and events, the
--canvas option, and render_key (every render input, nothing else).
"""

from __future__ import annotations

import json
import subprocess
import sys

import pytest
from _canvas_fixtures import custom_canvas, nature_canvas, rich_project

from pysternblot import live_link as ll
from pysternblot.models import AssetEntry, MarkerSet

# -- framing -------------------------------------------------------------------

def test_encode_is_one_compact_utf8_line():
    data = ll.encode({"v": 1, "detail": "µm × 2"})
    assert data == '{"v":1,"detail":"µm × 2"}\n'.encode()
    assert data.count(b"\n") == 1


def test_line_buffer_splits_and_keeps_partial_lines():
    buf = ll.LineBuffer()
    assert buf.feed(b'{"a":1}\n{"b"') == [b'{"a":1}']
    assert buf.feed(b':2}\r\n\n  \n') == [b'{"b":2}']
    assert buf.feed(b"") == []


def test_line_buffer_limit():
    buf = ll.LineBuffer(limit=10)
    assert buf.feed(b"x" * 10 + b"\n") == [b"x" * 10]
    with pytest.raises(ll.LineTooLong):
        buf.feed(b"x" * 11)                      # pending, no newline yet
    with pytest.raises(ll.LineTooLong):
        ll.LineBuffer(limit=10).feed(b"x" * 11 + b"\nok\n")
    assert ll.MAX_LINE_BYTES == 65536


# -- requests -------------------------------------------------------------------

@pytest.mark.parametrize("cmd", ["ping", "status", "keep"])
def test_valid_requests(cmd):
    request, problem = ll.parse_request(json.dumps({"v": 1, "id": 3, "cmd": cmd, "x": 0}).encode())
    assert problem is None and request["cmd"] == cmd and request["id"] == 3


@pytest.mark.parametrize("line, rid, detail", [
    (b'{"v":1,"id":1,"cmd":"quit"}', 1, "unknown command 'quit'"),
    (b'{"v":1,"id":1}', 1, "unknown command None"),
    (b'{"v":"1","id":2,"cmd":"ping"}', 2, "unsupported protocol version '1' (supported: 1)"),
    (b'{"id":2,"cmd":"ping"}', 2, "unsupported protocol version None (supported: 1)"),
    (b'{"v":true,"id":2,"cmd":"ping"}', 2, "unsupported protocol version True (supported: 1)"),
    (b'{"v":1,"id":1.5,"cmd":"ping"}', None, "id must be an integer"),
    (b'{"v":1,"cmd":"ping"}', None, "id must be an integer"),
    (b'"ping"', None, "not a JSON object"),
    (b"{", None, "not a JSON object in UTF-8"),
])
def test_invalid_requests(line, rid, detail):
    request, problem = ll.parse_request(line)
    assert request is None
    assert problem == {"v": 1, "id": rid, "ok": False, "reason": "error", "detail": detail}


def test_messages():
    assert ll.reply(4, a=1) == {"v": 1, "id": 4, "ok": True, "a": 1}
    assert ll.error_reply(4, "busy", "d") == {"v": 1, "id": 4, "ok": False,
                                             "reason": "busy", "detail": "d"}
    assert ll.event("closing") == {"v": 1, "event": "closing"}
    assert ll.KEEP_REASONS == ("read_only", "refused", "busy", "cancelled", "error")


@pytest.mark.parametrize("name, ok", [
    ("pyb-1a2b.c_D", True), ("x" * 64, True), ("x" * 65, False), ("", False),
    ("a/b", False), ("a b", False), ("é", False),
])
def test_link_name(name, ok):
    assert bool(ll.LINK_NAME_RE.match(name)) is ok


# -- --canvas -------------------------------------------------------------------

def _req(**kw):
    base = {"preset": "Nature double column", "page_width_mm": 183, "page_height_mm": 170,
            "panel_width_mm": 89, "panel_height_mm": None}
    return json.dumps({**base, **kw})


def test_canvas_with_a_preset():
    request, problem = ll.parse_canvas_option(_req())
    assert problem is None
    canvas, problem = ll.resolve_canvas(request)
    assert problem is None
    assert canvas == nature_canvas(panel_width_mm=89)      # the catalog's rules as snapshot


def test_custom_canvas():
    request, _ = ll.parse_canvas_option(_req(preset=None, page_width_mm=200, page_height_mm=150,
                                             panel_width_mm=85, panel_height_mm=60))
    canvas, problem = ll.resolve_canvas(request)
    assert problem is None and canvas == custom_canvas(200, 150, 85, 60)


@pytest.mark.parametrize("text, why", [
    ("{", "not valid JSON"),
    ("[]", "must be a JSON object"),
    (json.dumps({"preset": None}), "missing page_width_mm"),
    (_req(extra=1), "unknown keys: extra"),
    (_req(preset=""), "preset must be a preset name or null"),
    (_req(page_width_mm="183"), "page_width_mm must be a number"),
    (_req(panel_width_mm=True), "panel_width_mm must be a number"),
    (_req(panel_height_mm="fit"), "panel_height_mm must be a number or null"),
    (_req(page_width_mm=float("nan")), "page_width_mm must be a number"),
])
def test_canvas_option_shape(text, why):
    request, problem = ll.parse_canvas_option(text)
    assert request is None and why in problem


@pytest.mark.parametrize("kw, why", [
    ({"preset": "No such journal"}, "is not in this version's catalog"),
    ({"page_width_mm": 180}, "does not match preset"),
    ({"page_height_mm": 247}, "does not match preset"),
    ({"preset": None, "panel_width_mm": 5}, "out of range"),
])
def test_canvas_not_applied(kw, why):
    request, problem = ll.parse_canvas_option(_req(**kw))
    assert problem is None
    canvas, problem = ll.resolve_canvas(request)
    assert canvas is None and why in problem


def test_canvas_matches_compares_preset_name_page_and_panel():
    requested = nature_canvas(panel_width_mm=89)
    assert not ll.canvas_matches(None, requested)
    assert ll.canvas_matches(nature_canvas(panel_width_mm=89, dpi=450), requested)  # rules ignored
    assert not ll.canvas_matches(nature_canvas(panel_width_mm=120), requested)
    assert not ll.canvas_matches(nature_canvas(panel_width_mm=89, panel_height_mm=50), requested)
    assert not ll.canvas_matches(nature_canvas("Nature single column", panel_width_mm=89),
                                 requested)
    assert not ll.canvas_matches(custom_canvas(183, 170, 89), requested)


# -- render_key -------------------------------------------------------------------

@pytest.fixture
def keyed(tmp_path):
    root = tmp_path / "ws"
    project = rich_project(root)
    blot = project.panel.blots[0]
    cache = root / "assets" / blot.asset_sha256 / f"preview_crop_{blot.id}.tif"
    cache.write_bytes(b"crop v1")
    return project, root, cache


def test_render_key_follows_every_render_input(keyed):
    project, root, cache = keyed
    key = ll.render_key(project, root)
    assert ll.render_key(project, root) == key
    blot_sha = project.panel.blots[0].asset_sha256

    changes = [
        lambda: setattr(project.panel.style, "border_enabled", not project.panel.style.border_enabled),
        lambda: setattr(project.panel.legend.upper_rows[0], "font_size_pt", 13.0),
        lambda: setattr(project.panel.blots[0].protein_label, "text", "Tubulin"),
        lambda: setattr(project.panel.blots[0].crop, "x", project.panel.blots[0].crop.x + 1),
        lambda: setattr(project.panel, "canvas", nature_canvas(panel_width_mm=89)),
        lambda: project.marker_sets.append(MarkerSet(id="ms", name="Ladder", bands=[])),
        lambda: project.assets.update({blot_sha: AssetEntry(sha256=blot_sha,
                                                            stored_original_path="original.tif")}),
        lambda: setattr(project.assets[blot_sha], "acquisition_metadata", {"pixel_size_um": 50}),
        lambda: cache.write_bytes(b"crop v2"),          # the crop cache's contents
        lambda: cache.unlink(),                         # cache gone: the original is drawn
    ]
    seen = {key}
    for change in changes:
        change()
        key = ll.render_key(project, root)
        assert key not in seen
        seen.add(key)


def test_render_key_ignores_the_log_and_metadata(keyed):
    from pysternblot.models import OperationLogEntry

    project, root, cache = keyed
    key = ll.render_key(project, root)
    project.operation_log.append(OperationLogEntry(timestamp_utc="2026-01-01T00:00:00+00:00",
                                                   operation="export_generated"))
    project.project.modified_utc = "2026-12-04T00:00:00+00:00"
    cache.write_bytes(cache.read_bytes())               # rewritten, same contents
    assert ll.render_key(project, root) == key


def test_no_qt():
    code = ("import sys, pysternblot.live_link, pysternblot.main; "
            "print([m for m in sys.modules if m.startswith('PySide6')])")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]"
