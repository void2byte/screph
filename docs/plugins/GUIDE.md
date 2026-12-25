# Screph plugin SDK for AI agents

API version 1, contract revision 3. This package explains how to write a Python
plugin for an installed Screph without the application sources. Loading has been
verified in the development Python environment. Loading third-party Python in a
frozen EXE has not been separately qualified.

## Connecting

In the `pyproject.toml` of your own package:

```toml
[project.entry-points."screph.mode_plugins"]
inspection = "example_plugin:plugin"
```

The factory `plugin() -> PluginSpec` returns a passive description: it creates no
widgets and starts no work. `mode` is one of the known domains: `general`,
`gui_automation`, `industrial`, `uav`, `ground_robotics`. A new domain requires
extending Screph. The built-in plugins already occupy `context="default"` in every
domain, so an external plugin sets its own context ID.

`id` must be unique among all plugins, `context` within its domain. Both match
`[a-z][a-z0-9_.-]{0,127}`. Duplicates and a foreign API version are rejected.
Installing or removing a package takes effect after a restart. The plugin then
appears in the program mode menu under its domain. If the selected plugin fails to
load, its mode is shown as unavailable. Screph keeps the saved ID and does not
switch to another mode.

`PluginSpec` contains `id`, `mode`, `title`, `context`, `translation_context`,
`api_version`, `experimental`, `selectable`, `unavailable_reason`, `surface_id`,
`policy`, `install`, `platforms`, `default_platform`. `surface_id` names the main
surface of the plugin. The fields `cv_profile`, `selector_profile`,
`agent_provider`, `temporal_providers` serve the built-in modes; the SDK does not
publish their contracts. Leave them empty unless you have received a separate
documented extension contract. The presence of the fields does not permit importing
an internal provider.

## Adding an interface and reversible hiding

`install(host)` is called on the GUI thread when the context is first selected and
returns a `PluginHandle`. Create ordinary `QWidget` objects with `host.parent` as
the Qt parent, then mount them with `host.add_widget(widget, slot="cv.workspace")`
or `slot="cv.header"`. Add an ordinary `QAction` to the File menu with
`host.add_action(action, slot="shell.file")`. The plugin sets layouts, signals, a
stable objectName, accessible names and translations. `host.parent` serves only Qt
ownership; it is not an API of the main window.

`ProcessingPolicy.allowed_steps=None` keeps the parent catalog;
a `frozenset` with IDs from `cv.authoring.catalog()` limits the available operations.
An empty set forbids all operations. Only operations allowed by both the domain and
the plugin remain. This applies to the catalog, to running and to export.
Restrictions do not rewrite old workflows.
`allow_temporal_structure=False` removes temporal structural nodes from the graph
catalog.

`ProcessingPolicy.hidden_surfaces` lists IDs from `host.describe()["hidden_surfaces"]`:

| Surface | Content |
| --- | --- |
| `video.workspace`, `general_image.workspace` | Video and general image working groups |
| `gui_automation.workspace`, `industrial.workspace`, `uav.workspace`, `ground_robotics.workspace` | Parent working group of the domain |
| `cv.method_parameters`, `cv.pipeline` | Step parameters, workflow editor |
| `cv.automatic`, `cv.point_prompt` | Additional processing settings, point prompts |
| `cv.preview`, `cv.overlay` | Preview, overlay appearance |
| `cv.result_actions` | Adding a mask to results/elements and choosing geometry |
| `cv.diagnostics` | Diagnostics and agent context |
| `cv.secondary` | Session, export and additional actions, including `cv.segments` |
| `cv.segments` | Segment saving |

Hiding a CV block does not change the user's layout. When the restriction is lifted,
the block returns to its open, collapsed or hidden state if it is available in the
current mode. `host.describe()["available_block_surfaces"]` lists the CV blocks of
this host; an entry in the policy does not create a missing block. Do not hide the
run, Stop and review controls that the user needs. Arbitrary docks, toolbars and
widgets are not available through this SDK: request a named surface from the Screph
developer, do not search for it by QObject.

## Selector: boxes in source coordinates

```python
author = host.service("selector.authoring")
shot = author.capture()
# shot['image']: a full detached read-only BGR uint8 ndarray.
# The other fields are JSON metadata; image cannot be passed to json.dumps.
types = shot["markup_catalog"]  # choose the exact type from the catalog
preview = author.preview_regions(shot["snapshot_id"], regions)
# Display the preview and wait for an explicit user Apply.
receipt = author.apply_regions(preview["token"])
```

`regions` is a list of objects with `name`, `purpose`, `shape` and either `box` or
`points`. `markup_type`, `description` and `class_label` are optional fields.
Example structure (choose the type from the current catalog):

```json
{"name":"Panel","purpose":"element","shape":"rect","markup_type":"region","box":[20,30,120,60]}
```

- `box` is x,y,width,height in `source_image_px`, not screen coordinates. A polygon
  takes `points` instead. A region must fit inside the source image.
- `purpose`: element, selection_area, dataset_area. `shape`: rect, ellipse, polygon.
  Any purpose can be combined with any of these shapes.
- `markup_type` defaults to `REGION`. If the catalog has no `REGION`, elements and
  dataset areas require an explicit type. For a selection_area omit the field:
  Screph sets the area type of the catalog itself.
- `limit` from capture is the maximum number of regions in one call.

The JSON Schema checks only the structure; `preview_regions` performs the full
validation. The full field specification is included in `api-contract.json`.

`is_current(snapshot_id)` checks freshness without copying pixels.
A change of source, markup, project or context rejects the old apply.
A token is single-use and belongs to the service instance that issued it, so keep
that instance until apply. `discard(token)` revokes a preview. An instance keeps its
last eight snapshots and eight previews; older ones expire. The same limit applies
to `cv.authoring` previews and `cv.results` snapshots.

A successful receipt contains the created IDs and an Undo flag; a set of areas is
applied in one Selector transaction. `host.image_snapshot()` separately returns the
selected CV ROI, or the full image if no area is selected, with its `rect` and
`source_revision`. Coordinates inside that image are local: do not pass them off as
coordinates of the full source.

Selector and CV previews, applying and publication are refused while a CV job is
running or while any plugin reports a `transition_blocker`.

## CV: catalog and editable workflow

```python
cv = host.service("cv.authoring")
catalog = cv.catalog()  # step_type, title, parameters: the current schema
before = cv.pipeline()
preview = cv.preview_pipeline({"steps": [
    {"id": "gray", "type": "preprocess_grayscale", "params": {}}
]})
# Show the replacement of the current workflow; apply on a user action.
receipt = cv.apply_pipeline(preview["token"])
artifact = cv.publish_pipeline("inspection", overwrite=False)
```

Compact input: `steps` and optional `metadata`. A step has a unique `id`, a `type`
and optional `enabled`/`params`. Take parameters from the catalog, do not guess them
from the operation title. A full serialized pipeline returned by `pipeline()` is also
accepted. The input is limited to 512 KiB; NaN/Infinity are forbidden.

On apply Screph checks the project, the workflow revision and the policy again. The
receipt has `pipeline`, `changed`, `activated=True`,
`processing_mode="pipeline_linear"` and `executed=False`. Applying selects the linear
workflow for the next regular run. It does not start automatic recalculation and
cancels one that was already scheduled.

`publish_pipeline` saves the current workflow as a named recipe and does not run CV.
It does not replace an existing recipe without `overwrite=True`. A name taken by a
graph recipe is always rejected. The user runs processing with the regular CV button.
Graph authoring and remote job control are not published through this service yet.

## CV: reading published contours

```python
results = host.service("cv.results")
snapshot = results.snapshot()
selected = sorted(
    (row for row in snapshot["contours"] if 100 <= row["largest_dimension_px"] <= 360),
    key=lambda row: row["largest_dimension_px"], reverse=True,
)
```

The snapshot describes the final result of the last successful run in the current
context. `snapshot["image"]` is a detached read-only `uint8` BGR/gray/BGRA copy of
the exact input ROI of that run. Contours have `index`, `polygon` (`[[x,y], ...]`),
`bbox` (`[x,y,w,h]`, pixel OpenCV boundingRect), `largest_dimension_px`.
`coordinates="base_roi_px"` means that contours refer to the returned image; resizing
and other spatial steps of the workflow are already taken into account.

The snapshot also contains `job_id`, `result_id`, `recipe_hash`,
`project_id`, `project_generation`, `context_digest`, `method_id`, `ui_mode`,
`parameter_revision`, `source`, `input`, `roi_rect`, `input_shape`, `image_sha256`,
`status` and `snapshot_id`. Selection and overlay belong to the plugin and do not
change the CV result or the markup.

Before use, check `results.is_current(snapshot["snapshot_id"])`. It returns `False`
after a newly published run or for an unknown `snapshot_id`. It raises
`ValueError`/`RuntimeError` when a job is running, the result is stale or
unavailable, or the plugin is not active. In all these cases the plugin must clear
its selection. The service does not run processing, capture or write anything.
Limits: 24 million pixels, 4096 contours, 262144 points before and after mapping,
512 KiB of provenance metadata. Exceeding a limit or a result without contour output
is an explicit error without truncation; an empty contour list is valid.

## Target environment and Code

To check saved pixels without capture or input, use
`automation_runtime.match_template_image(image, template, *, threshold=.92,
top_k=20, nms_iou=.25)`. The input is uint8 gray/BGR at exact scale 1; the output is
`{"matches": [{"rect": [x,y,width,height], "score": float}], "best_score": float}`.
Coordinates refer to the passed image; adding the ROI offset is
the responsibility of the calling code. Several matches are not an unambiguous target.
`typing/automation_runtime` in the SDK contains the signature of this function only,
not of the whole library.

An application program that performs input can pass `before_dispatch` to
`automation_runtime.click_in_area` and `GuiActuator.click_area`. This synchronous
callback checks that the target is still bound, fresh and available. It runs under
the shared input lock: after the backend is prepared, before movement, and again
before each mouse_down, after movement and pauses. An exception aborts sending with
the usual cleanup. The callback must not perform input or change the target or
backend. The OS does not guarantee atomicity of the foreground check and the physical
event. A passive authoring plugin does not make this call.

`PlatformSpec` is available from `mode_plugins.api`. Fields: `id`, `title`, `summary`,
`project_consumer`, `artifact_kind`, `guidance`, `requirements`, `docs_url`,
`translation_context`. Supported `project_consumer` values: `internal`, `screph_cv`,
`screph_automate`, `pyautogui`, `ros2`. `PluginSpec.platforms` is a tuple of these
objects, and `default_platform` must name one of them. If both fields are empty, the
plugin uses the platforms of its domain. The ID `custom` is reserved for an
environment that the user describes with their own name and requirements.

`host.service("project.target")` provides:

- `location()`, `project_identity()`, `current()`, `describe()`: reading.
- `select({platform_id,custom_name?,custom_instructions?})`: stores the choice in the project.
- `prepare()`: the regular project save.
- `open_code()`: saves the project and hands it off to Code.
- `open_package(absolute_path)`: opens the existing folder of your own package in Code.

Your own exporter checks the source revision, target and receipt integrity
before open_package. Choosing a target and opening Code do not start an agent or input.
An unavailable platform must not be replaced with the default one. The service
`industrial.program` belongs to a built-in integration; the external SDK does not
promise it.

## Background work and shutdown

`mode_plugins.jobs.QtJobController` runs background work. Create a controller with a
Qt parent and `current_context_revision`, a callback that returns the current revision
string of your data.
`start(operation, execute, context_revision="...", timeout_seconds=30)` returns a
`JobRequest`; `execute(request, token)` runs off the GUI thread and returns data.
A controller runs one job at a time: a second `start` raises `RuntimeError`.
Call `token.checkpoint()` between stages; do not pass QWidget/QPixmap to the worker.

`finished(JobResult)` arrives on the GUI thread; check `result.ok` and the source
before publishing. If the revision has changed since the start, `result.ok` is false.
`cancel()` requests a stop; `is_running` stays true until the worker has finished.
`shutdown()` is idempotent: it forbids new jobs and requests Stop. After it `finished`
is not emitted. The timeout is cooperative, not a forced termination of a native call.

Call `host.own_lifecycle(handle)` before the first step of install that can fail, and
return the same handle from `install`. The host keeps one handle: a later one replaces
the earlier one.

- `refresh` only updates the UI.
- `transition_blocker` returns the reason why the mode cannot be switched or closed
  yet, or `None`.
- `shutdown` revokes unfinished previews and requests stopping the plugin's own jobs.

Hiding does not mean shutdown: selecting the context again returns the same UI and draft.
Get a new service instance after the context changes.

`host.service("plugin.preferences")` stores up to 64 KiB of the plugin's own JSON
settings, common to all projects. `snapshot()` returns `plugin_id`, `revision` and
`values`; `replace(values, expected_revision=...)` replaces all values and fails if
the revision has changed. Keep project data in a separate document bound to
`project_identity()`, so that it is not carried into another project. If
`host.describe()["services"]` lists `settings.appearance`, `snapshot()` of that
service returns the interface language and theme for reading.

## Checking an external package

Check import passivity, entry point discovery, mounting/mode switching,
layout preservation, a single Undo, stale source/project, a forbidden CV step,
job cancellation and completion, and disabling the package after a restart. A
background result must not end up in a new window or project. Checking real
input/SDK/device is separate from widget/fixture tests.

This SDK does not report readiness of an installed external environment and does not provide
a universal process supervisor. For a new surface or service operation,
send the Screph developer a description of the effect and the missing contract.
