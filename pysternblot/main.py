# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, version 3 of the License.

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
    prefix = "--export-to was ignored, so Send to Pyblication is not available: "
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
    run(**kwargs)

if __name__ == "__main__":
    main()
