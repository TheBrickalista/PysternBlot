# Figure tab

The **Figure** tab assembles your blot panels into the final figure and is where
all publication and integrity exports are performed. The composed figure is shown
in the preview area below the controls.

## Layout controls

| Control | Function |
|---|---|
| **Figure** | Where this panel appears in the publication, e.g. *Fig. 2B* or *Fig. S3A*; shown in the integrity report. Each change is recorded in the project's log |
| **Outline** | Toggles a border around each panel |
| **Width** | Sets the outline width (1–10; with a canvas, 0.5 pt per step) |
| **Refresh** | Regenerates the figure preview after changes |
| **Canvas…** | Sets the panel's size in the final figure, on a reference page (see [Canvas](#canvas)) |

Panels appear in the order the blots were imported. To reorder them, use the
**Up** / **Down** buttons on the [Original Image tab](original-image.md), which
controls panel order across the figure. Whether a given blot appears in the
figure at all is controlled by its **Include in final figure** checkbox, also on
the Original Image tab.

(physical-scale-imagequant-800)=
### Physical scale (ImageQuant 800)

Amersham ImageQuant 800 images always have the same pixel grid whatever Image
Area was chosen at acquisition, so their pixel size differs (e.g. 68.3 µm at
160 × 220 mm, 45.5 µm at 107 × 147 mm). Pystern Blot reads the pixel size from
each file and draws every panel at the same physical scale: the same membrane
width appears at the same width in the figure. Coarser images are enlarged for
display only (bilinear interpolation); the source pixels are never resampled.
Projects whose images all share one pixel size are unaffected.

A warning appears above the figure when the panel mixes images with and without
a known pixel size (those without one are shown 1:1 and may not match), or when
a membrane overlay's pixel size differs from its blot's. These warnings are also
listed in the integrity reports, with each blot's pixel size and scale factor.

(canvas)=
## Canvas: the panel's size in the final figure

By default the figure's size follows its images: each crop is drawn at its
native size, and the page is whatever the figure needs. **Canvas…** sets the
size the panel will have in the final figure instead, so the exports can be
placed in a manuscript at 100 %. It uses two sizes:

- the **page**: a journal page, such as *Nature Portfolio*, *Nature double
  column* (183 × 170 mm, the journal's width and maximum height), or a
  **Custom** size;
- the **panel**: the space this blot block takes in the final figure. Its
  **Width** can be the full page width, one of the journal's other widths
  (for Nature: 89, 120, 136 or 180 mm), or a value you type (**Custom**). Its
  **Height** either fits the content (the default: it follows from the width)
  or is **Fixed**. A new canvas starts at the journal's narrowest width.

The panel is always drawn at the page's top-left. The page and the guides are
a reference only and are never exported: every export contains the panel
alone. [Pyblication](../concepts/pyblication-plugin.md) decides where the
panel goes in the final figure.

With a journal page its size is fixed and its rules apply, whatever the panel
size. **Custom** lets you type the page size and has no journal rules.
**No canvas** returns to the default.

With a canvas:

- the Figure tab shows the page as a white sheet. The panel is outlined in
  blue at its top-left, the rest of the page is lightly shaded, and dashed
  guides mark the journal's other widths, so you can see what share of the
  final figure the panel takes. **Fit** (or a double-click) shows the whole
  page;
- a line above the figure gives the page, the panel and the lowest effective
  resolution of the images, e.g. *Nature double column 183 × 170 mm · panel
  89 × 47.3 mm (fit) · images at 310 ppi or more*;
- drag the blue handle on the panel's right edge to change its width, or the
  one on its bottom edge (fixed height only) to change its height, in 0.5 mm
  steps. While you drag, only the outline moves (in fit mode the tag reminds
  you that the height updates on release); when you release, the figure is
  laid out again and the change is logged once;
- text and lines are drawn at their true size: a 7 pt label prints at 7 pt,
  image borders and ladder markers are 0.5 pt;
- the blot images are all scaled by the same factor, so the figure fills the
  panel's width (or fits its width and height, when the height is fixed).
  Their pixels are never resampled: the effective resolution is what changes;
- warnings appear above the figure when the images fall below the journal's
  resolution (300 ppi for a custom page), when the panel is taller than the
  page or the journal's maximum height, when it is wider than the page, when
  the labels alone do not fit it, when a text size is outside the journal's
  range, or when a line is thinner than its minimum;
- the PDF, SVG and EPS exports and **Keep this version** produce a page of
  exactly the panel's size; the PNG export renders it at the journal's dpi
  (300 dpi for a custom page). Each export records the page, the panel, the
  effective resolution of every image and the active warnings; the integrity
  reports list them.

**Use the preset's font size for all text** (off by default) sets the style,
kDa label, protein label and legend row sizes to the journal's size (for
example 7 pt for Nature). Each change is logged.

The legend-zone PNG and the annotated context TIFF are not affected by the
canvas: they stay in image pixels.

## Exports

**Export…** opens one dialog for every export of the figure and of its
original images. It is organised by what the export is for: choose a purpose
on the left; on the right, each export has a button, what it is for and what
you get. On the Figure tab the dialog opens on **Journal submission: figure**;
on the [Original Image tab](original-image.md) it opens on **Original
images**. Every purpose is available from both, and the dialog remembers the
last purpose you chose from each tab. Choosing an export closes the dialog,
then asks where to save, as before.

| Purpose | Exports |
|---|---|
| **Journal submission: figure** | PDF, EPS, PNG. The dialog shows the current canvas, or says that without one the size follows the images, with a **Canvas…** button |
| **Original data for journals** | This panel's original data, prepared for the journal you choose (see [below](#original-data-for-journals)); or one piece: Blot transparency, all source files, integrity report |
| **Presentation / slides** | PNG |
| **Editing in a vector app** | PDF, SVG |
| **Audit / review** | Integrity report, detailed report |
| **Original images** | Annotated context TIFF (current blot or all), Zone + Legend, source file (current blot or all); see the [Original Image tab](original-image.md) |
| **Methods and lab book** | Methods table (CSV and Word), experiment sheet (PDF), lab book files; see [Lab book exports](lab-book.md#lab-book-exports). Disabled, with the reason, when the project has no lab book |

Which formats a journal accepts varies: check the journal's author
guidelines.

### Figure exports

| Export | Output |
|---|---|
| **PNG** | Raster image, e.g. for slides, posters or preprints |
| **PDF** | Vector output with text kept as text, and the figure's images as displayed (8-bit), without compression loss |
| **SVG** | Vector output with editable text, for a vector app (e.g. Inkscape, Illustrator) |
| **EPS** | For journals that require EPS. Same page and images as the PDF; text is converted to outlines, so no fonts are needed. To edit text, use the PDF or SVG export |

### Integrity exports

| Export | Output |
|---|---|
| **Integrity report** | A provenance record covering SHA-256 hashes, crop coordinates, display levels (per channel for NIR blots), the operation log, and bit-depth and lossy-source flags |
| **Detailed report** | An extended report with full per-operation detail |
| **Blot transparency** | A PDF of the full, uncropped membranes, with the integrity report it cites (see below) |

### Blot transparency PDF

**Export Blot Transparency…** (in **Export…**, under **Original data for
journals**, **Or export one piece:**) prepares the full, uncropped blots that the
Journal of Cell Science asks for under "Blot transparency", and that Nature
and PLOS ask for as raw images. Choose the figure reference (for example
*Fig. 2B*; it is the same value as the **Figure** field, and a change is
recorded in the project's log), a folder, and whether to also export the
byte-exact source files. The export writes:

- `<project>_blot_transparency_report.json` and `.html`: the integrity
  report;
- `<project>_blot_transparency.pdf`: a cover page, then one page per blot row
  of the figure (each included ECL blot, each included NIR channel).

Each page shows the membrane as it appears in the figure, with its
molecular-weight markers and the region used in the figure outlined in red.
When the levels are not the defaults, or the blot is rotated or flipped, a
second view shows the full source as acquired: original orientation, linear
levels. The region used in the figure is outlined there too, tilted or
mirrored as needed. Below the views, the page lists the source file and its
SHA-256, the crop, rotation, flips, levels, crop-region saturation and
levels clipping, taken from the report. The cover page cites the report's
SHA-256 and lists any blot or channel that is not in the figure. Images are
embedded at full resolution without compression loss.

Blots and channels excluded from the final figure get no page. Files that
already exist in the folder are replaced only after you confirm.

(documentation-appendix)=
#### Documentation appendix

When [lab-book attachments](lab-book.md#lab-book-attachments) are linked to
the figure's rows (to a row's blot or NIR channel, or to the gel that row is
linked to), the export dialog offers **Include documentation appendix**,
off by default. When ticked, the PDF ends with one page per such attachment,
headed "Documentation appendix" and marked "Not part of the figure's data":
its name, kind, type, SHA-256 and the figure rows it is linked to, then the
image, decoded from the stored file with no further compression. A PDF
attachment is named and identified by its SHA-256, not reproduced; one whose
file is missing from the workspace is listed with "file missing from
workspace". The cover page says which pages hold the appendix. The journal
exports offer the same box, also off by default; the appendix then goes in
the combined Blot transparency PDF only, never in the per-row pages.

(lane-labels-on-the-pages)=
#### Lane labels on the pages

When at least one figure row is linked to a loading plan in the
[Lab book](lab-book.md), this dialog and **Original data for journals**
offer **Lane labels on the pages**, for this export only:

- **Figure legend (figure lanes only)**, the default: the pages are as
  without a lab book;
- **Figure legend + other gel lanes marked X**: a line under the membrane
  names the gel lanes that are not in the figure, e.g. "Gel 1, lanes 1 and
  6–10: X (not in the figure)";
- **Loading plan, figure lanes only**: the figure's lanes as the plan
  names them, e.g. "Loading plan, Gel 1, lanes 2–5 (in the figure): 2 siCtrl,
  20 µg · 3 siKD, 20 µg · …";
- **Loading plan, all gel lanes**: every lane of the gel, the figure's lanes
  in [ ].

The line is text under the membrane, after the crop; the drawn legend and
the membrane are unchanged, and rows without a link print as before. The
cover page lists the plans used and the rows each applies to. With
**PLOS**, which asks for lanes not in the figure to be marked with an X,
the dialog points to the second option. The choice is recorded with every
file of the export (`lane_labels` in the log).

### Original data for journals

Journals ask for the original, uncropped blots behind a figure in different
ways: one file for the whole manuscript, one file per figure or one zipped
folder per figure, under a set name, with set labels and size limits.
**Export…** → **Original data for journals** prepares this panel's files for
the journal you choose. **PysternBlot exports one panel at a time: you
assemble the files of all panels into what the journal asks for.**

Choose the journal under **Journal:**. The dialog shows what it asks for,
the delivery, the final file name, the labels it requires, its size limit
and when to send the files, with links to the journal's pages and the date
they were checked. Journals change their guidelines: check the current
author guidelines before you submit. **Other journal** gives the same files
with generic instructions.

| Journal | Delivery | Final file name | Size limit |
|---|---|---|---|
| Journal of Cell Science | One file for all figures of the manuscript | Blot transparency (title of the supplementary figure) | 50 MB for all supplementary data |
| PLOS | One file for all figures of the manuscript | S1_raw_images | 20 MB for one file covering all figures |
| JCB, JEM and JHI | One file per figure | SourceDataF*n* (main figure) or SourceDataFS*n* (supplementary figure) | None stated |
| Nature Portfolio | One file per figure | None set by the journal | None stated |
| Cell Metabolism | One file for all figures of the manuscript | Data S1 - Source Data | None stated |
| eLife | One zipped folder per figure, with the source files | Figure *n*–Source Data 1 (or Figure *n*–Figure Supplement *m*–Source Data 1) | 100 MB for each source data file |
| JCI | One file for all figures of the manuscript | None set by the journal | None stated |
| EMBO Press (The EMBO Journal, EMBO Reports, EMBO Molecular Medicine, Molecular Systems Biology) | One zipped folder per figure, one subfolder per panel, with the source files | Figure *n* (or Figure EV*n*), the figure folder and its zip | 300 MB for all source data files (total) |

**Export for {journal}…** asks for the figure reference (e.g. *Fig. 2B*), a
folder and whether to also export the source files (always, for eLife and
EMBO Press, which require them). When the final name contains the figure number, it is
read from the figure reference; if it cannot be read, type the final name.
The export writes, with names from the figure reference:

- `Fig2B_blot_transparency.pdf` and `Fig2B_blot_transparency_report.json`
  and `.html`: the Blot transparency PDF and its integrity report, as above;
- one PDF and one SVG page per figure row, e.g.
  `Fig2B_row1_GAPDH_uncropped.pdf` and `.svg`: the same page as in the
  combined PDF, plus a line citing the report, ready to combine with the
  pages of other panels;
- the source files, when the journal requires them or you ask;
- `Fig2B_<journal>_how_to_assemble.txt`: what the journal asks for, how to
  combine these files with those of the other panels (for the whole
  manuscript, or for this figure only), the final name, the labels the
  journal requires and which of them are already on the pages, the size
  limit, and every file written with its SHA-256.

For **EMBO Press**, which wants one zipped folder per figure with one
subfolder per panel, the panel's files go into their own folder instead,
inside the figure folder: for *Fig. 2B*, `Figure 2/2B/` (*Fig. EV2B*:
`Figure EV2/EV2B/`; *Fig. 1E-F*: `Figure 1/1E-F/`). Both names are read from
the figure reference, or typed when they cannot be read. The panel folder
holds, for each figure row, named by assay and protein as EMBO's examples
are (e.g. `western GAPDH`, else the antibody, else `western row 2`):

- the source file as imported, byte for byte, renamed only
  (`western GAPDH.tif`; a source that is not TIFF keeps its format, and the
  README and instructions say so);
- the annotated page as PDF and as TIFF (`western GAPDH annotated.pdf`,
  `.tif`): the TIFF is LZW-compressed (lossless) and shows the membrane at
  the source's own pixel size, one TIFF pixel per image pixel, with text and
  margins scaled to match; it prints at A4 size;

and a `README.txt` for the journal: the figure reference and, for each file,
the assay, protein, antibody, original file name, SHA-256, the crop, the
capture line and, with a lane-labels option other than the default, the
row's loading-order line. The combined PDF, the report and the how-to-assemble file stay
next to the figure folder, outside the zip. Put the other panels' folders
into the figure folder, then zip it (`Figure 2.zip`).

The message at the end compares this panel's file with the journal's size
limit, when it states one (in MB of 1,000,000 bytes); it never stops the
export. Every file is recorded in the project's log with its SHA-256 and
listed in later integrity reports. The journal you chose last is remembered.

See [Provenance and integrity](../concepts/provenance.md) for what these reports
contain and why, and the [About tab](about.md) for version and citation
information to accompany a submission.

Both reports include an **Exported files** table. Each figure, legend-zone PNG,
annotated context TIFF and source file you exported is listed with the SHA-256
recorded when it was written, re-checked against the file at that path:
**ok** (unchanged), **changed** (the file was edited after export), **missing**
(moved, renamed, or the report was made on another computer; verify by hash),
**superseded** (a later export overwrote the same path) or **not recorded**
(exported by an earlier version, before hashes were kept). A file re-encoded
downstream, for example by a journal's submission system, will not match its
recorded hash.

```{note}
If any blot in the project was imported from an 8-bit source, a warning is shown
before export, reminding you to disclose the bit depth in any journal submission.
```

## Opened from Pyblication

When [Pyblication](../concepts/pyblication-plugin.md) opens a project for a
panel, a **Keep this version** button appears next to **Export…** and in
the toolbar. It writes the final PDF to the panel file Pyblication watches,
records it as an export, and saves the project. "Kept HH:MM:SS · name ·
sha…" stays in the status bar until the next Keep.

With the live link, Pyblication also shows a live preview of the panel,
updated about half a second after each change. The status bar shows the
preview's state. If Pyblication asks for a canvas that differs from the
project's, PysternBlot asks once whether to use it. Your answer is recorded
like any canvas change.
