# Capture: sources, frames and temporal identity

Capture owns the source, frame acquisition, the timeline, storage and export. An application program can pass its own source to the runtime through the public `ScreenCaptureProtocol`. The Capture GUI has no external registry of source types: adding a type requires a separate owner contract.

## Scoped workspace port

In the Capture workspace `host.service("capture.workspace")` returns a port with the
status `host_port`. Its methods are `describe()`, `snapshot()`,
`preview_selection(payload, *, expected_revision)`, `apply_selection(token)` and
`discard(token)`. Call them in the GUI thread. Only the host issues the port; the
constructor does not find the current widget.

`snapshot()` returns `{owner_id,revision,source:{timeline_id,timeline_revision,
source_generation},frame_count,fps,selections:{selections,active_selection_id},
busy}`. `revision` is an opaque string computed from the source identity, the frame count
and the intervals with their metadata. It does not cover pixels and does not prove the
integrity of source assets. `busy` is true during recording, pause, live capture, media
import and video cutting. It does not report an unfinished selection gesture.

The port instance is bound to the Capture controller, its frame manager, the timeline ID
and the source generation. After any of them changes, every call on this instance fails:
request the service again.

`describe().selection_schema` defines the payload:

```json
{
  "selections": [{"selection_id":"reviewed", "start_frame":1, "end_frame":3,
                  "source":"plugin", "label":"Segment", "tags":["reviewed"], "note":""}],
  "active_selection_id":"reviewed"
}
```

The payload replaces the whole set of intervals, so include the ones you want to keep.
To clear the set, pass `{"selections":[],"active_selection_id":null}`.

- Both top-level fields are required. An interval requires `selection_id`, `start_frame`
  and `end_frame`. Extra fields are forbidden.
- Indices are integers, inclusive, `0 <= start_frame <= end_frame < frame_count`.
- 0..128 intervals are allowed. They must not overlap.
- Each `selection_id` is distinct and has 1..160 characters. `active_selection_id` is one
  of them or null.
- `source` has 1..80 characters and is `plugin` by default.
- `label` has up to 240 characters, `note` up to 2000. Up to 32 distinct `tags` of 1..80
  characters each are allowed.

To change the intervals:

1. Call `preview_selection` with the `revision` of the latest snapshot. It does not change
   the intervals and returns `{token,before,after,undo_available:false}`.
2. Show `after` to a person.
3. Only after an explicit Apply, call `apply_selection(token)` on the same instance. It
   checks the exact revision, calls the Timeline owner setter and returns
   `{changed,revision,selection,undo_available:false}`.
4. If the person cancels, call `discard(token)`.

A token works once. The port keeps at most 32 previews and drops the oldest ones. If the
intervals or frames change after the preview, Apply is rejected: take a new snapshot and
create a new preview.

Both preview and Apply are rejected during recording, pause, live capture, media import,
video cutting, cleanup and an unfinished selection gesture. Check `busy` first: an attempt
made while it is true also shows the user a warning.

The port does not promise Undo for all Capture hosts; persistence and the existing history
stay with Timeline. It does not provide raw frame reading, acquisition start/stop, frame
deletion or import/export.

The public `ScreenCaptureWidget` is a component with its own lifecycle and a mandatory `translation_manager`. It gives no access to the Capture of the running application. An external mode plugin should not look for the existing widget through the private shell.

Keep three independent kinds of identity:

- `SourceFrameRef`: the exact asset/revision and the ordinal or PTS of a specific source frame.
- `TimelinePlacement`: timeline/revision/clip/index referring to that source frame.
- Live window: opaque provider authority/claim and the current physical geometry.

A match of path, size or frame number does not make these identities interchangeable. Snapshot metadata does not confirm decoding and integrity of all files. A frozen replay uses a finite verified source catalog; the source cannot be silently restored from the current mutable files.

An action sequence links observed actions with frames and a transform. Recording, derived Action CV review, canonical import and later program execution are separate stages. The neighboring [automation module](automation.md) describes session/cancellation and running the final code.

## Statuses and access

`public_python` means an existing callable Python API. `host_port` means a scoped service of the active host. `owner_spi` denotes an internal integration seam: it has no promised external access and no public stub in this module. `library_only` in the API inventory permits using a library instance and does not promise a connection to the owner of the current application.

## Operations and limitations

### capture.widget_component

Status: `public_python`. Scope: `standalone_qt_component`. Thread/lifecycle: `gui`.

The public widget of the module. Its methods act only on this instance:

- recording: `start_recording`, `stop_recording`, `pause_recording`, `resume_recording`;
- frames: `go_to_frame`, `get_frame`, `get_frame_array` and other getters;
- files: `import_media_sources`, `export_frames_png`;
- shutdown: `cleanup`.

Access: from screen_selector.capture import ScreenCaptureWidget

Contract: `ScreenCaptureWidget(translation_manager, parent=None, *, ...)`.

Effects: `create_widgets`, `own_capture_jobs`, `read_and_write_recordings`.

- This is a library component, not a permission to get the live Capture of the current host through a singleton.
- Do not call Qt widget methods from a worker.
- start_recording/start_live_source have real acquisition effects; import/export/clear are not read-only either.
- cleanup is mandatory. Using the component does not prove that the capture backend of an installed build works.

### capture.runtime_source_injection

Status: `public_python`. Scope: `final_program_capture`. Thread/lifecycle: `session_serialized`.

A program can implement `capture_screen_numpy`, `capture_screen` and `close` and pass the source to a session or a controller.

Access: from automation_runtime import ScreenCaptureProtocol, GuiAutomationSession, GuiBotController

Contract: `GuiAutomationSession(frame_source, ...); GuiBotController(..., screen_capture=source)`.

Effects: `capture_from_explicit_source`, `own_source_cleanup`.

- `capture_screen_numpy(region=None)` returns an RGB numpy array, `capture_screen(region=None)` returns a PIL image. `region` is left,top,right,bottom.
- The controller always closes the source. A session closes it by default; with `owns_source=False` the caller closes it.
- `close()` must be idempotent. Cancellation can call it from another thread during acquisition, and a blocked or paced capture must then return within a bounded time. Do not replace a stopped source with a new one.
- The source type is not added to the Capture GUI.

### capture.native_window_provider

Status: `owner_spi`. Scope: `internal_provider_composition`. Thread/lifecycle: `single_owner_worker`.

WindowProvider/WindowCaptureSession is the existing SPI for an inert factory, open, enumerate/foreground/resolve/capture/suspend/close and finite request tickets.

Access: There is no external discovery/access. The internal injection of provider_factory belongs to the Capture composition.

Effects: `observe_native_windows`, `capture_native_pixels`, `own_native_resources`.

- Provider operations are executed by a single worker with a timeout and a cancellation predicate.
- WindowReference(provider,authority,token,native_id) after serialization does not create a new live claim.
- WindowInfo contains the physical rect and geometry revision; WindowFrame links this metadata with owned pixels and their stride. Native providers capture BGRA8; an internal owner can request the pixels as BGR8.
- Native captured_at_ns keeps the acquisition clock; the sequence/response time do not make reused pixels fresh.
- close returning a literal True confirms the native drain; a timeout/error does not automatically permit a new provider.

### capture.frozen_temporal_source

Status: `owner_spi`. Scope: `capture_to_cv_frozen_inputs`. Thread/lifecycle: `worker_decode_with_owner_revision_guards`.

revision_snapshot/freeze_range/create_reader/freeze_replay_sources separate the metadata snapshot, frozen identity and verified inputs.

Access: There is no separate external host service. CaptureTemporalSourceService is passed to internal consumers through an owner port.

Effects: `freeze_source_catalog`, `read_and_verify_source_assets`, `decode_selected_frames`.

- SourceFrameRef: asset_id/asset_revision_id + ordinal or pts_ns/duration_ns/member_revision_id.
- TimelinePlacement separately links timeline_id/revision/clip_id/frame index with the source ref.
- TemporalInputSnapshot contains finite contiguous sequence entries.
- freeze_replay_sources accepts only image_file and image_folder sources with a content_sha256 fingerprint. It rejects video and frames that exist only in RAM.
- DecodedFramePacket explicitly stores color_space, timestamp_quality, gap and source_generation.
- Reader open/read_next/close does not get authority to change the timeline or canonical markup.

### capture.source_and_timeline_formats

Status: `owner_spi`. Scope: `durable_capture_artifacts`. Thread/lifecycle: `owner_reader_writer`.

MediaSourceSpec describes image_file/video_file/image_folder, the exact asset/clip identity, fingerprint and timing. The project-local timeline is stored next to the project file as `<project>.timeline-state.json` with `schema_version` 4; a file with another version is rejected.

Access: The Capture owner publishes and reads the formats; a source-free CDK may supply format descriptions, not a way around the writer.

Effects: `read_and_write_capture_metadata`.

- Checking source_paths does not install an arbitrary source provider.
- A verified source fingerprint is not equal to live readiness.
- A frame-bound Image Series belongs to Selector; Capture provides frames and identity, not a separate markup writer.

### capture.timeline_and_action_sequence

Status: `owner_spi`. Scope: `capture_timeline_and_recorded_actions`. Thread/lifecycle: `gui_owner_with_bounded_recording_and_export_workers`.

The Capture-owned action sequence links action_events.jsonl, action_frame_index.jsonl, the before/action/after frames and the permitted automation context. Timeline selection and playback belong to the same owner.

Access: Your own ScreenCaptureWidget; the host service capture.workspace provides only limited metadata/selection access, without action recording.

Effects: `record_input_observations`, `write_frame_series_and_event_indexes`, `read_timeline_selection`, `export_recorded_context`.

- Recording observes the user's actions; it is not replay or program input.
- A screen point, frame pixels and a timeline index require an explicit transform/SourceFrameRef, not a match of numbers.
- Action CV is derived recognition/review; only a separate reviewed project import changes canonical markup.
- Recording of Windows UI Automation (UIA) context and the agent export are off by default; the user enables them in the settings. Access to raw logs is no permission to restore hidden labels.
- A frame that exists only in RAM must be exported in the standard way before a durable consumer uses it. A result that arrives after cancellation or source replacement is rejected.

## Undelivered external contracts

### capture.capture_source_plugins

Required: A public source descriptor/factory/discovery/host service with capabilities, timing, pixel formats, acquisition lifecycle and bounded cancellation.

Acceptance: An external source is visible in Capture through the owner, frozen/live provenance stays exact, stop/replacement discards a late result and proves resource drain.

### capture.capture_frozen_read_service

Required: A versioned source-free port for frozen metadata/reader/resolver DTOs without access to FrameManager.

Acceptance: A consumer receives only a consistent bounded snapshot and permitted pixels, checks revision and gaps; there is no private singleton access.

These items describe a missing contract. The CDK does not declare them implemented and does not recommend a workaround through internal objects of the application.
