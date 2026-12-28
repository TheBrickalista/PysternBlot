# The .pbarchive format

A `.pbarchive` is Pystern Blot's portable project format — a single file that
bundles everything needed to reproduce, verify, and continue working on a figure.
It is how projects are backed up, shared with collaborators, and submitted
alongside a manuscript.

## What it contains

A `.pbarchive` packages the complete provenance bundle for one or more projects:

- The **original source images**, byte-for-byte as imported
- The **lab-book attachments** (gel photos, Ponceau stains, protocols),
  byte-for-byte, under their SHA-256 like the source images
- The **operation log** — every adjustment, crop, annotation, and export event
- A **manifest** listing the archived projects and assets with their SHA-256 hashes
- Project structure and metadata — names, panel order, legend layout, ladder
  presets

Because the originals travel inside the archive, a recipient does not need access
to the original instrument files or the lab's storage. The archive is
self-contained.

## Checksum verification on import

Every source image in a `.pbarchive` carries the SHA-256 hash that was recorded
when it was first imported. When an archive is opened, Pystern Blot recomputes
those hashes and verifies them against the stored values. A mismatch indicates
the file was altered or corrupted after the archive was created, and is surfaced
rather than passed over silently. This makes the archive not just portable but
*verifiable* — the chain of custody is checked, not merely asserted.

Since `format_version` 2, the manifest also records the SHA-256 of each
project's serialised `project.json` — the state that carries the operation
log described in [Provenance and integrity](provenance.md). That hash is
computed from the exact bytes written into the archive, so it can never
describe content that was never actually produced. On import, each
`project.json` is hashed before it is parsed, before it is validated, and
before the `imported_from_archive` operation-log entry is appended — the
manifest hash always describes the archive's own contents, never the result
of importing it. A mismatch skips that project entirely and is reported;
nothing is written for it. `project_integrity_verified` in the import result
is `True` only when every project's hash checked out. A `format_version` 1
archive — from before this check existed — still imports normally, with
asset-level verification unchanged but no project-level guarantee; the import
result reflects this rather than treating it as an error.

The project's lab book (notes, loading plans, Methods records) is stored
inside `project.json`, so this hash binds it as well: a changed note makes the
project fail this check, and if the manifest was rewritten to match, the note
is still reported `changed` against the hash its log entry recorded (see
[the lab book](provenance.md#lab-book)).

Lab-book attachments are archived as assets
(`pbarchive/assets/<sha256>/original.<ext>`, listed in the manifest's
`asset_sha256s`) and verified on import like every asset: a changed
attachment fails its hash check and is not imported. A project whose
attachment file is missing from the workspace cannot be archived.

The archive's `format_version` is separate from each project's own
`project.format_version`. A project saved by a newer PysternBlot, in a project
format this version doesn't know, is skipped on import and reported, so it is
never re-saved in a form that would drop what it doesn't understand. A project
with lab-book attachments is project format 3, so PysternBlot 1.5 and earlier
skip it (its asset files, stored under their hash, may still be copied; no
project refers to them). Project
edit locks (`.lock`) are never written into an archive.

Because a `.pbarchive` is exchanged between labs by design, it is untrusted
input in the ordinary case, not the exceptional one. Import additionally
validates every archive member's path — rejecting absolute paths, backslash
separators, and `.`/`..` components — and restricts every path component
(asset hash, project id, filename) to a safe character set, with destination
paths resolved and checked against the workspace root as defence in depth. A
project whose `project.json` declares an id different from the archive path
it was stored under is rejected outright, since the file that actually writes
project data trusts the JSON payload's own id. Decompression is bounded too:
per-member and total uncompressed size, member count, and (for binary assets)
compression ratio are all capped, so a small malicious archive cannot be
crafted to exhaust memory on import. A rejected member is never written and
is reported rather than silently dropped.

## Why JSON, not a database

The `.pbarchive` format is built on human-readable JSON rather than a binary
database. This is a deliberate choice aligned with the tool's purpose:

- **Transparency.** An integrity tool whose own records are opaque would
  undermine its point. JSON can be opened and read by anyone, with no special
  software, now or in the future.
- **Longevity.** A plain-text structure is far more likely to remain readable
  decades from now than a proprietary binary format — which matters for a record
  meant to outlive the project that created it.
- **Portability.** The format moves cleanly across machines and operating
  systems, and plays well with version control and archival systems.

The access pattern also fits JSON well: work is *project-centric* rather than
query-centric, and the data within any one project is bounded in size. A database
would add complexity without a corresponding benefit at this scale. (Should that
change for very large workspaces, a migration path to indexed storage is
well-defined — but it is not needed for the format's intended use.)

## Using archives

Archives are created and opened from the toolbar:

- **Export Library…** bundles selected projects into a
  `PysternBlot_export_YYYYMMDD.pbarchive` file.
- **Import Library…** opens a received archive, verifying checksums as it loads.

See the [Quickstart](../quickstart.md) for a step-by-step archive-and-share
walkthrough, and [Provenance and integrity](provenance.md) for how the hashes
inside an archive are generated and what they guarantee.
