# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, version 3 of the License.

"""The application's color scheme: always Light.

The UI's stylesheets hard-code light backgrounds and dark text, so a dark
system palette makes parts of it unreadable. apply_color_scheme() pins the
app to Light right after the QApplication is created. It is an app-level
display setting: it never touches a project, its log or any export.

Developer switch (not for end users, not in the UI or the user docs):
PYSTERNBLOT_COLOR_SCHEME = light | dark | system (case and surrounding
whitespace ignored). Unset or empty means light; any other value is reported
on stderr and treated as light. "system" follows the OS, which reproduces
the dark-mode bug without changing the OS setting. When the variable is set
(to any value), one diagnostic line is printed on stderr.
"""

from __future__ import annotations

import os
import sys

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPalette

ENV_VAR = "PYSTERNBLOT_COLOR_SCHEME"
VALID = ("light", "dark", "system")
DEFAULT = "light"


def parse_color_scheme(raw: str | None) -> tuple[str, str | None]:
    """(scheme, warning) for the env var's raw value. Pure.

    Unset or blank gives ("light", None); an invalid value gives
    ("light", a message saying it was ignored)."""
    if raw is None:
        return DEFAULT, None
    value = raw.strip().lower()
    if not value:
        return DEFAULT, None
    if value in VALID:
        return value, None
    return DEFAULT, (f"{ENV_VAR}={raw!r} is not one of "
                     f"{', '.join(VALID)}; using {DEFAULT}.")


def light_palette() -> QPalette:
    """An explicit light palette (Fusion's light colors).

    Built by hand because QStyleFactory.create("Fusion").standardPalette()
    follows the active color scheme in PySide6 6.11: it is dark while the
    scheme is Dark, so it cannot be relied on as the light fallback."""
    window = QColor("#efefef")
    base = QColor("#ffffff")
    text = QColor("#000000")
    disabled_text = QColor("#bebebe")
    p = QPalette()
    for group in (QPalette.Active, QPalette.Inactive, QPalette.Disabled):
        p.setColor(group, QPalette.Window, window)
        p.setColor(group, QPalette.Button, window)
        p.setColor(group, QPalette.Base, base)
        p.setColor(group, QPalette.AlternateBase, QColor("#f7f7f7"))
        p.setColor(group, QPalette.ToolTipBase, QColor("#ffffdc"))
        p.setColor(group, QPalette.ToolTipText, text)
        p.setColor(group, QPalette.Light, QColor("#ffffff"))
        p.setColor(group, QPalette.Midlight, QColor("#e3e3e3"))
        p.setColor(group, QPalette.Mid, QColor("#a0a0a0"))
        p.setColor(group, QPalette.Dark, QColor("#a0a0a0"))
        p.setColor(group, QPalette.Shadow, QColor("#696969"))
        p.setColor(group, QPalette.Highlight, QColor("#308cc6"))
        p.setColor(group, QPalette.HighlightedText, QColor("#ffffff"))
        p.setColor(group, QPalette.BrightText, QColor("#ffffff"))
        p.setColor(group, QPalette.Link, QColor("#0000ff"))
        p.setColor(group, QPalette.LinkVisited, QColor("#ff00ff"))
        p.setColor(group, QPalette.PlaceholderText, QColor("#7f7f7f"))
        fg = disabled_text if group == QPalette.Disabled else text
        p.setColor(group, QPalette.WindowText, fg)
        p.setColor(group, QPalette.Text, fg)
        p.setColor(group, QPalette.ButtonText, fg)
    p.setColor(QPalette.Disabled, QPalette.Highlight, QColor("#919191"))
    return p


def apply_color_scheme(app) -> None:
    """Pin APP (a QApplication) to the Light color scheme, or to what the
    developer switch asks for. Call it right after the QApplication is
    created, before any window or dialog."""
    raw = os.environ.get(ENV_VAR)
    scheme, warning = parse_color_scheme(raw)
    if warning:
        print(f"pysternblot: {warning}", file=sys.stderr)
    hints = app.styleHints()
    fallback = False
    if scheme == "system":
        hints.unsetColorScheme()
    elif scheme == "dark":
        hints.setColorScheme(Qt.ColorScheme.Dark)
    else:
        hints.setColorScheme(Qt.ColorScheme.Light)
        if hints.colorScheme() != Qt.ColorScheme.Light:
            # The platform theme ignored the request (offscreen, some Linux
            # setups): a style and palette that do not depend on it.
            app.setStyle("Fusion")
            app.setPalette(light_palette())
            fallback = True
    if raw is not None:
        result = getattr(hints.colorScheme(), "name", hints.colorScheme())
        print(f"pysternblot: color scheme requested={scheme} (env {raw!r}) "
              f"result={result} fusion_fallback={'yes' if fallback else 'no'}",
              file=sys.stderr)
