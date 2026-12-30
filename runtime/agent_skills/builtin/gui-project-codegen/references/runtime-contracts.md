# From project materials to observation in the application program

## Inputs and composition

`START_HERE`, the manifest, the startup resources and the API documents of the current
owner-issued Handoff take priority over this text. With CV bindings, read the supplied
`PROJECT_CV_RUNTIME.md`. Canonical project, immutable archive, editable workspace and
execution outputs are distinct. For selected sources and partial copies use
`ProjectFileView.open_current`; the exact files for writing are set by `project_files`,
for reading by `read_files` in the task write policy. A change of dependencies requires
the owner to prepare the environment again. A recipe describes a program, not its launch.

1. Parse project path, subject identity, target binding and `--cv-python` according to the
   real launch/environment contract. The value of `--cv-python` is
   `cv_worker.python_executable` from the startup resource with
   `semantic_role=project_runtime_environment`. Do not create an input config/backend.
2. `validate_project(project_path)` returns `(ok, errors)`. Check `ok`: the tuple itself
   is always true. An invalid project blocks execution. This function has no
   `project_files` parameter and looks for images relative to the project document. If
   `copy_categories` contains `project_document`, call
   `validate_gui_project_document(read_gui_project_document(project_path), project_files=view)`
   and check `ok` and `errors` of the returned report; reading a damaged document raises
   `GuiProjectValidationError`. All these names are imported from `automation_runtime`.
   `load_project` returns `(bot, elements)`, `load_project_elements` a list of `GuiElement`.
   Each controller owns a separate session. Use `with bot:` inside the window
   binding and pass `bot` first to the `*_on_screen` functions. For project input
   use the controller methods, for example `bot.press_key(key)`.
3. For local window selection use the context manager
   `open_project_window_binding(project_path)`. The user confirms the window in a dialog;
   pass the result to the loader as `window_binding`. For a project that is not tied to a
   window the result is `None`. The saved window hint does not permit choosing another
   window automatically. If the user cancels, do not search for another window. This
   function also has no `project_files` parameter: if the project has template images, it
   needs the original project document, not a working copy. For an assigned window use
   [resource binding](#resource).
4. `evaluate_project_cv(project_path, subject_id, frame, ...)` executes the saved CV
   binding without project mutation/input. Frame is either a path or a uint8 grayscale
   H×W / BGR H×W×3 ndarray. Convert RGB/RGBA explicitly: an RGB array has the same shape
   as BGR and is accepted without an error.
5. ProjectCVObservation is a dataclass, not a dict. Mapping is produced by `.to_dict()`.
   `frame_size_px` is `(width,height)` in the dataclass, `{w,h}` in the dict.
6. An explicit status adapter turns typed output into a domain decision. Then come
   separate mapping/readiness/target freshness gates and unified input.
   Detection/dispatch is not success: a fresh postcondition is checked.

Example of read-only recognition. The program supplies `transport_path`, `workspace`,
`subject_id` and `frame`:

```python
from automation_runtime import evaluate_project_cv
from ide_interaction.agent_handoff_v2.project_files import ProjectFileView
from pathlib import Path

view = ProjectFileView.open_current(Path(transport_path), Path(workspace))
project_path = view.canonical_path
observation = evaluate_project_cv(project_path, subject_id, frame, project_files=view)
wire_observation = observation.to_dict()
```

<a id="resource"></a>
## Connecting an existing program

List the places where the screen is read, where recognition, input, process control and
messages happen. Replace the external dependencies in those places. The program keeps
calling its own functions, storing state and choosing the next actions. Editing a script
under the same device rights does not require changing the application execution support.
Do not describe the order and number of steps on the execution node.

If the installation provides `runtime.host_execution.window_port`, open the issued
resource with the context manager `open_window(route, resource, history=..., stopped=...)`
from that module. The run owner keeps one outer `with RunHistory(...) as history`
around every window session and any final event for this run. A borrowed history
stays open until its owner exits. Each event commits synchronously. A failed write
stops the writer and must stop dependent actions. `stopped` is the common
STOP check: it returns `False` while work may continue; any other value or an exception
stops the session. Check that `info().reference` and `frame.reference` match, tie
processing to the source's `session_id` and `spec`. The program uses `frame.image` for
recognition. A saved NumPy view cannot signal the loss of shared storage on
its own. Call `frame.check_pixels()` after a long read or a copy, and discard
the result on failure. For actions in the assigned window, pass the latest frame of this same
session, for example `click_area(rect, frame=frame)`. Coordinates are relative to the
frame. The owner performs the conversion into screen coordinates and the focus check. Do
not load the client driver on the server.

After `completed` use `capture(after_ns=receipt.boundary_ns)`. Estimate frame age using
the owner's `clock_ns()` and `captured_at_ns`. Do not substitute the host clock into a
request to the client. If a response is lost, request `receipt(command_id)`. After the
port is closed, call `read_receipt(route, resource, grant=..., command_id=...)` with the
original assignment and the saved `grant` of that port. If the status is `unknown`, do not
repeat the command: it may already have been carried out. Establish the domain result
separately. When access is revoked, check `stop_report` and `cleanup_complete`.

## Preparation and the repeating loop

Design this when creating the program, before implementing the working loop:

- A single program owner loads settings, small domain facts, static recipes and the
  required OCR models at startup. Preparation has separate preparing/ready/error states
  and a deadline; do not start counting live frame freshness before heavy imports and
  warm-up. Use the supplied preparation API of the selected reader. A trial call on a
  saved test frame is permissible through the same permitted CV API, but its result is
  not the current state of the application.
- Keep the selected OCR engine and the prepared reader. A second recognition for
  confirmation is off by default: a constant background on its own is no reason to
  switch the engine or run two. Two-phase verification is permissible as an explicit
  setting through the common `TwoPhaseOCR` from `vision.two_phase_ocr`, if the
  installation provides it. Both readings use the same source/ROI; if the final reading
  differs from the preliminary one, revise the decision. Compare variants on identical
  saved ROIs by accuracy and full cold/warm latency.
- For repeated saved-CV reads, the current API
  `from automation_runtime.project_cv import prepare_project_cv` creates
  `prepared = prepare_project_cv(project_path, subject_ids, project_files=view)` once;
  `prepared.evaluate(subject_id, frame, ...)` accepts each new frame.
  Verify that the API exists against the exact Handoff. The prepared object holds the
  verified bindings/reference pixels/specs; a project change requires new preparation.
  Runtime, checkpoint and permission for custom execution are passed on every call,
  authority is not kept in the cache.
- A frame the program will no longer change should be frozen once:
  `from automation_runtime.project_cv import freeze_frame, frame_sha256`,
  `frame = freeze_frame(frame)`. A contiguous array that owns its memory becomes read-only
  without a copy; for other arrays the function may return a read-only copy, so continue
  with the returned value. All `prepared.evaluate(subject_id, frame)` calls on this same object read it by
  reference and use one SHA-256 instead of a copy and hash of the whole frame on every
  call. Take your own frame identifier through `frame_sha256(frame)`, not
  `hashlib.sha256(frame.tobytes())`. Pass a crop as an ordinary array: it is hashed
  separately and is cheap.
- For a v3 recognition service, `service_client` and `RecognitionClient` default to
  `frame_mode="fast"`. Pass the same immutable array to reuse a server allocation.
  Successful `evaluate` rows carry `frame_id` with the crop coordinates when applicable.
  Select `frame_mode="verified"` for a content check and `frame_sha256` of the job's pixels.
  Zenoh authenticates the session at setup. `fast` trusts the shared-memory owner.
  For network capture decoded beside a local service, use
  `service_client(host, port, key, frame_size_px=(width, height))` once per session.
  A full local capture buffer can be forwarded directly without that size hint.
  Keep the original capture for actions. A server ID identifies only a recognition input.
- Only when calling the local Windows window provider directly, use
  `session.capture(after_ns=boundary, frame_wait=0.25, timeout=remaining)`.
  Take the boundary from the source timestamp or the QPC of the same OS. For a remote
  port the [resource contract](#resource) applies. `frame_wait` may not exceed one second;
  the provider waits no longer than half of `timeout`.
  `capture` returns a ticket: between cancellation checks, wait for the response through
  `ticket.wait(0.01)`. A result with `error_kind == "pending"`, for example
  `win32_frame_incomplete`, contains no pixels. If one more
  request is needed, keep the window selection and the original deadline. Capture
  performs the BGRA check and the GPU copy retry. Do not discard black loading frames by
  brightness and do not tune a pause in the program.
- One Capture snapshot with the original identity, sequence, timestamp and pixels is
  passed to all readers of the current pass. Related dynamic values are not assembled
  from separate snapshots. Pixels and intermediate results stay in RAM; queues and the
  number of retained frames are bounded. Capture/OCR are owned by the common Screph
  owners, the program does not create a second model or an alternative transport.
- Keep small known data in the owner's bounded cache with revision, observed_at and
  origin. Invalidate on create/replace/delete and on a change of context; return a copy
  or an immutable projection. A cache hit does not update the observation time. Durable
  storage receives real changes/checkpoints, an explicit export or a diagnostic request;
  do not reread and rewrite JSON, PNG/NPY and models on every step. Mandatory owner
  receipts are kept.
- Geometry and dynamic values have different freshness rules: use the
  [existing cache contract](dynamic-region-runtime.md). After the screen changes and
  before an action, obtain the required fresh data. When requesting a new frame, pass the
  native boundary to the common Capture API. The boundary and captured_at must be on the
  same clock; on Windows WGC this is QPC, while `monotonic_ns` of another Python version
  may have a different origin.
- Measure startup preparation, Capture, all reads and total latency separately.
  Check several repetitions, result invariance on a saved reference, freshness of
  consecutive frames, invalidation, Stop and actual cleanup. A fast return of old pixels
  does not count as an improvement. A source/session change revokes the old result; a
  failed cleanup keeps the owner and an explicit error.

Record proven useful solutions with their results and limitations in the corresponding
owner skill/reference, within the permitted editing scope. If product skills are not
available to the embedded Code, pass the specific result to the owner through the current
task channel. Do not change the builtin skill files, whose hashes are checked, or the immutable
Handoff bypassing the owner.

## Result semantics

Check `status`, `issues`, `code_failures` and `ProjectCVError`. The statuses `ok_empty`,
`preview_only` and `runtime_error` have different meanings. `source_regions` contains proven source-frame bbox_xyxy with
the ROI offset **already added**; right/bottom are exclusive. Raw detections keep owner
coordinates, not desktop area. `target_bbox_xyxy` refers to the single
text_anchor_region; mask_extent is diagnostic. Absence of issues/code_failures without a
successful status is not success.

Saved Python steps require `allow_custom_execution=True` and the exact `python_executable`
from the selected environment owner. Do not substitute `sys.executable`: the host SDK
Python and the CV child interpreter have different roles. Do not install
automation_runtime from PyPI. replay_project_cv_sequence uses a separate owner-published
manifest/frozen input; a single-frame test does not qualify a temporal program/Code
handoff.

## Parameters, verification and limitations

Program parameters: task deadline, subject IDs, output grammar/decision rules, frame
budget and exact runtime resource. The environment sets pins/dependencies; do not add an
external library only because the source recipe names it.

Positive: valid bundle, real dataclass, BGR/path input, unique region, true empty.
Negative: `(False,errors)`, missing subject/binding, RGB input that the program must
convert, stale archive, unreviewed Python, wrong interpreter and revoked target. Fixtures check the decision without input.
Offline CV is perception, record mode is intent, readiness is transport; physical
run/postcondition are separate. Check the real generated program, not a JSON report that
it produced itself.

For the local library, verify `type_text`, `press_key`, `click_in_area`, `drag_from_to`
and `scroll` against the supplied signatures. When working through a window port, use
only the methods and parameters of the available adapter. The user chooses the device and
the emulation method. Do not create your own input configuration, do not switch the
transport and do not introduce a SendInput/UIA/clipboard fallback. An unavailable choice
blocks live execution, but not generation. If the pointer leaves its planned path, the
common input owner handles it: it waits for five full seconds without input, repeats
`before_dispatch` and builds a new path from the current position only when nothing is held
down. Do not retry the action in the program when this error appears and do not add
`sleep`. An interrupted drag requires assessing the
partial result; clicks and keys already sent, an unknown ACK/release and an explicit STOP
give no right to repeat. Pass the target freshness check through the supported
`before_dispatch`.
This recipe is an original integration of the current Screph owner APIs; the algorithm
sources of the other packs do not become an SDK of the final program.

## Reference for discovery/freshness

[OpenAI Playwright skill, pinned revision](https://github.com/openai/skills/blob/a5119697b819090e00e5d11ee1d86834d7c1043a/skills/.curated/playwright/SKILL.md)
ties actions to current snapshot refs and the selected CLI. The portable idea is to read
the really supplied resources and to update evidence after a change. This third-party
skill is not applied as a ready Screph pack: Playwright CLI/DOM does not replace
automation_runtime, and its instructions give no shell/input authority to the current
Code scope.
