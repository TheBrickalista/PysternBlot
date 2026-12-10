# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, version 3 of the License.

from __future__ import annotations
from PySide6.QtWidgets import QApplication, QMessageBox
from .paths import default_workspace  # also importable as pysternblot.app.default_workspace
from .storage import Workspace
from .ui.color_scheme import apply_color_scheme
from .ui.main_window import MainWindow

LAUNCH_DIALOG_TITLE = "Opened from Pyblication"


def run(
    project_id: str | None = None,
    export_to: str | None = None,
    export_to_error: str | None = None,
    **live,
):
    """live: the live-link options main.check_live_options returns
    (preview_to, link, canvas, launch_error, canvas_error)."""
    app = QApplication([])
    apply_color_scheme(app)  # before any window, dialog or splash
    app.setOrganizationName("IRCAN")
    app.setApplicationName("PysternBlot")
    ws = Workspace(default_workspace())
    ws.ensure()
    win = MainWindow(ws)
    win.show()
    apply_launch_options(win, project_id, export_to, export_to_error, **live)
    win.maybe_prompt_and_check_updates()
    app.exec()


def apply_launch_options(
    win: MainWindow,
    project_id: str | None = None,
    export_to: str | None = None,
    export_to_error: str | None = None,
    *,
    preview_to: str | None = None,
    link: str | None = None,
    canvas=None,
    launch_error: str | None = None,
    canvas_error: str | None = None,
) -> None:
    """--project opens the project; a valid --export-to adds Keep this
    version, enabled only while that project is open (so it stays disabled
    if the project was not found). Options that were ignored are explained
    once, in one dialog. Then, in this order: the --canvas request (asked
    once if it differs from the project's canvas; a request that could not
    be applied goes to the status bar), and the live link (--preview-to and
    --link: socket server and first preview)."""
    if project_id:
        win.open_project_by_id(project_id)
    linked = bool(export_to and project_id)
    if linked:
        win.enable_keep(project_id, export_to)
    errors = [e for e in ((None if linked else export_to_error), launch_error) if e]
    if errors:
        QMessageBox.warning(win, LAUNCH_DIALOG_TITLE, "\n\n".join(errors))
    if not linked:
        return
    if canvas_error:
        win.note_canvas_request_error(canvas_error)
    elif canvas is not None:
        win.offer_requested_canvas(canvas)
    if preview_to and link:
        win.start_live_link(preview_to, link)
