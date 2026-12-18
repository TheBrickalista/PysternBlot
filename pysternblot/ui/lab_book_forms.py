# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, version 3 of the License.

"""Field forms of the lab book (Lab book tab, Preferences library).

A form shows one record and emits field_committed(name, value) when an edit
is committed (editing finished, focus out, a pick), never per keystroke, and
only when the value differs from the one it shows. It never changes a model
itself: the owner applies the value (and logs it), then calls accept(name)
or, if the change could not be saved, mark_unsaved(name).

Read-only: text fields become read-only (their text stays selectable and
copyable), pickers are disabled. A field whose edit was refused keeps its
text and is marked unsaved (amber) until the form is loaded again."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from ..labbook import ANTIBODY, METHOD, parse_rrid

UNSAVED_TIP = "Not saved: the project is read-only"


def mnemonic_text(text: str) -> str:
    """text for a widget that reads & as a mnemonic marker (tab, button,
    check box, menu action, form-row label): each literal & doubled, so it
    shows as &."""
    return (text or "").replace("&", "&&")
_UNSAVED_STYLE = "border: 2px solid #d97706; background: #fffbeb;"
_INVALID_STYLE = "border: 2px solid #dc2626;"

_RRID_HINT = {
    "invalid": "Not a valid RRID (expected RRID:AB_ followed by digits). Kept as typed.",
    "not_antibody": "A valid RRID, but not an antibody RRID (RRID:AB_…).",
}


def blot_label(blot) -> str:
    return blot.display_name or blot.protein_label.text or blot.id


def channel_label(blot, ch) -> str:
    name = ch.channel_label or (f"{ch.wavelength_nm} nm" if ch.wavelength_nm else "")
    return f"{blot_label(blot)} · ch{ch.channel_index}" + (f" ({name})" if name else "")


class CommitPlainText(QPlainTextEdit):
    """A multi-line field that commits on focus out."""
    committed = Signal()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.committed.emit()


def _choices(kind: str, field: str) -> list[tuple[str, Any]] | None:
    """(label, value) of a picker field; None for a text field."""
    if kind == ANTIBODY and field == "kind":
        return [("Primary", "primary"), ("Secondary", "secondary")]
    if kind == ANTIBODY and field == "clonality":
        return [("—", None), ("Monoclonal", "monoclonal"), ("Polyclonal", "polyclonal"),
                ("Recombinant", "recombinant")]
    if kind == METHOD and field == "kind":
        return [("Blocking", "blocking"), ("Transfer", "transfer"), ("Imaging", "imaging"),
                ("Gel", "gel"), ("Other", "other")]
    return None


_LABELS = {
    "kind": "Kind", "name": "Name", "target": "Target", "host": "Host species",
    "clonality": "Clonality", "clone": "Clone", "conjugate": "Conjugate",
    "supplier": "Supplier", "catalog_number": "Catalogue number", "lot": "Lot",
    "rrid": "RRID", "text": "Details",
}
FIELDS = {
    ANTIBODY: ("name", "kind", "target", "host", "clonality", "clone", "conjugate",
               "supplier", "catalog_number", "lot", "rrid"),
    METHOD: ("name", "kind", "text"),
}


class _FieldForm(QWidget):
    """Common machinery: widgets by field name, the values shown, commits,
    read-only and unsaved marks."""
    field_committed = Signal(str, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._widgets: dict[str, QWidget] = {}
        self._shown: dict[str, Any] = {}
        self._unsaved: set[str] = set()
        self._read_only = False
        self._loading = False

    # -- values ---------------------------------------------------------
    def value(self, field: str) -> Any:
        w = self._widgets[field]
        if isinstance(w, QComboBox):
            data = w.currentData()
            return None if data in ("", None) else data      # "" stands for None
        if isinstance(w, QPlainTextEdit):
            return w.toPlainText()
        return w.text()

    def values(self) -> dict[str, Any]:
        return {f: self.value(f) for f in self._widgets}

    def _set_widget(self, field: str, value: Any) -> None:
        w = self._widgets[field]
        if isinstance(w, QComboBox):
            idx = w.findData("" if value is None else value)
            if idx < 0:
                w.addItem(f"missing ({value})", value)
                idx = w.count() - 1
            w.setCurrentIndex(idx)
        elif isinstance(w, QPlainTextEdit):
            w.setPlainText("" if value is None else str(value))
        else:
            w.setText("" if value is None else str(value))

    def load(self, values: dict[str, Any]) -> None:
        """Show these values; clears every unsaved mark."""
        self._loading = True
        try:
            for field in self._widgets:
                self._set_widget(field, values.get(field))
                self._shown[field] = self.value(field)
        finally:
            self._loading = False
        for field in list(self._unsaved):
            self._clear_mark(field)
        self._unsaved.clear()
        self._after_load()

    def _after_load(self) -> None:
        pass

    def is_modified(self) -> bool:
        return any(self.value(f) != self._shown.get(f) for f in self._widgets)

    def _emit(self, field: str) -> None:
        if self._loading:
            return
        value = self.value(field)
        if value != self._shown.get(field):
            self.field_committed.emit(field, value)

    def accept(self, field: str) -> None:
        """The committed value was applied (and saved): it is now the shown value."""
        self._shown[field] = self.value(field)
        if field in self._unsaved:
            self._unsaved.discard(field)
            self._clear_mark(field)

    def mark_unsaved(self, field: str, tip: str = UNSAVED_TIP) -> None:
        """Keep the text, mark it amber: the edit was not saved."""
        self._unsaved.add(field)
        w = self._widgets[field]
        w.setStyleSheet(_UNSAVED_STYLE)
        w.setToolTip(tip)

    def is_unsaved(self, field: str) -> bool:
        return field in self._unsaved

    def _clear_mark(self, field: str) -> None:
        w = self._widgets[field]
        w.setStyleSheet("")
        w.setToolTip("")

    # -- building -------------------------------------------------------
    def _add_text(self, layout: QFormLayout, field: str, label: str, *, multiline=False):
        if multiline:
            w = CommitPlainText()
            w.setFixedHeight(70)
            w.committed.connect(lambda f=field: self._emit(f))
        else:
            w = QLineEdit()
            w.editingFinished.connect(lambda f=field: self._emit(f))
        self._widgets[field] = w
        layout.addRow(label, w)
        return w

    def _add_choice(self, layout: QFormLayout, field: str, label: str,
                    choices: list[tuple[str, Any]]):
        w = QComboBox()
        for text, value in choices:
            w.addItem(text, "" if value is None else value)   # PySide cannot find None
        w.activated.connect(lambda _i, f=field: self._emit(f))
        self._widgets[field] = w
        layout.addRow(label, w)
        return w

    def set_read_only(self, read_only: bool) -> None:
        self._read_only = read_only
        for w in self._widgets.values():
            if isinstance(w, (QLineEdit, QPlainTextEdit)):
                w.setReadOnly(read_only)
            else:
                w.setEnabled(not read_only)


class RecordForm(_FieldForm):
    """An antibody or a method preset."""

    def __init__(self, kind: str, parent=None):
        super().__init__(parent)
        self.kind = kind
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        form = QFormLayout()
        root.addLayout(form)
        for field in FIELDS[kind]:
            choices = _choices(kind, field)
            if choices is not None:
                self._add_choice(form, field, _LABELS[field], choices)
            else:
                self._add_text(form, field, _LABELS[field], multiline=(field == "text"))
        self.rrid_hint = QLabel("")
        self.rrid_hint.setWordWrap(True)
        self.rrid_hint.setStyleSheet("color: #b91c1c; font-size: 11px;")
        self.rrid_hint.setVisible(False)
        if kind == ANTIBODY:
            form.addRow("", self.rrid_hint)
            rrid = self._widgets["rrid"]
            rrid.setPlaceholderText("RRID:AB_…")
            rrid.textChanged.connect(self._check_rrid)
        root.addStretch(1)

    def set_record(self, record) -> None:
        self.load(record.model_dump() if record is not None else {})
        self.setEnabled(record is not None)

    def _after_load(self) -> None:
        if self.kind == ANTIBODY:
            self._check_rrid()

    def rrid_status(self) -> str | None:
        return parse_rrid(self.value("rrid"))[1] if self.kind == ANTIBODY else None

    def _check_rrid(self, *_args) -> None:
        """Flag an RRID that does not parse, as it is typed; never reject it."""
        status = self.rrid_status()
        hint = _RRID_HINT.get(status or "")
        self.rrid_hint.setText(hint or "")
        self.rrid_hint.setVisible(bool(hint))
        if "rrid" not in self._unsaved:
            self._widgets["rrid"].setStyleSheet(_INVALID_STYLE if status == "invalid" else "")

    def _clear_mark(self, field: str) -> None:
        super()._clear_mark(field)
        if field == "rrid":
            self._check_rrid()


NONE_ITEM = "(none)"
FROM_LIBRARY = "__from_library__"

PROBE_LABELS = {
    "primary_antibody_id": "Primary antibody", "primary_dilution": "Primary dilution",
    "primary_incubation": "Incubation", "secondary_antibody_id": "Secondary antibody",
    "secondary_dilution": "Secondary dilution", "amount_loaded": "Amount loaded",
    "blocking_id": "Blocking", "transfer_id": "Transfer", "imaging_id": "Imaging",
    "imaging_note": "Imaging note",
}
PROBE_PICKERS = {
    "primary_antibody_id": ANTIBODY, "secondary_antibody_id": ANTIBODY,
    "blocking_id": "blocking", "transfer_id": "transfer", "imaging_id": "imaging",
}
_PROBE_ORDER = ("primary_antibody_id", "primary_dilution", "primary_incubation",
                "secondary_antibody_id", "secondary_dilution", "amount_loaded",
                "blocking_id", "transfer_id", "imaging_id", "imaging_note")


class ProbeForm(_FieldForm):
    """What one ECL blot or NIR channel was probed and imaged with. Pickers
    list the project's records, "(none)", and "From library…"; picking that
    last item emits library_requested(field) instead of a commit.

    When the blot or channel is linked to a loading plan, the plan's amounts
    win (decision 9): set_amount_summary(text) shows them read-only in place
    of the free-text Amount loaded field, whose stored value is kept."""
    library_requested = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        form = QFormLayout()
        self._form = form
        root.addLayout(form)
        for field in _PROBE_ORDER:
            if field in PROBE_PICKERS:
                w = self._add_choice(form, field, PROBE_LABELS[field], [(NONE_ITEM, None)])
                w.setMinimumWidth(220)
            else:
                self._add_text(form, field, PROBE_LABELS[field])
            if field == "amount_loaded":
                self.amount_summary = QLabel("")
                self.amount_summary.setWordWrap(True)
                self.amount_summary.setTextInteractionFlags(Qt.TextSelectableByMouse)
                self.amount_summary.setToolTip(
                    "From the loading plan (Gels page). The text typed here before is kept "
                    "and used again if the link is removed.")
                form.addRow("Amount loaded (plan)", self.amount_summary)
                form.setRowVisible(self.amount_summary, False)
        self._widgets["amount_loaded"].setPlaceholderText("e.g. 20 µg per lane")
        self.acquisition_title = QLabel("Acquisition (from the image file, read-only)")
        self.acquisition_title.setStyleSheet("font-weight: 600; margin-top: 8px;")
        self.acquisition = QLabel("")
        self.acquisition.setWordWrap(True)
        self.acquisition.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.acquisition.setStyleSheet("color: #4b5563;")
        root.addWidget(self.acquisition_title)
        root.addWidget(self.acquisition)
        root.addStretch(1)

    def _emit(self, field: str) -> None:
        if not self._loading and self.value(field) == FROM_LIBRARY:
            # Back to the shown value; the owner copies from the library.
            self._loading = True
            try:
                self._set_widget(field, self._shown.get(field))
            finally:
                self._loading = False
            self.library_requested.emit(field)
            return
        super()._emit(field)

    def set_choices(self, antibodies, methods) -> None:
        """Fill the pickers from the project's records."""
        for field, kind in PROBE_PICKERS.items():
            w: QComboBox = self._widgets[field]
            w.blockSignals(True)
            w.clear()
            w.addItem(NONE_ITEM, "")
            if kind == ANTIBODY:
                records = [(a.name or a.id, a.id) for a in antibodies]
            else:
                records = [(m.name or m.id, m.id) for m in methods if m.kind == kind]
            for text, value in records:
                w.addItem(text, value)
            w.addItem("From library…", FROM_LIBRARY)
            w.blockSignals(False)

    def set_amount_summary(self, text: str | None) -> None:
        """The plan's amounts (read-only) in place of the Amount loaded field
        when linked to a plan; None shows the field again."""
        self.amount_summary.setText(text or "")
        self._form.setRowVisible(self._widgets["amount_loaded"], text is None)
        self._form.setRowVisible(self.amount_summary, text is not None)

    def amount_field_shown(self) -> bool:
        return not self._widgets["amount_loaded"].isHidden()

    def set_probe(self, probe, acquisition: list[str]) -> None:
        self.load(probe.model_dump() if probe is not None else {})
        self.acquisition.setText("\n".join(acquisition) or "None recorded.")
