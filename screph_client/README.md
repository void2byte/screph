# screph_client — Screph recognition server client

A program on a computer without Screph sends frames to a computer with Screph on
the same local network and receives the recognition result. The server evaluates
saved bindings, single methods with explicit parameters, template search and text.
A binding is a computer vision method with its parameters, saved for an element of
a Screph project.

The package lies in the root of the Screph repository and needs Python 3.11 or newer
and `numpy`:

```bash
# From a local copy of the repository
pip install ./screph_client

# From Git
pip install "git+<url>#subdirectory=screph_client"
```

You can also copy the directory into your program. Frame compression needs the
`zstandard` package: install it separately or with the `zstd` extra
(`pip install "./screph_client[zstd]"`).

## What is inside

| Module | Purpose |
| --- | --- |
| `contracts.py` | Limits, address and port validation, request signature, errors |
| `framing.py` | JSON header and `uint8` arrays, `raw` and `zstd` encodings, `freeze_frame`, `frame_digest` |
| `transport.py` | `SignedChannel`: one connection, signing, adjustment to the server clock |
| `recognition.py` | `RecognitionClient` and `with_reference_pixels` |
| `keys.py` | Shared key on a computer without Screph: a file protected by DPAPI for the current Windows user, or readable only by its owner on other systems |

## Key and connection check

1. On the computer with Screph, open "Computer vision settings", the section
   "OCR and Text Recognition", the "Recognition server" tab (after "RapidOCR" and "Tesseract").
   Enter the address and port of this computer, the addresses of the allowed clients
   and the projects as `name=full path`, separated by `;`. Create the key, copy it and
   start the server. The tab also shows the command that opens the port in Windows Firewall.
   After changing these settings or the key, restart the server.
2. On the computer with your program, store the same key in one of two ways:

   ```bash
   python -m screph_client.keys set --prompt
   python -m screph_client.keys set --from-file <file with the key>
   ```

   Run the command as the user who will run the program: on Windows another user
   cannot read the key. Delete the file with the key afterwards.
3. Check the key and the connection:

   ```bash
   python -m screph_client.keys status
   python -m screph_client 192.168.1.40 47631
   ```

   The last command prints one JSON line. With `"ok": true` it lists the published
   projects and the text backends; otherwise `error` gives the reason.

The key is never printed or sent over the network; the `keys` commands print only its short
fingerprint. Every request is signed with the key. Images and results are not encrypted,
so use the server only in a trusted local network.

## Example

```python
from screph_client import RecognitionClient, read_shared_key
from screph_client.framing import freeze_frame

client = RecognitionClient("192.168.1.40", 47631, read_shared_key())
snapshot = client.project("my-project", prepare=["element-id"])  # document and revision
document = snapshot.json()                                        # elements, geometry, bindings

frame = freeze_frame(frame_bgr)  # your BGR or gray uint8 array
row, = client.evaluate("my-project", snapshot.sha256, frame, [{"subject_id": "element-id"}])
if "error" in row:
    raise RuntimeError(row["error"])
found = [r["bbox_xyxy"] for r in row["source_regions"] if r["origin"] == "detection"]
```

`my-project` is the name from the server tab, `element-id` is the `id` of an element in the
project document.

## Methods

| Method of `RecognitionClient` | Result |
| --- | --- |
| `status()` | `backends` for text; in `recognition`: `projects`, frame `encodings`, `explicit_modes` |
| `project(name, prepare=(), revision=None)` | `ProjectSnapshot`: the current revision, or `revision` while the server holds it. The server prepares the elements listed in `prepare` in advance |
| `evaluate(name, revision, frame, jobs)` | Saved bindings on one frame: one row per job, 1 to 64 jobs |
| `evaluate_source_frame(name, revision, source_frame_ref, subject_ids)` | The same on a source image of the project, to check bindings before a run. No pixels are sent |
| `explicit(image, mode=..., params=...)` | One method with your parameters. `mode` is `Template-Match` or `GUI-Circular-Progress`. With `want_mask=True` the result also has `mask` |
| `match_template(image, template, threshold=.92, top_k=20, nms_iou=.25)` | Template search without scaling: `matches` and `best_score` |
| `read_text(image, backend=...)` | Text metrics. Take `backend` from `status()["backends"]`. Optional: `language`, `scale` (1 to 4), `preprocess` (`none`, `otsu`, `adaptive`), `conf_min` (0 to 100) |

Every method accepts `timeout_sec` from 1 to 300 s, `project` up to 900 s. The default is 5 s for
`status`, 600 s for `project`, 60 s for `evaluate_source_frame` and 30 s for the others.

### Frames and jobs

- A frame for `evaluate` is a BGR or gray `uint8` array of at most 16,777,216 pixels, without alpha.
- A job may contain `"crop": [x1, y1, x2, y2]`. The crop is evaluated as a standalone
  frame: the boxes in the result are counted from its top left corner.
- For a binding with the single method `Template-Match`, a job may contain
  `"search_hint": {"point": [x, y], "region": [x1, y1, x2, y2]}` or one of these keys. `point` is
  the expected center of the match: the search goes outward from it and stops near the first
  match, so farther matches are not reported. `region` limits the search area. Coordinates are integers; with `crop` they are also counted from its corner.
- A failed job returns a row with `error` and does not affect the others. Python steps saved
  in a project are never executed for a client: such a binding returns an error.
- After sending a frame, the client names it by SHA-256 for 20 s instead of sending the
  pixels again; it remembers up to four frames. If the server no longer holds the frame,
  `evaluate` sends it again automatically.
- For repeated calls, pass the same array returned by `freeze_frame`: its hash is then computed
  only once. Do not modify the frame after that.
- NumPy crops can be passed directly: only the selected pixels are sent.
- `RecognitionClient(..., frame_encoding="zstd")` compresses frames without loss. Both computers
  need `zstandard`; otherwise a request with pixels raises `RecognitionError`.

### Project revisions

- A revision pins the document for a run: publishing a new version of the project does not change
  the answers of a running program. To prepare more elements of the same document, pass
  `revision=snapshot.sha256` to `project`.
- `ProjectChanged` from `evaluate` means that the server no longer holds the revision and
  the published file is different or unavailable. The program decides whether to take the new
  document or stop.
- After a server restart, the program can continue with the same revision if the file is unchanged.
- The client keeps the last received document of each project. If the revision has not changed,
  `project()` returns that document without downloading it again.

### Reference images

`with_reference_pixels(params, pixels, parameter="template_path")` returns parameters for
`explicit` with a reference image. The pixels go together with the request. The server does not open
files by the client's paths: a path in `template_path` or `reference_path` is refused.
The constants `REFERENCE_PREFIX` and `REFERENCE_PIXELS_KEY` match
`screen_selector.cv.reference_assets` in Screph.

### Errors and timing

- `RecognitionUnavailable`: the server did not answer. There is no local recognition instead.
  The client does not repeat the request, and for the next 30 s all calls except `status()`
  fail immediately with the same error.
- `ProjectChanged`: the server refused the project revision or the source image has changed.
- `RecognitionError`: any other refusal or an invalid reply. `.status` is the HTTP status,
  `.code` is the reason from the server. The two errors above are its subclasses, so catch them first.
- `RecognitionConfigurationError`: the address, port, project name or key is invalid or the key is not set.
- `client.last_timing`: times of the last answered request except `status()`, in milliseconds:
  `total_ms`, `queue_ms` and `server_ms` on the server, `transport_ms` for the transfer; also
  `request_bytes`. For `read_text` the wait in the queue is included in `server_ms`.
