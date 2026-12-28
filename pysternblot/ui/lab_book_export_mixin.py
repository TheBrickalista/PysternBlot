# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, version 3 of the License.

"""The lab book's exports (Export… → Methods and lab book): the Methods
table (CSV and DOCX), the experiment sheet (PDF) and the lab book files
(notebook/ folder). Each refuses in read-only mode, logs every file it
wrote as export_generated with its SHA-256 (_log_export), then saves.
The writing itself is Qt-free (lab_book_exports) except the sheet's
drawing (experiment_sheet)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from PySide6.QtWidgets import QDialog, QFileDialog, QMessageBox

from .. import __version__
from ..experiment_sheet import write_experiment_sheet_pdf
from ..lab_book_exports import (
    NOTEBOOK,
    notebook_folder,
    write_lab_book_files,
    write_methods_table,
)
from .experiment_sheet_dialog import ExperimentSheetDialog

FIELD = "lab_book"
NOT_LOGGED = ("These files were written but are not recorded in the project's log; "
              "you can remove them:")


def failure_text(error: Exception, not_logged: list[Path]) -> str:
    text = f"Export failed:\n{error}"
    if not_logged:
        text += "\n\n" + NOT_LOGGED + "\n" + "\n".join(str(p) for p in not_logged)
    return text
NO_LAB_BOOK = "This project has no lab book. Fill in the Lab book tab first."


class _LabBookExportMixin:

    def _lab_book_export_ready(self, title: str) -> bool:
        if self._refuse_if_read_only("export from it"):
            return False
        self._flush_gesture()
        if not self.current_project:
            QMessageBox.information(self, "No project", "Create or open a project first.")
            return False
        if self.current_project.lab_book is None:
            QMessageBox.information(self, title, NO_LAB_BOOK)
            return False
        return True

    def _lab_book_base(self) -> str:
        meta = self.current_project.project
        base = meta.name.strip() or meta.id
        return "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in base)

    def _log_and_save(self, written: list[tuple[Path, str]], logged: list[Path],
                      extra: dict | None = None) -> None:
        """Log each written file (appended to `logged` once recorded), then
        save."""
        pid = self.current_project.project.id
        for path, fmt in written:
            self._log_export(str(path), fmt=fmt, field=FIELD, target_id=pid, extra=extra)
            logged.append(path)
        self._save_project()

    def _export_failed(self, title: str, error: Exception, written: list[Path],
                       logged: list[Path]) -> None:
        """The error, and the files this export wrote that the log does not
        record, so they can be removed."""
        left = [p for p in written if p not in logged and Path(p).exists()]
        QMessageBox.critical(self, title, failure_text(error, left))

    # ------------------------------------------------------------------
    # Methods table

    def methods_table_paths(self, folder: str | Path) -> tuple[Path, Path]:
        base = Path(folder) / f"{self._lab_book_base()}_methods_table"
        return base.with_suffix(".csv"), base.with_suffix(".docx")

    def export_methods_table(self):
        if not self._lab_book_export_ready("Methods table"):
            return
        folder = QFileDialog.getExistingDirectory(self, "Choose folder for the Methods table")
        if not folder:
            return
        existing = [p for p in self.methods_table_paths(folder) if p.exists()]
        if existing and QMessageBox.question(
                self, "Replace files?",
                "These files already exist in the folder and will be replaced:\n\n"
                + "\n".join(p.name for p in existing) + "\n\nReplace them?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        self._run_methods_table_export(folder)

    def _run_methods_table_export(self, folder: str | Path) -> list[Path] | None:
        csv_path, docx_path = self.methods_table_paths(folder)
        written: list[tuple[Path, str]] = []
        logged: list[Path] = []
        try:
            table = write_methods_table(self.current_project, csv_path, docx_path, written)
            self._log_and_save(written, logged)
        except OSError as e:
            self._export_failed("Methods table", e, [p for p, _f in written], logged)
            return None
        text = f"Exported:\n{csv_path}\n{docx_path}"
        if table.left_out:
            text += "\n\nNot in the table:\n" + "\n".join(table.left_out)
        QMessageBox.information(self, "Methods table", text)
        return [csv_path, docx_path]

    # ------------------------------------------------------------------
    # Experiment sheet

    def export_experiment_sheet(self):
        if not self._lab_book_export_ready("Experiment sheet"):
            return
        dialog = ExperimentSheetDialog(self, f"{self._lab_book_base()}_experiment_sheet.pdf")
        if dialog.exec() != QDialog.Accepted or not dialog.path():
            return
        path = Path(dialog.path())
        if path.exists() and QMessageBox.question(
                self, "Replace file?", f"{path.name} already exists and will be replaced.\n\n"
                "Replace it?", QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No) != QMessageBox.Yes:
            return
        self._run_experiment_sheet_export(path, dialog.include_notes())

    def _run_experiment_sheet_export(self, path: str | Path, include_notes: bool,
                                     exported_utc: str | None = None) -> int | None:
        exported_utc = exported_utc or datetime.now(UTC).replace(microsecond=0).isoformat()
        path = Path(path)
        before = path.stat().st_mtime_ns if path.exists() else None
        logged: list[Path] = []
        try:
            pages = write_experiment_sheet_pdf(path, self.current_project, version=__version__,
                                               exported_utc=exported_utc,
                                               include_notes=include_notes,
                                               workspace=self.workspace)
            self._log_and_save([(path, "experiment_sheet_pdf")], logged,
                               extra={"include_notes": include_notes})
        except (OSError, ValueError) as e:
            # A PDF this export began is listed too (it may be incomplete);
            # a file it never touched is not.
            touched = path.exists() and (before is None or path.stat().st_mtime_ns != before)
            self._export_failed("Experiment sheet", e, [path] if touched else [], logged)
            return None
        QMessageBox.information(self, "Experiment sheet", f"Exported ({pages} pages):\n{path}")
        return pages

    # ------------------------------------------------------------------
    # Lab book files

    def export_lab_book_files(self):
        if not self._lab_book_export_ready("Lab book files"):
            return
        parent = QFileDialog.getExistingDirectory(self, "Choose folder for the lab book files")
        if not parent:
            return
        folder = notebook_folder(parent, datetime.now())
        if folder.name != NOTEBOOK and QMessageBox.question(
                self, "Lab book files",
                f"{NOTEBOOK}/ in this folder already holds files from another export.\n\n"
                f"Write to {folder.name}/ instead? Nothing is deleted or overwritten.",
                QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Yes) != QMessageBox.Yes:
            return
        self._run_lab_book_files_export(folder)

    def _run_lab_book_files_export(self, folder: str | Path) -> list[Path] | None:
        missing: list[str] = []
        written: list[tuple[Path, str]] = []
        logged: list[Path] = []
        try:
            write_lab_book_files(folder, self.current_project, written,
                                 workspace=self.workspace, missing=missing)
            self._log_and_save(written, logged)
        except OSError as e:
            self._export_failed("Lab book files", e, [p for p, _f in written], logged)
            return None
        text = f"Exported {len(written)} files to:\n{folder}"
        if missing:
            text += ("\n\nAttachments missing from the workspace, not copied:\n"
                     + "\n".join(missing))
        QMessageBox.information(self, "Lab book files", text)
        return [p for p, _fmt in written]
