# Lab book tab

The **Lab book** tab, after **Legend**, holds what the figure needs to be
reproducible: how each gel was loaded, what each blot or NIR channel was
probed and imaged with, the antibodies and methods behind it, and dated
notes. It is the digital version of writing on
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

If a ladder lane's marker set differs from the ladder or overlay ladder of a
linked blot, a warning says so; nothing is changed on either side. The plan
never changes the figure or the legend.

## Blots & channels

The list on the left has one row per ECL blot and one per NIR channel, in the
order of the panel; rows not in the figure say so. Select a row to describe it:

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

## Read-only

When the project is open read-only (for example while another PysternBlot
edits it), the fields cannot be changed and no note can be added, corrected
or withdrawn; **History** still works. If an edit could not be saved, for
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
