# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, version 3 of the License.

import os
import sys
from pathlib import Path


def parse_project_arg(argv: list[str]) -> str | None:
    """The project id given with --project ID / --project=ID, or None.

    Used by the Pyblication plugin's open_project() to open a given project;
    without it the app starts exactly as before."""
    for i, arg in enumerate(argv):
        if arg == "--project" and i + 1 < len(argv):
            return argv[i + 1]
        if arg.startswith("--project="):
            return arg.split("=", 1)[1] or None
    return None


def parse_export_to_arg(argv: list[str]) -> str | None:
    """The path given with --export-to PATH / --export-to=PATH, or None.

    Used by the Pyblication plugin's open_project_send(): the path of the
    panel file Pyblication watches. Without it the app starts as before."""
    for i, arg in enumerate(argv):
        if arg == "--export-to" and i + 1 < len(argv):
            return argv[i + 1]
        if arg.startswith("--export-to="):
            return arg.split("=", 1)[1] or None
    return None


def check_export_to(path: str | None, project_id: str | None) -> tuple[str | None, str | None]:
    """(path, None) if --export-to can be used, else (None, why it was ignored).

    It needs --project, and must be an absolute path ending in .pdf whose
    folder exists. Pure (no Qt): the message is shown once a window exists."""
    if not path:
        return None, None
    prefix = "--export-to was ignored, so Keep this version is not available: "
    if not project_id:
        return None, prefix + "it only works together with --project."
    p = Path(path)
    if not p.is_absolute():
        return None, prefix + f"the path must be absolute (got {path!r})."
    if p.suffix.lower() != ".pdf":
        return None, prefix + f"the path must end in .pdf (got {path!r})."
    if not p.parent.is_dir():
        return None, prefix + f"its folder does not exist ({str(p.parent)!r})."
    return path, None


def _option_value(argv: list[str], name: str) -> str | None:
    """The value of NAME VALUE / NAME=VALUE in argv, or None (also for an
    empty value)."""
    for i, arg in enumerate(argv):
        if arg == name and i + 1 < len(argv):
            return argv[i + 1] or None
        if arg.startswith(name + "="):
            return arg.split("=", 1)[1] or None
    return None


def _given(argv: list[str], name: str) -> bool:
    return any(arg == name or arg.startswith(name + "=") for arg in argv)


def _same_file(a: Path, b: Path) -> bool:
    try:
        return os.path.normcase(a.resolve()) == os.path.normcase(b.resolve())
    except OSError:
        return os.path.normcase(str(a)) == os.path.normcase(str(b))


def check_live_options(argv: list[str], project_id: str | None,
                       export_to: str | None) -> dict:
    """The live-link launch options (docs/live-link-protocol.md), checked.

    Returns a dict with the usable ones and the problems:
      preview_to, link     both or neither (they only work together);
      canvas               a models.Canvas (the --canvas request, resolved);
      launch_error         combinations that were ignored (one launch
                           dialog, and stderr);
      canvas_error         a --canvas that was not applied (status bar,
                           stderr, and canvas_request in replies).
    Every option needs --project and a valid --export-to. Pure (no Qt)."""
    from .live_link import LINK_NAME_RE, parse_canvas_option, resolve_canvas

    out: dict = {}
    errors: list[str] = []
    preview_raw = _option_value(argv, "--preview-to")
    link_raw = _option_value(argv, "--link")
    canvas_raw = _option_value(argv, "--canvas")
    named = [n for n in ("--preview-to", "--link", "--canvas") if _given(argv, n)]
    if not named:
        return out
    if not project_id or not export_to:
        errors.append(f"{', '.join(named)} ignored: "
                      "they work only together with --project and a valid --export-to.")
        out["launch_error"] = "\n".join(errors)
        return out

    live = _given(argv, "--preview-to") or _given(argv, "--link")
    if live:
        prefix = "--preview-to and --link were ignored, so the live link is off: "
        problem = None
        if not preview_raw or not link_raw:
            problem = "they must be given together, each with a value."
        else:
            p = Path(preview_raw)
            if not p.is_absolute():
                problem = f"--preview-to must be absolute (got {preview_raw!r})."
            elif p.suffix.lower() != ".pdf":
                problem = f"--preview-to must end in .pdf (got {preview_raw!r})."
            elif not p.parent.is_dir():
                problem = f"the folder of --preview-to does not exist ({str(p.parent)!r})."
            elif _same_file(p, Path(export_to)):
                problem = "--preview-to must not be the --export-to file."
            elif not LINK_NAME_RE.match(link_raw):
                problem = ("--link must be 1 to 64 letters, digits, dots, dashes or "
                           f"underscores (got {link_raw!r}).")
        if problem:
            errors.append(prefix + problem)
        else:
            out["preview_to"] = preview_raw
            out["link"] = link_raw

    if _given(argv, "--canvas"):
        request, problem = parse_canvas_option(canvas_raw or "")
        canvas = None
        if request is not None:
            canvas, problem = resolve_canvas(request)
        if canvas is not None:
            out["canvas"] = canvas
        else:
            out["canvas_error"] = f"Canvas requested by Pyblication not applied: {problem}"
    if errors:
        out["launch_error"] = "\n".join(errors)
    return out


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv

    from .selfcheck import parse_selfcheck_args, run_selfcheck
    requested, out_path = parse_selfcheck_args(argv)
    if requested:
        # Windowless: exits before Qt is imported or any QApplication exists.
        sys.exit(run_selfcheck(out_path))

    from .app import run
    project_id = parse_project_arg(argv)
    export_to, export_to_error = check_export_to(parse_export_to_arg(argv), project_id)
    kwargs = {}
    if project_id:
        kwargs["project_id"] = project_id
    if export_to:
        kwargs["export_to"] = export_to
    if export_to_error:
        kwargs["export_to_error"] = export_to_error
    # Live link (Pyblication's open_project_live); nothing when not given.
    kwargs.update(check_live_options(argv, project_id, export_to))
    for key in ("launch_error", "canvas_error"):
        if kwargs.get(key):
            print(f"pysternblot: {kwargs[key]}", file=sys.stderr)
    run(**kwargs)

if __name__ == "__main__":
    main()
