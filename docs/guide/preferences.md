# Preferences tab

The **Preferences** tab manages reusable settings that apply across projects:
protein ladder presets and the saved autocomplete entries used in dropdowns.

## Protein ladder presets

A ladder preset is a named set of molecular-weight marker bands that can be
overlaid on any blot from the [Original Image tab](original-image.md).

Preset management:

| Control | Function |
|---|---|
| **Preset** | Select an existing ladder preset |
| **New** | Create a new empty preset |
| **Duplicate** | Copy the selected preset |
| **Delete** | Remove the selected preset |
| **Save** | Save edits to the current preset |

Each preset's bands are edited in a table with these columns:

| Column | Meaning |
|---|---|
| **kDa** | Marker molecular weight |
| **Label** | Text shown for the band |
| **Visible** | Whether the band is shown |
| **Highlight** | Flags the band for the "Only highlighted" overlay option |
| **685 / 700** | Restrict the band to the Typhoon 685 nm channel or the LI-COR 700 channel |
| **785 / 800** | Restrict the band to the Typhoon 785 nm channel or the LI-COR 800 channel |

Leaving both **685 / 700** and **785 / 800** unchecked shows the band on all
channels. LI-COR channels other than 700 and 800 always show every band. Below the table, **Add band** and **Remove selected band** edit the
list of bands.

## Saved dropdown entries

Pystern Blot remembers text you enter in legend and annotation fields so it can
offer it as autocomplete elsewhere. This section manages those remembered values.

The **History** dropdown selects which list to manage:

- **Legend text**
- **Protein labels**
- **Antibody names**

The entries appear in a reorderable list. Controls:

| Control | Function |
|---|---|
| **Delete selected** | Remove the selected entry |
| **Rename selected** | Rename the selected entry |
| **Move up** / **Move down** | Reorder entries |

Entries can also be reordered by dragging. Changes save immediately.

## Lab book library

Next to the saved dropdown entries, the **Lab book library** keeps the
antibodies and method presets (blocking, transfer, imaging, gel, other) you
use across projects. Choose **Antibodies** or **Method presets**, then an
entry:

| Button | Action |
|---|---|
| **New** | A new entry, named as you type |
| **Duplicate** | A copy of the selected entry |
| **Delete** | Remove the entry from the library; projects keep their own copies |
| **Save** | Save your changes to the selected entry |

Changes are kept until you click **Save**. If you switch to another entry,
create, duplicate or delete one, leave Preferences or quit with changes not
saved, PysternBlot asks whether to save them, discard them, or stay.

A project copies an entry when you use it in the [Lab book tab](lab-book.md);
editing the library never changes a project. The library is stored in
`presets/lab_library.json` in your workspace. If that file cannot be read, the
library shows why and is not edited (or overwritten) until the file is fixed
or removed.

## Note author

Under the library, **Note author** is the name or initials stored with each
note you write in the [Lab book tab](lab-book.md). It is saved as soon as you
leave the field, for your user account on this computer only (not in the
workspace or a project). Leave it blank to write notes without an author.

It is plain text, not verified: it records who says they wrote the note, not
who did. Changing it never changes notes already written; a correction or
withdrawal stores the author set at that time.
