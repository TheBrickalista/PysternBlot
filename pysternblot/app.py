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
from .ui.main_window import MainWindow

def run(
    project_id: str | None = None,
    export_to: str | None = None,
    export_to_error: str | None = None,
):
    app = QApplication([])
    app.setOrganizationName("IRCAN")
    app.setApplicationName("PysternBlot")
    ws = Workspace(default_workspace())
    ws.ensure()
    win = MainWindow(ws)
    win.show()
    apply_launch_options(win, project_id, export_to, export_to_error)
    win.maybe_prompt_and_check_updates()
    app.exec()


def apply_launch_options(
    win: MainWindow,
    project_id: str | None = None,
    export_to: str | None = None,
    export_to_error: str | None = None,
) -> None:
    """--project opens the project; a valid --export-to adds Send to
    Pyblication, enabled only while that project is open (so it stays
    disabled if the project was not found); an invalid one is explained once."""
    if project_id:
        win.open_project_by_id(project_id)
    if export_to and project_id:
        win.enable_send_to_pyblication(project_id, export_to)
    elif export_to_error:
        QMessageBox.warning(win, "Send to Pyblication", export_to_error)
