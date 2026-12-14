# Pystern Blot — Development Roadmap

This roadmap defines the implementation strategy for improving the application in a structured and scalable way. The goal is to:

- Clean up UI and workflow
- Extend the project model
- Build a robust figure composition system
- Implement high-quality export (raster + editable)
- Add advanced annotation features (protein ladder system)
- Extend metadata and provenance documentation
- Support data management and long-term archival

The roadmap is organized from simplest to most complex tasks to minimize instability and rework.

---

## ✅ Phase 4 — Export System *(Completed)*

Both export pipelines are implemented:

- **4.1 Raster Export** — 16-bit TIFF and PNG, fully flattened, preserving dynamic range
- **4.2 Editable Export** — SVG (priority), PDF and EPS (1.5.0; text as outlines, for journals that require EPS); each blot as an independent raster object, text and shapes as editable vector objects (as outlines in the EPS)
- [x] ✅ `CropRectItem` — Inkscape-style handles: `HANDLE_VISUAL=8px`, `HANDLE_HIT=20px`; 4 corners (resize both axes) + 4 edge midpoints (resize one axis); cursor changes per zone

---

## ✅ Phase 5 — Protein Ladder System *(Completed)*

Full ladder annotation workflow is integrated:

- Ladder preset management (name, MW values, edit/delete/reorder)
- Ladder assignment per blot
- Click-to-place overlay marker positioning, stored as image coordinate → MW value mapping
- Final figure display with ticks and labels; user controls marker visibility

---

## ✅ UI Fixes *(Completed)*

Two correctness fixes to the Original Image tab UI:

- **Window resize regression** — main window was not resizable despite resize handles appearing on hover; fixed by setting an explicit `minimumSize(900, 600)` before `resize()` so the layout's computed `minimumSizeHint` cannot lock the window after `show()`
- **Original Image toolbar split into two rows** — single-row toolbar was overflowing (causing the resize regression); navigation and image controls are now on row 1, metadata and annotation fields (Protein, Antibody, Size, Include in final) on row 2

---

## ✅ Phase 1 — UI Cleanup *(Completed)*

- [x] ✅ Home tab redesigned: app name + version, description, copyright, GPLv3 mention, About/License button, scrollable layout
- [x] ✅ About tab added with Legal/Copyright/Repository placeholder buttons
- [x] ✅ Original Image toolbar split into two rows (navigation row + metadata row)
- [x] ✅ Window resize regression fixed
- [x] ✅ Black and White levels fields changed from QLabel to QLineEdit — directly editable; dynamic range adapts to source bit depth (0–255 for 8-bit, 0–65535 for 16-bit); bidirectional sync with sliders

---

## ✅ Phase 2 (partial) — 8-bit Image Support *(Completed)*

- [x] ✅ `is_jpeg(path)` and `get_bit_depth(path)` helpers in `image_utils.py`
- [x] ✅ `load_image_as_uint16(path)` — permissive loader accepting L, P, RGB, RGBA 8-bit modes alongside native 16-bit; values stay in 0–255 range, no upscaling
- [x] ✅ JPEG hard-rejected at all import entry points with scientific explanation message
- [x] ✅ 8-bit import warning dialog (mandatory acknowledgement); ⚠ 8-bit badge in blot panel; `levels_white` set to 255 for 8-bit sources
- [x] ✅ 8-bit flagging in integrity report JSON and HTML (amber highlight); pre-export warning via `_has_8bit_blots()`

---

## Phase 2 — Project Model Extension

**Goals**
- Prepare data model for future features
- Add flexibility to blot handling

### ✅ 2.1 Hidden / Non-displayed Blots *(Completed)*

- [x] ✅ `included_in_final` flag per blot — model field, UI checkbox in Original Image tab Row 2, audit logging, project persistence
- [x] ✅ Blots remain stored in project, fully editable, toggleable; blot selector shows ⊘ prefix for excluded blots

### 2.2 Left-side Annotation Field

- [ ] Add optional text field per blot, positioned left of blot, vertically centered
- [ ] Must be future-compatible with ladder system

### 2.3 Extended Metadata Fields *(new)*

The following fields should be added to the blot data model to enable complete experimental documentation — the digital equivalent of writing on the film:

**Reagent fields:**
- [x] ✅ Antibody name per blot (writable dropdown combobox in Original Image tab, persisted in project file, logged in audit trail, suggestion history, not rendered in figure)
- [ ] Antibody catalogue number and supplier
- [ ] Antibody lot number
- [ ] Primary antibody dilution and diluent (e.g. 1:1000 in 5% BSA/TBST)
- [ ] Secondary antibody identity, dilution, and conjugate (e.g. HRP anti-rabbit 1:5000)
- [ ] Blocking conditions (blocker type, concentration, duration)
- [ ] Primary and secondary incubation conditions (duration, temperature, buffer)

**Detection fields:**
- [ ] Detection modality: ECL / NIR fluorescence / visible fluorescence
  - ECL: greyscale, time-dependent signal; audit log should record all available exposures and selection rationale
  - NIR (e.g. LI-COR Odyssey, Azure 600): multichannel, stable ratiometric signal — multichannel handling is a Phase 6 item
  - Modality field should trigger modality-specific validation warnings (e.g. warn if ECL image has no alternative exposures recorded)

**Experimental context fields:**
- [ ] Cell line / organism / tissue / passage number
- [ ] Treatment and time point
- [ ] Experiment identifier
- [ ] Protocol reference (DOI, ELN URL, or internal protocol code)
- [ ] Free-text protocol notes (deviations, troubleshooting)
- [ ] Gel percentage and running conditions (buffer, voltage/time)
- [ ] Transfer conditions (wet/semi-dry/dry, membrane type PVDF/nitrocellulose)
- [ ] Membrane stripping and re-probing history (previous antibodies, stripping conditions)

**Outcome**

Blots become richer project objects with full experimental provenance. All fields stored in project file, embedded in exported TIFF metadata, and included in the audit report.

---

## Phase 3 — Final Figure Composition Architecture

**Goals**
- Move from simple rendering to structured composition
- Prepare for export system

### 3.1 Structured Scene Model

- [ ] Final figure composed of independent elements:
  - Image objects (blots)
  - Text objects
  - Lines
  - Rectangles / frames

### 3.2 Left-side Layout Zone

- [ ] Define dedicated area per blot for side annotation text and future MW ladder labels
- [ ] Avoid overlap between annotation and ladder
- [ ] Allow spacing and alignment control

**Outcome**

A robust internal representation of the figure enabling clean export and future compositing features.

---

## Phase 6 — Multichannel Fluorescence Support *(Substantially Complete)*

NIR fluorescence platforms (LI-COR Odyssey, Cytiva Typhoon) produce multichannel images. This phase extends Pystern Blot to handle them correctly.

### 6.1 Multichannel Image Loading

- [x] ✅ `detect_tiff_channel_encoding` and `load_multichannel_tiff` implemented in `image_utils.py`
- [x] ✅ `parse_typhoon_tag270` — standalone Tag 270 XML parser for Typhoon wavelength/filter metadata (`storage.py`)
- [x] ✅ `import_nir_blot_typhoon` on `Workspace` — imports 1 or 2 Typhoon TIFFs, populates `BlotChannel` entries with instrument metadata
- [x] ✅ `BlotChannel` model and `Blot` extension (`modality`, `channels`) in `models.py`; backward compatible with existing ECL projects
- [x] ✅ LI-COR Odyssey import — stub exists (`import_nir_blot_odyssey` raises `NotImplementedError`); awaiting `tests/licor_odyssey_sample.tif` (superseded — LI-COR import shipped in 1.2.1 through the regular import paths; stub removed in 1.2.2)

### 6.2 Channel Merge Documentation

*Not applicable.* Final figures use greyscale-only per-channel rendering (Option A decision); no false-colour composite is produced in the final figure. False-colour composite is available in the Original Image tab preview only, for orientation. Audit log entry for false-colour merge is not applicable.

### 6.3 Per-channel Crop, Display, and Annotation

- [x] ✅ `NirImportDialog` — 1 or 2 channel import UI; second channel optional; Tag 270 metadata displayed on file selection
- [x] ✅ Channel selector radio buttons in Original Image tab Row 2
- [x] ✅ Per-channel display settings dispatched via `_active_display()`
- [x] ✅ Per-channel crop via `get_channel_crop` / `set_channel_crop`; falls back to `blot.crop`
- [x] ✅ Per-channel preview cache (`preview_crop_<id>_ch<i>.tif`)
- [x] ✅ NIR blots render as per-channel greyscale rows in `build_panel_scene`; ladder bands respect per-channel wavelength tags
- [x] ✅ `MarkerBand.channels: list[int]` — per-band channel restriction field; backward compatible (default `[]` = show on all channels)
- [x] ✅ `_band_visible_on_channel` in `render.py` — gates band rendering by channel wavelength
- [x] ✅ `_ladder_row_for_blot` — determines which channel row the ladder column renders on based on band wavelength tags (removed in 1.2.2; caller dropped in d36d09a)
- [x] ✅ Bands with `channels == []` render on all NIR channel rows; explicit channel tags render only on the matching wavelength row
- [x] ✅ Show 685 / Show 785 checkboxes in marker set preset table (replaces free-text Channels column)
- [x] ✅ `test_render_ladder.py` — test suite for `_band_visible_on_channel` and `_ladder_row_for_blot` (_ladder_row_for_blot tests removed in 1.2.2)
- [x] ✅ 90° rotation buttons (↺ ↻) in Original Image toolbar Row 1
- [x] ✅ Flip buttons (⇔ ↕) in Original Image toolbar Row 1; display-time transforms, cache stores un-flipped image

**Outcome**

Full support for Cytiva Typhoon alongside existing ECL workflow; LI-COR Odyssey pending instrument file.

---

## Phase 7 — Data Management and Archival *(new)*

Addresses the recovery of existing image libraries and long-term data availability requirements from journals and funders.

### 7.1 Batch Import of Existing Libraries

**Archive export/import:**
- [x] ✅ Export/import library archive (`.pbarchive` format — plain zip): `export_archive` and `import_archive` on `Workspace`; project selection dialog with Select All / Deselect All; SHA256 integrity verification of every asset before any file is written; `imported_from_archive` operation log entry on import; skips projects and assets already present (idempotent); full test coverage (5 tests)

### 7.3 Project Archiving *(Completed)*

- [x] ✅ `ProjectMeta.is_archived: bool = False` — soft-hide flag; backward compatible default; archived projects excluded from `refresh_library()` but remain fully intact on disk
- [x] ✅ `Workspace.set_project_archived(path, archived)` — flips flag and saves; logs operation
- [x] ✅ Archive manager dialog — two-column active/archived view with move buttons; accessible via Manage Archives… button in library panel
- [x] ✅ Right-click context menu Archive action on library rows

For researchers inheriting a dataset or bringing historical data into compliance:

- [ ] Batch import mode: accept a directory of raw instrument images, generate a metadata record for each, pre-populate fields from available instrument metadata, flag incomplete fields for manual completion
- [ ] Legacy annotation parser: extract metadata from instrument-generated filenames (ChemiDoc, ImageQuant conventions), TIFF metadata tags, and sidecar files
- [ ] Interactive annotation GUI: work through an unannotated library image-by-image, with shared-value application across groups (same antibody, same experiment)
- [ ] Provenance flagging: imported images without a Pystern Blot processing history are marked "legacy data" in reports, with a description of what provenance is and is not available

### 7.2 Repository and ELN Integration

- [ ] Repository export package: structured ZIP (raw image + annotated figure + crop-marked original + audit log + report) formatted for Zenodo, Figshare, or institutional repositories
- [ ] BioImage Archive compatibility: map Pystern Blot metadata fields to BioImage Archive submission schema
- [ ] OME-TIFF output: export annotated images as OME-TIFF with metadata mapped to the OME schema (community standard for bioimaging data)
- [ ] ELN connectors: direct upload to Benchling, LabArchives, Labguru; auto-populate experiment record fields from Pystern Blot metadata

**Outcome**

Pystern Blot data is findable, accessible, and reusable in compliance with FAIR data principles and emerging journal/funder data availability requirements.

---

## Phase 8 — Manuscript Integration *(new)*

Auto-generation of text components from audit log and metadata.

### 8.1 Methods Text Generation

- [ ] Generate ready-to-paste Methods paragraph from the audit log, covering: acquisition instrument, bit depth, adjustments applied (with parameters), MW marker source and annotation method, export format
- [ ] Configurable for target journal style

### 8.2 Figure Legend Generation

- [ ] Generate figure legend entry for each blot panel from metadata: antibody identity, target, dilution, detection modality
- [ ] Editable by user before insertion into manuscript

**Outcome**

Reduces transcription errors between the metadata record and the published manuscript; ensures consistency between what was done and what is reported.

---

## Phase 9 — DNA Gel Support *(planned)*

The core image pipeline (16-bit, non-destructive, SHA256 provenance) applies directly to DNA agarose gel electrophoresis. This phase extends Pystern Blot with a dedicated DNA gel mode — surfaced as a quiet capability alongside the primary Western blot workflow, not a rebranding of the tool.

### 9.1 DNA Gel Mode

- [ ] Gel type selector (Western Blot / DNA Gel) — minimal UI, no prominence over WB workflow
- [ ] DNA ladder preset system — bp-based marker sets (100 bp ladder, 1 kb ladder, etc.) replacing kDa presets when in DNA mode
- [ ] Band annotation and overlay in final figure — same tick/label rendering as protein ladder system, adapted for bp values
- [ ] Per-gel metadata fields: gel percentage, buffer (TAE/TBE), voltage and run time, staining method (EtBr, SYBR Safe, GelRed)
- [ ] Integrity report includes DNA gel entries with full provenance (same SHA256 + audit log pipeline)

### 9.2 Instrument Support

- [ ] Any grayscale TIFF output (gel doc systems: Bio-Rad ChemiDoc, Syngene, Azure) — same import path as ECL blots
- [ ] UV transilluminator image support (common single-channel 8-bit or 16-bit TIFF)

**Scope note:** DNA gel mode shares the rendering, crop, export, and provenance engine with WB mode. It is not a separate product — it is a mode switch with gel-type-specific ladder presets and metadata fields. The WB identity of Pystern Blot is unchanged.

---

## Phase 10 — Distribution and Packaging *(planned)*

Packaging and delivery of the standalone binaries, distinct from the application feature work above. Originally targeted for 1.2.0; deferred — 1.2.0 shipped the provenance and security hardening in Phase 11 instead, and this phase remains open for a future release. 1.1.0 and 1.2.0 both ship the signed, notarized, stapled macOS `.zip`.

### 10.1 macOS DMG Distribution

- [ ] Build a `.dmg` containing `PysternBlot.app` plus an `/Applications` symlink, so users install by dragging rather than launching from `Downloads`
- [ ] Sign and notarize the DMG as a container, after the enclosed `.app` is already signed, notarized and stapled — a second full notarization round trip
- [ ] Staple the notarization ticket to the DMG so the download validates offline as a single artifact
- [ ] Add a retry wrapper around `hdiutil` (attach/detach is known to fail intermittently on CI runners with "resource busy")
- [ ] Mount and verify the DMG contents in CI, mirroring the existing archived-bundle verification step
- [ ] Decide between `create-dmg` (less code, third-party dependency — vendor and pin by commit SHA if used) and raw `hdiutil` (more code, no new dependency)
- [ ] Decide whether to keep publishing the `.zip` alongside the `.dmg` or retire it once the DMG is proven

### 10.2 Deferred Packaging Work

- [ ] Windows code signing — poor ROI since the 2024 EV certificate changes; SignPath Foundation offers free certificates to OSS projects
- [ ] Convert `publish.yml` to `uv` for consistency with the other workflows (currently uses plain `pip`; functional, but the only workflow not running against the locked tree)
- [ ] Add `workflow_dispatch` to `pytest.yml` for manual triggering
- [ ] Promote the `spctl` check in `build-macos.yml`'s "Verify archived bundle" step from informational to a hard failure (confirmed printing `accepted` on the runner in the 1.1.0 pre-release build)

**Scope note:** Phase 10 changes how the application is delivered, not what it does. No application code is affected. The DMG work is a UX improvement for non-technical users; `pip install pysternblot` remains the primary installation path for anyone comfortable with a terminal.

---

## ✅ Phase 11 — Provenance and Security Hardening *(Completed — 1.2.0)*

Five stages of work closing the gap between "we log what happened" and "the log itself can be
trusted," plus the resource-exhaustion backlog that untrusted `.pbarchive` input had left open.

### 11.1 Hash-Chained Operation Log

- [x] ✅ `pysternblot/logchain.py` — `prev_hash`/`entry_hash` per entry, `append_log_entry()` as
      the single append path, `verify_log_chain()` reporting `ok` / `not_chained` / `partial` /
      `broken`
- [x] ✅ All five append sites routed through `append_log_entry()`: `log_operation()`,
      `set_project_archived()`, `rename_project()`, NIR channel import, archive import
- [x] ✅ Chain status surfaced in the integrity report next to the operation log

### 11.2 Archive Integrity (`.pbarchive` manifest binding)

- [x] ✅ Manifest records each project's `project.json` SHA-256 (`format_version` 2), hashed
      from the exact bytes written
- [x] ✅ Import hashes `project.json` before parsing and before the `imported_from_archive`
      entry is appended; a mismatch skips that project and is reported
- [x] ✅ Archive member path validation and workspace containment (`_safe_component`,
      `_safe_member_name`, `_resolve_contained`); rejection of a project whose declared id
      disagrees with its validated archive path
- [x] ✅ Decompression limits — per-member and total uncompressed size, member count,
      per-member compression ratio (binary assets only; `manifest.json`/`project.json` exempt),
      manifest size cap
- [x] ✅ `format_version` 1 archives remain importable, without project-level verification

### 11.3 Byte-Exact Source Export

- [x] ✅ "Export Source File" / "Export All Source Files" — `shutil.copyfile`, no image library
      in the path, post-copy SHA-256 re-verification against the stored asset hash
- [x] ✅ Existing "Export Original TIFF" / "Export All Originals" renamed to "Export Annotated
      Context TIFF" / "Export All Annotated Context" for honesty about what they produce

### 11.4 Clipping (Saturation) Detection

- [x] ✅ `compute_saturation_stats()` — full-scale pixel detection on the source array, before
      any display transform
- [x] ✅ 3×3 binary erosion discriminates solid saturated regions from isolated dust/hot pixels
- [x] ✅ Whole-image (recorded at import) and crop-region (recomputed live) results, both shown
      in the integrity report

### 11.5 Resource Limits on Untrusted Input

- [x] ✅ Update checker response size cap
- [x] ✅ Preview-cache filename sanitisation (`_safe_cache_component`) for `blot.id` and channel
      index, with a hash-derived fallback rather than rejecting an otherwise valid project

**Scope note:** This phase changes what the application verifies and reports, not the figure
composition or export pipeline. The operation log is tamper-evident, not tamper-proof — see the
1.2.0 CHANGELOG entry for the precise claim. macOS DMG packaging (Phase 10.1) was originally
also targeted for 1.2.0 and did **not** ship in this release; it remains open.

---

## Implementation Batches

| Batch | Content | Phase(s) |
|-------|---------|----------|
| ~~Batch 4 — Ladder System~~ | ~~Ladder presets, assignment, marker placement, final rendering~~ | ~~5~~ |
| ~~Batch 3 — Rendering & Export~~ | ~~Structured composition, raster export (16-bit), SVG export~~ | ~~4~~ |
| ~~Batch 1 — UI~~ | ~~Home tab redesign, About tab, toolbar split, resize fix~~ | ~~1~~ |
| **Batch 2 — Data Model** | Hidden blots (2.1 ✅), left annotation field, extended metadata fields | 2 |
| **Batch 5 — Composition** | Structured scene model, left-side layout zone | 3 |
| **Batch 6 — Multichannel** | NIR/multichannel image support (per-channel ladder filtering ✅) | 6 |
| **Batch 7 — Archival** | Batch import, repository/ELN integration | 7 |
| **Batch 8 — Manuscript** | Methods and legend auto-generation | 8 |
| **Batch 9 — DNA Gel** | Gel type selector, DNA ladder presets, bp annotation, gel metadata fields | 9 |
| **Batch 10 — Distribution** | macOS DMG packaging, deferred Windows signing, workflow consistency | 10 |
| ~~Batch 11 — Provenance & Security~~ | ~~Hash-chained operation log, archive manifest binding, byte-exact source export, saturation detection, resource limits~~ | ~~11~~ |

---

## Key Design Principles

- Separate data model, rendering, and export
- Treat final figure as a scene of objects, not a flat image
- Keep raster and editable exports conceptually distinct
- Design left-side layout early to avoid conflicts with ladder
- Implement complex systems (multichannel, archival) only after foundations are stable
- All new features must generate appropriate audit log entries
- Backward compatibility with existing project files must be maintained

---

## Final Goal

A workflow where the user can:

1. Prepare and annotate blots with full experimental metadata
2. Assemble the final figure inside the app
3. Export:
   - A 16-bit high-quality raster image
   - An editable SVG/PDF for Illustrator/Affinity Designer
   - A structured audit report and provenance package for journal submission
4. Optionally deposit raw data directly to a repository or ELN

Replacing the traditional Photoshop → Illustrator pipeline with a single integrated tool that also satisfies modern data integrity and reproducibility requirements.
