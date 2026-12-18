# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only

from __future__ import annotations

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QComboBox, QSpinBox,
    QScrollArea, QFrame, QDoubleSpinBox, QPushButton, QToolButton, QApplication
)
from PySide6.QtCore import QEvent, QMimeData, Signal, Qt
from PySide6.QtGui import QDrag, QKeySequence, QShortcut

from .widgets import EditableHistoryCombo
from ..models import LegendRow
from ..legend_layout import _contiguous_runs, derive_lane_groups
from ..legend_order import drop_index

SECTIONS = ("upper", "lower")

# Drag-and-drop of a row editor's handle: "zone:index".
ROW_MIME = "application/x-pysternblot-legend-row"
AMBER = "color: #92400e; background: #fef3c7; padding: 3px 6px;"


def _rows_dump(rows) -> list[dict]:
    return [r.model_dump(mode="json") for r in rows]


class LegendTab(QWidget):
    """
    Legend tab editor:
    - top controls: mode, # upper rows, # lower rows
    - row editors: left + N cells + right + per-row N
    - emits changed() whenever an edit is committed (a pick, editing finished
      or focus out on a text, a step of a count or group spin box; never per
      keystroke); take_edits() then gives the log entries for it, computed
      against the legend as last committed
    - emits font_size_edited(section, index, old, new) on every tick of a
      row's font spin box (the window logs it once per gesture)
    - shows, at the end of the top strip, the window's plan warning
      (set_plan_warning; hidden by default) with a "Lab book ▸" button that
      emits plan_warning_clicked
    - moves rows within their zone: each row's handle (≡) drags it, with a
      drop indicator; ▲ / ▼ (and Alt+Up / Alt+Down) move it by one.
      rows_reordered(zone, src, dst) asks the window to apply it (logged,
      saved); pending edits are committed first. set_read_only disables it.
    """
    changed = Signal()
    font_size_edited = Signal(str, int, object, object)
    plan_warning_clicked = Signal()
    rows_reordered = Signal(str, int, int)

    def __init__(self, parent=None):
        super().__init__(parent)

        self._project = None
        # The legend as last committed (dump), and the edits since then.
        self._committed: dict | None = None
        self._edits: list[dict] = []
        self._get_suggestions = lambda: []
        self._add_suggestion = lambda s: None
        self._read_only = False

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)

        # --- top strip ---
        top = QHBoxLayout()
        root.addLayout(top)

        top.addWidget(QLabel("Mode"))
        self.mode_combo = QComboBox()
        self.mode_combo.addItem("Protein", "protein")
        self.mode_combo.addItem("DNA", "dna")
        self.mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        top.addWidget(self.mode_combo)

        top.addSpacing(12)

        top.addWidget(QLabel("# Upper rows"))
        self.upper_spin = QSpinBox()
        self.upper_spin.setRange(0, 30)
        self.upper_spin.valueChanged.connect(self._on_upper_count_changed)
        top.addWidget(self.upper_spin)

        top.addSpacing(12)

        top.addWidget(QLabel("# Lower rows"))
        self.lower_spin = QSpinBox()
        self.lower_spin.setRange(0, 30)
        self.lower_spin.valueChanged.connect(self._on_lower_count_changed)
        top.addWidget(self.lower_spin)

        top.addStretch(1)

        # Shown only when a linked blot's loading plan differs from the
        # legend (the window decides, labbook.legend_plan_warning).
        self.plan_warning = QLabel("")
        self.plan_warning.setStyleSheet("color: #92400e; background: #fef3c7; padding: 3px 6px;")
        top.addWidget(self.plan_warning)
        self.plan_warning_btn = QPushButton("Lab book ▸")
        self.plan_warning_btn.clicked.connect(self.plan_warning_clicked)
        top.addWidget(self.plan_warning_btn)
        self.set_plan_warning(None)

        # --- scroll area for row editors ---
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        root.addWidget(self.scroll, 1)

        self.inner = _RowsArea(self)
        self.scroll.setWidget(self.inner)
        self.inner_layout = QVBoxLayout(self.inner)
        self.inner_layout.setContentsMargins(0, 10, 0, 0)
        self.inner_layout.setSpacing(12)
        self.inner.setAcceptDrops(True)
        # The drop indicator: a line between two row editors of the zone.
        self.drop_indicator = QFrame(self.inner)
        self.drop_indicator.setFixedHeight(3)
        self.drop_indicator.setStyleSheet("background: #2563eb;")
        self.drop_indicator.hide()
        self._drop_gap = None

        # containers for dynamic row widgets
        self._upper_row_widgets = []
        self._lower_row_widgets = []

    def set_read_only(self, read_only: bool) -> None:
        """Read-only: the handles and ▲ / ▼ are disabled, drops refused."""
        self._read_only = bool(read_only)
        self.inner.setAcceptDrops(not self._read_only)
        for w in self._upper_row_widgets + self._lower_row_widgets:
            w.set_movable(not self._read_only)

    def set_plan_warning(self, text: str | None) -> None:
        """The amber plan warning in the top strip; None hides it."""
        self.plan_warning.setText(text or "")
        self.plan_warning.setVisible(bool(text))
        self.plan_warning_btn.setVisible(bool(text))

    def bind(self, project, get_suggestions, add_suggestion):
        """
        Bind a Project and suggestion handlers.
        - get_suggestions(): list[str]
        - add_suggestion(str): None
        """
        self._project = project
        self._get_suggestions = get_suggestions
        self._add_suggestion = add_suggestion
        self.reload_from_project()

    def reload_from_project(self):
        if not self._project:
            return

        leg = self._project.panel.legend
        self._committed = leg.model_dump(mode="json")
        self._edits = []

        # set top controls without triggering rebuild loops
        self.mode_combo.blockSignals(True)
        idx = self.mode_combo.findData(leg.mode)
        if idx >= 0:
            self.mode_combo.setCurrentIndex(idx)
        self.mode_combo.blockSignals(False)

        self.upper_spin.blockSignals(True)
        self.upper_spin.setValue(len(leg.upper_rows))
        self.upper_spin.blockSignals(False)

        self.lower_spin.blockSignals(True)
        self.lower_spin.setValue(len(leg.lower_rows))
        self.lower_spin.blockSignals(False)

        self._rebuild_rows()

    # -------------------------
    # Row building
    # -------------------------

    def _clear_inner(self):
        # remove all widgets in inner_layout
        while self.inner_layout.count():
            item = self.inner_layout.takeAt(0)
            w = item.widget()
            if w:
                w.setParent(None)

        self._upper_row_widgets = []
        self._lower_row_widgets = []

    def _rebuild_rows(self):
        if not self._project:
            return

        self._clear_inner()
        leg = self._project.panel.legend

        if leg.upper_rows:
            self.inner_layout.addWidget(self._section_label("Upper rows"))
            n_upper = len(leg.upper_rows)
            # Parent # applies to upper rows that have an upper row above them
            # and are not the lane reference: rows 2..n-1 in upper-only mode
            # (row n is the lane reference), rows 2..n in mixed mode (the lane
            # reference is the first lower row).
            last_parent_row = n_upper if leg.lower_rows else n_upper - 1
            for i, row in enumerate(leg.upper_rows):
                w = LegendRowEditor(
                    title=f"Row {i+1}",
                    row=row,
                    get_suggestions=self._get_suggestions,
                    add_suggestion=self._add_suggestion,
                    on_row_changed=lambda: self._commit_and_emit(),
                    on_font_size_changed=self._font_callback("upper", i),
                    show_parent=(1 <= i < last_parent_row),
                    zone="upper", index=i, count=n_upper, on_move=self.move_row,
                )
                self._upper_row_widgets.append(w)
                self.inner_layout.addWidget(w)

        if leg.lower_rows:
            self.inner_layout.addWidget(self._section_label("Lower rows"))
            for i, row in enumerate(leg.lower_rows):
                w = LegendRowEditor(
                    title=f"Row {i+1}",
                    row=row,
                    get_suggestions=self._get_suggestions,
                    add_suggestion=self._add_suggestion,
                    on_row_changed=lambda: self._commit_and_emit(),
                    on_font_size_changed=self._font_callback("lower", i),
                    zone="lower", index=i, count=len(leg.lower_rows), on_move=self.move_row,
                )
                self._lower_row_widgets.append(w)
                self.inner_layout.addWidget(w)

        self.inner_layout.addStretch(1)
        self.set_read_only(self._read_only)
        self.drop_indicator.hide()
        self.drop_indicator.raise_()

    def _section_label(self, text: str) -> QWidget:
        lbl = QLabel(text)
        lbl.setStyleSheet("font-weight:600;")
        return lbl

    # -------------------------
    # Top controls handlers
    # -------------------------

    def _on_mode_changed(self, _idx: int):
        if not self._project:
            return
        self._project.panel.legend.mode = self.mode_combo.currentData()
        self._commit_and_emit()

    def _on_upper_count_changed(self, n: int):
        if not self._project:
            return
        rows = self._project.panel.legend.upper_rows
        self._resize_rows(rows, n)
        self._rebuild_rows()
        self._commit_and_emit()

    def _on_lower_count_changed(self, n: int):
        if not self._project:
            return
        rows = self._project.panel.legend.lower_rows
        self._resize_rows(rows, n)
        self._rebuild_rows()
        self._commit_and_emit()

    def _resize_rows(self, rows: list, n: int):
        while len(rows) < n:
            rows.append(LegendRow(left="", cells=[], right=""))
        while len(rows) > n:
            rows.pop()

    def _font_callback(self, section: str, index: int):
        def on_font(old, new):
            if self._committed is not None:
                rows = self._committed[f"{section}_rows"]
                if index < len(rows):
                    rows[index]["font_size_pt"] = new
            self.font_size_edited.emit(section, index, old, new)
        return on_font

    def _commit_and_emit(self):
        # Row editors directly mutate the row models; record what changed
        # since the last commit, then notify.
        for w in self._upper_row_widgets + self._lower_row_widgets:
            w.show_notes(())
        self._record_edits()
        self.changed.emit()

    # -------------------------
    # Reordering rows
    # -------------------------

    def row_editors(self, zone: str) -> list:
        return self._upper_row_widgets if zone == "upper" else self._lower_row_widgets

    def move_row(self, zone: str, src: int, dst: int) -> None:
        """Ask the window to move row src of zone to index dst: edits typed
        but not yet committed are committed first (their entries come
        before the move). Nothing when read-only or when it stays."""
        if self._project is None or self._read_only or src == dst:
            return
        n = len(self.row_editors(zone))
        if not (0 <= src < n and 0 <= dst < n):
            return
        pending = [w for w in self._upper_row_widgets + self._lower_row_widgets
                   if w.has_pending_text()]
        for w in pending:
            w._sync_from_widgets()
        if pending and self._project.panel.legend.model_dump(mode="json") != self._committed:
            self._commit_and_emit()
        self.rows_reordered.emit(zone, src, dst)

    def show_move_result(self, zone: str, index: int, notes, *, focus: str | None = None) -> None:
        """After the window applied a move (and reloaded): the amber notes on
        the moved row, and focus back on its ▲ / ▼ (focus: "up"/"down")."""
        editors = self.row_editors(zone)
        if not 0 <= index < len(editors):
            return
        editor = editors[index]
        editor.show_notes(notes)
        button = {"up": editor.up_btn, "down": editor.down_btn}.get(focus)
        if button is not None:
            (button if button.isEnabled() else editor.up_btn if editor.up_btn.isEnabled()
             else editor.down_btn).setFocus()
        self.scroll.ensureWidgetVisible(editor)

    def _zone_bounds(self, zone: str):
        editors = self.row_editors(zone)
        if not editors:
            return None
        half = self.inner_layout.spacing() / 2.0 + 1
        return editors[0].geometry().top() - half, editors[-1].geometry().bottom() + half

    def drop_gap_at(self, zone: str, y: float) -> int | None:
        """The gap (0..n: before row gap) a drop at y (inner coordinates)
        falls into, or None outside the zone's rows."""
        bounds = self._zone_bounds(zone)
        if bounds is None or not bounds[0] <= y <= bounds[1]:
            return None
        return sum(1 for w in self.row_editors(zone) if w.geometry().center().y() < y)

    def _show_indicator(self, zone: str, gap: int | None) -> None:
        self._drop_gap = gap
        if gap is None:
            self.drop_indicator.hide()
            return
        editors = self.row_editors(zone)
        spacing = self.inner_layout.spacing()
        if gap < len(editors):
            y = editors[gap].geometry().top() - spacing // 2 - 1
        else:
            y = editors[-1].geometry().bottom() + spacing // 2
        self.drop_indicator.setGeometry(0, int(y), self.inner.width(), 3)
        self.drop_indicator.show()
        self.drop_indicator.raise_()

    @staticmethod
    def _row_source(mime) -> tuple[str, int] | None:
        if mime is None or not mime.hasFormat(ROW_MIME):
            return None
        try:
            zone, index = bytes(mime.data(ROW_MIME)).decode().split(":")
            return (zone, int(index)) if zone in SECTIONS else None
        except ValueError:
            return None

    def _drag_event(self, event) -> bool:
        if event.type() == QEvent.DragLeave:
            self._show_indicator("upper", None)
            return True
        source = self._row_source(event.mimeData())
        if source is None or self._read_only:
            event.ignore()
            self._show_indicator("upper", None)
            return True
        zone, src = source
        gap = self.drop_gap_at(zone, event.position().y())
        if event.type() == QEvent.Drop:
            self._show_indicator(zone, None)
            if gap is None:
                event.ignore()
                return True
            event.acceptProposedAction()
            self.move_row(zone, src, drop_index(src, gap))
            return True
        # Enter / move: accept anywhere (so the drag goes on), the indicator
        # only inside the row's own zone.
        event.acceptProposedAction()
        self._show_indicator(zone, gap)
        return True

    def _record_edits(self) -> None:
        if not self._project:
            return
        now = self._project.panel.legend.model_dump(mode="json")
        before, self._committed = self._committed, now
        if before is None:
            return
        if before.get("mode") != now.get("mode"):
            self._edits.append({
                "operation": "legend_mode_changed",
                "field": "panel.legend.mode",
                "old_value": before.get("mode"),
                "new_value": now.get("mode"),
            })
        for section in SECTIONS:
            key = f"{section}_rows"
            old_rows, new_rows = before.get(key) or [], now.get(key) or []
            if old_rows == new_rows:
                continue
            if len(old_rows) != len(new_rows):
                self._edits.append({
                    "operation": "legend_rows_resized",
                    "field": f"panel.legend.{key}",
                    "old_value": old_rows,
                    "new_value": new_rows,
                })
                continue
            for i, (old, new) in enumerate(zip(old_rows, new_rows)):
                if old != new:
                    self._edits.append({
                        "operation": "legend_row_changed",
                        "field": f"panel.legend.{key}[{i}]",
                        "old_value": old,
                        "new_value": new,
                    })

    def take_edits(self) -> list[dict]:
        """The log entries for the edits committed since the last call
        (keys: operation, field, old_value, new_value)."""
        edits, self._edits = self._edits, []
        return edits


class LegendRowEditor(QFrame):
    def __init__(self, title: str, row: LegendRow, get_suggestions, add_suggestion, on_row_changed,
                 show_parent: bool = False, on_font_size_changed=None, *,
                 zone: str = "upper", index: int = 0, count: int = 1, on_move=None):
        super().__init__()
        self.zone, self.index, self.count = zone, index, count
        # on_move(zone, src, dst); None: no handle or ▲ / ▼.
        self.on_move = on_move
        self.show_parent = bool(show_parent)
        self.setFrameShape(QFrame.StyledPanel)
        self.setFrameShadow(QFrame.Raised)

        self.row = row
        self.get_suggestions = get_suggestions
        self.add_suggestion = add_suggestion
        self.on_row_changed = on_row_changed
        # (old, new) on every tick of the font spin box; logged per gesture.
        self.on_font_size_changed = on_font_size_changed

        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 8, 10, 10)
        outer.setSpacing(8)

        header = QHBoxLayout()
        outer.addLayout(header)
        self.handle = DragHandle(self)
        self.up_btn = QToolButton()
        self.up_btn.setText("▲")
        self.up_btn.setAccessibleName("Move row up")
        self.up_btn.setToolTip("Move this row up (Alt+Up)")
        self.up_btn.clicked.connect(lambda: self._move(-1))
        self.down_btn = QToolButton()
        self.down_btn.setText("▼")
        self.down_btn.setAccessibleName("Move row down")
        self.down_btn.setToolTip("Move this row down (Alt+Down)")
        self.down_btn.clicked.connect(lambda: self._move(1))
        for w in (self.up_btn, self.down_btn):
            w.setFocusPolicy(Qt.StrongFocus)
        for key, step in ((Qt.ALT | Qt.Key_Up, -1), (Qt.ALT | Qt.Key_Down, 1)):
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.setContext(Qt.WidgetWithChildrenShortcut)
            shortcut.activated.connect(lambda s=step: self._move(s))
        if on_move is not None:
            header.addWidget(self.handle)
            header.addWidget(self.up_btn)
            header.addWidget(self.down_btn)
        else:
            for w in (self.handle, self.up_btn, self.down_btn):
                w.hide()
        header.addWidget(QLabel(title))
        header.addStretch(1)

        header.addWidget(QLabel("# cells"))
        self.n_cells = QSpinBox()
        self.n_cells.setRange(0, 30)
        self.n_cells.setValue(len(self.row.cells))
        self.n_cells.valueChanged.connect(self._on_n_cells_changed)
        header.addWidget(self.n_cells)

        header.addSpacing(12)

        header.addWidget(QLabel("Font"))
        self.font_size_spin = QDoubleSpinBox()
        self.font_size_spin.setRange(6.0, 30.0)
        self.font_size_spin.setSingleStep(0.5)
        self.font_size_spin.setDecimals(1)

        current_font_size = getattr(self.row, "font_size_pt", None)
        if current_font_size is None:
            current_font_size = 10.0   # fallback default for editor display
        self.font_size_spin.setValue(float(current_font_size))
        self.font_size_spin.valueChanged.connect(self._on_font_size_changed)
        header.addWidget(self.font_size_spin)

        # main row layout: Left | cells... | Right
        self.row_layout = QHBoxLayout()
        self.row_layout.setSpacing(8)
        outer.addLayout(self.row_layout)

        self.left_combo = self._make_combo(self.row.left)
        self.row_layout.addWidget(QLabel("Left"))
        self.row_layout.addWidget(self.left_combo, 1)

        self.cells_container = QHBoxLayout()
        self.cells_container.setSpacing(6)
        self.row_layout.addSpacing(8)
        self.row_layout.addWidget(QLabel("Center"))
        self.row_layout.addLayout(self.cells_container, 4)

        self.right_combo = self._make_combo(self.row.right)
        self.row_layout.addSpacing(8)
        self.row_layout.addWidget(QLabel("Right"))
        self.row_layout.addWidget(self.right_combo, 1)

        hint_text = (
            "Group #: 0 = ungrouped. Same # on adjacent cells forms a group "
            "(≥2 cells get an underline). An upper-row cell with that # labels the group."
        )
        if self.show_parent:
            hint_text += (
                "\nParent #: same # on adjacent cells groups them under the cell with "
                "that Group # in the row above. Numbering is per level."
            )
        hint = QLabel(hint_text)
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #6b7280; font-size: 10px;")
        outer.addWidget(hint)

        # Amber notes after a move ("The figure's lanes now follow …").
        self.notes = QLabel("")
        self.notes.setWordWrap(True)
        self.notes.setStyleSheet(AMBER)
        self.notes.hide()
        outer.addWidget(self.notes)
        self.set_movable(True)

        self._rebuild_cells()

    def set_movable(self, movable: bool) -> None:
        """Handle and ▲ / ▼ enabled (▲ not on the first row, ▼ not on the
        last); all disabled when not movable (read-only)."""
        movable = movable and self.on_move is not None
        self.handle.setEnabled(movable and self.count > 1)
        self.up_btn.setEnabled(movable and self.index > 0)
        self.down_btn.setEnabled(movable and self.index < self.count - 1)

    def has_pending_text(self) -> bool:
        """Text typed in the row's fields but not yet committed (it commits
        on focus out, which a drag does not give)."""
        cells = [cb.currentText().strip() for cb in self._cell_combos]
        return (self.left_combo.currentText().strip() != (self.row.left or "")
                or self.right_combo.currentText().strip() != (self.row.right or "")
                or cells != list(self.row.cells or []))

    def _move(self, step: int) -> None:
        dst = self.index + step
        if self.on_move is None or not 0 <= dst < self.count:
            return
        if not (self.up_btn if step < 0 else self.down_btn).isEnabled():
            return
        self.on_move(self.zone, self.index, dst)

    def show_notes(self, notes) -> None:
        self.notes.setText("\n".join(notes))
        self.notes.setVisible(bool(notes))

    def drag_mime(self) -> QMimeData:
        mime = QMimeData()
        mime.setData(ROW_MIME, f"{self.zone}:{self.index}".encode())
        return mime

    def _make_combo(self, initial: str) -> EditableHistoryCombo:
        cb = EditableHistoryCombo(self.get_suggestions())
        cb.setCurrentText(initial or "")

        cb.committed.connect(lambda txt: self._commit_text(cb, txt))

        def _on_pick(*_args):
            self._sync_from_widgets()
            self.on_row_changed()

        if hasattr(cb, "activated"):
            cb.activated.connect(_on_pick)
        if hasattr(cb, "currentIndexChanged"):
            cb.currentIndexChanged.connect(_on_pick)

        return cb

    def _commit_text(self, cb: EditableHistoryCombo, txt: str):
        txt = (txt or "").strip()
        if not txt:
            # allow clearing
            cb.setCurrentText("")
            self._sync_from_widgets()
            self.on_row_changed()
            return

        # store in history
        self.add_suggestion(txt)

        # refresh dropdown items (so new text appears everywhere)
        cb.set_items(self.get_suggestions())
        cb.setCurrentText(txt)

        self._sync_from_widgets()
        self.on_row_changed()

    def _sync_from_widgets(self):
        self.row.left = self.left_combo.currentText().strip()
        self.row.right = self.right_combo.currentText().strip()

        cells = []
        for cb in self._cell_combos:
            cells.append(cb.currentText().strip())
        self.row.cells = cells

        self.row.cell_groups = [int(s.value()) for s in self._cell_group_spins]
        if self.show_parent:
            self.row.parent_groups = [int(s.value()) for s in self._parent_group_spins]
        self._update_group_warnings()

    def _on_n_cells_changed(self, n: int):
        while len(self.row.cells) < n:
            self.row.cells.append("")
        while len(self.row.cells) > n:
            self.row.cells.pop()

        # Keep cell_groups length in sync so spinboxes init from the right values
        while len(self.row.cell_groups) < n:
            self.row.cell_groups.append(0)
        while len(self.row.cell_groups) > n:
            self.row.cell_groups.pop()

        # Same for parent_groups (a row keeps its stored parent ids even when
        # it is not in a parent-capable position; the renderer ignores them there)
        if self.show_parent or self.row.parent_groups:
            while len(self.row.parent_groups) < n:
                self.row.parent_groups.append(0)
            while len(self.row.parent_groups) > n:
                self.row.parent_groups.pop()

        self._rebuild_cells()
        self._sync_from_widgets()
        self.on_row_changed()

    def _clear_cells_container(self):
        while self.cells_container.count():
            item = self.cells_container.takeAt(0)
            w = item.widget()
            if w:
                w.setParent(None)

    def _rebuild_cells(self):
        self._clear_cells_container()
        self._cell_combos = []
        self._cell_group_spins = []
        self._parent_group_spins = []

        _cg = list(getattr(self.row, "cell_groups", []) or [])
        _pg = list(getattr(self.row, "parent_groups", []) or [])

        for i in range(len(self.row.cells)):
            # Each cell slot: vertical widget holding combo (top) + group spinbox (bottom)
            cell_widget = QWidget()
            cell_vbox = QVBoxLayout(cell_widget)
            cell_vbox.setContentsMargins(0, 0, 0, 0)
            cell_vbox.setSpacing(2)

            # --- text combo ---
            cb = EditableHistoryCombo(self.get_suggestions())
            cb.setMinimumWidth(90)
            cb.setCurrentText(self.row.cells[i] or "")
            cb.committed.connect(lambda txt, idx=i, cbox=cb: self._on_cell_committed(idx, cbox, txt))

            def _on_pick(_=None, idx=i, cbox=cb):
                self._sync_from_widgets()
                self.on_row_changed()

            if hasattr(cb, "activated"):
                cb.activated.connect(_on_pick)
            if hasattr(cb, "currentIndexChanged"):
                cb.currentIndexChanged.connect(_on_pick)

            self._cell_combos.append(cb)
            cell_vbox.addWidget(cb)

            # --- group # spinbox ---
            spin = QSpinBox()
            spin.setRange(0, 20)
            spin.setFixedWidth(54)
            spin.setAlignment(Qt.AlignCenter)
            spin.setValue(_cg[i] if i < len(_cg) else 0)
            spin.valueChanged.connect(self._on_group_spin_changed)
            self._cell_group_spins.append(spin)
            cell_vbox.addWidget(spin, 0, Qt.AlignHCenter)

            # --- parent # spinbox (rows with a labelling row above) ---
            if self.show_parent:
                pspin = QSpinBox()
                pspin.setRange(0, 20)
                pspin.setFixedWidth(54)
                pspin.setAlignment(Qt.AlignCenter)
                pspin.setPrefix("P ")
                pspin.setAccessibleName("Parent #")
                pspin.setValue(_pg[i] if i < len(_pg) else 0)
                pspin.valueChanged.connect(self._on_group_spin_changed)
                self._parent_group_spins.append(pspin)
                cell_vbox.addWidget(pspin, 0, Qt.AlignHCenter)

            self.cells_container.addWidget(cell_widget, 1)

        self._update_group_warnings()

    def _on_cell_committed(self, idx: int, cb: EditableHistoryCombo, txt: str):
        txt = (txt or "").strip()
        if txt:
            self.add_suggestion(txt)
            cb.set_items(self.get_suggestions())
            cb.setCurrentText(txt)

        self._sync_from_widgets()
        self.on_row_changed()

    def _on_font_size_changed(self, value: float):
        old = self.row.font_size_pt
        self.row.font_size_pt = float(value)
        if self.on_font_size_changed is None:
            self.on_row_changed()
        else:
            self.on_font_size_changed(old, float(value))

    def _on_group_spin_changed(self, _value: int):
        self._sync_from_widgets()
        self.on_row_changed()

    def _update_group_warnings(self):
        """Tint spinboxes whose group id is non-contiguous (will not draw underline)."""
        cg = list(getattr(self.row, "cell_groups", []) or [])
        _, errors = derive_lane_groups(cg)
        for spin in getattr(self, "_cell_group_spins", []):
            gid = spin.value()
            if gid != 0 and gid in errors:
                spin.setStyleSheet("background-color: #fef3c7; color: #92400e;")
                spin.setToolTip(
                    "This group number is non-contiguous — no underline will be drawn. "
                    "Group numbers must be on adjacent cells."
                )
            else:
                spin.setStyleSheet("")
                spin.setToolTip("")

        pg = list(getattr(self.row, "parent_groups", []) or [])
        _, parent_errors = _contiguous_runs(pg)
        for pspin in getattr(self, "_parent_group_spins", []):
            pid = pspin.value()
            if pid != 0 and pid in parent_errors:
                pspin.setStyleSheet("background-color: #fef3c7; color: #92400e;")
                pspin.setToolTip(
                    "Parent #: this number is non-contiguous — these cells are not "
                    "grouped. Parent numbers must be on adjacent cells."
                )
            else:
                pspin.setStyleSheet("")
                pspin.setToolTip(
                    "Parent #: same # on adjacent cells groups them under the cell "
                    "with that Group # in the row above."
                )

class DragHandle(QLabel):
    """The ≡ on a row editor's left: dragging it moves the row within its
    zone (LegendTab handles the drop)."""

    def __init__(self, editor: LegendRowEditor):
        super().__init__("≡")
        self.editor = editor
        self.setAccessibleName("Drag to reorder")
        self.setToolTip("Drag to move this row among the rows of its zone")
        self.setCursor(Qt.OpenHandCursor)
        self.setStyleSheet("font-size: 16px; padding: 0 4px;")
        self._press = None

    def mousePressEvent(self, event):
        if self.isEnabled() and event.button() == Qt.LeftButton:
            self._press = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if (self._press is None or not self.isEnabled()
                or (event.position().toPoint() - self._press).manhattanLength()
                < QApplication.startDragDistance()):
            return super().mouseMoveEvent(event)
        self._press = None
        drag = QDrag(self)
        drag.setMimeData(self.editor.drag_mime())
        drag.setPixmap(self.editor.grab().scaledToWidth(min(400, self.editor.width())))
        drag.exec(Qt.MoveAction)

    def mouseReleaseEvent(self, event):
        self._press = None
        super().mouseReleaseEvent(event)


class _RowsArea(QWidget):
    """The row editors' container: drags and drops go to the tab."""

    def __init__(self, tab: LegendTab):
        super().__init__()
        self._tab = tab

    def dragEnterEvent(self, event):
        self._tab._drag_event(event)

    def dragMoveEvent(self, event):
        self._tab._drag_event(event)

    def dragLeaveEvent(self, event):
        self._tab._drag_event(event)

    def dropEvent(self, event):
        self._tab._drag_event(event)
