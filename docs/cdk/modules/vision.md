# CV: authoring, execution and extension of operations

An external plugin can work with CV in three ways:

- `host.service("cv.authoring")` reads the operation catalog and changes the draft of the linear workflow. Mode plugins and the Selector and CV workspaces get this service.
- `host.service("cv.results")` reads the published result of the last successful run. Mode plugins and the CV workspace get this service.
- A `python_code` step runs your own processing function inside a workflow.

Neither service runs CV: the user starts processing with the regular CV controls. An application program executes saved CV bindings through the [public runtime](automation.md).

CV keeps these entities separate: an operation from the catalog, a step with its parameters, a workflow, a run, its result, the evidence and the canonical Apply. A preview is not a saved result. An overlay is neither a second input source nor a writer of annotation.

## Changing the workflow draft

1. Request `host.service("cv.authoring")` once and keep this instance: preview tokens belong to it.
2. Take the operation types and their parameters from `catalog()`. It lists only the operations allowed in the active mode and context.
3. Call `preview_pipeline(payload)` and show the person the new workflow. The result contains `token`, `pipeline`, `previous_pipeline` and `executed: false`.
4. Only the handler of an explicit Apply button calls `apply_pipeline(token)`. It replaces the draft and switches CV to the linear workflow (`pipeline_linear`). To cancel, call `discard(token)`.
5. If needed, `publish_pipeline(name, overwrite=False)` saves the current draft as a named recipe. It saves the applied draft, not a preview.

Example of a compact payload:

```json
{
  "steps": [
    {
      "id": "find_control",
      "type": "template_match",
      "enabled": true,
      "params": {
        "template_path": "/absolute/path/reviewed-template.png",
        "threshold": 0.92,
        "method": "ccoeff_normed",
        "scale_min": 1.0,
        "scale_max": 1.0,
        "scale_steps": 1
      }
    }
  ]
}
```

`template_path` names an image file on this computer. Use an absolute path: a relative one is resolved against the working folder of the Screph process. The file is read when the step runs. A named recipe stores the path, not the file, so if you deliver the recipe, include the image in the package with its checksum.

The payload is limited to 512 KiB of JSON without NaN or Infinity. An instance keeps the last eight previews. A token works once. Apply is rejected if the project, the draft or the editor has changed since the preview: make a new preview. If the mode or context has changed, request the service again first. Preview, Apply and publication are also rejected while a CV job is running or while a mode plugin reports a `transition_blocker`.

## Reading the published result

`host.service("cv.results")` returns a read-only `CVResultsPort`. `snapshot()` reads
only the final publication of a successful run for the current project, source, ROI or
material, context and workflow. A finished worker whose result CV has not accepted is
not a result.

In the snapshot, `image` is a detached read-only `uint8` BGR/gray/BGRA ndarray: the exact
input ROI of that run. The other fields are plain data: `snapshot_id`, `project_id`,
`project_generation`, `job_id`, `result_id`, `recipe_hash`, `context_digest`, `method_id`,
`ui_mode`, `parameter_revision`, `source` (lineage), `input` (token), `roi_rect`,
`input_shape`, `coordinates`, `status`, `image_sha256` and `contours`.

Each contour contains `index`, `polygon` (`[[x,y], ...]`), `bbox` (`[x,y,w,h]`) and
`largest_dimension_px`, which is `max(w,h)`. `bbox` follows OpenCV `boundingRect` and
includes the edge pixels. `coordinates` is `"base_roi_px"`: the contours are already
converted to pixels of the returned `image`. They are not desktop, preview or full Canvas
coordinates. If you need the full source, get it through `selector.authoring.capture()`
and compare the lineage and mapping. The ROI offset alone does not prove that a derived
presentation matches the canonical source.

`is_current(snapshot_id)` repeats the checks of `snapshot()`. It returns `False` after
another successfully published run and for an unknown or expired token; an instance keeps
the last eight snapshots. Both methods raise `ValueError` or `RuntimeError` if there is no
result, a CV job is running, the source, parameters, workflow, project or owner has
changed, or the plugin is no longer active.

Limits: 24 million pixels, 4096 contours, 262144 points before and after mapping,
512 KiB of provenance metadata. Exceeding a limit, a result without contour output or a
mapping that cannot be verified is an error; the port does not truncate or replace data.
An empty contour list of a successful run is valid. The port does not publish other
metrics or artifacts, file handles or owner objects, and it cannot run, save or change
anything.

Example of your own filtering, without a new run and without changing CV:

```python
results = host.service("cv.results")
snapshot = results.snapshot()
selected = sorted(
    (item for item in snapshot["contours"] if 100 <= item["largest_dimension_px"] <= 360),
    key=lambda item: item["largest_dimension_px"], reverse=True,
)
# Draw the selected polygons on snapshot["image"].copy(). Before each update
# call results.is_current(snapshot["snapshot_id"]). If it returns False or
# raises an error, clear the selection.
```

## Your own processing in Python

The `python_code` operation ("Python code" in the CV editor) runs a function that you write. By default it receives an image and returns an image:

```python
def process(inputs):
    return {"image": inputs["image"].copy()}
```

`inputs` contains only the declared inputs that are connected. The returned dict must have exactly the declared output keys. The code runs in a separate process of the Python environment selected for CV. It does not receive the host SDK or context.

The user makes the step ready to run in its parameters:

1. "Open code" shows the source. "OK" checks its structure and publishes it: Screph records the digests of the source and of the input/output contract and increases the revision. After a change of the source or the ports, the code must be published again.
2. The "I have reviewed the source code" check box permits execution. Publishing changed code or ports clears it. Without it the step fails. With it the code runs on Run or Apply and in the live preview.
3. "Time limit" is 0.1–300 seconds, 10 by default. "Memory limit" is 128–8192 MB, 1024 by default.

You can add such a step through `cv.authoring` with the text of the function in `params.source`. Do not set `trusted_code` or the digests yourself: publication and the review of the code belong to the user.

## Statuses and access

`public_python` means an existing callable Python API. `host_port` means a scoped service of the active host. `owner_spi` denotes an internal integration seam: it has no promised external access or public stub in this module. `library_only` in the API inventory allows you to use a library instance and promises no connection to the owner of the current application.

An internal registry class does not mean that an external package can register an operation, source or timeline handler in the running application.

## Operations and limitations

### vision.authoring_catalog

Status: `host_port`. Scope: `active_plugin_cv_mode`. Thread/lifecycle: `gui`.

Each catalog record contains step_type, title and parameters of an operation of the active mode. The parameters and their limits come from the CV method itself. `pipeline()` returns the current draft in the full serialized form.

Access: host.service('cv.authoring') -> CVAuthoringPort

Contract: `catalog() -> tuple[dict, ...]; pipeline() -> dict`.

Effects: `read_effective_catalog`, `read_current_draft`.

- Presence in the catalog does not prove that a model, device or runtime is installed and ready.
- An operation must be allowed by the ProcessingPolicy of both the mode and the selected context. Hiding a UI block neither permits nor forbids an operation.

### vision.authoring_apply_publish

Status: `host_port`. Scope: `active_linear_draft`. Thread/lifecycle: `gui`.

The input is either the compact form `{'steps':[{'id','type','enabled','params'}], 'metadata':{...}}` or a full pipeline in the form returned by `pipeline()`. In the compact form `enabled`, `params` and `metadata` are optional. Apply activates pipeline_linear and returns executed:false.

Access: host.service('cv.authoring')

Contract: `preview_pipeline(payload: dict) -> dict; apply_pipeline(token: str) -> dict; publish_pipeline(name: str, *, overwrite=False) -> dict; discard(token: str) -> None`.

Effects: `validate_pipeline`, `change_linear_draft`, `activate_linear_processing_mode`, `optional_write_named_pipeline`.

- The preview token is single-use and belongs to the service instance. Before Apply the port checks the project, editor, spec, revision and authority generation.
- Running CV and applying its result remain separate commands of the CV interface.
- The full form has `json_role` `cv_linear_pipeline_spec`, `schema_version_semver` `0.2.0`, `version` `2`, `spec_id`, `spec_kind` and `revision` with `semantic` and `layout`.
- The port cannot add new step types and does not accept or execute graphs.
- publish_pipeline does not replace an existing recipe without overwrite=True. A name used by a graph recipe is always rejected.

### vision.published_results

Status: `host_port`. Scope: `active_current_cv_publication`. Thread/lifecycle: `gui`.

Returns the detached input ROI image, the contours with bbox in base_roi_px and the job, result, input, source, recipe and project revisions. The fields, errors and limits are in [Reading the published result](#reading-the-published-result).

Access: host.service('cv.results') -> CVResultsPort

Contract: `snapshot() -> dict; is_current(snapshot_id: str) -> bool`.

Effects: `read_detached_input_image`, `read_published_contours_and_provenance`.

- Selecting contours and drawing them belong to the plugin and do not change the CV result.

### vision.saved_execution_facade

Status: `public_python`. Scope: `saved_subject_or_frozen_sequence`. Thread/lifecycle: `caller_and_owner_workers`.

The public way to execute CV in an application program. The parameters and returned types are described in the [automation module](automation.md).

Access: from automation_runtime import evaluate_project_cv, replay_project_cv_sequence, match_template_image

Contract: `evaluate_project_cv(...); replay_project_cv_sequence(...); match_template_image(...)`.

Effects: `read_saved_assets`, `execute_cv`, `optional_write_replay_results`.

- These functions do not change the canonical annotation and do not send input.
- Do not use the private apply_handler or last_* state of the CV panel as a runtime API.
- Source/ROI/spatial mapping, method revision and implementation provenance are kept separately.

### vision.python_operation_contract

Status: `public_python`. Scope: `published_programmable_operation`. Thread/lifecycle: `selected_python_worker`.

The rules for the source and data of a `python_code` step, OperationContract version 1. The library helper `python_code_authoring_contract(params)` returns these rules for the ports declared in `params`; for `{}` it describes the default image→image contract.

Access: In the CV editor, the python_code operation; library helper: screen_selector.cv.programmable.contracts.python_code_authoring_contract

Contract: `process(inputs) -> dict; python_code_authoring_contract(params) -> dict`.

Effects: `validate_and_publish_user_source`, `explicit_execute_in_subprocess`.

- The source defines exactly one sync def process(inputs), without decorators, context, varargs or additional parameters. It is up to 65536 UTF-8 bytes.
- Only an input can be optional.
- Kinds: image/mask/contours/detections/elements/text/values. The inputs can have one port of each kind, and so can the outputs.
- image is uint8 HxW/HxWx(1,3,4), usually BGR; mask is uint8 HxW. An output raster keeps the spatial dimensions and mapping of the input.
- Geometry is returned in the working pixel space of the connected input.
- values are plain finite data of limited size, including null/false/0, without a CVValuePayload wrapper.
- Publication does not grant trust: execution needs the separate permission of the user.
- Import modules explicitly; they must be installed in the selected environment.
- The worker gets no SDK, helpers or context, so the code has no access to the host UI.

### vision.method_registry

Status: `owner_spi`. Scope: `startup_method_composition`. Thread/lifecycle: `composition_before_execution`.

The internal MethodRegistry links BaseCVMethod, typed descriptors/ports, the schema and the finite mode catalog. Screph fills it at startup.

Access: There is no public external method-pack entry point or host registration service.

Effects: `register_builtin_method_descriptors`, `configure_catalog`.

- The existing register_method is not a promise of an external discovery boundary.
- The CVFrame/CVResult/CVExecutionContext types include Qt preview and owner spatial state. Do not treat this internal stack as a stable external ABI.
- A new method must describe data kinds, spatial effect, resources, headless/presentation eligibility and failure semantics.

### vision.temporal_provider_contribution

Status: `owner_spi`. Scope: `mode_default_provider_composition`. Thread/lifecycle: `sequential_owned_temporal_runner`.

The internal Descriptor/Registry/Processor contracts describe the typed capability, params, output schema and execution provenance of a temporal provider.

Access: The PluginSpec.temporal_providers field exists; the current composition calls only default-context contributions.

Effects: `construct_processor_factories`, `execute_temporal_processing`.

- General calls the default contexts of all modes; another mode calls only its own default context. The temporal_providers of an external context are therefore not called now.
- Do not promise external registration of a temporal provider just because the PluginSpec field exists.
- Processor lifecycle: open/process/flush/reset/close, with a finite budget, cancellation and a declared stateless or stateful capability.
- Decoded input keeps SourceFrameRef, timestamps and gaps. The source_image_px seed and explicit transforms are not replaced by the preview scale.

### vision.timeline_handlers

Status: `owner_spi`. Scope: `timeline_owner_host`. Thread/lifecycle: `owner_gui_and_processing`.

The timeline widget creates one TimelinePluginHost and activates BuiltinTimelinePlugin in it. The Sequence presentation adapter and the dataset tracks of Selector add their lanes to the same host through register_timeline_plugin/unregister_timeline_plugin of the widget.

Access: The internal TimelinePluginHost has activate/register_track_provider; there is no external host.service/entry point.

Effects: `register_track_provider`, `handle_timeline_events`.

- A TimelinePluginHost that you create yourself is not connected to the timeline of the running application.
- Lanes are added and removed through the owner's activation, deactivation and unregister, not through the private track registry.
- The methods of the widget serve internal presentation adapters. They are not an entry point or host.service for external packages.

### vision.timeline_plugin_registration

Status: `owner_spi`. Scope: `existing_timeline_plugin_host`. Thread/lifecycle: `owner_caller_without_thread_marshalling`.

`TimelinePlugin` is a runtime-checkable protocol with `plugin_id`, `register(track_registry)` and `unregister(track_registry)`. `TimelinePluginHost.activate(plugin)` and `deactivate(plugin_id)` manage the instances.

Access: An internal timeline composition and presentation-adapter seam; there is no external discovery or scoped application host service.

Effects: `register_track_providers`, `replace_owner_plugin`, `remove_track_providers`.

- If the ID is already active, activate first calls unregister and the optional on_deactivate of the previous instance. Then it calls register and the optional on_activate of the new one and saves it in TimelinePluginRegistry.
- Activation and deactivation are synchronous, on the caller's thread. There is no separate scheduler, lock or rollback: if the new plugin fails, the previous one is not restored.
- TimelinePluginRegistry.add/remove/values only stores the instances of this process by ID. A direct add replaces the record without the lifecycle calls, so use activate of the host.
- The host also has register_track_provider, unregister_track_provider and build_slices(context, provider_filter=...). They work with the same tracks.
- Registration changes lanes and slices, not the canonical annotation or the Capture source.

### vision.timeline_plugin_lifecycle_events

Status: `owner_spi`. Scope: `active_owner_timeline_plugins`. Thread/lifecycle: `synchronous_host_caller`.

Two optional runtime-checkable protocols extend a timeline plugin: `TimelineLifecyclePlugin` with `on_activate(context)` and `on_deactivate()`, and `TimelineEventAwarePlugin` with `on_event(event, context)`. A plugin can implement either of them without the other.

Access: The existing TimelinePluginHost, owned by the timeline widget; there is no external event subscription service.

Effects: `notify_plugin_activation`, `notify_plugin_deactivation`, `dispatch_timeline_event`.

- TimelinePluginEvent contains `name` and `payload`. The widget creates events from its state changes, and `dispatch_event` calls on_event of the active EventAware plugins.
- Delivery is synchronous. The host has no queue, is not thread-safe and does not isolate exceptions of a callback.
- TimelinePluginContext contains `host_widget`, `metrics_source`, `settings` and `runtime_state`. The host updates it through `set_context`, `update_runtime_state` and `update_settings`.
- The context holds a QWidget and settings of this process. It is not a portable DTO and does not permit changing the owner.
- On unbind or an error, a presentation adapter must unregister its plugin and disconnect its signals, as the Sequence adapter does.

### vision.inspection_plugin_registry

Status: `owner_spi`. Scope: `selector_owned_evidence_inspection`. Thread/lifecycle: `synchronous_composition_and_inspection_caller`.

The Qt-free `InspectionPluginRegistry` links a descriptor with a callable inspector: `register(descriptor, inspector)`, `descriptors(capability=None)`, `has_plugin(plugin_id)`. Selector creates the registry and registers four inspectors for the Evidence Console: Canvas presentation, registration, stabilization and component evidence.

Access: The Selector shell composition creates and fills the registry; there is no external entry point or host.service for registration.

Effects: `register_inspection_callback`, `read_capability_descriptors`.

- `InspectionPluginDescriptor` contains `plugin_id`, `label`, `capabilities` and `schema_version=1`.
- `InspectionCapability`: `pixel_sample`, `histogram`, `clipping`, `comparison`, `provenance`, `registration`, `stabilization`, `components`. Filtering descriptors by capability does not start an inspection.
- register rejects a duplicate ID and a non-callable inspector.
- The registry does not discover Python packages, create a worker or isolate callbacks.
- An importable class does not permit taking the registry of the open window from the private MainWindow.

### vision.inspection_dispatch

Status: `owner_spi`. Scope: `exact_presentation_revision_evidence`. Thread/lifecycle: `synchronous_evidence_refresh_caller`.

`InspectionPluginRegistry.inspect(plugin_id, request)` passes the request to the selected inspector and returns its report. The report is derived evidence, not a CV result.

Access: Evidence Console refresh calls the owner registry for the selected presentation and, if needed, the peer; there is no external inspect service.

Effects: `inspect_supplied_owner_presentation`, `compute_derived_evidence`.

- `InspectionRequest` contains `presentation_id`, `source_revision`, `context_revision`, `levels`, optional `point` and `peer_presentation_id`. The levels are `raw`, `material` and `display`.
- `point` belongs to the requested layer. It is not a desktop coordinate.
- `InspectionReport` contains `plugin_id`, `presentation_id`, `summary`, `diagnostics`, `provenance`, `samples`, `histograms` and `clipped`; `to_dict()` returns these fields as a dict.
- An unknown ID raises KeyError. Errors of an inspector reach the caller; there is no fallback.
- The registry does not check whether the request is current. The registered inspectors compare the revisions themselves and report `stale` or `unavailable`.
- Evidence Console takes the current revisions of the selected presentation and inspects the peer with a separate request.
- Inspection does not send input and does not change the project. Overlays and Apply are separate commands of their owners.

## External contracts not yet delivered

### vision.external_cv_method_packs

Required: A public method/provider descriptor DTO, finite external registration/discovery and lifecycle with policy/availability/export guards.

Acceptance: An external package adds a step without changing the core and without private imports; duplicate/unavailable/mode/presentation/spatial contract are checked by a single owner.

### vision.external_temporal_submode_hook

Required: A context-aware contribution contract for external temporal providers and source-free capability/output DTOs.

Acceptance: The selected external context gets the registry hook exactly in its scope; an unavailable contribution does not widen policy and is not replaced by another implementation.

### vision.external_timeline_handler_port

Required: A public timeline extension service with a leased host lifecycle and bounded event/track DTOs.

Acceptance: An external handler is registered/disconnected through the existing owner, has no private state access and does not remain active after Stop/unload.

These items describe a missing contract. The CDK does not declare them implemented and does not recommend a workaround through internal objects of the application.
