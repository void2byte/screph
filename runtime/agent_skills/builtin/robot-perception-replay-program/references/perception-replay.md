# From a recorded scene to a verifiable program

## Conditions

Replay requires a completed offline run that is not stale. Its `image_file` or
`image_folder` sources must be content-verified and frozen before that run starts.
A run without a frozen source catalog cannot be repaired later; it needs a new run.

From this run the owner publishes an immutable replay closure: the source image
objects, `program.py` and `manifest.json`. The manifest fixes source IDs and revisions,
frame ordinals and PTS, the effective input order, the recipe and compiled-plan
digest, implementation provenance and the source catalog digest.

A live camera, a captured session, video, a mutable folder and "the last run" do not
replace the closure. The Ground execution Protocol is not an implemented runner.

The Agent action `cv.sequence.prepare_replay_program` starts the preparation and returns
an opaque job ID. Read `cv.sequence.replay_status` with this ID until the job ends.
`completed` returns the artifact ref and digests without host paths. The host obtains
paths only from the current verified delivery; do not guess a path from the ref.
If the project revision or the owner workspace changes, the job becomes `stale`.
A stale or cancelled job does not deliver a program.

In the working copy, edit only the outer `program.py`. It calls `recipe/manifest.json`
and requires the `--result-store` argument. The `recipe/` folder is the closure; do not
change it. Preparing the program or opening the working copy does not run it.

## Available API

`automation_runtime.replay_project_cv_sequence(manifest_path, *, result_store,
cancellation=None)` executes the published closure without GUI or actuation.

- `manifest_path` is the path to `manifest.json` inside the closure.
- `result_store` is a separate folder for results. It must not be inside the closure
  folder or contain it.
- `cancellation` is an optional cancellation token from the host.

Each call creates a new run with fresh state. The saved input order already includes
stride and direction; do not apply them again.

Minimal fragment after the owner has permitted the paths (not an automatic hook):

```python
from automation_runtime import replay_project_cv_sequence

# manifest_path and result_store are real paths from the current host delivery.
receipt = replay_project_cv_sequence(manifest_path, result_store=result_store)
if receipt.status != "completed":
    raise RuntimeError(f"offline replay ended with status {receipt.status}")
print(receipt.to_json())
```

The result is a `TemporalReplayReceipt` dataclass. `to_json()` returns all its fields:
`run_id`, `original_run_id`, `result_store`, `status`, `input_snapshot_hash`,
`source_catalog_digest`, `authored_recipe_digest`, `compiled_plan_digest` and `coverage`.
`status` is `completed`, `partial`, `cancelled` or `failed`.

`completed` does not prove that the algorithm is correct, and such a run can still
contain gaps. Check:

- `coverage`: `requested_count`, `visited_count`, `succeeded_count`, `empty_count`,
  `gap_count` and `failed_count`;
- source frame refs and the source catalog, recipe and compiled-plan digests;
- actual outputs against an independent reference.

The receipt does not contain outputs or issue codes. Read them from the result store:

```python
from screen_selector.cv.result_store.temporal_store import TemporalRunQueryService

query = TemporalRunQueryService(receipt.result_store)
issues = query.get_run(receipt.run_id).issues
observations = query.query_run_observations(receipt.run_id)
```

Keep skipped frames, missing typed values, invalid transforms and issue codes as
results. Do not replace them with zeros or the previous good frame.

For one saved element binding there is
`automation_runtime.evaluate_project_cv(project_path, subject_id, frame, *,
checkpoint=None, allow_custom_execution=False, python_executable=None,
project_files=None)`. For a Handoff delivery, pass its `ProjectFileView` as `project_files`.
The function returns a `ProjectCVObservation` with project, binding, authored-source and
frame hashes and the coordinate mapping. It evaluates one frame and does not replace
a stateful temporal replay.

Saved Python steps require a valid reviewed publication, `allow_custom_execution=True`
and the exact `python_executable` selected by the owner. Do not set trust from model JSON.
Do not replace the saved workflow with a similar algorithm without comparing them.

## Refusals and independent check

A stale run or an unsupported source kind is refused before publication. A missing
catalog, a changed manifest, program or source object, different implementation
provenance and an overlapping result store raise an exception before the replay run
starts. In these cases there is no receipt: report the exception. Cancellation before
the run also raises an exception; cancellation during the run returns a receipt with
status `cancelled`. Do not fall back to a live sensor or another recipe.

Check the order by `sequence_number` in `input_snapshot.entries` of the manifest.
Do not sort paths or source ordinals in Code: the saved order can be backward.
Do not guess PTS or the clock.

For bounded offline qualification use the real demo image loader
(`screen_selector.cv.demo_images.load_demo_image_bgr`), known derived frames and source
fingerprints. After publishing the closure, change the original mutable file: replay must
read the frozen object. Then damage a frozen object: replay must refuse to run.

This check confirms the local owner route and hashes. It does not confirm a native Code
turn, a physical robot run or a model gain. Handoff and execution require their own
saved terminal receipts and a source fingerprint taken afterwards. Pixel similarity does
not prove a metric pose or navigation.
