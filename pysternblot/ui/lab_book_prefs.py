# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, version 3 of the License.

"""Lab book preferences kept per machine user (QSettings), never in the
workspace or a project: the note author's name or initials. Each note
version stores the author set when it was written; changing it here never
changes a note."""

from __future__ import annotations

from PySide6.QtCore import QSettings

KEY_AUTHOR = "lab_book/author"

AUTHOR_HELP = ("Stored with each note you write. Plain text, not verified: it records "
               "who says they wrote the note, not who did.")


def _settings() -> QSettings:
    return QSettings()  # org/app configured in app.py


def note_author() -> str | None:
    """The author for new note versions, or None when not set."""
    value = _settings().value(KEY_AUTHOR, "", type=str)
    return (value or "").strip() or None


def set_note_author(value: str | None) -> None:
    """Set the author (stripped); blank removes it (notes get null)."""
    text = (value or "").strip()
    if text:
        _settings().setValue(KEY_AUTHOR, text)
    else:
        _settings().remove(KEY_AUTHOR)
