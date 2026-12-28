# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, version 3 of the License.

"""The Lab book tab: what the figure needs to be reproducible.

Pages: "Gels" (loading plans, ui/lab_book_gels.py), "Blots & channels" (a
probe record and a gel link per ECL blot and per NIR channel), "Antibodies &
methods" (the project's copies of library entries), "Notes" (append-only
dated notes, ui/lab_book_notes.py) and "Attachments" (photos, Ponceau
stains, protocols: ui/lab_book_attachments.py).

Every change goes through a labbook.py function, which logs it; the tab
calls one only after host.lab_book_may_edit() (read-only refusal) and saves
through host.lab_book_committed() after, which is True only if project.json
was written. If it was not (the edit lock was lost), the change is rolled
back in memory (labbook.roll_back), so the tab never shows as recorded what
is not on disk; a refused or unsaved edit keeps its text, marked amber,
until the tab is shown again (it then shows the project as saved).

The host (MainWindow, ui/lab_book_mixin.py) provides: workspace,
lab_book_may_edit(), lab_book_committed() -> bool (written to disk),
lab_book_offer_antibody_name(blot_id, channel_index, name) and
lab_book_add_antibody_suggestion(name)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .. import labbook
from ..labbook import ANTIBODY, METHOD
from .lab_book_attachments import AttachmentsPage
from .lab_book_fill import FillDialog
from .lab_book_forms import (
    PROBE_PICKERS,
    ProbeForm,
    RecordForm,
    blot_label,
    channel_label,
    mnemonic_text,
)
from .lab_book_gels import GelLinkBox, GelsPage
from .lab_book_notes import NotesPage

PAGE_GELS = "Gels"
# Tab texts: Qt reads & as a mnemonic marker, so a literal & is doubled.
PAGE_PROBES = mnemonic_text("Blots & channels")
PAGE_RECORDS = mnemonic_text("Antibodies & methods")
PAGE_NOTES = "Notes"
PAGE_ATTACHMENTS = "Attachments"
DRIFT_TEXT = {"changed": "library entry changed", "gone": "not in library"}


def _now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def probe_rows(project) -> list[dict[str, Any]]:
    """One row per ECL blot and per NIR channel, in panel order, then one
    per probe record whose blot or channel is gone (missing, kept). A row
    with several probe records (a duplicate key) has "conflict" = their
    number, else 0; "gel_conflict" likewise for gel links."""
    rows = []
    present = set()
    names = [(b.is_nir(), blot_label(b)) for b in project.panel.blots]
    for number, blot in enumerate(project.panel.blots, 1):
        # Blots of one kind (ECL, or NIR) sharing a display name are numbered
        # by panel place: "Blot 2 · Protein", "Blot 3 · Protein · ch0". An
        # ECL and a NIR blot of one name already differ ("· ch0").
        shared = names.count((blot.is_nir(), blot_label(blot))) > 1
        prefix = f"Blot {number} · " if shared else ""
        if blot.is_nir():
            for ch in blot.channels:
                rows.append({"blot_id": blot.id, "channel_index": ch.channel_index,
                             "label": prefix + channel_label(blot, ch), "missing": False,
                             "in_figure": blot.included_in_final and ch.included_in_final,
                             "asset": ch.asset_sha256})
                present.add((blot.id, ch.channel_index))
        else:
            rows.append({"blot_id": blot.id, "channel_index": None,
                         "label": prefix + blot_label(blot),
                         "missing": False, "in_figure": blot.included_in_final,
                         "asset": blot.asset_sha256})
            present.add((blot.id, None))
    lab_book = project.lab_book
    for probe in (lab_book.probes if lab_book is not None else []):
        key = (probe.blot_id, probe.channel_index)
        if key not in present:
            where = f"blot {probe.blot_id}" + (
                f" ch{probe.channel_index}" if probe.channel_index is not None else "")
            rows.append({"blot_id": probe.blot_id, "channel_index": probe.channel_index,
                         "label": f"missing ({where})", "missing": True, "in_figure": False,
                         "asset": None})
            present.add(key)
    dups = labbook.duplicate_keys(lab_book.probes) if lab_book is not None else {}
    gel_dups = labbook.duplicate_keys(lab_book.gel_links) if lab_book is not None else {}
    for row in rows:
        row["conflict"] = dups.get((row["blot_id"], row["channel_index"]), 0)
        row["gel_conflict"] = gel_dups.get((row["blot_id"], row["channel_index"]), 0)
    return rows


class LibraryPickDialog(QDialog):
    """Pick one library entry of the given kinds (a method filtered by its
    kind when method_kind is set)."""

    def __init__(self, library, kinds, method_kind=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Copy from the library")
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Only the entry you pick is copied into this project."))
        self.list = QListWidget()
        for kind in kinds:
            entries = library.antibodies if kind == ANTIBODY else [
                m for m in library.methods if method_kind is None or m.kind == method_kind]
            for entry in entries:
                label = ("Antibody: " if kind == ANTIBODY else f"{entry.kind.capitalize()}: ")
                item = QListWidgetItem(label + (entry.name or entry.id))
                item.setData(Qt.UserRole, (kind, entry.id))
                self.list.addItem(item)
        if self.list.count() == 0:
            self.list.addItem("The library has no matching entry (Preferences → Lab book library).")
            self.list.item(0).setFlags(Qt.NoItemFlags)
        layout.addWidget(self.list)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.list.itemDoubleClicked.connect(lambda *_: self.accept())

    def choice(self):
        item = self.list.currentItem()
        return item.data(Qt.UserRole) if item is not None else None


class UpdatePreviewDialog(QDialog):
    """Field, project value, library value, for every field that differs."""

    def __init__(self, differences, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Update from library")
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("These fields of the project's record will take the "
                                "library's values. The change is recorded in the log."))
        table = QTableWidget(len(differences), 3)
        table.setHorizontalHeaderLabels(["Field", "In this project", "In the library"])
        for row, (field, mine, theirs) in enumerate(differences):
            for col, value in enumerate((field, mine, theirs)):
                table.setItem(row, col, QTableWidgetItem("" if value is None else str(value)))
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.resizeColumnsToContents()
        layout.addWidget(table)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


class LabBookTab(QWidget):
    library_saved = Signal()     # "Save to library" wrote the library file

    def __init__(self, parent=None):
        super().__init__(parent)
        self._project = None
        self._host = None
        self._read_only = False
        self._selected_probe: tuple[str, int | None] | None = None
        self._selected_record: tuple[str, str] | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        self.pages = QTabWidget()
        root.addWidget(self.pages)
        self.gels_page = GelsPage()
        self.gels_page.changed.connect(self._on_gels_changed)
        self.pages.addTab(self.gels_page, PAGE_GELS)
        self.pages.addTab(self._build_probe_page(), PAGE_PROBES)
        self.pages.addTab(self._build_record_page(), PAGE_RECORDS)
        self.notes_page = NotesPage()
        self.pages.addTab(self.notes_page, PAGE_NOTES)
        self.attachments_page = AttachmentsPage()
        self.pages.addTab(self.attachments_page, PAGE_ATTACHMENTS)
        # Gels come first, in bench order; the tab still opens on Blots &
        # channels, as before there were gels.
        self.pages.setCurrentIndex(1)
        self.empty_label = QLabel("Open a project to see its lab book.")
        root.addWidget(self.empty_label)
        self._show_project_state()

    # ------------------------------------------------------------------
    # Building
    # ------------------------------------------------------------------
    def _build_probe_page(self) -> QWidget:
        page = self.probe_page = QWidget()
        layout = QHBoxLayout(page)
        splitter = QSplitter(Qt.Horizontal)
        layout.addWidget(splitter)
        self.probe_list = QListWidget()
        self.probe_list.currentRowChanged.connect(self._on_probe_row)
        splitter.addWidget(self.probe_list)
        right = QWidget()
        rl = QVBoxLayout(right)
        self.probe_title = QLabel("")
        self.probe_title.setStyleSheet("font-size: 14px; font-weight: 600;")
        rl.addWidget(self.probe_title)
        self.conflict_label = QLabel("")
        self.conflict_label.setWordWrap(True)
        self.conflict_label.setStyleSheet(
            "border: 2px solid #dc2626; background: #fef2f2; padding: 6px;")
        self.conflict_label.setVisible(False)
        rl.addWidget(self.conflict_label)
        self.resolve_btn = QPushButton("Remove a record…")
        self.resolve_btn.setVisible(False)
        self.resolve_btn.clicked.connect(self._resolve_conflict)
        rl.addWidget(self.resolve_btn, 0, Qt.AlignLeft)
        self.gel_box = GelLinkBox()
        self.gel_box.link_requested.connect(self._on_gel_link)
        self.gel_box.resolve_requested.connect(self._resolve_gel_conflict)
        self.gel_box.fill_legend_requested.connect(lambda: self._fill(legend=True))
        self.gel_box.fill_plan_requested.connect(lambda: self._fill(legend=False))
        rl.addWidget(self.gel_box)
        self.probe_form = ProbeForm()
        self.probe_form.field_committed.connect(self._on_probe_field)
        self.probe_form.library_requested.connect(self._on_probe_library)
        rl.addWidget(self.probe_form)
        splitter.addWidget(right)
        splitter.setSizes([260, 520])
        return page

    def _build_record_page(self) -> QWidget:
        page = QWidget()
        layout = QHBoxLayout(page)
        left = QVBoxLayout()
        left.addWidget(QLabel("Antibodies"))
        self.antibody_table = self._record_table(
            ["Name", "Kind", "Supplier", "Cat. no.", "RRID", "Library"])
        left.addWidget(self.antibody_table)
        left.addWidget(QLabel("Method presets"))
        self.method_table = self._record_table(["Name", "Kind", "Library"])
        left.addWidget(self.method_table)
        buttons = QHBoxLayout()
        self.new_antibody_btn = QPushButton("New antibody")
        self.new_method_btn = QPushButton("New method")
        self.from_library_btn = QPushButton("From library…")
        self.save_to_library_btn = QPushButton("Save to library")
        self.update_btn = QPushButton("Update from library…")
        self.remove_btn = QPushButton("Remove")
        for b in (self.new_antibody_btn, self.new_method_btn, self.from_library_btn,
                  self.save_to_library_btn, self.update_btn, self.remove_btn):
            buttons.addWidget(b)
        buttons.addStretch(1)
        left.addLayout(buttons)
        self.new_antibody_btn.clicked.connect(lambda: self._new_record(ANTIBODY))
        self.new_method_btn.clicked.connect(lambda: self._new_record(METHOD))
        self.from_library_btn.clicked.connect(self._record_from_library)
        self.save_to_library_btn.clicked.connect(self._save_to_library)
        self.update_btn.clicked.connect(self._update_from_library)
        self.remove_btn.clicked.connect(self._remove_record)
        self.antibody_table.itemSelectionChanged.connect(lambda: self._on_record_selected(ANTIBODY))
        self.method_table.itemSelectionChanged.connect(lambda: self._on_record_selected(METHOD))

        left_w = QWidget()
        left_w.setLayout(left)
        self.record_forms = {ANTIBODY: RecordForm(ANTIBODY), METHOD: RecordForm(METHOD)}
        self.record_stack = QStackedWidget()
        self.record_hint = QLabel("Select a record, or add one.")
        self.record_stack.addWidget(self.record_hint)
        for kind, form in self.record_forms.items():
            form.field_committed.connect(lambda f, v, k=kind: self._on_record_field(k, f, v))
            self.record_stack.addWidget(form)
        splitter = QSplitter(Qt.Horizontal)
        splitter.addWidget(left_w)
        splitter.addWidget(self.record_stack)
        splitter.setSizes([520, 380])
        layout.addWidget(splitter)
        return page

    @staticmethod
    def _record_table(headers: list[str]) -> QTableWidget:
        table = QTableWidget(0, len(headers))
        table.setHorizontalHeaderLabels(headers)
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setSelectionMode(QAbstractItemView.SingleSelection)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.verticalHeader().setVisible(False)
        return table

    # ------------------------------------------------------------------
    # Binding, reloading, read-only
    # ------------------------------------------------------------------
    def bind(self, project, host) -> None:
        self._project = project
        self._host = host
        self._selected_probe = None
        self._selected_record = None
        self.notes_page.bind(project, host)
        self.attachments_page.bind(project, host)
        self.gels_page.bind(project, host)
        self.reload()

    def _show_project_state(self) -> None:
        has = self._project is not None
        self.pages.setVisible(has)
        self.empty_label.setVisible(not has)

    def reload(self) -> None:
        """Show the project as it is (clears unsaved marks)."""
        self._show_project_state()
        if self._project is None:
            return
        self.gels_page.reload()
        self._reload_probe_list()
        self._reload_records()
        self.notes_page.reload()
        self.attachments_page.reload()
        self._apply_read_only()

    def set_read_only(self, read_only: bool) -> None:
        self._read_only = read_only
        self.notes_page.set_read_only(read_only)
        self.attachments_page.set_read_only(read_only)
        self.gels_page.set_read_only(read_only)
        self._apply_read_only()

    def _apply_read_only(self) -> None:
        ro = self._read_only
        self.probe_form.set_read_only(ro or self._probe_row_locked())
        self.resolve_btn.setEnabled(not ro)
        row = self._current_probe_row() if self._project is not None else None
        if row is not None:
            self.gel_box.show_row(self._project, row, ro)
        for form in self.record_forms.values():
            form.set_read_only(ro)
        for b in (self.new_antibody_btn, self.new_method_btn, self.from_library_btn,
                  self.update_btn, self.remove_btn):
            b.setEnabled(not ro)
        # Saving to the library changes only the workspace: allowed read-only.
        self.save_to_library_btn.setEnabled(self._current_record() is not None)
        if not ro:
            self._update_record_buttons()

    # ------------------------------------------------------------------
    # Commit plumbing
    # ------------------------------------------------------------------
    def _may_edit(self) -> bool:
        return self._project is not None and self._host is not None and \
            bool(self._host.lab_book_may_edit())

    def _snapshot(self):
        """Before a change: what to roll back to if its save fails."""
        return labbook.snapshot(self._project)

    def _commit(self, snap) -> bool:
        """Save the change made since snap; if it was not written, undo it
        in memory (the screen then matches the disk). True if saved."""
        if self._host.lab_book_committed():
            return True
        labbook.roll_back(self._project, snap)
        return False

    # ------------------------------------------------------------------
    # Blots & channels
    # ------------------------------------------------------------------
    def _reload_probe_list(self) -> None:
        rows = probe_rows(self._project)
        self._probe_rows = rows
        self.probe_list.blockSignals(True)
        self.probe_list.clear()
        select = 0
        for i, row in enumerate(rows):
            text = row["label"] + ("" if row["in_figure"] or row["missing"] else " — not in figure")
            if row["conflict"]:
                text += f" — conflict: {row['conflict']} records"
            if row["gel_conflict"]:
                text += f" — conflict: {row['gel_conflict']} gel links"
            item = QListWidgetItem(text)
            if row["conflict"] or row["gel_conflict"]:
                item.setForeground(QBrush(QColor("#dc2626")))
            elif row["missing"]:
                item.setForeground(QBrush(QColor("#9ca3af")))
            self.probe_list.addItem(item)
            if self._selected_probe == (row["blot_id"], row["channel_index"]):
                select = i
        self.probe_list.blockSignals(False)
        if rows:
            self.probe_list.setCurrentRow(select)
            self._show_probe(rows[select])
        else:
            self._selected_probe = None
            self.probe_title.setText("No blot yet: import a blot to describe it here.")
            self.probe_form.setEnabled(False)

    def _probe_row_locked(self) -> bool:
        """Missing rows and conflict rows are not editable."""
        row = self._current_probe_row()
        return bool(row and (row["missing"] or row["conflict"]))

    def _current_probe_row(self):
        i = self.probe_list.currentRow()
        rows = getattr(self, "_probe_rows", [])
        return rows[i] if 0 <= i < len(rows) else None

    def _on_probe_row(self, _i: int) -> None:
        row = self._current_probe_row()
        if row is not None:
            self._show_probe(row)

    def _show_probe(self, row) -> None:
        self._selected_probe = (row["blot_id"], row["channel_index"])
        lab_book = self._project.lab_book
        self.probe_form.setEnabled(True)
        self.probe_form.set_choices(lab_book.antibodies if lab_book else [],
                                    lab_book.methods if lab_book else [])
        records = labbook.find_probes(lab_book, row["blot_id"], row["channel_index"])
        conflict = len(records) > 1
        asset = self._project.assets.get(row["asset"]) if row["asset"] else None
        lines = labbook.acquisition_lines(getattr(asset, "acquisition_metadata", None))
        # A conflict row shows no record's values: none is picked silently.
        self.probe_form.set_probe(records[0] if len(records) == 1 else None, lines)
        self.probe_title.setText(row["label"] + (
            " — the blot or channel is no longer in the project; kept as recorded."
            if row["missing"] else ""))
        self.conflict_label.setText(self.conflict_message(row, records) if conflict else "")
        self.conflict_label.setVisible(conflict)
        self.resolve_btn.setVisible(conflict)
        self.resolve_btn.setEnabled(not self._read_only)
        self.probe_form.set_read_only(self._read_only or row["missing"] or conflict)
        self._show_gel_link(row)

    def _show_gel_link(self, row) -> None:
        """The gel box, and the plan's amounts in place of Amount loaded when
        the blot or channel is linked to an existing plan (decision 9)."""
        self.gel_box.show_row(self._project, row, self._read_only)
        link, _inherited = self.gel_box.link()
        gel = labbook.find_gel(self._project.lab_book, link.gel_id) if link is not None else None
        self.probe_form.set_amount_summary(
            labbook.amount_summary(gel, link.first_lane, link.last_lane)
            if gel is not None and link.last_lane <= len(gel.lanes) else None)

    def _on_gels_changed(self) -> None:
        """A plan changed on the Gels page: gel lists, ranges and amounts here,
        and the Notes and Attachments link lists, follow."""
        self._reload_probe_list()
        self.notes_page.reload()
        self.attachments_page.reload()

    def _on_gel_link(self, channel_index, gel_id, first: int, last: int) -> None:
        """Link (or unlink, gel_id None) the selected blot, or the channel
        given, to a gel's lanes (0, 0: the default range)."""
        row = self._current_probe_row()
        if row is None:
            return
        if not self._may_edit():
            self.gel_box.mark_unsaved()
            return
        snap = self._snapshot()
        try:
            changed = labbook.set_gel_link(
                self._project, row["blot_id"], channel_index, gel_id,
                first or None, last or None, timestamp_utc=_now())
        except (ValueError, KeyError, labbook.DuplicateKeyError) as e:
            labbook.roll_back(self._project, snap)
            QMessageBox.information(self, "Lab book", str(e))
            self._show_gel_link(row)
            return
        if changed and not self._commit(snap):
            self._show_gel_link(row)
            self.gel_box.mark_unsaved()
            return
        self._show_gel_link(row)
        self.gels_page.reload()

    def show_link_row(self, blot_id: str, channel_index: int | None) -> None:
        """Open Blots & channels on this blot or channel (the Legend tab's
        "Lab book ▸")."""
        self.pages.setCurrentWidget(self.probe_page)
        for i, row in enumerate(getattr(self, "_probe_rows", [])):
            if (row["blot_id"], row["channel_index"]) == (blot_id, channel_index):
                self.probe_list.setCurrentRow(i)
                return

    def _fill(self, *, legend: bool) -> None:
        """Fill the legend from the selected row's plan (legend=True) or the
        plan from the legend: previewed, the ticked rows applied as one logged
        entry, then saved; a failed save rolls back the plan and the legend.
        Never automatic."""
        row = self._current_probe_row()
        link, _inherited = self.gel_box.link()
        project = self._project
        gel = labbook.find_gel(project.lab_book, link.gel_id) if link is not None else None
        if row is None or gel is None or not self._may_edit():
            return
        first, last = link.first_lane, link.last_lane
        name = gel.name or gel.id
        stored = link.legend_rows
        if legend:
            preview = labbook.legend_fill_preview(project.panel.legend, gel, first, last, stored)
            others = labbook.links_differing_with(
                project, labbook.fill_legend_from_plan(project.panel.legend, gel, first, last,
                                                       preview.defaults(), stored), link)
            keys = self.run_fill_dialog(
                "Fill legend from loading plan",
                f"Copy {name}, lanes {first}–{last}, into the figure's legend. Lines not "
                "ticked stay as they are; left labels are never changed; the legend stays "
                "editable afterwards.",
                preview, others)
        else:
            preview = labbook.plan_fill_preview(gel, project.panel.legend, first, last, stored)
            keys = self.run_fill_dialog(
                "Fill loading plan from legend",
                f"Copy the figure's legend into {name}, lanes {first}–{last}. Lines not "
                "ticked, and the other lanes, stay as they are.",
                preview, [], reading=True)
        if not keys:
            return
        flush = getattr(self._host, "lab_book_flush_pending", None)
        if flush is not None:
            flush()                      # a pending gesture's entry comes first
        snap = labbook.snapshot(project, legend=legend)
        fill = labbook.fill_legend if legend else labbook.fill_plan
        try:
            changed = fill(project, link, keys, timestamp_utc=_now())
        except (ValueError, KeyError) as e:
            labbook.roll_back(project, snap)
            QMessageBox.information(self, "Lab book", str(e))
            return
        if changed:
            self._commit(snap)
            replaced = getattr(self._host, "lab_book_legend_replaced", None)
            if legend and replaced is not None:
                replaced()               # Legend tab and figure, saved or rolled back
        self._show_gel_link(row)
        self.gels_page.reload()

    def run_fill_dialog(self, title: str, intro: str, preview, others, *,
                        reading: bool = False) -> dict | None:
        """{key: row} of the ticked lines, or None (Cancel)."""
        dialog = FillDialog(title, intro, preview, others, self, reading=reading)
        return dialog.selected() if dialog.exec() == FillDialog.Accepted else None

    def _resolve_gel_conflict(self) -> None:
        """Remove one of a row's duplicate gel links, chosen by the user."""
        row = self._current_probe_row()
        if row is None or not row["gel_conflict"]:
            return
        lab_book = self._project.lab_book
        links = labbook.find_gel_links(lab_book, row["blot_id"], row["channel_index"])
        choices = [f"record {i}: {labbook.gel_link_summary(lab_book, link)}"
                   for i, link in enumerate(links, start=1)]
        position = self.pick_record_to_remove(row["label"], choices)
        if position is None or not self._may_edit():
            return
        snap = self._snapshot()
        labbook.remove_gel_link(self._project, row["blot_id"], row["channel_index"], position,
                                timestamp_utc=_now())
        self._commit(snap)
        self._reload_probe_list()
        self.gels_page.reload()
        self._apply_read_only()

    def conflict_message(self, row, records) -> str:
        lab_book = self._project.lab_book
        lines = [f"record {i}: {labbook.probe_summary(lab_book, r)}"
                 for i, r in enumerate(records, start=1)]
        return (f"{len(records)} records describe {row['label']}:\n" + "\n".join(lines)
                + "\n\nEdits to it are refused until you remove all but one. "
                "Nothing is repaired automatically.")

    def _on_probe_field(self, field: str, value) -> None:
        if self._selected_probe is None:
            return
        blot_id, channel_index = self._selected_probe
        records = labbook.find_probes(self._project.lab_book, blot_id, channel_index)
        if len(records) > 1:
            # Refused before asking the host: nothing to save either way.
            QMessageBox.warning(self, "Lab book", self.conflict_message(
                self._current_probe_row() or {"label": labbook.probe_key(blot_id, channel_index)},
                records))
            self.probe_form.mark_unsaved(field)
            return
        if not self._may_edit():
            self.probe_form.mark_unsaved(field)
            return
        snap = self._snapshot()
        changed = labbook.set_probe_field(self._project, blot_id, channel_index, field, value,
                                          timestamp_utc=_now())
        if not changed:
            self.probe_form.accept(field)
            return
        if not self._commit(snap):
            self.probe_form.mark_unsaved(field)
            return
        self.probe_form.accept(field)
        if field == "primary_antibody_id" and value:
            self._after_primary_chosen(blot_id, channel_index, value)

    def _resolve_conflict(self) -> None:
        """Remove one of a conflict row's records, chosen by the user."""
        row = self._current_probe_row()
        if row is None or not row["conflict"]:
            return
        records = labbook.find_probes(self._project.lab_book, row["blot_id"],
                                      row["channel_index"])
        lab_book = self._project.lab_book
        choices = [f"record {i}: {labbook.probe_summary(lab_book, r)}"
                   for i, r in enumerate(records, start=1)]
        position = self.pick_record_to_remove(row["label"], choices)
        if position is None or not self._may_edit():
            return
        snap = self._snapshot()
        labbook.remove_probe(self._project, row["blot_id"], row["channel_index"], position,
                             timestamp_utc=_now())
        self._commit(snap)
        self._reload_probe_list()
        self._apply_read_only()

    def _after_primary_chosen(self, blot_id, channel_index, antibody_id) -> None:
        record = labbook.find_record(self._project.lab_book, ANTIBODY, antibody_id)
        if record is None or not record.name.strip():
            return
        self._host.lab_book_add_antibody_suggestion(record.name)
        target = self._target(blot_id, channel_index)
        if target is not None and not (target.antibody_name or "").strip():
            self._host.lab_book_offer_antibody_name(blot_id, channel_index, record.name)

    def _target(self, blot_id, channel_index):
        blot = next((b for b in self._project.panel.blots if b.id == blot_id), None)
        if blot is None or channel_index is None:
            return blot
        return next((c for c in blot.channels if c.channel_index == channel_index), None)

    def _on_probe_library(self, field: str) -> None:
        """"From library…" in a picker: copy the entry, then pick it."""
        kind = ANTIBODY if PROBE_PICKERS[field] == ANTIBODY else METHOD
        method_kind = None if kind == ANTIBODY else PROBE_PICKERS[field]
        if self._read_only or not self._may_edit():
            return
        choice = self.pick_from_library((kind,), method_kind)
        if choice is None:
            return
        entry = self._library_entry(*choice)
        if entry is None:
            return
        snap = self._snapshot()
        record = labbook.copy_from_library(self._project, kind, entry, timestamp_utc=_now())
        if not self._commit(snap):
            self._reload_records()
            return
        self._reload_records()
        row = self._current_probe_row()
        if row is not None:
            self._show_probe(row)
        widget = self.probe_form._widgets[field]
        widget.setCurrentIndex(widget.findData(record.id))
        self.probe_form._emit(field)

    # ------------------------------------------------------------------
    # Antibodies & methods
    # ------------------------------------------------------------------
    def _library(self):
        library, _error = self._host.workspace.read_lab_library()
        return library

    def _library_entry(self, kind: str, entry_id: str):
        return labbook.find_record(self._library(), kind, entry_id)

    def _reload_records(self) -> None:
        lab_book = self._project.lab_book if self._project is not None else None
        library = self._library() if self._host is not None else None
        for kind, table in ((ANTIBODY, self.antibody_table), (METHOD, self.method_table)):
            records = (lab_book.antibodies if kind == ANTIBODY else lab_book.methods) \
                if lab_book is not None else []
            table.blockSignals(True)
            table.setRowCount(len(records))
            for row, r in enumerate(records):
                drift = labbook.record_drift(r, library, kind) if library is not None else None
                if kind == ANTIBODY:
                    cells = [r.name, r.kind, r.supplier, r.catalog_number, r.rrid or "",
                             DRIFT_TEXT.get(drift or "", "")]
                else:
                    cells = [r.name, r.kind, DRIFT_TEXT.get(drift or "", "")]
                for col, text in enumerate(cells):
                    item = QTableWidgetItem(text or "")
                    item.setData(Qt.UserRole, r.id)
                    if col == len(cells) - 1 and drift == "changed":
                        item.setBackground(QBrush(QColor("#fef3c7")))
                    table.setItem(row, col, item)
            table.clearSelection()
            table.blockSignals(False)
            table.resizeColumnsToContents()
        selected = self._selected_record
        self._selected_record = None
        if selected is not None:
            self.select_record(*selected)
        else:
            self.record_stack.setCurrentWidget(self.record_hint)
        self._apply_read_only()

    def select_record(self, kind: str, record_id: str) -> None:
        table = self.antibody_table if kind == ANTIBODY else self.method_table
        for row in range(table.rowCount()):
            if table.item(row, 0).data(Qt.UserRole) == record_id:
                table.selectRow(row)
                self._on_record_selected(kind)
                return
        self.record_stack.setCurrentWidget(self.record_hint)

    def _on_record_selected(self, kind: str) -> None:
        table = self.antibody_table if kind == ANTIBODY else self.method_table
        other = self.method_table if kind == ANTIBODY else self.antibody_table
        rows = table.selectionModel().selectedRows()
        if not rows:
            return
        other.blockSignals(True)
        other.clearSelection()
        other.blockSignals(False)
        record_id = table.item(rows[0].row(), 0).data(Qt.UserRole)
        self._selected_record = (kind, record_id)
        record = labbook.find_record(self._project.lab_book, kind, record_id)
        form = self.record_forms[kind]
        form.set_record(record)
        form.set_read_only(self._read_only)
        self.record_stack.setCurrentWidget(form)
        self._update_record_buttons()

    def _current_record(self):
        if self._selected_record is None or self._project is None:
            return None
        kind, record_id = self._selected_record
        return labbook.find_record(self._project.lab_book, kind, record_id)

    def _update_record_buttons(self) -> None:
        record = self._current_record()
        has_origin = record is not None and record.origin is not None
        self.save_to_library_btn.setEnabled(record is not None)
        if self._read_only:
            return
        self.update_btn.setEnabled(has_origin)
        self.remove_btn.setEnabled(record is not None)

    def _on_record_field(self, kind: str, field: str, value) -> None:
        if self._selected_record is None:
            return
        _kind, record_id = self._selected_record
        form = self.record_forms[kind]
        if not self._may_edit():
            form.mark_unsaved(field)
            return
        snap = self._snapshot()
        try:
            changed = labbook.change_record(self._project, kind, record_id, field, value,
                                            timestamp_utc=_now())
        except ValueError as e:
            QMessageBox.warning(self, "Lab book", str(e))
            return
        if changed and not self._commit(snap):
            form.mark_unsaved(field)
            return
        form.accept(field)
        self._reload_records()

    def _new_record(self, kind: str) -> None:
        if not self._may_edit():
            return
        snap = self._snapshot()
        record = labbook.add_record(self._project, kind, timestamp_utc=_now(),
                                    name="New antibody" if kind == ANTIBODY else "New method")
        if self._commit(snap):
            self._selected_record = (kind, record.id)
        self._reload_records()

    def _record_from_library(self) -> None:
        if not self._may_edit():
            return
        choice = self.pick_from_library((ANTIBODY, METHOD), None)
        if choice is None:
            return
        entry = self._library_entry(*choice)
        if entry is None:
            return
        snap = self._snapshot()
        record = labbook.copy_from_library(self._project, choice[0], entry, timestamp_utc=_now())
        if self._commit(snap):
            self._selected_record = (choice[0], record.id)
        self._reload_records()

    def _save_to_library(self) -> None:
        """Copy the selected record into the library: the workspace only, no
        project log."""
        record = self._current_record()
        if record is None:
            return
        kind = self._selected_record[0]
        library, error = self._host.workspace.read_lab_library()
        if error is not None:
            QMessageBox.warning(self, "Lab book library", f"{error}\n\nThe library was not changed.")
            return
        items = library.antibodies if kind == ANTIBODY else library.methods
        existing = (labbook.find_record(library, kind, record.origin.library_entry_id)
                    if record.origin is not None else None)
        mode = self.ask_save_mode(existing.name or existing.id) if existing is not None else "add"
        if mode == "cancel":
            return
        if mode == "replace":
            items[items.index(existing)] = labbook.replacing_library_entry(record, library, kind)
        else:
            items.append(labbook.library_copy(record, library, kind))
        self._host.workspace.save_lab_library(library)
        self.library_saved.emit()
        self._reload_records()

    def _update_from_library(self) -> None:
        record = self._current_record()
        if record is None or record.origin is None or not self._may_edit():
            return
        kind = self._selected_record[0]
        entry = self._library_entry(kind, record.origin.library_entry_id)
        if entry is None:
            QMessageBox.information(self, "Update from library",
                                    "This record's library entry is no longer in the library.")
            return
        differences = labbook.update_differences(record, entry)
        if differences and not self.confirm_update(differences):
            return
        snap = self._snapshot()
        if labbook.update_from_library(self._project, kind, record.id, entry,
                                       timestamp_utc=_now()):
            self._commit(snap)
        self._reload_records()

    def _remove_record(self) -> None:
        record = self._current_record()
        if record is None or not self._may_edit():
            return
        kind = self._selected_record[0]
        users = labbook.record_users(self._project, kind, record.id)
        if users:
            QMessageBox.information(
                self, "Cannot remove",
                f"“{record.name or record.id}” is used by: " + "; ".join(users)
                + ".\n\nChoose another record there first.")
            return
        if not self.confirm_remove(record.name or record.id):
            return
        snap = self._snapshot()
        labbook.remove_record(self._project, kind, record.id, timestamp_utc=_now())
        if self._commit(snap):
            self._selected_record = None
        self._reload_records()

    # ------------------------------------------------------------------
    # Dialogs (separate methods, so tests can answer them)
    # ------------------------------------------------------------------
    def pick_from_library(self, kinds, method_kind):
        library, error = self._host.workspace.read_lab_library()
        if error is not None:
            QMessageBox.warning(self, "Lab book library", error)
            return None
        dialog = LibraryPickDialog(library, kinds, method_kind, self)
        return dialog.choice() if dialog.exec() == QDialog.Accepted else None

    def confirm_update(self, differences) -> bool:
        return UpdatePreviewDialog(differences, self).exec() == QDialog.Accepted

    def ask_save_mode(self, entry_name: str) -> str:
        """"replace", "add" or "cancel"."""
        box = QMessageBox(self)
        box.setWindowTitle("Save to library")
        box.setText(f"This record came from the library entry “{entry_name}”.")
        replace = box.addButton("Replace it", QMessageBox.AcceptRole)
        add = box.addButton("Add as new", QMessageBox.ActionRole)
        box.addButton(QMessageBox.Cancel)
        box.exec()
        clicked = box.clickedButton()
        return "replace" if clicked is replace else "add" if clicked is add else "cancel"

    def pick_record_to_remove(self, label: str, choices: list[str]) -> int | None:
        """Position (from 0) of the record to remove, or None."""
        choice, ok = QInputDialog.getItem(
            self, "Remove a record", f"Which record of {label} should be removed?",
            choices, 0, False)
        return choices.index(choice) if ok and choice in choices else None

    def confirm_remove(self, name: str) -> bool:
        return QMessageBox.question(
            self, "Remove record",
            f"Remove “{name}” from this project's lab book? The removal is recorded in the log.",
        ) == QMessageBox.Yes
