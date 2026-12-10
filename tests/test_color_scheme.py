# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only

"""The color scheme pin (pysternblot/ui/color_scheme.py).

Everything here is independent of the host's theme and of whether the
platform plugin honors color schemes: apply_color_scheme() runs against a
fake app whose styleHints() is a mock. What cannot be tested here is that
the rendered UI is actually light on a dark OS: the offscreen platform
ignores color schemes (colorScheme() is always Unknown), so such a test
would pass trivially. That is covered by the manual dark-mode checklist."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QPalette

from pysternblot.ui import color_scheme as cs
from pysternblot.ui.color_scheme import (
    ENV_VAR,
    apply_color_scheme,
    light_palette,
    parse_color_scheme,
)

# -- parsing ---------------------------------------------------------------

@pytest.mark.parametrize("raw", [None, "", "   ", "\t\n"])
def test_unset_or_blank_is_light_without_warning(raw):
    assert parse_color_scheme(raw) == ("light", None)


@pytest.mark.parametrize("raw, expected", [
    ("light", "light"), ("dark", "dark"), ("system", "system"),
    ("LIGHT", "light"), (" Dark ", "dark"), ("SYSTEM", "system"),
    ("\tlight\n", "light"), ("SyStEm", "system"),
])
def test_valid_values_case_and_whitespace(raw, expected):
    assert parse_color_scheme(raw) == (expected, None)


@pytest.mark.parametrize("raw", ["blue", "auto", "lite", "dark mode", "0"])
def test_invalid_values_fall_back_to_light_with_warning(raw):
    scheme, warning = parse_color_scheme(raw)
    assert scheme == "light"
    assert warning and ENV_VAR in warning and repr(raw) in warning


# -- applying (fake app, no platform involved) -------------------------------

def _fake_app(honors: bool = True, reports=None):
    """A fake QApplication. honors: colorScheme() reports what was set;
    otherwise it reports REPORTS (e.g. Dark or Unknown)."""
    app = MagicMock()
    hints = app.styleHints.return_value
    state = {"scheme": Qt.ColorScheme.Unknown}

    def _set(s):
        if honors:
            state["scheme"] = s
    hints.setColorScheme.side_effect = _set
    hints.colorScheme.side_effect = lambda: (
        state["scheme"] if honors else reports)
    return app, hints


def test_default_sets_light_and_no_fallback_when_honored(monkeypatch, capsys):
    monkeypatch.delenv(ENV_VAR, raising=False)
    app, hints = _fake_app(honors=True)
    apply_color_scheme(app)
    hints.setColorScheme.assert_called_once_with(Qt.ColorScheme.Light)
    hints.unsetColorScheme.assert_not_called()
    app.setStyle.assert_not_called()
    app.setPalette.assert_not_called()
    assert capsys.readouterr().err == ""       # unset: nothing printed


@pytest.mark.parametrize("reported", [Qt.ColorScheme.Dark, Qt.ColorScheme.Unknown])
def test_fallback_when_light_is_ignored(monkeypatch, reported):
    monkeypatch.delenv(ENV_VAR, raising=False)
    app, hints = _fake_app(honors=False, reports=reported)
    apply_color_scheme(app)
    hints.setColorScheme.assert_called_once_with(Qt.ColorScheme.Light)
    app.setStyle.assert_called_once_with("Fusion")
    (palette,), _ = app.setPalette.call_args
    assert palette.color(QPalette.Window).lightness() > 200
    assert palette.color(QPalette.WindowText).lightness() < 60


def test_system_unsets_and_never_falls_back(monkeypatch):
    monkeypatch.setenv(ENV_VAR, "system")
    app, hints = _fake_app(honors=False, reports=Qt.ColorScheme.Dark)
    apply_color_scheme(app)
    hints.unsetColorScheme.assert_called_once_with()
    hints.setColorScheme.assert_not_called()
    app.setStyle.assert_not_called()
    app.setPalette.assert_not_called()


def test_dark_sets_dark_without_fallback(monkeypatch):
    monkeypatch.setenv(ENV_VAR, " DARK ")
    app, hints = _fake_app(honors=False, reports=Qt.ColorScheme.Light)
    apply_color_scheme(app)
    hints.setColorScheme.assert_called_once_with(Qt.ColorScheme.Dark)
    app.setStyle.assert_not_called()
    app.setPalette.assert_not_called()


def test_invalid_value_warns_then_applies_light(monkeypatch, capsys):
    monkeypatch.setenv(ENV_VAR, "blue")
    app, hints = _fake_app(honors=True)
    apply_color_scheme(app)
    hints.setColorScheme.assert_called_once_with(Qt.ColorScheme.Light)
    err = capsys.readouterr().err.splitlines()
    assert len(err) == 2
    assert "is not one of" in err[0] and "'blue'" in err[0]
    assert "requested=light" in err[1] and "result=Light" in err[1]


# -- diagnostic line ---------------------------------------------------------

def test_diagnostic_line_when_set_and_honored(monkeypatch, capsys):
    monkeypatch.setenv(ENV_VAR, "light")
    app, _ = _fake_app(honors=True)
    apply_color_scheme(app)
    err = capsys.readouterr().err.splitlines()
    assert err == [("pysternblot: color scheme requested=light (env 'light') "
                    "result=Light fusion_fallback=no")]


def test_diagnostic_line_reports_fallback(monkeypatch, capsys):
    monkeypatch.setenv(ENV_VAR, "Light")
    app, _ = _fake_app(honors=False, reports=Qt.ColorScheme.Unknown)
    apply_color_scheme(app)
    err = capsys.readouterr().err.splitlines()
    assert len(err) == 1
    assert "requested=light" in err[0]
    assert "result=Unknown" in err[0]
    assert "fusion_fallback=yes" in err[0]


def test_diagnostic_line_for_empty_value(monkeypatch, capsys):
    # Set but empty still counts as set: one line, light requested.
    monkeypatch.setenv(ENV_VAR, "")
    app, _ = _fake_app(honors=True)
    apply_color_scheme(app)
    err = capsys.readouterr().err.splitlines()
    assert len(err) == 1 and "requested=light (env '')" in err[0]


def test_no_output_when_unset(monkeypatch, capsys):
    monkeypatch.delenv(ENV_VAR, raising=False)
    app, _ = _fake_app(honors=False, reports=Qt.ColorScheme.Dark)
    apply_color_scheme(app)
    assert capsys.readouterr().err == ""


# -- the explicit palette ----------------------------------------------------

def test_light_palette_is_light_in_every_group():
    p = light_palette()
    for group in (QPalette.Active, QPalette.Inactive):
        for role in (QPalette.Window, QPalette.Base, QPalette.Button):
            assert p.color(group, role).lightness() > 200, (group, role)
        for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
            assert p.color(group, role).lightness() < 60, (group, role)
    # Disabled text is greyed but still readable on the light window.
    assert 100 < p.color(QPalette.Disabled, QPalette.Text).lightness() < 230
    assert p.color(QPalette.Disabled, QPalette.Window).lightness() > 200


def test_module_stays_away_from_project_data():
    # An app-level display setting: no storage, log or export code.
    with open(cs.__file__, encoding="utf-8") as f:
        src = f.read()
    for name in ("storage", "logchain", "integrity", "export", "Workspace"):
        assert f"import {name}" not in src and f".{name} import" not in src
