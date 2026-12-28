# Changelog

All notable changes to PysternBlot are documented here.
Format follows [Keep a Changelog](https://keepachangelog.com/en/1.0.0/).
This project adheres to [Semantic Versioning](https://semver.org/).

---

## [Unreleased]

### Added
- **Lab book tab** (after Legend), first part. **Blots & channels**: for each
  ECL blot and NIR channel, the primary and secondary antibodies, dilutions,
  incubation, amount loaded, blocking, transfer and imaging presets and an
  imaging note, with the image file's own acquisition metadata shown
  read-only. **Antibodies & methods**: the project's own copies of antibodies
  (supplier, catalogue number, lot, RRID checked as you type, …) and method
  presets, copied one at a time from your library, with a badge when the
  library entry has changed since and a previewed **Update from library…**;
  a record in use cannot be removed. Choosing a primary antibody offers to set
  the blot's antibody name when it has none. Every change is recorded in the
  project's log and saved; in read-only mode nothing can be changed, and an
  edit that could not be saved keeps its text, outlined in amber. Two records
  for the same blot or channel (from an edited `project.json`) are listed in
  the integrity report and shown as a conflict: the row cannot be edited
  until you remove one of them; nothing is resolved automatically.
- **Lab book → Gels**: one loading plan per gel, starting with the legend's
  row labels as its categories. Lanes (1–50) with sample and one value per
  category (both picked from the Legend tab's menu list), volume, protein, ladder and marker set, and a note; a
  drawing of the gel with each linked blot's lanes as a bracket you can drag;
  fill down over a selected run. Categories can be reordered or renamed
  (values kept); removing one, or lanes holding something, asks first. A gel
  cannot be removed while a blot, a channel or a note points to it.
- **Lab book → Blots & channels**: each blot or NIR channel can be linked to
  a gel and the lanes its crop shows (by default matching the legend's lane
  count, with a warning when they differ). A channel inherits its blot's link
  unless it has its own: Set for this channel copies the blot's link to edit
  on its own, Use the blot's link goes back to it. When linked, Amount loaded shows the plan's amounts
  instead of the typed text, which is kept. A ladder lane whose marker set
  differs from a linked blot's ladder is reported, never changed.
- **Legend tab: reorder rows.** Drag a row by its handle (**≡**), with a
  drop line, or use **▲** / **▼** (Alt+Up / Alt+Down), within its zone
  (upper among upper, lower among lower). Each move is one
  `legend_rows_reordered` log entry, then a save; a failed save puts the
  rows back. Rows keep their cells, groups, fonts and labels. An amber note
  says when the row the figure's lanes follow changes, or when a group no
  longer labels the cells it did. Rows chosen for a Lab book gel link follow
  their rows. Disabled in read-only mode.
- **Lab book: plan and legend**: under a gel link, a comparison of the plan
  with the legend (matches, differs in which lanes, or another lane count),
  with **Show differences**. **Fill legend from loading plan…** and **Fill
  loading plan from legend…** copy one way or the other, for the linked
  lanes only, after a preview with a checkbox and a **Write to** / **Read
  from** row per category (by default the row of the same name, else the
  row that sets the lanes when it has no left label, else a new row above
  the blots, which leaves the figure's lanes unchanged); left labels are
  never changed. A row picked other than the default is kept with the gel
  link, and the comparison follows it. The comparison and the previews name
  the row each category uses ("Sample: upper row 2 (unlabelled)", "(stored
  choice)"). An empty legend reads "Legend empty in lanes 3–8 (Sample): fill
  it from the loading plan?". OK is disabled while nothing is ticked. Fills
  are logged and never automatic. The Legend tab says when it differs from a linked
  plan (or is not filled from it), with a **Lab book ▸** button. The
  integrity report gives each gel link's comparison. Blots & channels
  numbers blots of one kind (ECL, or NIR) that share a name ("Blot 1 · Protein", "Blot 2
  · Protein · ch0").
- **Lab book: loading order on original-data pages.** When at least one
  figure row is linked to a loading plan, the **Blot transparency** and
  **Original data for journals** dialogs offer **Lane labels on the pages**:
  **Figure legend (figure lanes only)** (the default, chosen afresh for each
  export: pages as before), **Figure legend + other gel lanes marked X**,
  **Loading plan, figure lanes only** and **Loading plan, all gel lanes**
  (figure lanes in [ ]). The last three add one text line under each linked
  row's membrane ("Gel 1, lanes 1 and 6–10: X (not in the figure)"), a
  **Loading plans** list on the transparency cover, a line per row in the
  EMBO README and a mention in the journal's instructions; the drawn legend
  is unchanged and unlinked rows print as before. A NIR channel without its
  own link uses its blot's. Lanes are named by sample, else by their
  category values, with µg and µL; lane notes and lab-book notes never reach
  the pages. A hint under a lane's **Note** says that it is included in the
  integrity report and the log, and points to the Notes page for private
  remarks. With the PLOS profile, a hint points to the X option. The
  choice is recorded with every file of the export (`lane_labels`). Row
  labels in the Lab book's legend comparison are now quoted “siRNA”.
- **Lab book exports** (**Export…** → **Methods and lab book**, from either
  tab; disabled, with the reason, without a lab book): **Export Methods
  Table…** writes a CSV (UTF-8 with BOM, for Excel) and a Word document with
  the same table: one row per primary antibody, dilution and incubation of
  the figure's blots, in figure-row order, then the secondaries and the
  blocking, transfer and imaging presets. **Export Experiment Sheet…** writes
  an A4 PDF: per gel the plan as drawn in the Gels page, the lane table and
  the blots and channels from it with their Methods data; notes only with
  **Include notes** (off by default), with author (not verified) and local
  times with their UTC offset. **Export Lab Book Files…** writes a
  `notebook` folder: `lab_book.json`, one Markdown file per note version,
  `antibodies.csv` and one CSV per gel; an existing export is never mixed
  or overwritten (a new `notebook_<date>_<time>` folder is proposed). Every
  file is recorded in the log with its SHA-256, then the project is saved;
  refused read-only.
- **Lab book → Attachments**: gel and membrane photos, Ponceau stains and
  protocols (JPEG, PNG, TIFF including JPEG-compressed TIFF, and PDF), each
  with a kind (photo, Ponceau, protocol, other) and links to blots, NIR
  channels or gels. Files are stored byte for byte under their SHA-256, like
  image sources, and travel in `.pbarchive` files, where their hash is
  checked on import. They are never a blot source: JPEG photos can be kept
  here and nowhere else. Images open in a read-only viewer (zoom only); PDFs
  in the system viewer, from a temporary copy deleted at quit. HEIC is
  refused ("HEIC is not supported; export the photo as JPEG or PNG."), files
  above 50 MB get a warning and files above 512 MiB are refused. A photo's
  EXIF GPS position is kept, and the Add dialog says so. Adding, editing and
  unlinking are logged (the reference's values, never the file); an unlinked
  file stays in the workspace. Refused read-only.
- **Documentation appendix** in the Blot transparency PDF (off by default,
  also in the journal exports, only when ticked): one page per lab-book
  attachment linked to the figure's rows, marked "Not part of the figure's
  data", images decoded from the stored file with no further compression.
  The experiment sheet lists the attachments, and **Export Lab Book Files…**
  adds them byte for byte under `attachments/`.
- **Pyblication plugin**: lab-book attachments are listed as sidecars
  (`attachments/<sha256>/original.<ext>`).
- **Lab book → Notes**: dated notes linked to a blot, NIR channel or gel.
  Notes are append-only: **Correct…** adds a new version ("v2, corrects v1"),
  **Withdraw…** adds one with no text, and **History** shows every version.
  The experiment date starts empty (a **Today** button fills it). Each version
  stores the author set in Preferences, plain text and not verified. A line
  under the list checks the notes against the log ("Notes verified: 7
  versions, chain ok"). Text is shown as typed, never rendered, and never
  appears in the log or the integrity report. A note, correction or
  withdrawal that could not be saved (another window took over the project)
  is not shown as recorded; its text stays in the composer.
- **Preferences → Note author**: name or initials stored with each note you
  write, for your user account on this computer only.
- **Preferences → Lab book library**: antibodies and method presets for every
  project (`presets/lab_library.json`). Projects copy the entries they use, so
  editing the library never changes a project. Unsaved changes are never
  dropped silently: switching entry, leaving Preferences or quitting asks
  first.
- **Lab book data model** (no user interface yet). A project can now hold a
  lab book: antibodies and method presets, what each blot or NIR channel was
  probed and imaged with, one loading plan per gel, and dated notes. Notes are
  append-only: a correction or withdrawal is a new version linked to the
  previous one by its hash, and each version may name its author (plain
  text, not verified). Every change is recorded in the project's log; a note
  is logged by its hash, never its text. The lab book is stored in
  `project.json` and travels in `.pbarchive` files. A project without a lab
  book is saved exactly as before, and 1.4.0 and 1.5.0 keep a lab book they
  do not know when they open, save or archive a project.

### Changed
- **Integrity report schema v5.** The report (JSON and HTML, normal and
  detailed) gains a `lab_book` section: the Methods records and loading plans
  in clear, and each note version's date, author, links and SHA-256 with a
  check of every version against its log entry. Note text and the random salt
  that protects short notes from being guessed from their hash are never in a
  report. Dates come from the computer's clock: tamper-evident, not
  tamper-proof. Without a lab book the section is `{"present": false}` and
  the HTML report is unchanged apart from the schema name, which also appears
  on the Blot transparency cover page.
  Per figure row, `lab_book.figure_rows` gives the gel link in effect
  (`inherited` when a NIR channel uses its blot's), and each gel link's
  `compared_rows` gives the legend row each category is compared with.
- **Project format 3**, written only when the lab book has attachments; a
  project without them is saved exactly as before. PysternBlot 1.5 and
  earlier refuse to open or import a format 3 project (they ask for an
  update). The integrity report's `lab_book.attachments` lists each
  attachment (`sha256`, `name`, `media_type`, `kind`, `links`,
  `present_in_workspace`; `null` when no workspace was checked).
- The JPEG refusal at blot import now reads "JPEG is not accepted as a blot
  source; add it to the Lab book as an attachment." A JPEG-coded attachment
  is refused as a blot, NIR channel or overlay source even if the same file
  is also registered as one in an edited `project.json`.
- Renumbering duplicate NIR channel numbers (offered when such a project is
  opened) now also moves the channels' lab-book records to the new numbers,
  recorded as one more log entry. A record on a shared number follows the
  first of those channels, the one earlier versions show; a record whose
  channel no longer exists never becomes attached to another channel.

---

## [1.5.0] — 2026-12-16

### Added
- **Original data for journals.** In **Export…**, the purpose **Original
  data for journals** prepares the current panel's original data for the
  journal you choose, from eight journal profiles: Journal of Cell Science,
  PLOS, JCB/JEM/JHI, Nature Portfolio, Cell Metabolism, eLife, JCI and EMBO
  Press (The EMBO Journal, EMBO Reports, EMBO Molecular Medicine, Molecular
  Systems Biology), or Other journal. For each it shows what the journal
  asks for: the delivery, the final file name, the labels it requires, its
  size limit and when to send the files, with links to the journal's pages
  and the date they were checked. **Export for {journal}…** writes the Blot
  transparency PDF and its integrity report, one PDF and one SVG page per
  figure row (named from the figure reference, e.g.
  `Fig2B_row1_GAPDH_uncropped.pdf`), the source files when the journal
  requires them (eLife, EMBO Press) or when you ask, and
  `<figure>_<journal>_how_to_assemble.txt`, which says how to combine these
  files with those of the other panels, which final name to use, and lists
  every file written with its SHA-256. For journals whose final name
  contains the figure number (JCB/JEM/JHI, eLife, EMBO Press), the name is
  read from the figure reference, or typed when it cannot be read. For EMBO
  Press, which wants one zipped folder per figure with one subfolder per
  panel, the panel's files go into `Figure 2/2B/` (from "Fig. 2B"; "Fig.
  EV2B" and "Fig. 1E-F" are read too): per figure row, the source file
  renamed by assay and protein (`western GAPDH.tif`, bytes unchanged), the
  annotated page as PDF and, instead of SVG, as lossless (LZW) TIFF showing
  the membrane at the source's own pixel size, and a `README.txt` for the
  journal; the how-to-assemble file and the combined PDF stay outside, as
  your records.
  The message at the end compares this panel's file size with the journal's
  limit, when it states one; it never blocks the export. PysternBlot exports
  one panel at a time: you assemble the files of all panels. The journal
  last chosen is remembered.
- **Blot transparency PDF.** **Export Blot Transparency…** (in **Export…**,
  under Original data for journals) writes, in one step, a PDF of the full,
  uncropped membranes for the Journal of Cell Science "Blot transparency"
  supplementary figure, which JCS strongly recommends (also usable for
  Nature's and PLOS's raw-image requirements), and the integrity report it
  cites (JSON and HTML). The PDF has a cover
  page (figure reference, project, version, date, the report's SHA-256, the
  list of pages, and any blot or channel not in the figure) and one page per
  blot row of the figure: the full membrane as shown in the figure, with its
  molecular-weight markers, the panel's legend as lane labels, and the
  region used in the figure outlined in red; and, when the levels are not
  the defaults or the blot is rotated or flipped, a second "as acquired"
  view of the full source in its original orientation with linear levels.
  Lane labels print at 7 pt, smaller when the lanes are narrow, never below
  4 pt (a note then says they are crowded); without a legend a note says so.
  On a rotated blot, the parts of the frame outside the source image are
  shown in light grey on these pages (not in the figure). Each page lists
  the source file and its SHA-256, a "Captured with" line (instrument,
  imaging mode, exposure) when the file carries acquisition metadata, the
  crop, rotation, flips, levels, crop-region saturation and levels
  clipping, taken from the report. All text uses the panel's font (Arial by
  default); images are embedded without compression loss. The dialog can
  also export the byte-exact source files. Every file written is recorded in
  the project's log with its SHA-256.
- **Export EPS.** In **Export…**, under Journal submission: figure, EPS
  writes the final figure as Encapsulated PostScript for journals that ask
  for or accept EPS (for example JCB or PLOS). The page is the same as the
  PDF's (the exact panel on a canvas), images are embedded without compression
  loss at their own pixel size, with the same 8-bit pixels as the PDF, and
  text is converted to outlines: no fonts are embedded or needed. To edit
  text later, use the PDF or SVG export. A figure that uses something EPS
  cannot represent (such as transparency) is refused with a message rather
  than exported differently. The export is recorded in the project's log
  with its SHA-256 and listed in the integrity reports.
- **Figure reference.** A project's panel can now record where it appears
  in the publication (e.g. "Fig. 2B"), in the new **Figure** field of the
  Figure tab or in the transparency and journal export dialogs. Each change
  is recorded in the project's log; the integrity report includes it, and
  the transparency and journal exports name their files and pages from it.
  Projects without one open as before.
- **Integrity report: one record per NIR channel, and more per blot.** The
  report used to describe an NIR blot through its first channel only. Each
  NIR blot now lists every channel: its own source file and SHA-256,
  wavelength, filter, fluorophore, antibody and protein label, the crop it
  actually uses (its own, or the blot's when it has none, marked as a
  fallback), its levels, gamma, invert, rotation and flips, and crop-region
  saturation computed on that channel's own image and crop; the HTML report
  shows one row per channel under its blot. Each blot record also gives its
  horizontal and vertical flip, its modality (ECL or NIR fluorescence), its
  display name and its antibody; in the HTML report a flip is shown next to
  the rotation when one is set.
- **Integrity report: JPEG-coded sources are flagged.** A project created
  before JPEG was refused (1.0.0–1.0.2), or imported from a `.pbarchive`, can
  hold a JPEG file or a TIFF with JPEG-compressed pixels. The report now names
  any such source (blot, NIR channel or membrane overlay) and warns that its
  intensities carry compression losses and that it is unsuitable for
  quantification; the HTML report shows the warning in red under that blot or
  channel.
- **Levels clipping in the integrity report and next to the levels
  controls.** For each ECL blot and NIR channel, the report gives how much of
  the displayed crop is pure white and pure black after levels, gamma and
  invert, how much of it forms solid regions, and how many of those pixels
  were already at full scale or at zero in the source. The HTML report shows
  this in the Levels cell, amber when solid clipping is present. The same
  figures appear live beside the white-point control, e.g. "Clipped: 3.1 %
  white (solid), 0.0 % black", amber when solid clipping is present, with
  the details in its tooltip. The readout is display-only: it changes
  nothing in the project and adds nothing to the log.

### Changed
- **One Export… dialog, organised by purpose.** The export buttons on the
  Figure and Original Image tabs are replaced by one **Export…** button on
  each tab. Both open the same dialog, which lists what an export is for:
  Journal submission: figure; Original data for journals; Presentation /
  slides; Editing in a vector app; Audit / review; and Original images. For
  each purpose it shows the exports, each with what it is for and what you
  get. From the Figure tab the dialog opens on Journal submission: figure,
  which shows the canvas and has a **Canvas…** button. From the Original
  Image tab it opens on Original images, which names the current blot and is
  unavailable when the project has no blot. The dialog remembers the last
  purpose chosen from each tab. Choosing an export closes the dialog and runs
  the same export as before, with the same file dialogs, checks, records and
  messages. The legend export zone, MW markers and side controls, Canvas…,
  Refresh and Outline stay in their tabs. Library exports are unchanged.
- **Integrity report schema v4.** The reports are now
  `pysternblot.integrity_report.v4` and
  `pysternblot.detailed_integrity_report.v4`. Every v3 field is kept with the
  same meaning; v4 only adds fields (see Compatibility).
- **"No saturation" says what was measured.** Where the integrity report
  said "None." for a source or crop region without saturated pixels, it now
  says e.g. "none (max 11,429 of 65,535)": the highest value found and the
  full scale. Every other saturation message is unchanged.

### Fixed
- **Crop-region saturation follows rotation and flips.** The integrity
  report computed crop-region saturation on the unrotated, unflipped source
  rectangle at the crop's position, so for a rotated or flipped blot or NIR
  channel it described pixels that are not in the figure. It now reads the
  source pixels the figure actually shows, and leaves out the corners of a
  rotated crop that fall outside the image. Integrity reports generated with
  1.2.0 to 1.4.0 for rotated or flipped blots or NIR channels described a
  different region from the one shown; regenerate them to get the correct values.
- **Integrity reports exported from the Figure tab are recorded with their
  SHA-256.** **Export Integrity Report** and **Export Detailed Report** now
  record each JSON and HTML file they write in the project's log with its
  SHA-256, as every other export does, then save the project. The next
  integrity report lists these files and shows whether each is still as
  written or has been changed since. Reports exported by earlier versions
  were recorded without a hash; they still do not appear among the exports.
- **Readable in dark mode.** With the system in dark mode (macOS, Windows,
  or automatic light/dark switching), parts of the interface showed white
  text on white (Preferences, the Display panel of Original Image, the
  Overlay ladder bar) or dark text on a dark window (Home). PysternBlot now
  always uses its light appearance, title bar included, whatever the system
  setting.
- **JPEG hidden inside a TIFF is now refused at import.** A TIFF whose
  pixels are JPEG-compressed (Compression 6, 7 or 34892) carries the same
  losses as a JPEG file but used to pass the import check. Importing a blot,
  a NIR channel file or a membrane now refuses it, and the message names what
  was found and asks for an uncompressed (or LZW/Deflate) TIFF re-exported
  from the scanner software. Reduced-resolution pyramid levels that
  PysternBlot never reads (as in LI-COR Image Studio exports) do not trigger
  the refusal.
- **Clearer message when a stored image cannot be loaded.** The provenance
  view no longer suggests importing a PNG/JPG (JPEG is not accepted); it says
  the stored source image may be missing or unreadable and points to the
  integrity report.
- **The `.pbarchive` documentation** no longer says an archive contains the
  integrity report: it holds a manifest, the projects and the source images.

### Security
- **The HTML integrity report escapes every value and forbids scripts.**
  Labels, names, ids, operation-log entries and acquisition metadata can come
  from an imported `.pbarchive` or from the tags of a source file, and some
  were written into the HTML report as markup: a crafted archive or file could
  make the report run script when opened in a browser. Every value is now
  shown as text, and the report carries a Content-Security-Policy that blocks
  all scripts and external loads. The report also no longer fails on
  malformed acquisition metadata from an imported archive: an unexpected
  value is shown as text.

### Compatibility
- **Requirements unchanged:** Python ≥ 3.11 for pip installs; the macOS app
  needs macOS 15 or later. The declared dependencies are unchanged; the lock
  moves certifi, pydantic, pydantic-core and pyyaml to newer patch releases.
  Ghostscript is used only by the EPS rendering tests (required in CI); the
  app neither needs nor calls it.
- **Integrity report schemas v4** (`pysternblot.integrity_report.v4`,
  `pysternblot.detailed_integrity_report.v4`). A v3 consumer must accept the
  new schema strings; every v3 field keeps its name and meaning. v4 adds,
  per NIR blot, a `channels` list with one record per channel; per blot,
  flips, modality, display name and antibody; levels clipping per ECL blot
  and NIR channel; the JPEG-coding flag; and the panel's figure reference.
  "No saturation" texts now give the measured maximum. Crop-region
  saturation values change for rotated or flipped blots and channels (see
  Fixed).
- **Project format unchanged** (format 1, or 2 with a canvas). The new
  optional `panel.figure_reference` and its `figure_reference_changed` log
  entries need no format bump: 1.4.0 keeps the field as an unknown field
  when it saves, and the operation-log chain verifies. Projects without it
  open in 1.5.0 as before.
- **New export formats in the log** (`export_generated`): `eps`,
  `integrity_report_json` and `integrity_report_html` (Figure-tab reports,
  now with their SHA-256), `blot_transparency_pdf`,
  `blot_transparency_page_pdf`, `blot_transparency_page_svg`,
  `blot_transparency_page_tiff`, `source_data_readme_txt` and
  `assembly_instructions_txt`. Integrity reports list them like any other
  export.
- **Journal profiles.** The bundled journal catalog (schema 1, read only by
  PysternBlot) gains the EMBO Press profile, the delivery value
  `figure_zip_panels` and the final-name kind `expanded_view`. Figure
  references are stored as typed; "Fig. EV2B" is now read as Expanded View
  figure 2, panel B, and "Fig. 1E-F" as panels E to F. The project format,
  the log and the integrity reports are unchanged, apart from the new
  `journal_profile` value `embo` in export records.
- **EPS refusals.** EPS export refuses, with a message and without writing a
  file, a figure that draws with semi-transparency, blend modes, perspective
  transforms, non-solid fills or lines, or tiled images. PDF, SVG and PNG
  exports are unaffected.
- **JPEG inside a TIFF is refused at import only.** Existing projects that
  hold such a source open as before; the integrity report flags it.
- **`.pbarchive` files: container unchanged** (manifest `format_version` 2).

---

## [1.4.0] — 2026-12-06

### Added
- **Canvas: the panel at its final size, on a reference page.** A new
  **Canvas…** button on the Figure tab sets two sizes:
  - the **page**: a journal page from a preset (57 presets from 20
    publishers, the same list as Pycrograph: its width and maximum height)
    or a custom size. It is a reference only and is never exported;
  - the **panel**: the space the blot block takes in the final figure, at
    the page's top-left. Its width is the full page width, one of the same
    publisher's preset widths, or typed. Its height fits the content
    (default) or is fixed. A new canvas starts at the publisher's narrowest
    width (Nature: 89 mm), or the full page width for a custom page.

  With a canvas:
  - the panel is laid out in points: text and lines at true size (text at
    its style size, borders and markers 0.5 pt, the highlighted marker
    1 pt), and every blot image scaled by one factor to the panel's width
    (or to fit width and height when the height is fixed). Crops keep their
    relative scales and are never resampled;
  - the Figure tab shows the page as a white sheet with the panel outlined
    at its top-left, the rest of the page lightly shaded, and dashed guides
    at the publisher's other widths (e.g. 89, 120 and 136 mm on a 183 mm
    Nature page), so the panel's share of the final figure is visible. Fit
    shows the whole page. A status line gives the page, the panel and the
    lowest image resolution, e.g. "Nature double column 183 × 170 mm ·
    panel 89 × 47.3 mm (fit) · images at 310 ppi or more";
  - drag handles on the panel's right edge (and bottom edge when its height
    is fixed) resize it in 0.5 mm steps. Only the outline follows the
    mouse; on release the panel is laid out again, as one logged change;
  - warnings, with stable codes: images below the preset's ppi (300 for a
    custom page, `low_ppi`); the panel taller than the page or the preset's
    maximum height (`too_tall`) or wider than the page (`too_wide`); labels
    and gaps alone too large for the panel (`content_overflow`); text
    outside the preset's range (`font_out_of_range`); and lines thinner than
    its minimum (`line_too_thin`). A custom page has no journal rules;
  - exports contain the panel only, at exactly its size (its computed
    height in fit mode). The PDF page (MediaBox, and the TrimBox Qt writes)
    is set to the exact size; if the file cannot be patched exactly, the
    export is refused and nothing is written. The SVG declares its size in
    mm. The PNG is rendered at the preset's dpi (300 for a custom page),
    with the dpi recorded in the file. **Keep this version** writes the
    same exact panel; Pyblication decides where it goes in the final figure;
  - each canvas export's `export_generated` entry also records the page
    (preset, size), the panel (width, height, height mode, computed
    height), the image scale, each image's native size and effective ppi,
    the active warnings (`{code, message}`) and, for PNG, the dpi. The
    integrity reports show them;
  - the dialog offers **Use the preset's font size for all text** (off by
    default). It changes the style, kDa label, protein label and legend row
    sizes, one logged entry per changed field.

  A canvas change (dialog or drag) is one `canvas_changed` log entry
  (old → new) followed by a save; there is no undo for it yet. A preset's
  rules are stored with the canvas, so a later update of the preset list
  never changes an existing canvas. Resizing the panel keeps the preset's
  rules; a custom page drops them. The legend-zone export and the annotated
  context TIFF stay in pixels. Without a canvas, the figure is laid out as
  before (see the font fix below).

  A canvas saved by an early development build loads too: its single page
  size becomes a fixed panel of the same size on the preset's page, so
  exports keep their size, logged once (`canvas_changed`, "Canvas converted
  from the first dev format") at the next save or change. A canvas of a
  shape this version doesn't recognise never stops a project from loading:
  the figure is shown without a canvas and a warning says so (each time the
  project is opened, and in the status line); the stored value is kept
  unchanged in `project.json` until you set or remove the canvas, and each
  export made meanwhile records it as `canvas_unrecognized`.
- **Per-project edit lock and read-only mode.** Opening a project for editing
  creates `projects/<id>/.lock` (host, process, app version, time). Closing it
  or quitting removes it. If another PysternBlot is editing the project, you
  choose **Open read-only** (default), **Open anyway** or **Cancel**; the
  dialog shows when the other window started editing in local time ("today at
  14:15"), while the `.lock` file keeps UTC. A lock
  left by a crashed process on the same computer is taken over automatically.
  In read-only mode nothing is saved or logged: a banner and the window title
  say so, the first blocked change shows a one-time notice, and imports and
  exports are disabled. A window whose lock was taken over switches to
  read-only before its next save instead of overwriting. Reading never needs
  the lock: the library, the Pyblication plugin and `.pbarchive` export ignore
  it, and it is never archived. See "Several PysternBlot windows or
  installations" in the Library guide.
- **Project format version.** `project.json` now records
  `project.format_version` (a project without it is format 0 and opens as
  before, stamped on its next save, with no log entry). Format 2 adds the
  canvas. A project is written at the lowest format that holds it: 1 without
  a canvas, so an older PysternBlot still opens it, and 2 with one. A
  project saved by a newer PysternBlot in a format this version doesn't know
  is refused with a message asking you to update. It is never partly loaded or
  saved over, it is listed in the library as "needs a newer PysternBlot", and
  archive import skips it.
- **Every Legend tab edit is logged.** The mode, the row counts, and each
  committed change to a row are now recorded in the operation log, with
  their values before and after. A text edit counts as committed on Return,
  on picking a suggestion, or on leaving the field; typing alone is not
  recorded. A row's font size is recorded once per adjustment of the spin box.
  Before, these edits were saved without a log entry.
- **Pyblication plugin.** PysternBlot exports can now be recognised by
  [Pyblication](https://github.com/TheBrickalista/Pyblication), which tracks
  manuscript figures: given an exported file, the plugin finds the project
  whose operation log recorded it (by SHA-256) and lists the files the figure
  is made from (`project.json` and the stored originals of every blot,
  overlay and NIR channel), with the export's log entry and the log chain
  status. It only reads the workspace, never writes to it. Registered as the
  `pyblication.plugins` entry point `pysternblot`; PysternBlot doesn't depend
  on Pyblication and works exactly as before without it. See
  "Pyblication plugin" in the docs. For an export made on a canvas, the
  provenance also carries the size records from its log entry (`canvas`,
  `panel`, `scale`, `images`, `warnings`), so Pyblication can place the
  panel at its true size. These keys are absent for other exports.
- **`--project <id>`** opens a project at startup (used by Pyblication to open
  the project behind a panel). Without it the app starts as before.
- **`PYSTERNBLOT_WORKSPACE`** environment variable: use another workspace
  folder instead of `~/.pysternblot`.
- **Keep this version (`--export-to <path>`).** Started by Pyblication with
  `--project <id> --export-to <panel>.pdf`, PysternBlot shows a **Keep this
  version** button, in the toolbar and next to **Export PDF**. The button
  is enabled while that project is open.
  - It writes the final PDF to that path, the file Pyblication watches.
  - The write is atomic (`.<name>.part`, fsync, rename), so the file is never
    partly written.
  - It replaces only a previous export of this project, and checks again
    right before the rename.
  - It is logged as a `final_pdf` export and the project is saved, as with
    Export PDF. The status bar confirms it, and "Kept HH:MM:SS · name · sha…"
    stays there until the next Keep.
  - It is refused in read-only mode.
  - An invalid `--export-to` (not absolute, not `.pdf`, folder missing, or
    without `--project`) is ignored, with one message saying why.

  The plugin's `describe()` gains `open_project_send(project_id,
  project_path, export_to, provenance=None)`, an optional extension of
  protocol 1 that launches PysternBlot with `--export-to`. Without the
  option, nothing changes.
- **Live link with Pyblication (`--preview-to <file> --link <name>`,
  optional `--canvas <json>`).** The plugin's `open_project_live` (announced
  as `describe()["live_link"] == 1`; plugin protocol still 1) starts
  PysternBlot with:
  - **A live preview.** The panel is rewritten to the preview file 500 ms
    after the last change: the same figure and writer as Keep, written
    atomically, and not recorded in the project. A first preview is written
    at launch, and one after a canvas change or a handle release. A preview
    is skipped when the figure's inputs have not changed. It is only for that
    project and never in read-only mode.
  - **A local socket** (one client, user-only access, newline-separated JSON,
    64 KiB lines): `ping`, `status`, `keep` (the same action as the button,
    replying with the file's path, SHA-256, size, and the canvas and panel the
    export recorded), and the events `closing` and `read_only`. A `keep` that
    meets the 8-bit warning raises the window and replies once you have
    answered. If Pyblication disconnects, PysternBlot stays open, the preview
    stops, and Keep still works.
  - **`--canvas`.** If the requested canvas differs from the project's,
    PysternBlot asks once whether to use it. The change is logged. A request
    it cannot apply is reported in the status bar and in the replies.

  Options that are ignored are explained in one dialog and on stderr. See
  "Live link protocol" in the docs. Without these options, nothing changes.

### Changed
- **The membrane overlay is readable: its own levels and a Multiply blend.**
  Before, the overlay was drawn with the blot's levels and an ordinary alpha
  blend, which could turn it into a flat grey layer.
  - **Multiply.** On screen and in the annotated context TIFF exports, the
    overlay darkens the image beneath it instead of covering it: white
    membrane leaves the chemiluminescence image unchanged, and the markers
    darken it. **Alpha** is the strength of the blend. It now defaults to
    1.0 (was 0.35): with Multiply, alpha only caps how dark the markers get.
  - **Its own levels.** A row under Min/Max in the Display frame, **Overlay
    Min / Max / Gamma / Invert / Auto**, sets the overlay's levels
    independently of the blot's. It is enabled when the blot has an overlay,
    and its Min/Max range follows the overlay's own bit depth (0–255 for an
    8-bit source). **Auto** recomputes the levels with the current crop.
  - **Set automatically, once.** When an overlay is imported, its levels are
    set so that the membrane shows white and the markers dark, and its alpha
    is set to 1.0:
    - the background is read inside the blot's crop;
    - a MinIsWhite TIFF (such as an ImageQuant 800 Ch-Marker) is inverted.

    A project from an earlier version gets the same on its first editable
    open, then is saved. Each initialisation is one
    `overlay_display_initialized` entry per blot, recording the old and new
    levels and alpha. A project already initialised keeps its alpha. Nothing
    is written when a project is opened read-only; the automatic levels are
    then used for display only.
  - **Logged.** `overlay_levels_changed` and `overlay_invert_changed` for the
    controls (one entry per gesture and field), and `overlay_levels_auto` for
    Auto (one entry per changed field). The integrity report's `overlay`
    block now records `levels`, `invert` and `blend`.
- **Unknown fields are kept.** Fields in `project.json` that this version
  doesn't know (added by a newer PysternBlot) are now kept on load and written
  back on save instead of being dropped. They are part of an operation-log
  entry's hash, so such entries still verify. A field PysternBlot itself
  retired (`legend_zone.enabled`) is still dropped.
- **Atomic project saves.** `project.json` is written to a temporary file in
  the project folder, flushed to disk and then swapped in. A crash or error
  mid-save leaves the previous file intact, and readers (such as the
  Pyblication plugin) never see a half-written file.
- **SVG export: its size is now the figure itself** (no 20 pt margin), the
  same physical size as the PDF. Width and height (in mm) and the `viewBox`
  now agree; before, the size was truncated to whole units while the
  `viewBox` was not.

### Fixed
- **Update check without certifi.** certifi is a declared dependency, but
  run in an environment installed without it, the update check reported a
  certificate problem ("No module named 'certifi'"). It now uses the system
  trust store instead; a certificate failure there is still reported.
- **Text prints at its point size on every platform, and fractional sizes
  are kept.** Qt converted point sizes to scene units with the screen's
  logical DPI, so a 9 pt label was drawn at 9 units on macOS (72 dpi) but at
  12 units on Windows and Linux (96 dpi), and sizes such as 8.5 pt were
  truncated to 8. Text of N pt is now N units, whatever the platform, which
  is what macOS drew for whole sizes. This applies to every project, with or
  without a canvas. What changes in output without a canvas:
  - on Windows and Linux, text is smaller (three quarters of its former size
    at 96 dpi), and the layout around it is tighter: the figure on the
    Figure tab and its PNG, PDF and SVG exports; the Original Image tab; the
    annotated context TIFF; and the legend-zone PNG;
  - on every platform, including macOS, a fractional size (legend rows,
    labels) is drawn at its exact size instead of the whole size below it
    (8.5 pt was 8), in the same places;
  - on macOS, with whole sizes, the layout and every export are unchanged.

  PDF text stays live, with embedded TrueType fonts that can be selected
  and copied.
- **PDF export: page sized to the figure; images embedded losslessly at native
  resolution.** The page was A4, with the figure scaled to fit inside a margin,
  and blots were JPEG-encoded. The page is now the figure's own bounds (whole
  points, zero margins). Every blot and NIR channel is stored Flate-compressed,
  8-bit RGB, at the crop's native pixel size, never JPEG. Text stays live with
  embedded TrueType fonts. This meets Pyblication's panel contract.

### Security

- **filelock 4.3.3** (was 4.2.4) in `uv.lock`, dev-only (pulled in by pip-audit's HTTP cache):
  30 CVEs fixed in 4.3.0 (CVE-2026-144333 to CVE-2026-144405). Not shipped to users.

### Compatibility
- **Requirements unchanged:** Python ≥ 3.11 for pip installs; the macOS app
  needs macOS 15 or later. No dependency changes.
- **1.3.0 projects open in 1.4.0.** A project without
  `project.format_version` is format 0 and opens as before; it is stamped
  (format 1, or 2 with a canvas) at its next save, with no log entry.
  Opening it for editing creates the edit lock (`projects/<id>/.lock`,
  removed on close) and initialises each overlay once: one
  `overlay_display_initialized` entry per blot with an overlay (old alpha
  recorded, alpha set to 1.0), then a save. Opened read-only, nothing is
  written.
- **1.4.0 projects open in 1.3.0**, which has no format check: format 1 and
  format 2 (with a canvas) both open, and the operation-log chain verifies.
  1.3.0 ignores, and drops on save, `project.format_version`, the canvas
  (`panel.canvas`) and the overlay's levels and invert
  (`overlay_levels_black`, `overlay_levels_white`, `overlay_levels_gamma`,
  `overlay_invert`); the operation log is kept as written.
  - It lays out the figure without the canvas. A canvas removed this way
    stays removed in 1.4.0; its `canvas_changed` entries remain in the log.
  - It draws the overlay with its old alpha blend and the blot's levels, so
    at the new alpha of 1.0 the overlay covers the blot in the Original
    Image view and the annotated context TIFF. Workaround: lower **Alpha**
    in 1.3.0, e.g. to 35. That alpha does not survive reopening in 1.4.0:
    the overlay fields were dropped, so 1.4.0 initialises the overlay again,
    with a new `overlay_display_initialized` entry recording the old alpha,
    and sets alpha back to 1.0.
  - 1.3.0 neither creates nor checks the edit lock: a 1.3.0 and a 1.4.0
    window can edit the same project at once without a warning.
- **`.pbarchive` files: container unchanged** (manifest `format_version` 2;
  the `.lock` file is never archived), and archives open in both
  directions. A 1.4.0 archive whose project has a canvas imports in 1.3.0
  with its project hash verified; 1.3.0 drops the canvas when it writes the
  project. New in 1.4.0: each project is archived at the lowest format that
  describes it, and an archived project in a format newer than the app
  knows is skipped with a message.
- **Integrity report schema unchanged** (`pysternblot.integrity_report.v3`):
  each blot's `overlay` block gains `levels`, `invert` and `blend`, and
  canvas exports carry their size records.

---

## [1.3.0] — 2026-11-17

### Changed
- **The operation log now records one entry per gesture for continuous controls** (#223). This
  changes what the operation log contains. Dragging a slider or the rotation dial, or stepping a
  spinbox (overlay opacity, protein and kDa label size, border width, rotation, levels sliders
  and the histogram), previously wrote one entry per tick; it now writes a single entry from the
  value before the gesture to the final value, timestamped when the gesture ends. A gesture ends
  when the slider is released, spinbox editing finishes, or after 0.7 s without change for
  keyboard, wheel and spinbox input (a paused mouse drag stays one gesture until the button is
  released). A gesture that returns to its starting value writes no entry. Typed rotation and
  typed black/white values are still logged at once, one entry each. A pending change is
  committed before every save, every other log entry, exports and integrity reports, imports,
  switching blot or NIR channel, opening, creating, switching, renaming or archiving a project,
  and closing the window, so `project.json` and the operation log never disagree. If the app quits
  mid-gesture, the uncommitted change is lost from both.
- **Crop, crop-template and legend-zone log entries now record the previous value.**
  `crop_committed`, `crop_template_resized` and `legend_zone_changed` used to log
  `old_value: null`; they now record the crop, template size or zone from before the drag (taken
  when the mouse is pressed), in the same shape as the new value. A click that doesn't move
  anything is no longer logged. Projects from earlier versions, whose entries have
  `old_value: null`, load and verify as before.
- **Packaged apps are built with pydantic 2.14.2** (was 2.14.1; pydantic-core 2.50.2, was 2.50.1)
  (#225).

*Performance only: the entries below leave exported image data and the operation log unchanged.*

- **Faster crop previews.** Levels and rotation are now applied only to the part of the image
  under the crop window, instead of the whole image, and the result is bit-identical to the
  previous full-image pipeline. A full refresh of a 6-blot 1200 × 1648 16-bit project went from
  ~358 ms to ~70 ms.
- **Fewer crop-preview rebuilds.** Switching the active blot or NIR channel, reordering blots, and
  editing protein labels, overlay visibility or overlay ladder bands no longer rebuild every crop
  preview. Rotate, flip, invert, typed rotation and typed levels rebuild only the active blot, and
  the grid and legend-zone toggles redraw only the Original Image view. Opening or switching a
  project, imports, crop-size changes and the Refresh button still rebuild everything. On the
  same project, switching blot went from ~366 ms to ~42 ms (~3 ms back to a recently shown blot).
- **Live redraws during slider drags.** The figure and the Original Image view now follow a drag,
  at most once every 80 ms with the final position always drawn, instead of updating only once
  the slider stops (a throttle instead of a debounce). Still one log entry per gesture.
- **Original Image view: pixmap cache and lookup-table levels** (screen only). The last four
  displayed images are kept, keyed on the image and its display settings, and levels go through
  a lookup table built with the same function, so the values are identical. Exports use neither.

*The entries below change only CI, docs and test tooling, not the application.*

- **GitHub Actions bumped** (#221, #224): `actions/setup-python` 7.1.0 (was 7.0.0),
  `astral-sh/setup-uv` 10.3.3 (was 10.3.0, via 10.3.2), `github/codeql-action` init/analyze 4.39.1
  (was 4.39.0).
- **Docs build requires Sphinx ≥ 9.2.0** (was ≥ 9.1.1) (#222).
- **Docs now build with Python 3.13** (was 3.12) on Read the Docs (`.readthedocs.yaml`): Sphinx
  9.2.0 requires Python ≥ 3.13, so the 3.12 build failed at install. A new docs job in the PR
  workflow builds the docs the same way (same Python version, enforced by a test; warnings are
  errors), so a docs dependency that needs a newer Python fails in the PR.
- **Dev dependencies: pytest 9.2.0** (was 9.1.1) **and pyflakes 4.1.0** (was 4.0.3) (#225).
- **Tests pass under pytest 9.2.** pytest 9.2 rejects nested data structures in a single
  `pytest.approx()`; the legend layout tests now compare their lists of (x1, x2) underline pairs
  element by element (#226).

### Fixed
- **Figure exports (PNG/PDF/SVG) rebuild the crop previews before rendering**, so an export can
  no longer use a stale cached crop, whatever the on-screen view last refreshed.
- **The membrane overlay is now flipped with its blot** (#227). In the Original Image view and the
  annotated context TIFF export, the overlay was drawn with the blot's rotation and levels but not
  its horizontal or vertical flip, so on a flipped blot it was mirrored relative to the image. This
  has been the case since flips were added in 1.0.0. Overlay ladder bands are positioned by clicking
  on that view, so **ladder bands picked on a flipped blot's membrane overlay before this fix may be
  misplaced**, mostly with a vertical flip (the band is recorded at the mirrored height), and the
  figure draws its overlay ladder markers from those positions. Re-check those projects and
  re-assign the affected bands. Crop previews, blot images in exported figures and the operation log
  were not affected.
- **Changing the kDa label size now updates the overlay ladder labels in the Original Image view
  at once**, not only in the figure.
- **Zoom and pan are kept when the views redraw.** Changing opacity, levels, label sizes, the grid
  or the legend zone used to reset the Original Image view (and the figure) to fit the window. A
  view now keeps the user's zoom and pan until the Fit button or a double-click; it refits by
  itself when the content changes (another blot or NIR channel, opening or creating a project,
  importing a blot). The figure can now be zoomed and panned like the Original Image view
  (Shift+scroll to zoom, drag or scroll to pan, double-click to fit).
- **`crop_committed` entries for NIR blots record the crop of the channel that moved.** Each NIR
  channel has its own crop position, but the entry recorded the blot's fallback crop, which a
  channel move does not change. The entry now records the moved channel's crop, names that
  channel's asset in `asset_sha256` (as `nir_channel_imported` and NIR exports do) and says
  "NIR channel <i> (Ch<i+1>)" in its note. Earlier NIR `crop_committed` entries recorded the
  blot's fallback crop rather than the moved channel's crop. Integrity verification of existing
  logs is unaffected: old entries are verified as written. ECL entries are unchanged.
- **NIR display entries name the channel that was edited.** Levels (typed, sliders and
  histogram), rotation (typed, dial and the 90° buttons), flips and invert are per channel on NIR
  blots, but their log entries named only the blot (its asset, no channel). They now carry the
  edited channel's asset in `asset_sha256` and "NIR channel <i> (Ch<i+1>)" in the note, with the
  same field names; for a slider or dial gesture, the channel the gesture started on. Earlier NIR
  display entries named the blot, not the channel; old entries verify as written. ECL entries
  are unchanged.
- **NIR protein label, antibody name and inclusion entries name the channel too.** On NIR blots
  the protein label text and font size, the antibody name and "include in figure" are set per
  channel; their log entries now follow the same convention (the channel's asset, "NIR channel
  <i> (Ch<i+1>)" in the note, same field names; for a font-size gesture, the channel it started
  on). Earlier entries named the blot, not the channel; old entries verify as written. ECL
  entries are unchanged.
- **Showing the legend export zone no longer changes the project without a log entry.** The
  first time the zone was shown, a default zone (300 × 200, centred) was stored on the blot and
  written to `project.json` at the next save, with nothing in the operation log; changing its
  marker options before moving it stored a zone at the image corner instead. The default is now
  only displayed. It is stored, and logged as `legend_zone_changed` from no zone to the new
  value, when the zone is first moved or resized, or before its marker options are changed (then
  at the centred position shown). When no zone is stored, the legend-zone PNG export stores and
  logs the default zone first, then exports it; its output is identical to before. With the
  legend-zone checkbox unticked it is refused, as before. Projects that already have a stored
  zone behave as before.
- **Crop moves caused by a crop resize are logged.** Resizing the crop rectangle from its top or
  left edge, or growing it past the image edge, also moves the crop (of the active channel, on
  NIR blots), but only `crop_template_resized` was logged. A `crop_committed` entry with the
  previous and new crop now follows it, named as the other crop entries and noting that the
  move came from a resize. A resize that only changes the size is logged as before.
- **NIR blots whose channels are not numbered from 1 now work in the Original Image view.**
  Importing a single Typhoon file that is the second scan of a two-channel acquisition ("Scan
  number 2/2") gives a blot whose only channel is Ch2. On such a blot the Original Image view
  showed the image with default display settings instead of the channel's (so levels, gamma and
  invert changes did not appear there, although they reached the figure), and dragging the crop
  did nothing. The same mix-up could pick a different channel for display than for editing when
  channel numbers had gaps. The active channel is now found the same way everywhere, by its
  channel number (the lowest one when the selection does not match the blot), for the view,
  crop, display and label edits, log entries and the legend-zone export.
- **A NIR import of two files that would be the same channel is refused.** Choosing two files
  with the same Typhoon "Scan number" (for example the same scan twice), or a file without a
  scan number in first position next to a "1/2" scan, used to import a blot with two channels
  of the same number: only the first could be selected, and the other's figure row showed its
  whole, uncropped image. The import now stops before anything is copied, stored or logged,
  and the message names both files and their scan numbers.
- **Projects that already have two NIR channels with the same number are flagged.** When such a
  project is opened, or imported from an archive, a warning names each affected blot, its files
  and the repeated channel, and explains that only the first channel is usable and the other's
  figure row shows its uncropped image. "Renumber channels" numbers the blot's channels Ch1,
  Ch2, … in file order, logs one `nir_channels_renumbered` entry per blot with the old and new
  channel numbers, and rebuilds the previews; "Leave as is" changes nothing.

---

## [1.2.4] — 2026-11-04

### Added
- **Legend: three-level (and deeper) headers.** A top-row cell can span several middle-row
  cells via a new per-cell Parent # on intermediate rows, centred on their combined lanes, with an
  underline at that level. Existing legends render identically. Closes #202.
- **Exported files carry their SHA-256** (issue #203). Exported figures (PNG/PDF/SVG,
  legend-zone PNG, annotated context TIFF) record the SHA-256 of the written file in the
  operation log; integrity reports list every export and re-verify it against the file on disk
  (ok / changed / missing / superseded / not recorded). Closes #203. The report schema is now
  `pysternblot.integrity_report.v3` / `pysternblot.detailed_integrity_report.v3`: `exports` is
  derived from the operation log and `exports_summary` counts each status.

### Changed
- **PySide6 is held below 6.12** (`PySide6>=6.11.2,<6.12` in `pyproject.toml`); `uv.lock` now has
  **PySide6 6.11.3** (was 6.12.0, from Dependabot). PySide6 6.12.0's binding modules (QtCore, QtGui,
  QtWidgets, QtSvg, QtNetwork, libpyside6, libshiboken6) require macOS 26.0, while the macOS app
  declares a minimum of macOS 15, so the app build would fail; its wheels are tagged macOS 14, so
  pip would also install it on macOS 14/15. 6.11.3's binding modules require macOS 15.0. 6.12.0
  was never shipped in a release.
- **Packaged apps are built with PyInstaller 6.22.3** (was 6.21.0) **and pydantic 2.14** (2.14.1,
  was 2.13.4).

*The entries below change only CI and build tooling, not the application.*

- **uv pin is now a floor: `required-version = ">=0.13.5"`.** Dependabot's bundled uv moved to
  0.13.5, outside the previous `">=0.12.18,<0.13"` range, so its uv job failed every `uv.lock`
  update with `tool_version_not_supported` and security alerts on `uv.lock` got no fix PR. With
  no upper bound this no longer recurs on each uv release. Every `setup-uv` step in CI pins
  exactly `0.13.5`, enforced by `tests/test_workflows_hardening.py` (one exact version across all
  steps, at or above the floor). Local lock regeneration needs uv ≥ 0.13.5
  (`uv self update 0.13.5`). A plain regeneration under 0.13.5 leaves the locks byte for byte
  identical; the first content change written by uv 0.13 (here the msgpack upgrade) moves
  `uv.lock` from `revision = 3` to `revision = 5`. uv < 0.13 still reads it, but writes
  `revision = 3` back on its next change; the `>=0.13.5` floor rules that out.
- **Dependabot no longer touches the hashed `ci/` locks.** `uv` and `pip` entries for `/ci`
  exclude `ci/requirements-min.*` and `ci/build-constraints.*`, so security updates can't
  recompile them from inside `ci/` (which breaks the `# via -r ci/…` paths).
- **setuptools 84.0.0** (was 83.0.0) in `uv.lock` and the hash-pinned `ci/build-constraints.*`;
  Dependabot now skips setuptools for uv (its lockfile-only job can't update a
  `[build-system]` requirement), so it is bumped by hand, in both places together.

### Fixed
- **ImageQuant 800 images taken at different Image Area settings now show at the same physical
  scale.** The ImageQuant 800 always exports 2400 × 3296 px whatever area was imaged, so a pixel
  is 68.3 µm at 160 × 220 mm but 45.5 µm at 107 × 147 mm. With one shared crop size in pixels, a
  finer image covered less membrane and looked magnified (e.g. 6 lanes instead of 9). The crop
  size is now kept in the finest image's pixels: each image is cut to the same physical size in
  its own pixels (never resampled) and drawn at the same width in the figure (bilinear
  interpolation, display only). Pixel size comes from the TIFF's XResolution, cross-checked
  against the recorded Image Area; binning is recorded, not scaled. Projects whose images share
  one pixel size render exactly as before. The Figure tab warns when a panel mixes images with and
  without a known pixel size, or when a membrane overlay's pixel size differs from its blot's.
  Integrity reports record, per blot, the pixel size and its source, binning, image area, scale
  factor and display interpolation. Typhoon and LI-COR pixel sizes stay informational.
- **The crop rectangle no longer creeps.** Each move or resize stored the crop 1 px up and to the
  left and 2 px larger than drawn (the frame's pen width was included). Moving a crop also no
  longer rewrites the shared crop size.
- **PDF/SVG export no longer logs an export when the output file could not be opened** (e.g. an
  unwritable folder); the error is shown and nothing is recorded.
- **Legend-zone export on NIR blots records the active channel's asset hash**, i.e. the image
  actually drawn, instead of the blot's first channel.

### Security

- **Require Python ≥ 3.11** (was 3.10) to take security fixes that no longer support 3.10:
  **Pillow ≥ 13.0.0** (was 12.3.0; ~38 advisories) and, dev-only, **filelock 4.2.4** (3 CVEs).
  **certifi ≥ 2026.10.19** (was 2024.7.4) drops the distrusted emSign ECC G3 root
  (PYSEC-2026-4320). The `minimum` CI job now runs on Python 3.11; `ci/requirements-min.*`
  no longer carry the 3.10-only tomli/exceptiongroup entries.
- **setuptools 84.1.0** (was 84.0.0) in `uv.lock` and `ci/build-constraints.*`. Supersedes #209.
- **msgpack 1.2.4** (was 1.2.1) in `uv.lock`, dev-only (pulled in by pip-audit's HTTP cache):
  CVE-2026-114613 / GHSA-j586-36cw-2gc2, a memory leak / use-after-free in the C extension on
  malformed input. Not shipped to users.

### Compatibility
- **Python ≥ 3.11 is required** for pip installs; Python 3.10 is no longer supported. The macOS and
  Windows apps bundle their own Python.
- **macOS app: macOS 15 or later, unchanged.**
- pip installs on macOS also need macOS 15 or later (PySide6 6.11's binding modules require it);
  earlier documentation said older macOS was supported through pip.
- **1.2.3 projects open unchanged on disk.** On load, ImageQuant 800 originals are read for their
  pixel size and the reference pixel size is set; each step is logged and saved with the project at
  its next save. Projects whose images share one pixel size render identically. Projects that
  already mix ImageQuant 800 pixel sizes now render at one physical scale (the existing crop size
  is read in the finest image's pixels, and a warning entry is logged): check them before
  re-exporting.
- **1.2.4 projects and `.pbarchive` files (format_version 2, unchanged) open in 1.2.3**, and their
  operation-log chains verify. 1.2.3 ignores, and drops on save, the legend Parent # values
  (top-row labels fall back to the two-level layout) and `panel.reference_pixel_size_um`, and
  renders mixed-pixel-size ImageQuant 800 panels without physical scaling. Reopening such a project
  in 1.2.4 restores the scaling, but Parent # values must be re-entered.
- **Integrity report schema** is now `pysternblot.integrity_report.v3` /
  `pysternblot.detailed_integrity_report.v3`: `exports` is derived from the operation log and
  re-verified, `exports_summary` is new, and each blot gains a `physical_scale` record.

---

## [1.2.3] — 2026-10-02

### Added
- **README download link** — a third link under Quick Start / Documentation points to the
  latest release's macOS and Windows apps (no Python needed).
- **Release-notes template** (`.github/RELEASE_TEMPLATE.md`) — a "⬇ Download" block (macOS zip,
  Windows exe, `pip install`) with `VERSION` placeholders, to paste at the top of each release's
  notes.

### Changed
- **Integrity reports and settings files are written as strict RFC 8259 JSON.** The integrity
  report JSON, the legend / protein-label / antibody-name suggestion lists and a new project's
  initial `project.json` never contain `NaN` or `Infinity` tokens (which strict JSON parsers
  reject); a non-finite float is written as `null`.
- **`CITATION.cff`:** the license is now `GPL-3.0-only` (was `GPL-3.0`), and the Zenodo concept
  DOI (`10.5281/zenodo.20185279`, covering all versions) is added.

### Fixed
- **An operation-log value containing NaN or Infinity broke chain verification after a save and
  reload.** The value was hashed as `NaN` but saved as `null`, so the reloaded entry no longer
  matched its hash. Such values are now stored as `null` before hashing. Existing entries are
  not rewritten: chains that verified before still verify, and an entry already affected by this
  bug continues to report as broken.
- **Ladder presets accepted an infinite kDa ("inf"), which then failed to load.** A non-finite
  kDa is now rejected when the preset is saved, with the usual "Invalid ladder preset" message.

### Compatibility
No model or schema change: 1.2.2 and 1.2.3 open each other's projects and `.pbarchive` files
unchanged.

---

## [1.2.2] — 2026-10-01

### Changed
- **The macOS app and Windows executable now carry the application version in their OS
  metadata** (issue #187) — Finder's Get Info panel and Windows' Properties → Details tab
  previously showed no version at all (PyInstaller's unset defaults: `0.0.0` on macOS, nothing
  on Windows). Both are now read from `pyproject.toml` at build time via a shared parser
  (`scripts/make_version_file.py`), which rejects any version that isn't a plain `x.y.z`. CI now
  fails the build if the packaged version doesn't match.
- **The macOS bundle identifier changes from the literal string `"PysternBlot"`
  (PyInstaller's unset default) to `io.github.thebrickalista.pysternblot`.** This affects code
  signing identity only. It does **not** affect user preferences (`QSettings` derives its
  storage location from the app's organization/application name set in code, never from the
  bundle identifier — confirmed by inspecting the actual preferences file path) and the app
  requests no privacy-gated (TCC) permissions, so no user data or preferences are affected by
  this change.
- **The macOS app now declares its real minimum: macOS 15 or later, Apple Silicon only**
  (`LSMinimumSystemVersion = 15.0` in `Info.plist`; previously the key was absent). The bundled
  PySide6 6.11.2 binding modules are built for macOS 15.0, so older systems were never a
  supported target; macOS now says so up front instead of the app failing at launch. Intel Macs
  and older macOS versions can install with pip. The build now fails if any bundled binary
  requires a newer macOS than the declared minimum.
- **Raised minimum dependency versions for pip installs.** `certifi>=2024.7.4` (CVE-2024-39689),
  `Pillow>=12.3.0` (was `>=10.0`; no published advisory affects 12.3.0 at release, whereas
  earlier versions are affected by advisories including CVE-2023-50447, CVE-2024-28219 and
  CVE-2026-25990, an out-of-bounds write in PSD loading), and
  `tifffile>=2023.1.23` (the previous floor, 2023.1.0, was never released). A new CI job tests
  the suite at exactly these floors on Python 3.10. The macOS app, Windows executable and
  `uv.lock` already used these versions or newer, so they are unaffected.
- **Ladder preset table: the channel columns are relabelled "685 / 700" and "785 / 800"** (were
  "Show 685" / "Show 785"), and their tooltip now explains the pairing: the Typhoon 685 / 785 nm
  laser channel or the LI-COR 700 / 800 channel. Labels only; stored presets are unchanged.

### Fixed
- **LI-COR: channel-restricted ladder bands were drawn on every channel.** Marker presets
  restrict a band by Typhoon excitation wavelength (685/785 nm), which LI-COR channels don't
  carry, so on LI-COR blots a band restricted to one channel appeared on both. The LI-COR
  Odyssey CLx excites its 700 and 800 channels with 685 and 785 nm lasers, so the 700 channel
  now uses 685 nm bands and the 800 channel 785 nm bands, in the Figure, the Original Image view
  and the legend-zone export. Nothing is written to the project: a LI-COR channel's wavelength
  stays unset, and other LI-COR channels (e.g. 600) still show every band.
- **The 8-bit import warning now fails closed** (issue #195). Importing an 8-bit image shows
  an acknowledgement dialog; the import previously went ahead unless **Cancel** was the button
  reported, so a dialog that ended with no button clicked, or with any other button, let it
  through. It now proceeds only on an explicit **I understand, proceed**, exactly like the
  8-bit export warning. Cancel, Esc and closing the window still cancel; the dialog's text and
  buttons are unchanged.

*CI-only — no functional or version change.*

- **`publish.yml`'s "Run tests" job could hang indefinitely** (issue #189). A
  `pytest.mark.parametrize` case in `tests/test_update_check.py` (an oversized-response test)
  passed a ~1 MB `bytes` literal with no explicit `id`; pytest fell back to embedding the raw
  content, producing a test node ID over 1,000,000 characters on a single line. The test itself
  ran in under a second locally — the hang was GitHub Actions' log processing choking on that
  one line. The case now has an explicit `id="oversize"`.
- Added a regression test (`tests/test_node_id_length.py`) that collects the suite and fails if
  any node ID exceeds 300 characters, so another unlabeled parametrize value can't reintroduce
  this.
- Added `pytest-timeout` (`timeout = 120` in `pyproject.toml`) so a genuine hang in any test
  fails fast with a traceback instead of exhausting the job's time budget silently.
- Added `timeout-minutes: 15` to the test jobs in `pytest.yml` and `publish.yml`, as a backstop
  independent of pytest's own timeout.

### Security

*CI-only — no functional or version change.*

- **CI and release-pipeline hardening; no change to the application.**
  - `publish.yml` now installs only from `uv.lock` (`uv sync --locked`), mirroring `pytest.yml`'s
    test job, and builds with `uv build` against a hash-pinned build backend
    (`ci/build-constraints.txt`), followed by `twine check`. A release fails if its tag is not
    `v` + the `pyproject.toml` version.
  - The macOS and Windows app builds are now called from `publish.yml` after its tests pass
    (they no longer run independently on release), so signed binaries are never attached to a
    release whose tests fail; the PyPI upload waits for both. All three can still be run by
    hand (`workflow_dispatch`); a manual `publish.yml` run skips the PyPI upload.
  - Every workflow defaults to a read-only token (`contents: read`), with job-level widenings
    only where needed; checkouts no longer persist credentials; release tags reach shell
    scripts only through environment variables. `tests/test_workflows_hardening.py` enforces
    these rules and full-SHA pinning of every action.
  - Dependabot now updates `uv.lock` (lockfile-only) instead of scanning with the `pip`
    ecosystem, which never touched the lock; `docs/requirements.txt` keeps its own entry; all
    entries have a 14-day cooldown.
  - A `minimum` job installs the declared floors on Python 3.10 from a hash-pinned lock
    (`ci/requirements-min.txt`) and runs the suite, then pip-audits that lock from Python 3.10
    (so 3.10-only dependencies are covered). `tests/test_dependency_floors.py` keeps the floors
    and the pins equal.
  - A `lint` job runs pyflakes; the existing warnings (unused imports and variables) are fixed.
  - Runner images are pinned (`ubuntu-24.04`, `macos-26`; Windows was already
    `windows-2025-vs2026`) so an OS upgrade is a deliberate change; the workflow test rejects
    any `*-latest` label.

### Compatibility
No model or schema change: 1.2.1 and 1.2.2 open each other's projects and `.pbarchive` files
unchanged.

---

## [1.2.1] — 2026-09-25

### Added
- **LI-COR Odyssey CLx / Image Studio float16 TIFF import.** These files (float16 samples, tiled,
  with a reduced-resolution pyramid) previously failed to import. Both "Import blot" and NIR
  import now share one reader that always takes the full-resolution image, never a pyramid
  level.
- **Proportional display mapping for float images.** Float data is shown through a linear
  `value × 65535 / max` mapping (no offset, no clipping of the top end), with the applied scale
  recorded per asset (`float_display_scale`) and the initial display levels set from the
  0.1 / 99.9 percentiles. The stored file and its SHA-256 are never touched. Any negative,
  NaN or infinite pixels are counted, and negative values clipped for display are flagged in
  the integrity report.
- **Saturation is reported as "not assessable" for float sources.** A float image has no known
  detector ceiling to test against, so no clipping claim is made either way. This is distinct
  from "not assessed" (assets imported by earlier versions). The integrity report also records
  `sample_format` and `source_bits` (the file's true bits per sample).
- **LI-COR channel and acquisition metadata.** Channel, instrument model, software, serial
  number, acquisition time and pixel size are read from the TIFF tags, for float16 files and
  for older uint16 Odyssey exports alike, and appear in the integrity report. The channel is
  shown in the NIR channel selector (e.g. "Ch1 — 700 channel"); Typhoon labels are unchanged.

### Changed
- **Update checker distinguishes three outcomes:** up to date, update available, and check
  failed. A failure is classified (`tls_certificate`, `network`, `http`, `bad_response`),
  shown in plain language with the technical detail available, and is never reported as "you
  are running the latest release". Startup checks stay silent for offline and rate-limited
  cases and show a non-blocking notice for the rest.
- **macOS and Windows builds bundle CA certificates (`certifi`) and the package metadata.**
  `certifi` is now a direct dependency, and TLS verification uses its CA bundle explicitly.
- **New `--selfcheck` command-line flag** (`--selfcheck-out FILE` writes the result to a
  file). It checks the version lookup and the CA bundle and makes one real request to GitHub,
  without opening a window. CI now runs it on the built macOS and Windows apps, and a failure
  fails the build.
- The About tab's citation block no longer carries the placeholder note "DOI will be updated
  after first Zenodo release". The DOI shown is the Zenodo concept DOI, which always resolves to
  the latest version.
- `PYSTERNBLOT_FAKE_VERSION` overrides the version used by the update check only, for testing
  packaged builds. It does not affect About, provenance or project files.

### Fixed
- **Update notifications never reached macOS bundle users.** In the 1.1.0 and 1.2.0 macOS
  builds the update check could not verify GitHub's certificate (no CA bundle was packaged),
  and the resulting error was swallowed and shown as "up to date".

### Notice
- **If you use the macOS app from 1.1.0 or 1.2.0, you were never notified of new releases
  because of the bug above. Please download 1.2.1 manually from the releases page; automatic
  notifications work from 1.2.1 onward.**

### Compatibility
Projects containing only 8/16-bit images open in 1.2.0, which ignores the new fields; re-saving
them in 1.2.0 drops those fields (e.g. the LI-COR channel label of older Odyssey exports).
Projects and `.pbarchive` files containing a float (LI-COR Image Studio) image require 1.2.1 or
later.

---

## [1.2.0] — 2026-09-07

This release collects five stages of provenance and security work: a hash-chained operation
log, `.pbarchive` manifest binding, byte-exact source export, full-scale clipping detection, and
resource limits on untrusted archive input.

### Added
- **Hash-chained operation log** — every operation-log entry now carries `prev_hash` and
  `entry_hash`, binding it to the one before it (`pysternblot/logchain.py`). All five append
  sites (`log_operation()`, `set_project_archived()`, `rename_project()`, NIR channel import,
  archive import) route through a single `append_log_entry()` helper, so no entry can be added
  outside the chain. Verification reports one of four states — `ok`, `not_chained`, `partial`
  (a pre-chain log that starts being chained partway through), or `broken` (with the index of
  the first inconsistency) — surfaced as a line in the integrity report next to the operation
  log.
- **Archive integrity verification** — a `.pbarchive`'s manifest now records the SHA-256 of each
  project's serialised `project.json` (`format_version` 2), computed and written from the exact
  same bytes so the hash can never describe content that was never actually written. On import,
  each `project.json` is hashed before parsing and before the `imported_from_archive` entry is
  appended, so the recorded hash always describes the archive's contents, not the imported
  result. A mismatch skips that project and is reported; nothing is written for it.
- **Byte-exact source file export** — "Export Source File" / "Export All Source Files" copy the
  stored source asset with `shutil.copyfile`, untouched by any image library, then re-hash the
  written copy and compare it against the asset's stored SHA-256 before reporting success. A
  failed verification deletes the written file and reports the failure rather than leaving a
  silently corrupted copy on disk. This sits alongside the existing annotated-context export as
  a third, more literal level: source file, annotated context, published panel.
- **Clipping (saturation) detection** — every imported asset is assessed for pixels at full
  scale (255 for 8-bit, 65535 for 16-bit) on the source array, before any display transform.
  A 3×3 binary erosion of the saturation mask distinguishes a solid, coherent saturated region
  (a genuine acquisition problem) from isolated hot pixels or dust (harmless and common), so the
  flag does not become noise that trains users to ignore it. The integrity report shows both the
  whole-image result (a fixed fact about the acquisition, recorded at import) and the
  current crop-region result (recomputed live, since it changes as the figure is re-cropped).
- **Resource limits on untrusted archive input** — `import_archive()` now bounds per-member
  uncompressed size, total uncompressed size across the archive, member count, and (for binary
  assets only) compression ratio, and caps the manifest's own size. The update checker caps the
  GitHub API response it reads. Both size checks — the declared header and the actual streamed
  bytes — are enforced independently, since the declared size is attacker-controlled and can
  understate the real payload.

### Fixed
- **Annotated-context TIFF export on Linux.** PySide6 6.11.1's Qt TIFF plugin linked against
  the system `libtiff.so.5`, which current distributions (Ubuntu 24.04 and later) no longer
  ship, only the incompatible `libtiff.so.6`. On a clean Linux install this made "Export
  Annotated Context TIFF" fail with an unexplained `Could not save TIFF` — silently, since
  every other Qt image-format plugin loaded normally and PNG (used by the byte-exact source
  export) is compiled into QtGui rather than being a plugin. The minimum PySide6 version is
  now **6.11.2**, whose TIFF plugin no longer depends on a system `libtiff` at all. If the
  plugin still fails to load for any other reason, the error now names the cause and the
  remedy instead of a bare failure message.

### Changed
- **"Export Original TIFF" / "Export All Originals"** renamed to **"Export Annotated Context
  TIFF"** / **"Export All Annotated Context"**, with tooltips clarifying that these apply the
  current display settings and burn in the crop rectangle and MW markers — they were never the
  unmodified source, and the old names implied otherwise.
- **Integrity report schema** bumped to `pysternblot.integrity_report.v2` and
  `pysternblot.detailed_integrity_report.v2` — both reports gain a top-level
  `operation_log_chain` field; the blot provenance table gains a Saturation column alongside the
  existing bit-depth and gamma warning columns.
- **`.pbarchive` archives are now written at `format_version` 2.** Version 1 archives remain
  fully readable — see Compatibility below.
- **Compression-ratio check restricted to binary assets.** `manifest.json` and `project.json`
  are exempt: measured against real data, a Typhoon TIFF compresses at roughly 1.7:1 while a
  realistic, log-heavy `project.json` can reach several hundred to one on repeated field names,
  timestamps, and hashes — a ratio heuristic tuned for image data would reject a legitimate,
  merely long-running project for no security benefit, since the absolute size caps already
  bound every member.

### Security
- **Archive member path validation and workspace containment.** Every `.pbarchive` member name
  is checked before being dispatched by prefix — no leading `/`, no backslash, no `.`/`..` path
  component — and every path component (asset SHA-256, project id, filename) is restricted to
  `[A-Za-z0-9._-]`. Destination paths are additionally resolved and checked against the
  workspace root as defence in depth. A rejected member is never written and is recorded in
  `integrity_errors`.
- **Project id / archive path agreement.** A project whose `project.json` declares an id
  different from the (already-validated) directory it was stored under in the archive is
  rejected. `save_project()` derives its write location from the JSON payload's own declared
  id, not from the archive path, so without this check a safely-named archive member could
  still smuggle a traversal id through the JSON content itself.
- **Decompression, member-count, and compression-ratio limits** on archive import (see Added
  above), plus a **response size cap** on the update checker and **identifier sanitisation** for
  the preview-cache filenames derived from `blot.id` and channel index — a malformed id falls
  back to a SHA-256-derived name rather than making an otherwise valid project unopenable.
- **The operation log is tamper-evident, not tamper-proof.** The hash chain detects accidental
  corruption, a dropped or reordered entry, or an edit made without recomputing the downstream
  chain. It does not, and cannot, stop someone with access to the source from editing an entry
  and regenerating a consistent chain from that point forward. Treat it as making silent,
  unintentional divergence visible — not as a cryptographic guarantee against a deliberate,
  competent forgery.

### Compatibility
Projects and archives created by earlier versions remain fully readable under 1.2.0, and none of
the checks above are retroactive accusations of tampering:
- An operation log written before this release has no `entry_hash` on any entry. It is reported
  as **`not_chained`**, never as `broken` — that status exists specifically so a pre-chain
  history is not misread as evidence of corruption.
- A **`format_version` 1** archive imports normally, without project-level hash verification
  (`project_integrity_verified` is `False` rather than an error). Asset-level SHA-256 checking,
  present since 1.0.x, is unchanged.
- An asset imported before this release has no recorded saturation assessment. It is reported as
  **"not assessed,"** never as "clean" — the distinction matters because a genuinely clean
  assessment and the absence of one look identical unless the report says which it is.

### Provenance
- Operation vocabulary extended from 35 to 37 verbs. New: `source_asset_exported`,
  `saturation_assessed`.

## [1.1.0] — 2026-09-02

### Added
- **Legend export zone** — an optional second selection rectangle in the Original Image tab
  (blue, dashed), using the same sizing and handle mechanism as the crop rectangle. It defines
  a region of the original image to export with the panel legend drawn above it, reusing the
  same legend renderer as the Figure tab. Off by default each session; once drawn, the zone's
  geometry, marker visibility, and marker side are saved per blot. A new
  "Export Zone + Legend" action writes a 2x-scale PNG. The legend aligns to the figure crop
  box rather than the drawn zone, so captions land on the correct lanes regardless of how the
  zone is sized; the exported region is automatically expanded to always contain the full crop
  box.
- **MW markers on the legend-zone export** — molecular-weight ticks and labels are drawn on the
  exported zone, reusing the blot's existing overlay-ladder assignments and calibration. Every
  assigned band is drawn regardless of the figure's own curation (`show_in_final` and
  "only highlighted" are not applied to this export), with a per-zone left/right side toggle.
  NIR per-channel band filtering still applies, since a band tagged to another channel is not
  calibrated for the displayed image.
- **Resizable Original Image tab** — a draggable splitter between the control area and the
  image canvas.
- **Collapsible Display section** — the Display frame in the Original Image tab folds to a
  header, freeing vertical space for the canvas.
- **CI archive verification step** — unpacks the finished macOS archive and fails the build if
  symbolic links were lost or if `codesign` reports an ambiguous bundle format.

### Fixed
- **macOS application bundle corruption during CI packaging** — the archiving step used `zip`,
  which dereferences symbolic links and flattened the bundled Qt framework structures, causing
  macOS Gatekeeper to reject the application at launch despite it being correctly signed,
  notarized and stapled. The archive is now created with `ditto`, which preserves symbolic links.

### Changed
- **Original Image tab layout** — controls reorganised into three themed rows (blot identity and
  channel selector; export controls; image transforms and blot metadata) separated by vertical
  dividers, resolving button clipping at default window widths. The pan/zoom hint moved from the
  toolbar to a canvas tooltip.
- **Home tab "Open Project"** now switches to the Library tab instead of opening a file dialog.
  The toolbar's "Open Project…" action still opens the dialog, which remains the way to open
  projects stored outside the workspace or projects that have been archived.
- **macOS download size** — reduced from approximately 200 MB to approximately 50 MB, as a
  consequence of the archiving fix (the previous method stored every framework binary twice).

### Provenance
- Operation vocabulary extended from 28 to 31 verbs. New: `legend_zone_changed`,
  `legend_zone_markers_changed`, `legend_zone_side_changed`. Consumers of `.pbarchive`
  operation logs should be aware of the additions.
- `legend_zone_changed` records the zone geometry (`x`, `y`, `w`, `h`) in `new_value`.

### Compatibility
- `Blot.legend_zone` is a new optional field. Existing `project.json` files load unchanged.
  Projects saved by 1.1.0 remain loadable by 1.0.x, which ignores the unknown field — but note
  that re-saving such a project under 1.0.x will discard the legend zone.

## [1.0.4] — 2026-06-03

### Added
- **Asymmetric legend grouping** — legend cells can be grouped via per-cell group numbers;
  contiguous same-group cells (≥ 2) draw an underline with the group label centred over
  the span. Supports mixed group sizes and ungrouped singletons. Replaces the old
  all-or-nothing per-row underline flag.
- **Levels histogram** — live pixel-intensity histogram in the Original Image tab alongside
  the levels sliders, with log/linear scale toggle, adaptive x-axis zoom to the gate
  window, draggable gate lines linked to the sliders, and 1024 bins. Sliders relabeled
  "Min"/"Max" (from "Black"/"White") for correctness under inversion.
- **Gamma integrity flag** — non-default gamma is flagged in the integrity report
  (per-blot and per-NIR-channel) and shown as a live amber badge in the UI, with a
  note that gamma adjustment must be disclosed per journal image-integrity guidelines
  (Nature, JCB).
- **Blot display name** — blots can be given a cosmetic display label; the original
  filename is preserved in the integrity report and tooltip. Rename is logged as an
  operation.
- **Typhoon `.inf` sidecar capture** — on NIR Typhoon import, the sibling `.inf` sidecar
  is parsed and key acquisition fields (scale type, scan mode, PMT/laser settings,
  corrections) are stored per-asset and surfaced in the integrity report (scale type
  shown prominently).
- **Saved-dropdown-entries manager** — Preferences tab includes a manager to delete,
  rename, and reorder entries in the legend / protein-label / antibody-name autocomplete
  histories.
- **Library tab** — the project list moved from Preferences into its own "Library" tab
  (immediately after Home). Tab order reworked to
  Home → Library → Figure → Original Image → Legend → Preferences → About.
- **PyPI metadata** — `pyproject.toml` now includes `authors`, `keywords`, `classifiers`,
  and `[project.urls]` for a complete PyPI page.

### Fixed
- **Windows ellipsis truncation** — legend and blot dropdown popups no longer truncate
  long filenames with an ellipsis on Windows.

### Removed
- **`scikit-image` dependency** — declared in `pyproject.toml` but never imported; removed.
- **Per-row "Underline" checkbox** — dead checkbox removed from the legend row editor;
  rendering is now driven entirely by `cell_groups`. `LegendRow.underline` is retained
  in the model for backward compatibility with existing `project.json` files.

### Documentation
- Added `CONTRIBUTING.md` and `docs/ARCHITECTURE.md`.
- `Roadmap.md` moved from the package directory to the repository root (no longer
  shipped in the wheel).
- Legacy `HeaderBlock`, `Group`, `ConditionRow`, and `SpanRow` structures documented
  as retained-for-compat in `models.py`.

### Internal
- Dead imports (`load_image_uint16`, duplicate `QFrame`, duplicate `typing` import)
  and unused locals (`protein_w`, `crop_h_scene`) cleaned up.

---

## [1.0.3] — 2026-05-21

### Added
- **8-bit TIFF support** — legacy 8-bit images (grayscale, palette `P`,
  and RGB modes) are now accepted at all import entry points. A mandatory
  acknowledgement dialog fires on import. Bit depth is recorded in the
  integrity report (with amber highlighting in HTML) and flagged at export.
  `levels_white` is automatically set to 255 for 8-bit sources.
- **JPEG rejection** — JPEG files are hard-rejected at import with a
  scientific explanation (lossy compression, DCT artefacts, unquantifiable
  prior processing). File filter updated to exclude .jpg/.jpeg.
- **`load_image_as_uint16()`** — permissive image loader in `image_utils.py`
  accepting 16-bit and 8-bit sources (L, P, RGB, RGBA modes). The strict
  `load_image_uint16()` is unchanged.
- **`is_jpeg()` and `get_bit_depth()`** helper functions in `image_utils.py`.
- **Inkscape-style crop handles** — `CropRectItem` now has separate visual
  (8 px) and hit (20 px) zones. 4 corner handles resize both axes; 4 edge
  handles resize one axis. Cursor changes per zone.
- **Project archiving** — projects can be soft-hidden from the library
  without deletion. `ProjectMeta.is_archived` flag (default `False`,
  backward compatible). Archive manager dialog (two-column active/archived
  view). Right-click Archive action on library rows.
  `Workspace.set_project_archived()` method.
- **Editable levels fields** — Black and White value fields are now
  `QLineEdit` (type a value and press Enter/Tab). Dynamic range adapts to
  source bit depth: 0–255 for 8-bit, 0–65535 for 16-bit.
- **`Pillow>=10.0`** added as explicit dependency in `pyproject.toml`
  (was previously an undeclared transitive dependency).

### Fixed
- Version string in Home tab title and About tab now read dynamically from
  installed package metadata via `importlib.metadata`, eliminating stale
  hardcoded version strings.
- `create_new_project()` default `app_version` parameter updated from the
  stale `"0.1.0"` to the current `__version__` at runtime.
- Levels slider range and edit field validator now update correctly
  immediately after importing a new blot, not only when switching blots.

### Tests
- Added `tests/test_8bit_import.py` (17 tests covering JPEG detection,
  bit-depth detection, palette/RGB mode loading, levels range, integrity
  report flagging)
- Added `tests/test_crop_rect_item.py` (12 test functions, 36 parametrized
  cases covering hit tolerance, MOVE/NONE zones, resize math)
- Total: 210 tests pass, 2 skipped (LI-COR Odyssey pending sample file)

---

## [1.0.2] — 2026-05-12

### Added
- NIR fluorescence support (Cytiva Typhoon dual-channel import)
- Per-channel display, crop, and annotation for NIR blots
- Show 685 / Show 785 per-band checkboxes in marker set presets
- Library archive export/import (`.pbarchive` format)
- Integrity report HTML export with SHA-256 provenance

---

## [1.0.1] — 2026-04-xx

### Added
- Initial public release
- ECL western blot figure assembly
- 16-bit TIFF pipeline
- Protein ladder overlay with kDa annotation
- PNG, PDF, SVG, TIFF export
- Operation log and integrity report
