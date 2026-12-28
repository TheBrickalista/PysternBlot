# Pystern Blot — Architecture

This document describes how Pystern Blot is structured internally, for
contributors and maintainers. For how to set up a development environment and
submit changes, see the [contributing guide](https://pysternblot.readthedocs.io/en/stable/contributing.html).

## Overview

Pystern Blot is a cross-platform desktop application (Python ≥ 3.11,
PySide6 / Qt 6) that treats a Western blot image as an informatic object with a
documented origin and processing history. All domain state is held in Pydantic
v2 models and persisted as JSON; source images are stored content-addressed by
SHA-256; every state mutation is recorded to an operation log.

## Entry point

`main.py` → `app.py` → creates a `Workspace`, instantiates `MainWindow(ws)`, and
runs the Qt event loop. The workspace root is `~/.pysternblot/`, or
`$PYSTERNBLOT_WORKSPACE` when set (`paths.default_workspace()`, a Qt-free
module; `app.default_workspace` still works). `--project <id>` opens
`projects/<id>/project.json` after the window is shown
(`MainWindow.open_project_by_id` → `open_project_at`, the same sequence as a
double-click in the library); without it the app starts as before.
`--selfcheck` exits before Qt is imported.

## Data model (`models.py`)

All domain state is Pydantic v2 models. The hierarchy is:

```
Project
└── Panel
    ├── style (Style)
    ├── crop_template (CropTemplate: w, h) — shared crop size, in reference pixels
    ├── reference_pixel_size_um (Optional[float]) — finest scaling pixel size
    ├── blots: list[Blot]
    │   ├── crop (Crop: x, y — position only; w/h kept for backward compat)
    │   ├── display (DisplaySettings: levels, invert, rotation, flips, overlay + its own levels)
    │   ├── protein_label
    │   ├── ladder (Blot-level calibration)
    │   ├── overlay_ladder (optional OverlayLadder)
    │   ├── included_in_final: bool = True
    │   ├── modality: "ecl" | "nir_fluorescence"
    │   └── channels: list[BlotChannel]   # NIR only; empty for ECL blots
    ├── layout (order: list[blot_id])
    ├── legend (upper_rows / lower_rows: LegendRow — cells, cell_groups, parent_groups)
    ├── lane_layout (header_block, groups)
    ├── canvas (Optional[Canvas]: preset snapshot, page_width/height_mm,
    │           panel_width_mm, panel_height_mm | None = fit) — format 2
    └── figure_reference (Optional[str]: "Fig. 2B"; a project is one panel)
```

`panel.figure_reference` needs no format bump: a format 1 reader keeps it as
an unknown field. It changes only through `MainWindow.set_figure_reference()`,
one `figure_reference_changed` entry (old → new) and a save; the Figure tab's
field calls it. The integrity report carries it as `panel.figure_reference`
(null when unset); the HTML report shows it only when set.

`Project` also holds `assets: dict[sha256, AssetEntry]`, `marker_sets`,
`operation_log` and `lab_book` (see *Lab book* below). `ProjectMeta` (the lightweight record stored alongside each
project) carries `is_archived: bool = False`, which soft-hides a project from
the library while leaving it on disk.

**Key invariants:**

- `Crop.w` / `Crop.h` are retained on the model for backward compatibility but
  are **ignored** at render and storage time — the authoritative crop size is
  `Panel.crop_template`, expressed in **reference pixels** (see *Physical scale*
  below). Each blot contributes only its own position (`Crop.x`, `Crop.y`), in
  its own native pixels; its crop size in native pixels is
  `physical_scale.native_crop_size(project, blot)`.
- `Blot.included_in_final` controls whether a blot appears in the rendered
  panel. Excluded blots remain fully stored, editable, and visible in the blot
  selector — this is how alternative exposures are documented rather than
  deleted.
- New fields must be added with defaults so that existing `project.json` files
  continue to load.

## Workspace / storage (`storage.py`)

`Workspace` manages `~/.pysternblot/`:

- `assets/<sha256>/original.<ext>` — SHA-256-deduplicated imported source files
- `assets/<sha256>/preview_crop*.tif` — cached 16-bit TIFF after
  rotation + levels + crop
- `projects/<project_id>/project.json` — full Pydantic model dump
- `presets/` — marker sets and suggestion lists

`import_asset()` hashes the source file and copies it into the asset store
unchanged. `ensure_blot_crop_preview(blot, panel, project=project)` applies
rotation → levels → crop and caches the result as a per-blot TIFF in native
pixels (never resampled); crop position comes from `blot.crop.x/y`, crop size
from `panel.crop_template` converted to the blot's native pixels (without
`project=` it falls back to the template as-is). **Render code reads this
cache** — callers must call `ensure_blot_crop_preview` for each blot before
rendering.

`load_project()` migrates older projects: it seeds `crop_template` for projects
that predate it, re-reads ImageQuant 800 metadata from stored originals that
have none (`parse_iq800_metadata`, logged as `iq800_metadata_backfilled`), and
reconciles `reference_pixel_size_um`. Changes are made in memory and logged;
nothing is written until the project is saved.

Every JSON file Pystern Blot writes with `json.dumps` goes through
`jsonsafe.dumps_strict()`: strict RFC 8259 output, non-finite floats written as
`null` (`project.json` itself is written by Pydantic, which does the same).

The portable `.pbarchive` format is a ZIP containing a manifest, the project
JSON(s), and all referenced assets. Import is two-pass: every asset is
SHA-256-verified against its path component *before* anything is written to the
receiving workspace; already-present content is skipped (idempotent); imported
projects receive an `imported_from_archive` log entry.

## Image pipeline (`image_utils.py`)

Two loaders exist — use the correct one:

- **`load_image_uint16(path)`** — strict; accepts only native 16-bit grayscale
  (`I;16`, `I;16L`, `I;16B`). Use for any path that must guarantee 16-bit input.
- **`load_image_as_uint16(path)`** — permissive; accepts 16-bit grayscale
  (unchanged) and 8-bit sources (`L`, `P`, `RGB`, `RGBA`, converted to grayscale
  and cast to uint16 with values kept in the 0–255 range, no upscaling). Use for
  display rendering and crop-preview generation. Always call it on the original
  asset, never on a preview or working-copy TIFF.

Bit-depth helpers: `is_jpeg(path)` (magic-byte detection) and
`get_bit_depth(path)`.

8-bit handling: the original asset is never converted; internal processing is
uint16 throughout, with 8-bit values occupying the 0–255 range of the uint16
space; `levels_white` defaults to 255 for 8-bit sources and 65535 for 16-bit.
JPEG is hard-rejected as a blot source at every import entry point (blot,
NIR channel, overlay); it is accepted only as a lab-book attachment
(`attachments.py`: type sniffing, HEIC refusal, size limits, EXIF GPS
detection), referenced only from `lab_book.attachments` and never from
`project.assets`. `models.check_attachment_isolation` (a `Project` validator,
also run by `project_json_text` and `_attach_new_blot`) refuses any blot,
overlay or channel that uses a JPEG-coded attachment, even one also
registered in `project.assets`, and any other attachment not registered
there. A project with attachments is project format 3
(`migrations.required_format_version`).

Processing functions are all uint16-in / uint16-out:
`apply_levels_uint16` (black/white/gamma/invert in float32, clipped back to
uint16), `rotate_uint16` (Pillow `"I"` int32 rotation, clipped back),
`crop_uint16` (clamped slice), and `uint16_to_qimage` (zero-copy
`QImage.Format_Grayscale16`).

> **Pillow note:** save uint16 TIFFs with
> `Image.frombuffer("I;16", (w, h), arr.tobytes(), "raw", "I;16", 0, 1)`.
> `Image.fromarray(arr, mode="I;16")` is deprecated and removed in Pillow 13.

## Rendering (`render.py`)

`build_panel_scene(project, workspace_root)` and `build_provenance_scene(...)`
each return a `QGraphicsScene` rebuilt from scratch on every refresh (no
incremental update). Callers must call `ensure_blot_crop_preview` for each blot
first. Image loading here uses the permissive `load_image_as_uint16` so 8-bit
sources display.

`build_panel_scene` stacks only blots where `included_in_final` is `True`, in a
fixed column layout: ladder column (left) → image column → protein label column
(right). Each crop is drawn at its blot's display scale (`1 / f`, see *Physical
scale*), so the image column width and row heights come from the displayed
size; overlay-ladder markers are placed at `(y_px − crop_y) × display scale`.
`build_provenance_scene` overlays an interactive `CropRectItem` on the full
original image, sized to the blot's native crop: moving it updates only
`blot.crop.x/y`; resizing it writes `panel.crop_template` back in reference
pixels (affecting all blots).

Upper legend rows are laid out by the pure function
`compute_upper_legend_layout()` (in the Qt-free `legend_layout.py`, with
`derive_lane_groups`, `_contiguous_runs` and the other run/span helpers;
render, labbook, legend_order and the Legend tab all use this one copy, and
render re-exports the names) and drawn by `_draw_upper_legend_block()`, the
single path used by both the Figure tab and the legend export zone
(`draw_legend_into_scene`). Each upper cell's id is resolved bottom-up: a run of
the same `parent_groups` id in the row below (multi-level headers), else a lane
group of the lane-reference row, else the cell's even slot. With empty
`parent_groups` this is exactly the two-level layout. Each row layout's
`sources` records where a grouped cell took its extent from (`("parent", a,
b)`, `("lane", a, b)` or None), which `legend_order.group_links` reads.
Lower rows use `_draw_legend_row_core`.

### Text at true size (all projects)

Every text item is made by `render.add_text` (never `QFont(family, pt)` /
`scene.addText`). Qt converts point sizes to pixels with the logical DPI (72 on
macOS, 96 elsewhere) and rounds them to whole pixels, so `add_text` sets the
size in pixels: a whole size N uses `setPixelSize(N)` (what macOS drew before);
a fractional size uses pixel size `round(pt × 100)` on an item scaled 0.01,
with the document margin × 100, so N pt is N scene units on every platform.
`effective_pt(item)` reads the size back. Items carry a role in
`data(ROLE_KEY)` (`TEXT_ROLES`, `LINE_ROLES`) so the canvas warnings can read
the fonts and line widths from the scene.

### Canvas layout (`build_panel`)

`build_panel(project, root) -> PanelRender` (scene, canvas, page_rect,
panel_rect, scale, images, warnings); `build_panel_scene` returns its scene. `PanelRender` carries `page_rect` (the
reference page, on screen only) and `panel_rect` (at (0, 0), the page's
top-left: what exports contain; `export_rect` is the panel, else the items'
bounds). Without `panel.canvas` it runs the natural layout, unchanged
(`LayoutMetrics.NATURAL`, scene units = image pixels). With a canvas
(`_build_on_canvas`), scene units are pt and the layout fills the **panel**,
not the page: `LayoutMetrics.TRUE_SIZE` gives the fixed parts (margins, gaps,
ticks, non-cosmetic 0.5 pt lines, legend spacing), the label columns are sized
from their text, and every image is scaled by one factor `s`: from the panel
width in fit mode (`panel_height_mm` None; the panel's height is then the
content's plus the margin), or `min(s_w, s_h)` for a fixed height. Up to four
passes correct for text overhang, with a floor of `MIN_CANVAS_SCALE`. Images
are never resampled (native pixmap, item scale). `canvas.py` (no Qt) holds the
unit helpers, `page_record` / `panel_record`, `describe` (the status line),
`PlacedImage` (effective ppi = 72 / pt per native pixel) and `canvas_warnings`
(stable codes `WARNING_CODES`; too_wide / too_tall compare the panel with the
page and the preset's maximum height). Presets come from `journal_presets.py`
(no Qt), which loads `resources/journal_presets.json`, a byte copy of
Pycrograph's file (pinned SHA-256 in `tests/test_journal_presets.py`);
`publisher_widths` gives the quick widths and guides, `narrowest_width_mm` a
new panel's default width.

Canvas exports (`ui/export_mixin.py`) draw `panel_rect` only:
`_write_canvas_pdf` renders on a page of `ceil(w) × ceil(h)` pt with the
content at its top-left, then `_exact_media_box` rewrites Qt's `/MediaBox` and
its equal `/TrimBox` in memory, at the same byte length so the xref stays
valid, before one write. It refuses (`PdfPageBoxError`, nothing written) if
the file has not exactly one MediaBox, a Crop/Bleed/Art box, a differing
TrimBox, or a box that would not fit. `_write_canvas_svg` declares mm through
1/100 pt steps; `_canvas_png_image` renders box × dpi pixels.
`canvas_provenance` adds `canvas` (the page), `panel`, `scale`, `images`,
`warnings` (and `png_dpi`) to the `export_generated` entry.

On screen, `MainWindow._decorate_canvas_page` adds view-only items to the
displayed scene (exports build their own): the page sheet, the shade outside
the panel, the panel outline, the guides and their labels, and the
`ui/panel_handle.PanelEdgeHandle` grips (not in read-only mode), each tagged
in `data(ROLE_KEY)`. A drag moves only the outline and a size tag; its release
calls `apply_panel_drag` (deferred past the mouse event), which goes through
`MainWindow.set_canvas`, the single entry point for a canvas change (one
`canvas_changed` entry, then a save; `fit_view=False` keeps the zoom).

### EPS export (`eps_engine.py`)

Qt 6 has no PostScript output, so the final-figure EPS goes through a Python
`QPaintEngine`: `EpsPaintDevice` (a page of w × h pt at `_PDF_RESOLUTION`
dpi; `metric()` and `paintEngine()` only, the engine kept referenced from
Python) and `EpsPaintEngine`, which claims all paint-engine features (with
none, Qt rasterises text, images and lines). `export_final_eps` uses the
PDF's page geometry (`_figure_size_pt` without a canvas, the exact panel box
with one, stated in `%%HiResBoundingBox`; `%%BoundingBox` rounded outwards)
and the PDF's painter setup (`_figure_painter_setup`, shared with
`_write_scene_pdf` / `_write_canvas_pdf`), then calls `scene.render()` as the
PDF does: one drawing path, and cosmetic pens one device pixel wide in both.

- **Text as outlines.** `drawTextItem` is left to `QPaintEngine`'s default,
  which fills each text run's glyph outlines (`drawPath`). No font is embedded
  or named. Editable text is the PDF's and SVG's job: Affinity converts EPS
  text to curves whatever the file contains (a spike with embedded Type 42
  fonts showed it), and journals that ask for EPS then never depend on fonts.
- **Vectors.** Every draw is `gsave`, the clip paths (device space;
  `ReplaceClip` resets them, `IntersectClip` adds one, `clip`/`eoclip` by
  fill rule), the item transform, the drawing, `grestore`. Paths fill with
  `fill` / `eofill` by their fill rule; pens map width, colour, cap (Qt's
  default SquareCap is `2 setlinecap`), join, miter limit and dashes (the
  dash array Qt's PDF engine writes). A cosmetic pen is stroked after
  `pbDev setmatrix` (the device matrix), so its width is in device pixels.
- **Images**: lossless at their own pixel size, 8 bits per component,
  `/FlateDecode` + `/ASCII85Decode` in an image dictionary (never DCT);
  `/DeviceGray` when every pixel is grey, else `/DeviceRGB`; 16-bit grey is
  reduced by Qt's conversion, which gives exactly the PDF's pixels
  (`tests/test_eps_export.py` compares every 16-bit level); alpha is
  composited onto white. The source rect is honoured (the whole image is
  written, clipped to the target).
- **No silent degradation.** PostScript has no transparency: opacity or a
  colour alpha below 1, any brush but a solid colour, a composition mode
  other than SourceOver, a perspective transform or a tiled pixmap is
  recorded as a problem, and `write()` raises `EpsUnsupportedError` (the
  export shows it; nothing is written or logged). A Python exception cannot
  cross Qt's C++ painter, so every engine method records its own errors the
  same way. The final-figure scene uses none of these (the Multiply membrane
  overlay exists only in the provenance scene).

The file is DSC 3.0 (`%!PS-Adobe-3.0 EPSF-3.0`, LanguageLevel 3, one page,
prolog in a private `PysternBlotEPS` dictionary), written through a temp file
and logged as `export_generated` (`format: "eps"`, field `final_eps`, the
canvas provenance on a canvas). The rendering tests compare Ghostscript's
rendering with Qt's raster of the same figure (the PNG export on a canvas);
CI installs Ghostscript and sets `PYSTERNBLOT_REQUIRE_GS=1` so they never
skip.

## Physical scale (`physical_scale.py`)

Some instruments export a fixed pixel grid whatever area was imaged (ImageQuant
800: always 2400 × 3296 px), so pixel size varies per file. Only instruments
opted in by `scaling_pixel_size_um(asset)` drive scaling — today ImageQuant 800
metadata whose XResolution passed the Image Area cross-check; Typhoon and LI-COR
pixel sizes are informational.

- `Panel.reference_pixel_size_um` = the finest scaling pixel size among **all**
  blots (included or not), kept in step by `reconcile_reference_pixel_size()`.
  When it changes between two known values, `crop_template` is rescaled by
  `old / new` to keep its physical size; every change is logged.
- Per blot, `f = reference / pixel size` (≤ 1 for coarser images; 1 when either
  is unknown). Native crop = template × f; the crop is drawn at `1 / f`
  (bilinear, display only).
- `scale_warnings()` reports panels that mix known and unknown pixel sizes and
  membrane overlays whose pixel size differs from their blot's; they are shown
  above the figure and in the integrity reports (`physical_scale` per blot).

## Crop handles (`ui/crop_rect_item.py`)

`CropRectItem` implements Inkscape-style resize handles: 4 corners (resize both
axes) and 4 edge midpoints (resize one axis), each with a small visual square and
a larger invisible hit zone, and cursor changes per zone. Its callbacks receive
`crop_scene_rect()`, the rectangle itself in scene coordinates, not
`sceneBoundingRect()` (which includes half the pen width on each side).

## UI (`pysternblot/ui/`)

`MainWindow` is assembled via Python mixins (the mixins carry no Qt base class,
so there is no Qt multiple-inheritance):

```
MainWindow(_ProjectIOMixin, _MarkerSetMixin, _OverlayLadderMixin, _ExportMixin,
           _LabBookMixin, QMainWindow)
```

- **`main_window.py`** — builds tabs and widgets; owns the refresh pipeline,
  display controls, and blot navigation. Levels controls adapt their range to
  the active blot's bit depth.
- **`project_io_mixin.py`** — project create/open/import, operation logging
  (`log_operation`), 8-bit/JPEG gating, archive manager.
- **`marker_set_mixin.py`** — protein-ladder preset CRUD.
- **`overlay_ladder_mixin.py`** — overlay-ladder assignment and protein-label
  controls.
- **`export_mixin.py`** — PNG/PDF/SVG/EPS/TIFF and integrity-report exports,
  with a pre-export 8-bit warning.
- **`legend_tab.py`** — standalone legend-editing widget. It compares the
  legend with its last committed state on each committed edit, and
  `take_edits()` gives the log entries (`legend_mode_changed`,
  `legend_rows_resized`, `legend_row_changed`). `MainWindow._on_legend_changed`
  logs them, then saves. A row's font spin goes through the gesture committer
  (`legend_row_font_size_changed`). Rows move within their zone by a drag
  handle (drop indicator) or ▲ / ▼ / Alt+arrows: `rows_reordered(zone, src,
  dst)` (pending typed text committed first) goes to
  `_LabBookMixin._on_legend_rows_reordered`, which snapshots (legend and lab
  book), calls `legend_order.reorder_legend_rows` (Qt-free: one
  `legend_rows_reordered` entry with the old/new order as old indices and
  left labels, `gel_link_rows` when `GelLink.legend_rows` follow, group
  warnings in its note), saves, and rolls back on a failed save. Notes
  (lane row changed, `lost` group links by row identity) show on the moved
  row. `set_read_only` disables the handles and buttons.
- **`lab_book_tab.py`** — the Lab book tab (pages *Gels*, *Blots &
  channels*, *Antibodies & methods* and *Notes*; it opens on *Blots &
  channels*), bound like the legend tab
  (`LabBookTab.bind(project, host)`). Every change is a `labbook.py` call
  (which logs it) made after `host.lab_book_may_edit()` and followed by
  `host.lab_book_committed()`, which is True only if project.json was
  written. If not (the edit lock was lost, or the save was refused), the
  change is undone in memory (`labbook.snapshot()` before, `roll_back()`
  after: the lab book and the unsaved log entries), so no page shows as
  recorded what is not on disk. Unlike other edits after a lost lock, which
  stay on screen unsaved, a lab-book record must never look recorded. A
  refused or unsaved edit keeps its text, marked amber, until the tab is
  shown again. Forms are in
  `lab_book_forms.py` (one commit per edit, never per keystroke).
- **`lab_book_gels.py`** — the Gels page (`GelsPage`: plans, `LaneEditor`,
  `CategoriesDialog`) and the gel box of Blots & channels (`GelLinkBox`).
  Changes go through `apply_change()` (may edit, `labbook` call, save, roll
  back if not written). Lane values and category names come from the legend's
  menu list (`host.lab_book_legend_suggestions`), as the Legend tab's do.
  **`gel_mockup.py`** draws one gel (`GelMockup`, painting through the
  module-level `paint_gel`, which the experiment sheet uses too); its layout maths and hit
  tests are in the Qt-free **`gel_layout.py`**. A bracket drag emits one
  `range_changed` at release. The gel box also shows the plan-vs-legend
  check and the two fills; their preview dialog is **`lab_book_fill.py`**
  (`FillDialog`). A legend fill snapshots `panel.legend` too
  (`labbook.snapshot(project, legend=True)`), so a failed save restores it;
  either way the host's `lab_book_legend_replaced()` reloads the Legend tab
  with `reload_from_project()` (which resets its `_committed` baseline, so
  `_record_edits` does not log the fill again) and redraws the figure. The
  Legend tab's top strip shows `labbook.legend_plan_warning()` with a
  "Lab book ▸" button; the Figure tab shows nothing.
- **`lab_book_notes.py`** — the Notes page. It only appends:
  `labbook.add_entry`, `revise_entry` (Correct…, through the composer) and
  `withdraw_entry`; nothing edits a stored version. Text is shown as plain
  text (no rendering, no resources). The experiment date starts empty. The
  verification line is built from `labbook.verify_entries`. A refused or
  unsaved note, correction or withdrawal is rolled back (as above); the
  composer keeps its draft, marked amber; the draft survives
  reloads and is cleared when saved or when another project is bound.
- **`lab_book_prefs.py`** — the note author (`lab_book/author` in QSettings,
  per machine user; blank removes it, notes get `author: null`), edited in the
  Lab book library frame and saved at once.
- **`lab_book_mixin.py`** — the tab's host in `MainWindow`: read-only refusal,
  save, the offer to set a blot's antibody name (logged
  `antibody_name_changed`), and the guard that asks before unsaved library
  edits are lost (leaving Preferences, closing the window).
- **`lab_library_editor.py`** — Preferences → Lab book library
  (`presets/lab_library.json`, `Workspace.read_lab_library` /
  `save_lab_library`). Edits stay in the form until Save; switching entry,
  New, Duplicate, Delete, leaving Preferences or closing asks Save / Discard /
  Cancel. Every write re-reads the file and changes one entry. A file that does
  not load is reported and never overwritten.

## Integrity reporting (`integrity.py`)

`build_integrity_report()` constructs project metadata, panel layout, and a
per-blot provenance record. For each asset (blot source, NIR channel source,
membrane overlay), `_asset_info()` opens the stored original, re-verifies its
SHA-256, and records bit depth, dimensions, and mode; 8-bit assets get a
`bit_depth_warning`, highlighted amber in the HTML report. It also records
`lossy_jpeg` (what `image_utils.detect_lossy_jpeg()` finds in the stored
original: a JPEG file or a JPEG-compressed TIFF, which can reach the store
from a 1.0.0–1.0.2 project or a `.pbarchive` import) and a
`lossy_jpeg_warning`, shown as a red row in the HTML report.

Each blot record carries `modality`, `display_name`, `antibody_name`, the
blot-level `operations` (crop, rotation, flips, levels, invert) and
`channels`: `[]` for ECL blots, and for NIR blots one record per channel, in
model order, built by `_channel_record()`. A channel record holds the
channel's identity and labels, `crop_source` (`"channel"` or
`"blot_fallback"`), its effective `crop` (`Blot.get_channel_crop`), the
`native_crop_px` actually cut (`native_crop_size(project, blot)`, as the
renderer uses), its own display fields (levels, invert, rotation, flips,
`gamma_warning`; `_channel_display_fields()`), and `source_image`: the
channel asset's `_asset_info()`, with crop-region saturation computed on that
channel's effective crop. The HTML report shows one sub-row per channel under
its blot.

Crop geometry has one source: `storage.crop_render_args()` returns the
renderer's arguments (`CropRenderArgs`: asset, levels, rotation, flips and
the crop window in the rotated, flipped frame) for a blot or a channel; the
preview cache, the report and the live readout all use it. Crop-region
saturation reads the **source** pixels under the displayed crop through
`image_utils.source_crop_window()`: the inverse of the renderer's own affine
matrix (`_rotation_window()`, shared with `levels_rotate_flip_crop_uint16`),
nearest neighbour, with a validity mask for Pillow's out-of-source fill, which
is not counted.

Each ECL blot's `operations` and each channel record carry `levels_clipping`
(`null` at NIR blot level, whose `blot.display` the figure does not render):
`compute_levels_clipping()` on the rendered crop, in display terms, with the
fill excluded. It gives white and black counts, fractions and solid counts
(the same 3×3 erosion as saturation), `source_at_full_scale_count` and
`source_at_zero_count` over the clipped pixels (`null` for float sources),
`out_of_source_count`, and `warning`. The rule (`levels_clipping_warns()`) is a
solid count reaching `SATURATION_SOLID_PIXEL_THRESHOLD` on either side. The
wording (`levels_clipping_warning()`) states what the display shows and what
the source held there, never a cause. The HTML report shows it in the
Levels cell (`_levels_cell()`), amber when the rule fires; the Saturation
cell keeps source saturation only. The main window shows the same counts next to the levels
controls (`levels_clipping_readout()`), measured from the preview render
through `ensure_blot_crop_preview(on_render=...)`; it is display-only.

A detailed variant embeds the full chronological operation log. The schema is
`pysternblot.integrity_report.v5` (`…detailed_integrity_report.v5`): v4 plus
the top-level `lab_book` section (`labbook.lab_book_report()`, see *Lab book*
below), `{"present": false}` for a project without one. The HTML report shows
its Lab book section only when there is a lab book.

`write_integrity_html()` treats every report value as untrusted, since labels,
names, ids, the operation log and acquisition metadata can come from an
imported `.pbarchive` or from a source file's tags. Every value is escaped
with `_esc()` (`html.escape(str(value), quote=True)`), and markup produced on
purpose, such as `<br>`, is joined around the escaped parts. The page carries a
Content-Security-Policy (`REPORT_CSP`) that forbids all scripts and external
loads. Malformed acquisition metadata (a string where a number is expected, a
scalar where a list or dict is expected) is shown as text rather than making
the report fail.

`collect_exports()` derives the report's `exports` from the operation log:
every `export_generated` entry (which records `path`, `format`, `sha256` and
`size_bytes` of the written file) and every `source_asset_exported` entry is
re-hashed against the file now at its path and given a status (`ok`,
`changed`, `missing`, `unreadable`, `not_recorded`, `superseded`);
`exports_summary` counts them, and the HTML report lists them in an "Exported
files" table.

### Blot transparency PDF (`transparency.py`)

`write_blot_transparency_pdf()` writes a cover page and one page per figure
row (`panel_rows.render_rows`, Qt-free, which `render._render_rows`
returns: included ECL blots, included NIR channels, in `layout.order`). Every printed value comes from the integrity report passed
in (`figure_rows()` pairs each row with its blot or channel record, channels
by position); `excluded_items()` names what has no row. The export
(`_ExportMixin.export_blot_transparency`, dialog `ui/transparency_dialog.py`)
logs a changed figure reference through `set_figure_reference()`, saves,
writes the report JSON and HTML, then the PDF citing the JSON's SHA-256, then
optionally the included rows' sources (`_export_source_rows`, shared with
**Export All Source Files**). Each file gets `export_generated` with its hash
(formats `integrity_report_json`, `integrity_report_html`,
`blot_transparency_pdf`), then a save.

**Lane labels** (`loading_order.py`, Qt-free, 1.6.0): when a figure row has
a gel link (`_figure_rows_linked`, via `effective_gel_link`), the
transparency and journal dialogs get `lane_labels=True` and show a combo
(`figure_legend` default, never remembered; `x_marks`, `figure_lanes`,
`all_lanes`). Without a link the dialogs are built and called as in 1.5.0.
`row_footer(row, loading_order)` adds `row_line()` after the crop line, for
rows whose report record (`lab_book.figure_rows`) has a `gel_link`; the gel's
lanes come from `lab_book.gels` in the same report, never from the project.
`_cover_lines` adds a *Loading plans* list (`cover_lines`). The drawn legend
is not touched. Every `export_generated` entry of the export carries
`lane_labels`; the journal README rows get the same line
(`ReadmeRow.loading_order`), and `OnPages.loading_order` /
`loading_order_some` add it to the instructions' "On these pages" sentence.
Lane notes and note text are never read. `tests/data/lab_book_pages_golden.json`
(1.5.0's texts) pins the default output.

Each page shows the figure view (`build_provenance_scene` as the app shows
it) and, when `RowDisplay.needs_as_acquired` (levels not 0..full scale with
γ 1, or a rotation or flip), an "as acquired" view: the same scene built with
`display_override=as_acquired_display(...)` (linear levels, no rotation, no
flips, the figure's invert; the overlay's own settings unchanged). Its
outline is the displayed crop window mapped back to source coordinates by
`image_utils.crop_window_source_corners()`, which uses `_rotation_window`'s
matrix, the transform `source_crop_window` uses. Markers come from
`render._figure_marker_bands` (the figure's own filter) and are drawn on the
figure view, and on the as-acquired view only when its orientation is the
figure's. On the figure view, pixels outside the source
(`image_utils.displayed_source_mask`, the validity mask `source_crop_window`
uses) are painted #d9d9d9 on the page, so the renderer's black fill does not
read as a scan edge; the figure renderer is unchanged.

Qt's PDF engine does not write the overlay's Multiply blend mode (the overlay
would be drawn opaque), so `_composite()` renders each view's image and
overlay in an ARGB32 raster first. The writer works at 72 dpi (1 device unit =
1 pt) with `LosslessImageRendering`, so each view is embedded once at its own
pixel size, Flate-compressed RGB, never JPEG. All text is in the panel
style's font family (`style.font_family`, Arial by default), with
`QFont.PreferNoShaping`, so text copied or extracted from the PDF (hashes,
times) matches what is shown.

Lane labels are the panel legend, drawn by the figure's own renderer
(`render.draw_legend_into_scene`, as the Zone + Legend export uses it, not a
copy) into a scene whose x = 0 is the crop's left edge and whose image
column is the crop's width: the legend's lanes, spread evenly over that
width, fall on the crop's lanes by construction. `build_lane_legend()`
prints the scene at `LANE_LABEL_PT` (7 pt for the style's base font),
smaller when the widest lane label would not fit its lane, never below
`LANE_LABEL_MIN_PT` (4 pt; the view then notes the labels are crowded).
`_view_layout()` reserves the legend's height at 7 pt above the image, so
shrinking only leaves room. The legend zone plays no part. On the
as-acquired view, labels follow the markers' rule (only in the figure's
orientation). An empty legend draws nothing and the figure view notes it.
A "Captured with" footer line (`capture_line()`) reads the model, imaging
mode and exposure from the source's `acquisition_metadata`, tolerating any
value type.

`write_row_pages()` writes, for each figure row, the same page as the
combined PDF (`_draw_row_page`, same views and text) as a one-page PDF and
an SVG (`QSvgGenerator`, 1 user unit = 1 pt), plus a footer line citing
the report JSON's name and SHA-256 and the export time, since these pages
travel without the cover. File names come from `row_page_stem()`:
`<base>_row<n>[_<protein>][_<wavelength>nm|_ch<i>]_uncropped`, the base from
`figure_reference_base()` ("Fig. 2B" -> `Fig2B`), every part through
`safe_name_part()` (Greek letters by name, ASCII, `[A-Za-z0-9-]`, at most 40
characters). In the SVG, each view's composited image is a lossless PNG
data URI at its own pixel size, and all text, the legend's included, stays
`<text>`. The writers log nothing; the export logs each file.

## Operation logging

Every mutation that should appear in an integrity report calls
`log_operation(operation, *, target_type, target_id, field, old_value,
new_value, ...)`, appending an `OperationLogEntry` to `project.operation_log`.
Old/new values pass through `_plain_log_value()`: Pydantic models are stored as
their `model_dump()` dict, JSON-serialisable values as-is, anything else as
`str()`; non-finite floats (NaN, ±Infinity) become `None` before the entry is
hashed, so the stored value is exactly what the chain hashed. The log is
persisted as part of `project.json`; each entry is hash-chained to the previous
one (`logchain.py`).

## Lab book (`labbook.py`)

`Project.lab_book` (`models.LabBook`, 1.6.0): antibodies and method presets
(project copies of library entries, `origin` naming the library entry),
per-blot or per-channel `ProbeRecord`s, one `GelPlan` per gel, `GelLink`s from
blots and channels to their gel with the range of gel lanes the figure shows,
append-only `NotebookEntry` versions, and `attachments` (reserved, not yet
written).

- **Storage:** inside `project.json`, outside `panel`, so
  `live_link.render_key` (panel, assets, marker sets) does not change with it.
  `None` until first used; `storage.project_json_text` then leaves the key
  out, so a project without a lab book is written exactly as 1.5.0 wrote it.
  No format bump: 1.4.0/1.5.0 keep it as an unknown field (`_Model`) through
  open, save and archive export.
- **Loose on load:** the models check types only. Shape rules (values per
  lane, lane ranges, duplicate ids) are reported by `labbook.problems()`, and
  references that do not resolve (a removed blot, an unknown antibody) by
  `probe_missing_references()` / `link_missing_references()`; nothing is
  repaired or dropped, so a lab book never stops a project from opening.
- **Notes:** `add_entry()` / `revise_entry()` / `withdraw_entry()` append a
  version (new `salt`, `supersedes_sha256` = previous version's hash) and log
  `lab_book_entry_added` / `lab_book_entry_revised` with its hash, author,
  date and links, never its text or salt (the first lab-book change also logs
  `lab_book_created`). `verify_entries()` is the single check of the notes
  against themselves and the log (`ok`, `broken`, `changed`, `unlogged`,
  `missing`); it is Qt-free so a command-line verifier can reuse it.
- **Hashes:** `canonical_sha256()`; the exact canonical form, for third
  parties, is in `docs/concepts/provenance.md` (*Canonical form of lab-book
  hashes*).
- **Report:** `lab_book_report()` copies named fields only, so a newer app's
  unknown fields, note text and salts never reach a report.
  `figure_rows` gives, per figure row (`panel_rows.render_rows`), the
  effective gel link and `inherited`; each `gel_links` record has
  `compared_rows` (`assign_rows`: the legend row per category, `stored` when
  it is the link's own choice; null when the gel is missing).
- **Methods records:** `copy_from_library()` copies one library entry under a
  new project id with `origin` (`library_entry_id`, `copied_utc`,
  `library_sha256` = `library_entry_sha256()`), logged
  `lab_book_record_added`; `change_record()` logs one
  `lab_book_record_changed` per changed field (whole record before and after,
  the field in `note`); `record_drift()` is `"changed"` only when the library
  entry changed since the copy and now differs, `"gone"` when it was deleted;
  `update_from_library()` applies it (logged); `remove_record()` raises
  `RecordInUseError` while a probe record or gel uses the record, else logs
  `lab_book_record_removed` with the old value.
- **Probe records:** `set_probe_field()` (one `probe_record_changed` per
  changed field, the record created on first use). When duplicate NIR channel
  numbers are renumbered (`_handle_duplicate_nir_channels`),
  `remap_channel_links()` moves the blot's probe records and gel links to
  their channels' new indices in the same gesture, logged once as
  `lab_book_links_remapped` (every move in its note). A duplicated index
  follows the first channel that had it (`Blot.resolve_channel`). A record on
  an index no channel had stays missing: if the renumbering gave its index to
  a channel, it moves above the new indices instead. Notes keep their links
  (append-only).
- **Duplicate keys:** two probe records (or gel links) for one (blot,
  channel), e.g. from a hand-edited `project.json`, are reported in
  `problems()` (the report's `lab_book.problems`) and never resolved by
  picking one: `find_probe()` and `set_probe_field()` raise
  `DuplicateKeyError`; the tab shows the row as *conflict: N records*, refuses
  edits naming the records (`probe_summary()`), and offers
  `remove_probe()` (logged `probe_record_removed` with the old record).
- **Library:** `presets/lab_library.json` (`models.LabLibrary`), created empty
  by `Workspace.ensure()`; projects copy from it and never reference it.
- **Loading plans:** `add_gel`, `rename_gel`, `set_gel_preset`, `remove_gel`
  (refused while `gel_users()`: gel links, latest note versions),
  `set_categories` (values follow by name; renames explicit, carried),
  `resize_lanes` (refused past a link's range), `set_lane_field`,
  `set_lane_value`, `fill_down` (one `gel_lane_changed` for the run). Gel
  links: `set_gel_link` (default range per §7.3: `default_range`),
  `effective_gel_link` (a channel inherits its blot's), `remove_gel_link`
  (duplicates). Read-only helpers: `amount_summary` (the plan's amounts win
  when linked; the probe record's `amount_loaded` is kept),
  `lane_count_warning`, `marker_set_warnings` (a link, not a sync). None of
  it is in `panel`, so `render_key` is unchanged.
- **Legend lanes:** `lane_reference_rows(legend)` (every lower row, else the
  last upper row) is the one rule; `transparency._lane_reference_rows` calls
  it, and `legend_lane_count()` counts its cells. `legend_categories(legend)`
  (left labels of upper then lower rows, trimmed, blanks and case-insensitive
  duplicates skipped) gives `add_gel` a new plan's categories.
- **Plan ↔ legend (spec 7.4):** `check_plan_vs_legend(project, link)` →
  `LegendCheck` (`match`, `differs`, `lane_count`, `no_legend`, or
  `missing_gel`), computed on display and in the report's `gel_links`
  records (`legend_check`, `differences`), never stored. `assign_rows`
  gives each category (and "Sample", a pseudo-category) one row readable
  lane by lane, the same for the check and both fills: the row stored on
  the link (`GelLink.legend_rows`, `{key: {zone, index}}`, only for a
  non-default fill choice; left out of dumps while empty) while it exists
  and is readable, else the trimmed, case-insensitive label match, else the
  lane-reference row (only when its left label is empty) for the first key
  still without one; values compare trimmed, case-sensitive.
  `LegendCheck.rows` / `compared_rows_text` and `describe_row` name the rows
  used ("upper row 2 (unlabelled)", "(stored choice)"). `legend_empty`
  (report record too) flags a `differs` / `lane_count` check whose compared
  legend cells are all empty, worded as "Legend empty in lanes …". Fill targets are those rows plus `NEW_UPPER`
  (inserted just above the lane-reference row, or after the upper rows when
  there are lower rows, so `lane_reference_rows` is unchanged) and
  `NEW_LOWER`. A stored choice is logged as `gel_link_changed` on
  `lab_book.gel_links[key].legend_rows` in the same save as its fill;
  stored upper indices follow rows inserted above the lane row. Lanes map legend
  lane i ↔ gel lane first + i − 1 for i = 1..min(M, N) (`lane_mapping`);
  nothing beyond is compared or filled. `legend_lane_values` reads a
  group-label upper row one level deep (a cell grouped over a lane group of
  the lane reference covers it); deeper nesting is not compared. The pure
  fills `fill_legend_from_plan` / `fill_plan_from_legend` and their
  previews (`legend_fill_preview`, `plan_fill_preview`: per line the
  options, old -> new each) choose nothing themselves; `fill_legend` /
  `fill_plan` apply `{key: target}` (two keys on one row: `ValueError`) as
  one `legend_filled_from_loading_plan` / `loading_plan_filled_from_legend`
  entry. A legend fill changes `render_key`; a plan fill never does.

### Lab book exports

Export… → *Methods and lab book* (`export_dialog.LAB_BOOK`; its entries are
disabled when `ExportDialog(lab_book=False)`, with `NO_LAB_BOOK_TEXT`) runs
`ui/lab_book_export_mixin.py` (`_LabBookExportMixin`): each export refuses
read-only, flushes the gesture, writes, logs every file with `_log_export`
(field `lab_book`, target the project id), then saves. The content is
Qt-free in **`lab_book_exports.py`**:

- **Methods table:** `methods_table()` over `panel_rows.render_rows`, each
  row's own probe record (a duplicate key is left out); primaries keyed by
  (antibody, stripped dilution, stripped incubation), secondaries by
  (antibody, dilution), presets by (slot, id), each in first-row order.
  `write_csv` writes `utf-8-sig`; the DOCX is **`docx_table.py`**
  (`[Content_Types].xml`, `_rels/.rels`, `word/document.xml`, one table,
  inline borders, `gridSpan` for section titles and the methods' Text;
  fixed ZIP dates, so the bytes are reproducible). Formats
  `methods_table_csv`, `methods_table_docx`.
- **Experiment sheet:** `sheet_blocks()` (title, headings, text, the gel
  mock-up, the lane table, page breaks; notes only with `include_notes`,
  latest versions, `CLOCK_NOTE` and `AUTHOR_NOTE`; every time through
  `local_time_text`, local with its UTC offset) drawn by
  **`experiment_sheet.py`** on an A4 portrait `QPdfWriter` with
  `transparency._Page`'s text flow and `gel_mockup.paint_gel`. Format
  `experiment_sheet_pdf`, `include_notes` in the log entry.
- **Lab book files:** `notebook_folder()` picks `<folder>/notebook` if absent
  or empty, else `notebook_<local date>_<HHMM>` (`_2`, … on a clash);
  `write_lab_book_files()` refuses a non-empty folder and opens every file
  exclusively (`"x"`), so nothing is overwritten. `lab_book.json` is the
  stored object (`dumps_strict`, salts included); entry files keep
  `created_utc` as stored. Formats `lab_book_json`, `lab_book_entry_md`,
  `lab_book_antibodies_csv`, `lab_book_gel_csv`.

## NIR multichannel fluorescence

Western blot membranes probed with NIR-conjugated secondaries produce one 16-bit
grayscale TIFF per spectral channel. Unlike ECL, NIR signal is stable and
ratiometric, so there is no multiple-exposure audit requirement; the channels of
one acquisition share a physical crop region and ladder calibration but each
carries its own antibody, protein label, and display settings.

**`BlotChannel`** holds `asset_sha256`, `channel_index`, `wavelength_nm`,
`filter_name`, `channel_label` (the instrument's channel name, e.g. LI-COR
"700"/"800"; not a wavelength), `fluorophore`, `antibody_name`,
`protein_label`, `display`, `included_in_final` (whether the channel appears in
the final figure), and an optional per-channel `crop` (falling back to the blot
crop). `Blot` is extended
with `modality` (defaults to `"ecl"`) and `channels` (empty for ECL).

**Storage:** `parse_typhoon_tag270()` parses Cytiva Typhoon / Amersham TYPHOON
TIFF Tag 270 metadata (wavelength, filter, scan number, pixel size, etc.);
`import_nir_blot_typhoon()` imports one or two channel files and populates
`BlotChannel` entries. LI-COR Odyssey (Image Studio) TIFFs go through the same
import paths — NIR import and single-image "Import blot" — for both float16
Image Studio exports and older uint16 exports. `parse_licor_metadata()`, gated
on the TIFF Make tag, reads the channel (700/800, stored as
`BlotChannel.channel_label`; `wavelength_nm` stays unset), instrument model,
software, serial, date/time and pixel size. `load_tiff_source()` always reads
the full-resolution page, never a pyramid level, and a float source is shown
through a disclosed linear mapping to uint16 (`bridge_float_to_uint16()`); the
stored file and its hash are untouched.

**Image utilities:** `detect_tiff_channel_encoding()` classifies a TIFF as
`multipage`, `rgb_interleaved`, or `single`; `load_multichannel_tiff()` returns
one uint16 array per channel accordingly.

**UI / rendering:** `NirImportDialog` handles one- or two-channel import with
Tag 270 metadata shown on selection. NIR blots render as stacked per-channel
greyscale rows. Ladder bands are drawn on every row where they are visible —
all rows for a band with no channel restriction, otherwise only the rows whose
channel matches (`_band_visible_on_channel`, keyed by `_marker_channel_key`) —
with no first-row special case. There is no
false-colour composite in the final figure (greyscale per channel), though a
composite is available in the Original Image tab for orientation.

## Pyblication plugin (`plugin.py`)

Pyblication (the manuscript figure manager) discovers PysternBlot through the
entry point `[project.entry-points."pyblication.plugins"] pysternblot =
"pysternblot.plugin:describe"`: metadata only, PysternBlot never imports
Pyblication. The contract is Pyblication's `docs/plugin-protocol.md`
(protocol 1).

- **No Qt.** `plugin.py` imports only the standard library, `paths`,
  `models`, `logchain` and `__version__` (not `storage`, which pulls in
  `image_utils` and PySide6), because Pyblication's CLI is headless. A test
  imports it and identifies an export in a subprocess and checks that
  PySide6 never reaches `sys.modules`.
- **`identify(export_path)`**, read-only: SHA-256 of the file → the
  `export_generated` entries (dict `new_value.sha256`) in
  `projects/*/project.json`, read as raw JSON, so a project that fails
  validation still identifies its exports. No match → `None`. Several
  matches → the most recent entry (`timestamp_utc`, then log position, then
  project id); the other project ids go in `provenance["also_logged_in"]`.
- **Members:** `project.json` (role `project`), and
  `assets/<sha>/original.<ext>` (role `raw`, `sha256` = the asset's sha) for
  every asset the project references: `project.assets`, each blot's
  `asset_sha256` and `overlay_asset_sha256`, and each NIR channel's
  `asset_sha256`. A missing original is still listed (Pyblication reports
  it). Rendering reads nothing else from the workspace: marker sets come
  from `project.marker_sets`, `presets/` only feeds the UI, and the
  `preview_crop_*.tif` caches are derived from the originals, so neither is
  a member.
- **Provenance:** project id and name, the export entry (timestamp, format,
  size, field, path, `entry_hash`/`prev_hash`), `verify_log_chain` status,
  PysternBlot version.
- **`open_project(project_id, project_path)`** launches
  `python -m pysternblot --project <id>` as a separate process, with
  `PYSTERNBLOT_WORKSPACE` set to the workspace holding `project_path`. It
  writes nothing.
- Exports are on disk with their log entry before the export dialog reports
  success (every export handler logs, then `_save_project()`, then shows the
  message); `tests/test_pyblication_ui.py` checks this for PNG, PDF and SVG,
  `tests/test_eps_export.py` for EPS.
- **`open_project_send` / `open_project_live`** add `--export-to`, and
  `--preview-to`, `--link` and `--canvas` for the live link. `provenance` is
  accepted and ignored. `describe()["live_link"]` is 1; the plugin protocol
  stays 1.

## Keep this version and the live link

- **Keep** (`_ExportMixin.keep_version`) is the single path for the button,
  the toolbar action and the socket's `keep`. It runs the checks (read-only,
  the `--project` project is current, the target is missing or a previous
  export of this project), `_final_panel()` (every crop cache regenerated),
  the 8-bit warning, the atomic write (`_write_scene_pdf_atomic`, guard
  re-checked before `os.replace`), `_log_export` and a save. It returns a
  `KeepResult`:
  - interactive (the button): dialogs as for an export, and the 8-bit warning
    via `exec()`;
  - from the socket: no dialog but the 8-bit warning, opened with `open()`
    (window-modal, no nested event loop) after raising the window. The reply
    goes out from the box's `finished` signal.

  `send_to_pyblication`, `send_to_pyblication_btn` / `_action`,
  `enable_send_to_pyblication` and `SendRefused` are aliases kept for
  compatibility.
- **`live_link.py`** (no Qt): line framing with the 64 KiB cap
  (`LineBuffer`), request validation, replies and events, the `--canvas`
  option (`parse_canvas_option`, `resolve_canvas` against the journal
  catalog, `canvas_matches`), and `render_key`.
- **`render_key`** is the preview's de-dup key, a SHA-256 over everything
  `build_panel` reads:
  - `project.panel`, `project.assets` and `project.marker_sets`;
  - the contents of each included row's `preview_crop_*.tif`, or the
    original's sha when the cache is missing.

  It does not cover the operation log or the project metadata, so a Keep
  (which logs and saves, and rewrites identical caches) never triggers a
  preview.
- **`ui/live_link.py`** (`LiveLink`, owned by `MainWindow._live_link`):
  - the 500 ms single-shot preview timer, restarted from `_show_figure`;
  - `write_preview`: `build_panel` on the current caches, then the atomic
    writer with a no-op guard. It is not logged;
  - the `QLocalServer` (`UserAccessOption`), one client at a time, and the
    events. Before `listen`, a short connect attempt checks the name.
    `UserAccessOption` makes Qt on Unix rename its socket over the name,
    which would silently replace a live server. If someone answers, the name
    is left alone and the session runs without the socket. Otherwise a stale
    file blocking `listen` is removed (`removeServer`) and `listen` is
    retried once.

  Hooks: `_show_figure` → `schedule()`, `_set_read_only` →
  `read_only_changed()`, `closeEvent` → `close()` (the closing event).
- **Launch** (`main.check_live_options`, pure; `app.apply_launch_options`):
  combination rules, one launch dialog, stderr, then the canvas question
  (`offer_requested_canvas` → `set_canvas`), then `start_live_link`.
- The **preview equals Keep** only if the on-screen refresh keeps the crop
  caches current. `tests/test_live_preview.py` checks it after one edit of
  each kind: crop, rotation, kDa label, protein label, legend text, legend
  row font, outline, canvas, and handle release.
- `tools/live_link_probe.py` (not packaged) plays Pyblication's part for
  hand tests.

## Test data

Real instrument files live in `tests/` (e.g. the Typhoon channel TIFFs). LI-COR
import is covered by synthetic fixtures built in-process with tifffile to match
a real Odyssey CLx export (float16 tiled pyramid, and a legacy uint16 file, with
the LI-COR baseline tags): `tests/test_licor_float_import.py` and
`tests/test_licor_marker_channels.py`. See the [contributing guide](https://pysternblot.readthedocs.io/en/stable/contributing.html) for how to
contribute sanitised instrument output.

## Concurrent use: format version and edit lock

Several PysternBlots (windows, or a standalone install and the copy bundled in
Pyblication) can share one workspace, at different versions.

- **`migrations.py`**, the same design as Pycrograph's:
  - `PROJECT_FORMAT_VERSION` (in `models.py`) is stored as
    `project.format_version`; a project without it is format 0.
  - `Workspace.load_project` calls `check_supported` on the raw JSON before
    building any model, and raises `ProjectFormatTooNewError` for a newer
    format. It then runs `migrate_project_dict` (one step per version).
  - `save_project` refuses to replace an on-disk file of a newer format.
  - Archive import skips newer projects.
  - A step that changes data should log a migration entry. The 0 → 1 step only
    adds the stamp, and 1 → 2 (the optional canvas) changes nothing, so
    neither logs.
  - Every reader (`Workspace.load_project`, archive import, the plugin's
    log-chain check) builds the project through
    `migrations.project_from_dict`: migrations, then `normalize_canvas`,
    then validation. `normalize_canvas` repairs a `panel.canvas` the models
    do not accept. The first dev build's `{preset, width_mm, height_mm}`
    becomes a page plus a fixed panel of that size; the `CanvasRepair` stays
    pending on the project (a private attribute) until the first
    `append_log_entry` or `project_json_text`, which logs one
    `canvas_changed` entry before anything else. Any other shape loads with
    `canvas = None`, and `project_json_text` (save and archive export) writes
    the stored value back unchanged until `MainWindow.set_canvas` replaces
    it, logging old = the stored value. Exports record it as
    `canvas_unrecognized`.
  - `save_project` writes the lowest format that holds the project
    (`required_format_version`: 2 with a canvas, else 1), so an older
    PysternBlot still opens a project without a canvas. In memory the project
    keeps the current version.
- **Unknown fields:**
  - Every persisted model derives from `models._Model` (`extra="allow"`), so
    fields a newer version adds are kept and written back.
  - `logchain.canonical_payload` uses `model_dump`, which includes them, so a
    newer app's entry hashes still verify.
  - Fields PysternBlot itself retired are listed in `_retired_fields` and
    dropped on load.
- **Atomic save:** `storage.atomic_write_text` writes a temp file in the same
  folder (`.project.*.json.tmp`), then flush, `fsync` and `os.replace`. A
  `*/project.json` glob never matches the temp file.
- **`project_lock.py`** (no Qt):
  - `projects/<id>/.lock` is created with `O_CREAT | O_EXCL` and holds host,
    pid, app, version, time, executable and a random token.
  - A lock is stale when it was written on this host by a pid that is no
    longer alive (ctypes on Windows, where `os.kill` would terminate the
    process). A stale lock is taken over with replace-then-verify.
  - `release` and `still_ours` compare tokens.
  - `Workspace` keeps `held_locks` and `read_only_ids`. `save_project` refuses
    read-only ids, and library rename or archive refuse a project another live
    process holds.
- **UI** (`project_io_mixin`):
  - `_begin_editing` takes the lock before a project becomes current and asks
    read-only / open anyway / cancel when another window holds it.
  - `_may_write`, called before every save and gesture commit, blocks writes in
    read-only mode. It also switches the window to read-only when the lock no
    longer carries our token.
  - `log_operation` skips entries in read-only mode.
  - Imports and exports are refused in read-only mode.
  - `closeEvent` releases the locks, with an `atexit` hook as a fallback.
