# Live link protocol (version 1)

The live link connects a running PysternBlot to Pyblication while a panel is
being edited:

- a **live preview**: PysternBlot rewrites a preview PDF of the panel shortly
  after every change, so Pyblication can show the figure as it is now;
- a **local socket**: Pyblication can ask for the state of the session and
  ask PysternBlot to **Keep this version**, the same action as the button,
  which writes the final PDF to the panel file and records it.

The live link is optional. Without its launch options PysternBlot works as
before. The Pyblication plugin announces it with `describe()["live_link"] == 1`
(the plugin protocol stays 1) and launches it with `open_project_live`.

This page is the contract. The implementation is `pysternblot/live_link.py`
(framing, messages, options; no Qt) and `pysternblot/ui/live_link.py` (the
server and the preview).

## Launch

```sh
pysternblot --project <project-id> \
            --export-to /abs/panels/blot.pdf \
            --preview-to /abs/preview/blot.pdf \
            --link <name> \
            [--canvas '<json>']
```

From the plugin:

```python
describe()["open_project_live"](
    project_id, project_path, export_to, provenance=None,
    *, preview_to, link, canvas=None)
```

`provenance` is accepted and ignored. `canvas` is a dict, passed on as compact
JSON. `open_project_live` raises `ValueError`, launching nothing, if
`preview_to` or `link` is empty or `canvas` is not a dict.
`open_project_send(project_id, project_path, export_to, provenance=None)` is
unchanged: it launches with `--export-to` only.

### Options

| Option | Value |
|---|---|
| `--project ID` | The project to open (required by every option below). |
| `--export-to PATH` | The panel file **Keep this version** writes. Absolute, ends in `.pdf`, its folder exists. |
| `--preview-to PATH` | The live preview file. Absolute, ends in `.pdf`, its folder exists, not the `--export-to` file. |
| `--link NAME` | The socket name: 1 to 64 of `A-Z a-z 0-9 . _ -`. |
| `--canvas JSON` | A canvas to ask for at launch (below). |

Rules:

- `--preview-to`, `--link` and `--canvas` need `--project` and a valid
  `--export-to`. Otherwise they are ignored.
- `--preview-to` and `--link` come together. One without the other, or
  either one invalid, and both are ignored: the live link is off, but
  **Keep this version** still works.
- Every ignored option is explained once, in a single dialog when the window
  opens (titled "Opened from Pyblication"), and on stderr.
- A `--canvas` that cannot be applied does not stop anything else. It is
  reported in the status bar, on stderr, and in `canvas_request` in replies
  (below).

### `--canvas`

```json
{"preset": "Nature double column",
 "page_width_mm": 183, "page_height_mm": 170,
 "panel_width_mm": 89, "panel_height_mm": null}
```

- All five keys are required. Any other key is refused.
- `preset` is the name of a preset in PysternBlot's journal catalog, or
  `null` for a custom page.
- With a preset, the page must be that preset's width × maximum height, to
  within 0.01 mm. The canvas then takes the catalog's rules (dpi, font range,
  minimum line), as the Canvas dialog does.
- `panel_height_mm` is `null` for a height that fits the content, or a
  number for a fixed height. Every size is in mm, from 10 to 2000.
- An unknown preset, a page that does not match its preset, a malformed value
  or a size out of range means the canvas is not applied.

When the project opens, PysternBlot compares the requested canvas with the
project's: the preset name, the page size and the panel size. The rules
stored with the project's canvas are not compared.

- If they differ, it asks once whether to use the requested canvas. **Yes**
  changes the canvas through the usual logged operation (`canvas_changed`,
  with the note "Requested by Pyblication at launch"). **No** keeps the
  project as it is.
- It does not ask if they match, in read-only mode, or when the project was
  not found.
- The question comes before the live link starts, so the first preview
  already has the accepted canvas.

## Live preview

- Every redraw of the figure restarts a 500 ms single-shot timer. Gestures
  such as dragging a slider redraw many times; the preview follows 500 ms
  after the last redraw. When the timer fires, the panel is written to
  `--preview-to`.
- **Same figure as Keep.** The preview uses the same layout and the same PDF
  writer as **Keep this version**: the exact panel size with a canvas, and
  lossless images. It is built from the crop previews already on screen and
  does not regenerate them. Keep regenerates them first.
- **Atomic.** The preview is written to `.<name>.part` in the same folder,
  flushed, then renamed over the preview file.
- **Not recorded.** The preview file belongs to PysternBlot: it is replaced
  without any check, nothing is logged, and the project is not saved.
- **Written:**
  - once at launch;
  - after every change that redraws the figure, including a canvas change and
    the release of a panel drag handle (not during the drag);
  - again when a client connects or reconnects.
- **Skipped** when nothing that the figure is drawn from has changed since the
  last preview, and the file is still there. "What the figure is drawn from"
  means:
  - the panel: style, blots, crops, display, labels, ladders, channels,
    layout, legend and canvas;
  - the asset records and the marker sets;
  - the contents of each crop preview.

  A Keep therefore never causes a redundant preview.
- **Only** while the project given with `--project` is the open project, and
  never in read-only mode.
- **Stopped** after the client disconnects, until a client connects again.
- A failure, such as a missing folder or an empty figure, goes to the status
  bar. There is no dialog.

The status bar shows the preview's state ("Live preview 14:02:11", "Live
preview stopped (Pyblication disconnected)", "Live preview off (read-only)").

## Socket

- **Transport.** A local socket named `NAME` (Qt `QLocalServer`): a Unix
  domain socket in the temporary folder on macOS and Linux, a named pipe on
  Windows. Access is restricted to the current user.
- **A name already in use.** Before listening, PysternBlot tries to connect
  to `NAME` (300 ms at most).
  - If a server answers (another PysternBlot, or any other program), it is
    left alone. PysternBlot reports "link name in use" in the status bar and
    on stderr, and runs without the socket. The live preview and **Keep this
    version** still work.
  - If nobody answers, a leftover socket file (for example after a crash) is
    removed, and PysternBlot listens again.
- **One client at a time.** A second client receives one error line (reason
  `busy`) and is disconnected. When a client leaves, a new one can connect on
  the same name.
- **Framing.** Messages are UTF-8 JSON objects, one per line, separated by
  `\n` (`\r\n` is accepted). Empty lines are ignored. A line longer than
  64 KiB (65 536 bytes) is answered with an error, and then the connection is
  closed.
- Every message carries `"v": 1`.

### Requests

```json
{"v": 1, "id": 1, "cmd": "ping"}
{"v": 1, "id": 2, "cmd": "status"}
{"v": 1, "id": 3, "cmd": "keep"}
```

`id` is an integer chosen by the client and echoed in the reply. Other keys
are ignored. Replies to different requests may come in a different order: a
`keep` that waits for the 8-bit warning is answered after the requests sent
after it.

### Replies

Success:

```json
{"v": 1, "id": 1, "ok": true}
```

Failure:

```json
{"v": 1, "id": 3, "ok": false, "reason": "refused", "detail": "…"}
```

`reason` is one of:

| reason | when |
|---|---|
| `read_only` | the project is open read-only |
| `refused` | the `--export-to` file exists and is not an export of this project (checked before writing and again just before the rename) |
| `busy` | a Keep is already in progress, any PysternBlot dialog is open (the 8-bit warning, the launch question, a file dialog, a message…), or (a second client) another client is connected |
| `cancelled` | the user cancelled the 8-bit warning |
| `error` | anything else, with a `detail`: the project given with `--project` is not the open project, a write error, an empty figure; also every invalid request |

Invalid requests get a reply with `reason: "error"`:

- an unknown `cmd` (`"unknown command 'x'"`);
- a `v` other than 1 (`"unsupported protocol version 2 (supported: 1)"`);
- a missing or non-integer `id` (`id` is `null` in the reply);
- a line that is not a JSON object in UTF-8 (`id` is `null` in the reply).

#### `ping`

`{"v": 1, "id": n, "ok": true}`

#### `status`

```json
{"v": 1, "id": 2, "ok": true,
 "app": "PysternBlot", "version": "1.3.0", "protocol": 1,
 "project_id": "proj_…", "project_open": true,
 "project_name": "Western blots", "read_only": false,
 "canvas": {"preset": "Nature double column",
            "page_width_mm": 183.0, "page_height_mm": 170.0},
 "panel": {"width_mm": 89.0, "height_mm": null,
           "height_mode": "fit", "computed_height_mm": 40.25},
 "export_to": "/abs/panels/blot.pdf",
 "preview_to": "/abs/preview/blot.pdf",
 "preview": {"sha256": "…", "written_utc": "2026-12-04T13:02:11+00:00"},
 "last_kept": {"sha256": "…", "path": "/abs/panels/blot.pdf",
               "timestamp_utc": "2026-12-04T13:01:40+00:00"},
 "keeping": false}
```

- `project_open`: the project given with `--project` is the open project.
  When it is false, `project_name`, `canvas` and `panel` are `null`.
- `canvas` and `panel`: as an export records them (the `canvas` and `panel`
  of the `export_generated` entry), or `null` without a canvas.
- `preview`: the last preview written, or `null` if none yet.
- `last_kept`: the last Keep of this session, or `null` if none yet.
- `keeping`: a Keep is in progress (for example while the 8-bit warning is
  open).
- `canvas_unrecognized`: only while the project's stored canvas has a shape
  this version does not recognise. It is the stored value, as exports record
  it.
- `canvas_request`: see below.

#### `keep`

The same action as the **Keep this version** button:

1. The final PDF goes to `--export-to`. Every crop preview is regenerated
   first. The write is atomic and replaces only a previous export of this
   project.
2. One `export_generated` entry is logged (`field: "final_pdf"`) with the
   file's SHA-256, and the project is saved.
3. The status bar confirms it, and "Kept HH:MM:SS · name · sha…" stays in the
   status bar until the next Keep.

```json
{"v": 1, "id": 3, "ok": true,
 "path": "/abs/panels/blot.pdf", "sha256": "…", "size": 128715,
 "canvas": {"preset": "Nature double column",
            "page_width_mm": 183.0, "page_height_mm": 170.0},
 "panel": {"width_mm": 89.0, "height_mm": null,
           "height_mode": "fit", "computed_height_mm": 40.25}}
```

- `canvas` and `panel` are exactly those of the `export_generated` entry just
  logged, or `null` without a canvas.
- If an image of the figure comes from an 8-bit source, PysternBlot raises its
  window and opens the 8-bit warning. It replies when the user answers:
  **Proceed** writes the file, **Cancel** gives `cancelled`.
- While the warning is open, `ping` and `status` are answered, and another
  `keep` gets `busy`.
- A `keep` sent while any PysternBlot dialog is open gets `busy`, with
  `"detail": "PysternBlot is showing a dialog; try again when it is closed."`
  (or "A Keep is already in progress." during a Keep). The client can tell
  the user that PysternBlot has a dialog open and try again later.
- No other dialog is shown for a Keep requested on the socket. A failure is
  reported in the reply and in the status bar.

### `canvas_request`

When a `--canvas` was given but could not be applied (unknown preset, page
that does not match its preset, malformed or out of range), every `status`
and `keep` reply, successful or not, carries:

```json
"canvas_request": {"ok": false, "detail": "Canvas requested by Pyblication not applied: …"}
```

It is absent otherwise. That includes the case where the canvas was valid and
the user answered the launch question, whether **Yes** or **No**. Compare
`canvas` in `status` with the request to see the outcome.

### Events

Sent by PysternBlot, without an `id`:

- `{"v": 1, "event": "closing"}`: PysternBlot is quitting. It is sent (flushed
  for up to 200 ms) before the connection closes.
- `{"v": 1, "event": "read_only"}`: the project is now read-only, for example
  because another PysternBlot took over editing it. It is also sent on
  connect if the project is already read-only. The preview stops, and `keep`
  then fails with `read_only`.

### When the client disconnects

PysternBlot stays open, and the preview stops. The status bar says
"Pyblication disconnected: the live preview stopped; Keep this version still
works". Reconnecting on the same name restarts the preview, and the first
preview after a reconnection is always written.

## Example session

```text
-> {"v":1,"id":1,"cmd":"ping"}
<- {"v":1,"id":1,"ok":true}
-> {"v":1,"id":2,"cmd":"keep"}
<- {"v":1,"id":2,"ok":true,"path":"/abs/panels/blot.pdf","sha256":"70d9…","size":128715,"canvas":null,"panel":null}
-> {"v":1,"id":3,"cmd":"jump"}
<- {"v":1,"id":3,"ok":false,"reason":"error","detail":"unknown command 'jump'"}
<- {"v":1,"event":"closing"}
```

`tools/live_link_probe.py`, in the repository but not in the package, plays
Pyblication's part for testing by hand. It creates a temporary workspace,
starts PysternBlot with the live link, and prints every message.
