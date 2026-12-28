# Lab book tab

The **Lab book** tab, after **Legend**, holds what the figure needs to be
reproducible: how each gel was loaded, what each blot or NIR channel was
probed and imaged with, the antibodies and methods behind it, dated
notes, and attachments (gel photos, Ponceau stains, protocols). It is the digital version of writing on
the film. It is not a full electronic lab notebook, and it never changes the
figure.

Every change you make here is recorded in the project's operation log and
saved at once. The lab book is stored in the project, so it travels with it in
a `.pbarchive`.

## Gels

One loading plan per gel: what went in each lane. Several blots can come from
one gel (a cut membrane, stripping and reprobing).

- **New gel** adds a plan with 10 lanes, whose categories are the left labels
  of the Legend tab's rows, in order (blank and repeated labels skipped); with
  no legend rows it starts with none, and a hint above the lane fields says
  so. **Rename…** and **Remove…** act on the gel shown. A gel cannot be removed while a blot, a channel or a note
  points to it: the message names them.
- **Gel preset** is one of the project's method presets of kind *Gel* (for
  example "4–12 % Bis-Tris"), added under **Antibodies & methods**.
- **Lanes** sets the number of lanes (1 to 50). Removing lanes that hold
  something asks first; it is refused while a blot's lane range would end past
  the last lane.
- **Edit categories…** adjusts the columns of the plan, which are the legend's
  row labels (for example *siRNA*, *Treatment*), picked from the same menu
  list as the Legend tab. **Rename…** keeps the lanes' values; **Remove…**
  asks first, listing the lanes that hold a value; moving a category up or
  down keeps its values.

The drawing shows the wells, with each lane's sample (or its values), ladder
lanes with marks and empty lanes hatched. Under the wells, a bracket for each
blot or channel linked to the gel shows its lanes; drag a bracket's end to
change them.

Click a lane to edit it below the drawing; **Shift**-click (or
**Shift+←/→**) selects a run of lanes, and **Fill down** copies one field of
the first selected lane to the others in one step. For each lane:

| Field | What to enter |
|---|---|
| **Sample** | What was loaded, picked from the legend's menu list or typed (it is then added to the list). It is printed on original-data pages and exports: for patient samples, use codes. |
| One field per category | The lane's value, picked from the legend's menu list or typed (it is then added to the list) |
| **Volume (µL)**, **Protein (µg)** | Numbers of 0 or more; protein is optional. Anything else stays outlined in red and is not saved until corrected. |
| **Ladder**, marker set | A ladder lane and its marker set. When every linked blot uses the same ladder marker set, it is chosen for you. |
| **Note** | Short, e.g. *empty*, *omitted* |

A lane's **Note** is included in the integrity report and the log, like
the sample; for private remarks, use a [lab-book note](#lab-book-notes). Lane notes
never appear on original-data pages, READMEs or journal instructions.

If a ladder lane's marker set differs from the ladder or overlay ladder of a
linked blot, a warning says so; nothing is changed on either side. The plan
never changes the figure or the legend.

## Blots & channels

The list on the left has one row per ECL blot and one per NIR channel, in the
order of the panel; rows not in the figure say so. Blots with the same name
of one kind (ECL, or NIR) are numbered by their place in the panel ("Blot 1 · Protein",
"Blot 2 · Protein", "Blot 3 · Protein · ch0"). Select a row to describe it:

| Field | What to enter |
|---|---|
| **Primary antibody**, **Secondary antibody** | One of the project's antibodies (see below), or **From library…** to copy one from your library |
| **Primary dilution**, **Secondary dilution** | e.g. `1:1000` |
| **Incubation** | e.g. `overnight, 4 °C` |
| **Amount loaded** | e.g. `20 µg per lane` |
| **Blocking**, **Transfer**, **Imaging** | One of the project's method presets of that kind |
| **Imaging note** | Anything about the acquisition the file does not record |

Above the fields, **Gel** and **Lanes** link the blot or channel to a loading
plan and to the gel lanes its figure crop shows (for example lanes 2–9).
When you pick a gel, the lanes are set to match the legend: lanes 1 to N if
the gel has the legend's N lanes, else as many as both have. If the range
covers a different number of lanes than the legend, a warning says so.

For a NIR channel, a new link applies to **All channels of this blot** unless
you choose **This channel only**. A channel without its own link shows its
blot's as inherited (changes there apply to every channel); **Set for this
channel** gives it its own, starting as a copy of the blot's, which you can then
edit (a channel can have its own crop, so its own lanes) without changing the
blot's link or the other channels. **Use the blot's link** removes the
channel's own link, and the channel inherits the blot's again.

When a blot or channel is linked to a plan, **Amount loaded** shows the
plan's amounts for its lanes (for example "20 µg, lanes 2–9") instead of the
text field. What you typed before is kept, and comes back if you remove the
link.

Below the fields, **Acquisition** shows what the image file itself records
(instrument, exposure, …), read-only.

When you choose a primary antibody for a blot or channel that has no antibody
name yet, PysternBlot offers to use the antibody's name. Nothing changes
unless you accept.

If a blot or channel is removed from the project, its record is kept and shown
greyed as **missing**: nothing in the lab book is deleted silently.

A row marked **conflict: 2 records** (or **conflict: 2 gel links**) has two
records for the same blot or channel, which only an edited `project.json` can produce. PysternBlot does
not choose between them: the row cannot be edited, and the panel lists what
each record says. Click **Remove a record…** and choose the one to remove;
the removal is recorded in the log. The integrity report lists the conflict
until it is resolved.

### Plan and legend

Under the link, a line compares the plan with the Legend tab for the linked
lanes: **Matches the legend**, **Differs from the legend in lanes 3, 5
(siRNA)**, or, when the range covers another number of lanes than the
legend, **The figure shows 8 lanes, the range covers 7**. Each category of
the plan (and **Sample**, the lanes' samples) is compared with one legend
row:

1. the row you picked in an earlier fill, while it is still there and has
   one cell per lane;
2. else the row of the same name (spaces and capitals in the name do not
   matter);
3. else, for the first category still without a row, the row that sets the
   figure's lanes, if it has no left label and no other category uses it.

Other rows, such as titles, are ignored, and a labelled row is used only by
its own name or by your pick. A category (or, when the plan names samples,
Sample) without a row is listed as such and does not count as a difference.
A second line names the row each category is compared with, for example
"Rows compared: siRNA: lower row 1 “siRNA”; Sample: upper row 2
(unlabelled)", with "(stored choice)" for a row you picked. If a row you
picked is gone, the line adds "Stored row no longer matches for …, using
defaults." When every legend cell compared is empty, the line reads
"Legend empty in lanes 3–8 (Sample): fill it from the loading plan?"
instead. **Show differences** repeats the rows compared and lists the
differences, lane by lane.

Lanes are matched from the left: legend lane 1 is the range's first gel
lane, legend lane 2 the next, and so on, for as many lanes as both have.
When the counts differ, the lanes beyond that are neither compared nor
changed by a fill, and the preview says so in amber.

Two buttons copy one way or the other. Neither runs by itself, and each
shows a preview first: per category a checkbox, the row it uses, and old →
new for that row. The row starts as the one the comparison uses; you can
pick another. Two categories cannot use the same row (OK says which). OK
is disabled while no line is ticked.

- **Fill legend from loading plan…**: **Write to** lists every legend row
  with one cell per lane ("Upper row 2 (unlabelled), lane row", "Lower row 1
  “siRNA”"; "(stored choice)" for a row you picked), plus **New row above
  the blots** and **New row below the blots**. A category with no row
  starts on a new row above the blots, inserted just above the row that
  sets the lanes, so the figure's lanes do not change; an empty legend gets
  rows above the blots. A new row below the blots in a legend with rows
  above only would move the lanes to it, which the preview says in amber.
  Left labels are never changed (they print in the figure); a new row is
  named after its category. A row whose cells are grouped over several
  lanes is offered unticked: filling gives it one cell per lane. **Sample**
  is ticked when it is the only line, or when it writes the unlabelled row
  that sets the lanes, and unticked when a category is ticked. The preview also lists the other linked blots that
  would then differ from their own plan. The figure updates at once, and
  the legend stays editable.
- **Fill loading plan from legend…**: **Read from** lists the same legend
  rows; it writes the plan's lanes for the range only. Legend rows the plan
  does not have are offered, unticked, as new categories.

When you pick a row other than the one the comparison would use, the
choice is kept with the gel link, so later comparisons follow it. Each fill
is one entry in the operation log, plus one for a kept choice, saved
together. In read-only mode both buttons
are disabled, and the comparison is still shown. When the plan differs from
the legend (or covers another number of lanes), the Legend tab shows
"Differs from the loading plan of Gel 1 (lanes 2–9)" (or, when the legend
cells are empty, "Legend not filled from the loading plan of Gel 1 (lanes
3–8)") with a **Lab book ▸** button that opens the row.

### On original-data pages

A link also lets the Blot transparency and journal exports print the
loading order under each linked row's membrane: the figure's lanes, or the
gel lanes not in the figure marked X, or every lane of the gel (see
[Lane labels on the pages](figure.md#lane-labels-on-the-pages)). A NIR
channel without its own link uses its blot's. Lanes are named by their
sample, else by their category values, then the protein (µg) and volume
(µL) loaded; a ladder lane reads "ladder", a lane with nothing filled in
"empty". The values come from the integrity report written with the export.
Lane notes and Notes never appear on the pages.

## Antibodies & methods

This page lists the project's own antibodies and method presets. They are
copies: a project never depends on your library, so it stays complete when
shared.

| Button | Action |
|---|---|
| **New antibody**, **New method** | A blank record in this project |
| **From library…** | Copy one library entry into this project (only that entry) |
| **Save to library** | Copy the selected record into your library (the project does not change) |
| **Update from library…** | Show what differs from the library entry it was copied from, and apply it if you confirm |
| **Remove** | Remove the record; refused while a blot or channel uses it |

The **Library** column says **library entry changed** when the library entry
a record was copied from has changed since, and **not in library** when that
entry was deleted. Nothing is updated automatically.

The **RRID** field is checked as you type: an antibody RRID looks like
`RRID:AB_2533977` (typing `ab_2533977` is enough; it is completed when you
leave the field). Text that does not look like an RRID is kept as you typed it
and outlined in red. The format is checked; nothing is looked up online.

(lab-book-notes)=
## Notes

Notes are what you would write on the film or in your notebook: "membrane
stripped and reprobed", "exposure 2 min, lane 4 overloaded". The list shows
the newest note first, with its experiment date, its author(s) and what it is
linked to.

To write a note:

1. Enter the **Experiment date** (`YYYY-MM-DD`), or click **Today**. It
   starts empty on purpose: notes are often written days after the
   experiment, and the date is part of what is recorded.
2. Choose a **Link** (a blot, a NIR channel, or a gel) if the note is about
   one.
3. Type the text and click **Add note**.

The line under the text shows the author that will be stored with the note,
taken from **Preferences → Lab book library → Note author** (see
[Preferences](preferences.md)). It is plain text that anyone can type: it
records who says they wrote the note, not who did.

A note is never changed once written:

- **Correct…** puts the note back in the composer. **Save correction** adds a
  new version; the list then shows **v2, corrects v1** and the date of the
  correction. The author of each version is the one set when it was written,
  so a correction by a colleague keeps both names.
- **Withdraw…** adds a version with no text. The note stays in the list,
  struck through.
- **History** shows every version, oldest first, read-only, each with its
  date, author and the start of its SHA-256 fingerprint.

Text is shown exactly as typed (Markdown or HTML is not rendered, and nothing
in a note can load an image or open a link).

The line under the list checks the notes against the project's operation log,
for example **Notes verified: 7 versions, chain ok**. If a note was changed
outside PysternBlot, for example by editing `project.json`, it says which one;
nothing is repaired. Dates come from this computer's clock, so the record is
tamper-evident, not tamper-proof. The integrity report lists each version's
date, author and fingerprint, never the text.

(lab-book-attachments)=
## Attachments

Attachments are files that document the experiment without being figure
data: a phone photo of the gel or the membrane, a Ponceau stain, a protocol.
They are kept with the lab book, and they are **never a blot source**: they
never appear in the figure or on the Original Image tab, and dropping one on
the Figure tab does nothing.

**JPEG is not accepted as a blot source; add it to the Lab book as an
attachment.** This is the only place a JPEG (or a TIFF whose pixels are
JPEG-compressed) can go. Even if the same file were also registered as an
image source, for example by editing `project.json`, a JPEG attachment is
refused as a blot, NIR channel or overlay, and such a project is not opened.

To add files, click **Add files…**:

- Accepted: JPEG, PNG, TIFF (including JPEG-compressed TIFF) and PDF; the
  type is read from the file's contents, not its name. HEIC photos are
  refused ("HEIC is not supported; export the photo as JPEG or PNG."), as
  is any other kind of file.
- Files above 50 MB get a warning (they make archives and lab book file
  exports larger); above 512 MiB, the largest file a `.pbarchive` can carry,
  they are refused.
- Choose a **Kind** (Photo, Ponceau, Protocol or Other) and, if you like,
  **Links** to blots, NIR channels or gels. **Edit…** changes both later.
- The same file cannot be attached twice.

Files are stored **byte for byte**, under their SHA-256 in the workspace's
`assets/` folder, exactly like image sources, and travel with the project in
a `.pbarchive`, where their hash is checked on import.

```{note}
Nothing is removed from an attached file. If a photo records where it was
taken (an EXIF GPS position, common for phone photos), the Add dialog says
so: the position stays in the file and travels with archives and lab book
file exports. To share a project without it, remove the position from the
photo before adding it (most photo apps can).
```

**View** opens an image read-only, as stored: zoom in, zoom out, fit and the
mouse wheel, with no crop, levels or rotation (a 16-bit TIFF is shown at its
full range). **Open with system viewer** opens a copy in your usual app;
PDFs always open this way. These copies are temporary and deleted when
PysternBlot quits.

**Unlink…** removes an attachment from the lab book after asking. The change
is recorded in the log; the file stays in the workspace (stored files are
never deleted), and it can be attached again later. An attachment whose file
is not in the workspace (for example in a project copied without its
`assets/` folder) is listed with "file missing from workspace".

Every addition, change and unlinking is recorded in the project's log with
the attachment's name, type, kind, links and SHA-256 (never the file's
contents), and the integrity report lists each attachment with whether its
file is in the workspace.

```{important}
A project with attachments is saved in project format 3, which PysternBlot
1.5 and earlier refuse to open or import (they ask you to update). A project
without attachments is saved exactly as before; unlinking every attachment
makes it readable by those versions again.
```

(lab-book-exports)=
## Exports

The lab book's exports are in **Export…** (on the Figure or Original Image
tab), under **Methods and lab book**. Without a lab book they are shown but
disabled. Each export is refused while the project is open read-only, and
every file it writes is recorded in the project's log with its SHA-256.

- **Export Methods Table…** writes, into a folder you choose, a CSV (UTF-8,
  which Excel opens with µ, ° and accents intact) and a Word document with
  the same table. It covers only the blots and channels in the figure: one
  row per primary antibody, dilution and incubation used, with the figure
  rows using it (target, antibody, host, clonality and clone, conjugate,
  supplier, catalogue number, lot, RRID, dilution, incubation); then the
  secondary antibodies; then the blocking, transfer and imaging presets.
- **Export Experiment Sheet…** writes one PDF (A4 portrait) to print or
  keep: per gel, its plan drawn as in the Gels page, the lane table, the
  blots and channels from that gel with their lanes and Methods data; then
  blots without a gel and the method presets; then the attachments (name,
  kind, type, SHA-256 and links; "file missing from workspace" for one not in
  the workspace; files are listed, never reproduced). **Include notes** (off by
  default) adds the latest version of each note, with its experiment date,
  author (not verified) and when it was written. Times on the sheet are
  local, with their offset from UTC, for example "2026-12-18 16:40
  (UTC+01:00)". Notes are never part of journal exports.
- **Export Lab Book Files…** writes the whole lab book in open formats, to
  keep or read without PysternBlot: `lab_book.json` (as stored in the
  project), one Markdown file per note version
  (`entries/<experiment date>_<note>_v<n>.md`, "undated" without a date;
  header lines, then the text), `antibodies.csv`, one CSV per gel
  (`gels/<gel name>.csv`), and each attachment byte for byte
  (`attachments/<SHA-256>.<ext>`; one missing from the workspace is skipped
  and named in the message). The files go into a `notebook` folder inside the
  folder you choose. If that already holds files, the export proposes a new
  folder, such as `notebook_2026-12-18_1640`: two exports are never mixed,
  and nothing is deleted or overwritten. Importing these files is not
  supported.

## Read-only

When the project is open read-only (for example while another PysternBlot
edits it), the fields cannot be changed and no note can be added, corrected
or withdrawn, and no attachment can be added, edited or unlinked;
**History**, **View** and **Open with system viewer** still work. If an edit could not be saved, for
example because another window took over the project while you were typing,
the change is not kept: the tab shows only what is saved in the project. The
field keeps your text with an amber outline (**Not saved: the project is
read-only**) so you can copy it; it shows the saved value again the next time
you open the tab. A note, correction or withdrawal that could not be saved is
not added to the list; the text stays in the composer, outlined the same way,
until you clear it. **Save to library** still works: it
changes only your library.

## The library

Your antibodies and method presets for every project are kept in
**Preferences → Lab book library** (see [Preferences](preferences.md)).
