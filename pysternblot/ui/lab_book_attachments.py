# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, version 3 of the License.

"""The Lab book's Attachments page: photos, Ponceau stains, protocols and
other files kept with the lab book.

Files are stored byte for byte (Workspace.import_asset), referenced only
from lab_book.attachments and never a blot source: JPEGs, which PysternBlot
refuses as blot sources, enter here. Each change (add, edit kind or links,
unlink) is one logged labbook operation, saved at once and rolled back if
the save fails (apply_change). Unlinking keeps the file in assets/.

Images open in a read-only viewer (zoom only: no crop, levels or
rotation). PDFs, and images Qt cannot decode, open in the system viewer
from a temporary copy, so another app can never change the stored file;
the copies are deleted when the app quits. Rows never start a drag.
"""

from __future__ import annotations

import atexit
import shutil
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import QCoreApplication, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QImageReader, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QGraphicsPixmapItem,
    QGraphicsScene,
    QGraphicsView,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .. import attachments, labbook
from ..lab_book_exports import local_time_text
from ..storage import sha256_file
from .lab_book_gels import NOT_SAVED, SAVED, apply_change
from .lab_book_notes import link_choices, link_dict, link_text

KINDS = (("photo", "Photo"), ("ponceau", "Ponceau"), ("protocol", "Protocol"),
         ("other", "Other"))
KIND_LABELS = dict(KINDS)
FILE_FILTER = "Attachments (*.jpg *.jpeg *.png *.tif *.tiff *.pdf);;All files (*)"
VIEWER_NOTE = "Read-only view: zoom only, no crop, levels or rotation."
NOT_A_SOURCE = ("Attachments are kept with the lab book. They are never a blot source and "
                "never appear in the figure.")
LARGE_WARNING = ("Large file ({size}): it makes project archives and lab book file exports "
                 "larger.")
MISSING = "file missing from workspace"


def _now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def size_text(n: int) -> str:
    return f"{n / 1e6:.1f} MB" if n >= 1e6 else f"{max(1, round(n / 1e3))} kB"


# ---------------------------------------------------------------------------
# Temporary copies for the system viewer
# ---------------------------------------------------------------------------

_temp_dir: Path | None = None


def remove_temp_copies() -> None:
    """Delete every copy made for the system viewer (at quit)."""
    global _temp_dir
    if _temp_dir is not None:
        shutil.rmtree(_temp_dir, ignore_errors=True)
        _temp_dir = None


def temp_copy(src: Path, name: str) -> Path:
    """A copy of src for another app to open, under its original name;
    deleted when the app quits (aboutToQuit, and atexit as a fallback)."""
    global _temp_dir
    if _temp_dir is None:
        _temp_dir = Path(tempfile.mkdtemp(prefix="pysternblot-attachments-"))
        app = QCoreApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(remove_temp_copies)
        atexit.register(remove_temp_copies)
    folder = Path(tempfile.mkdtemp(dir=_temp_dir))
    safe = "".join(c if c.isalnum() or c in " .-_" else "_" for c in name).strip() or src.name
    dest = folder / safe
    shutil.copyfile(src, dest)
    return dest


# ---------------------------------------------------------------------------
# Dialogs
# ---------------------------------------------------------------------------

class _LinksList(QListWidget):
    """Checkable blots, NIR channels and gels."""

    def __init__(self, project, checked: list[dict[str, Any]] = (), parent=None):
        super().__init__(parent)
        self.setDragDropMode(QAbstractItemView.NoDragDrop)
        for label, link in link_choices(project):
            item = QListWidgetItem(label)
            item.setData(Qt.UserRole, link)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if link in checked else Qt.Unchecked)
            self.addItem(item)

    def links(self) -> list[dict[str, Any]]:
        return [self.item(i).data(Qt.UserRole) for i in range(self.count())
                if self.item(i).checkState() == Qt.Checked]


class AttachmentDialog(QDialog):
    """Add (candidates given) or edit (ref given): kind and links; for new
    files, their list with warnings (large file, GPS position kept)."""

    def __init__(self, project, *, candidates: list[attachments.Candidate] = (),
                 ref=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Edit attachment" if ref is not None else "Add attachments")
        layout = QVBoxLayout(self)
        self.warnings: list[str] = []
        if candidates:
            files = QLabel("\n".join(f"{c.name} ({size_text(c.size)})" for c in candidates))
            files.setTextFormat(Qt.PlainText)
            layout.addWidget(files)
            for c in candidates:
                if c.large:
                    self.warnings.append(f"{c.name}: " + LARGE_WARNING.format(size=size_text(c.size)))
                if c.gps:
                    self.warnings.append(f"{c.name}: {attachments.GPS_WARNING}")
            if self.warnings:
                warn = QLabel("\n".join(self.warnings))
                warn.setWordWrap(True)
                warn.setTextFormat(Qt.PlainText)
                warn.setStyleSheet("border: 1px solid #d97706; background: #fffbeb; padding: 6px;")
                layout.addWidget(warn)
        row = QHBoxLayout()
        row.addWidget(QLabel("Kind:"))
        self.kind_combo = QComboBox()
        for value, label in KINDS:
            self.kind_combo.addItem(label, value)
        if ref is not None:
            self.kind_combo.setCurrentIndex([k for k, _ in KINDS].index(ref.kind))
        row.addWidget(self.kind_combo, 1)
        layout.addLayout(row)
        layout.addWidget(QLabel("Links (blots, NIR channels, gels):"))
        checked = [link_dict(link) for link in ref.links] if ref is not None else []
        self.links_list = _LinksList(project, checked)
        layout.addWidget(self.links_list, 1)
        note = QLabel(NOT_A_SOURCE)
        note.setWordWrap(True)
        note.setStyleSheet("color: #4b5563; font-size: 11px;")
        layout.addWidget(note)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.resize(480, 420)

    def kind(self) -> str:
        return self.kind_combo.currentData()

    def links(self) -> list[dict[str, Any]]:
        return self.links_list.links()


class ImageViewer(QDialog):
    """A stored image, read-only: zoom in, out, fit and the mouse wheel.
    No crop, levels or rotation; shown as Qt decodes it (a 16-bit TIFF at
    its full range)."""

    def __init__(self, path: Path, title: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        reader = QImageReader(str(path))
        reader.setAutoTransform(False)          # shown as stored: no rotation
        image = reader.read()
        if image.isNull():
            raise ValueError(reader.errorString() or "The image cannot be shown.")
        self.scene = QGraphicsScene(self)
        self.item = QGraphicsPixmapItem(QPixmap.fromImage(image))
        self.item.setTransformationMode(Qt.SmoothTransformation)
        self.scene.addItem(self.item)
        self.view = _ZoomView(self.scene)
        layout = QVBoxLayout(self)
        bar = QHBoxLayout()
        self.zoom_in_btn = QPushButton("Zoom in")
        self.zoom_in_btn.clicked.connect(lambda: self.view.zoom(1.25))
        self.zoom_out_btn = QPushButton("Zoom out")
        self.zoom_out_btn.clicked.connect(lambda: self.view.zoom(0.8))
        self.fit_btn = QPushButton("Fit")
        self.fit_btn.clicked.connect(self.fit)
        for btn in (self.zoom_in_btn, self.zoom_out_btn, self.fit_btn):
            bar.addWidget(btn)
        note = QLabel(VIEWER_NOTE)
        note.setStyleSheet("color: #4b5563;")
        bar.addWidget(note, 1)
        layout.addLayout(bar)
        layout.addWidget(self.view, 1)
        self.resize(900, 700)
        self.fit()

    def fit(self) -> None:
        self.view.resetTransform()
        self.view.fitInView(self.item, Qt.KeepAspectRatio)

    def zoom_factor(self) -> float:
        return self.view.transform().m11()


class _ZoomView(QGraphicsView):
    def __init__(self, scene):
        super().__init__(scene)
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)

    def zoom(self, factor: float) -> None:
        self.scale(factor, factor)

    def wheelEvent(self, event):
        self.zoom(1.25 if event.angleDelta().y() > 0 else 0.8)


# ---------------------------------------------------------------------------
# The page
# ---------------------------------------------------------------------------

class AttachmentsPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._project = None
        self._host = None
        self._read_only = False
        layout = QVBoxLayout(self)
        intro = QLabel(NOT_A_SOURCE + " JPEG photos are welcome here.")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.list = QListWidget()
        # Rows are never dragged: an attachment never goes anywhere else.
        self.list.setDragEnabled(False)
        self.list.setDragDropMode(QAbstractItemView.NoDragDrop)
        self.list.currentRowChanged.connect(lambda _r: self._update_buttons())
        self.list.itemDoubleClicked.connect(lambda _i: self.open_current())
        layout.addWidget(self.list, 1)
        self.details = QLabel("")
        self.details.setWordWrap(True)
        self.details.setTextFormat(Qt.PlainText)
        self.details.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.details)
        bar = QHBoxLayout()
        self.add_btn = QPushButton("Add files…")
        self.add_btn.clicked.connect(self.choose_files)
        self.view_btn = QPushButton("View")
        self.view_btn.clicked.connect(self.open_current)
        self.system_btn = QPushButton("Open with system viewer")
        self.system_btn.clicked.connect(lambda: self.open_current(system=True))
        self.edit_btn = QPushButton("Edit…")
        self.edit_btn.clicked.connect(self.edit_current)
        self.unlink_btn = QPushButton("Unlink…")
        self.unlink_btn.clicked.connect(self.unlink_current)
        for b in (self.add_btn, self.view_btn, self.system_btn, self.edit_btn, self.unlink_btn):
            bar.addWidget(b)
        bar.addStretch(1)
        layout.addLayout(bar)
        self._update_buttons()

    # ------------------------------------------------------------------
    def bind(self, project, host) -> None:
        self._project = project
        self._host = host
        self.reload()

    def set_read_only(self, read_only: bool) -> None:
        self._read_only = read_only
        self._update_buttons()

    def show_refusal(self, text: str) -> None:
        QMessageBox.information(self, "Lab book", text)

    def _workspace(self):
        return getattr(self._host, "workspace", None)

    def refs(self) -> list:
        lab_book = self._project.lab_book if self._project is not None else None
        return list(lab_book.attachments) if lab_book is not None else []

    def current_ref(self):
        row = self.list.currentRow()
        refs = self.refs()
        return refs[row] if 0 <= row < len(refs) else None

    def stored_file(self, ref) -> Path | None:
        ws = self._workspace()
        return labbook.attachment_file(ws, ref.sha256) if ws is not None else None

    def row_text(self, ref) -> str:
        links = "; ".join(link_text(self._project, link) for link in ref.links) or "no links"
        text = (f"{ref.name} · {KIND_LABELS.get(ref.kind, ref.kind)} · "
                f"added {local_time_text(ref.added_utc)} · {links}")
        path = self.stored_file(ref)
        if path is None:
            return f"{text} · {MISSING}"
        return f"{text} · {size_text(path.stat().st_size)}"

    def reload(self) -> None:
        row = self.list.currentRow()
        self.list.clear()
        for ref in self.refs():
            item = QListWidgetItem(self.row_text(ref))
            item.setFlags(item.flags() & ~Qt.ItemIsDragEnabled)
            if self.stored_file(ref) is None:
                item.setForeground(Qt.darkYellow)
            self.list.addItem(item)
        if self.list.count():
            self.list.setCurrentRow(min(max(row, 0), self.list.count() - 1))
        self._update_buttons()

    def _update_buttons(self) -> None:
        ref = self.current_ref() if self._project is not None else None
        editable = self._project is not None and not self._read_only
        self.add_btn.setEnabled(editable)
        self.edit_btn.setEnabled(editable and ref is not None)
        self.unlink_btn.setEnabled(editable and ref is not None)
        present = ref is not None and self.stored_file(ref) is not None
        self.view_btn.setEnabled(present and ref.media_type in attachments.IMAGE_TYPES)
        self.system_btn.setEnabled(present)
        if ref is None:
            self.details.setText("")
        else:
            jpeg = f" · {ref.lossy_jpeg}" if ref.lossy_jpeg else ""
            self.details.setText(f"{ref.name} · {ref.media_type}{jpeg}\nSHA-256 {ref.sha256}")

    # ------------------------------------------------------------------
    # Adding
    # ------------------------------------------------------------------
    def choose_files(self) -> None:
        if self._project is None or self._read_only:
            return
        paths, _ = QFileDialog.getOpenFileNames(self, "Add attachments", "", FILE_FILTER)
        if paths:
            self.add_paths(paths)

    def inspect(self, paths) -> tuple[list[attachments.Candidate], list[str]]:
        candidates, refusals = [], []
        for p in paths:
            try:
                candidates.append(attachments.inspect(p))
            except attachments.AttachmentRefused as e:
                refusals.append(f"{Path(p).name}: {e}")
            except OSError as e:
                refusals.append(f"{Path(p).name}: {e}")
        return candidates, refusals

    def add_paths(self, paths) -> str:
        """Check the files, ask for kind and links, then add them."""
        candidates, refusals = self.inspect(paths)
        if refusals:
            self.show_refusal("Not attached:\n" + "\n".join(refusals))
        if not candidates:
            return NOT_SAVED
        dialog = AttachmentDialog(self._project, candidates=candidates, parent=self)
        if dialog.exec() != QDialog.Accepted:
            return NOT_SAVED
        return self.add_candidates(candidates, dialog.kind(), dialog.links())

    def add_candidates(self, candidates, kind: str, links) -> str:
        """Store each file and add it, as one saved change."""
        ws = self._workspace()
        skipped: list[str] = []

        def change() -> bool:
            added = False
            for c in candidates:
                existing = labbook.find_attachment(self._project.lab_book,
                                                   sha256_file(str(c.path)))
                if existing is not None:
                    skipped.append(f"{c.name}: already attached, as {existing.name!r}.")
                    continue
                stored_sha, _dest = ws.import_asset(str(c.path))
                labbook.add_attachment(
                    self._project, sha256=stored_sha, name=c.name, media_type=c.media_type,
                    kind=kind, links=links, lossy_jpeg=c.lossy_jpeg, timestamp_utc=_now())
                added = True
            return added

        result = apply_change(self, change)
        if skipped:
            self.show_refusal("Not attached:\n" + "\n".join(skipped))
        self.reload()
        if result == SAVED:
            self.list.setCurrentRow(self.list.count() - 1)
        return result

    # ------------------------------------------------------------------
    # Editing, unlinking
    # ------------------------------------------------------------------
    def edit_current(self) -> str:
        ref = self.current_ref()
        if ref is None or self._read_only:
            return NOT_SAVED
        dialog = AttachmentDialog(self._project, ref=ref, parent=self)
        if dialog.exec() != QDialog.Accepted:
            return NOT_SAVED
        return self.edit(ref.sha256, dialog.kind(), dialog.links())

    def edit(self, sha256: str, kind: str, links) -> str:
        result = apply_change(self, lambda: labbook.change_attachment(
            self._project, sha256, kind=kind, links=links, timestamp_utc=_now()))
        self.reload()
        return result

    def unlink_current(self) -> str:
        ref = self.current_ref()
        if ref is None or self._read_only:
            return NOT_SAVED
        answer = QMessageBox.question(
            self, "Unlink attachment",
            f"Remove {ref.name} from the lab book? The change is recorded in the log; the "
            "file stays in the workspace.", QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if answer != QMessageBox.Yes:
            return NOT_SAVED
        return self.unlink(ref.sha256)

    def unlink(self, sha256: str) -> str:
        result = apply_change(self, lambda: bool(labbook.unlink_attachment(
            self._project, sha256, timestamp_utc=_now())))
        self.reload()
        return result

    # ------------------------------------------------------------------
    # Opening
    # ------------------------------------------------------------------
    def open_current(self, system: bool = False) -> None:
        ref = self.current_ref()
        path = self.stored_file(ref) if ref is not None else None
        if path is None:
            if ref is not None:
                self.show_refusal(f"{ref.name}: {MISSING}.")
            return
        if not system and ref.media_type in attachments.IMAGE_TYPES:
            try:
                ImageViewer(path, ref.name, self).exec()
                return
            except ValueError:
                pass                           # Qt cannot decode it: the system viewer
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(temp_copy(path, ref.name))))
