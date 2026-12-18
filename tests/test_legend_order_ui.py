# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only

"""Reordering legend rows in the Legend tab: handle (drag and drop) and
▲ / ▼ give the same result, one entry per move and none for a no-op, the
amber notes at the drop, stored lab-book rows, read-only, failed save."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from _canvas_fixtures import qapp_instance, rich_window
from PySide6.QtCore import QMimeData, QPointF, Qt
from PySide6.QtGui import QDropEvent, QShortcut
from PySide6.QtWidgets import QApplication
from test_lab_book import T0

from pysternblot import labbook
from pysternblot.models import LegendRow, LegendRowRef, LegendSettings
from pysternblot.ui.legend_tab import ROW_MIME, LegendTab


@pytest.fixture(scope="session")
def qapp():
    return qapp_instance()


def _legend():
    """Title, "Cond." grouped over the lane groups, the unlabelled lane row."""
    return LegendSettings(upper_rows=[
        LegendRow(left="Title", cells=["T"]),
        LegendRow(left="Cond.", cells=["Ctrl", "Drug"], cell_groups=[1, 2]),
        LegendRow(left="", cells=["a", "b", "c", "d"], cell_groups=[1, 1, 2, 2])],
        lower_rows=[])


def _drop(tab, zone, src, gap=None, *, y=None):
    """A drop of row src of zone, at the middle of gap (or at y)."""
    QApplication.processEvents()
    if y is None:
        editors = tab.row_editors(zone)
        y = (editors[gap].geometry().top() - 2 if gap < len(editors)
             else editors[-1].geometry().bottom() + 2)
    mime = QMimeData()
    mime.setData(ROW_MIME, f"{zone}:{src}".encode())
    event = QDropEvent(QPointF(20, y), Qt.MoveAction, mime, Qt.LeftButton, Qt.NoModifier)
    # QDrag.exec blocks; the drop event a real drag ends with, sent as Qt does.
    tab.inner.dropEvent(event)
    return event


# ---------------------------------------------------------------------------
# The tab alone
# ---------------------------------------------------------------------------

class _P:
    def __init__(self, legend):
        self.panel = type("Panel", (), {"legend": legend})()


@pytest.fixture
def tab(qapp):
    tab = LegendTab()
    tab.bind(_P(_legend()), list, lambda s: None)
    tab.resize(900, 900)
    tab.show()
    QApplication.processEvents()
    moves = []
    tab.rows_reordered.connect(lambda *a: moves.append(a))
    yield tab, moves
    tab.close()


def test_buttons_disabled_at_the_ends(tab):
    tab, _moves = tab
    first, middle, last = tab.row_editors("upper")
    assert not first.up_btn.isEnabled() and first.down_btn.isEnabled()
    assert middle.up_btn.isEnabled() and middle.down_btn.isEnabled()
    assert last.up_btn.isEnabled() and not last.down_btn.isEnabled()
    assert first.handle.isEnabled() and first.handle.text() == "≡"
    assert (first.up_btn.accessibleName(), first.down_btn.accessibleName()) == (
        "Move row up", "Move row down")


def test_drop_and_buttons_ask_for_the_same_move(tab):
    tab, moves = tab
    tab.row_editors("upper")[0].down_btn.click()
    _drop(tab, "upper", 0, 2)                        # into the gap before row 3
    assert moves == [("upper", 0, 1), ("upper", 0, 1)]
    tab.row_editors("upper")[2].up_btn.click()
    _drop(tab, "upper", 2, 1)
    assert moves[2:] == [("upper", 2, 1), ("upper", 2, 1)]
    for shortcut in tab.row_editors("upper")[1].findChildren(QShortcut):   # Alt+Up / Alt+Down
        shortcut.activated.emit()
    assert moves[4:] == [("upper", 1, 0), ("upper", 1, 2)]


def test_drop_at_the_same_place_or_outside_the_zone_asks_nothing(tab):
    tab, moves = tab
    _drop(tab, "upper", 1, 1)
    _drop(tab, "upper", 1, 2)                        # just below itself: same place
    _drop(tab, "upper", 1, y=5)                      # above the rows (the section label)
    _drop(tab, "lower", 0, y=100)                    # no lower rows: another zone
    assert moves == []
    assert tab.drop_indicator.isHidden()


def test_drop_indicator_and_gaps(tab):
    tab, _moves = tab
    editors = tab.row_editors("upper")
    assert tab.drop_gap_at("upper", editors[0].geometry().top()) == 0
    assert tab.drop_gap_at("upper", editors[1].geometry().center().y() + 1) == 2
    assert tab.drop_gap_at("upper", editors[2].geometry().bottom() + 3) == 3
    assert tab.drop_gap_at("upper", editors[2].geometry().bottom() + 40) is None
    tab._show_indicator("upper", 1)
    assert tab.drop_indicator.isVisible()
    line = tab.drop_indicator.geometry()
    assert editors[0].geometry().bottom() <= line.top() <= editors[1].geometry().top()


def test_read_only_disables_handles_buttons_and_drops(tab):
    tab, moves = tab
    tab.set_read_only(True)
    for editor in tab.row_editors("upper"):
        assert not (editor.handle.isEnabled() or editor.up_btn.isEnabled()
                    or editor.down_btn.isEnabled())
    _drop(tab, "upper", 0, 2)
    tab.move_row("upper", 0, 1)
    assert moves == []
    tab.reload_from_project()                        # stays read-only after a rebuild
    assert not tab.row_editors("upper")[1].up_btn.isEnabled()
    tab.set_read_only(False)
    assert tab.row_editors("upper")[1].up_btn.isEnabled()


# ---------------------------------------------------------------------------
# The window
# ---------------------------------------------------------------------------

@pytest.fixture
def window(qapp, tmp_path):
    win, saved = rich_window(tmp_path)
    path = win.workspace.projects_dir / saved.project.id / "project.json"
    win.open_project_at(str(path))
    project = win.current_project
    project.panel.legend = _legend()
    win.workspace.save_project(project)
    _show_legend_tab(win)
    yield win, project, path
    win.close()


def _show_legend_tab(win):
    """The window on its Legend tab, laid out (drops need the rows' geometry)."""
    win.legend_tab.reload_from_project()
    win.resize(1200, 1000)
    win.show()
    win.tabs.setCurrentWidget(win.legend_tab)
    QApplication.processEvents()


def _on_disk(win, path):
    return [r.left for r in win.workspace.load_project(str(path)).panel.legend.upper_rows]


def _order(project):
    return [r.left for r in project.panel.legend.upper_rows]


def _entries(project, since):
    return project.operation_log[since:]


def test_window_button_move_one_entry_saved_and_figure_redrawn(window):
    win, project, path = window
    n = len(project.operation_log)
    with patch.object(win, "_refresh_final_only", wraps=win._refresh_final_only) as figure:
        win.legend_tab.row_editors("upper")[0].down_btn.click()
    figure.assert_called()
    assert _order(project) == ["Cond.", "Title", ""] == _on_disk(win, path)
    (entry,) = _entries(project, n)
    assert entry.operation == "legend_rows_reordered"
    assert entry.new_value == {"order": [1, 0, 2], "left": ["Cond.", "Title", ""]}
    # The tab shows the new order, bound to the moved rows, and logs no edits.
    editors = win.legend_tab.row_editors("upper")
    assert [e.row for e in editors] == list(project.panel.legend.upper_rows)
    win.legend_tab._commit_and_emit()
    assert len(project.operation_log) == n + 1
    assert editors[1].notes.isHidden()                  # the lane row did not change


def test_window_drag_and_buttons_give_the_same_result(qapp, tmp_path):
    results = []
    for how in ("button", "drag"):
        win, saved = rich_window(tmp_path / how)
        path = win.workspace.projects_dir / saved.project.id / "project.json"
        win.open_project_at(str(path))
        project = win.current_project
        project.panel.legend = _legend()
        win.workspace.save_project(project)
        tab = win.legend_tab
        _show_legend_tab(win)
        n = len(project.operation_log)
        if how == "button":
            tab.row_editors("upper")[2].up_btn.click()
            tab.row_editors("upper")[1].up_btn.click()
        else:
            _drop(tab, "upper", 2, 1)
            _drop(tab, "upper", 1, 0)
        results.append((project.panel.legend.model_dump(mode="json"),
                        [(e.operation, e.field, e.old_value, e.new_value, e.note)
                         for e in _entries(project, n)],
                        _on_disk(win, path)))
        win.close()
    assert results[0] == results[1]
    assert results[0][2] == ["", "Title", "Cond."]
    assert len(results[0][1]) == 2


def test_window_no_op_logs_and_saves_nothing(window):
    win, project, _path = window
    n = len(project.operation_log)
    with patch.object(win.workspace, "save_project") as save:
        _drop(win.legend_tab, "upper", 1, 1)
        win._on_legend_rows_reordered("upper", 1, 1)
    save.assert_not_called()
    assert len(project.operation_log) == n


def test_window_lane_note_and_group_warning_at_the_drop(window):
    win, _project, _path = window
    tab = win.legend_tab
    tab.row_editors("upper")[0].down_btn.click()             # Title below Cond.: nothing
    assert all(e.notes.isHidden() for e in tab.row_editors("upper"))
    tab.row_editors("upper")[0].down_btn.click()             # Cond. below Title
    tab.row_editors("upper")[1].down_btn.click()             # Cond. below the lane row
    moved = tab.row_editors("upper")[2]
    assert moved.row.left == "Cond." and not moved.notes.isHidden()
    assert moved.notes.text().splitlines() == [
        "The figure's lanes now follow upper row 3 “Cond.”.",
        "Group 1 of upper row 3 “Cond.” no longer labels lanes 1–2 of upper row 2 (unlabelled).",
        "Group 2 of upper row 3 “Cond.” no longer labels lanes 3–4 of upper row 2 (unlabelled)."]
    assert moved.notes.styleSheet().startswith("color: #92400e")
    assert moved.up_btn.hasFocus() or moved.down_btn.hasFocus() or not tab.isActiveWindow()
    # The next legend change clears the notes.
    moved._sync_from_widgets()
    tab._commit_and_emit()
    assert moved.notes.isHidden()


def test_window_pending_edit_is_logged_before_the_move(window):
    win, project, _path = window
    n = len(project.operation_log)
    editor = win.legend_tab.row_editors("upper")[0]
    editor.left_combo.setCurrentText("Title 2")             # typed, not yet committed
    editor.down_btn.click()
    assert [e.operation for e in _entries(project, n)] == [
        "legend_row_changed", "legend_rows_reordered"]
    assert _order(project) == ["Cond.", "Title 2", ""]


def test_window_stored_lab_book_rows_follow(window):
    win, project, path = window
    gel = labbook.add_gel(project, timestamp_utc=T0, n_lanes=4)
    blot_id = project.panel.blots[0].id
    labbook.set_gel_link(project, blot_id, None, gel.id, 1, 4, timestamp_utc=T0)
    link = labbook.find_gel_link(project.lab_book, blot_id, None)
    link.legend_rows = {"Sample": LegendRowRef(zone="upper", index=2)}
    win.workspace.save_project(project)
    win.legend_tab.row_editors("upper")[2].up_btn.click()
    link = labbook.find_gel_link(project.lab_book, blot_id, None)
    assert link.legend_rows["Sample"].index == 1
    saved = win.workspace.load_project(str(path))
    assert labbook.find_gel_link(saved.lab_book, blot_id, None).legend_rows["Sample"].index == 1
    entry = project.operation_log[-1]
    assert entry.new_value["gel_link_rows"] == {blot_id: {"Sample": {"zone": "upper", "index": 1}}}


def test_window_failed_save_restores_the_order(window):
    win, project, path = window
    gel = labbook.add_gel(project, timestamp_utc=T0, n_lanes=4)
    blot_id = project.panel.blots[0].id
    labbook.set_gel_link(project, blot_id, None, gel.id, 1, 4, timestamp_utc=T0)
    labbook.find_gel_link(project.lab_book, blot_id, None).legend_rows = {
        "Sample": LegendRowRef(zone="upper", index=0)}
    win.workspace.save_project(project)
    n = len(project.operation_log)
    with patch.object(win, "_may_write", return_value=False):
        win.legend_tab.row_editors("upper")[0].down_btn.click()
    assert _order(project) == ["Title", "Cond.", ""] == _on_disk(win, path)
    assert len(project.operation_log) == n
    link = labbook.find_gel_link(project.lab_book, blot_id, None)
    assert link.legend_rows["Sample"].index == 0
    tab = win.legend_tab
    assert [e.row for e in tab.row_editors("upper")] == list(project.panel.legend.upper_rows)
    assert all(e.notes.isHidden() for e in tab.row_editors("upper"))


def test_window_read_only_refused(window):
    win, project, path = window
    with patch("pysternblot.ui.project_io_mixin.QMessageBox.information"):
        win._set_read_only(project, True)
    tab = win.legend_tab
    assert not any(e.up_btn.isEnabled() or e.down_btn.isEnabled() or e.handle.isEnabled()
                   for e in tab.row_editors("upper"))
    n = len(project.operation_log)
    with patch("pysternblot.ui.project_io_mixin.QMessageBox.information") as info, \
         patch.object(win.workspace, "save_project") as save:
        _drop(tab, "upper", 0, 2)
        win._on_legend_rows_reordered("upper", 0, 1)        # called directly: refused
    info.assert_called_once()
    save.assert_not_called()
    assert len(project.operation_log) == n
    assert _order(project) == ["Title", "Cond.", ""] == _on_disk(win, path)
