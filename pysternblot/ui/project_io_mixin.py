# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, version 3 of the License.

from __future__ import annotations

from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout, QLabel,
    QListWidget, QListWidgetItem, QMenu, QMessageBox, QInputDialog,
    QPushButton, QVBoxLayout,
)
from PySide6.QtCore import Qt

from datetime import datetime, timezone, date
from pathlib import Path
import json, zipfile

import numpy as np

from .. import labbook, overlay_display
from ..models import (
    AssetEntry,
    AttachmentAsBlotError,
    Blot,
    OperationLogEntry,
    SaturationStats,
    check_attachment_isolation,
)
from ..image_utils import (
    JPEG_FILE,
    detect_lossy_jpeg,
    get_bit_depth,
    load_image_as_uint16,
    load_tiff_source,
    bridge_float_to_uint16,
    compute_saturation_stats,
)
from ..jsonsafe import finite_or_none
from ..logchain import append_log_entry
from ..physical_scale import native_crop_size, reconcile_reference_pixel_size
from ..migrations import ProjectFormatTooNewError
from ..storage import (
    DuplicateNirChannelError,
    ProjectReadOnlyError,
    check_nir_channel_indices,
    parse_iq800_metadata,
    parse_licor_metadata,
)

JPEG_BLOT_REFUSAL = ("JPEG is not accepted as a blot source; add it to the Lab book as an "
                     "attachment.")


def _blots_with_duplicate_channels(project) -> list:
    return [b for b in project.panel.blots if b.is_nir() and b.duplicate_channel_indices()]


def _channel_file_name(project, ch) -> str:
    asset = project.assets.get(ch.asset_sha256)
    src = getattr(asset, "original_source_path", None) if asset is not None else None
    return Path(src).name if src else f"asset {ch.asset_sha256[:12]}"


def _duplicate_channels_in_project_message(project, blots) -> str:
    lines = [f"Project \u201c{project.project.name}\u201d has NIR blots with two channels "
             f"of the same number:", ""]
    for b in blots:
        dups = ", ".join(f"Ch{i + 1}" for i in b.duplicate_channel_indices())
        lines.append(f"\u2022 {b.display_name or b.id}: {dups} used more than once")
        for ch in b.channels:
            lines.append(f"      Ch{ch.channel_index + 1}: {_channel_file_name(project, ch)}")
    lines += [
        "",
        "Only the first of these channels can be selected and edited, and the "
        "other's figure row shows its whole, uncropped image.",
        "",
        "Renumber channels: number them Ch1, Ch2, \u2026 in file order "
        "(logged; previews are rebuilt).",
        "Leave as is: change nothing.",
    ]
    return "\n".join(lines)


def _duplicate_channel_message(e: DuplicateNirChannelError) -> str:
    def describe(path, scan):
        if scan:
            return f"{path.name}  (Scan number {scan})"
        return f"{path.name}  (no Scan number: taken as Ch{e.channel_index + 1} by file order)"

    return (
        f"These two files would both be channel Ch{e.channel_index + 1}:\n\n"
        f"  {describe(e.first_path, e.first_scan)}\n"
        f"  {describe(e.second_path, e.second_scan)}\n\n"
        f"Choose two different scans of the acquisition (for example Scan number "
        f"1/2 and 2/2). Nothing was imported."
    )


# bit_depth == 32 is this codebase's sentinel for "float source" (see
# image_utils.get_bit_depth) -- any float16/float32 TIFF, after float16 is
# promoted to float32 in memory. Never a genuine 32-bit integer format.
def _assess_asset_on_import(
    dest_path, bit_depth: int,
) -> tuple[SaturationStats, dict | None, "np.ndarray | None"]:
    """
    Compute saturation stats for a freshly-imported asset, routing on
    whether the source is float.

    Returns (saturation, float_display_scale, bridged_uint16):
    - Non-float sources: saturation is the normal, fully-assessed result;
      float_display_scale and bridged_uint16 are both None.
    - Float sources: the bridged (display-only) uint16 array has a pixel at
      65535 by construction and must never be tested for saturation -- so
      saturation is computed from the true float array instead, and always
      comes back not-assessable. float_display_scale records how the bridge
      was built (see bridge_float_to_uint16). bridged_uint16 is returned so
      the caller can derive default display levels from it without a
      second, redundant bridge computation.
    """
    if bit_depth == 32:
        arr, source_dtype = load_tiff_source(dest_path)
        finite = arr[np.isfinite(arr)]
        max_value = float(finite.max()) if finite.size else 0.0
        saturation = SaturationStats(
            max_value=max_value,
            total_pixels=int(arr.size),
            assessable=False,
        )
        bridged, scale_info = bridge_float_to_uint16(arr, source_dtype)
        return saturation, scale_info, bridged

    saturation = compute_saturation_stats(load_image_as_uint16(dest_path), bit_depth)
    return saturation, None, None


class _ProjectIOMixin:
    def _plain_log_value(self, value):
        # Non-finite floats become None here, at the source: the log chain
        # hashes this value as-is (logchain.canonical_payload), and project.json
        # stores NaN/Infinity as null, so a NaN logged as NaN would no longer
        # match its hash after a save and reload.
        if hasattr(value, "model_dump"):
            return finite_or_none(value.model_dump())

        try:
            json.dumps(value)
            return finite_or_none(value)
        except TypeError:
            return str(value)

    # ------------------------------------------------------------------
    # Gesture commit (pysternblot/ui/gesture_commit.py)
    # ------------------------------------------------------------------

    def _flush_gesture(self) -> None:
        """Commit any pending continuous-control change (one log entry and
        one save) before proceeding. A no-op when nothing is pending, when
        there is no committer (e.g. test hosts) or while it is committing."""
        committer = getattr(self, "_gesture_committer", None)
        if committer is not None and not committer.is_flushing:
            committer.flush()

    def _save_project(self):
        """Every UI-initiated save goes through here: the pending gesture is
        committed first, so project.json never holds a value its operation
        log does not record. Returns the saved path.

        In read-only mode, or once another window has taken over this
        project's edit lock, nothing is written; the project.json path is
        still returned."""
        self._flush_gesture()
        project = self.current_project
        if project is not None and not self._may_write(project):
            return self.workspace.projects_dir / project.project.id / "project.json"
        return self._guarded_save(project)

    # ------------------------------------------------------------------
    # Edit lock and read-only mode (project_lock.py, docs/guide/library.md)
    # ------------------------------------------------------------------

    def _is_read_only(self, project=None) -> bool:
        project = self.current_project if project is None else project
        workspace = getattr(self, "workspace", None)
        return project is not None and project.project.id in getattr(
            workspace, "read_only_ids", ())

    def _may_write(self, project) -> bool:
        """False (with the matching notice) if a save or log entry for
        project must be skipped: it is open read-only, or our edit lock was
        taken over by another window, which switches this one to read-only."""
        if project is None:
            return False
        if self._is_read_only(project):
            self._notify_change_not_saved()
            return False
        pid = project.project.id
        held = getattr(self.workspace, "held_locks", {})
        if pid in held and not self.workspace.still_holds_lock(pid):
            self.workspace.held_locks.pop(pid, None)
            self._set_read_only(project, True)
            self._read_only_notice_shown = True      # this message says it
            QMessageBox.warning(
                self, "Project opened elsewhere",
                "Another PysternBlot took over editing this project; "
                "your last change was not saved.\n\n"
                "This window is now read-only. Reopen the project to edit it again.",
            )
            return False
        return True

    def _guarded_save(self, project):
        """workspace.save_project, with a refusal shown instead of raised."""
        try:
            return self.workspace.save_project(project)
        except (ProjectReadOnlyError, ProjectFormatTooNewError) as e:
            QMessageBox.warning(self, "Project not saved", str(e))
            return self.workspace.projects_dir / project.project.id / "project.json"

    def _notify_change_not_saved(self) -> None:
        """Once per read-only opening: say that changes are not saved."""
        if getattr(self, "_read_only_notice_shown", False):
            return
        self._read_only_notice_shown = True
        text = "This project is open read-only: changes are not saved."
        self.statusBar().showMessage(text, 10000)
        QMessageBox.information(self, "Read-only", text)

    def _refuse_if_read_only(self, action: str = "change this project") -> bool:
        """For actions that would write (imports, exports): True, after
        saying so, if the current project is open read-only."""
        if not self._is_read_only():
            return False
        QMessageBox.information(
            self, "Read-only",
            f"This project is open read-only, so you cannot {action}. "
            "Exports and imports are recorded in the project's log.",
        )
        return True

    def _set_read_only(self, project, read_only: bool) -> None:
        pid = project.project.id
        if read_only:
            self.workspace.read_only_ids.add(pid)
        else:
            self.workspace.read_only_ids.discard(pid)
        self._read_only_notice_shown = False
        self._update_read_only_indicator()
        live = getattr(self, "_live_link", None)
        if live is not None:
            live.read_only_changed(project, read_only)

    def _update_read_only_indicator(self) -> None:
        read_only = self._is_read_only()
        banner = getattr(self, "read_only_banner", None)
        if banner is not None:
            if read_only:
                holder = getattr(self, "_read_only_holder", None)
                who = f" ({holder.describe()})" if holder is not None else ""
                banner.setText(
                    "Read-only: this project is open in another PysternBlot"
                    f"{who}. Changes are not saved."
                )
            banner.setVisible(read_only)
        lab_book_tab = getattr(self, "lab_book_tab", None)
        if lab_book_tab is not None:
            lab_book_tab.set_read_only(read_only)
        legend_tab = getattr(self, "legend_tab", None)
        if legend_tab is not None:
            legend_tab.set_read_only(read_only)
        self.setWindowTitle("Pystern Blot — read-only" if read_only else "Pystern Blot")

    def _ask_lock_choice(self, holder) -> str:
        """"read_only" (default), "anyway" or "cancel"."""
        who = holder.describe() if holder is not None else "an unknown PysternBlot"
        msg = QMessageBox(self)
        msg.setIcon(QMessageBox.Warning)
        msg.setWindowTitle("Project already open")
        msg.setText(
            f"This project is being edited in another PysternBlot:\n{who}\n\n"
            "Opening it for editing in both could lose changes."
        )
        read_only = msg.addButton("Open read-only", QMessageBox.AcceptRole)
        anyway = msg.addButton("Open anyway", QMessageBox.DestructiveRole)
        msg.addButton(QMessageBox.Cancel)
        msg.setDefaultButton(read_only)
        msg.exec()
        clicked = msg.clickedButton()
        if clicked is read_only:
            return "read_only"
        if clicked is anyway:
            return "anyway"
        return "cancel"

    def _begin_editing(self, project) -> bool:
        """Take project's edit lock before it becomes the current project.
        If another window holds it, ask: read-only / open anyway / cancel.
        False on cancel (the current project then stays open). On success
        the previous project's lock is released."""
        pid = project.project.id
        previous = self.current_project
        self.workspace.project_dir(pid).mkdir(parents=True, exist_ok=True)
        self._read_only_holder = None
        result = self.workspace.acquire_lock(pid)
        read_only = False
        if not result.acquired:
            choice = self._ask_lock_choice(result.holder)
            if choice == "cancel":
                return False
            if choice == "anyway":
                self.workspace.force_lock(pid)
            else:
                read_only = True
                self._read_only_holder = result.holder
        if previous is not None and previous.project.id != pid:
            self.workspace.release_lock(previous.project.id)
            self.workspace.read_only_ids.discard(previous.project.id)
        self.current_project = project
        self._set_read_only(project, read_only)
        update_send = getattr(self, "_update_send_state", None)
        if update_send is not None:
            update_send()      # Send to Pyblication: only for the --project project
        warn_canvas = getattr(self, "_warn_unrecognized_canvas", None)
        if warn_canvas is not None:
            warn_canvas(project)
        if not read_only:
            self._initialize_overlay_displays(project)
        return True

    # ------------------------------------------------------------------
    # The membrane overlay's own display settings (overlay_display.py)
    # ------------------------------------------------------------------

    def _initialize_overlay_display(self, project, blot, *, note: str,
                                    reset_alpha: bool = True) -> bool:
        """Set blot.display.overlay_* from the overlay's automatic levels and
        overlay_alpha to 1.0 (with Multiply, alpha only caps how dark the
        markers get), then log one overlay_display_initialized entry whose
        old and new values hold the four fields and overlay_alpha. With
        reset_alpha=False (first edit after a read-only open) the alpha is
        kept and recorded unchanged. False (nothing changed) if the overlay
        cannot be read."""
        values = overlay_display.auto_display(project, blot, self.workspace.root)
        if values is None:
            return False
        display = blot.display
        old = {**overlay_display.record(display), "overlay_alpha": display.overlay_alpha}
        new = {**values, "overlay_alpha": 1.0 if reset_alpha else display.overlay_alpha}
        for field, value in new.items():
            setattr(display, field, value)
        self.log_operation(
            "overlay_display_initialized",
            target_type="blot",
            target_id=blot.id,
            asset_sha256=blot.asset_sha256,
            field="display.overlay_display",
            old_value=old,
            new_value=new,
            note=note,
        )
        self._sync_alpha_controls(blot)
        return True

    def _sync_alpha_controls(self, blot) -> None:
        """Show blot's overlay alpha on the Alpha slider and label, if blot is
        the active blot (signals blocked: nothing logged)."""
        slider = getattr(self, "alpha_slider", None)
        get_active = getattr(self, "_get_active_blot", None)
        if slider is None or get_active is None or get_active() is not blot:
            return
        percent = round(float(blot.display.overlay_alpha) * 100)
        slider.blockSignals(True)
        slider.setValue(percent)
        slider.blockSignals(False)
        self.alpha_value_lbl.setText(str(percent))

    def _initialize_overlay_displays(self, project) -> None:
        """Opening a project made before overlays had their own display
        settings: initialise them for every blot with an overlay (one log
        entry per blot, system-initiated), then save once. Not called in
        read-only mode (rendering then uses the automatic values unsaved)."""
        changed = False
        for blot in project.panel.blots:
            if blot.overlay_asset_sha256 and not overlay_display.is_initialised(blot.display):
                changed |= self._initialize_overlay_display(
                    project, blot,
                    note=("Initialised automatically on opening a project made before "
                          "the overlay had its own display settings."))
        if changed:
            self._save_project()

    def _end_editing(self) -> None:
        """Quitting: release every edit lock this window holds."""
        self.workspace.release_all_locks()

    def _commit_gesture(self, project, key, old_value, new_value, log_kwargs) -> None:
        """GestureCommitter callback: one log entry (start -> final value) and
        one raw save, into the project the gesture belongs to. The entry's
        timestamp is the commit time, i.e. the end of the gesture, by design."""
        if project is None:
            return
        operation, target_type, target_id, field, _channel = key
        if old_value == new_value and old_value is not None:
            return  # gesture returned to its start: nothing to log or save
        if not self._may_write(project):
            return
        current = self.current_project
        self.current_project = project
        try:
            self.log_operation(
                operation,
                target_type=target_type,
                target_id=target_id,
                field=field,
                old_value=old_value,
                new_value=new_value,
                **log_kwargs,
            )
            self._guarded_save(project)  # raw save: the commit itself
        finally:
            self.current_project = current

    def log_operation(
        self,
        operation: str,
        *,
        target_type: str | None = None,
        target_id: str | None = None,
        asset_sha256: str | None = None,
        field: str | None = None,
        old_value=None,
        new_value=None,
        note: str | None = None,
    ):
        if not self.current_project:
            return

        # Any other operation first commits a pending gesture, which keeps the
        # log in the order things happened (reentrancy-guarded in the committer).
        self._flush_gesture()

        if old_value == new_value and old_value is not None:
            return

        if self._is_read_only():
            self._notify_change_not_saved()
            return

        append_log_entry(
            self.current_project,
            OperationLogEntry(
                timestamp_utc=datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
                operation=operation,
                target_type=target_type,
                target_id=target_id,
                asset_sha256=asset_sha256,
                field=field,
                old_value=self._plain_log_value(old_value),
                new_value=self._plain_log_value(new_value),
                note=note,
            ),
        )

    # ------------------------------------------------------------------
    # NIR blots with duplicate channel numbers (projects written before imports refused them)
    # ------------------------------------------------------------------
    def _ask_renumber_channels(self, text: str) -> bool:
        """Warning with "Renumber channels" / "Leave as is"; True = renumber."""
        msg = QMessageBox(self)
        msg.setIcon(QMessageBox.Warning)
        msg.setWindowTitle("NIR channels with the same number")
        msg.setText(text)
        renumber = msg.addButton("Renumber channels", QMessageBox.AcceptRole)
        leave = msg.addButton("Leave as is", QMessageBox.RejectRole)
        msg.setDefaultButton(leave)
        msg.exec()
        return msg.clickedButton() is renumber

    def _handle_duplicate_nir_channels(self, project, *, regenerate_previews: bool = False) -> bool:
        """If any NIR blot of project has duplicate channel_index values, warn
        and offer to renumber them. Nothing changes unless the user chooses
        "Renumber channels"; then each affected blot is renumbered in file
        order, logged (nir_channels_renumbered, old -> new channel list), and
        the project is saved. Returns True if it was renumbered.

        regenerate_previews: rebuild the renumbered blots' crop previews here
        (a project that is not being opened); an opened project's previews
        are rebuilt by the open's full refresh."""
        blots = _blots_with_duplicate_channels(project)
        if not blots or self._is_read_only(project):
            return False
        if not self._ask_renumber_channels(_duplicate_channels_in_project_message(project, blots)):
            return False

        current = self.current_project
        self.current_project = project          # log_operation writes to the current project
        try:
            for b in blots:
                files = ", ".join(_channel_file_name(project, ch) for ch in b.channels)
                old, new = b.renumber_channels_in_file_order()
                self.log_operation(
                    "nir_channels_renumbered",
                    target_type="blot",
                    target_id=b.id,
                    asset_sha256=b.asset_sha256,
                    field="channels.channel_index",
                    old_value=old,
                    new_value=new,
                    note=f"Duplicate NIR channel numbers renumbered in file order: {files}.",
                )
                # Lab-book records keyed by channel_index follow their
                # channels, in the same gesture (one entry, only if any),
                # at the renumbering's own time.
                labbook.remap_channel_links(
                    project, b.id, old, new,
                    timestamp_utc=project.operation_log[-1].timestamp_utc)
            if self._may_write(project):
                self._guarded_save(project)
        finally:
            self.current_project = current

        if regenerate_previews:
            for b in blots:
                for ch in b.channels:
                    try:
                        self.workspace.ensure_blot_crop_preview(
                            b, project.panel, channel_index=ch.channel_index, project=project)
                    except Exception as e:
                        print(f"[preview] failed for {b.id} ch{ch.channel_index}: {e}")
        return True

    def open_project(self):
        self._flush_gesture()
        path, _ = QFileDialog.getOpenFileName(self, "Open project.json", "", "JSON (*.json)")
        if not path:
            return
        try:
            project = self.workspace.load_project(path)
            if not self._begin_editing(project):
                return
            self._handle_duplicate_nir_channels(self.current_project)
            self._sync_controls_from_project()
            self.legend_tab.bind(self.current_project, self._get_legend_suggestions, self._add_legend_suggestion)
            getattr(self, "_bind_lab_book", lambda: None)()   # MainWindow (_LabBookMixin)
            # Must stay regenerate="all": crop previews are cached at
            # assets/<sha256>/preview_crop_<blot.id>[_ch<n>].tif, a key with no project
            # id, so two projects using the same image with the same blot id share one
            # file. Opening or switching a project must regenerate every preview;
            # never narrow this scope.
            self.refresh_previews(fit_figure=True, fit_original=True)
            self._refresh_overlay_ladder_ui()
            self.refresh_library()
            QMessageBox.information(self, "Loaded", path)
        except Exception as e:
            QMessageBox.critical(self, "Error", str(e))

    def new_project(self):
        self._flush_gesture()
        name, ok = QInputDialog.getText(self, "New Project", "Project name:")
        if not ok or not name.strip():
            return
        try:
            proj_path = self.workspace.create_new_project(name.strip())
            if not self._begin_editing(self.workspace.load_project(str(proj_path))):
                return
            self._sync_controls_from_project()
            self.legend_tab.bind(self.current_project, self._get_legend_suggestions, self._add_legend_suggestion)
            getattr(self, "_bind_lab_book", lambda: None)()   # MainWindow (_LabBookMixin)
            # Must stay regenerate="all": crop previews are cached at
            # assets/<sha256>/preview_crop_<blot.id>[_ch<n>].tif, a key with no project
            # id, so two projects using the same image with the same blot id share one
            # file. Opening or switching a project must regenerate every preview;
            # never narrow this scope.
            self.refresh_previews(fit_figure=True, fit_original=True)
            self._refresh_overlay_ladder_ui()
            self.refresh_library()
            QMessageBox.information(self, "Created", f"Project created:\n{proj_path}")
        except Exception as e:
            QMessageBox.critical(self, "Error", str(e))

    def _check_jpeg_and_8bit(self, path: str) -> bool:
        # JPEG never reaches the canvas: it enters only as a lab-book attachment.
        """Run JPEG rejection and 8-bit acknowledgement gate. Returns True to proceed, False to abort."""
        detected = detect_lossy_jpeg(path)
        if detected is not None:
            if detected == JPEG_FILE:
                container = ""
                remedy = (
                    "Please re-export your scan as a TIFF from the scanner software."
                )
            else:
                container = (
                    "This file is a TIFF, but its pixels are JPEG-compressed "
                    "inside the TIFF container, so it carries the same JPEG "
                    "losses.\n\n"
                )
                remedy = (
                    "Please re-export your scan from the scanner software as an "
                    "uncompressed (or LZW/Deflate) TIFF."
                )
            QMessageBox.critical(
                self,
                "Format not supported",
                JPEG_BLOT_REFUSAL + "\n\n"
                f"Detected: {detected}.\n\n"
                + container
                + "JPEG is a lossy format: pixel values are altered by compression "
                "artefacts, making intensity measurements unreliable. Scanner "
                "software also typically applies auto-contrast and gamma correction "
                "before JPEG export, introducing additional unknown transformations.\n\n"
                "Many journals explicitly prohibit JPEG source images for western "
                "blot figures. "
                + remedy,
            )
            return False

        if get_bit_depth(path) == 8:
            msg = QMessageBox(self)
            msg.setIcon(QMessageBox.Warning)
            msg.setWindowTitle("8-bit image — reduced dynamic range")
            msg.setText(
                "This image has 8-bit depth (256 grey levels).\n\n"
                "16-bit is recommended for western blot figures. 8-bit images have "
                "limited dynamic range and your scanner may have applied "
                "auto-contrast or gamma correction prior to export, introducing "
                "unknown non-linear transformations.\n\n"
                "Warning: 8-bit images should not be used for quantification "
                "purposes. If quantification is intended, please acquire or request "
                "a 16-bit source image.\n\n"
                "You may proceed, but this limitation will be recorded in the "
                "integrity report and flagged on export."
            )
            proceed_btn = msg.addButton("I understand, proceed", QMessageBox.AcceptRole)
            msg.addButton("Cancel", QMessageBox.RejectRole)
            msg.exec()
            # Fail closed: only an explicit "proceed" continues (Cancel, Esc,
            # closing the window or no button at all abort the import).
            if msg.clickedButton() is not proceed_btn:
                return False

        return True

    def _attach_new_blot(self, new_blot: Blot) -> None:
        """Append a freshly imported blot, update the panel's reference pixel
        size (which may rescale crop_template, logged), then record the blot's
        crop size in its own native pixels."""
        project = self.current_project
        project.panel.blots.append(new_blot)
        try:
            check_attachment_isolation(project)
        except AttachmentAsBlotError:
            project.panel.blots.remove(new_blot)
            raise
        project.panel.layout.order.append(new_blot.id)
        reconcile_reference_pixel_size(project)
        native_w, native_h = native_crop_size(project, new_blot)
        new_blot.crop.w = native_w
        new_blot.crop.h = native_h

    def _log_iq800_metadata(self, sha: str, meta: dict) -> None:
        if meta.get("instrument") == "Amersham ImageQuant 800":
            self.log_operation(
                "iq800_metadata_parsed",
                target_type="asset",
                target_id=sha,
                asset_sha256=sha,
                field="acquisition_metadata",
                old_value=None,
                new_value=meta,
            )

    def import_blot(self):
        self._flush_gesture()
        if self._refuse_if_read_only("import images into it"):
            return
        if not self.current_project:
            QMessageBox.information(
                self,
                "No project",
                "Create or open a project first (New Project… or Open Project…)."
            )
            return

        path, _ = QFileDialog.getOpenFileName(
            self,
            "Import blot",
            "",
            "Images (*.tif *.tiff *.png)"
        )
        if not path:
            return

        if not self._check_jpeg_and_8bit(path):
            return

        bit_depth = get_bit_depth(path)
        levels_black = 0
        levels_white = 255 if bit_depth == 8 else 65535

        try:
            digest, dest = self.workspace.import_asset(path)

            saturation, float_display_scale, bridged = _assess_asset_on_import(dest, bit_depth)

            if bridged is not None:
                # Float source: the default display range comes from
                # percentiles of the bridged (display-only) array, not from
                # a fixed 0..65535 span that has no relationship to this
                # source's actual values. This is an adjustable display
                # parameter, not a change to the stored data.
                levels_black = int(round(float(np.percentile(bridged, 0.1))))
                levels_white = int(round(float(np.percentile(bridged, 99.9))))
                if levels_white <= levels_black:
                    levels_white = levels_black + 1

            acquisition_meta = parse_licor_metadata(dest) or parse_iq800_metadata(dest)

            self.current_project.assets[digest] = AssetEntry(
                sha256=digest,
                stored_original_path=str(dest),
                original_source_path=str(path),
                stored_preview_path=None,
                saturation=saturation,
                float_display_scale=float_display_scale,
                acquisition_metadata=(acquisition_meta or None),
            )
            self._log_iq800_metadata(digest, acquisition_meta)
            self.log_operation(
                "saturation_assessed",
                target_type="asset",
                target_id=digest,
                asset_sha256=digest,
                field="saturation",
                old_value=None,
                new_value=saturation.model_dump(),
            )

            blot_id = f"blot_{len(self.current_project.panel.blots) + 1:02d}"

            new_blot_dict = {
                "id": blot_id,
                "asset_sha256": digest,
                "overlay_asset_sha256": None,
                "crop": {"x": 50, "y": 50,
                         "w": self.current_project.panel.crop_template.w,
                         "h": self.current_project.panel.crop_template.h,
                         "mode": "absolute"},
                "ladder": {
                    "lane_index": 0,
                    "marker_set_id": "ms_default",
                    "calibration_points": [
                        {"y_px": 50, "kda": 55},
                        {"y_px": 120, "kda": 36}
                    ],
                    "show_ticks": True
                },
                "protein_label": {"text": "Protein", "align": "center", "font_size_pt": None,},
                "display": {
                    "invert": True,
                    "gamma": 1.0,
                    "auto_contrast": True,
                    "overlay_alpha": 1.0,
                    "overlay_visible": True,
                    "rotation_deg": 0.0,
                    "levels_black": levels_black,
                    "levels_white": levels_white,
                    "levels_gamma": 1.0,
                },
            }

            new_blot = Blot.model_validate(new_blot_dict)

            self._attach_new_blot(new_blot)
            self.log_operation(
                "blot_imported",
                target_type="blot",
                target_id=blot_id,
                asset_sha256=digest,
                field="panel.blots",
                old_value=None,
                new_value={
                    "blot_id": blot_id,
                    "asset_sha256": digest,
                    "source_path": str(path),
                },
            )
            self.active_blot_id = blot_id
            self._sync_controls_from_project()
            self._populate_prov_blot_combo()
            self._update_prov_label()

            self._save_project()

            QMessageBox.information(
                self,
                "Imported",
                f"Copied to:\n{dest}\n\nAttached to project as {blot_id}"
            )

            self.refresh_previews(fit_figure=True, fit_original=True)   # new blot

        except Exception as e:
            QMessageBox.critical(self, "Error", str(e))

    def _on_import_nir_blot(self):
        self._flush_gesture()
        if self._refuse_if_read_only("import images into it"):
            return
        if not self.current_project:
            QMessageBox.information(
                self,
                "No project",
                "Create or open a project first (New Project… or Open Project…).",
            )
            return

        from .nir_import_dialog import NirImportDialog
        dialog = NirImportDialog(self)
        if dialog.exec() != QDialog.Accepted:
            return

        file_paths = [dialog.channel1_path]
        if dialog.channel2_path is not None:
            file_paths.append(dialog.channel2_path)

        # Two files that would be the same channel (same Typhoon "Scan
        # number", or a file without one taking the other's position) are
        # refused before anything is copied, stored or logged.
        try:
            check_nir_channel_indices(file_paths)
        except DuplicateNirChannelError as e:
            QMessageBox.warning(self, "Same NIR channel twice", _duplicate_channel_message(e))
            return

        # JPEG rejection for each channel file
        for fp in file_paths:
            if not self._check_jpeg_and_8bit(str(fp)):
                return

        bit_depth = get_bit_depth(str(file_paths[0]))
        levels_white = 255 if bit_depth == 8 else 65535

        try:
            # Register assets (import_nir_blot_typhoon also imports but doesn't add to project.assets)
            imported_assets: dict = {}
            for fp in file_paths:
                digest, dest = self.workspace.import_asset(str(fp))
                imported_assets[digest] = (fp, dest)

            channels, acq_meta = self.workspace.import_nir_blot_typhoon(file_paths, self.current_project)

            for ch in channels:
                ch.display.invert = True

            if bit_depth == 8:
                for ch in channels:
                    ch.display.levels_white = 255

            for ch in channels:
                # acq_meta already carries LI-COR tags merged in by
                # import_nir_blot_typhoon() (parse_licor_metadata, gated on
                # the Make tag) alongside any Typhoon .inf sidecar data.
                acq_meta_val = acq_meta.get(ch.asset_sha256) or None
                if ch.asset_sha256 not in self.current_project.assets:
                    fp, dest = imported_assets[ch.asset_sha256]
                    ch_bit_depth = get_bit_depth(str(fp))
                    saturation, float_display_scale, bridged = _assess_asset_on_import(
                        dest, ch_bit_depth,
                    )

                    if bridged is not None:
                        # Float channel: per-channel default display range
                        # from percentiles of this channel's own bridged
                        # array — the blot-level bit_depth==8 branch above
                        # only ever covers the uint8 case, per channel.
                        ch_black = int(round(float(np.percentile(bridged, 0.1))))
                        ch_white = int(round(float(np.percentile(bridged, 99.9))))
                        if ch_white <= ch_black:
                            ch_white = ch_black + 1
                        ch.display.levels_black = ch_black
                        ch.display.levels_white = ch_white

                    self.current_project.assets[ch.asset_sha256] = AssetEntry(
                        sha256=ch.asset_sha256,
                        stored_original_path=str(dest),
                        original_source_path=str(fp),
                        stored_preview_path=None,
                        acquisition_metadata=acq_meta_val,
                        saturation=saturation,
                        float_display_scale=float_display_scale,
                    )
                    self.log_operation(
                        "saturation_assessed",
                        target_type="asset",
                        target_id=ch.asset_sha256,
                        asset_sha256=ch.asset_sha256,
                        field="saturation",
                        old_value=None,
                        new_value=saturation.model_dump(),
                    )
                elif acq_meta_val and not self.current_project.assets[ch.asset_sha256].acquisition_metadata:
                    # Dedup hit on re-import: populate metadata if not yet captured.
                    self.current_project.assets[ch.asset_sha256].acquisition_metadata = acq_meta_val

            blot_id = f"blot_{len(self.current_project.panel.blots) + 1:02d}"

            new_blot = Blot.model_validate({
                "id": blot_id,
                "modality": "nir_fluorescence",
                "channels": [ch.model_dump() for ch in channels],
                "asset_sha256": channels[0].asset_sha256,
                "crop": {
                    "x": 50, "y": 50,
                    "w": self.current_project.panel.crop_template.w,
                    "h": self.current_project.panel.crop_template.h,
                    "mode": "absolute",
                },
                "ladder": {
                    "lane_index": 0,
                    "marker_set_id": "ms_default",
                    "calibration_points": [
                        {"y_px": 50, "kda": 55},
                        {"y_px": 120, "kda": 36},
                    ],
                    "show_ticks": True,
                },
                "protein_label": {"text": "Protein", "align": "center", "font_size_pt": None},
                "display": {
                    "invert": False,
                    "gamma": 1.0,
                    "auto_contrast": True,
                    "overlay_alpha": 1.0,
                    "overlay_visible": True,
                    "rotation_deg": 0.0,
                    "levels_black": 0,
                    "levels_white": levels_white,
                    "levels_gamma": 1.0,
                },
                "included_in_final": True,
            })

            self._attach_new_blot(new_blot)

            self.log_operation(
                "nir_blot_imported",
                target_type="blot",
                target_id=blot_id,
                note=f"{len(file_paths)} channel(s) imported",
            )

            self._save_project()

            self.active_blot_id = blot_id
            # The channel selector (rebuilt by the sync) selects the blot's
            # lowest channel_index; no reset needed here.
            self._sync_controls_from_project()
            self.refresh_previews(fit_figure=True, fit_original=True)   # new blot

            channel_info = "\n".join(
                f"  Ch{c.channel_index + 1}: {c.wavelength_nm}nm {c.filter_name or ''}"
                for c in channels
            )
            QMessageBox.information(
                self,
                "NIR blot imported",
                f"NIR blot imported: {len(channels)} channel(s)\n{channel_info}",
            )

        except Exception as e:
            QMessageBox.critical(self, "Error", str(e))

    def import_membrane(self):
        self._flush_gesture()
        if self._refuse_if_read_only("import images into it"):
            return
        if not self.current_project or not self.current_project.panel.blots:
            QMessageBox.information(
                self,
                "No blot to attach membrane",
                "Create/open a project and import a blot first."
            )
            return

        path, _ = QFileDialog.getOpenFileName(
            self,
            "Import membrane (overlay)",
            "",
            "Images (*.tif *.tiff *.png)"
        )
        if not path:
            return

        if not self._check_jpeg_and_8bit(path):
            return

        try:
            digest, dest = self.workspace.import_asset(path)

            blot = self._get_active_blot()
            if blot is None:
                raise RuntimeError("No active blot available.")
            old_overlay = blot.overlay_asset_sha256
            blot.overlay_asset_sha256 = digest
            lab_book = self.current_project.lab_book
            if (lab_book is not None and digest not in self.current_project.assets
                    and any(a.sha256 == digest for a in lab_book.attachments)):
                # The same bytes are also a lab-book attachment: register them
                # as a source, which they now are (a JPEG never gets here).
                self.current_project.assets[digest] = AssetEntry(
                    sha256=digest, stored_original_path=str(dest),
                    original_source_path=str(path))
            try:
                check_attachment_isolation(self.current_project)
            except AttachmentAsBlotError:
                blot.overlay_asset_sha256 = old_overlay
                raise

            # Record the overlay's pixel size (ImageQuant 800 only), so a
            # mismatch with the blot's can be flagged. The overlay itself is
            # drawn unscaled, assumed aligned with its blot.
            overlay_meta = parse_iq800_metadata(dest)
            if overlay_meta:
                entry = self.current_project.assets.get(digest)
                if entry is None:
                    self.current_project.assets[digest] = AssetEntry(
                        sha256=digest,
                        stored_original_path=str(dest),
                        original_source_path=str(path),
                        acquisition_metadata=overlay_meta,
                    )
                    self._log_iq800_metadata(digest, overlay_meta)
                elif not entry.acquisition_metadata:
                    entry.acquisition_metadata = overlay_meta
                    self._log_iq800_metadata(digest, overlay_meta)
            self.log_operation(
                "overlay_imported",
                target_type="blot",
                target_id=blot.id,
                asset_sha256=blot.asset_sha256,
                field="overlay_asset_sha256",
                old_value=old_overlay,
                new_value=digest,
                note=f"Overlay source: {path}",
            )

            # The overlay's own display, from its own intensities (logged).
            self._initialize_overlay_display(
                self.current_project, blot, note="Automatic levels at overlay import.")

            # Optional: force overlay visible immediately
            blot.display.overlay_visible = True

            self._save_project()
            self.refresh_previews()
            self.refresh_library()

            QMessageBox.information(
                self,
                "Membrane imported",
                f"Copied to:\n{dest}\n\nLinked as overlay to blot: {getattr(blot, 'id', 'blot_01')}"
            )

        except Exception as e:
            QMessageBox.critical(self, "Error", str(e))

    def _on_library_context_menu(self, pos):
        row = self.library_table.rowAt(pos.y())
        if row < 0:
            return

        menu = QMenu(self)
        open_action = menu.addAction("Open")
        rename_action = menu.addAction("Rename…")
        archive_action = menu.addAction("Archive…")

        action = menu.exec(self.library_table.viewport().mapToGlobal(pos))

        if action == open_action:
            self._open_project_from_library(row, 0)
        elif action == rename_action:
            self._rename_project_from_library(row)
        elif action == archive_action:
            self._archive_project_from_library(row)

    def _archive_project_from_library(self, row: int):
        self._flush_gesture()
        path_item = self.library_table.item(row, 5)
        if path_item is None:
            return
        path = path_item.text().strip()
        try:
            self.workspace.set_project_archived(path, True)
            self.refresh_library()
        except Exception as e:
            QMessageBox.critical(self, "Error archiving project", str(e))

    def _open_archive_manager(self):
        self._flush_gesture()
        dialog = QDialog(self)
        dialog.setWindowTitle("Manage Archives")
        dialog.setMinimumSize(560, 380)

        layout = QVBoxLayout(dialog)

        columns_layout = QHBoxLayout()

        left_layout = QVBoxLayout()
        left_layout.addWidget(QLabel("Active projects"))
        active_list = QListWidget()
        active_list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        left_layout.addWidget(active_list)
        columns_layout.addLayout(left_layout)

        center_layout = QVBoxLayout()
        center_layout.addStretch(1)
        to_archive_btn = QPushButton("→")
        to_archive_btn.setFixedWidth(32)
        from_archive_btn = QPushButton("←")
        from_archive_btn.setFixedWidth(32)
        center_layout.addWidget(to_archive_btn)
        center_layout.addWidget(from_archive_btn)
        center_layout.addStretch(1)
        columns_layout.addLayout(center_layout)

        right_layout = QVBoxLayout()
        right_layout.addWidget(QLabel("Archived projects"))
        archived_list = QListWidget()
        archived_list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        right_layout.addWidget(archived_list)
        columns_layout.addLayout(right_layout)

        layout.addLayout(columns_layout)

        btn_box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btn_box.accepted.connect(dialog.accept)
        btn_box.rejected.connect(dialog.reject)
        layout.addWidget(btn_box)

        projects_root = self.workspace.projects_dir
        if projects_root.exists():
            for proj_json in sorted(projects_root.glob("*/project.json")):
                try:
                    p = self.workspace.load_project(str(proj_json))
                    item = QListWidgetItem(p.project.name)
                    item.setData(Qt.UserRole, str(proj_json))
                    if p.project.is_archived:
                        archived_list.addItem(item)
                    else:
                        active_list.addItem(item)
                except Exception:
                    pass

        def _move_to_archived():
            for item in active_list.selectedItems():
                active_list.takeItem(active_list.row(item))
                archived_list.addItem(item)

        def _move_to_active():
            for item in archived_list.selectedItems():
                archived_list.takeItem(archived_list.row(item))
                active_list.addItem(item)

        to_archive_btn.clicked.connect(_move_to_archived)
        from_archive_btn.clicked.connect(_move_to_active)

        if dialog.exec() != QDialog.Accepted:
            return

        for i in range(active_list.count()):
            item = active_list.item(i)
            path = item.data(Qt.UserRole)
            try:
                self.workspace.set_project_archived(path, False)
            except Exception as e:
                QMessageBox.critical(self, "Error", str(e))

        for i in range(archived_list.count()):
            item = archived_list.item(i)
            path = item.data(Qt.UserRole)
            try:
                self.workspace.set_project_archived(path, True)
            except Exception as e:
                QMessageBox.critical(self, "Error", str(e))

        self.refresh_library()

    def _rename_project_from_library(self, row: int):
        self._flush_gesture()
        path_item = self.library_table.item(row, 5)
        name_item = self.library_table.item(row, 0)
        if path_item is None or name_item is None:
            return

        path = path_item.text().strip()
        old_name = name_item.text().strip()

        new_name, ok = QInputDialog.getText(self, "Rename Project", "New name:", text=old_name)
        if not ok or not new_name.strip() or new_name.strip() == old_name:
            return

        try:
            project = self.workspace.load_project(path)
            self.workspace.rename_project(project, new_name.strip())

            if self.current_project and self.current_project.project.id == project.project.id:
                self.current_project.project.name = new_name.strip()
                self._sync_controls_from_project()

            self.refresh_library()
        except Exception as e:
            QMessageBox.critical(self, "Error renaming project", str(e))

    def _first_blot(self):
        if not self.current_project or not self.current_project.panel.blots:
            return None
        return self.current_project.panel.blots[0]

    def export_library(self):
        self._flush_gesture()
        projects_root = self.workspace.projects_dir
        if not projects_root.exists():
            QMessageBox.information(self, "No projects", "No projects found in workspace.")
            return

        project_entries = []
        for proj_json in sorted(projects_root.glob("*/project.json")):
            try:
                p = self.workspace.load_project(str(proj_json))
                project_entries.append({
                    "id": p.project.id,
                    "name": p.project.name,
                    "n_blots": len(p.panel.blots),
                })
            except Exception:
                pass

        if not project_entries:
            QMessageBox.information(self, "No projects", "No valid projects found in workspace.")
            return

        dialog = QDialog(self)
        dialog.setWindowTitle("Export Library Archive")
        dialog.resize(520, 420)

        dlg_layout = QVBoxLayout(dialog)
        dlg_layout.addWidget(QLabel("Select projects to include in the archive:"))

        list_widget = QListWidget()
        list_widget.setSelectionMode(QListWidget.NoSelection)

        for entry in project_entries:
            item = QListWidgetItem(f"{entry['name']}\n{entry['id']}  ·  {entry['n_blots']} blots")
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked)
            item.setData(Qt.UserRole, entry["id"])
            list_widget.addItem(item)

        dlg_layout.addWidget(list_widget)

        def _set_all(state):
            for i in range(list_widget.count()):
                list_widget.item(i).setCheckState(state)

        sel_row = QHBoxLayout()
        sel_all_btn = QPushButton("Select All")
        desel_all_btn = QPushButton("Deselect All")
        sel_all_btn.clicked.connect(lambda: _set_all(Qt.Checked))
        desel_all_btn.clicked.connect(lambda: _set_all(Qt.Unchecked))
        sel_row.addWidget(sel_all_btn)
        sel_row.addWidget(desel_all_btn)
        sel_row.addStretch(1)
        dlg_layout.addLayout(sel_row)

        btn_box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btn_box.button(QDialogButtonBox.Ok).setText("Export…")
        btn_box.accepted.connect(dialog.accept)
        btn_box.rejected.connect(dialog.reject)
        dlg_layout.addWidget(btn_box)

        if dialog.exec() != QDialog.Accepted:
            return

        selected_ids = [
            list_widget.item(i).data(Qt.UserRole)
            for i in range(list_widget.count())
            if list_widget.item(i).checkState() == Qt.Checked
        ]

        if not selected_ids:
            QMessageBox.information(self, "Nothing selected", "Please select at least one project.")
            return

        default_name = f"PysternBlot_export_{date.today().strftime('%Y%m%d')}.pbarchive"
        dest_path, _ = QFileDialog.getSaveFileName(
            self, "Save Archive", default_name, "Pystern Blot Archive (*.pbarchive)"
        )
        if not dest_path:
            return

        try:
            from .. import __version__
            self.workspace.export_archive(selected_ids, Path(dest_path), __version__)

            with zipfile.ZipFile(dest_path, "r") as zf:
                manifest = json.loads(zf.read("pbarchive/manifest.json"))
            n_assets = len(manifest.get("asset_sha256s", []))

            QMessageBox.information(
                self,
                "Archive saved",
                f"Archive saved: {Path(dest_path).name}\n"
                f"{len(selected_ids)} projects, {n_assets} assets",
            )
        except Exception as e:
            QMessageBox.critical(self, "Export failed", str(e))

    def import_library(self):
        self._flush_gesture()
        src_path, _ = QFileDialog.getOpenFileName(
            self, "Open Archive", "", "Pystern Blot Archive (*.pbarchive)"
        )
        if not src_path:
            return

        try:
            from .. import __version__
            result = self.workspace.import_archive(Path(src_path), __version__)

            lines = [
                f"Imported: {len(result.imported_project_ids)} projects, "
                f"{result.imported_asset_count} assets",
                f"Skipped (already exist): {len(result.skipped_project_ids)} projects, "
                f"{result.skipped_asset_count} assets",
            ]

            if result.project_integrity_verified:
                lines.append("Project integrity verified.")
            elif result.archive_format_version == 1:
                lines.append("Archive predates project integrity verification (format v1).")

            if result.integrity_errors:
                lines.append("")
                lines.append("Integrity warnings:")
                for err in result.integrity_errors:
                    lines.append(f"  • {err}")

            icon = (
                QMessageBox.Warning if result.integrity_errors else QMessageBox.Information
            )
            msg = QMessageBox(self)
            msg.setIcon(icon)
            msg.setWindowTitle("Import complete")
            msg.setText("\n".join(lines))
            msg.exec()

            # Projects from older versions can hold NIR blots with duplicate
            # channel numbers: offer to renumber each one (nothing changes
            # without that choice).
            for project_id in result.imported_project_ids:
                pj = self.workspace.projects_dir / project_id / "project.json"
                try:
                    imported = self.workspace.load_project(str(pj))
                except Exception:
                    continue
                self._handle_duplicate_nir_channels(imported, regenerate_previews=True)

            if result.imported_project_ids:
                self.refresh_library()

        except Exception as e:
            QMessageBox.critical(self, "Import failed", str(e))
