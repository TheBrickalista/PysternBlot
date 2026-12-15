<p align="center">
  <img src="pysternblot/resources/pb_logo.png" alt="Pystern Blot logo" width="250"/>
</p>

# Pystern Blot

**Assemble publication-ready Western blot figures — with scientific integrity built in.**

[![DOI](https://zenodo.org/badge/1157163053.svg)](https://doi.org/10.5281/zenodo.20185279)
[![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg)](https://www.gnu.org/licenses/gpl-3.0)
[![Python](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org)
[![Platform](https://img.shields.io/badge/platform-macOS%20%7C%20Windows-lightgrey.svg)]()
[![PyPI](https://img.shields.io/pypi/v/pysternblot)](https://pypi.org/project/pysternblot/)
[![Documentation Status](https://readthedocs.org/projects/pysternblot/badge/?version=latest)](https://pysternblot.readthedocs.io/en/latest/)

→ **[Quick Start](QUICKSTART.md)** — get up and running in 5 minutes  
→ **[Documentation](https://pysternblot.readthedocs.io)** — full documentation, installation and user guide  
→ **[Download](https://github.com/TheBrickalista/PysternBlot/releases/latest)** — macOS and Windows apps, no Python needed

---

## What it is

Western blot figures typically go through Photoshop for levels adjustments, then Illustrator for layout and annotation — a multi-step process with no record of what was changed or when. Pystern Blot replaces that pipeline with a single desktop application that handles everything from raw image import to final figure export. Both ECL and NIR fluorescence modalities are supported.

All processing stays in 16-bit throughout, so no dynamic range is lost when you adjust contrast. Every crop, rotation, and levels change is logged with SHA256 checksums of the original files in a hash-chained, tamper-evident operation log, giving you a complete provenance record you can attach to a submission.

---

## Key features

- **True 16-bit pipeline** — images never get silently downsampled to 8-bit at any step
- **8-bit TIFF support** — legacy 8-bit images (grayscale, palette, and RGB modes) are accepted with a mandatory quality warning on import; bit depth is recorded in the integrity report and flagged at export; JPEG is explicitly rejected (lossy compression alters pixel values, not suitable for quantitative figures)
- **ECL and NIR fluorescence western blot support** — Cytiva Typhoon (685 nm / 785 nm) and LI-COR Odyssey (700 / 800 channels), per-channel display settings, levels, invert, flip, rotation
- **Per-channel greyscale rendering in final figure** — each NIR channel appears as an independent row
- **Per-band wavelength routing for NIR ladders** — "685 / 700" and "785 / 800" columns per band in ladder presets
- **Shared crop template with per-channel independent crop for NIR** — resize once and all blots follow; per-channel override available for NIR
- **Inkscape-style crop handles** — grab a corner to resize width and height simultaneously; grab an edge midpoint to resize one dimension only; hit zones are larger than the visual handle so you don't need to be pixel-perfect
- **Levels, gamma, invert, 90° rotation, horizontal/vertical flip** — all non-destructive, per channel for NIR; Black and White values are directly editable as well as slider-adjustable
- **Dynamic levels range** — slider and input fields automatically adapt to the source bit depth (0–255 for 8-bit, 0–65535 for 16-bit)
- **Editable levels fields** — Black and White values can be typed directly (e.g. type 150 and press Enter) as well as adjusted via slider; both controls stay in sync
- **Overlay protein ladder with per-band wavelength assignment** — "685 / 700" and "785 / 800" checkboxes per preset band; ticks and labels appear automatically in the final figure
- **Include / exclude per blot and per NIR channel** — import multiple exposures or channels and choose which appear in the final figure without deleting the others
- **Flexible legend annotation** — per-lane condition labels with grouped headers: assign cells to groups to draw shared underlines and centred group labels (e.g. one "Total" label spanning two lanes), supporting asymmetric layouts with mixed group sizes and standalone lanes
- **Library archive** — export and import `.pbarchive` files for lab handover / long-term storage, with SHA256 integrity verification of every asset and (since `format_version` 2) of each project's own state, plus archive path validation and decompression limits against untrusted input
- **Project archiving** — soft-hide projects from the library without deleting them; restore at any time via the archive manager dialog or the right-click context menu on any project
- **Antibody name field per blot** — persisted in project file and audit log
- **Hash-chained operation log** — every entry is cryptographically bound to the one before it; the integrity report shows whether the chain verifies, is unchained (pre-existing project), partially chained, or broken, so accidental corruption is visible without implying more than tamper-evidence
- **Clipping (saturation) detection** — flags full-scale pixels on import, distinguishing a genuinely saturated band from a harmless dust speck via erosion-based analysis; reported for both the whole image and the current crop region
- **Byte-exact source file export** — export the original imported file untouched, alongside the existing annotated-context export, with post-copy SHA256 verification
- **Integrity report** — one-click export of a JSON or HTML report with SHA256 hashes, operation log with chain-verification status, saturation flags, levels clipping, and crop/rotation metadata for every blot and every NIR channel, and a flag on any JPEG-coded source
- **Export to SVG, PDF, EPS, PNG, and 16-bit TIFF** — SVG and PDF preserve text as editable objects for final tweaks in Illustrator or Affinity Designer; EPS, for journals that require it, has text converted to outlines
- **Blot transparency PDF** — the full, uncropped membrane of every blot and NIR channel in the figure, with molecular-weight markers, lane labels and the region used outlined in red, plus the integrity report it cites (as the Journal of Cell Science "Blot transparency" asks)
- **Original data for journals** — per-journal exports (Journal of Cell Science, PLOS, JCB/JEM/JHI, Nature Portfolio, Cell Metabolism, eLife, JCI, EMBO Press, or another journal): the transparency PDF and report, one PDF and one SVG page per figure row (for EMBO Press, a panel folder with the sources, annotated PDF and lossless TIFF pages at the source's pixel size, and a README), the source files when needed, and a text file saying how to assemble the panels' files for that journal
- **Legend export zone** — draw an independent second region on the original image and export it as a PNG with the panel legend and molecular-weight markers drawn above it, for journals that require raw images annotated in context
- **DNA gel support** *(coming soon)* — the same integrity pipeline extended to agarose gel electrophoresis, with DNA ladder annotation and band tracking

---

## Supported image formats

| Format | Accepted | Notes |
|---|---|---|
| 16-bit grayscale TIFF | ✅ Recommended | Full dynamic range, no warnings |
| 8-bit TIFF (L, P, RGB modes) | ✅ With warning | Mandatory acknowledgement on import; flagged in integrity report and at export; not recommended for quantification |
| JPEG / JPG | ❌ Rejected | Lossy compression alters pixel values; not suitable for quantitative figures |
| PNG (8-bit) | ✅ With warning | Same 8-bit policy as TIFF |

---

## Screenshots

<p align="center">
  <img src="pysternblot/resources/Pysternblot.gif" alt="Pystern Blot workflow demo" width="800"/>
</p>

---

## Requirements

- Python ≥ 3.11
- PySide6 6.11.x (≥ 6.11.2, < 6.12; 6.12 is not yet supported because its binding modules require macOS 26)
- Pydantic ≥ 2.6
- NumPy ≥ 1.24
- Pillow ≥ 13.0.0
- tifffile ≥ 2023.1.23
- certifi ≥ 2026.10.19

> **Note:** requirements only apply to the source/PyPI install methods. Standalone ports bundle everything.

---

## Installation

### Option 1 — PyPI

```bash
pip install pysternblot
python -m pysternblot
```

### Option 2 — From source *(all platforms)*

```bash
git clone https://github.com/TheBrickalista/PysternBlot.git
cd PysternBlot
python -m venv .venv
source .venv/bin/activate        # macOS / Linux
# .venv\Scripts\activate         # Windows
pip install -e .
python -m pysternblot
```

### Option 3 — Standalone app *(macOS and Windows)*

No Python required. Download the latest build for your platform directly from the **[Releases page](https://github.com/TheBrickalista/PysternBlot/releases/latest)**.

- **macOS:** download `PysternBlot-vX.X.X-macOS.zip`, unzip and open `PysternBlot.app`
- **Windows:** download `PysternBlot-vX.X.X-Windows.exe` and run it

macOS app: macOS 15 or later, Apple Silicon only. Intel Macs on macOS 15 or later: install with pip. macOS versions before 15 are not supported, because PySide6 6.11's binding modules require macOS 15.

### System requirements (Linux)

"Export Annotated Context TIFF" renders through Qt's TIFF plugin. In PySide6 6.11.1 that plugin linked against the system `libtiff.so.5`, which current distributions (Ubuntu 24.04+) no longer ship. Pystern Blot requires **PySide6 ≥ 6.11.2**, where the plugin no longer depends on a system `libtiff` at all — no package to install. If the plugin still fails to load for any reason, Pystern Blot names the problem when you use that export; every other export, including the byte-exact source file export, is unaffected. macOS and Windows standalone builds ship their own Qt plugins and are not affected. See [System requirements](https://pysternblot.readthedocs.io/en/stable/installation.html#system-requirements) for details.

---

**Workspace location:**
- macOS: `~/.pysternblot/`
- Windows: `C:\Users\<username>\.pysternblot\`

---

## Project structure

```
pysternblot/
├── models.py               — Pydantic data model (Project, Panel, Blot, BlotChannel, SaturationStats, …)
├── storage.py              — Workspace I/O, asset import, archive export/import (manifest binding, path validation, decompression limits), Typhoon NIR import
├── logchain.py             — Hash-chained operation log: canonical entry hashing and four-state chain verification
├── render.py               — QGraphicsScene builders for final figure and provenance view
├── image_utils.py          — 16-bit and 8-bit image pipeline; bit-depth detection helpers; erosion-based saturation detection; multichannel TIFF loading and encoding detection
├── integrity.py            — SHA256 provenance and integrity report generation; operation-log chain and saturation reporting; 8-bit source flagging
├── transparency.py         — Blot transparency PDF and per-row PDF/SVG pages (uncropped membranes, markers, lane labels)
├── eps_engine.py           — EPS writer: text as outlines, lossless images, refuses what EPS cannot represent
├── journal_source_data.py  — Journal profiles for original-data exports (requirements, sources, final file names)
├── journal_instructions.py — The how_to_assemble.txt and size note of a journal export
└── ui/
    ├── main_window.py          — Main window, tab layout, display controls; levels sliders adapt to bit depth; Black/White fields are editable QLineEdit; saturation badge
    ├── project_io_mixin.py     — Project create/open/import (with saturation assessment), library archive export/import, project archiving (soft-hide and restore)
    ├── marker_set_mixin.py     — Protein ladder preset editor ("685 / 700" and "785 / 800" per band)
    ├── overlay_ladder_mixin.py — Ladder assignment and kDa annotation
    ├── export_mixin.py         — PNG/PDF/SVG/EPS/TIFF/integrity report export; Blot transparency and journal exports; byte-exact source file export; annotated-context export; pre-export 8-bit warning
    ├── nir_import_dialog.py    — NIR blot import dialog (1 or 2 channel files, Cytiva Typhoon or LI-COR Odyssey)
    ├── legend_tab.py           — Legend editor tab
    ├── widgets.py              — Shared UI widgets
    ├── zoomable_graphics_view.py — Zoomable/pannable graphics view
    └── crop_rect_item.py       — Interactive crop rectangle with Inkscape-style corner and edge handles; generous hit zones for precise grab
tests/                      — an extensive pytest suite covering models, rendering, provenance, hash-chained operation log, archive integrity and resource limits, saturation detection, 8-bit pipeline, LI-COR import, crop handle behaviour, EPS export, and the Blot transparency and journal exports
```

> The test suite is run on every pull request and covers models, rendering, provenance, hash-chained operation log verification, archive integrity and resource limits, saturation detection, 8-bit pipeline, LI-COR import, crop handle behaviour, EPS export, and the Blot transparency and journal exports.

---

## Supported instruments

| Instrument | Type | Import |
|---|---|---|
| Any ECL imager (ChemiDoc, ImageQuant, etc.) | Single-channel 16-bit TIFF | Import Blot… |
| Amersham ImageQuant 800 | ECL, fixed 2400 × 3296 px grid; pixel size read from the TIFF (cross-checked against the recorded Image Area), so panels taken at different Image Area settings are shown at the same physical scale | Import Blot… |
| Cytiva Typhoon | NIR fluorescence, dual-channel | Import NIR Blot… |
| LI-COR Odyssey (Image Studio exports) | NIR fluorescence, one TIFF per channel: float16 Image Studio exports and older uint16 exports; channel (700/800), instrument model, software, serial and pixel size read from the TIFF tags | Import NIR Blot… or Import Blot… |
| Any agarose gel imager | DNA gel (grayscale TIFF) | Coming soon |

---

## Using PysternBlot with Pyblication

[Pyblication](https://github.com/TheBrickalista/Pyblication) tracks the figures
of a manuscript. PysternBlot works with it without depending on it:

- **Recognised exports.** PysternBlot registers a Pyblication plugin, so
  Pyblication can tell which project produced a panel file, and keeps that
  project with every version of the panel.
- **Edit.** Pyblication opens the right project with `--project <id>`.
- **Keep this version.** When Pyblication starts PysternBlot with
  `--project <id> --export-to <panel>.pdf`, a **Keep this version** button
  appears in the toolbar and next to **Export…** on the Figure tab. It
  writes the final PDF straight to the panel file Pyblication watches, and
  Pyblication records it as a new panel version. The file is written
  atomically, and it only replaces a previous export of the same project. Each
  Keep is logged like any other PDF export.
- **Live link.** With `--preview-to <file> --link <name>` as well,
  PysternBlot rewrites a live preview after every change, and Pyblication can
  ask for status or a Keep over a local socket (see the
  [live link protocol](docs/live-link-protocol.md)).

Launched without these options, PysternBlot works exactly as before.

---

## Roadmap

Pystern Blot is under active development. Completed phases include the full export system, protein ladder system, NIR fluorescence support (Cytiva Typhoon and LI-COR Odyssey), library archive, project archiving, 8-bit image support, experimental metadata fields, and provenance/security hardening (hash-chained operation log, archive manifest binding, byte-exact source export, saturation detection, resource limits). Upcoming work includes structured figure composition, DNA gel mode, repository/ELN integration, and macOS DMG packaging. See [Roadmap.md](Roadmap.md) for the full plan.

---

## Data Safety & Disclaimer

**Always preserve your original files.** Pystern Blot is a non-destructive pipeline — it never modifies source images — but no software is a substitute for proper data archival. Before working with any blot image, ensure your originals are backed up independently (institutional storage, external drive, cloud backup) and remain accessible outside of Pystern Blot.

> **Disclaimer:** Pystern Blot is provided as-is, without warranty of any kind. The authors accept no responsibility for any loss, degradation, corruption, or destruction of image data or experimental records arising from the use of this software. You are solely responsible for maintaining independent backups of your original files and raw data.

---

## License

Copyright © 2026 Etienne Boulter, Chloé C. Féral — IRCAN Inserm U1081.
Released under the [GNU General Public License v3.0](LICENSE).
