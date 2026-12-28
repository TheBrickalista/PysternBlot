# Pyblication plugin

[Pyblication](https://github.com/TheBrickalista/Pyblication) keeps the
figures of a manuscript traceable: every panel in a figure is linked to the
exact files it was made from. PysternBlot ships a Pyblication plugin, so
that when you put a PysternBlot export into a Pyblication workspace,
Pyblication recognises which PysternBlot project produced it and records
that project with the panel.

PysternBlot works exactly as before without Pyblication. The plugin is only
an entry point that Pyblication looks for. PysternBlot does not depend on
Pyblication and never imports it.

## How an export is recognised

Every export PysternBlot writes (final figure as PNG, PDF or SVG, annotated
TIFFs, legend-zone PNGs) is recorded in the project's operation log as an
`export_generated` entry with the file's SHA-256 (see
[Provenance](provenance.md)). This entry is saved to `project.json` before
the export dialog says "Exported", so the file can be recognised straight
away.

When Pyblication asks about a file, the plugin:

1. computes the file's SHA-256;
2. looks through `projects/*/project.json` in the workspace for an
   `export_generated` entry with that hash;
3. returns that project, or nothing if no project logged the file.

If several projects logged the same file (for example a copied project),
the most recent entry wins, and the other projects are listed.

The plugin only reads. It never changes a project, an asset or any other
file in the workspace.

## What Pyblication records

For the recognised project, the plugin lists the files the figure is made
from:

| Name in Pyblication | File | Why |
|---|---|---|
| `project.json` | `projects/<id>/project.json` | Panel layout, crops, display settings, labels, marker sets and the operation log |
| `assets/<sha256>/original.<ext>` | the stored original of every image the project uses | Each blot image, each membrane overlay, each NIR channel |
| `attachments/<sha256>/original.<ext>` | each lab-book attachment, `assets/<sha256>/original.<ext>` (role `sidecar`) | Gel photos, Ponceau stains, protocols: kept with the figure's record, not figure data |

Marker sets are stored inside `project.json`, so the workspace preset
library (`presets/protein_ladders.json`) is not part of a figure. Crop
previews (`assets/<sha256>/preview_crop_*.tif`) are rebuilt from the
originals and are not listed either. Fonts are system fonts.

The plugin also gives Pyblication a short provenance record: the project
id and name, the export's log entry (time, format, size and its hash in the
log chain), the result of verifying the log chain, and the PysternBlot
version.

For an export made on a canvas, the provenance also carries the export's
size records, copied unchanged from its log entry, so that Pyblication can
place the panel at its true size:

| Key | Content |
|---|---|
| `canvas` | The reference page: `{preset, page_width_mm, page_height_mm}` (`preset` is `null` for a custom page) |
| `panel` | The panel: `{width_mm, height_mm, height_mode, computed_height_mm}` (`height_mm` is `null` and `height_mode` is `"fit"` when the height follows the content) |
| `scale` | The factor applied to every blot image |
| `images` | One record per image row: `{blot_id, channel_index, native_px, effective_ppi}` |
| `warnings` | The active warnings: `[{code, message}]` |

These keys are absent, not `null`, for exports without a canvas and for
exports made by earlier versions.

## Opening a project from Pyblication

`pyb edit <panel>` in Pyblication starts PysternBlot on the right project:

```sh
pysternblot --project <project-id>
```

The same option can be used directly. Without `--project`, PysternBlot
starts as usual, on its Home tab.

## Keeping a new panel version

Pyblication can also start PysternBlot with the path of the panel file it
watches:

```sh
pysternblot --project <project-id> --export-to /absolute/path/panels/blot.pdf
```

A **Keep this version** button then appears in the toolbar and next to
**Export…**. It is enabled while that project is open. It writes the final
PDF, the same file as the PDF export, to that path:

- **Atomically:** the PDF is written to `.<name>.part` next to the path,
  flushed to disk, then renamed over it, so Pyblication never sees a partly
  written file.
- **Only over earlier exports of this project:** an existing file whose
  SHA-256 isn't recorded by this project's own `export_generated` entries is
  not overwritten. The check runs again just before the rename.

Each Keep is logged as a `final_pdf` export, and the project is saved, as for
any export. `plugin.identify()` therefore finds the project for the new file.
The status bar confirms it, and "Kept HH:MM:SS · name · sha…" stays there
until the next Keep.

`--export-to` must be absolute, end in `.pdf`, have an existing folder, and
come with `--project`. Otherwise PysternBlot starts normally without the
button and says why.

The plugin offers this launch as `open_project_send(project_id,
project_path, export_to, provenance=None)` in `describe()`. It is an optional
extension of plugin protocol 1, which Pyblication may use or ignore.
`provenance` is accepted and ignored. (The button was called **Send to
Pyblication** during development. The old method and attribute names are
kept for compatibility.)

## Live link

Pyblication can also follow the panel while you edit it. With
`open_project_live` (announced as `describe()["live_link"] == 1`), it starts
PysternBlot with `--preview-to <file> --link <name>`, and optionally a
`--canvas` to ask for:

- After every change, PysternBlot rewrites a **live preview** PDF, the same
  figure Keep would write, about half a second after the last redraw. It is
  not recorded in the project.
- Pyblication can ask over a local socket for the session's **status** and
  ask PysternBlot to **keep this version**, with the same result as the
  button.
- If Pyblication asks for a canvas that differs from the project's,
  PysternBlot asks you once whether to use it.

When Pyblication disconnects, PysternBlot stays open and the preview stops;
**Keep this version** still works. The protocol is specified in
[Live link protocol](../live-link-protocol.md).

## Workspace location

The workspace is `~/.pysternblot`. Set the `PYSTERNBLOT_WORKSPACE`
environment variable to use another folder, for the app and for the
plugin alike.
