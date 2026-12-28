# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only

"""Lab-book attachments (1.6.0): what may be attached, the logged
operations, isolation from the canvas (an attachment is never a blot
source; JPEG never reaches the canvas), project format 3, the report
fields, and the Attachments page of the Lab book tab."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image
from pydantic import ValidationError
from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
from PySide6.QtGui import QDropEvent
from PySide6.QtWidgets import QAbstractItemView, QApplication
from test_lab_book import T0, T1, T2, _blot, make_project
from test_lab_book_tab import Host

from pysternblot import attachments, labbook, migrations
from pysternblot.live_link import render_key
from pysternblot.migrations import ProjectFormatTooNewError
from pysternblot.models import (
    AssetEntry,
    AttachmentAsBlotError,
    AttachmentRef,
    Blot,
    Project,
    check_attachment_isolation,
)
from pysternblot.storage import Workspace, project_json_text, sha256_file
from pysternblot.ui import lab_book_attachments as page_module
from pysternblot.ui.lab_book_attachments import AttachmentDialog, ImageViewer
from pysternblot.ui.lab_book_gels import NOT_SAVED, SAVED, UNCHANGED
from pysternblot.ui.lab_book_tab import LabBookTab
from pysternblot.ui.project_io_mixin import JPEG_BLOT_REFUSAL


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


# ---------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------

def _jpeg(path: Path, gps: bool = False) -> Path:
    exif = Image.Exif()
    if gps:
        exif[0x8825] = {1: "N", 2: (48.0, 51.0, 24.0), 3: "E", 4: (2.0, 21.0, 3.0)}
    Image.new("RGB", (40, 30), (200, 10, 10)).save(str(path), format="JPEG", exif=exif)
    return path


def _jpeg_tiff(path: Path) -> Path:
    arr = np.zeros((32, 32, 3), dtype=np.uint8)
    arr[8:24, 8:24] = 180
    Image.fromarray(arr).save(str(path), compression="jpeg")
    return path


def _png(path: Path) -> Path:
    Image.new("RGB", (20, 10), (0, 120, 0)).save(str(path), format="PNG")
    return path


def _pdf(path: Path) -> Path:
    path.write_bytes(b"%PDF-1.4\n% a protocol\n%%EOF\n")
    return path


def _ws(tmp_path) -> Workspace:
    ws = Workspace(root=tmp_path / "ws")
    ws.ensure()
    return ws


def _attach(project, ws, path, *, kind="photo", links=None, when=T0) -> AttachmentRef:
    """Store a file and attach it (what the Attachments page does)."""
    c = attachments.inspect(path)
    sha, _ = ws.import_asset(str(path))
    return labbook.add_attachment(project, sha256=sha, name=c.name, media_type=c.media_type,
                                  kind=kind, links=links, lossy_jpeg=c.lossy_jpeg,
                                  timestamp_utc=when)


# ---------------------------------------------------------------------------
# What may be attached
# ---------------------------------------------------------------------------

def test_jpeg_and_jpeg_tiff_accepted_as_attachments(tmp_path):
    jpg = attachments.inspect(_jpeg(tmp_path / "gel photo.jpg"))
    assert (jpg.media_type, jpg.lossy_jpeg, jpg.gps) == ("image/jpeg", "JPEG file", False)
    tif = attachments.inspect(_jpeg_tiff(tmp_path / "ponceau.tif"))
    assert tif.media_type == "image/tiff"
    assert tif.lossy_jpeg.startswith("TIFF with JPEG compression")
    assert attachments.inspect(_png(tmp_path / "a.png")).media_type == "image/png"
    assert attachments.inspect(_pdf(tmp_path / "protocol.pdf")).media_type == "application/pdf"


def test_the_type_comes_from_the_bytes_not_the_extension(tmp_path):
    p = _jpeg(tmp_path / "photo.png")
    assert attachments.inspect(p).media_type == "image/jpeg"


def test_jpeg_refused_as_blot_source_wording():
    assert JPEG_BLOT_REFUSAL == ("JPEG is not accepted as a blot source; add it to the "
                                 "Lab book as an attachment.")


def test_heic_refused_with_the_remedy(tmp_path):
    p = tmp_path / "IMG_0001.HEIC"
    p.write_bytes(b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00mif1heic" + b"\x00" * 64)
    with pytest.raises(attachments.AttachmentRefused) as e:
        attachments.inspect(p)
    assert str(e.value) == "HEIC is not supported; export the photo as JPEG or PNG."


def test_other_files_refused(tmp_path):
    p = tmp_path / "notes.txt"
    p.write_text("hello")
    with pytest.raises(attachments.AttachmentRefused, match="Only JPEG, PNG, TIFF and PDF"):
        attachments.inspect(p)


def test_size_warning_and_limit(tmp_path, monkeypatch):
    p = _png(tmp_path / "big.png")
    size = p.stat().st_size
    monkeypatch.setattr(attachments, "WARN_BYTES", size - 1)
    assert attachments.inspect(p).large
    monkeypatch.setattr(attachments, "MAX_BYTES", size - 1)
    with pytest.raises(attachments.AttachmentRefused, match="limited to"):
        attachments.inspect(p)


def test_gps_detected_and_kept_byte_exact(tmp_path):
    ws = _ws(tmp_path)
    p = _jpeg(tmp_path / "bench.jpg", gps=True)
    assert attachments.inspect(p).gps
    assert not attachments.inspect(_jpeg(tmp_path / "plain.jpg")).gps
    project = make_project([_blot("b1")])
    ref = _attach(project, ws, p)
    stored = labbook.attachment_file(ws, ref.sha256)
    assert stored.read_bytes() == p.read_bytes()            # EXIF GPS not stripped
    assert attachments.has_gps(stored)


def test_add_dialog_warns_about_gps_and_large_files(qapp, tmp_path, monkeypatch):
    project = make_project([_blot("b1")])
    gps = attachments.inspect(_jpeg(tmp_path / "bench.jpg", gps=True))
    plain = attachments.inspect(_jpeg(tmp_path / "plain.jpg"))
    dlg = AttachmentDialog(project, candidates=[gps, plain])
    assert dlg.warnings == [f"bench.jpg: {attachments.GPS_WARNING}"]
    assert "travels with archives and lab book file exports" in attachments.GPS_WARNING
    monkeypatch.setattr(attachments, "WARN_BYTES", 1)
    dlg = AttachmentDialog(project, candidates=[plain])
    assert len(dlg.warnings) == 1 and dlg.warnings[0].startswith("plain.jpg: Large file")


# ---------------------------------------------------------------------------
# Logged operations
# ---------------------------------------------------------------------------

def test_add_change_unlink_logged_with_values_never_bytes(tmp_path):
    ws = _ws(tmp_path)
    project = make_project([_blot("b1"), _blot("n1", nir=True)])
    p = _jpeg(tmp_path / "gel.jpg")
    ref = _attach(project, ws, p, kind="photo", links=[{"kind": "blot", "blot_id": "b1"}])
    added = project.operation_log[-1]
    assert added.operation == "lab_book_attachment_added"
    assert (added.target_type, added.target_id, added.asset_sha256, added.field) == \
        ("lab_book", ref.sha256, ref.sha256, "lab_book.attachments")
    assert added.old_value is None
    assert added.new_value == {
        "sha256": ref.sha256, "name": "gel.jpg", "media_type": "image/jpeg", "kind": "photo",
        "added_utc": T0, "links": [{"kind": "blot", "blot_id": "b1", "channel_index": None,
                                    "gel_id": None}],
        "lossy_jpeg": "JPEG file"}
    assert p.read_bytes()[:64].hex() not in json.dumps(added.new_value)

    assert labbook.change_attachment(project, ref.sha256, kind="ponceau",
                                     links=[{"kind": "channel", "blot_id": "n1",
                                             "channel_index": 1}], timestamp_utc=T1)
    changed = project.operation_log[-1]
    assert changed.operation == "lab_book_attachment_changed"
    assert (changed.old_value["kind"], changed.new_value["kind"]) == ("photo", "ponceau")
    assert not labbook.change_attachment(project, ref.sha256, kind="ponceau", timestamp_utc=T1)

    labbook.unlink_attachment(project, ref.sha256, timestamp_utc=T2)
    unlinked = project.operation_log[-1]
    assert unlinked.operation == "lab_book_attachment_unlinked"
    assert unlinked.old_value["kind"] == "ponceau" and unlinked.new_value is None
    assert project.lab_book.attachments == []
    assert labbook.attachment_file(ws, ref.sha256).read_bytes() == p.read_bytes()  # kept


def test_duplicate_refused_but_an_unlinked_file_can_be_added_again(tmp_path):
    ws = _ws(tmp_path)
    project = make_project([_blot("b1")])
    p = _png(tmp_path / "a.png")
    ref = _attach(project, ws, p)
    with pytest.raises(ValueError, match="already attached"):
        _attach(project, ws, p, when=T1)
    labbook.unlink_attachment(project, ref.sha256, timestamp_utc=T1)
    again = _attach(project, ws, p, when=T2)
    assert again.sha256 == ref.sha256 and again.added_utc == T2


def test_attachment_operations_leave_the_figure_alone(tmp_path):
    ws = _ws(tmp_path)
    project = make_project([_blot("b1")])
    key, assets = render_key(project, ws.root), dict(project.assets)
    ref = _attach(project, ws, _jpeg(tmp_path / "gel.jpg"))
    labbook.change_attachment(project, ref.sha256, kind="other", timestamp_utc=T1)
    assert render_key(project, ws.root) == key
    labbook.unlink_attachment(project, ref.sha256, timestamp_utc=T2)
    assert render_key(project, ws.root) == key
    assert project.assets == assets                         # never in project.assets


def test_attachments_for_blot_channel_and_gel(tmp_path):
    ws = _ws(tmp_path)
    project = make_project([_blot("b1"), _blot("n1", nir=True)])
    gel = labbook.add_gel(project, timestamp_utc=T0, n_lanes=2)
    labbook.set_gel_link(project, "b1", None, gel.id, timestamp_utc=T0)
    on_blot = _attach(project, ws, _png(tmp_path / "1.png"),
                      links=[{"kind": "blot", "blot_id": "n1"}])
    on_ch = _attach(project, ws, _pdf(tmp_path / "2.pdf"),
                    links=[{"kind": "channel", "blot_id": "n1", "channel_index": 1}])
    on_gel = _attach(project, ws, _jpeg(tmp_path / "3.jpg"),
                     links=[{"kind": "gel", "gel_id": gel.id}])
    names = lambda refs: [r.name for r in refs]
    assert names(labbook.attachments_for(project, "n1", 0)) == [on_blot.name]
    assert names(labbook.attachments_for(project, "n1", 1)) == [on_blot.name, on_ch.name]
    assert names(labbook.attachments_for(project, "b1", None)) == [on_gel.name]


# ---------------------------------------------------------------------------
# Never a blot
# ---------------------------------------------------------------------------

def _hand_edited(ws, tmp_path, path: Path, *, registered: bool) -> dict:
    """A project whose blot uses an attachment's file, written by hand."""
    project = make_project([_blot("b1")])
    ref = _attach(project, ws, path)
    data = json.loads(project_json_text(project))
    data["panel"]["blots"][0]["asset_sha256"] = ref.sha256
    if registered:
        stored = labbook.attachment_file(ws, ref.sha256)
        data["assets"][ref.sha256] = AssetEntry(
            sha256=ref.sha256, stored_original_path=str(stored)).model_dump(mode="json")
    return data


def test_an_attachment_cannot_become_a_blot(tmp_path):
    ws = _ws(tmp_path)
    project = make_project([_blot("b1")])
    ref = _attach(project, ws, _png(tmp_path / "a.png"))
    with pytest.raises(ValidationError):
        Blot.model_validate(ref.model_dump())            # not a blot's shape
    project.panel.blots[0].asset_sha256 = ref.sha256
    with pytest.raises(AttachmentAsBlotError, match="never a blot source"):
        check_attachment_isolation(project)
    with pytest.raises(AttachmentAsBlotError):
        project_json_text(project)                         # never saved like this
    project.panel.blots[0].asset_sha256 = "a" * 64
    project.panel.blots[0].channels = []
    project.panel.blots[0].overlay_asset_sha256 = ref.sha256
    with pytest.raises(AttachmentAsBlotError, match="overlay"):
        check_attachment_isolation(project)


@pytest.mark.parametrize("make", [_jpeg, _jpeg_tiff], ids=["jpeg", "jpeg_tiff"])
def test_hand_edited_jpeg_attachment_refused_even_if_registered(tmp_path, make):
    ws = _ws(tmp_path)
    data = _hand_edited(ws, tmp_path, make(tmp_path / ("x.jpg" if make is _jpeg else "x.tif")),
                        registered=True)
    with pytest.raises(ValidationError, match="JPEG is never a blot source"):
        Project.model_validate(data)
    path = ws.projects_dir / data["project"]["id"] / "project.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="JPEG is never a blot source"):
        ws.load_project(str(path))


def test_hand_edited_png_attachment_allowed_only_when_registered(tmp_path):
    ws = _ws(tmp_path)
    p = _png(tmp_path / "x.png")
    assert Project.model_validate(_hand_edited(ws, tmp_path, p, registered=True))
    with pytest.raises(ValidationError, match="never a blot source"):
        Project.model_validate(_hand_edited(_ws(tmp_path / "2"), tmp_path, p, registered=False))


def test_attach_new_blot_refuses_an_attachment(qapp, tmp_path):
    from PySide6.QtWidgets import QWidget

    from pysternblot.ui.project_io_mixin import _ProjectIOMixin

    class _Host(QWidget, _ProjectIOMixin):
        pass

    ws = _ws(tmp_path)
    project = make_project([_blot("b1")])
    ref = _attach(project, ws, _jpeg(tmp_path / "x.jpg"))
    project.assets[ref.sha256] = AssetEntry(sha256=ref.sha256, stored_original_path="x")
    host = _Host()
    host.current_project = project
    new = _blot("b2")
    new.asset_sha256 = ref.sha256
    with pytest.raises(AttachmentAsBlotError):
        host._attach_new_blot(new)
    assert [b.id for b in project.panel.blots] == ["b1"]
    assert project.panel.layout.order == ["b1"]


# ---------------------------------------------------------------------------
# Format 3
# ---------------------------------------------------------------------------

def test_format_3_only_with_attachments(tmp_path, monkeypatch):
    ws = _ws(tmp_path)
    project = make_project([_blot("b1")])
    labbook.ensure_lab_book(project, T0)
    path = ws.save_project(project)
    assert json.loads(path.read_text())["project"]["format_version"] == 1
    ref = _attach(project, ws, _jpeg(tmp_path / "x.jpg"))
    ws.save_project(project)
    assert json.loads(path.read_text())["project"]["format_version"] == 3
    assert migrations.migrate_project_dict(json.loads(path.read_text()))[1] == 3

    monkeypatch.setattr(migrations, "PROJECT_FORMAT_VERSION", 2)    # as PysternBlot 1.5
    with pytest.raises(ProjectFormatTooNewError):
        ws.load_project(str(path))
    monkeypatch.undo()

    labbook.unlink_attachment(project, ref.sha256, timestamp_utc=T1)
    ws.save_project(project)
    assert json.loads(path.read_text())["project"]["format_version"] == 1
    monkeypatch.setattr(migrations, "PROJECT_FORMAT_VERSION", 2)
    assert ws.load_project(str(path)).lab_book.attachments == []


def test_v2_to_v3_changes_nothing():
    data = {"project": {"format_version": 2}, "x": [1]}
    assert migrations.MIGRATIONS[2](data) == {"project": {"format_version": 2}, "x": [1]}


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------

def test_report_fields(tmp_path):
    ws = _ws(tmp_path)
    project = make_project([_blot("b1")])
    ref = _attach(project, ws, _jpeg(tmp_path / "x.jpg"),
                  links=[{"kind": "blot", "blot_id": "b1"}])
    (rec,) = labbook.lab_book_report(project)["attachments"]
    assert set(rec) == {"sha256", "name", "media_type", "kind", "added_utc", "lossy_jpeg",
                        "links", "present_in_workspace"}
    assert (rec["sha256"], rec["name"], rec["media_type"], rec["kind"]) == \
        (ref.sha256, "x.jpg", "image/jpeg", "photo")
    assert rec["present_in_workspace"] is None                 # not checked
    assert labbook.lab_book_report(project, ws)["attachments"][0]["present_in_workspace"] is True
    for f in labbook.attachment_file(ws, ref.sha256).parent.iterdir():
        f.unlink()
    assert labbook.lab_book_report(project, ws)["attachments"][0]["present_in_workspace"] is False


def test_integrity_html_lists_attachments(tmp_path):
    from pysternblot.integrity import build_integrity_report, write_integrity_html
    ws = _ws(tmp_path)
    project = make_project([])
    ref = _attach(project, ws, _pdf(tmp_path / "protocol.pdf"), kind="protocol")
    report = build_integrity_report(project, ws)
    assert report["lab_book"]["attachments"][0]["present_in_workspace"] is True
    html = write_integrity_html(report, tmp_path / "r.html").read_text(encoding="utf-8")
    assert "Attachments" in html and ref.sha256 in html and "protocol.pdf" in html


# ---------------------------------------------------------------------------
# The Attachments page
# ---------------------------------------------------------------------------

def _page(tmp_path, project=None, **host_kw):
    project = project or make_project([_blot("b1"), _blot("n1", nir=True)])
    host = Host(_ws(tmp_path), **host_kw)
    tab = LabBookTab()
    tab.bind(project, host)
    return tab.attachments_page, project, host


def test_page_adds_stores_and_saves(qapp, tmp_path):
    page, project, host = _page(tmp_path)
    p = _jpeg(tmp_path / "gel.jpg")
    c = attachments.inspect(p)
    assert page.add_candidates([c], "photo", [{"kind": "blot", "blot_id": "b1"}]) == SAVED
    assert host.saves == 1
    (ref,) = project.lab_book.attachments
    assert ref.sha256 == sha256_file(str(p))
    assert labbook.attachment_file(host.workspace, ref.sha256).read_bytes() == p.read_bytes()
    assert page.list.count() == 1 and "gel.jpg" in page.list.item(0).text()
    assert project.assets == {}


def test_page_refuses_duplicates_and_shows_why(qapp, tmp_path, monkeypatch):
    page, project, _host = _page(tmp_path)
    shown = []
    monkeypatch.setattr(page, "show_refusal", shown.append)
    c = attachments.inspect(_png(tmp_path / "a.png"))
    assert page.add_candidates([c], "other", []) == SAVED
    assert page.add_candidates([c], "other", []) == UNCHANGED
    assert len(project.lab_book.attachments) == 1 and "already attached" in shown[-1]
    assert page.unlink(project.lab_book.attachments[0].sha256) == SAVED
    assert page.add_candidates([c], "other", []) == SAVED


def test_page_refuses_heic_through_inspect(qapp, tmp_path, monkeypatch):
    page, _project, _ = _page(tmp_path)
    shown = []
    monkeypatch.setattr(page, "show_refusal", shown.append)
    p = tmp_path / "x.heic"
    p.write_bytes(b"\x00\x00\x00\x18ftypheic" + b"\x00" * 64)
    assert page.add_paths([str(p)]) == NOT_SAVED
    assert shown == ["Not attached:\nx.heic: " + attachments.HEIC_REFUSAL]


def test_failed_save_rolls_back(qapp, tmp_path):
    page, project, host = _page(tmp_path, saved=False)
    labbook.ensure_lab_book(project, T0)
    log_length = len(project.operation_log)
    c = attachments.inspect(_png(tmp_path / "a.png"))
    assert page.add_candidates([c], "photo", []) == NOT_SAVED
    assert project.lab_book.attachments == [] and len(project.operation_log) == log_length

    host.saved = True
    page.add_candidates([c], "photo", [])
    sha = project.lab_book.attachments[0].sha256
    host.saved = False
    log_length = len(project.operation_log)
    assert page.edit(sha, "ponceau", []) == NOT_SAVED
    assert page.unlink(sha) == NOT_SAVED
    assert project.lab_book.attachments[0].kind == "photo"
    assert len(project.operation_log) == log_length


def test_read_only_refused(qapp, tmp_path):
    page, project, _host = _page(tmp_path)
    c = attachments.inspect(_png(tmp_path / "a.png"))
    page.add_candidates([c], "photo", [])
    page.set_read_only(True)
    assert not page.add_btn.isEnabled()
    assert not page.edit_btn.isEnabled() and not page.unlink_btn.isEnabled()
    assert page.view_btn.isEnabled()                         # viewing is fine
    sha = project.lab_book.attachments[0].sha256
    n = len(project.operation_log)
    c2 = attachments.inspect(_png_other(tmp_path / "b.png"))
    assert page.add_candidates([c2], "photo", []) == NOT_SAVED
    assert page.edit(sha, "other", []) == NOT_SAVED
    assert page.unlink(sha) == NOT_SAVED
    assert len(project.operation_log) == n

    page2, project2, _ = _page(tmp_path / "2", may_edit=False)
    assert page2.add_candidates([c2], "photo", []) == NOT_SAVED
    assert project2.lab_book is None or project2.lab_book.attachments == []


def _png_other(path: Path) -> Path:
    Image.new("RGB", (21, 10), (0, 0, 120)).save(str(path), format="PNG")
    return path


def test_rows_never_start_a_drag(qapp, tmp_path):
    page, _project, _ = _page(tmp_path)
    page.add_candidates([attachments.inspect(_png(tmp_path / "a.png"))], "photo", [])
    assert not page.list.dragEnabled()
    assert page.list.dragDropMode() == QAbstractItemView.NoDragDrop
    for i in range(page.list.count()):
        assert not page.list.item(i).flags() & Qt.ItemIsDragEnabled


def test_missing_file_shown_and_not_viewable(qapp, tmp_path):
    page, project, host = _page(tmp_path)
    page.add_candidates([attachments.inspect(_png(tmp_path / "a.png"))], "photo", [])
    ref = project.lab_book.attachments[0]
    labbook.attachment_file(host.workspace, ref.sha256).unlink()
    page.reload()
    assert page.list.item(0).text().endswith("file missing from workspace")
    assert not page.view_btn.isEnabled() and not page.system_btn.isEnabled()


def test_viewer_zoom_only(qapp, tmp_path):
    viewer = ImageViewer(_jpeg(tmp_path / "x.jpg"), "x.jpg")
    before = viewer.zoom_factor()
    viewer.zoom_in_btn.click()
    assert viewer.zoom_factor() > before
    viewer.zoom_out_btn.click()
    assert viewer.zoom_factor() == pytest.approx(before)
    labels = {b.text() for b in viewer.findChildren(type(viewer.zoom_in_btn))}
    assert not {"Crop", "Levels", "Rotate"} & labels
    viewer16 = ImageViewer(_tiff16(tmp_path / "16.tif"), "16.tif")
    assert viewer16.zoom_factor() > 0
    bad = tmp_path / "bad.png"
    bad.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 10)
    with pytest.raises(ValueError):
        ImageViewer(bad, "bad.png")


def _tiff16(path: Path) -> Path:
    import tifffile
    tifffile.imwrite(str(path), np.arange(64 * 64, dtype=np.uint16).reshape(64, 64) * 16)
    return path


def test_system_viewer_copies_are_deleted_at_quit(qapp, tmp_path, monkeypatch):
    opened = []
    monkeypatch.setattr(page_module.QDesktopServices, "openUrl",
                        lambda url: opened.append(Path(url.toLocalFile())))
    page, project, _ = _page(tmp_path)
    page.add_candidates([attachments.inspect(_pdf(tmp_path / "protocol.pdf"))], "protocol", [])
    page.open_current()
    (copy,) = opened
    assert copy.name == "protocol.pdf" and copy.read_bytes() == (tmp_path / "protocol.pdf").read_bytes()
    stored = labbook.attachment_file(page._host.workspace, project.lab_book.attachments[0].sha256)
    assert copy != stored
    page_module.remove_temp_copies()
    assert not copy.exists() and stored.exists()


# ---------------------------------------------------------------------------
# The Figure tab ignores dropped files
# ---------------------------------------------------------------------------

def test_drop_on_the_figure_does_nothing(qapp, tmp_path):
    from pysternblot.ui.main_window import MainWindow
    ws = _ws(tmp_path)
    project = make_project([])
    path = ws.save_project(project)
    win = MainWindow(ws)
    win.current_project = ws.load_project(str(path))
    before = win.current_project.model_dump(mode="json")
    assets_before = sorted(p.name for p in ws.assets_dir.iterdir()) if ws.assets_dir.exists() else []
    on_disk = path.read_bytes()

    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(_jpeg(tmp_path / "photo.jpg"))),
                  QUrl.fromLocalFile(str(_png(tmp_path / "photo.png")))])
    for target in (win.view, win.view.viewport()):
        event = QDropEvent(QPointF(10, 10), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        QApplication.sendEvent(target, event)
    assert win.current_project.model_dump(mode="json") == before
    assert (sorted(p.name for p in ws.assets_dir.iterdir()) if ws.assets_dir.exists()
            else []) == assets_before
    assert path.read_bytes() == on_disk
    win.close()
