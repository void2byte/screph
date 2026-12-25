# Exact frozen sequence → execution → result

## Inputs and publication

Code receives the current owner-approved working copy with its manifest, and the API and
environment resources. Read the current startup resources. Read `PROJECT_CV_RUNTIME.md`
when it is supplied: Handoff adds it only to projects with saved CV bindings.

The manifest binds the input snapshot, source catalog, recipe, compiled plan digest and
implementation provenance to each other. Do not restore a stale profile, source or
permission from history. The model sees only opaque artifact refs; the Code owner opens
the real folder.

`prepare_temporal_replay` of the CV owner accepts only a completed run that is not stale,
has a terminal commit and contains a frozen source catalog. The recipe, config and input
identities must match. Only `image_file` and `image_folder` sources (PNG, JPEG, BMP) can
be frozen. They are verified by content and frozen before the original run starts.
A captured session, live camera, stream or video is not frozen, so a run on it cannot be
replayed. A missing catalog is not restored from a mutable source; make a new run.

The manifest is published last, after the source objects and the program are written and
read back. The working copy has this layout:

```text
program.py            editable outer driver
recipe/
  manifest.json       published manifest
  program.py          fixed driver
  source_objects/     frozen images
```

`recipe/` is a copy of the immutable archive. Do not edit files in `recipe/` or in the
archive, and do not recompute hashes to bypass the check. A changed meaning of the
algorithm requires a new owner publication. Each preparation creates a new working copy,
so previous edited copies are kept. Reading files and opening Monaco do not execute CV.

## Real Runtime API

```python
from automation_runtime import replay_project_cv_sequence

receipt = replay_project_cv_sequence(
    manifest_path, result_store=result_store, cancellation=token,
)
wire_receipt = receipt.to_json()
```

The host supplies the arguments; the API does not search for the "latest folder".

- `manifest_path` is `recipe/manifest.json` of the working copy.
- `result_store` is a separate folder for results. It must not be inside `recipe/` or
  contain it, so the root of the working copy is also refused.
- `cancellation` is optional. Pass a `TemporalCancellationToken` from
  `screen_selector.cv.temporal.runner`.

The call executes the saved input and writes results; it is not read-only viewing.
It does not change the saved project markup and sends no device commands.

The supplied outer driver accepts one required argument, `--result-store`. It has no
`--video`, `--source`, `--stride` or `--direction`: the saved effective entries already
fix the order. Do not apply stride or direction a second time. A new range or a new source
needs a separate owner artifact; success on an exact snapshot does not prove that the
program works on new inputs.

The supplied driver prints the receipt and exits with code 0 for any receipt status:
check `status`, not only the exit code. It passes no cancellation token. If its process
is terminated, there is no receipt. To support Stop, pass a token in the outer driver.

`evaluate_project_cv(project_path, subject_id, frame, ...)` evaluates one frame; it does
not replace `replay_project_cv_sequence` for stateful tracking. Replay checks the
manifest, program and source bytes, the compiled recipe, the provider identity and the
actual provenance. Then it uses the common resolver and runner with fresh state and a new
run ID. A repeat does not continue the previous tracker.

## Providers and environment

Replay uses `build_default_temporal_provider_registry()`. The registry contains OpenCV
trackers, MOG2 motion, association of motion regions, Farneback flow, activity events,
scene boundaries and model providers. Some of them need optional dependencies or
installed models. Named schemes are rebuilt from the saved execution definition.

UAV visual odometry (VO) and stabilization are not in this registry. A program can still
be prepared from such a run, but its execution stops with `Unknown temporal provider`.
If a provider is missing or unavailable, report the error. Do not register another
backend and do not change the saved provider to get a successful receipt.

The provenance of a registry provider contains the exact Python version; for OpenCV
providers it also contains the OpenCV version. Another version is refused with
`replay_implementation_provenance_mismatch`. The provenance of a named linear pipeline
contains only its compiled plan and output schemas, so a change of library version is not
detected: record the versions yourself. Check availability in the selected environment.
The readiness of the GUI process or of the developer's machine proves nothing about it.

## Typed receipt and observations

The return value is a `TemporalReplayReceipt` dataclass, not a dict. Fields:
`run_id`, `original_run_id`, `result_store`, `status`, `input_snapshot_hash`,
`source_catalog_digest`, `authored_recipe_digest`, `compiled_plan_digest`,
`coverage`. `to_json()` returns them as a JSON string.

`status` is `completed`, `partial`, `cancelled` or `failed`. Only `completed` is a finished
run, and it can still contain gaps. Check it together with:

- `coverage`: `requested_count`, `visited_count`, `succeeded_count`, `empty_count`,
  `gap_count` and `failed_count`;
- the required observation kinds.

The receipt does not contain observations or issue codes. Read them from the result store
by the exact run ID:

```python
from screen_selector.cv.result_store.temporal_store import TemporalRunQueryService

query = TemporalRunQueryService(receipt.result_store)
issues = query.get_run(receipt.run_id).issues
observations = query.query_run_observations(receipt.run_id)
```

`query_run_observations` loads the whole run. For one frame, use
`query.query_frame(run_id, source_frame_ref)`.

`SourceFrameRef` contains the asset, revision, frame ordinal and, when known, PTS.
`TimelinePlacement` is separate. Match exact frames, and check the output schema,
alignment, clock and units. Parse provider output by its declared schema. Track geometry
has an explicit coordinate space and a source and track identity. A single number such as
a tracker score is not CV accuracy. Do not turn an unknown raw payload into a metric, and
do not use a preview or stale result as current evidence. A saved run does not give a new
program ground truth (GT) or consent to use the images.

## Failures

These cases raise an exception before the replay run starts, and there is no receipt:

- changed source bytes, manifest or program;
- a missing catalog, or a reader that does not match it;
- a recipe, config or compiler mismatch;
- an unknown or unavailable provider, or changed implementation provenance;
- a result store that overlaps the closure;
- cancellation before the run.

Cancellation during the run returns a receipt with the status `cancelled`. A processing
error, early end of input or exceeded budget during the run gives `partial` or `failed`.
Preparation of the program also has a deadline; the replay call has none. A missing
receipt is not success, even when the program file exists. A result that arrives after
the permission was revoked gives no new authority.

Do not bypass a failure by reading a mutable source, an old Python or an alternative SDK.
If the error is in your outer driver, fix that driver in the current Code workspace.
Do not repeat a cancelled launch or a launch with unknown side effects.

## Independent verification

Positive check: execute the exact artifact twice. The run IDs must differ; the effective
source order, hashes and typed outputs must be the same.

Negative checks: tampering with each member of the closure, incomplete publication,
foreign identity, changed provenance, and Stop after which no result is reported as ready.

After fixing the code and recipe, separately evaluate bbox IoU and coverage, or another
metric suitable for the schema, against an independent reference. Agreement of GUI and
replay proves reproduction; it does not prove accuracy of the algorithm.

Local implementations: `automation_runtime/project_cv.py`,
`screen_selector/cv/temporal/{replay,processor_resolver,service}.py`,
`screen_selector/capture/application/frozen_source_catalog.py`.
`tests/test_cv_temporal_replay.py` executes the fixed driver of the archive in two
subprocesses: five effective frames `(8,6,4,2,0)`, exact observations, fresh IDs.
The inputs of this test are synthetic PNG, not real UAV frames. Success of the source
code or API does not qualify a native Code turn, Save/reopen of a new project, a flight or
an installed package. Preparation, Handoff and real execution have separate receipts.

## Sources and portability

The replay API, publication and receipts above are defined only by the local owner
contracts; there is no external standard for Screph replay.

[CameraInfo.msg sensor_msgs 5.3.0](https://github.com/ros2/common_interfaces/blob/5.3.0/sensor_msgs/msg/CameraInfo.msg)
records the acquisition stamp and camera optical frame separately. Use it to check the
meaning of an external camera input: acquisition time is not a timeline index. A real
adapter must establish how the ROS stamp corresponds to the Screph source PTS and clock.
The link does not mean that such an adapter is implemented or that the topic is
accessible. The licence of this edition is
[Apache-2.0](https://github.com/ros2/common_interfaces/blob/5.3.0/sensor_msgs/package.xml).

[OpenCV lk_track.py 4.10.0](https://github.com/opencv/opencv/blob/4.10.0/samples/python/lk_track.py)
is a stateful tutorial example that ignores read success and LK status; do not
copy its lifecycle into the replay driver. Screph uses its own resolver, runner, frozen
source and Stop checks. The studied OpenCV 4.10.0 does not replace the locally executed
4.9.0; no external code is included in the package. The root licence of this OpenCV
edition is [Apache-2.0](https://github.com/opencv/opencv/blob/4.10.0/LICENSE).
