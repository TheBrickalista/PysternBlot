# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, version 3 of the License.

from __future__ import annotations

from PySide6.QtWidgets import (
    QMainWindow, QWidget, QTabWidget, QVBoxLayout, QHBoxLayout, QLabel, QMessageBox, QToolBar, QSlider, QComboBox, QPushButton, QDial, QCheckBox, QSpinBox, QFrame, QSizePolicy, QTableWidget, QTableWidgetItem, QRadioButton, QButtonGroup, QScrollArea, QPlainTextEdit, QLineEdit, QInputDialog, QListWidget, QSplitter, QToolButton, QDialog
)
from PySide6.QtGui import QAction, QBrush, QColor, QPainterPath, QPen, QPixmap, QIntValidator, QDoubleValidator, QDesktopServices, QPainter
from PySide6.QtCore import QRectF, Qt, QThreadPool, QTimer, QUrl

import atexit
import json
import logging
import re
from pathlib import Path
from importlib.resources import files
from importlib.metadata import version as _pkg_version

from ..migrations import UNRECOGNIZED, ProjectFormatTooNewError, unrecognized_canvas
from ..storage import Workspace, crop_render_args, levels_clipping_counts
from ..render import ROLE_KEY, ProvenancePixmapCache, build_panel, build_provenance_scene, default_legend_zone
from ..canvas import describe as describe_canvas, mm_to_pt
from ..journal_presets import publisher_widths
from ..physical_scale import scale_warnings
from ..image_utils import get_bit_depth, load_image_as_uint16
from ..integrity import (
    SATURATION_SOLID_PIXEL_THRESHOLD,
    levels_clipping_source_sentence,
    levels_clipping_warns,
)
from .. import overlay_display
from ..models import (
    Blot,
    Canvas,
    LegendZone,
)
from .canvas_dialog import CanvasDialog
from .panel_handle import ACCENT, HEIGHT, WIDTH, PanelEdgeHandle
from .legend_tab import LegendTab
from .gesture_commit import GestureCommitter
from .zoomable_graphics_view import ZoomableGraphicsView

from .levels_histogram import LevelsHistogramWidget
from .project_io_mixin import _ProjectIOMixin
from .marker_set_mixin import _MarkerSetMixin
from .overlay_ladder_mixin import _OverlayLadderMixin
from .export_mixin import _ExportMixin
from .update_worker import UpdateCheckWorker
from ..update_check import (
    OUTCOME_UPDATE_AVAILABLE, OUTCOME_UP_TO_DATE, describe_failure,
    should_show_auto_failure,
)
from . import update_prefs

try:
    _APP_VERSION = _pkg_version("pysternblot")
except Exception:
    from pysternblot import __version__ as _APP_VERSION


_log = logging.getLogger(__name__)

_CLIPPING_STYLE_OK = "color:#6b7280;"
_CLIPPING_STYLE_WARN = "color:#b45309;font-weight:bold;"


def _clip_pct(fraction: float) -> str:
    if 0.0 < fraction < 0.001:
        return "< 0.1 %"
    return f"{fraction * 100:.1f} %"


def levels_clipping_readout(clipping: dict | None) -> tuple[str, str, bool]:
    """(text, tooltip, warns) for the levels-row readout. Factual: what the
    displayed crop shows, and what the source held under those pixels."""
    if not clipping or not clipping.get("total_pixels"):
        return "", "", False
    parts = []
    for side in ("white", "black"):
        solid = (" (solid)"
                 if clipping[f"{side}_solid_count"] >= SATURATION_SOLID_PIXEL_THRESHOLD else "")
        parts.append(f"{_clip_pct(clipping[f'{side}_fraction'])} {side}{solid}")
    text = "Clipped: " + ", ".join(parts)
    lines = [
        f"Displayed crop: {clipping['total_pixels']:,} px"
        + (f" ({clipping['out_of_source_count']:,} px outside the source not counted)"
           if clipping.get("out_of_source_count") else ""),
    ]
    for side in ("white", "black"):
        lines.append(
            f"Pure {side}: {clipping[f'{side}_count']:,} px "
            f"({_clip_pct(clipping[f'{side}_fraction'])}), "
            f"{clipping[f'{side}_solid_count']:,} in solid regions")
    if clipping.get("source_at_full_scale_count") is None:
        lines.append("Source values under these pixels: not assessable (float source).")
    else:
        source = levels_clipping_source_sentence(clipping)
        if source is not None:
            lines.append(source)
    lines.append("Display-only: not stored in the project.")
    return text, "\n".join(lines), levels_clipping_warns(clipping)


class MainWindow(_ProjectIOMixin, _MarkerSetMixin, _OverlayLadderMixin, _ExportMixin, QMainWindow):
    def __init__(self, workspace: Workspace):
        super().__init__()
        self.workspace = workspace
        self.current_project = None
        self.active_blot_id = None
        self.prov_grid_visible = False
        self._legend_zone_visible = False
        self._active_nir_channel = 0
        self._nir_ch_btn_group = None

        self.pending_overlay_ladder_kda = None
        self.overlay_ladder_dialog = None
        self.overlay_ladder_assignment_table = None
        self._histogram_cache: dict = {}    # sha256 → (counts, edges, max_val)
        # (blot.id, channel_index) → (CropRenderArgs, levels-clipping counts)
        # of the last rendered crop preview. Display-only, never saved: the
        # args are compared on read, so a stale entry is never shown.
        self._levels_clipping_cache: dict = {}
        self._dragging_histogram: bool = False
        self._committing_histogram: bool = False
        self._drag_start_levels: dict | None = None

        # Continuous controls (sliders, dial, spinboxes) commit one log entry
        # per gesture instead of one per tick; see gesture_commit.py.
        self._gesture_committer = GestureCommitter(
            commit=self._commit_gesture,
            project_getter=lambda: self.current_project,
            parent=self,
        )
        # Values captured on mouse press on the crop / legend zone rectangles,
        # logged as old_value when that interaction commits (None otherwise).
        self._crop_press_snapshot = None
        self._legend_zone_press_snapshot = None
        # Original Image view pixmaps (screen only; exports never use it).
        self._prov_pixmap_cache = ProvenancePixmapCache(maxsize=4)
        self._prov_pixmap_cache_project = None

        self._update_banner = None
        self._update_pool = QThreadPool.globalInstance()

        self.setWindowTitle("Pystern Blot")
        self.setMinimumSize(900, 600)
        self.resize(1100, 700)

        self.tabs = QTabWidget()
        # Read-only banner above the tabs (project_io_mixin._update_read_only_indicator).
        central = QWidget()
        central_l = QVBoxLayout(central)
        central_l.setContentsMargins(0, 0, 0, 0)
        central_l.setSpacing(0)
        self.read_only_banner = QLabel()
        self.read_only_banner.setWordWrap(True)
        self.read_only_banner.setStyleSheet(
            "QLabel { background: #fff3cd; color: #664d03; "
            "border-bottom: 1px solid #f0c36d; padding: 6px 12px; }"
        )
        self.read_only_banner.setVisible(False)
        central_l.addWidget(self.read_only_banner)
        central_l.addWidget(self.tabs)
        self.setCentralWidget(central)
        self._read_only_holder = None
        self._read_only_notice_shown = False
        # Keep this version (--export-to): set by enable_keep() only.
        self._send_project_id = None
        self._export_to = None
        self._keeping = False
        self._keep_question = None      # the 8-bit box of a live-link Keep
        self._last_kept = None          # {sha256, path, timestamp_utc}
        # Live link (--preview-to, --link): set by start_live_link() only.
        self._live_link = None
        self._canvas_request_error = None
        # Edit locks are released on close; atexit covers other exits.
        atexit.register(self.workspace.release_all_locks)

        # Home tab
        home = self._build_home_tab()
        self.tabs.addTab(home, "Home")

        # Library tab
        library_widget = QWidget()
        library_l = QVBoxLayout(library_widget)
        library_l.setContentsMargins(16, 16, 16, 16)
        library_l.setSpacing(10)

        lib_top = QHBoxLayout()
        lib_title = QLabel("Projects")
        lib_title.setStyleSheet("font-size: 16px; font-weight: 600;")
        lib_top.addWidget(lib_title)

        lib_top.addStretch(1)

        self.lib_manage_archives_btn = QPushButton("Manage Archives…")
        self.lib_manage_archives_btn.clicked.connect(self._open_archive_manager)
        lib_top.addWidget(self.lib_manage_archives_btn)

        self.lib_refresh_btn = QPushButton("Refresh Library")
        self.lib_refresh_btn.clicked.connect(self.refresh_library)
        lib_top.addWidget(self.lib_refresh_btn)

        library_l.addLayout(lib_top)

        self.library_table = QTableWidget()
        self.library_table.setColumnCount(6)
        self.library_table.setHorizontalHeaderLabels([
            "Name", "Project ID", "Created", "Modified", "# Blots", "Path"
        ])
        self.library_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.library_table.setSelectionMode(QTableWidget.SingleSelection)
        self.library_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.library_table.setAlternatingRowColors(True)
        self.library_table.cellDoubleClicked.connect(self._open_project_from_library)
        self.library_table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.library_table.customContextMenuRequested.connect(self._on_library_context_menu)

        library_l.addWidget(self.library_table)

        self._library_tab = library_widget
        self.tabs.addTab(library_widget, "Library")

        # Preferences tab
        lib = QWidget()
        lib_l = QVBoxLayout(lib)
        lib_l.setContentsMargins(16, 16, 16, 16)
        lib_l.setSpacing(10)

        # --- Protein ladder presets ---
        ladder_frame = QFrame()
        ladder_frame.setFrameShape(QFrame.StyledPanel)
        ladder_frame.setStyleSheet("""
            QFrame {
                background: #f7f7f7;
                border: 1px solid #d2d2d2;
                border-radius: 8px;
            }
        """)

        ladder_l = QVBoxLayout(ladder_frame)
        ladder_l.setContentsMargins(10, 10, 10, 10)
        ladder_l.setSpacing(8)

        ladder_title = QLabel("Protein ladder presets")
        ladder_title.setStyleSheet("font-size: 14px; font-weight: 600;")
        ladder_l.addWidget(ladder_title)

        ladder_top = QHBoxLayout()

        ladder_top.addWidget(QLabel("Preset"))

        self.marker_set_combo = QComboBox()
        self.marker_set_combo.setMinimumWidth(260)
        self.marker_set_combo.currentIndexChanged.connect(self._on_marker_set_selected)
        ladder_top.addWidget(self.marker_set_combo)

        self.marker_set_new_btn = QPushButton("New")
        self.marker_set_new_btn.clicked.connect(self._new_marker_set)
        ladder_top.addWidget(self.marker_set_new_btn)

        self.marker_set_duplicate_btn = QPushButton("Duplicate")
        self.marker_set_duplicate_btn.clicked.connect(self._duplicate_marker_set)
        ladder_top.addWidget(self.marker_set_duplicate_btn)

        self.marker_set_delete_btn = QPushButton("Delete")
        self.marker_set_delete_btn.clicked.connect(self._delete_marker_set)
        ladder_top.addWidget(self.marker_set_delete_btn)

        self.marker_set_save_btn = QPushButton("Save")
        self.marker_set_save_btn.clicked.connect(self._save_marker_set_from_ui)
        ladder_top.addWidget(self.marker_set_save_btn)

        ladder_top.addStretch(1)

        ladder_l.addLayout(ladder_top)

        self.marker_set_table = QTableWidget()
        self.marker_set_table.setColumnCount(6)
        self.marker_set_table.setHorizontalHeaderLabels([
            "kDa", "Label", "Visible", "Highlight", "685 / 700", "785 / 800"
        ])
        _ch_tip = (
            "Check to restrict this band to this channel only: the Typhoon "
            "685 / 785 nm laser channel, or the LI-COR 700 / 800 channel. "
            "Leave both unchecked to show on all channels."
        )
        self.marker_set_table.horizontalHeaderItem(4).setToolTip(_ch_tip)
        self.marker_set_table.horizontalHeaderItem(5).setToolTip(_ch_tip)
        self.marker_set_table.setColumnWidth(4, 70)
        self.marker_set_table.setColumnWidth(5, 70)
        self.marker_set_table.setAlternatingRowColors(True)
        ladder_l.addWidget(self.marker_set_table)

        ladder_buttons = QHBoxLayout()

        self.marker_band_add_btn = QPushButton("Add band")
        self.marker_band_add_btn.clicked.connect(self._add_marker_band_row)
        ladder_buttons.addWidget(self.marker_band_add_btn)

        self.marker_band_remove_btn = QPushButton("Remove selected band")
        self.marker_band_remove_btn.clicked.connect(self._remove_selected_marker_band_row)
        ladder_buttons.addWidget(self.marker_band_remove_btn)

        ladder_buttons.addStretch(1)
        ladder_l.addLayout(ladder_buttons)

        lib_l.addWidget(ladder_frame)

        # --- Saved dropdown entries manager ---
        history_frame = QFrame()
        history_frame.setFrameShape(QFrame.StyledPanel)
        history_frame.setStyleSheet("""
            QFrame {
                background: #f7f7f7;
                border: 1px solid #d2d2d2;
                border-radius: 8px;
            }
        """)

        history_fl = QVBoxLayout(history_frame)
        history_fl.setContentsMargins(10, 10, 10, 10)
        history_fl.setSpacing(8)

        history_title = QLabel("Saved dropdown entries")
        history_title.setStyleSheet("font-size: 14px; font-weight: 600;")
        history_fl.addWidget(history_title)

        history_top = QHBoxLayout()
        history_top.addWidget(QLabel("History"))
        self.history_selector = QComboBox()
        self.history_selector.addItem("Legend text")
        self.history_selector.addItem("Protein labels")
        self.history_selector.addItem("Antibody names")
        self.history_selector.currentIndexChanged.connect(self._on_history_selector_changed)
        history_top.addWidget(self.history_selector)
        history_top.addStretch(1)
        history_fl.addLayout(history_top)

        self.history_list = QListWidget()
        self.history_list.setDragDropMode(QListWidget.InternalMove)
        self.history_list.setAlternatingRowColors(True)
        self.history_list.model().rowsMoved.connect(self._on_history_reordered)
        history_fl.addWidget(self.history_list)

        history_btn_row = QHBoxLayout()
        self.history_delete_btn = QPushButton("Delete selected")
        self.history_delete_btn.clicked.connect(self._on_history_delete)
        history_btn_row.addWidget(self.history_delete_btn)

        self.history_rename_btn = QPushButton("Rename selected")
        self.history_rename_btn.clicked.connect(self._on_history_rename)
        history_btn_row.addWidget(self.history_rename_btn)

        self.history_move_up_btn = QPushButton("Move up")
        self.history_move_up_btn.clicked.connect(self._on_history_move_up)
        history_btn_row.addWidget(self.history_move_up_btn)

        self.history_move_down_btn = QPushButton("Move down")
        self.history_move_down_btn.clicked.connect(self._on_history_move_down)
        history_btn_row.addWidget(self.history_move_down_btn)

        history_btn_row.addStretch(1)
        history_fl.addLayout(history_btn_row)

        history_hint = QLabel("Drag rows to reorder. Changes save immediately.")
        history_hint.setStyleSheet("color: #6b7280; font-size: 10px;")
        history_fl.addWidget(history_hint)

        lib_l.addWidget(history_frame)

        # --- Software updates ---
        update_frame = QFrame()
        update_frame.setFrameShape(QFrame.StyledPanel)
        update_frame.setStyleSheet("""
            QFrame {
                background: #f7f7f7;
                border: 1px solid #d2d2d2;
                border-radius: 8px;
            }
        """)

        update_fl = QVBoxLayout(update_frame)
        update_fl.setContentsMargins(10, 10, 10, 10)
        update_fl.setSpacing(8)

        update_title = QLabel("Software updates")
        update_title.setStyleSheet("font-size: 14px; font-weight: 600;")
        update_fl.addWidget(update_title)

        self.update_check_cb = QCheckBox("Check GitHub for updates on startup")
        self.update_check_cb.setChecked(update_prefs.update_check_enabled())
        self.update_check_cb.toggled.connect(self._on_update_check_toggled)
        update_fl.addWidget(self.update_check_cb)

        self.update_check_now_btn = QPushButton("Check for updates now")
        self.update_check_now_btn.clicked.connect(lambda: self._start_update_check(manual=True))
        update_fl.addWidget(self.update_check_now_btn)

        update_hint = QLabel(
            "Checks the latest release at github.com/TheBrickalista/PysternBlot. "
            "One network request; nothing about you is sent."
        )
        update_hint.setStyleSheet("color: #6b7280; font-size: 10px;")
        update_hint.setWordWrap(True)
        update_fl.addWidget(update_hint)

        lib_l.addWidget(update_frame)

        # Final Result tab
        final = QWidget()
        final_l = QVBoxLayout(final)

        final_top = QHBoxLayout()

        self.border_cb = QCheckBox("Outline")
        self.border_cb.toggled.connect(self._on_border_toggled)
        final_top.addWidget(self.border_cb)

        final_top.addWidget(QLabel("Width"))

        self.border_width_spin = QSpinBox()
        self.border_width_spin.setRange(1, 10)
        self.border_width_spin.setValue(1)
        self.border_width_spin.valueChanged.connect(self._on_border_width_changed)
        self.border_width_spin.editingFinished.connect(self._flush_gesture)
        final_top.addWidget(self.border_width_spin)

        self.final_refresh_btn = QPushButton("Refresh")
        # lambda: clicked(bool) must not reach refresh_previews' regenerate parameter
        self.final_refresh_btn.clicked.connect(lambda: self.refresh_previews())
        final_top.addWidget(self.final_refresh_btn)

        # Figure reference: where this panel appears in the publication.
        final_top.addWidget(QLabel("Figure"))
        self.figure_reference_edit = QLineEdit()
        self.figure_reference_edit.setPlaceholderText("e.g. Fig. 2B")
        self.figure_reference_edit.setToolTip(
            "Where this panel appears in the publication (e.g. Fig. 2B, Fig. S3A). "
            "Shown in the integrity report.")
        self.figure_reference_edit.setFixedWidth(90)
        self.figure_reference_edit.editingFinished.connect(self._on_figure_reference_edited)
        final_top.addWidget(self.figure_reference_edit)

        # Canvas: the panel's final printed size (canvas.py); "No canvas"
        # keeps the figure sized by its images, as before.
        self.canvas_btn = QPushButton("Canvas…")
        self.canvas_btn.setToolTip("Final printed size of the panel (journal preset or custom)")
        self.canvas_btn.clicked.connect(self.open_canvas_dialog)
        final_top.addWidget(self.canvas_btn)

        self.export_png_btn = QPushButton("Export PNG")
        self.export_png_btn.clicked.connect(self.export_final_png)
        final_top.addWidget(self.export_png_btn)

        self.export_pdf_btn = QPushButton("Export PDF")
        self.export_pdf_btn.clicked.connect(self.export_final_pdf)
        final_top.addWidget(self.export_pdf_btn)

        # Shown only when launched with --export-to (enable_keep).
        self.keep_btn = QPushButton("Keep this version")
        self.keep_btn.clicked.connect(self.keep_this_version)
        self.keep_btn.setVisible(False)
        final_top.addWidget(self.keep_btn)
        # Kept for compatibility: the button was "Send to Pyblication".
        self.send_to_pyblication_btn = self.keep_btn

        self.export_svg_btn = QPushButton("Export SVG")
        self.export_svg_btn.clicked.connect(self.export_final_svg)
        final_top.addWidget(self.export_svg_btn)

        self.export_eps_btn = QPushButton("Export EPS")
        self.export_eps_btn.setToolTip(
            "Vector EPS for journals that require it: text converted to outlines "
            "(to edit text, export PDF or SVG)")
        self.export_eps_btn.clicked.connect(self.export_final_eps)
        final_top.addWidget(self.export_eps_btn)

        self.export_integrity_btn = QPushButton("Export Integrity Report")
        self.export_integrity_btn.clicked.connect(self.export_integrity_report)
        final_top.addWidget(self.export_integrity_btn)

        self.export_detailed_integrity_btn = QPushButton("Export Detailed Report")
        self.export_detailed_integrity_btn.clicked.connect(self.export_detailed_integrity_report)
        final_top.addWidget(self.export_detailed_integrity_btn)

        self.export_transparency_btn = QPushButton("Export Blot Transparency…")
        self.export_transparency_btn.setToolTip(
            "A PDF with the full, uncropped membrane of every blot and channel in the figure, "
            "with molecular-weight markers (Journal of Cell Science \u201cBlot transparency\u201d), "
            "and the integrity report it cites")
        self.export_transparency_btn.clicked.connect(self.export_blot_transparency)
        final_top.addWidget(self.export_transparency_btn)

        final_top.addStretch(1)

        final_l.addLayout(final_top)

        self.canvas_status_label = QLabel("No canvas")
        self.canvas_status_label.setStyleSheet("color: #374151; font-size: 11px;")
        final_l.addWidget(self.canvas_status_label)

        self.scale_warning_label = QLabel()
        self.scale_warning_label.setWordWrap(True)
        self.scale_warning_label.setStyleSheet("color: #92400e; font-weight: bold; font-size: 11px;")
        self.scale_warning_label.setVisible(False)
        final_l.addWidget(self.scale_warning_label)

        self.view = ZoomableGraphicsView()
        # Keep the figure's on-screen rendering as before (QGraphicsView's
        # default: text antialiasing only); the class adds zoom/pan/fit mode.
        self.view.setRenderHints(QPainter.RenderHint.TextAntialiasing)
        self.view.setToolTip("Scroll to pan  •  Shift+Scroll to zoom  •  Double-click to fit")
        final_l.addWidget(self.view)

        self.tabs.addTab(final, "Figure")

        # Provenance tab
        prov = QWidget()
        prov_l = QVBoxLayout(prov)

        def _make_vsep() -> QFrame:
            sep = QFrame()
            sep.setFrameShape(QFrame.VLine)
            sep.setFrameShadow(QFrame.Sunken)
            sep.setStyleSheet("color: #c8c8c8;")
            sep.setFixedWidth(2)
            return sep

        prov_rows = QVBoxLayout()
        prov_rows.setSpacing(4)

        # --- Row 1: blot identity ---
        prov_row1 = QHBoxLayout()
        prov_row1.setSpacing(6)

        prov_row1.addWidget(QLabel("Blot"))
        self.prov_blot_combo = QComboBox()
        self.prov_blot_combo.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.prov_blot_combo.view().setTextElideMode(Qt.ElideNone)
        self.prov_blot_combo.currentIndexChanged.connect(self._on_active_blot_changed)
        prov_row1.addWidget(self.prov_blot_combo)

        self.prov_up_btn = QPushButton("Up")
        self.prov_up_btn.clicked.connect(self._move_active_blot_up)
        prov_row1.addWidget(self.prov_up_btn)

        self.prov_down_btn = QPushButton("Down")
        self.prov_down_btn.clicked.connect(self._move_active_blot_down)
        prov_row1.addWidget(self.prov_down_btn)

        self.prov_rename_btn = QPushButton("Rename…")
        self.prov_rename_btn.setToolTip("Set a display name for this blot (cosmetic only — does not affect the source file or integrity report)")
        self.prov_rename_btn.clicked.connect(self._on_blot_rename)
        prov_row1.addWidget(self.prov_rename_btn)

        prov_row1.addSpacing(10)
        self._nir_ch_sep = _make_vsep()
        prov_row1.addWidget(self._nir_ch_sep)
        prov_row1.addSpacing(10)

        # NIR channel selector — hidden for ECL blots, shown for multi-channel NIR
        self._nir_ch_widget = QWidget()
        self._nir_ch_layout = QHBoxLayout(self._nir_ch_widget)
        self._nir_ch_layout.setContentsMargins(0, 0, 8, 0)
        self._nir_ch_layout.setSpacing(6)
        self._nir_ch_widget.setVisible(False)
        self._nir_ch_sep.setVisible(False)
        prov_row1.addWidget(self._nir_ch_widget)

        prov_row1.addStretch(1)

        # --- Row 2: export controls ---
        prov_row2 = QHBoxLayout()
        prov_row2.setSpacing(6)

        self.legend_zone_cb = QCheckBox("Legend export zone")
        self.legend_zone_cb.setToolTip(
            "Show a second, draggable zone (blue) used to export a region of the "
            "original image with the panel legend drawn above it."
        )
        self.legend_zone_cb.toggled.connect(self._on_legend_zone_toggled)
        prov_row2.addWidget(self.legend_zone_cb)

        self.legend_zone_markers_cb = QCheckBox("MW markers")
        self.legend_zone_markers_cb.setChecked(True)
        self.legend_zone_markers_cb.setEnabled(False)
        self.legend_zone_markers_cb.setToolTip(
            "Include MW marker ticks/labels in the Export Zone + Legend PNG."
        )
        self.legend_zone_markers_cb.toggled.connect(self._on_legend_zone_markers_toggled)
        prov_row2.addWidget(self.legend_zone_markers_cb)

        self.legend_zone_side_combo = QComboBox()
        self.legend_zone_side_combo.addItem("Left", "left")
        self.legend_zone_side_combo.addItem("Right", "right")
        self.legend_zone_side_combo.setEnabled(False)
        self.legend_zone_side_combo.setToolTip("Which side of the image the MW markers appear on in the export.")
        self.legend_zone_side_combo.currentIndexChanged.connect(self._on_legend_zone_side_changed)
        prov_row2.addWidget(self.legend_zone_side_combo)

        self.export_legend_zone_btn = QPushButton("Export Zone + Legend")
        self.export_legend_zone_btn.setToolTip(
            "Export the Legend export zone region with the panel legend drawn above it."
        )
        self.export_legend_zone_btn.clicked.connect(self.export_legend_zone_png)
        prov_row2.addWidget(self.export_legend_zone_btn)

        self.export_original_tiff_btn = QPushButton("Export Annotated Context TIFF")
        self.export_original_tiff_btn.setToolTip(
            "Renders the original image with the current display settings applied and the "
            "crop rectangle and MW markers burned in. For the unmodified source file, use "
            "\"Export Source File\" instead."
        )
        self.export_original_tiff_btn.clicked.connect(self.export_current_original_tiff)
        prov_row2.addWidget(self.export_original_tiff_btn)

        self.export_all_original_tiff_btn = QPushButton("Export All Annotated Context")
        self.export_all_original_tiff_btn.setToolTip(
            "Renders every blot's original image with the current display settings applied "
            "and the crop rectangle and MW markers burned in. For the unmodified source "
            "files, use \"Export All Source Files\" instead."
        )
        self.export_all_original_tiff_btn.clicked.connect(self.export_all_original_tiffs)
        prov_row2.addWidget(self.export_all_original_tiff_btn)

        self.export_source_asset_btn = QPushButton("Export Source File")
        self.export_source_asset_btn.setToolTip(
            "Exports the imported file byte for byte, with no display settings, "
            "annotations or format conversion applied."
        )
        self.export_source_asset_btn.clicked.connect(self.export_current_source_asset)
        prov_row2.addWidget(self.export_source_asset_btn)

        self.export_all_source_assets_btn = QPushButton("Export All Source Files")
        self.export_all_source_assets_btn.setToolTip(
            "Exports the imported file byte for byte, with no display settings, "
            "annotations or format conversion applied."
        )
        self.export_all_source_assets_btn.clicked.connect(self.export_all_source_assets)
        prov_row2.addWidget(self.export_all_source_assets_btn)

        prov_row2.addStretch(1)

        # --- Row 3: image transforms + blot metadata ---
        prov_row3 = QHBoxLayout()
        prov_row3.setSpacing(6)

        prov_row3.addWidget(QLabel("Rotate"))

        self.prov_rotate_dial = QDial()
        self.prov_rotate_dial.setRange(-100, 100)   # maps to -10.0° to +10.0°
        self.prov_rotate_dial.setSingleStep(1)
        self.prov_rotate_dial.setNotchesVisible(True)
        self.prov_rotate_dial.valueChanged.connect(self._on_rotation_changed)
        self.prov_rotate_dial.sliderReleased.connect(self._flush_gesture)
        prov_row3.addWidget(self.prov_rotate_dial)

        self.prov_rotate_label = QLineEdit("0.0")
        self.prov_rotate_label.setFixedWidth(52)
        self.prov_rotate_label.setAlignment(Qt.AlignRight)
        self.prov_rotate_label.setValidator(QDoubleValidator(-10.0, 10.0, 1))
        self.prov_rotate_label.setToolTip("Rotation angle in degrees (−10.0 to +10.0). Edit directly or use the dial.")
        self.prov_rotate_label.editingFinished.connect(self._on_rotate_label_edited)
        prov_row3.addWidget(self.prov_rotate_label)
        prov_row3.addWidget(QLabel("°"))

        prov_row3.addSpacing(8)

        self._rotate_ccw_btn = QPushButton("↺")
        self._rotate_ccw_btn.setFixedWidth(32)
        self._rotate_ccw_btn.setToolTip("Rotate 90° counter-clockwise")
        self._rotate_ccw_btn.clicked.connect(self._on_rotate_ccw)
        prov_row3.addWidget(self._rotate_ccw_btn)

        self._rotate_cw_btn = QPushButton("↻")
        self._rotate_cw_btn.setFixedWidth(32)
        self._rotate_cw_btn.setToolTip("Rotate 90° clockwise")
        self._rotate_cw_btn.clicked.connect(self._on_rotate_cw)
        prov_row3.addWidget(self._rotate_cw_btn)

        self._flip_h_btn = QPushButton("⇔")
        self._flip_h_btn.setFixedWidth(32)
        self._flip_h_btn.setCheckable(True)
        self._flip_h_btn.setToolTip("Flip horizontal (mirror left-right)")
        self._flip_h_btn.clicked.connect(self._on_flip_horizontal)
        prov_row3.addWidget(self._flip_h_btn)

        self._flip_v_btn = QPushButton("↕")
        self._flip_v_btn.setFixedWidth(32)
        self._flip_v_btn.setCheckable(True)
        self._flip_v_btn.setToolTip("Flip vertical (mirror top-bottom)")
        self._flip_v_btn.clicked.connect(self._on_flip_vertical)
        prov_row3.addWidget(self._flip_v_btn)

        prov_row3.addSpacing(8)

        self.prov_grid_cb = QCheckBox("Grid")
        self.prov_grid_cb.toggled.connect(self._on_prov_grid_toggled)
        prov_row3.addWidget(self.prov_grid_cb)

        self.prov_fit_btn = QPushButton("Fit")
        self.prov_fit_btn.clicked.connect(lambda: self.prov_view.fit_scene())
        self.prov_fit_btn.setToolTip("Fit image in view (or double-click the canvas)")
        prov_row3.addWidget(self.prov_fit_btn)

        prov_row3.addSpacing(10)
        prov_row3.addWidget(_make_vsep())
        prov_row3.addSpacing(10)

        prov_row3.addWidget(QLabel("Protein"))
        self.protein_label_combo = QComboBox()
        self.protein_label_combo.setEditable(True)
        self.protein_label_combo.setInsertPolicy(QComboBox.NoInsert)
        self.protein_label_combo.setMinimumWidth(180)
        self.protein_label_combo.lineEdit().editingFinished.connect(self._on_protein_label_changed)
        self.protein_label_combo.activated.connect(self._on_protein_label_changed)
        prov_row3.addWidget(self.protein_label_combo)

        prov_row3.addWidget(QLabel("Antibody"))
        self.antibody_name_combo = QComboBox()
        self.antibody_name_combo.setEditable(True)
        self.antibody_name_combo.setInsertPolicy(QComboBox.NoInsert)
        self.antibody_name_combo.setMinimumWidth(180)
        self.antibody_name_combo.lineEdit().editingFinished.connect(self._on_antibody_name_changed)
        self.antibody_name_combo.activated.connect(self._on_antibody_name_changed)
        prov_row3.addWidget(self.antibody_name_combo)

        prov_row3.addWidget(QLabel("Size"))

        self.protein_font_size_spin = QSpinBox()
        self.protein_font_size_spin.setRange(4, 48)
        self.protein_font_size_spin.setValue(9)
        self.protein_font_size_spin.valueChanged.connect(self._on_protein_font_size_changed)
        self.protein_font_size_spin.editingFinished.connect(self._flush_gesture)
        prov_row3.addWidget(self.protein_font_size_spin)

        self.include_in_final_cb = QCheckBox("Include in final figure")
        self.include_in_final_cb.setChecked(True)
        self.include_in_final_cb.toggled.connect(self._on_include_in_final_toggled)
        prov_row3.addWidget(self.include_in_final_cb)

        prov_row3.addStretch(1)

        prov_rows.addLayout(prov_row1)
        prov_rows.addLayout(prov_row2)
        prov_rows.addLayout(prov_row3)

        prov_info_row = QHBoxLayout()
        self.prov_label = QLabel("Current blot: —")
        self.prov_8bit_badge = QLabel("⚠ 8-bit")
        self.prov_8bit_badge.setStyleSheet("color: #b45309; font-weight: bold; font-size: 11px;")
        self.prov_8bit_badge.setVisible(False)
        self.prov_saturation_badge = QLabel("⚠ Saturated")
        self.prov_saturation_badge.setStyleSheet("color: #b45309; font-weight: bold; font-size: 11px;")
        self.prov_saturation_badge.setVisible(False)
        prov_info_row.addWidget(self.prov_label)
        prov_info_row.addWidget(self.prov_8bit_badge)
        prov_info_row.addWidget(self.prov_saturation_badge)
        prov_info_row.addStretch(1)

        # --- Display controls frame ---
        display_frame = QFrame()
        self._display_frame = display_frame
        display_frame.setFrameShape(QFrame.StyledPanel)
        display_frame.setStyleSheet("""
            QFrame {
                background: #f4f4f4;
                border: 1px solid #d2d2d2;
                border-radius: 8px;
            }
        """)
        display_layout = QVBoxLayout(display_frame)
        display_layout.setContentsMargins(10, 8, 10, 10)
        display_layout.setSpacing(8)

        self.display_toggle_btn = QToolButton()
        self.display_toggle_btn.setCheckable(True)
        self.display_toggle_btn.setChecked(True)
        self.display_toggle_btn.setText("⌄   Display")
        self.display_toggle_btn.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.display_toggle_btn.setCursor(Qt.PointingHandCursor)
        self.display_toggle_btn.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.display_toggle_btn.setStyleSheet('''
            QToolButton {
                border: none;
                background: transparent;
                font-weight: 600;
                font-size: 12px;
                color: #333333;
                text-align: left;
                padding: 3px 6px;
                border-radius: 5px;
            }
            QToolButton:hover   { background: #e6e6e6; }
            QToolButton:pressed { background: #dadada; }
        ''')
        self.display_toggle_btn.toggled.connect(self._on_display_section_toggled)
        display_layout.addWidget(self.display_toggle_btn)

        display_body = QWidget()
        display_body.setStyleSheet("border: none; background: transparent;")
        display_body_l = QVBoxLayout(display_body)
        display_body_l.setContentsMargins(0, 0, 0, 0)
        display_body_l.setSpacing(8)
        self._display_body = display_body

        # Row 1: Overlay + Alpha
        row1 = QHBoxLayout()
        row1.setSpacing(10)

        self.overlay_cb = QCheckBox("Overlay")
        self.overlay_cb.toggled.connect(self.toggle_overlay)
        row1.addWidget(self.overlay_cb)

        alpha_lbl = QLabel("Alpha")
        alpha_lbl.setMinimumWidth(45)
        row1.addWidget(alpha_lbl)

        self.alpha_slider = QSlider(Qt.Horizontal)
        self.alpha_slider.setMinimum(0)
        self.alpha_slider.setMaximum(100)
        self.alpha_slider.setValue(100)
        self.alpha_slider.setFixedWidth(160)
        self.alpha_slider.valueChanged.connect(self.change_overlay_alpha)
        self.alpha_slider.sliderReleased.connect(self._flush_gesture)
        row1.addWidget(self.alpha_slider)

        self.alpha_value_lbl = QLabel("100")
        self.alpha_value_lbl.setMinimumWidth(30)
        row1.addWidget(self.alpha_value_lbl)

        row1.addStretch(1)
        display_body_l.addLayout(row1)

        # Row 2: Invert + Gamma
        row2 = QHBoxLayout()
        row2.setSpacing(10)

        self.invert_cb = QCheckBox("Invert")
        self.invert_cb.toggled.connect(self._on_invert_toggled)
        row2.addWidget(self.invert_cb)

        gamma_lbl = QLabel("Gamma")
        gamma_lbl.setMinimumWidth(45)
        row2.addWidget(gamma_lbl)

        self.levels_gamma_slider = QSlider(Qt.Horizontal)
        self.levels_gamma_slider.setRange(10, 300)
        self.levels_gamma_slider.setValue(100)
        self.levels_gamma_slider.setFixedWidth(160)
        self.levels_gamma_slider.valueChanged.connect(self._on_levels_changed)
        self.levels_gamma_slider.sliderReleased.connect(self._flush_gesture)
        row2.addWidget(self.levels_gamma_slider)

        self.gamma_value_lbl = QLabel("1.00")
        self.gamma_value_lbl.setMinimumWidth(40)
        row2.addWidget(self.gamma_value_lbl)

        self.gamma_warning_badge = QLabel("⚠ γ≠1 (disclose)")
        self.gamma_warning_badge.setStyleSheet("color: #b45309; font-weight: bold; font-size: 11px;")
        self.gamma_warning_badge.setVisible(False)
        self.gamma_warning_badge.setToolTip(
            "Nonlinear gamma adjustment active. Permitted for display, but must be "
            "disclosed in the figure legend or Methods per journal image-integrity "
            "guidelines (Nature, JCB). Not suitable for densitometric quantification."
        )
        row2.addWidget(self.gamma_warning_badge)

        row2.addStretch(1)
        display_body_l.addLayout(row2)

        # Row 3: Black + White
        row3 = QHBoxLayout()
        row3.setSpacing(10)

        black_lbl = QLabel("Min")
        black_lbl.setMinimumWidth(45)
        row3.addWidget(black_lbl)

        self.levels_black_slider = QSlider(Qt.Horizontal)
        self.levels_black_slider.setRange(0, 65535)
        self.levels_black_slider.setValue(0)
        self.levels_black_slider.setFixedWidth(180)
        self.levels_black_slider.valueChanged.connect(self._on_levels_changed)
        self.levels_black_slider.sliderReleased.connect(self._flush_gesture)
        row3.addWidget(self.levels_black_slider)

        self.black_value_edit = QLineEdit("0")
        self.black_value_edit.setFixedWidth(52)
        self.black_value_edit.setAlignment(Qt.AlignRight)
        self.black_value_edit.setValidator(QIntValidator(0, 65535))
        self.black_value_edit.editingFinished.connect(self._on_black_value_edited)
        row3.addWidget(self.black_value_edit)

        row3.addSpacing(16)

        white_lbl = QLabel("Max")
        white_lbl.setMinimumWidth(45)
        row3.addWidget(white_lbl)

        self.levels_white_slider = QSlider(Qt.Horizontal)
        self.levels_white_slider.setRange(0, 65535)
        self.levels_white_slider.setValue(65535)
        self.levels_white_slider.setFixedWidth(180)
        self.levels_white_slider.valueChanged.connect(self._on_levels_changed)
        self.levels_white_slider.sliderReleased.connect(self._flush_gesture)
        row3.addWidget(self.levels_white_slider)

        self.white_value_edit = QLineEdit("65535")
        self.white_value_edit.setFixedWidth(52)
        self.white_value_edit.setAlignment(Qt.AlignRight)
        self.white_value_edit.setValidator(QIntValidator(0, 65535))
        self.white_value_edit.editingFinished.connect(self._on_white_value_edited)
        row3.addWidget(self.white_value_edit)

        row3.addSpacing(16)
        # Live levels-clipping readout of the displayed crop (display-only).
        self.levels_clipping_lbl = QLabel("")
        self.levels_clipping_lbl.setStyleSheet(_CLIPPING_STYLE_OK)
        row3.addWidget(self.levels_clipping_lbl)

        row3.addStretch(1)
        display_body_l.addLayout(row3)

        # Row 4: the membrane overlay's own display (overlay_display.py);
        # enabled only when the blot has an overlay.
        row4 = QHBoxLayout()
        row4.setSpacing(10)

        ov_lbl = QLabel("Overlay Min")
        ov_lbl.setMinimumWidth(45)
        row4.addWidget(ov_lbl)

        self.overlay_black_slider = QSlider(Qt.Horizontal)
        self.overlay_black_slider.setRange(0, 65535)
        self.overlay_black_slider.setFixedWidth(120)
        self.overlay_black_slider.valueChanged.connect(self._on_overlay_black_changed)
        self.overlay_black_slider.sliderReleased.connect(self._flush_gesture)
        row4.addWidget(self.overlay_black_slider)

        self.overlay_black_edit = QLineEdit("0")
        self.overlay_black_edit.setFixedWidth(52)
        self.overlay_black_edit.setAlignment(Qt.AlignRight)
        self.overlay_black_edit.setValidator(QIntValidator(0, 65535))
        self.overlay_black_edit.editingFinished.connect(self._on_overlay_black_edited)
        row4.addWidget(self.overlay_black_edit)

        row4.addWidget(QLabel("Max"))
        self.overlay_white_slider = QSlider(Qt.Horizontal)
        self.overlay_white_slider.setRange(0, 65535)
        self.overlay_white_slider.setValue(65535)
        self.overlay_white_slider.setFixedWidth(120)
        self.overlay_white_slider.valueChanged.connect(self._on_overlay_white_changed)
        self.overlay_white_slider.sliderReleased.connect(self._flush_gesture)
        row4.addWidget(self.overlay_white_slider)

        self.overlay_white_edit = QLineEdit("65535")
        self.overlay_white_edit.setFixedWidth(52)
        self.overlay_white_edit.setAlignment(Qt.AlignRight)
        self.overlay_white_edit.setValidator(QIntValidator(0, 65535))
        self.overlay_white_edit.editingFinished.connect(self._on_overlay_white_edited)
        row4.addWidget(self.overlay_white_edit)

        row4.addWidget(QLabel("Gamma"))
        self.overlay_gamma_slider = QSlider(Qt.Horizontal)
        self.overlay_gamma_slider.setRange(10, 300)
        self.overlay_gamma_slider.setValue(100)
        self.overlay_gamma_slider.setFixedWidth(90)
        self.overlay_gamma_slider.valueChanged.connect(self._on_overlay_gamma_changed)
        self.overlay_gamma_slider.sliderReleased.connect(self._flush_gesture)
        row4.addWidget(self.overlay_gamma_slider)

        self.overlay_gamma_lbl = QLabel("1.00")
        self.overlay_gamma_lbl.setMinimumWidth(32)
        row4.addWidget(self.overlay_gamma_lbl)

        self.overlay_invert_cb = QCheckBox("Invert")
        self.overlay_invert_cb.toggled.connect(self._on_overlay_invert_toggled)
        row4.addWidget(self.overlay_invert_cb)

        self.overlay_auto_btn = QPushButton("Auto")
        self.overlay_auto_btn.setToolTip(
            "Set the overlay's levels from its own intensities, sampled at the "
            "current crop (membrane white, markers dark). Recorded in the log.")
        self.overlay_auto_btn.clicked.connect(self._on_overlay_auto)
        row4.addWidget(self.overlay_auto_btn)

        row4.addStretch(1)
        display_body_l.addLayout(row4)
        self._overlay_display_widgets = (
            self.overlay_black_slider, self.overlay_black_edit, self.overlay_white_slider,
            self.overlay_white_edit, self.overlay_gamma_slider, self.overlay_invert_cb,
            self.overlay_auto_btn, ov_lbl,
        )
        self._overlay_bit_depths: dict[str, int] = {}
        for widget in self._overlay_display_widgets:
            widget.setEnabled(False)

        hist_header = QHBoxLayout()
        hist_header.addStretch(1)
        self.hist_log_cb = QCheckBox("Log scale")
        self.hist_log_cb.setChecked(True)
        self.hist_log_cb.toggled.connect(
            lambda checked: self.levels_histogram.set_log_scale(checked)
        )
        hist_header.addWidget(self.hist_log_cb)
        display_body_l.addLayout(hist_header)

        self.levels_histogram = LevelsHistogramWidget()
        self.levels_histogram.gate_changed.connect(self._on_histogram_gate_changed)
        self.levels_histogram.gate_commit.connect(self._on_histogram_gate_commit)
        display_body_l.addWidget(self.levels_histogram)

        display_layout.addWidget(display_body)

        # --- Overlay ladder annotation compact controls ---
        overlay_ladder_frame = QFrame()
        overlay_ladder_frame.setFrameShape(QFrame.StyledPanel)
        overlay_ladder_frame.setStyleSheet("""
            QFrame {
                background: #f4f4f4;
                border: 1px solid #d2d2d2;
                border-radius: 8px;
            }
        """)

        overlay_ladder_l = QHBoxLayout(overlay_ladder_frame)
        overlay_ladder_l.setContentsMargins(10, 8, 10, 8)
        overlay_ladder_l.setSpacing(10)

        overlay_ladder_title = QLabel("Overlay ladder")
        overlay_ladder_title.setStyleSheet("font-weight: 600; color: #333333;")
        overlay_ladder_l.addWidget(overlay_ladder_title)

        overlay_ladder_l.addWidget(QLabel("Preset"))

        self.overlay_ladder_combo = QComboBox()
        self.overlay_ladder_combo.setMinimumWidth(260)
        overlay_ladder_l.addWidget(self.overlay_ladder_combo)

        self.overlay_ladder_show_labels_cb = QCheckBox("Show labels")
        self.overlay_ladder_show_labels_cb.setChecked(True)
        overlay_ladder_l.addWidget(self.overlay_ladder_show_labels_cb)

        self.overlay_ladder_only_highlight_cb = QCheckBox("Only highlighted")
        overlay_ladder_l.addWidget(self.overlay_ladder_only_highlight_cb)

        self.overlay_ladder_right_side_cb = QCheckBox("Markers on right")
        overlay_ladder_l.addWidget(self.overlay_ladder_right_side_cb)

        self.overlay_ladder_save_btn = QPushButton("Save options")
        self.overlay_ladder_save_btn.clicked.connect(self._save_overlay_ladder_options)
        overlay_ladder_l.addWidget(self.overlay_ladder_save_btn)

        self.overlay_ladder_edit_btn = QPushButton("Edit assignments…")
        self.overlay_ladder_edit_btn.clicked.connect(self._open_overlay_ladder_dialog)
        overlay_ladder_l.addWidget(self.overlay_ladder_edit_btn)

        overlay_ladder_l.addSpacing(16)
        overlay_ladder_l.addWidget(QLabel("MW label size"))

        self.mw_label_size_spin = QSpinBox()
        self.mw_label_size_spin.setRange(4, 72)
        self.mw_label_size_spin.setValue(24)
        self.mw_label_size_spin.setSuffix(" pt")
        self.mw_label_size_spin.valueChanged.connect(self._on_mw_label_size_changed)
        self.mw_label_size_spin.editingFinished.connect(self._flush_gesture)
        overlay_ladder_l.addWidget(self.mw_label_size_spin)

        overlay_ladder_l.addStretch(1)

        self.prov_view = ZoomableGraphicsView()
        self.prov_view.setToolTip("Scroll to pan  •  Shift+Scroll to zoom  •  Double-click to fit")
        self.prov_view.setMinimumHeight(200)
        self.prov_view.viewport().installEventFilter(self)

        prov_splitter = QSplitter(Qt.Vertical)
        self._prov_splitter = prov_splitter
        prov_splitter.setChildrenCollapsible(False)

        prov_top = QWidget()
        prov_top_l = QVBoxLayout(prov_top)
        prov_top_l.setContentsMargins(0, 0, 0, 0)
        prov_top_l.addLayout(prov_rows)
        prov_top_l.addLayout(prov_info_row)
        prov_top_l.addWidget(display_frame)
        prov_top_l.addWidget(overlay_ladder_frame)
        prov_top.setMinimumHeight(120)

        prov_splitter.addWidget(prov_top)
        prov_splitter.addWidget(self.prov_view)
        prov_splitter.setStretchFactor(0, 0)
        prov_splitter.setStretchFactor(1, 1)

        prov_l.addWidget(prov_splitter, 1)

        self.tabs.addTab(prov, "Original Image")

        # Legend tab
        self.legend_tab = LegendTab()
        self.legend_tab.changed.connect(self._on_legend_changed)
        self.legend_tab.font_size_edited.connect(self._on_legend_font_size_edited)
        self.tabs.addTab(self.legend_tab, "Legend")

        self.tabs.addTab(lib, "Preferences")

        # About tab
        self._about_tab = self._build_about_tab()
        self.tabs.addTab(self._about_tab, "About")

        self._toolbar()

        self.refresh_library()

        self.refresh_marker_sets()

        self._history_reload_list()

    def _build_home_tab(self) -> QWidget:
        container = QWidget()
        root = QVBoxLayout(container)
        root.setContentsMargins(30, 30, 30, 30)
        root.setSpacing(14)
        self._home_root_layout = root

        root.addStretch(1)

        # --- Logo ---
        logo_label = QLabel()
        logo_label.setAlignment(Qt.AlignCenter)

        logo_path = Path(str(files("pysternblot").joinpath("resources/pb_logo.png")))
        if logo_path.exists():
            pm = QPixmap(str(logo_path))
            if not pm.isNull():
                pm = pm.scaledToWidth(500, Qt.SmoothTransformation)
                logo_label.setPixmap(pm)
            else:
                logo_label.setText("Logo load failed")
        else:
            logo_label.setText("Logo not found")

        root.addWidget(logo_label)

        # Title block
        title_wrap = QWidget()
        title_layout = QVBoxLayout(title_wrap)
        title_layout.setContentsMargins(0, 0, 0, 0)
        title_layout.setSpacing(8)

        title = QLabel(f"Pystern Blot - {_APP_VERSION}")
        title.setAlignment(Qt.AlignCenter)
        title.setStyleSheet("font-size: 28px; font-weight: 700; color: #222222;")
        title_layout.addWidget(title)

        subtitle = QLabel(
            "<p style='text-align:center; color:#666666; font-size:13px;'>"
            "A scientific image processing tool for western blot figure preparation,<br>"
            "with full provenance tracking, audit logging, and integrity reporting.<br>"
            "Designed for reproducibility and compliance with journal data integrity requirements."
            "</p>"
        )
        subtitle.setTextFormat(Qt.RichText)
        subtitle.setAlignment(Qt.AlignCenter)
        subtitle.setWordWrap(True)
        title_layout.addWidget(subtitle)

        copyright_lbl = QLabel(
            "<p>Copyright &copy; 2026 Etienne Boulter, Chlo&eacute; C. F&eacute;ral, IRCAN Inserm U1081</p>"
            "<p>This software is distributed under the <b>GNU General Public License v3 (GPLv3)</b>.<br>"
            "This software is provided without warranty of any kind.</p>"
        )
        copyright_lbl.setAlignment(Qt.AlignCenter)
        copyright_lbl.setWordWrap(True)
        copyright_lbl.setTextFormat(Qt.RichText)
        root.addWidget(title_wrap)

        root.addWidget(copyright_lbl)

        # Button row
        btn_row_wrap = QWidget()
        btn_row = QHBoxLayout(btn_row_wrap)
        btn_row.setContentsMargins(0, 0, 0, 0)
        btn_row.setSpacing(18)

        btn_row.addStretch(1)

        new_btn = self._make_home_button("New Project", self.new_project)
        open_btn = self._make_home_button("Open Project", self._goto_library_tab)
        open_btn.setToolTip(
            "Browse projects in this workspace.\n"
            "To open a project from elsewhere on disk, use Open Project… in the toolbar."
        )
        import_btn = self._make_home_button("Import Blot", self.import_blot)
        export_lib_btn = self._make_home_button("Export Library…", self.export_library)
        import_lib_btn = self._make_home_button("Import Library…", self.import_library)

        btn_row.addWidget(new_btn)
        btn_row.addWidget(open_btn)
        btn_row.addWidget(import_btn)
        btn_row.addWidget(export_lib_btn)
        btn_row.addWidget(import_lib_btn)

        btn_row.addStretch(1)

        root.addWidget(btn_row_wrap)


        about_btn_wrap = QWidget()
        about_btn_layout = QHBoxLayout(about_btn_wrap)
        about_btn_layout.setContentsMargins(0, 0, 0, 0)
        about_btn_layout.addStretch(1)
        about_btn = QPushButton("About / License")
        about_btn.clicked.connect(self._goto_about_tab)
        about_btn_layout.addWidget(about_btn)
        about_btn_layout.addStretch(1)
        root.addWidget(about_btn_wrap)

        root.addStretch(2)

        scroll = QScrollArea()
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setWidget(container)
        return scroll

    def _make_home_button(self, text: str, slot) -> QPushButton:
        btn = QPushButton(text)
        btn.clicked.connect(slot)
        btn.setMinimumSize(170, 80)
        btn.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        btn.setStyleSheet("""
            QPushButton {
                background: #f4f4f4;
                border: 1px solid #d2d2d2;
                border-radius: 10px;
                padding: 12px 18px;
                font-size: 14px;
                font-weight: 600;
                color: #222222;
            }
            QPushButton:hover {
                background: #ebebeb;
                border: 1px solid #bfbfbf;
            }
            QPushButton:pressed {
                background: #e0e0e0;
            }
        """)
        return btn

    def _build_about_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)

        title_lbl = QLabel("<h3>About Pystern Blot</h3>")
        title_lbl.setTextFormat(Qt.RichText)
        layout.addWidget(title_lbl)

        btn_row = QHBoxLayout()
        legal_btn = QPushButton("Legal")
        copyright_btn = QPushButton("Copyright & Credits")
        repo_btn = QPushButton("Repository")
        btn_row.addWidget(legal_btn)
        btn_row.addWidget(copyright_btn)
        btn_row.addWidget(repo_btn)
        btn_row.addStretch(1)
        layout.addLayout(btn_row)

        text_view = QPlainTextEdit()
        text_view.setReadOnly(True)
        layout.addWidget(text_view)

        def _load_legal():
            license_path = Path(str(files("pysternblot").joinpath("resources/LICENSE.txt")))
            try:
                text_view.setPlainText(license_path.read_text(encoding="utf-8"))
            except Exception:
                text_view.setPlainText(
                    "License file not found.\n"
                    "See https://www.gnu.org/licenses/gpl-3.0.html"
                )

        legal_btn.clicked.connect(_load_legal)
        copyright_btn.clicked.connect(lambda: text_view.setPlainText(
            "PysternBlot — Copyright © 2026 Etienne Boulter, Chloé C. Féral, IRCAN Inserm U1081\n\n"
            "This software is free software: you can redistribute it and/or modify\n"
            "it under the terms of the GNU General Public License v3 (GPLv3).\n\n"
            "Third-party libraries used:\n"
            "  • PySide6 — LGPL v3 (Qt for Python)\n"
            "  • NumPy — BSD 3-Clause\n"
            "  • Pydantic — MIT\n"
            "  • tifffile — BSD 3-Clause\n\n"
            "Full license texts are available in the Legal tab."
        ))
        repo_btn.clicked.connect(lambda: text_view.setPlainText(
            "PysternBlot\n"
            f"Version {_APP_VERSION}\n\n"
            "Source code:\n"
            "  https://github.com/TheBrickalista/PysternBlot\n\n"
            "Bug reports & feature requests:\n"
            "  https://github.com/TheBrickalista/PysternBlot/issues\n\n"
            "Citation:\n"
            f"  Boulter E. & Féral C.C. (2026). PysternBlot (v{_APP_VERSION}).\n"
            # Concept DOI — resolves to the latest version; do not replace with a version DOI.
            "  https://doi.org/10.5281/zenodo.20185279"
        ))

        _load_legal()

        return tab

    def _goto_about_tab(self):
        if hasattr(self, "_about_tab"):
            self.tabs.setCurrentWidget(self._about_tab)

    def _goto_library_tab(self):
        if hasattr(self, "_library_tab"):
            self.refresh_library()
            self.tabs.setCurrentWidget(self._library_tab)

    def maybe_prompt_and_check_updates(self):
        # First-run opt-in: ask exactly once, default OFF.
        if not update_prefs.has_been_prompted():
            box = QMessageBox(self)
            box.setWindowTitle("Check for updates?")
            box.setText(
                "Would you like Pystern Blot to check GitHub for new "
                "releases when it starts?\n\n"
                "This makes one network request to GitHub on startup. "
                "No data about you is sent. You can change this later in "
                "Preferences."
            )
            box.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
            box.setDefaultButton(QMessageBox.No)
            choice = box.exec()
            if choice == QMessageBox.Yes:
                update_prefs.set_update_check_enabled(True)
                update_prefs.set_prompted(True)
            elif choice == QMessageBox.No:
                update_prefs.set_update_check_enabled(False)
                update_prefs.set_prompted(True)
            else:
                # dismissed without choosing -> ask again next launch
                return
        # Sync the Preferences checkbox to stored state, then check if enabled.
        if hasattr(self, "update_check_cb"):
            self.update_check_cb.blockSignals(True)
            self.update_check_cb.setChecked(update_prefs.update_check_enabled())
            self.update_check_cb.blockSignals(False)
        if update_prefs.update_check_enabled():
            self._start_update_check(manual=False)

    def _start_update_check(self, manual: bool):
        worker = UpdateCheckWorker(enabled=True)  # manual check forces enabled
        if manual:
            worker.signals.finished.connect(self._on_manual_update_result)
        else:
            worker.signals.finished.connect(self._on_auto_update_result)
        self._update_pool.start(worker)

    def _on_auto_update_result(self, result):
        # Silent when up to date. Failures always reach the log; only ones
        # that will not fix themselves (TLS, bad response, non-rate-limit
        # HTTP) also get a non-modal line.
        if result is None:
            return
        if result.outcome == OUTCOME_UPDATE_AVAILABLE:
            self._show_update_banner(result.update_info())
        elif result.failed and should_show_auto_failure(result):
            self._show_update_failure_banner(result)

    def _on_manual_update_result(self, result):
        if result is None:
            return
        if result.outcome == OUTCOME_UPDATE_AVAILABLE:
            self._show_update_banner(result.update_info())
        elif result.outcome == OUTCOME_UP_TO_DATE:
            QMessageBox.information(
                self, "Up to date",
                f"You are running the latest published release ({result.current})."
            )
        else:
            box = QMessageBox(
                QMessageBox.Warning, "Update check failed",
                describe_failure(result), QMessageBox.Ok, self,
            )
            box.setDetailedText(self._failure_details(result))
            box.exec()

    @staticmethod
    def _failure_details(result) -> str:
        lines = [f"Category: {result.category}"]
        if result.status_code is not None:
            lines.append(f"HTTP status: {result.status_code}")
        if result.detail:
            lines.append(f"Error: {result.detail}")
        return "\n".join(lines)

    def _show_update_failure_banner(self, result):
        self._dismiss_update_banner()
        banner = QFrame()
        banner.setStyleSheet(
            "QFrame { background: #f3f4f6; border: 1px solid #d1d5db; "
            "border-radius: 6px; } QLabel { border: none; }"
        )
        row = QHBoxLayout(banner)
        row.setContentsMargins(12, 8, 12, 8)
        msg = QLabel(describe_failure(result))
        msg.setWordWrap(True)
        row.addWidget(msg, 1)
        details_btn = QPushButton("Details")

        def _show_details():
            box = QMessageBox(
                QMessageBox.Information, "Update check details",
                describe_failure(result), QMessageBox.Ok, self,
            )
            box.setDetailedText(self._failure_details(result))
            box.exec()

        details_btn.clicked.connect(_show_details)
        row.addWidget(details_btn)
        dismiss = QPushButton("Dismiss")
        dismiss.clicked.connect(self._dismiss_update_banner)
        row.addWidget(dismiss)
        self._home_root_layout.insertWidget(0, banner)
        self._update_banner = banner

    def _show_update_banner(self, result: dict):
        # Remove any existing banner first (idempotent).
        self._dismiss_update_banner()
        banner = QFrame()
        banner.setStyleSheet(
            "QFrame { background: #fff8e1; border: 1px solid #f0c36d; "
            "border-radius: 6px; } QLabel { border: none; }"
        )
        row = QHBoxLayout(banner)
        row.setContentsMargins(12, 8, 12, 8)
        msg = QLabel(
            f"Update available: {result['latest']} "
            f"(you have {result['current']}). {result['instruction']}"
        )
        msg.setWordWrap(True)
        row.addWidget(msg, 1)
        view_btn = QPushButton("View release notes")
        view_btn.clicked.connect(lambda: self._open_release_page(result.get("url")))
        row.addWidget(view_btn)
        dismiss = QPushButton("Dismiss")
        dismiss.clicked.connect(self._dismiss_update_banner)
        row.addWidget(dismiss)
        # Insert at the TOP of the Home tab's root layout.
        self._home_root_layout.insertWidget(0, banner)
        self._update_banner = banner

    def _open_release_page(self, url):
        # Only open a non-empty string URL. This is the compile-time constant
        # passed through the result dict, never a value taken from fetched JSON.
        if url:
            QDesktopServices.openUrl(QUrl(url))

    def _dismiss_update_banner(self):
        if self._update_banner is not None:
            self._update_banner.setParent(None)
            self._update_banner.deleteLater()
            self._update_banner = None

    def _on_update_check_toggled(self, checked: bool):
        update_prefs.set_update_check_enabled(checked)
        update_prefs.set_prompted(True)

    def _toolbar(self):
        tb = QToolBar("Main")
        self.addToolBar(tb)

        a_new = QAction("New Project…", self)
        a_new.triggered.connect(self.new_project)
        tb.addAction(a_new)

        a_open = QAction("Open Project…", self)
        a_open.triggered.connect(self.open_project)
        tb.addAction(a_open)

        a_import = QAction("Import Blot…", self)
        a_import.triggered.connect(self.import_blot)
        tb.addAction(a_import)

        a_import_nir = QAction("Import NIR Blot…", self)
        a_import_nir.triggered.connect(self._on_import_nir_blot)
        tb.addAction(a_import_nir)

        a_import_mem = QAction("Import Membrane…", self)
        a_import_mem.triggered.connect(self.import_membrane)
        tb.addAction(a_import_mem)

        tb.addSeparator()

        a_export_lib = QAction("Export Library…", self)
        a_export_lib.triggered.connect(self.export_library)
        tb.addAction(a_export_lib)

        a_import_lib = QAction("Import Library…", self)
        a_import_lib.triggered.connect(self.import_library)
        tb.addAction(a_import_lib)

        # Shown only when launched with --export-to (enable_keep).
        self._send_separator = tb.addSeparator()
        self._send_separator.setVisible(False)
        self.keep_action = QAction("Keep this version", self)
        self.keep_action.triggered.connect(self.keep_this_version)
        self.keep_action.setVisible(False)
        tb.addAction(self.keep_action)
        # Kept for compatibility: the action was "Send to Pyblication".
        self.send_to_pyblication_action = self.keep_action

    # ------------------------------------------------------------------
    # Keep this version (--project ID --export-to PATH) and the live link
    # ------------------------------------------------------------------

    def enable_keep(self, project_id: str, export_to: str) -> None:
        """Show "Keep this version" (toolbar and Final Result tab), writing
        the final PDF to export_to. It is enabled only while project_id is the
        current project: another project opened in this window must never be
        kept to this panel's file."""
        self._send_project_id = project_id
        self._export_to = str(export_to)
        if getattr(self, "keep_status_label", None) is None:
            # In the status bar, created only here: without --export-to the
            # window has no status bar until a message needs one, as before.
            # The last Keep, until the next one (_show_kept), and the live
            # preview's state (ui/live_link.py). Hidden until used.
            self.keep_status_label = QLabel()
            self.keep_status_label.setVisible(False)
            self.statusBar().addPermanentWidget(self.keep_status_label)
            self.live_link_label = QLabel()
            self.live_link_label.setVisible(False)
            self.statusBar().addPermanentWidget(self.live_link_label)
        self._send_separator.setVisible(True)
        self.keep_action.setVisible(True)
        self.keep_btn.setVisible(True)
        self._update_send_state()

    # Kept for compatibility: the name from when the action was "Send to Pyblication".
    def enable_send_to_pyblication(self, project_id: str, export_to: str) -> None:
        self.enable_keep(project_id, export_to)

    def start_live_link(self, preview_to: str, link: str) -> None:
        """--preview-to and --link: the socket server named link, and the
        live preview written to preview_to (first one now). Needs
        enable_keep first."""
        from .live_link import LiveLink

        if self._live_link is not None:
            self._live_link.close()
        self._live_link = LiveLink(self, Path(preview_to), link)
        self._live_link.start()

    def note_canvas_request_error(self, error: str) -> None:
        """A --canvas that was not applied: the status bar says why, and the
        live link's replies carry canvas_request {ok: false, detail}."""
        self._canvas_request_error = error
        self.statusBar().showMessage(error, 30000)

    def offer_requested_canvas(self, canvas) -> bool:
        """A valid --canvas: if it differs from the project's canvas (preset
        name, page size, panel size), ask once whether to use it. Yes: one
        set_canvas (logged). Not asked in read-only mode, nor when the
        project Pyblication named is not open. Returns True if applied."""
        from ..live_link import canvas_matches

        project = self.current_project
        if project is None or project.project.id != self._send_project_id:
            return False
        if self._is_read_only() or canvas_matches(project.panel.canvas, canvas):
            return False
        panel = self._current_figure_panel()
        current = describe_canvas(project.panel.canvas,
                                  panel.panel_height_mm if panel is not None else None)
        answer = QMessageBox.question(
            self, "Canvas requested by Pyblication",
            "Pyblication asks for this canvas:\n"
            f"    {describe_canvas(canvas)}\n\n"
            "The project's canvas is:\n"
            f"    {current}\n\n"
            "Use the canvas Pyblication asks for? (The change is recorded in the "
            "project's log; No keeps the project as it is.)",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return False
        return self.set_canvas(canvas, note="Requested by Pyblication at launch")

    def _update_send_state(self) -> None:
        if not getattr(self, "_export_to", None):
            return
        current = self.current_project.project.id if self.current_project else None
        enabled = current == self._send_project_id
        tip = (f"Write the final PDF to {self._export_to}" if enabled
               else f"Only for project {self._send_project_id}, which Pyblication opened")
        for widget in (self.keep_action, self.keep_btn):
            widget.setEnabled(enabled)
            widget.setToolTip(tip)

    def _on_black_value_edited(self):
        try:
            value = int(self.black_value_edit.text())
        except ValueError:
            return
        max_val = self.levels_black_slider.maximum()
        value = max(0, min(value, max_val))
        self.black_value_edit.setText(str(value))
        self.levels_black_slider.blockSignals(True)
        self.levels_black_slider.setValue(value)
        self.levels_black_slider.blockSignals(False)
        self._on_levels_changed()

    def _on_white_value_edited(self):
        try:
            value = int(self.white_value_edit.text())
        except ValueError:
            return
        max_val = self.levels_white_slider.maximum()
        value = max(0, min(value, max_val))
        self.white_value_edit.setText(str(value))
        self.levels_white_slider.blockSignals(True)
        self.levels_white_slider.setValue(value)
        self.levels_white_slider.blockSignals(False)
        self._on_levels_changed()

    def _active_blot_bit_depth(self) -> int:
        """Return the source bit depth of the active blot (8 or 16). Falls back to 16."""
        try:
            blot = self._get_active_blot()
            if blot is None:
                return 16
            orig_path = self.workspace.asset_original_file(blot.asset_sha256)
            return get_bit_depth(orig_path)
        except Exception:
            return 16

    def _sync_controls_from_project(self):
        # Cancel any in-progress histogram drag so stale _drag_start_levels
        # from a previous blot can never contaminate the next log entry.
        self._dragging_histogram = False
        self._drag_start_levels = None

        self._populate_prov_blot_combo()
        self._update_prov_label()
        self._sync_figure_reference_edit()
        blot = self._get_active_blot()
        if not blot:
            self._sync_overlay_display_controls(None)
            self._update_levels_clipping_readout()
            return

        self._rebuild_nir_channel_selector(blot)

        _display = self._active_display() or blot.display
        rotation_deg = float(getattr(_display, "rotation_deg", 0.0) or 0.0)

        self.prov_rotate_dial.blockSignals(True)
        self.prov_rotate_dial.setValue(int(round(rotation_deg * 10.0)))
        self.prov_rotate_dial.blockSignals(False)

        self.prov_rotate_label.setText(f"{rotation_deg:.1f}")

        self._flip_h_btn.blockSignals(True)
        self._flip_v_btn.blockSignals(True)
        self._flip_h_btn.setChecked(bool(getattr(_display, "flip_horizontal", False)))
        self._flip_v_btn.setChecked(bool(getattr(_display, "flip_vertical", False)))
        self._flip_h_btn.blockSignals(False)
        self._flip_v_btn.blockSignals(False)

        self.prov_grid_cb.blockSignals(True)
        self.prov_grid_cb.setChecked(bool(self.prov_grid_visible))
        self.prov_grid_cb.blockSignals(False)

        self.legend_zone_cb.blockSignals(True)
        self.legend_zone_cb.setChecked(bool(self._legend_zone_visible))
        self.legend_zone_cb.blockSignals(False)

        # Read-only: do not create blot.legend_zone here. With no stored zone,
        # render.py only displays default_legend_zone(); the zone is stored
        # (and logged) on its first move/resize or by the option handlers
        # below (_on_legend_zone_markers_toggled / _on_legend_zone_side_changed).
        lz = blot.legend_zone

        self.legend_zone_markers_cb.setEnabled(bool(self._legend_zone_visible))
        self.legend_zone_markers_cb.blockSignals(True)
        self.legend_zone_markers_cb.setChecked(bool(getattr(lz, "show_markers", True)) if lz else True)
        self.legend_zone_markers_cb.blockSignals(False)

        self.legend_zone_side_combo.setEnabled(bool(self._legend_zone_visible))
        self.legend_zone_side_combo.blockSignals(True)
        side = getattr(lz, "marker_side", "left") if lz else "left"
        side_idx = self.legend_zone_side_combo.findData(side)
        self.legend_zone_side_combo.setCurrentIndex(side_idx if side_idx >= 0 else 0)
        self.legend_zone_side_combo.blockSignals(False)

        self.levels_black_slider.blockSignals(True)
        self.levels_white_slider.blockSignals(True)
        self.levels_gamma_slider.blockSignals(True)
        self.invert_cb.blockSignals(True)

        _depth = self._active_blot_bit_depth()
        _max_white = 255 if _depth == 8 else 65535
        self.levels_black_slider.setRange(0, _max_white)
        self.levels_white_slider.setRange(0, _max_white)
        self.black_value_edit.setValidator(QIntValidator(0, _max_white))
        self.white_value_edit.setValidator(QIntValidator(0, _max_white))

        self.levels_black_slider.setValue(int(getattr(_display, "levels_black", 0)))
        self.levels_white_slider.setValue(int(getattr(_display, "levels_white", _max_white)))
        self.levels_gamma_slider.setValue(int(round(float(getattr(_display, "levels_gamma", 1.0)) * 100.0)))
        self.invert_cb.setChecked(bool(getattr(_display, "invert", False)))

        self.black_value_edit.setText(str(int(getattr(_display, "levels_black", 0))))
        self.white_value_edit.setText(str(int(getattr(_display, "levels_white", _max_white))))
        self.gamma_value_lbl.setText(f"{float(getattr(_display, 'levels_gamma', 1.0)):.2f}")

        self.levels_black_slider.blockSignals(False)
        self.levels_white_slider.blockSignals(False)
        self.levels_gamma_slider.blockSignals(False)
        self.invert_cb.blockSignals(False)

        # ---- histogram ----
        try:
            _active = self._get_active_channel_or_blot()
            _hist_sha256 = _active.asset_sha256 if _active is not None else None
            if _hist_sha256 is None:
                self.levels_histogram.clear()
            else:
                if _hist_sha256 not in self._histogram_cache:
                    _arr = load_image_as_uint16(
                        self.workspace.asset_original_file(_hist_sha256)
                    )
                    _max_val_hist = 255 if _depth == 8 else 65535
                    self.levels_histogram.set_image(_arr, _max_val_hist)
                    self._histogram_cache[_hist_sha256] = (
                        self.levels_histogram._counts.copy(),
                        self.levels_histogram._edges.copy(),
                        self.levels_histogram._max_val,
                    )
                else:
                    self.levels_histogram.set_precomputed(
                        *self._histogram_cache[_hist_sha256]
                    )
                _cur_black = int(getattr(_display, "levels_black", 0))
                _cur_white = int(getattr(_display, "levels_white", _max_white))
                self.levels_histogram.set_gates(_cur_black, _cur_white)
        except Exception as e:
            print(f"[histogram] failed: {e}")
            self.levels_histogram.clear()

        self._update_levels_clipping_readout()

        # Overlay settings remain on blot.display (ECL-only concept)
        overlay_vis = getattr(blot.display, "overlay_visible", True)
        overlay_alpha = float(getattr(blot.display, "overlay_alpha", 1.0))

        self.overlay_cb.blockSignals(True)
        self.alpha_slider.blockSignals(True)

        self.overlay_cb.setChecked(bool(overlay_vis))
        self.alpha_slider.setValue(int(round(overlay_alpha * 100)))
        self.alpha_value_lbl.setText(str(int(round(overlay_alpha * 100))))

        self.overlay_cb.blockSignals(False)
        self.alpha_slider.blockSignals(False)

        self._sync_overlay_display_controls(blot)

        self.border_cb.blockSignals(True)
        self.border_width_spin.blockSignals(True)

        self.border_cb.setChecked(bool(getattr(self.current_project.panel.style, "border_enabled", True)))
        self.border_width_spin.setValue(int(getattr(self.current_project.panel.style, "border_width_px", 1)))

        self.border_cb.blockSignals(False)
        self.border_width_spin.blockSignals(False)

        _target = self._get_active_channel_or_blot()
        protein_text = str(getattr(getattr(_target, "protein_label", None), "text", "") or "")

        self.protein_label_combo.blockSignals(True)
        self.protein_label_combo.clear()

        protein_suggestions = self._get_protein_label_suggestions()

        # also include labels already present in current project if missing
        seen = set(protein_suggestions)
        for b in self.current_project.panel.blots:
            txt = str(getattr(getattr(b, "protein_label", None), "text", "") or "").strip()
            if txt and txt not in seen:
                protein_suggestions.append(txt)
                seen.add(txt)

        self.protein_label_combo.addItems(protein_suggestions)
        self.protein_label_combo.setEditText(protein_text)

        self.protein_label_combo.blockSignals(False)

        antibody_text = str(getattr(_target, "antibody_name", "") or "")

        self.antibody_name_combo.blockSignals(True)
        self.antibody_name_combo.clear()

        antibody_suggestions = self._get_antibody_name_suggestions()

        seen_ab = set(antibody_suggestions)
        for b in self.current_project.panel.blots:
            txt = str(getattr(b, "antibody_name", "") or "").strip()
            if txt and txt not in seen_ab:
                antibody_suggestions.append(txt)
                seen_ab.add(txt)

        self.antibody_name_combo.addItems(antibody_suggestions)
        self.antibody_name_combo.setEditText(antibody_text)

        self.antibody_name_combo.blockSignals(False)

        protein_font_size = getattr(getattr(_target, "protein_label", None), "font_size_pt", None)
        if protein_font_size is None:
            protein_font_size = getattr(self.current_project.panel.style, "font_size_pt", 9)

        self.protein_font_size_spin.blockSignals(True)
        self.protein_font_size_spin.setValue(int(round(float(protein_font_size))))
        self.protein_font_size_spin.blockSignals(False)

        self.include_in_final_cb.blockSignals(True)
        if blot.is_nir() and blot.channels:
            _incl = bool(getattr(self._get_active_channel_or_blot(), "included_in_final", True))
        else:
            _incl = bool(getattr(blot, "included_in_final", True))
        self.include_in_final_cb.setChecked(_incl)
        self.include_in_final_cb.blockSignals(False)

        self.mw_label_size_spin.blockSignals(True)
        self.mw_label_size_spin.setValue(
            int(round(float(getattr(self.current_project.panel.style, "kda_label_font_size_pt", 24.0))))
        )
        self.mw_label_size_spin.blockSignals(False)

        self._refresh_overlay_ladder_ui()
        self._update_gamma_badge()

    def _on_legend_changed(self):
        """A committed Legend tab edit: one log entry per change (mode, row
        count, row), then one save."""
        if not self.current_project:
            return
        pid = self.current_project.project.id
        for edit in self.legend_tab.take_edits():
            self.log_operation(
                edit["operation"], target_type="project", target_id=pid,
                field=edit["field"], old_value=edit["old_value"],
                new_value=edit["new_value"],
            )
        self._save_project()
        self._refresh_final_only(fit=True)

    def _on_legend_font_size_edited(self, section: str, index: int, old, new):
        """A tick of a legend row's font spin box: the screen follows, one
        log entry and one save per gesture."""
        if not self.current_project:
            return
        self._gesture_committer.update(
            ("legend_row_font_size_changed", "project", self.current_project.project.id,
             f"panel.legend.{section}_rows[{index}].font_size_pt", None),
            old, new,
        )
        self._gesture_committer.request_redraw(lambda: self._refresh_final_only(fit=False))

    def _refresh_final_only(self, fit: bool = True):
        if not self.current_project:
            return

        # fit=True forces a refit; fit=False keeps the user's zoom and pan
        # (or fits, if the view is still in fit mode).
        self._show_figure(force_fit=fit)

    # ------------------------------------------------------------------
    # Final Result figure and its canvas
    # ------------------------------------------------------------------

    _PAGE_OUTLINE = QColor("#6b7280")
    _PAGE_SURROUND = QColor("#c9cdd3")
    _OUTSIDE_PANEL = QColor(17, 24, 39, 14)     # light shade over the page outside the panel
    _GUIDE = QColor("#9ca3af")

    def _show_figure(self, *, force_fit: bool = False) -> None:
        """Build the Final Result figure (render.build_panel) and show it.
        Every figure redraw goes through here. With a canvas, the page and
        its decorations are added to the on-screen scene only (exports build
        their own scene and draw the panel box alone): see
        _decorate_canvas_page."""
        panel = build_panel(self.current_project, self.workspace.root)
        if panel is None or panel.scene is None:
            raise RuntimeError("build_panel returned no scene (expected QGraphicsScene).")
        scene = panel.scene
        if panel.page_rect is not None:
            self._decorate_canvas_page(panel)
        self._figure_panel = (self.current_project, panel)
        self.view.set_scene_keep_view(scene, force_fit=force_fit)
        self._update_canvas_status(panel)
        self._update_scale_warnings()
        if self._live_link is not None:
            self._live_link.schedule()      # the live preview, 500 ms after the last redraw

    def _decorate_canvas_page(self, panel) -> None:
        """View-only items, tagged with their role in data(ROLE_KEY):
        the page as a white sheet with a grey outline ("page_sheet"), the page
        outside the panel lightly shaded ("panel_shade"), the panel's own
        outline ("panel_outline"), a dashed guide at each narrower width of
        the publisher's presets ("guide", "guide_label") and the drag handles
        ("panel_handle"; not in read-only mode). Fit (the view's whole-scene
        fit) then shows the whole page, so the panel's share is visible."""
        scene, page, box, canvas = panel.scene, panel.page_rect, panel.panel_rect, panel.canvas

        def tag(item, role):
            item.setData(ROLE_KEY, role)
            return item

        outline = QPen(self._PAGE_OUTLINE)
        outline.setCosmetic(True)
        tag(scene.addRect(page, outline, QBrush(Qt.white)), "page_sheet").setZValue(-2)

        outside = QPainterPath()
        outside.addRect(page)
        inner = QPainterPath()
        inner.addRect(box)
        shade = scene.addPath(outside.subtracted(inner), QPen(Qt.NoPen), QBrush(self._OUTSIDE_PANEL))
        tag(shade, "panel_shade").setZValue(-1.5)

        guide_pen = QPen(self._GUIDE, 1, Qt.DashLine)
        guide_pen.setCosmetic(True)
        publisher = canvas.preset.publisher if canvas.preset is not None else None
        for width_mm, names in publisher_widths(publisher):
            if width_mm >= canvas.page_width_mm - 1e-6:
                continue
            x = mm_to_pt(width_mm)
            tag(scene.addLine(x, 0.0, x, page.height(), guide_pen), "guide").setZValue(-1)
            # A short label of constant screen size, right of its line (left
            # of it near the page edge, so the labels stay on the page and
            # the view's fit is the page); the preset names in its tooltip.
            label = scene.addSimpleText(f"{width_mm:g} mm")
            label.setFlag(label.GraphicsItemFlag.ItemIgnoresTransformations, True)
            label.setBrush(QBrush(self._GUIDE))
            font = label.font()
            font.setPixelSize(10)
            label.setFont(font)
            label.setToolTip(" / ".join(names))
            label.setPos(x, 0.0)
            text_w = label.boundingRect().width()
            dx = 3.0 if x + text_w + 6.0 < page.width() else -text_w - 3.0
            label.setTransform(label.transform().fromTranslate(dx, 2))
            tag(label, "guide_label").setZValue(-1)

        panel_pen = QPen(ACCENT, 1, Qt.DashLine)
        panel_pen.setCosmetic(True)
        panel_outline = tag(scene.addRect(box, panel_pen), "panel_outline")
        panel_outline.setZValue(10)

        if not self._is_read_only():
            handles = [PanelEdgeHandle(WIDTH, panel_outline, size_mm=canvas.panel_width_mm,
                                       fit_height=canvas.panel_height_mm is None,
                                       on_commit=self._on_panel_dragged)]
            if canvas.panel_height_mm is not None:
                handles.append(PanelEdgeHandle(HEIGHT, panel_outline, size_mm=canvas.panel_height_mm,
                                               fit_height=False, on_commit=self._on_panel_dragged))
            for handle in handles:
                scene.addItem(tag(handle, "panel_handle"))

        scene.setBackgroundBrush(QBrush(self._PAGE_SURROUND))
        extent = page.united(box).united(scene.itemsBoundingRect())
        pad = 0.04 * max(extent.width(), extent.height())
        scene.setSceneRect(QRectF(extent).adjusted(-pad, -pad, pad, pad))

    def _on_panel_dragged(self, axis: str, value_mm: float) -> None:
        """A finished handle drag: applied after the mouse event returns (the
        redraw replaces the scene holding the handle)."""
        QTimer.singleShot(0, lambda: self.apply_panel_drag(axis, value_mm))

    def apply_panel_drag(self, axis: str, value_mm: float) -> bool:
        """Set the panel's width or height from a drag: one set_canvas, the
        user's zoom and pan kept."""
        project = self.current_project
        canvas = project.panel.canvas if project is not None else None
        if canvas is None:
            return False
        field = "panel_width_mm" if axis == WIDTH else "panel_height_mm"
        what = "width" if axis == WIDTH else "height"
        return self.set_canvas(canvas.model_copy(update={field: value_mm}),
                               note=f"Panel {what} dragged to {value_mm:g} mm.", fit_view=False)

    def _current_figure_panel(self):
        held = getattr(self, "_figure_panel", None)
        if held is None or held[0] is not self.current_project:
            return None
        return held[1]

    UNRECOGNIZED_CANVAS_STATUS = ("Canvas not recognised: kept unchanged in project.json; "
                                  "the figure is shown without a canvas")

    def _warn_unrecognized_canvas(self, project) -> None:
        """Once per project open: the stored canvas is of a shape this
        version does not recognise (migrations.CanvasRepair)."""
        if unrecognized_canvas(project) is None:
            return
        QMessageBox.warning(
            self, "Canvas not recognised",
            "This project's canvas was saved in a format this version of PysternBlot "
            "does not recognise. The figure is shown without a canvas. The stored canvas "
            "is kept unchanged in project.json until you choose Canvas… to replace it.",
        )

    def _update_canvas_status(self, panel) -> None:
        if self.current_project is not None and unrecognized_canvas(self.current_project) is not None:
            self.canvas_status_label.setText(self.UNRECOGNIZED_CANVAS_STATUS)
            return
        canvas = self.current_project.panel.canvas if self.current_project else None
        height = panel.panel_height_mm if panel is not None else None
        text = describe_canvas(canvas, height)
        if canvas is not None and panel is not None and panel.images:
            lowest = min(im.effective_ppi for im in panel.images)
            text += f" · images at {lowest:.0f} ppi or more"
        self.canvas_status_label.setText(text)

    def open_canvas_dialog(self) -> None:
        """Canvas… button: choose the canvas, applied as one user action:
        set_canvas, then (if asked) the preset's font size."""
        if not self.current_project:
            QMessageBox.information(self, "No project", "Create or open a project first.")
            return
        if self._refuse_if_read_only("change its canvas"):
            return
        panel = self._current_figure_panel()
        dlg = CanvasDialog(self.current_project.panel.canvas, parent=self,
                           computed_height_mm=panel.panel_height_mm if panel is not None else None)
        if dlg.exec() != QDialog.Accepted:
            return
        canvas = dlg.result_canvas()
        self.set_canvas(canvas)
        if dlg.use_preset_fonts() and canvas is not None and canvas.preset is not None:
            self.apply_preset_font_size(canvas.preset.font_size_pt, canvas.preset.name)

    def set_canvas(self, canvas: Canvas | None, *, note: str | None = None,
                   fit_view: bool = True) -> bool:
        """Set, change or remove the panel's canvas: the single entry point
        (the Canvas dialog, the panel's drag handles; a --canvas launch
        option or an undo later).

        One canvas_changed log entry (old -> new canvas, None = no canvas;
        old = the stored value when it was a canvas this version does not
        recognise, which this replaces), one save, then the figure is redrawn: fitted to the whole page
        (fit_view), or keeping the user's zoom and pan (a drag; still fitted
        while the view is in fit mode). Refused in read-only mode. Returns
        False when nothing changed."""
        project = self.current_project
        if project is None:
            return False
        if self._refuse_if_read_only("change its canvas"):
            return False
        self._flush_gesture()
        if canvas is not None:
            canvas = Canvas.model_validate(canvas.model_dump())     # validated copy
        old = project.panel.canvas
        old_value = old.model_dump() if old is not None else None
        new_value = canvas.model_dump() if canvas is not None else None
        raw = unrecognized_canvas(project)
        if raw is not None:
            # Replacing (or removing) a stored canvas this version does not
            # recognise: the log records the stored value.
            old_value = raw
        elif old_value == new_value:
            return False
        project.panel.canvas = canvas
        repair = getattr(project, "_canvas_repair", None)
        if repair is not None and repair.kind == UNRECOGNIZED:
            project._canvas_repair = None
        self.log_operation(
            "canvas_changed",
            target_type="panel",
            target_id=project.project.id,
            field="panel.canvas",
            old_value=old_value,
            new_value=new_value,
            note=note,
        )
        self._save_project()
        self._refresh_final_only(fit=fit_view)
        return True

    def apply_preset_font_size(self, pt: float, preset_name: str = "") -> int:
        """Set every text of the figure to pt: the style's text and kDa label
        sizes, and every protein label and legend row that has its own size.
        One log entry per changed field (the operations the controls log),
        one save. Returns the number of fields changed."""
        project = self.current_project
        if project is None or self._refuse_if_read_only("change its fonts"):
            return 0
        self._flush_gesture()
        pt = float(pt)
        pid = project.project.id
        note = f"Set to the canvas preset's font size ({preset_name})." if preset_name else None
        style = project.panel.style
        changed = 0

        def log(operation, target_type, target_id, field, old, asset_sha256=None, extra_note=None):
            nonlocal changed
            changed += 1
            self.log_operation(
                operation, target_type=target_type, target_id=target_id,
                asset_sha256=asset_sha256, field=field, old_value=old, new_value=pt,
                note=" ".join(n for n in (extra_note, note) if n) or None,
            )

        if float(style.font_size_pt) != pt:
            old = float(style.font_size_pt)
            style.font_size_pt = pt
            log("style_font_size_changed", "project", pid, "panel.style.font_size_pt", old)
        if float(style.kda_label_font_size_pt) != pt:
            old = float(style.kda_label_font_size_pt)
            style.kda_label_font_size_pt = pt
            log("kda_label_font_size_changed", "project", pid, "panel.style.kda_label_font_size_pt", old)
        for blot in project.panel.blots:
            if blot.is_nir() and blot.channels:
                for ch in sorted(blot.channels, key=lambda c: c.channel_index):
                    label = ch.protein_label
                    if label.font_size_pt is not None and float(label.font_size_pt) != pt:
                        old = label.font_size_pt
                        label.font_size_pt = pt
                        i = ch.channel_index
                        log("protein_font_size_changed", "blot", blot.id, "protein_label.font_size_pt",
                            old, asset_sha256=ch.asset_sha256, extra_note=f"NIR channel {i} (Ch{i + 1}).")
            else:
                label = blot.protein_label
                if label.font_size_pt is not None and float(label.font_size_pt) != pt:
                    old = label.font_size_pt
                    label.font_size_pt = pt
                    log("protein_font_size_changed", "blot", blot.id, "protein_label.font_size_pt",
                        old, asset_sha256=blot.asset_sha256)
        legend = project.panel.legend
        for name in ("upper_rows", "lower_rows"):
            for i, row in enumerate(getattr(legend, name)):
                if row.font_size_pt is not None and float(row.font_size_pt) != pt:
                    old = row.font_size_pt
                    row.font_size_pt = pt
                    log("legend_row_font_size_changed", "panel", pid,
                        f"panel.legend.{name}[{i}].font_size_pt", old)
        if changed:
            self._save_project()
            self.legend_tab.reload_from_project()
            self.refresh_previews("none")      # figure, Original Image labels, controls
        return changed

    def _crop_log_value(self, blot: Blot):
        """(asset_sha256, crop, note, channel) as crop_committed logs it.

        ECL: blot.crop. NIR: a move changes the active channel's own crop
        (set_channel_crop), not blot.crop, so the channel's crop is logged,
        identified by its asset (as nir_channel_imported and NIR exports do)
        and its index. channel is None for ECL.
        """
        ch = self._active_channel(blot)
        if ch is not None:
            idx = ch.channel_index
            # i is channel_index (0-based); the UI shows it as Ch<i+1>.
            note = (f"Crop rectangle committed after user interaction. "
                    f"NIR channel {idx} (Ch{idx + 1}).")
            return ch.asset_sha256, blot.get_channel_crop(idx), note, idx
        return blot.asset_sha256, blot.crop, "Crop rectangle committed after user interaction.", None

    def _on_crop_press(self, blot: Blot):
        """Mouse press on the crop rectangle, before it moves: remember the
        crop (as crop_committed logs it) and the template, for old_value."""
        if not self.current_project:
            return
        _asset, crop, _note, channel = self._crop_log_value(blot)
        ct = self.current_project.panel.crop_template
        self._crop_press_snapshot = {
            "blot_id": blot.id,
            "channel": channel,
            "crop": crop.model_copy(deep=True),
            "template": {"w": ct.w, "h": ct.h},
        }

    def _take_crop_press_snapshot(self, blot_id=None, channel=None, *, match_channel=True):
        """The press snapshot for this interaction (used once), or None."""
        snap, self._crop_press_snapshot = self._crop_press_snapshot, None
        if snap is None:
            return None
        if blot_id is not None and snap["blot_id"] != blot_id:
            return None
        if match_channel and snap["channel"] != channel:
            return None
        return snap

    def _on_crop_commit(self, blot: Blot):
        if not self.current_project:
            return

        asset_sha256, new_crop, note, channel = self._crop_log_value(blot)
        # old_value: the crop at mouse press. A commit without a press (none
        # recorded) keeps old_value=None. log_operation skips old == new, so a
        # click that does not move the crop writes no entry.
        snap = self._take_crop_press_snapshot(blot.id, channel)
        old_crop = snap["crop"] if snap is not None else None

        self.log_operation(
            "crop_committed",
            target_type="blot",
            target_id=blot.id,
            asset_sha256=asset_sha256,
            field="crop",
            old_value=old_crop,
            new_value=new_crop,
            note=note,
        )

        # Persist the updated crop coordinates
        self._save_project()

        # Rebuild cached preview_crop for this blot (all channels for NIR)
        self._regenerate_crop_previews([blot])

        # Refresh ONLY the final result scene (avoid resetting the crop rect mid-drag)
        self._show_figure()

    def _on_mw_label_size_changed(self, value: int):
        if not self.current_project:
            return

        old = float(self.current_project.panel.style.kda_label_font_size_pt)
        new = float(value)

        self.current_project.panel.style.kda_label_font_size_pt = new

        self._gesture_committer.update(
            ("kda_label_font_size_changed", "project", self.current_project.project.id,
             "panel.style.kda_label_font_size_pt", None),
            old, new,
        )
        self._gesture_committer.request_redraw(self._refresh_after_kda_label_size)

    def _refresh_after_kda_label_size(self):
        """The kDa label size is used by the figure's markers and by the
        overlay ladder labels in the Original Image view: redraw both, with no
        crop-preview regeneration (the size does not affect crops)."""
        self._refresh_final_only(fit=False)
        self._refresh_provenance_only()

    def _on_crop_resize_commit(self):
        """Called when the crop rectangle is resized (affects all blots via crop_template)."""
        if not self.current_project:
            return

        # old_value: the template at mouse press (None without a press).
        snap = self._take_crop_press_snapshot(match_channel=False)
        self.log_operation(
            "crop_template_resized",
            target_type="project",
            target_id=self.current_project.project.id,
            field="panel.crop_template",
            old_value=snap["template"] if snap is not None else None,
            new_value={"w": self.current_project.panel.crop_template.w,
                       "h": self.current_project.panel.crop_template.h},
            note="Crop template resized; all blot previews regenerated.",
        )

        # A resize from the top or left handle (or clamping at the image edge)
        # also moves the crop of the resized blot (its active channel's, on
        # NIR): log that as crop_committed, after the template entry. Skipped
        # by log_operation when the position did not change.
        if snap is not None:
            blot = next((b for b in self.current_project.panel.blots
                         if b.id == snap["blot_id"]), None)
            if blot is not None:
                asset_sha256, new_crop, note, channel = self._crop_log_value(blot)
                if channel == snap["channel"]:
                    self.log_operation(
                        "crop_committed",
                        target_type="blot",
                        target_id=blot.id,
                        asset_sha256=asset_sha256,
                        field="crop",
                        old_value=snap["crop"],
                        new_value=new_crop,
                        note=f"{note} Position changed by resizing the crop rectangle.",
                    )

        self._save_project()

        self._regenerate_crop_previews(self.current_project.panel.blots)

        self._show_figure()

    # -------------------------
    # Dropdown history manager
    # -------------------------

    def _history_load_save(self) -> tuple:
        """Return (load_fn, save_fn) for the currently selected history."""
        idx = self.history_selector.currentIndex()
        if idx == 0:
            return (self.workspace.load_legend_suggestions,
                    self.workspace.save_legend_suggestions)
        elif idx == 1:
            return (self.workspace.load_protein_label_suggestions,
                    self.workspace.save_protein_label_suggestions)
        else:
            return (self.workspace.load_antibody_name_suggestions,
                    self.workspace.save_antibody_name_suggestions)

    def _history_reload_list(self):
        load_fn, _ = self._history_load_save()
        items = load_fn()
        self.history_list.clear()
        for s in items:
            self.history_list.addItem(s)

    def _history_save_current(self):
        _, save_fn = self._history_load_save()
        items = [self.history_list.item(i).text()
                 for i in range(self.history_list.count())]
        save_fn(items)

    def _on_history_selector_changed(self, _idx: int):
        self._history_reload_list()

    def _on_history_delete(self):
        row = self.history_list.currentRow()
        if row < 0:
            return
        self.history_list.takeItem(row)
        self._history_save_current()

    def _on_history_rename(self):
        row = self.history_list.currentRow()
        if row < 0:
            return
        old_text = self.history_list.item(row).text()
        new_text, ok = QInputDialog.getText(self, "Rename entry", "New text:", text=old_text)
        if not ok:
            return
        new_text = new_text.strip()
        if not new_text or new_text == old_text:
            return
        self.history_list.item(row).setText(new_text)
        self._history_save_current()

    def _on_history_move_up(self):
        row = self.history_list.currentRow()
        if row <= 0:
            return
        item = self.history_list.takeItem(row)
        self.history_list.insertItem(row - 1, item)
        self.history_list.setCurrentRow(row - 1)
        self._history_save_current()

    def _on_history_move_down(self):
        row = self.history_list.currentRow()
        if row < 0 or row >= self.history_list.count() - 1:
            return
        item = self.history_list.takeItem(row)
        self.history_list.insertItem(row + 1, item)
        self.history_list.setCurrentRow(row + 1)
        self._history_save_current()

    def _on_history_reordered(self):
        self._history_save_current()

    def _get_legend_suggestions(self) -> list[str]:
        return self.workspace.load_legend_suggestions()

    def _add_legend_suggestion(self, txt: str):
        txt = (txt or "").strip()
        if not txt:
            return
        items = self.workspace.load_legend_suggestions()
        if txt not in items:
            items.append(txt)
            self.workspace.save_legend_suggestions(items)

    def _get_protein_label_suggestions(self) -> list[str]:
        return self.workspace.load_protein_label_suggestions()

    def _add_protein_label_suggestion(self, txt: str):
        txt = (txt or "").strip()
        if not txt:
            return
        items = self.workspace.load_protein_label_suggestions()
        if txt not in items:
            items.append(txt)
            self.workspace.save_protein_label_suggestions(items)

    def _get_antibody_name_suggestions(self) -> list[str]:
        return self.workspace.load_antibody_name_suggestions()

    def _add_antibody_name_suggestion(self, txt: str):
        txt = (txt or "").strip()
        if not txt:
            return
        items = self.workspace.load_antibody_name_suggestions()
        if txt not in items:
            items.append(txt)
            self.workspace.save_antibody_name_suggestions(items)

    def _get_active_channel_or_blot(self):
        """Return the active BlotChannel for NIR blots, or the blot itself for ECL.
        Centralises ECL/NIR dispatch for protein_label and antibody_name access."""
        blot = self._get_active_blot()
        if blot is None:
            return None
        return self._active_channel(blot) or blot

    def _active_channel(self, blot):
        """The active NIR channel of this blot: the one whose channel_index is
        _active_nir_channel (the channel selector's button ids are
        channel_index values), or the lowest channel_index if none matches
        (Blot.resolve_channel). None for ECL blots. Every path that needs
        "the active channel" (view, crop, display and label edits, gesture
        keys, log entries, legend-zone export) goes through this."""
        return blot.resolve_channel(self._active_nir_channel) if blot is not None else None

    def _active_display(self):
        """Return the DisplaySettings for the active channel (NIR) or blot (ECL)."""
        blot = self._get_active_blot()
        if blot is None:
            return None
        ch = self._active_channel(blot)
        return ch.display if ch is not None else blot.display

    def _rebuild_nir_channel_selector(self, blot) -> None:
        """Clear and rebuild the NIR channel radio buttons for the given blot.
        Hides the selector for ECL blots and single-channel NIR blots."""
        if self._nir_ch_btn_group is not None:
            self._nir_ch_btn_group.deleteLater()
            self._nir_ch_btn_group = None

        while self._nir_ch_layout.count():
            item = self._nir_ch_layout.takeAt(0)
            w = item.widget()
            if w:
                w.deleteLater()

        # Keep the selection on a channel that exists (by channel_index; the
        # lowest one if the previous selection is not a channel of this blot).
        _ch = blot.resolve_channel(self._active_nir_channel) if blot else None
        self._active_nir_channel = _ch.channel_index if _ch is not None else 0

        if not blot or not blot.is_nir() or len(blot.channels) <= 1:
            self._nir_ch_widget.setVisible(False)
            self._nir_ch_sep.setVisible(False)
            return

        self._nir_ch_widget.setVisible(True)
        self._nir_ch_sep.setVisible(True)
        lbl = QLabel("Channel:")
        self._nir_ch_layout.addWidget(lbl)

        btn_group = QButtonGroup(self._nir_ch_widget)
        for ch in blot.channels:
            label = f"Ch{ch.channel_index + 1}"
            if ch.wavelength_nm:
                label += f" — {ch.wavelength_nm}nm"
            elif ch.channel_label:
                label += f" — {ch.channel_label} channel"
            if ch.filter_name:
                label += f" {ch.filter_name}"
            rb = QRadioButton(label)
            btn_group.addButton(rb, ch.channel_index)
            self._nir_ch_layout.addWidget(rb)

        # Set checked state before connecting — idClicked fires only on user click
        for ch in blot.channels:
            btn = btn_group.button(ch.channel_index)
            if btn:
                btn.setChecked(ch.channel_index == self._active_nir_channel)

        btn_group.idClicked.connect(self._on_nir_channel_changed)
        self._nir_ch_btn_group = btn_group

    def _on_nir_channel_changed(self, channel_index: int) -> None:
        self._flush_gesture()
        self._active_nir_channel = channel_index
        self._sync_controls_from_project()
        self.refresh_previews(regenerate="none", fit_original=True)   # a different image

    def toggle_overlay(self, checked: bool):
        blot = self._get_active_blot()
        if not blot or not self.current_project:
            return

        old = bool(blot.display.overlay_visible)
        new = bool(checked)

        blot.display.overlay_visible = new

        self.log_operation(
            "overlay_visible_changed",
            target_type="blot",
            target_id=blot.id,
            asset_sha256=blot.asset_sha256,
            field="display.overlay_visible",
            old_value=old,
            new_value=new,
        )

        self._save_project()
        self.refresh_previews(regenerate="none")

    def change_overlay_alpha(self, value: int):
        blot = self._get_active_blot()
        if not blot or not self.current_project:
            return

        old = float(blot.display.overlay_alpha)
        new = float(value) / 100.0

        blot.display.overlay_alpha = new
        self.alpha_value_lbl.setText(str(value))

        self._gesture_committer.update(
            ("overlay_alpha_changed", "blot", blot.id, "display.overlay_alpha", None),
            old, new, asset_sha256=blot.asset_sha256,
            source=self.alpha_slider,
        )
        # Only the Original Image view draws the overlay (render.py, setOpacity).
        self._gesture_committer.request_redraw(self._refresh_provenance_only)

    # ------------------------------------------------------------------
    # The membrane overlay's own display (blot.display.overlay_*)
    # ------------------------------------------------------------------

    def _overlay_channel_index(self, blot):
        return self._active_nir_channel if blot.is_nir() else None

    def _overlay_max_value(self, blot) -> int:
        """255 for an 8-bit overlay source, else 65535 (as the blot's Min/Max)."""
        sha = blot.overlay_asset_sha256
        if sha not in self._overlay_bit_depths:
            self._overlay_bit_depths[sha] = overlay_display.overlay_bit_depth(self.workspace.root, sha)
        return 255 if self._overlay_bit_depths[sha] == 8 else 65535

    def _sync_overlay_display_controls(self, blot) -> None:
        has_overlay = bool(blot is not None and getattr(blot, "overlay_asset_sha256", None))
        for widget in self._overlay_display_widgets:
            widget.setEnabled(has_overlay)
        if not has_overlay:
            return
        black, white, gamma, invert = overlay_display.display_values(
            self.current_project, blot, self.workspace.root, self._overlay_channel_index(blot))
        max_value = self._overlay_max_value(blot)
        widgets = (self.overlay_black_slider, self.overlay_white_slider,
                   self.overlay_gamma_slider, self.overlay_invert_cb)
        for widget in widgets:
            widget.blockSignals(True)
        try:
            for slider, edit in ((self.overlay_black_slider, self.overlay_black_edit),
                                 (self.overlay_white_slider, self.overlay_white_edit)):
                slider.setRange(0, max_value)
                edit.setValidator(QIntValidator(0, max_value))
            self.overlay_black_slider.setValue(int(black))
            self.overlay_white_slider.setValue(int(white))
            self.overlay_black_edit.setText(str(int(black)))
            self.overlay_white_edit.setText(str(int(white)))
            self.overlay_gamma_slider.setValue(round(float(gamma) * 100.0))
            self.overlay_gamma_lbl.setText(f"{float(gamma):.2f}")
            self.overlay_invert_cb.setChecked(bool(invert))
        finally:
            for widget in widgets:
                widget.blockSignals(False)

    def _overlay_edit_blot(self):
        """The active blot if its overlay display can be edited. Fields still
        unset (a read-only open, or an overlay that could not be read when
        the project was opened) are first initialised, logged, so a single
        edit never leaves the others unset."""
        blot = self._get_active_blot()
        if blot is None or not self.current_project or not blot.overlay_asset_sha256:
            return None
        if not overlay_display.is_initialised(blot.display):
            self._flush_gesture()
            if not self._initialize_overlay_display(
                    self.current_project, blot, reset_alpha=False,
                    note="Initialised on the first edit of the overlay's display."):
                return None
            self._save_project()
        return blot

    def _set_overlay_field(self, blot, operation: str, field: str, new, source,
                           *, at_once: bool = False) -> None:
        old = getattr(blot.display, field)
        if old == new:
            return
        setattr(blot.display, field, new)
        self._gesture_committer.update(
            (operation, "blot", blot.id, f"display.{field}", None),
            old, new, asset_sha256=blot.asset_sha256, source=source,
        )
        # Only the Original Image view draws the overlay.
        self._gesture_committer.request_redraw(self._refresh_provenance_only)
        if at_once:
            self._flush_gesture()

    def _set_overlay_level(self, which: str, value: int, *, at_once: bool = False) -> None:
        """Min stays below Max: the moved control is held one step short of
        the other (the other level is never changed by it)."""
        blot = self._overlay_edit_blot()
        if blot is None:
            self._sync_overlay_display_controls(self._get_active_blot())
            return
        d = blot.display
        if which == "black":
            value = max(0, min(int(value), int(d.overlay_levels_white) - 1))
            slider, edit = self.overlay_black_slider, self.overlay_black_edit
        else:
            value = min(self.overlay_white_slider.maximum(),
                        max(int(value), int(d.overlay_levels_black) + 1))
            slider, edit = self.overlay_white_slider, self.overlay_white_edit
        slider.blockSignals(True)
        slider.setValue(value)
        slider.blockSignals(False)
        edit.setText(str(value))
        self._set_overlay_field(blot, "overlay_levels_changed", f"overlay_levels_{which}",
                                value, slider, at_once=at_once)

    def _on_overlay_black_changed(self, value: int) -> None:
        self._set_overlay_level("black", value)

    def _on_overlay_white_changed(self, value: int) -> None:
        self._set_overlay_level("white", value)

    def _on_overlay_black_edited(self) -> None:
        try:
            value = int(self.overlay_black_edit.text())
        except ValueError:
            return
        self._set_overlay_level("black", value, at_once=True)

    def _on_overlay_white_edited(self) -> None:
        try:
            value = int(self.overlay_white_edit.text())
        except ValueError:
            return
        self._set_overlay_level("white", value, at_once=True)

    def _on_overlay_gamma_changed(self, value: int) -> None:
        blot = self._overlay_edit_blot()
        if blot is None:
            return
        gamma = float(value) / 100.0
        self.overlay_gamma_lbl.setText(f"{gamma:.2f}")
        self._set_overlay_field(blot, "overlay_levels_changed", "overlay_levels_gamma",
                                gamma, self.overlay_gamma_slider)

    def _on_overlay_invert_toggled(self, checked: bool) -> None:
        blot = self._overlay_edit_blot()
        if blot is None:
            return
        self._set_overlay_field(blot, "overlay_invert_changed", "overlay_invert",
                                bool(checked), self.overlay_invert_cb, at_once=True)

    def _on_overlay_auto(self) -> None:
        """Recompute the overlay's levels from the current crop: one
        overlay_levels_auto entry per field that changes, one save."""
        blot = self._get_active_blot()
        if blot is None or not self.current_project or not blot.overlay_asset_sha256:
            return
        if self._is_read_only():
            self.statusBar().showMessage(
                "This project is open read-only: the overlay's levels are not changed.", 10000)
            return
        self._flush_gesture()
        values = overlay_display.auto_display(
            self.current_project, blot, self.workspace.root, self._overlay_channel_index(blot))
        if values is None:
            self.statusBar().showMessage("The overlay image could not be read.", 10000)
            return
        changed = False
        for field, new in values.items():
            old = getattr(blot.display, field)
            if old == new:
                continue
            setattr(blot.display, field, new)
            self.log_operation(
                "overlay_levels_auto",
                target_type="blot",
                target_id=blot.id,
                asset_sha256=blot.asset_sha256,
                field=f"display.{field}",
                old_value=old,
                new_value=new,
                note="Automatic levels from the overlay, sampled at the current crop.",
            )
            changed = True
        if changed:
            self._save_project()
            self._refresh_provenance_only()
        self._sync_overlay_display_controls(blot)

    def _regenerate_crop_previews(self, blots) -> None:
        """Rebuild the cached native-pixel crop previews (all channels for NIR).
        Crop size is the panel template converted to each blot's native
        pixels (physical_scale), hence project= is always passed."""
        project = self.current_project
        for blot in blots:
            channel_indices = [ch.channel_index for ch in blot.channels] if blot.is_nir() else [-1]
            for idx in channel_indices:
                try:
                    self.workspace.ensure_blot_crop_preview(
                        blot, project.panel, channel_index=idx, project=project,
                        on_render=self._levels_clipping_recorder(blot.id, idx),
                    )
                except Exception as e:
                    suffix = f" ch{idx}" if idx >= 0 else ""
                    print(f"[preview] failed for {getattr(blot, 'id', '?')}{suffix}: {e}")

    def _levels_clipping_recorder(self, blot_id: str, idx: int):
        """on_render callback for ensure_blot_crop_preview: measure the
        levels clipping of the crop just rendered and cache it (display-only)."""
        def record(args, img, cropped):
            bit_depth = get_bit_depth(self.workspace.asset_original_file(args.sha256))
            self._levels_clipping_cache[(blot_id, idx)] = (
                args, levels_clipping_counts(img, bit_depth, args, rendered=cropped))
        return record

    def _active_levels_clipping(self):
        """Levels-clipping counts of the active blot's (or NIR channel's)
        displayed crop: from the last preview render when its arguments still
        match, otherwise computed now. None if there is nothing to show."""
        blot = self._get_active_blot()
        if blot is None or not self.current_project:
            return None
        project = self.current_project
        ch = self._active_channel(blot) if blot.is_nir() else None
        if blot.is_nir() and ch is None:
            return None
        args = crop_render_args(blot, project.panel, project=project, channel=ch)
        key = (blot.id, ch.channel_index if ch is not None else -1)
        cached = self._levels_clipping_cache.get(key)
        if cached is not None and cached[0] == args:
            return cached[1]
        path = self.workspace.asset_original_file(args.sha256)
        clipping = levels_clipping_counts(load_image_as_uint16(path), get_bit_depth(path), args)
        self._levels_clipping_cache[key] = (args, clipping)
        return clipping

    def _update_levels_clipping_readout(self) -> None:
        """Refresh the "Clipped: ..." readout next to the levels controls.
        Display-only: no project change, no log entry, no save. Not updated
        during a histogram-handle drag (the preview is not re-rendered then);
        it follows on commit."""
        try:
            clipping = self._active_levels_clipping()
        except Exception:
            _log.exception("Levels clipping readout failed; the readout is left blank.")
            clipping = None
        text, tooltip, warns = levels_clipping_readout(clipping)
        self.levels_clipping_lbl.setText(text)
        self.levels_clipping_lbl.setToolTip(tooltip)
        self.levels_clipping_lbl.setStyleSheet(_CLIPPING_STYLE_WARN if warns else _CLIPPING_STYLE_OK)

    def _update_scale_warnings(self) -> None:
        """Show physical-scale warnings (mixed known/unknown pixel size,
        overlay pixel-size mismatch) and the canvas warnings (canvas.py)
        above the figure; non-blocking."""
        warnings = scale_warnings(self.current_project) if self.current_project else []
        panel = self._current_figure_panel()
        if panel is not None and self.current_project.panel.canvas is not None:
            warnings = warnings + [w.message for w in panel.warnings]
        self.scale_warning_label.setText("\n".join(f"⚠ {w}" for w in warnings))
        self.scale_warning_label.setVisible(bool(warnings))

    def _build_provenance_scene_for_view(self):
        # Screen-only pixmap cache, emptied whenever the project changes
        # (any path that assigns current_project, including close/archive).
        if self._prov_pixmap_cache_project is not self.current_project:
            self._prov_pixmap_cache.clear()
            self._prov_pixmap_cache_project = self.current_project
        return build_provenance_scene(
            self.current_project,
            self.workspace.root,
            blot_id=self.active_blot_id,
            on_crop_commit=self._on_crop_commit,
            on_crop_resize_commit=self._on_crop_resize_commit,
            show_grid=self.prov_grid_visible,
            nir_channel_index=self._active_nir_channel,
            show_legend_zone=self._legend_zone_visible,
            on_legend_zone_commit=self._on_legend_zone_commit,
            pixmap_cache=self._prov_pixmap_cache,
            on_crop_press=self._on_crop_press,
            on_legend_zone_press=self._on_legend_zone_press,
        )

    def _refresh_provenance_only(self):
        """Rebuild only the Original Image scene (e.g. overlay alpha): no crop
        previews are regenerated and the figure scene is left as it is."""
        if not self.current_project:
            return
        try:
            prov_scene = self._build_provenance_scene_for_view()
            if prov_scene is None:
                raise RuntimeError("build_provenance_scene returned None (expected QGraphicsScene).")
            self.prov_view.set_scene_keep_view(prov_scene)
        except Exception as e:
            QMessageBox.critical(self, "Render error", str(e))

    def refresh_previews(self, regenerate: str = "all", *,
                         fit_figure: bool = False, fit_original: bool = False):
        """Rebuild the figure and Original Image scenes.

        regenerate: which cached crop previews to rebuild first —
          "all"    every blot (default; anything that can change a crop, the
                   crop template, assets, the blot set or physical scale);
          "active" only the active blot (all its channels if NIR), for display
                   changes that affect that blot alone (levels, rotation dial);
          "none"   none: rebuild the scenes from the existing preview files.
        Opening or switching a project must use "all": the preview cache key
        (assets/<sha256>/preview_crop_<blot.id>...) has no project id.

        fit_figure / fit_original force a refit of the figure / Original Image
        view (new project, other blot or channel, imports). Otherwise each
        view keeps the user's zoom and pan, or fits if still in fit mode.
        """
        if not self.current_project:
            return

        self._populate_prov_blot_combo()
        self._update_prov_label()

        # Ensure cached crop previews exist before rendering
        if regenerate == "all":
            self._regenerate_crop_previews(self.current_project.panel.blots)
        elif regenerate == "active":
            active = self._get_active_blot()
            if active is not None:
                self._regenerate_crop_previews([active])
        elif regenerate != "none":
            raise ValueError(f"refresh_previews: unknown regenerate scope {regenerate!r}")

        try:
            self._show_figure(force_fit=fit_figure)

            prov_scene = self._build_provenance_scene_for_view()
            if prov_scene is None:
                raise RuntimeError("build_provenance_scene returned None (expected QGraphicsScene).")

            self.prov_view.set_scene_keep_view(prov_scene, force_fit=fit_original)

        except Exception as e:
            QMessageBox.critical(self, "Render error", str(e))
            return

        self._sync_controls_from_project()

    @staticmethod
    def _legend_zone_log_value(blot):
        lz = blot.legend_zone
        return {"x": lz.x, "y": lz.y, "w": lz.w, "h": lz.h} if lz is not None else None

    def _active_image_size(self, blot):
        """(width, height) of the image the Original Image view shows for this
        blot (the active channel's on NIR blots); rotation (expand=False) and
        flips keep the size. None if it cannot be read."""
        ch = self._active_channel(blot)
        sha256 = ch.asset_sha256 if ch is not None else blot.asset_sha256
        try:
            img = load_image_as_uint16(self.workspace.asset_original_file(sha256))
        except Exception:
            return None
        return float(img.shape[1]), float(img.shape[0])

    def _store_default_legend_zone(self, blot, zone, note: str):
        """Store the displayed default zone on a blot that has none, and log
        it as legend_zone_changed None -> value (before the caller's own
        entry). No-op if a zone is already stored."""
        if blot.legend_zone is not None:
            return
        blot.legend_zone = zone
        self.log_operation(
            "legend_zone_changed",
            target_type="blot",
            target_id=blot.id,
            asset_sha256=blot.asset_sha256,
            field="legend_zone",
            old_value=None,
            new_value=self._legend_zone_log_value(blot),
            note=note,
        )

    def _ensure_legend_zone_for_edit(self, blot):
        """A legend-zone option is being changed on a blot with no stored zone:
        store the zone that is displayed (the centred default) and log it,
        legend_zone_changed None -> value, before the option's own entry."""
        if blot.legend_zone is not None:
            return
        size = self._active_image_size(blot)
        zone = default_legend_zone(*size) if size is not None else LegendZone()
        self._store_default_legend_zone(
            blot, zone, "Default legend export zone stored before changing its options.")

    def _on_legend_zone_press(self, blot):
        """Mouse press on the legend zone rectangle, before it moves."""
        self._legend_zone_press_snapshot = {
            "blot_id": blot.id, "zone": self._legend_zone_log_value(blot),
        }

    def _on_legend_zone_commit(self, blot):
        """Called after the legend export zone is moved or resized in the
        Original Image view: logs legend_zone_changed with the new zone and
        saves the project. Nothing is regenerated or redrawn: the legend zone
        does not affect crop previews or the figure."""
        if not self.current_project:
            return

        if blot.legend_zone is None:
            return      # the default zone was shown but not moved: nothing stored
        new_value = self._legend_zone_log_value(blot)
        # old_value: the zone at mouse press (None without a press).
        snap, self._legend_zone_press_snapshot = self._legend_zone_press_snapshot, None
        old_value = snap["zone"] if snap is not None and snap["blot_id"] == blot.id else None

        self.log_operation(
            "legend_zone_changed",
            target_type="blot",
            target_id=blot.id,
            asset_sha256=blot.asset_sha256,
            field="legend_zone",
            old_value=old_value,
            new_value=new_value,
        )

        self._save_project()

    def _populate_prov_blot_combo(self):
        self.prov_blot_combo.blockSignals(True)
        self.prov_blot_combo.clear()

        if not self.current_project or not self.current_project.panel.blots:
            self.active_blot_id = None
            self.prov_blot_combo.blockSignals(False)
            return

        for blot in self.current_project.panel.blots:
            if blot.is_nir() and blot.channels:
                first_ch = min(blot.channels, key=lambda c: c.channel_index)
                first_asset = self.current_project.assets.get(first_ch.asset_sha256)
                orig_name = None
                if first_asset and first_asset.original_source_path:
                    orig_name = Path(first_asset.original_source_path).name
                    stem = Path(first_asset.original_source_path).stem
                    auto_prefix = re.sub(r"-?\[.*?\]$", "", stem)
                else:
                    auto_prefix = blot.id
                label_prefix = blot.display_name if blot.display_name else auto_prefix
                display_name = f"{label_prefix} (NIR {len(blot.channels)}ch)"
            else:
                asset = self.current_project.assets.get(blot.asset_sha256)
                orig_name = None
                if asset and asset.original_source_path:
                    orig_name = Path(asset.original_source_path).name
                display_name = blot.display_name if blot.display_name else (orig_name or blot.id)
            excluded = (
                not blot.included_in_final
                if not blot.is_nir()
                else all(not ch.included_in_final for ch in blot.channels)
            )
            if excluded:
                display_name = f"⊘ {display_name}"
            self.prov_blot_combo.addItem(display_name, blot.id)
            # Tooltip always shows the true original filename so provenance is
            # never hidden when a display_name overrides the shown label.
            item_idx = self.prov_blot_combo.count() - 1
            self.prov_blot_combo.setItemData(
                item_idx, orig_name or blot.id, Qt.ToolTipRole
            )

        idx = -1
        if self.active_blot_id is not None:
            idx = self.prov_blot_combo.findData(self.active_blot_id)

        if idx < 0:
            idx = 0

        self.prov_blot_combo.setCurrentIndex(idx)
        self.active_blot_id = self.prov_blot_combo.currentData()

        # Ensure the popup list is wide enough to show the longest item without
        # elision on Windows (no-op on macOS where the popup already expands).
        fm = self.prov_blot_combo.fontMetrics()
        max_text_w = max(
            (fm.horizontalAdvance(self.prov_blot_combo.itemText(i))
             for i in range(self.prov_blot_combo.count())),
            default=0,
        )
        self.prov_blot_combo.view().setMinimumWidth(max_text_w + 40)

        self.prov_blot_combo.blockSignals(False)

    def _on_active_blot_changed(self, _idx: int):
        if not self.current_project:
            return
        self._flush_gesture()   # commit a change to the previous blot first

        blot_id = self.prov_blot_combo.currentData()
        self.active_blot_id = blot_id

        self._update_prov_label()
        self._sync_controls_from_project()
        self.refresh_previews(regenerate="none", fit_original=True)   # a different image

    def _get_active_blot(self):
        if not self.current_project or not self.current_project.panel.blots:
            return None
        if self.active_blot_id:
            for blot in self.current_project.panel.blots:
                if blot.id == self.active_blot_id:
                    return blot
        return self.current_project.panel.blots[0]

    def _update_prov_label(self):
        blot = self._get_active_blot()

        if blot is None:
            self.prov_label.setText("Current blot: —")
            self.prov_label.setToolTip("")
            self.prov_8bit_badge.setVisible(False)
            self.prov_saturation_badge.setVisible(False)
            return

        asset = self.current_project.assets.get(blot.asset_sha256)
        orig_name = (
            Path(asset.original_source_path).name
            if asset and asset.original_source_path
            else blot.id
        )

        name = blot.display_name if blot.display_name else orig_name
        self.prov_label.setText(f"Current blot: {name}")
        # When a display name is active, expose the true filename as a tooltip.
        self.prov_label.setToolTip(orig_name if blot.display_name else "")

        try:
            orig_path = self.workspace.asset_original_file(blot.asset_sha256)
            self.prov_8bit_badge.setVisible(get_bit_depth(orig_path) == 8)
        except Exception:
            self.prov_8bit_badge.setVisible(False)

        # Only a solid (contiguous) saturated region is surfaced here — a
        # handful of isolated hot pixels (dust/fibre) is common and harmless,
        # and flagging it too would turn the badge into ignorable noise.
        saturation = getattr(asset, "saturation", None) if asset else None
        if (
            saturation is not None
            and getattr(saturation, "assessable", True)
            and saturation.solid_saturated_count is not None
            and saturation.solid_saturated_count >= SATURATION_SOLID_PIXEL_THRESHOLD
        ):
            self.prov_saturation_badge.setVisible(True)
            self.prov_saturation_badge.setToolTip(
                f"{saturation.saturated_count} pixel(s) at full scale, "
                f"{saturation.solid_saturated_count} in solid (non-dust) regions. "
                f"True intensity in these regions is clipped and unrecoverable."
            )
        else:
            self.prov_saturation_badge.setVisible(False)
            self.prov_saturation_badge.setToolTip("")

    def _update_gamma_badge(self):
        _display = self._active_display()
        if _display is None:
            self.gamma_warning_badge.setVisible(False)
            return
        _g = float(getattr(_display, "levels_gamma", 1.0))
        self.gamma_warning_badge.setVisible(abs(_g - 1.0) > 1e-3)

    def _on_blot_rename(self):
        blot = self._get_active_blot()
        if blot is None or not self.current_project:
            return

        new_name, ok = QInputDialog.getText(
            self,
            "Rename Blot",
            "Display name (leave empty to revert to original filename):",
            text=blot.display_name or "",
        )
        if not ok:
            return

        new_val = new_name.strip() or None
        old_val = blot.display_name
        blot.display_name = new_val

        self.log_operation(
            "blot_renamed",
            target_type="blot",
            target_id=blot.id,
            asset_sha256=blot.asset_sha256,
            field="display_name",
            old_value=old_val,
            new_value=new_val,
        )
        self._populate_prov_blot_combo()
        self._update_prov_label()
        self._save_project()

    def _move_active_blot_up(self):
        if not self.current_project or not self.active_blot_id:
            return

        order = self.current_project.panel.layout.order
        if self.active_blot_id not in order:
            return

        i = order.index(self.active_blot_id)
        if i <= 0:
            return

        old_order = list(order)

        order[i - 1], order[i] = order[i], order[i - 1]

        self.log_operation(
            "panel_order_changed",
            target_type="project",
            target_id=self.current_project.project.id,
            field="panel.layout.order",
            old_value=old_order,
            new_value=list(order),
            note=f"Moved {self.active_blot_id} up",
        )

        self._save_project()
        self.refresh_previews(regenerate="none")

    def _move_active_blot_down(self):
        if not self.current_project or not self.active_blot_id:
            return

        order = self.current_project.panel.layout.order
        if self.active_blot_id not in order:
            return

        i = order.index(self.active_blot_id)
        if i >= len(order) - 1:
            return

        old_order = list(order)

        order[i + 1], order[i] = order[i], order[i + 1]

        self.log_operation(
            "panel_order_changed",
            target_type="project",
            target_id=self.current_project.project.id,
            field="panel.layout.order",
            old_value=old_order,
            new_value=list(order),
            note=f"Moved {self.active_blot_id} down",
        )

        self._save_project()
        self.refresh_previews(regenerate="none")

    def _active_channel_key(self, blot):
        """NIR channel_index for gesture keys (display settings are per
        channel on NIR blots), None for ECL blots."""
        ch = self._active_channel(blot)
        return ch.channel_index if ch is not None else None

    def _channel_log_target(self, blot):
        """(asset_sha256, note) for a log entry about the active channel's
        settings: display, protein label, antibody name, inclusion.

        NIR: the active channel (_active_channel, the one _active_display()
        and _get_active_channel_or_blot() edit), identified by its own asset (as nir_channel_imported and NIR
        exports do) and a note "NIR channel <i> (Ch<i+1>)" (i =
        channel_index). ECL: the blot's asset and no note, exactly as before.
        """
        if blot.is_nir() and blot.channels:
            ch = self._get_active_channel_or_blot()
            i = ch.channel_index
            return ch.asset_sha256, f"NIR channel {i} (Ch{i + 1})."
        return blot.asset_sha256, None

    def _on_rotation_changed(self, value: int):
        """Rotation dial: a continuous gesture (one log entry per gesture)."""
        blot = self._get_active_blot()
        if blot is None or not self.current_project:
            return

        _display = self._active_display()
        if _display is None:
            return

        old = float(_display.rotation_deg)
        new = float(value) / 10.0

        _display.rotation_deg = new
        self.prov_rotate_label.setText(f"{new:.1f}")

        # asset/note name this tick's channel; the key carries the channel and
        # a channel switch flushes first, so the entry names the channel the
        # gesture started on.
        _log_asset, _log_note = self._channel_log_target(blot)
        self._gesture_committer.update(
            ("rotation_changed", "blot", blot.id, "display.rotation_deg", self._active_channel_key(blot)),
            old, new, asset_sha256=_log_asset, note=_log_note,
            source=self.prov_rotate_dial,
        )
        self._gesture_committer.request_redraw(lambda: self.refresh_previews(regenerate="active"))

    def _apply_rotation_immediately(self, value: int):
        """Typed rotation (prov_rotate_label): one discrete action, logged,
        saved and refreshed at once, as before."""
        blot = self._get_active_blot()
        if blot is None or not self.current_project:
            return

        _display = self._active_display()
        if _display is None:
            return

        old = float(_display.rotation_deg)
        new = float(value) / 10.0

        _display.rotation_deg = new

        _log_asset, _log_note = self._channel_log_target(blot)
        self.log_operation(
            "rotation_changed",
            target_type="blot",
            target_id=blot.id,
            asset_sha256=_log_asset,
            note=_log_note,
            field="display.rotation_deg",
            old_value=old,
            new_value=new,
        )

        self.prov_rotate_label.setText(f"{new:.1f}")
        self._save_project()
        self.refresh_previews(regenerate="active")

    def _on_rotate_ccw(self):
        blot = self._get_active_blot()
        if blot is None or not self.current_project:
            return
        _display = self._active_display()
        if _display is None:
            return
        old = float(_display.rotation_deg)
        new = (old - 90.0) % 360.0
        _display.rotation_deg = new
        _log_asset, _log_note = self._channel_log_target(blot)
        self.log_operation(
            "rotation_changed",
            target_type="blot",
            target_id=blot.id,
            asset_sha256=_log_asset,
            note=_log_note,
            field="display.rotation_deg",
            old_value=old,
            new_value=new,
        )
        self.prov_rotate_label.setText(f"{new:.1f}")
        self.prov_rotate_dial.blockSignals(True)
        self.prov_rotate_dial.setValue(int(round(new * 10.0)))
        self.prov_rotate_dial.blockSignals(False)
        self._save_project()
        self.refresh_previews(regenerate="active")

    def _on_rotate_cw(self):
        blot = self._get_active_blot()
        if blot is None or not self.current_project:
            return
        _display = self._active_display()
        if _display is None:
            return
        old = float(_display.rotation_deg)
        new = (old + 90.0) % 360.0
        _display.rotation_deg = new
        _log_asset, _log_note = self._channel_log_target(blot)
        self.log_operation(
            "rotation_changed",
            target_type="blot",
            target_id=blot.id,
            asset_sha256=_log_asset,
            note=_log_note,
            field="display.rotation_deg",
            old_value=old,
            new_value=new,
        )
        self.prov_rotate_label.setText(f"{new:.1f}")
        self.prov_rotate_dial.blockSignals(True)
        self.prov_rotate_dial.setValue(int(round(new * 10.0)))
        self.prov_rotate_dial.blockSignals(False)
        self._save_project()
        self.refresh_previews(regenerate="active")

    def _on_rotate_label_edited(self):
        try:
            value = float(self.prov_rotate_label.text())
        except ValueError:
            return
        value = max(-10.0, min(10.0, value))
        self.prov_rotate_label.setText(f"{value:.1f}")
        self.prov_rotate_dial.blockSignals(True)
        self.prov_rotate_dial.setValue(int(round(value * 10.0)))
        self.prov_rotate_dial.blockSignals(False)
        self._apply_rotation_immediately(int(round(value * 10.0)))

    def _on_flip_horizontal(self):
        blot = self._get_active_blot()
        if blot is None or not self.current_project:
            return
        _display = self._active_display()
        if _display is None:
            return
        old = bool(_display.flip_horizontal)
        new = not old
        _display.flip_horizontal = new
        _log_asset, _log_note = self._channel_log_target(blot)
        self.log_operation(
            "flip_horizontal_changed",
            target_type="blot",
            target_id=blot.id,
            asset_sha256=_log_asset,
            note=_log_note,
            field="display.flip_horizontal",
            old_value=old,
            new_value=new,
        )
        self._save_project()
        self.refresh_previews(regenerate="active")

    def _on_flip_vertical(self):
        blot = self._get_active_blot()
        if blot is None or not self.current_project:
            return
        _display = self._active_display()
        if _display is None:
            return
        old = bool(_display.flip_vertical)
        new = not old
        _display.flip_vertical = new
        _log_asset, _log_note = self._channel_log_target(blot)
        self.log_operation(
            "flip_vertical_changed",
            target_type="blot",
            target_id=blot.id,
            asset_sha256=_log_asset,
            note=_log_note,
            field="display.flip_vertical",
            old_value=old,
            new_value=new,
        )
        self._save_project()
        self.refresh_previews(regenerate="active")

    def _on_prov_grid_toggled(self, checked: bool):
        self.prov_grid_visible = bool(checked)
        self._refresh_provenance_only()

    def _on_legend_zone_toggled(self, checked: bool):
        self._legend_zone_visible = bool(checked)
        self.legend_zone_markers_cb.setEnabled(bool(checked))
        self.legend_zone_side_combo.setEnabled(bool(checked))
        self._refresh_provenance_only()

    def _on_legend_zone_markers_toggled(self, checked: bool):
        if not self.current_project:
            return
        blot = self._get_active_blot()
        if blot is None:
            return
        self._ensure_legend_zone_for_edit(blot)

        old = blot.legend_zone.show_markers
        new = bool(checked)
        blot.legend_zone.show_markers = new

        self.log_operation(
            "legend_zone_markers_changed",
            target_type="blot",
            target_id=blot.id,
            asset_sha256=blot.asset_sha256,
            field="legend_zone.show_markers",
            old_value=old,
            new_value=new,
        )
        self._save_project()

    def _on_legend_zone_side_changed(self, _index: int):
        if not self.current_project:
            return
        blot = self._get_active_blot()
        if blot is None:
            return

        new = self.legend_zone_side_combo.currentData()
        if new is None:
            return
        if blot.legend_zone is None and new == LegendZone().marker_side:
            return      # no stored zone and no change: nothing to store or log
        self._ensure_legend_zone_for_edit(blot)

        old = blot.legend_zone.marker_side
        if old == new:
            return
        blot.legend_zone.marker_side = new

        self.log_operation(
            "legend_zone_side_changed",
            target_type="blot",
            target_id=blot.id,
            asset_sha256=blot.asset_sha256,
            field="legend_zone.marker_side",
            old_value=old,
            new_value=new,
        )
        self._save_project()

    def _on_levels_changed(self):
        blot = self._get_active_blot()
        if blot is None or not self.current_project:
            return

        _display = self._active_display()
        if _display is None:
            return

        _is_drag = self._dragging_histogram

        # During a drag, _drag_start_levels holds the pre-drag state so the
        # commit log entry shows the full start→end range, not end→end.
        old_levels = self._drag_start_levels or {
            "black": int(_display.levels_black),
            "white": int(_display.levels_white),
            "gamma": float(_display.levels_gamma),
        }

        black = int(self.levels_black_slider.value())
        white = int(self.levels_white_slider.value())
        gamma = float(self.levels_gamma_slider.value()) / 100.0

        sender = self.sender()

        if white <= black:
            if sender is self.levels_black_slider:
                white = min(self.levels_white_slider.maximum(), black + 1)
                self.levels_white_slider.blockSignals(True)
                self.levels_white_slider.setValue(white)
                self.levels_white_slider.blockSignals(False)
            else:
                black = max(0, white - 1)
                self.levels_black_slider.blockSignals(True)
                self.levels_black_slider.setValue(black)
                self.levels_black_slider.blockSignals(False)

        new_levels = {
            "black": black,
            "white": white,
            "gamma": gamma,
        }

        _display.levels_black = black
        _display.levels_white = white
        _display.levels_gamma = gamma

        # Three paths: histogram drag (no log, no save, no refresh); slider
        # moves and the histogram drag commit go through the gesture committer
        # (one entry per gesture); typed black/white values stay one discrete
        # entry each, logged at once.
        _levels_key = ("levels_changed", "blot", blot.id, "display.levels", self._active_channel_key(blot))
        _is_histogram_commit = self._committing_histogram
        _is_slider_gesture = (not _is_drag and not _is_histogram_commit and sender in (
            self.levels_black_slider, self.levels_white_slider, self.levels_gamma_slider))

        if _is_slider_gesture or _is_histogram_commit:
            # The key carries the channel and a channel switch flushes first,
            # so asset/note name the channel the gesture started on.
            _log_asset, _log_note = self._channel_log_target(blot)
            self._gesture_committer.update(
                _levels_key, old_levels, new_levels, asset_sha256=_log_asset, note=_log_note,
                source=sender if _is_slider_gesture else None,
            )
        elif not _is_drag:
            _log_asset, _log_note = self._channel_log_target(blot)
            self.log_operation(
                "levels_changed",
                target_type="blot",
                target_id=blot.id,
                asset_sha256=_log_asset,
                note=_log_note,
                field="display.levels",
                old_value=old_levels,
                new_value=new_levels,
            )

        self.black_value_edit.setText(str(black))
        self.white_value_edit.setText(str(white))
        self.gamma_value_lbl.setText(f"{gamma:.2f}")
        self._update_gamma_badge()

        self.levels_histogram.set_gates(black, white)

        if _is_slider_gesture or _is_histogram_commit:
            self._gesture_committer.request_redraw(lambda: self.refresh_previews(regenerate="active"))
        elif not _is_drag:
            self._save_project()
            self.refresh_previews(regenerate="active")

    def _on_histogram_gate_changed(self, which: str, value: int):
        """Receive continuous drag updates from the histogram widget.

        Pushes the value into the matching slider, which fires _on_levels_changed
        with _dragging_histogram=True — that path updates _display and the text
        edits but skips logging, saving, and preview refresh for responsiveness.
        """
        if which == "black":
            slider = self.levels_black_slider
            edit   = self.black_value_edit
        else:
            slider = self.levels_white_slider
            edit   = self.white_value_edit
        value = max(0, min(int(value), slider.maximum()))

        # Snapshot levels at the very start of this drag for commit logging.
        if self._drag_start_levels is None:
            _display = self._active_display()
            if _display is not None:
                self._drag_start_levels = {
                    "black": int(_display.levels_black),
                    "white": int(_display.levels_white),
                    "gamma": float(_display.levels_gamma),
                }

        self._dragging_histogram = True
        slider.setValue(value)   # fires _on_levels_changed (drag path)
        self._dragging_histogram = False
        edit.setText(str(value))

    def _on_histogram_gate_commit(self):
        """Receive end-of-drag from the histogram widget.

        Calls _on_levels_changed once with _dragging_histogram=False so that
        the full save+log+refresh cycle runs exactly once per drag, using
        _drag_start_levels as the old_value for a meaningful log entry.
        """
        self._dragging_histogram = False
        # One log entry, drag start -> drag end, through the gesture committer,
        # committed immediately (the drag itself was never logged or saved).
        self._committing_histogram = True
        try:
            self._on_levels_changed()
        finally:
            self._committing_histogram = False
        self._drag_start_levels = None
        self._gesture_committer.flush()

    def _on_invert_toggled(self, checked: bool):
        blot = self._get_active_blot()
        if blot is None or not self.current_project:
            return

        _display = self._active_display()
        if _display is None:
            return

        old = bool(_display.invert)
        new = bool(checked)

        _display.invert = new

        _log_asset, _log_note = self._channel_log_target(blot)
        self.log_operation(
            "invert_changed",
            target_type="blot",
            target_id=blot.id,
            asset_sha256=_log_asset,
            note=_log_note,
            field="display.invert",
            old_value=old,
            new_value=new,
        )

        self._save_project()
        self.refresh_previews(regenerate="active")

    def _on_display_section_toggled(self, checked: bool):
        old_height = self._display_frame.sizeHint().height()
        self._display_body.setVisible(checked)
        self.display_toggle_btn.setText("⌄   Display" if checked else "›   Display")

        new_height = self._display_frame.sizeHint().height()
        self._display_frame.setMaximumHeight(new_height if not checked else 16777215)

        splitter = getattr(self, "_prov_splitter", None)
        delta = new_height - old_height
        if splitter is not None and delta != 0:
            sizes = splitter.sizes()
            if len(sizes) == 2:
                top, bottom = sizes
                splitter.setSizes([max(0, top + delta), max(0, bottom - delta)])

    def _on_include_in_final_toggled(self, checked: bool):
        blot = self._get_active_blot()
        if blot is None or not self.current_project:
            return

        if blot.is_nir() and blot.channels:
            target = self._get_active_channel_or_blot()
            old = bool(target.included_in_final)
            new = bool(checked)
            target.included_in_final = new
            blot.included_in_final = any(ch.included_in_final for ch in blot.channels)
        else:
            old = bool(blot.included_in_final)
            new = bool(checked)
            blot.included_in_final = new

        _log_asset, _log_note = self._channel_log_target(blot)
        self.log_operation(
            "included_in_final_changed",
            target_type="blot",
            target_id=blot.id,
            asset_sha256=_log_asset,
            note=_log_note,
            field="included_in_final",
            old_value=old,
            new_value=new,
        )

        self._save_project()
        self._populate_prov_blot_combo()
        self._refresh_final_only(fit=True)

    @staticmethod
    def _normalize_figure_reference(text) -> str | None:
        """Free text, trimmed; empty means not set (None)."""
        text = (text or "").strip()
        return text or None

    def _sync_figure_reference_edit(self) -> None:
        value = self.current_project.panel.figure_reference if self.current_project else None
        self.figure_reference_edit.blockSignals(True)
        self.figure_reference_edit.setText(value or "")
        self.figure_reference_edit.blockSignals(False)

    def set_figure_reference(self, text) -> bool:
        """Set panel.figure_reference through one logged
        figure_reference_changed entry (old -> new), then save. Every place
        that changes it goes through here (the Figure tab field; the blot
        transparency export dialog). Returns True if the value changed.
        Refused, after saying so, on a read-only project."""
        if not self.current_project:
            return False
        new = self._normalize_figure_reference(text)
        old = self.current_project.panel.figure_reference
        if new == old:
            return False
        if self._refuse_if_read_only("change the figure reference"):
            return False
        self.current_project.panel.figure_reference = new
        self.log_operation(
            "figure_reference_changed",
            target_type="project",
            target_id=self.current_project.project.id,
            field="panel.figure_reference",
            old_value=old,
            new_value=new,
        )
        self._save_project()
        return True

    def _on_figure_reference_edited(self) -> None:
        self.set_figure_reference(self.figure_reference_edit.text())
        self._sync_figure_reference_edit()      # trimmed, or reverted if refused

    def _on_border_toggled(self, checked: bool):
        if not self.current_project:
            return

        old = bool(self.current_project.panel.style.border_enabled)
        new = bool(checked)

        self.current_project.panel.style.border_enabled = new

        self.log_operation(
            "border_visibility_changed",
            target_type="project",
            target_id=self.current_project.project.id,
            field="panel.style.border_enabled",
            old_value=old,
            new_value=new,
        )

        self._save_project()
        self._refresh_final_only(fit=True)

    def _on_border_width_changed(self, value: int):
        if not self.current_project:
            return

        old = int(self.current_project.panel.style.border_width_px)
        new = int(value)

        self.current_project.panel.style.border_width_px = new

        self._gesture_committer.update(
            ("border_width_changed", "project", self.current_project.project.id,
             "panel.style.border_width_px", None),
            old, new,
        )
        self._gesture_committer.request_redraw(lambda: self._refresh_final_only(fit=True))

    def closeEvent(self, event):
        # Quitting right after a change: commit the pending gesture first.
        self._flush_gesture()
        if self._live_link is not None:
            self._live_link.close()         # the closing event, then the server stops
            self._live_link = None
        self._end_editing()
        super().closeEvent(event)

    def refresh_library(self):
        self.library_table.setRowCount(0)

        projects_root = self.workspace.projects_dir
        if not projects_root.exists():
            return

        rows = []

        for project_json in sorted(projects_root.glob("*/project.json")):
            try:
                project = self.workspace.load_project(str(project_json))

                if project.project.is_archived:
                    continue

                name = getattr(project.project, "name", "")
                project_id = getattr(project.project, "id", "")
                created = getattr(project.project, "created_utc", "")
                modified = getattr(project.project, "modified_utc", "")
                n_blots = len(getattr(project.panel, "blots", []) or [])

                rows.append({
                    "name": name,
                    "project_id": project_id,
                    "created": created,
                    "modified": modified,
                    "n_blots": n_blots,
                    "path": str(project_json),
                })

            except ProjectFormatTooNewError as e:
                # Listed, not hidden: opening it explains that an update is needed.
                rows.append(self._newer_format_library_row(project_json, e))
            except Exception as e:
                print(f"[library] failed to read {project_json}: {e}")

        # Sort by modified descending
        rows.sort(key=lambda r: r["modified"], reverse=True)

        self.library_table.setRowCount(len(rows))

        for row_idx, row in enumerate(rows):
            self.library_table.setItem(row_idx, 0, QTableWidgetItem(str(row["name"])))
            self.library_table.setItem(row_idx, 1, QTableWidgetItem(str(row["project_id"])))
            self.library_table.setItem(row_idx, 2, QTableWidgetItem(str(row["created"])))
            self.library_table.setItem(row_idx, 3, QTableWidgetItem(str(row["modified"])))
            self.library_table.setItem(row_idx, 4, QTableWidgetItem(str(row["n_blots"])))
            self.library_table.setItem(row_idx, 5, QTableWidgetItem(str(row["path"])))

        self.library_table.resizeColumnsToContents()
        self.library_table.setColumnWidth(5, 360)  # path column

    @staticmethod
    def _newer_format_library_row(project_json: Path, error: ProjectFormatTooNewError) -> dict:
        try:
            data = json.loads(project_json.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        meta = data.get("project") if isinstance(data, dict) else None
        meta = meta if isinstance(meta, dict) else {}
        name = str(meta.get("name") or project_json.parent.name)
        return {
            "name": f"{name} (needs a newer PysternBlot)",
            "project_id": str(meta.get("id") or project_json.parent.name),
            "created": str(meta.get("created_utc") or ""),
            "modified": str(meta.get("modified_utc") or ""),
            "n_blots": "",
            "path": str(project_json),
        }

    def _open_project_from_library(self, row: int, _column: int):
        item = self.library_table.item(row, 5)  # path column
        if item is None:
            return

        path = item.text().strip()
        if not path:
            return

        self.open_project_at(path)

    def open_project_by_id(self, project_id: str) -> None:
        """Open workspace/projects/<project_id>/project.json (the --project
        command-line option, used by the Pyblication plugin)."""
        path = self.workspace.projects_dir / project_id / "project.json"
        if not path.is_file():
            QMessageBox.warning(
                self, "Project not found",
                f"No project {project_id!r} in this workspace:\n{self.workspace.root}",
            )
            return
        self.open_project_at(str(path))

    def open_project_at(self, path: str) -> None:
        """Open a project.json and show its Final Result tab, as a
        double-click in the library does."""
        self._flush_gesture()
        try:
            project = self.workspace.load_project(path)
            if not self._begin_editing(project):
                return
            self._handle_duplicate_nir_channels(self.current_project)
            self._sync_controls_from_project()
            self.legend_tab.bind(
                self.current_project,
                self._get_legend_suggestions,
                self._add_legend_suggestion
            )
            # Must stay regenerate="all": crop previews are cached at
            # assets/<sha256>/preview_crop_<blot.id>[_ch<n>].tif, a key with no project
            # id, so two projects using the same image with the same blot id share one
            # file. Opening or switching a project must regenerate every preview;
            # never narrow this scope.
            self.refresh_previews(fit_figure=True, fit_original=True)
            self.tabs.setCurrentIndex(2)  # Final Result tab with current ordering: Home, Library, Final Result...
        except Exception as e:
            QMessageBox.critical(self, "Error opening project", str(e))
