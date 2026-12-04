# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only

"""
Every Legend tab edit is logged (ui/legend_tab.py, MainWindow._on_legend_changed):

  - mode: legend_mode_changed; row count: legend_rows_resized (old and new
    rows); a row's text, cells, cell count or group numbers:
    legend_row_changed (old and new row), once per committed edit (a pick,
    editing finished or focus out), never per keystroke;
  - a row's font: legend_row_font_size_changed, one entry per gesture of the
    spin box (the gesture committer);
  - each entry is chained and saved; nothing is logged in read-only mode.
"""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from _canvas_fixtures import qapp_instance, rich_window

from pysternblot.logchain import verify_log_chain


@pytest.fixture(scope="session")
def qapp():
    return qapp_instance()


@pytest.fixture
def legend(qapp, tmp_path):
    win, saved = rich_window(tmp_path)
    win.open_project_at(str(win.workspace.projects_dir / saved.project.id / "project.json"))
    project = win.current_project
    yield win, project, win.legend_tab
    win.close()


def _legend_ops(project):
    return [e for e in project.operation_log if e.operation.startswith("legend_")]


def _saved(win, project):
    return win.workspace.load_project(
        str(win.workspace.projects_dir / project.project.id / "project.json"))


def test_mode(legend):
    win, project, tab = legend
    tab.mode_combo.setCurrentIndex(tab.mode_combo.findData("dna"))
    (entry,) = _legend_ops(project)
    assert (entry.operation, entry.field) == ("legend_mode_changed", "panel.legend.mode")
    assert (entry.old_value, entry.new_value) == ("protein", "dna")
    assert entry.target_type == "project" and entry.target_id == project.project.id
    assert _legend_ops(_saved(win, project))[-1].entry_hash == entry.entry_hash


def test_row_count(legend):
    _win, project, tab = legend
    old_rows = [r.model_dump(mode="json") for r in project.panel.legend.upper_rows]
    tab.upper_spin.setValue(3)
    tab.lower_spin.setValue(1)
    upper, lower = _legend_ops(project)
    assert (upper.operation, upper.field) == ("legend_rows_resized", "panel.legend.upper_rows")
    assert upper.old_value == old_rows and len(upper.new_value) == 3
    assert upper.new_value[:2] == old_rows
    assert (lower.field, lower.old_value, len(lower.new_value)) == ("panel.legend.lower_rows", [], 1)


def test_cell_text_logs_once_per_commit_never_per_keystroke(legend):
    _win, project, tab = legend
    row = tab._upper_row_widgets[0]
    combo = row._cell_combos[0]
    old = project.panel.legend.upper_rows[0].model_dump(mode="json")
    for text in ("V", "Ve", "Veh", "Vehicle"):              # typing
        combo.setEditText(text)
    assert _legend_ops(project) == []
    combo.lineEdit().editingFinished.emit()                 # Return or focus out
    combo.lineEdit().editingFinished.emit()                 # a second focus out: no change
    (entry,) = _legend_ops(project)
    assert (entry.operation, entry.field) == ("legend_row_changed", "panel.legend.upper_rows[0]")
    assert entry.old_value == old
    assert entry.new_value == {**old, "cells": ["Vehicle", "Drug"]}


def test_left_text_cell_count_and_groups(legend):
    _win, project, tab = legend
    row = tab._upper_row_widgets[1]
    row.left_combo.setEditText("Time")
    row.left_combo.lineEdit().editingFinished.emit()
    row.n_cells.setValue(5)
    row._cell_group_spins[4].setValue(3)
    entries = _legend_ops(project)
    assert [e.field for e in entries] == ["panel.legend.upper_rows[1]"] * 3
    assert entries[0].new_value["left"] == "Time"
    assert entries[1].old_value["cells"] == ["a", "b", "c", "d"]
    assert entries[1].new_value["cells"] == ["a", "b", "c", "d", ""]
    assert entries[2].old_value["cell_groups"][4] == 0
    assert entries[2].new_value["cell_groups"][4] == 3
    assert verify_log_chain(project).status == "ok"


def test_font_size_is_one_entry_per_gesture(legend):
    win, project, tab = legend
    spin = tab._upper_row_widgets[1].font_size_spin
    before = project.panel.legend.upper_rows[1].font_size_pt
    for value in (11.0, 11.5, 12.0, 12.5):
        spin.setValue(value)
    assert project.panel.legend.upper_rows[1].font_size_pt == 12.5   # the model follows
    assert _legend_ops(project) == []                                # not logged yet
    win._flush_gesture()
    (entry,) = _legend_ops(project)
    assert entry.operation == "legend_row_font_size_changed"
    assert entry.field == "panel.legend.upper_rows[1].font_size_pt"
    assert (entry.old_value, entry.new_value) == (before, 12.5)
    assert _saved(win, project).panel.legend.upper_rows[1].font_size_pt == 12.5
    # A later text edit of the same row logs only the text.
    combo = tab._upper_row_widgets[1]._cell_combos[0]
    combo.setEditText("z")
    combo.lineEdit().editingFinished.emit()
    last = _legend_ops(project)[-1]
    assert last.operation == "legend_row_changed"
    assert last.old_value["font_size_pt"] == last.new_value["font_size_pt"] == 12.5


def test_nothing_logged_in_read_only_mode(legend):
    win, project, tab = legend
    win._set_read_only(project, True)
    win._read_only_notice_shown = True      # the one-time notice is tested elsewhere
    tab.mode_combo.setCurrentIndex(tab.mode_combo.findData("dna"))
    assert _legend_ops(project) == []
