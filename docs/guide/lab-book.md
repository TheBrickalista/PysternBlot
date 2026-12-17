# Lab book tab

The **Lab book** tab, after **Legend**, holds what the figure needs to be
reproducible: what each blot or NIR channel was probed and imaged with, the
antibodies and methods behind it, and dated notes. It is the digital version of writing on
the film. It is not a full electronic lab notebook, and it never changes the
figure.

Every change you make here is recorded in the project's operation log and
saved at once. The lab book is stored in the project, so it travels with it in
a `.pbarchive`.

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

Below the fields, **Acquisition** shows what the image file itself records
(instrument, exposure, …), read-only.

When you choose a primary antibody for a blot or channel that has no antibody
name yet, PysternBlot offers to use the antibody's name. Nothing changes
unless you accept.

If a blot or channel is removed from the project, its record is kept and shown
greyed as **missing**: nothing in the lab book is deleted silently.

A row marked **conflict: 2 records** has two records for the same blot or
channel, which only an edited `project.json` can produce. PysternBlot does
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
