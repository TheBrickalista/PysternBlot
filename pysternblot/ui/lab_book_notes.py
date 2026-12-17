# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, version 3 of the License.

"""The Notes page of the Lab book tab: dated notes, append-only.

A note is never changed in place. Add note writes version 1
(labbook.add_entry); Correct… loads the note into the composer and Save
correction writes the next version (labbook.revise_entry); Withdraw… writes
a version with empty text (labbook.withdraw_entry). Earlier versions stay
readable in History. Each version stores the author set in Preferences
when it was written (ui/lab_book_prefs.py): plain text, not verified.

Note text is shown as plain text, never rendered: nothing in a note can
load an image or open a link, and what is shown is exactly what is hashed.

The experiment date starts empty: "Today" fills it, never a default, so a
note written after the experiment does not get a wrong date hashed into it.

As in the other pages, a change is made only after host.lab_book_may_edit()
and saved through host.lab_book_committed(). If the save does not happen
(the edit lock was lost), the new version is rolled back in memory
(labbook.roll_back), so the page never shows a note, correction or
withdrawal as recorded when it is not on disk; the composer keeps its text,
outlined in amber. The draft is not project data: it
survives reloads and is cleared once saved, or when another project is
bound."""

from __future__ import annotations

import datetime as _dt
from datetime import UTC
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from .. import labbook
from . import lab_book_prefs
from .lab_book_forms import UNSAVED_TIP, blot_label, channel_label

CLOCK_LINE = ("Dates come from this computer's clock; the log is tamper-evident, "
              "not tamper-proof.")
NO_LINK = "(no link)"
_UNSAVED_STYLE = "border: 2px solid #d97706; background: #fffbeb;"
_INVALID_STYLE = "border: 2px solid #dc2626;"


def _now() -> str:
    return _dt.datetime.now(UTC).replace(microsecond=0).isoformat()


def _today() -> str:
    return _dt.date.today().isoformat()


def local_date(timestamp_utc: str) -> str:
    """The local calendar date of a stored UTC time (as Today uses)."""
    try:
        moment = _dt.datetime.fromisoformat(timestamp_utc)    # "Z" too (3.11+)
    except ValueError:
        return timestamp_utc[:10]
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone().date().isoformat()


def _valid_date(text: str) -> bool:
    try:
        _dt.date.fromisoformat(text)
    except ValueError:
        return False
    return True


# ---------------------------------------------------------------------------
# Labels (Qt-free logic, used by the page and History)
# ---------------------------------------------------------------------------

def link_choices(project) -> list[tuple[str, dict[str, Any]]]:
    """(label, link) for every blot, NIR channel and gel a note can link to."""
    out = []
    for blot in project.panel.blots:
        out.append((f"Blot: {blot_label(blot)}", {"kind": "blot", "blot_id": blot.id}))
        if blot.is_nir():
            for ch in blot.channels:
                out.append((f"Channel: {channel_label(blot, ch)}",
                            {"kind": "channel", "blot_id": blot.id,
                             "channel_index": ch.channel_index}))
    lab_book = project.lab_book
    for gel in (lab_book.gels if lab_book is not None else []):
        out.append((f"Gel: {gel.name or gel.id}", {"kind": "gel", "gel_id": gel.id}))
    return out


def link_dict(link) -> dict[str, Any]:
    """A link as stored, without its unset fields (for comparing)."""
    data = link.model_dump(mode="json") if hasattr(link, "model_dump") else dict(link)
    return {k: v for k, v in data.items() if v is not None}


def link_text(project, link) -> str:
    wanted = link_dict(link)
    for label, choice in link_choices(project):
        if choice == wanted:
            return label
    if wanted.get("kind") == "gel":
        return f"missing (gel {wanted.get('gel_id')})"
    where = f"blot {wanted.get('blot_id')}"
    if wanted.get("kind") == "channel":
        where += f" ch{wanted.get('channel_index')}"
    return f"missing ({where})"


def author_text(author: str | None) -> str:
    return author if author else "author not set"


def note_authors(versions) -> str:
    """Every version's author, in order, each once ("E.B., X.Y.")."""
    seen: list[str] = []
    for v in versions:
        name = author_text(v.author)
        if name not in seen:
            seen.append(name)
    return ", ".join(seen)


def version_badge(latest) -> str:
    if latest.version == 1:
        return ""
    verb = "withdraws" if latest.withdrawn else "corrects"
    return f"v{latest.version}, {verb} v{latest.version - 1}"


def last_text(versions) -> str:
    """The latest text that is not a withdrawal's (empty) one."""
    for v in reversed(versions):
        if not v.withdrawn:
            return v.text
    return ""


def first_line(text: str, width: int = 80) -> str:
    line = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
    return line if len(line) <= width else line[:width - 1] + "…"


def note_row_text(project, versions) -> str:
    """One list row: date, authors, links, then the badge and the date of
    the latest correction or withdrawal, then the first line of text."""
    latest = versions[-1]
    links = ", ".join(link_text(project, link) for link in latest.links) or "no link"
    head = " · ".join([latest.experiment_date or "no experiment date",
                       note_authors(versions), links])
    tail = []
    if latest.version > 1:
        tail.append(version_badge(latest))
        verb = "withdrawn" if latest.withdrawn else "corrected"
        tail.append(f"{verb} {local_date(latest.created_utc)}")
    lines = [head]
    if tail:
        lines.append(" · ".join(tail))
    lines.append(first_line(last_text(versions)) or "(empty)")
    return "\n".join(lines)


def note_label(project, entry_id: str) -> str:
    versions = labbook.versions_of(project.lab_book, entry_id) if project.lab_book else []
    date = next((v.experiment_date for v in reversed(versions) if v.experiment_date), None)
    return f"the note of {date}" if date else f"note {entry_id}"


def verification_line(project) -> tuple[str, bool]:
    """(text, ok) of the verification line under the list."""
    v = labbook.verify_entries(project)
    if not v.items:
        return "No notes yet.", True
    if v.status == "ok":
        plural = "" if v.n_versions == 1 else "s"
        return f"Notes verified: {v.n_versions} version{plural}, chain ok", True
    bad = [i for i in v.items if i.status != "ok"]
    parts = [f"{note_label(project, i.entry_id)} v{i.version}: {i.message}" for i in bad[:3]]
    if len(bad) > 3:
        parts.append(f"and {len(bad) - 3} more")
    return f"Notes not verified ({v.status}): " + "; ".join(parts), False


def history_text(project, entry_id: str) -> str:
    """Every version of a note, oldest first, as plain text."""
    blocks = []
    for v in labbook.versions_of(project.lab_book, entry_id):
        lines = [f"Version {v.version}" + (" (withdrawal)" if v.withdrawn else "")
                 + f", written {v.created_utc}",
                 f"Experiment date: {v.experiment_date or 'not set'}",
                 f"Author: {v.author or 'not set'} (not verified)",
                 "Link: " + (", ".join(link_text(project, link) for link in v.links)
                             or "none"),
                 f"SHA-256: {labbook.entry_sha256(v)[:16]}…",
                 ""]
        lines.append("(withdrawn: no text; earlier versions above keep theirs)"
                     if v.withdrawn else (v.text or "(empty)"))
        blocks.append("\n".join(lines))
    return ("\n\n" + "─" * 40 + "\n\n").join(blocks)


class NoteHistoryDialog(QDialog):
    """All versions of one note, read-only."""

    def __init__(self, project, entry_id: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Note history")
        self.resize(560, 480)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f"Every version of {note_label(project, entry_id)}, "
                                "oldest first. Versions are never changed."))
        self.view = QPlainTextEdit()
        self.view.setReadOnly(True)
        self.view.setPlainText(history_text(project, entry_id))
        layout.addWidget(self.view)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


# ---------------------------------------------------------------------------
# The page
# ---------------------------------------------------------------------------

class NotesPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._project = None
        self._host = None
        self._read_only = False
        self._correcting: str | None = None     # entry_id being corrected
        self._unsaved = False

        layout = QHBoxLayout(self)
        splitter = QSplitter(Qt.Horizontal)
        layout.addWidget(splitter)

        left = QWidget()
        ll = QVBoxLayout(left)
        self.notes_list = QListWidget()
        self.notes_list.setWordWrap(True)
        self.notes_list.currentRowChanged.connect(self._on_note_selected)
        ll.addWidget(self.notes_list)
        self.clock_label = QLabel(CLOCK_LINE)
        self.clock_label.setWordWrap(True)
        self.clock_label.setStyleSheet("color: #6b7280; font-size: 10px;")
        ll.addWidget(self.clock_label)
        self.verification_label = QLabel("")
        self.verification_label.setWordWrap(True)
        ll.addWidget(self.verification_label)
        splitter.addWidget(left)

        right = QWidget()
        rl = QVBoxLayout(right)
        self.note_title = QLabel("")
        self.note_title.setStyleSheet("font-weight: 600;")
        rl.addWidget(self.note_title)
        self.note_view = QPlainTextEdit()
        self.note_view.setReadOnly(True)
        self.note_view.setMaximumHeight(140)
        rl.addWidget(self.note_view)
        actions = QHBoxLayout()
        self.correct_btn = QPushButton("Correct…")
        self.withdraw_btn = QPushButton("Withdraw…")
        self.history_btn = QPushButton("History")
        for b in (self.correct_btn, self.withdraw_btn, self.history_btn):
            actions.addWidget(b)
        actions.addStretch(1)
        rl.addLayout(actions)
        self.correct_btn.clicked.connect(self._start_correction)
        self.withdraw_btn.clicked.connect(self._withdraw)
        self.history_btn.clicked.connect(self._show_history)

        self.mode_label = QLabel("New note")
        self.mode_label.setStyleSheet("font-weight: 600; margin-top: 8px;")
        rl.addWidget(self.mode_label)
        date_row = QHBoxLayout()
        date_row.addWidget(QLabel("Experiment date"))
        self.date_edit = QLineEdit()
        self.date_edit.setPlaceholderText("YYYY-MM-DD (not set)")
        self.date_edit.setMaximumWidth(160)
        self.today_btn = QPushButton("Today")
        date_row.addWidget(self.date_edit)
        date_row.addWidget(self.today_btn)
        date_row.addStretch(1)
        rl.addLayout(date_row)
        link_row = QHBoxLayout()
        link_row.addWidget(QLabel("Link"))
        self.link_combo = QComboBox()
        self.link_combo.setMinimumWidth(220)
        link_row.addWidget(self.link_combo)
        link_row.addStretch(1)
        rl.addLayout(link_row)
        self.text_edit = QPlainTextEdit()
        self.text_edit.setPlaceholderText("What happened, as you would write it on the film.")
        rl.addWidget(self.text_edit)
        self.author_label = QLabel("")
        self.author_label.setStyleSheet("color: #6b7280;")
        rl.addWidget(self.author_label)
        buttons = QHBoxLayout()
        self.add_btn = QPushButton("Add note")
        self.cancel_btn = QPushButton("Cancel")
        buttons.addWidget(self.add_btn)
        buttons.addWidget(self.cancel_btn)
        buttons.addStretch(1)
        rl.addLayout(buttons)
        splitter.addWidget(right)
        splitter.setSizes([420, 460])

        self.today_btn.clicked.connect(lambda: self.date_edit.setText(_today()))
        self.date_edit.textChanged.connect(self._update_composer)
        self.text_edit.textChanged.connect(self._update_composer)
        self.add_btn.clicked.connect(self._save)
        self.cancel_btn.clicked.connect(self._cancel_correction)
        self.refresh_author()
        self._clear_composer()
        self._update_composer()

    # ------------------------------------------------------------------
    # Binding
    # ------------------------------------------------------------------
    def bind(self, project, host) -> None:
        if project is not self._project:
            self._clear_composer()
        self._project = project
        self._host = host
        self.reload()

    def reload(self) -> None:
        """Show the project's notes (the composer's draft is kept)."""
        self._reload_links()
        self._reload_list()
        self._update_verification()
        self._apply_read_only()

    def set_read_only(self, read_only: bool) -> None:
        self._read_only = read_only
        self._apply_read_only()

    def refresh_author(self) -> None:
        author = lab_book_prefs.note_author()
        self.author_label.setText(
            f"Author: {author} (from Preferences; not verified)" if author
            else "Author: not set (Preferences)")

    # ------------------------------------------------------------------
    # List
    # ------------------------------------------------------------------
    def _notes(self) -> list[list]:
        """Versions of every note, newest note (by its version 1) first."""
        lab_book = self._project.lab_book if self._project is not None else None
        if lab_book is None:
            return []
        order: list[str] = []
        for e in lab_book.entries:
            if e.entry_id not in order:
                order.append(e.entry_id)
        notes = [sorted(labbook.versions_of(lab_book, i), key=lambda v: v.version)
                 for i in order]
        return list(reversed(notes))

    def _reload_list(self) -> None:
        selected = self.selected_entry_id()
        self.notes_list.blockSignals(True)
        self.notes_list.clear()
        select = -1
        for row, versions in enumerate(self._notes()):
            item = QListWidgetItem(note_row_text(self._project, versions))
            item.setData(Qt.UserRole, versions[0].entry_id)
            if versions[-1].withdrawn:
                font = item.font()
                font.setStrikeOut(True)
                item.setFont(font)
                item.setForeground(QBrush(QColor("#6b7280")))
            self.notes_list.addItem(item)
            if versions[0].entry_id == selected:
                select = row
        self.notes_list.blockSignals(False)
        if select < 0 and self.notes_list.count():
            select = 0
        self.notes_list.setCurrentRow(select)
        self._on_note_selected(select)

    def selected_entry_id(self) -> str | None:
        item = self.notes_list.currentItem()
        return item.data(Qt.UserRole) if item is not None else None

    def _selected_versions(self) -> list:
        entry_id = self.selected_entry_id()
        if entry_id is None or self._project is None or self._project.lab_book is None:
            return []
        return sorted(labbook.versions_of(self._project.lab_book, entry_id),
                      key=lambda v: v.version)

    def _on_note_selected(self, _row: int) -> None:
        versions = self._selected_versions()
        if not versions:
            self.note_title.setText("No note selected." if self.notes_list.count()
                                    else "No notes yet: write the first one below.")
            self.note_view.setPlainText("")
        else:
            latest = versions[-1]
            badge = version_badge(latest)
            self.note_title.setText(
                (latest.experiment_date or "No experiment date")
                + (f" · {badge}" if badge else "")
                + (" · withdrawn" if latest.withdrawn else ""))
            self.note_view.setPlainText(
                f"Withdrawn {local_date(latest.created_utc)}. History shows the earlier versions."
                if latest.withdrawn else latest.text)
        self._apply_read_only()

    def _update_verification(self) -> None:
        if self._project is None:
            self.verification_label.setText("")
            return
        text, ok = verification_line(self._project)
        self.verification_label.setText(text)
        self.verification_label.setStyleSheet(
            "color: #166534;" if ok else "color: #991b1b; font-weight: 600;")

    # ------------------------------------------------------------------
    # Composer
    # ------------------------------------------------------------------
    def _reload_links(self, keep: dict | None = None) -> None:
        current = keep if keep is not None else self.link_combo.currentData()
        self.link_combo.blockSignals(True)
        self.link_combo.clear()
        self.link_combo.addItem(NO_LINK, None)
        if self._project is not None:
            for label, link in link_choices(self._project):
                self.link_combo.addItem(label, link)
        idx = 0
        if current:
            idx = next((i for i in range(self.link_combo.count())
                        if self.link_combo.itemData(i) == current), -1)
            if idx < 0:      # a link no longer offered (a missing blot): kept
                self.link_combo.addItem(link_text(self._project, current), current)
                idx = self.link_combo.count() - 1
        self.link_combo.setCurrentIndex(idx)
        self.link_combo.blockSignals(False)

    def _date_value(self) -> tuple[str | None, bool]:
        text = self.date_edit.text().strip()
        if not text:
            return None, True
        return (text, True) if _valid_date(text) else (None, False)

    def _update_composer(self) -> None:
        _date, date_ok = self._date_value()
        self.date_edit.setStyleSheet("" if date_ok else _INVALID_STYLE)
        self.date_edit.setToolTip("" if date_ok else "Not a date: use YYYY-MM-DD.")
        self.add_btn.setEnabled(not self._read_only and date_ok
                                and bool(self.text_edit.toPlainText().strip()))

    def _set_unsaved(self, unsaved: bool) -> None:
        self._unsaved = unsaved
        self.text_edit.setStyleSheet(_UNSAVED_STYLE if unsaved else "")
        self.text_edit.setToolTip(UNSAVED_TIP if unsaved else "")

    def is_unsaved(self) -> bool:
        return self._unsaved

    def _clear_composer(self) -> None:
        self._correcting = None
        self.text_edit.setPlainText("")
        self.date_edit.setText("")
        self.link_combo.setCurrentIndex(0 if self.link_combo.count() else -1)
        self._set_unsaved(False)
        self.mode_label.setText("New note")
        self.add_btn.setText("Add note")
        self.cancel_btn.setVisible(False)

    def _start_correction(self) -> None:
        versions = self._selected_versions()
        if not versions or versions[-1].withdrawn or self._read_only:
            return
        latest = versions[-1]
        draft = self.text_edit.toPlainText()
        if draft.strip() and draft != latest.text and not self.confirm_replace_draft():
            return
        self._correcting = latest.entry_id
        self.text_edit.setPlainText(latest.text)
        self.date_edit.setText(latest.experiment_date or "")
        self._reload_links(keep=link_dict(latest.links[0]) if latest.links else {})
        self._set_unsaved(False)
        self.mode_label.setText(
            f"Correcting {note_label(self._project, latest.entry_id)} (v{latest.version})")
        self.add_btn.setText("Save correction")
        self.cancel_btn.setVisible(True)
        self._update_composer()

    def _cancel_correction(self) -> None:
        self._clear_composer()
        self._update_composer()

    def _save(self) -> None:
        """Add a note, or save the correction: one new version."""
        text = self.text_edit.toPlainText()
        date, date_ok = self._date_value()
        if self._project is None or not text.strip() or not date_ok:
            return
        link = self.link_combo.currentData()
        links = [link] if link else []
        if self._read_only or not self._host.lab_book_may_edit():
            self._set_unsaved(True)
            return
        author = lab_book_prefs.note_author()
        snap = labbook.snapshot(self._project)
        if self._correcting is None:
            labbook.add_entry(self._project, text, timestamp_utc=_now(), author=author,
                              experiment_date=date, links=links)
        else:
            latest = labbook.versions_of(self._project.lab_book, self._correcting)[-1]
            if (text == latest.text and date == latest.experiment_date
                    and links == [link_dict(lk) for lk in latest.links]):
                self._cancel_correction()            # nothing changed: no version
                return
            labbook.revise_entry(self._project, self._correcting, text, timestamp_utc=_now(),
                                 author=author, experiment_date=date, links=links)
        if not self._host.lab_book_committed():
            labbook.roll_back(self._project, snap)    # not on disk: not shown as recorded
            self._set_unsaved(True)
            self.reload()
            return
        self._clear_composer()
        self.reload()

    def _withdraw(self) -> None:
        versions = self._selected_versions()
        if not versions or versions[-1].withdrawn or self._read_only:
            return
        entry_id = versions[0].entry_id
        if not self.confirm_withdraw(note_label(self._project, entry_id)):
            return
        if not self._host.lab_book_may_edit():
            return
        snap = labbook.snapshot(self._project)
        labbook.withdraw_entry(self._project, entry_id, timestamp_utc=_now(),
                               author=lab_book_prefs.note_author())
        if not self._host.lab_book_committed():
            labbook.roll_back(self._project, snap)    # not on disk: not shown as withdrawn
            self.reload()
            return
        if self._correcting == entry_id:
            self._clear_composer()
        self.reload()

    def _show_history(self) -> None:
        entry_id = self.selected_entry_id()
        if entry_id is not None:
            self.show_history(entry_id)

    # ------------------------------------------------------------------
    # Read-only
    # ------------------------------------------------------------------
    def _apply_read_only(self) -> None:
        ro = self._read_only or self._project is None
        versions = self._selected_versions()
        open_note = bool(versions) and not versions[-1].withdrawn
        self.text_edit.setReadOnly(ro)
        self.date_edit.setReadOnly(ro)
        self.today_btn.setEnabled(not ro)
        self.link_combo.setEnabled(not ro)
        self.correct_btn.setEnabled(not ro and open_note)
        self.withdraw_btn.setEnabled(not ro and open_note)
        self.history_btn.setEnabled(bool(versions))
        self.cancel_btn.setVisible(self._correcting is not None)
        self._update_composer()

    # ------------------------------------------------------------------
    # Dialogs (separate methods, so tests can answer them)
    # ------------------------------------------------------------------
    def confirm_withdraw(self, label: str) -> bool:
        return QMessageBox.question(
            self, "Withdraw note",
            f"Withdraw {label}? A new version with no text is added; the earlier "
            "versions stay readable in History.") == QMessageBox.Yes

    def confirm_replace_draft(self) -> bool:
        return QMessageBox.question(
            self, "Correct note",
            "Replace the text you are writing with the note to correct?") == QMessageBox.Yes

    def show_history(self, entry_id: str) -> None:
        NoteHistoryDialog(self._project, entry_id, self).exec()
