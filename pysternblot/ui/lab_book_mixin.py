# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, version 3 of the License.

"""MainWindow's side of the Lab book tab (ui/lab_book_tab.py): the host it
calls before and after each change, and the Preferences library editor's
guard against losing unsaved edits."""

from __future__ import annotations

from datetime import UTC, datetime

from PySide6.QtWidgets import QMessageBox

from .. import labbook, legend_order
from ..migrations import ProjectFormatTooNewError
from ..storage import ProjectReadOnlyError
from .lab_book_tab import LabBookTab
from .lab_library_editor import LabLibraryEditor


class _LabBookMixin:
    # ------------------------------------------------------------------
    # Building and binding
    # ------------------------------------------------------------------
    def _build_lab_book(self) -> tuple[LabBookTab, LabLibraryEditor]:
        self.lab_book_tab = LabBookTab()
        self.lab_library_editor = LabLibraryEditor(self.workspace)
        # Library changes (either side) refresh the tab's library badges.
        self.lab_library_editor.library_changed.connect(self._refresh_lab_book_if_bound)
        self.lab_book_tab.library_saved.connect(self._on_library_saved_from_tab)
        # The composer's "Author: …" line follows Preferences at once.
        self.lab_library_editor.author_changed.connect(self.lab_book_tab.notes_page.refresh_author)
        return self.lab_book_tab, self.lab_library_editor

    def _bind_lab_book(self) -> None:
        tab = getattr(self, "lab_book_tab", None)
        if tab is not None:
            tab.bind(self.current_project, self)
            tab.set_read_only(self._is_read_only())
        self._refresh_legend_plan_warning()

    def _refresh_lab_book_if_bound(self) -> None:
        tab = getattr(self, "lab_book_tab", None)
        if tab is not None and self.current_project is not None:
            tab.reload()

    def _on_library_saved_from_tab(self) -> None:
        editor = getattr(self, "lab_library_editor", None)
        # Only a clean editor follows the file at once; one with edits keeps
        # them (its Save re-reads the file and changes only its own entry).
        if editor is not None and not editor.has_unsaved_changes():
            editor.reload()

    def _on_tab_changed_for_lab_book(self, index: int) -> None:
        """Leaving Preferences with unsaved library edits asks first (Cancel
        goes back); showing the Lab book tab reloads it from the project."""
        previous = getattr(self, "_lab_book_prev_tab", None)
        self._lab_book_prev_tab = index
        prefs = getattr(self, "_preferences_tab", None)
        editor = getattr(self, "lab_library_editor", None)
        leaving_prefs = (prefs is not None and editor is not None and previous is not None
                         and self.tabs.widget(previous) is prefs
                         and self.tabs.widget(index) is not prefs)
        if leaving_prefs and not editor.confirm_leave():
            self._lab_book_prev_tab = previous
            self.tabs.blockSignals(True)
            self.tabs.setCurrentIndex(previous)
            self.tabs.blockSignals(False)
            return
        if self.tabs.widget(index) is getattr(self, "lab_book_tab", None):
            self._refresh_lab_book_if_bound()
        if self.tabs.widget(index) is getattr(self, "legend_tab", None):
            self._refresh_legend_plan_warning()

    # ------------------------------------------------------------------
    # Plan <-> legend
    # ------------------------------------------------------------------
    def _refresh_legend_plan_warning(self) -> None:
        """The Legend tab's strip: shown only when a linked row's plan
        differs from the legend or covers another lane count."""
        legend_tab = getattr(self, "legend_tab", None)
        if legend_tab is None:
            return
        project = self.current_project
        warning = labbook.legend_plan_warning(project) if project is not None else None
        self._legend_plan_link = warning[1] if warning else None
        legend_tab.set_plan_warning(warning[0] if warning else None)

    def _on_legend_plan_warning_clicked(self) -> None:
        """"Lab book ▸": Blots & channels, on the row the warning names."""
        link = getattr(self, "_legend_plan_link", None)
        tab = getattr(self, "lab_book_tab", None)
        if tab is None:
            return
        self.tabs.setCurrentWidget(tab)
        if link is not None:
            tab.show_link_row(link.blot_id, link.channel_index)

    # ------------------------------------------------------------------
    # Host interface of LabBookTab
    # ------------------------------------------------------------------
    def lab_book_may_edit(self) -> bool:
        if self.current_project is None:
            return False
        return not self._refuse_if_read_only("edit its lab book")

    def lab_book_committed(self) -> bool:
        """Save after a lab-book change, as _save_project does (pending
        gesture first, same refusals and messages). True only if project.json
        was written: False in read-only mode, once the edit lock was lost
        (the window is then read-only), or when the save was refused. The tab
        then rolls the change back in memory."""
        self._flush_gesture()
        project = self.current_project
        if project is None or not self._may_write(project):
            return False
        try:
            self.workspace.save_project(project)
        except (ProjectReadOnlyError, ProjectFormatTooNewError) as e:
            QMessageBox.warning(self, "Project not saved", str(e))
            return False
        self._refresh_legend_plan_warning()
        return True

    def lab_book_flush_pending(self) -> None:
        """Before a fill: commit a pending gesture, so its entry comes first."""
        self._flush_gesture()

    def lab_book_legend_replaced(self) -> None:
        """After a legend fill, saved or rolled back: the Legend tab shows
        panel.legend as it now is (reload_from_project also resets its
        baseline, so the fill is not logged again as legend edits), the
        figure follows, and so does the plan warning."""
        self.legend_tab.reload_from_project()
        self._refresh_final_only(fit=True)
        self._refresh_legend_plan_warning()

    def _on_legend_rows_reordered(self, zone: str, src: int, dst: int) -> None:
        """A Legend tab move: one legend_rows_reordered entry (stored lab-book
        rows follow in it), then a save; a failed save rolls the order, the
        stored rows and the entry back. The Legend tab, the figure, the plan
        warning and the Lab book then show the project as it is."""
        project = self.current_project
        if project is None or self._refuse_if_read_only("reorder its legend rows"):
            return
        self._flush_gesture()
        snap = labbook.snapshot(project, legend=True)
        result = legend_order.reorder_legend_rows(
            project, zone, src, dst,
            timestamp_utc=datetime.now(UTC).replace(microsecond=0).isoformat())
        if result is None:
            return
        if not self.lab_book_committed():
            labbook.roll_back(project, snap)
            result = None
        self.legend_tab.reload_from_project()
        if result is not None:
            self.legend_tab.show_move_result(zone, dst, result.notes,
                                             focus="up" if dst < src else "down")
        self._refresh_final_only(fit=True)
        self._refresh_legend_plan_warning()
        self.lab_book_tab.reload()

    def lab_book_legend_suggestions(self) -> list[str]:
        """The Legend tab's menu list (lane values and category names)."""
        return self._get_legend_suggestions()

    def lab_book_add_legend_suggestion(self, text: str) -> None:
        self._add_legend_suggestion(text)

    def lab_book_marker_sets(self) -> list[tuple[str, str]]:
        """(id, name) of the marker sets a ladder lane can name: the
        project's, then the library's not already listed."""
        out, seen = [], set()
        project_sets = self.current_project.marker_sets if self.current_project else []
        library = getattr(self, "marker_set_library", None)
        for m in (*project_sets, *(library.items if library is not None else [])):
            if m.id not in seen:
                seen.add(m.id)
                out.append((m.id, m.name))
        return out

    def lab_book_add_antibody_suggestion(self, name: str) -> None:
        self._add_antibody_name_suggestion(name)

    def lab_book_offer_antibody_name(self, blot_id: str, channel_index, name: str) -> None:
        """Offer (never impose) the antibody's name as the blot's or
        channel's antibody name, when it has none. Accepting logs the usual
        antibody_name_changed."""
        project = self.current_project
        blot = next((b for b in project.panel.blots if b.id == blot_id), None)
        if blot is None:
            return
        target = blot if channel_index is None else next(
            (c for c in blot.channels if c.channel_index == channel_index), None)
        if target is None or (target.antibody_name or "").strip():
            return
        where = "this blot" if channel_index is None else f"channel {channel_index}"
        if QMessageBox.question(
                self, "Antibody name",
                f"{where.capitalize()} has no antibody name. Use “{name}”?",
        ) != QMessageBox.Yes:
            return
        if channel_index is None:
            asset, note = blot.asset_sha256, None
        else:
            asset, note = target.asset_sha256, f"NIR channel {channel_index} (Ch{channel_index + 1})."
        target.antibody_name = name
        self.log_operation(
            "antibody_name_changed",
            target_type="blot",
            target_id=blot.id,
            asset_sha256=asset,
            note=note,
            field="antibody_name",
            old_value="",
            new_value=name,
        )
        self._save_project()
        active = self._get_active_blot() if hasattr(self, "_get_active_blot") else None
        if active is not None and active.id == blot.id and \
                self._get_active_channel_or_blot() is target:
            self.antibody_name_combo.setEditText(name)
