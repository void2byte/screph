# Screph automation libraries, application programs and input

This module describes the application program API and the boundaries of Automation Manager and the "Run and inspect" window. Preparing a project, choosing a target, executing a script and verifying its result have different effects. The presence of a Python API does not prove compatibility of a device, an external application or an installed binary.

For an ordinary program use `automation_runtime`. The CDK API inventory `api-index.json` lists all public names with their full signatures: it is extracted from the finite lazy export map, not from a search of the sources. The libraries `runtime.control` and `runtime.workbench` let you compose your own instance; they do not connect you to an already open application.

A passive example on already obtained BGR pixels:

```python
from automation_runtime import match_template_image

result = match_template_image(frame_bgr, template_bgr, threshold=0.92)
if len(result["matches"]) != 1:
    raise RuntimeError("A unique target is required")
target_in_image = result["matches"][0]["rect"]
```

This fragment presses nothing. Before input the program separately confirms the target claim, converts image/ROI pixels into physical desktop coordinates, checks the selected input backend and a new postcondition. The backend is chosen by a human in the settings; code does not create a transport and does not substitute an unavailable setting.

The RGB capture protocol, BGR CV pixels and native BGRA8 window packets differ. Keep the original acquisition timestamp/clock: the time an array was received does not confirm the freshness of native pixels. The input owner fixes the settings for the whole input operation. The synchronous `before_dispatch` checks the target after backend initialization under the operation lock; this narrows the race but does not create an OS-atomic transaction of focus check and physical click.

## Statuses and access

`public_python` means an existing callable Python API. `host_port` means a scoped service of the active host. `owner_spi` denotes an internal integration seam: it has no promised external access and no public stub in this module. `library_only` in the API inventory permits using a library instance and does not promise a connection to the owner of the current application.

## Operations and limitations

### automation.match_template_image

Status: `public_python`. Scope: `supplied_pixels`. Thread/lifecycle: `caller`.

Passive search with the existing CV algorithm. Result: matches with rect=[x,y,width,height] and score, and also best_score.

Access: from automation_runtime import match_template_image

Contract: `match_template_image(image, template, *, threshold=0.92, top_k=20, nms_iou=0.25) -> dict`.

Effects: `cpu_processing`.

- The inputs are non-empty uint8 grayscale/BGR numpy arrays; fixed 1:1 scale.
- Coordinates are local to the passed image; with a ROI the consumer adds the offset.
- threshold/nms_iou are finite in [0,1], top_k is an integer 1..500; checking uniqueness needs top_k>=2.
- No capture, target binding or input.

### automation.validate_project

Status: `public_python`. Scope: `saved_project`. Thread/lifecycle: `caller`.

Offline check of the current canonical GUI project, coordinates and assets. Structured path: read_gui_project_document(path) and validate_gui_project_document(document).

Access: from automation_runtime import validate_project

Contract: `validate_project(json_path) -> tuple[bool, list[str]]`.

Effects: `read_files`.

- json_path must be an absolute path to a .json file and must not be a symlink. The same rule applies to open_project_window_binding, load_project and load_project_elements. They also accept the descriptor in the root of a saved result and read the canonical project it refers to.
- Validation does not choose a live window and does not prove device readiness.
- DTO: GuiProjectDocument, GuiProjectValidationReport, GuiProjectIssue, GuiTemplateAsset.
- Report.errors/warnings/ok/require_valid keep the difference between an error and a warning.

### automation.window_binding

Status: `public_python`. Scope: `live_window`. Thread/lifecycle: `program_main_thread_outside_active_qt_callback`.

When a window project is launched, a human chooses a fresh native claim. Saved hints do not restore authority over a window. The context releases the owner or reports a retained unfinished cleanup.

Access: from automation_runtime import open_project_window_binding, retry_project_window_cleanup

Contract: `open_project_window_binding(json_path) -> context manager`.

Effects: `show_window_picker`, `observe_native_window`, `own_capture_resources`.

- A window target requires an explicit choice; monitor/region do not get this claim, and the context yields None for them.
- current_window() resolves the same window again, checking availability and geometry.
- The synchronous facade must not be called from an active Qt callback.
- After a cleanup error, do not create a replacement provider before a confirmed drain.
- The returned binding has no separately documented public import class; the internal type is not declared a CDK facade.

### automation.capture_session

Status: `public_python`. Scope: `owned_frame_source`. Thread/lifecycle: `serialized_capture_with_cancellation_monitor`.

The owner of source advancement: capture_frame(), wait(), cancel(), close(), raise_if_cancelled(). You can pass your own implementation of the public ScreenCaptureProtocol.

Access: from automation_runtime import GuiAutomationSession, GuiFramePacket, ScreenCaptureProtocol

Contract: `GuiAutomationSession(frame_source, *, session_id=None, owns_source=True, cancellation_probe=None, on_cancel=None, cancellation_poll_interval=0.05)`.

Effects: `capture_from_supplied_source`, `own_resources`, `start_optional_cancellation_monitor`.

- capture_screen_numpy(region=None) returns an RGB array or None; region is left,top,right,bottom.
- A source whose full frame does not start at screen point (0, 0) also provides capture_desktop_numpy(), which returns the frame and its region; the packet then carries that region, and found coordinates stay screen coordinates.
- ScreenCaptureProtocol also requires capture_screen(region=None), which returns a PIL image or None, and an idempotent close(). Cancellation can call close() while a capture is in progress.
- GuiFramePacket contains frame_id/session_id/sequence/captured_at_ns/image/region/source_position; image is an immutable owned copy.
- The timestamp of a session packet is the time the owner received it, not a replacement for the native acquisition timestamp.
- The source must support bounded cooperative shutdown; owns_source determines ownership.
- There is no global registry for installing a third-party Capture source into the application.

### automation.controller_and_project_load

Status: `public_python`. Scope: `owned_controller`. Thread/lifecycle: `program_worker`.

Each load_project call returns a new controller and the project elements. Loading another project leaves existing controllers open even if loading fails.

Access: from automation_runtime import GuiBotController, load_project, load_project_elements, open_project_window_binding

Contract: `GuiBotController(..., *, screen_capture=None, actuator=None); load_project(json_path, threshold=None, *, window_binding=None, project_files=None) -> tuple[GuiBotController, list[GuiElement]]; load_project_elements(json_path, *, window_binding=None, project_files=None) -> list[GuiElement]`.

Effects: `read_project_assets`, `resolve_live_target_on_load`, `own_capture_and_input_resources`.

The caller owns the controller. Close it before releasing the window binding.

```python
from automation_runtime import load_project, open_project_window_binding, wait_for_image_on_screen

with open_project_window_binding(path) as binding:
    bot, elements = load_project(path, window_binding=binding)
    with bot:
        match = wait_for_image_on_screen(bot, "3", timeout=5.0)
```

- Use an absolute project `path` and replace `"3"` with the ID of an element with a template.
- Pass `bot` first to each `*_on_screen` helper for image or text search events in Automation Manager.
- For geometry alone, call `load_project_elements(path, window_binding=binding)` inside the binding block. It creates no controller.
- Read `element.area`, `element.center` and `element.bounding_box` while the window binding is active. If the target is missing, stop the operation.
- `screen_capture` uses the public RGB protocol. Convert pixels to BGR or grayscale when the CV helper requires it.

### automation.selected_input

Status: `public_python`. Scope: `selected_input_backend`. Thread/lifecycle: `serialized_input_operation_lock`.

The user chooses the backend/device in the settings. ActuationMode distinguishes disabled/record/live; in create_gui_actuator live requires an explicit permission configuration. A passive preflight creates no input events.

Access: from automation_runtime import create_gui_actuator, preflight_gui_actuation, click_in_area, close_input

Contract: `create_gui_actuator(config=None); actuator.click_area(area, *, before_dispatch=None, ...); click_in_area(..., *, before_dispatch=None)`.

Effects: `open_selected_device`, `move_pointer`, `keyboard_mouse_input`, `release_held_input`.

- create_gui_actuator and a directly created GuiBotController are disabled by default. Live needs actuation_mode="live" and allow_live_actuation=true in the configuration, or the environment variables AM_ACTUATION_MODE and AM_ALLOW_LIVE_ACTUATION.
- Common input functions and load_project are live by default in an ordinary program: calling click_in_area sends real input. With recorded capture (AM_RECORDING_PATH) they are disabled by default. Set AM_ACTUATION_MODE to disabled or record to run without real input.
- Common input functions: click_in_area, move_to_area, move_to, get_cursor_position, move_relative, type_text, press_key, press_hotkey, scroll, drag_from_to.
- Physical input coordinates are screen physical pixels. The program projects source/ROI pixels beforehand.
- The settings are fixed by the owner for the whole input operation, including preflight and device initialization.
- Do not create a backend-specific wrapper and do not substitute another transport for an unavailable setting.
- before_dispatch is a synchronous Callable[[],None]; it is checked under the operation lock after preparation before move and after move/pause before each mouse_down.
- An exception from the guard stops the dispatch with standard cleanup; OS atomicity of the focus check and the physical press is not guaranteed.
- Record does not prove that real input was sent or confirmed.

### automation.verified_action

Status: `public_python`. Scope: `single_input_action_and_postcondition`. Thread/lifecycle: `owned_controller_operation`.

Sends the action once, then checks the observed postcondition within limits. bool(ActionResult) is true only for confirmed.

Access: from automation_runtime import run_verified_action, ActionResult, ActionStatus

Contract: `run_verified_action(bot, action, postcondition=None, *, timeout=5.0, interval=0.1) -> ActionResult`.

Effects: `possible_input`, `capture_observations`.

- There is no automatic repeated input on a missed ACK or a transport exception.
- Status: sent, confirmed, unconfirmed, not_performed, recorded, cancelled, unknown.
- Timeout/interval are validated; the postcondition belongs to the program, a dispatch by itself does not confirm success.

### automation.evaluate_project_cv

Status: `public_python`. Scope: `saved_cv_binding_on_supplied_frame`. Thread/lifecycle: `caller_with_optional_worker_execution`.

Executes the saved CV binding of an element on a new passed frame without changing the canonical project and without input.

Access: from automation_runtime import evaluate_project_cv, ProjectCVObservation, ProjectCVError

Contract: `evaluate_project_cv(project_path, subject_id, frame, *, checkpoint=None, allow_custom_execution=False, python_executable=None) -> ProjectCVObservation`.

Effects: `read_files`, `cpu_processing`, `optional_explicit_python_subprocess`.

- frame is a uint8 BGR/gray array or an image path; the saved subject/binding/source provenance is validated by the owner.
- The observation keeps status/issues/code_failures, detections/source_regions/text, project/binding/frame hashes and the coordinate contract.
- Raw detections keep the owner space; source_regions are issued only with a proven spatial mapping.
- Python steps require allow_custom_execution and an exact selected python_executable; persisted trust by itself does not permit replay.

### automation.replay_project_cv_sequence

Status: `public_python`. Scope: `frozen_offline_recipe`. Thread/lifecycle: `owned_temporal_execution`.

Replays an owner-published frozen offline sequence with a new processor state. The receipt contains status/run IDs and hashes of the recipe/source catalog/compiled plan.

Access: from automation_runtime import replay_project_cv_sequence

Contract: `replay_project_cv_sequence(manifest_path, *, result_store, cancellation=None) -> TemporalReplayReceipt`.

Effects: `read_verified_frozen_assets`, `cpu_processing`, `write_result_store`.

- The manifest, source catalog, files, recipe and implementation provenance are verified.
- Do not restore missing frozen inputs from the mutable current source.
- Do not apply stride/direction again: replay uses the effective entries.
- Does not support an arbitrary live/captured/video artifact as a saved replay without a qualified writer.
- No QApplication and no input actuation; the result is written explicitly to result_store.

### automation.gui_events

Status: `public_python`. Scope: `runtime_telemetry`. Thread/lifecycle: `operation_ordered`.

Versioned envelope of execution events; identity, order and failure data are preserved between consumers.

Access: from automation_runtime import GuiRuntimeEventEnvelope, GuiRuntimeEventError, GUI_EVENT_VERSION

Contract: `GuiRuntimeEventEnvelope; GUI_EVENT_VERSION = 1`.

Effects: `serialize_event_metadata`.

- Telemetry does not replace a postcondition.
- Do not include arbitrary screen content, credentials or secrets in an event.

### automation.runtime_control_library

Status: `public_python`. Scope: `in_process_control_attachment`. Thread/lifecycle: `client_lock_with_ordered_callbacks`.

A Qt-free library control-plane client owns attachment/subscriptions and checks ordered events. It does not own target execution itself.

Access: from runtime.control import InProcessRuntimeControlClient, RuntimeControlClient, RuntimeControlBackend

Contract: `InProcessRuntimeControlClient(backend, *, close_backend=False)`.

Effects: `attach_to_explicit_backend`, `subscribe_to_state_events`, `submit_owner_capabilities`.

- CORE_CONTRACT_VERSION is 0.1; DTO: RuntimeTargetDescriptor, ControlCapabilityDescriptor, RuntimeSessionRef, RuntimeStateSnapshot, ControlCommandEnvelope, ControlAck, RuntimeControlEvent.
- The client does not issue capabilities/permissions and does not override owner state.
- Handling of stale revision, target identity and event sequence is mandatory; detach and close finish only their own ownership.
- This is an in-process library, not remote RPC and not an external service locator of the current application.

### automation.automation_manager_launch

Status: `owner_spi`. Scope: `first_party_gui_script_launcher`. Thread/lifecycle: `qt_owner_and_child_process_workers`.

The Manager launches a ready script and shows the execution. Its start/stop/readiness go through exact owner capabilities and launch admission.

Access: There is no common external CDK launch service. Automation Manager uses a GUI-owned backend through the client of the common execution control contract.

Effects: `launch_script_process`, `stop_owned_process`, `probe_launch_readiness`, `observe_runtime_events`.

- GUI target: screph.gui_automation.script version 1.0; capability version 0.1; state gui.automation.manager.state/0.5; launch readiness gui.automation.launch_readiness/0.2.
- Readiness does not install a driver, does not run code and does not confirm the gameplay result.
- Start and Stop apply to the process belonging to the owner; stop/close must take process cleanup into account.
- An external plugin does not import the private Manager window/runner to bypass admission.

### automation.runtime_workbench_library

Status: `public_python`. Scope: `explicitly_composed_workbench_instance`. Thread/lifecycle: `qt_free_controller_with_owned_backend_workers`.

The library contracts/catalog/controller of Workbench have version 1.0. A caller can compose its own instance; this does not connect a provider to the open Screph.

Access: from runtime.workbench import RuntimeTargetCatalog, RunInspectionController, RuntimeOpenRequest, RunInspectionTargetDescriptor

Contract: `RuntimeTargetCatalog(providers); RunInspectionController(...); RuntimeOpenRequest; RunInspectionTargetDescriptor`.

Effects: `describe_targets`, `open_explicit_target`, `attach_inspection_channels`.

- The catalog is a closed first-party composition: there is no discovery/fallback.
- The exact provider_id/target_id/target_version and readiness are checked before open.
- The risk classes read_only/compute/gui_actuation/physical_control are not automatic permission for an effect.
- The target handle owns the lifecycle; an inspection channel does not become a second execution/store owner.

### automation.runtime_workbench_host

Status: `host_port`. Scope: `active_plugin_exact_attached_runtime_session`. Thread/lifecycle: `gui`.

Metadata of a session already attached in the "Run and inspect" window and a finite catalog of its actions. An action is submitted explicitly, at an exact revision, through the controller of the window and its client.

Access: `host.service("runtime.workspace")`. The DTO and rules are described in [the port section below](#scoped-run-and-inspection-dataaction-port). Registration and opening a new target are not provided.

Contract: `describe(); snapshot(); actions(); submit_action(action_id, payload, *, expected_revision:int); command_status(command_id, correlation_id); cancel_command(command_id, correlation_id, *, expected_revision:int)`.

Effects: `read_session_metadata`, `read_published_actions`, `explicit_owner_action`.

The window itself routes GUI-script, Capture preview, CV/Temporal, image model, training observer and Final Code targets to their actual owners. These rules apply to its runs:

- Final Code uses the exact code/project/environment digest and a controlled process receipt.
- A read-only trace/inspection is not equal to a repeated CV run; assertions are available only from an implemented owner evaluator.
- Scenario reopen requires exact identity; changed project/code/source/config/runtime make the scenario unresolved.
- Handing over to Code or choosing a target does not start a process automatically.

### automation.windows_ui_observation

Status: `public_python`. Scope: `explicit_read_only_windows_ui_query`. Thread/lifecycle: `bounded_helper_process`.

Optional Qt-free API of limited UIA reading for application programs; importing does not start the helper.

Access: from automation_runtime.windows_ui import WindowsUiClient, UiLocator, UiSelector, FindResult

Contract: `WindowsUiClient.find(locator, *, timeout=3.0, cancel=None); inspect_tree(...); wait_for(...)`.

Effects: `inspect_windows_ui_tree`, `find_or_wait_for_locator`.

- The results matched/not_found/ambiguous/incomplete/unavailable/timeout/cancelled are distinguished explicitly; incomplete does not prove uniqueness.
- The UiLocator schema screph.windows-ui-locator.v1 contains descriptive selectors without PID/HWND authority.
- The UIA helper does not perform Invoke/SetValue, does not create mouse/keyboard and does not choose an input backend.
- Physical input after an observation still uses the library chosen by the user and a postcondition.

## Undelivered external contracts

### automation.external_input_backend_registration

Required: A separate owner-approved contract for installing a new input backend, capabilities/readiness/device configuration/cancellation and qualification.

Acceptance: An external backend is discovered by a finite catalog without private imports; an unavailable choice blocks execution, existing backends are not substituted.

### automation.runtime_semver_and_environment

Required: A single runtime/CDK compatibility marker and a description of a compatible environment without sources.

Acceptance: Before effects the program checks the required versions and the availability of the public API; a missing API reports an error without a source checkout fallback.

### automation.external_runtime_target_registration

Required: A public host-bound Workbench target registration/open port with exact provider versions, capabilities/risk, inspection and cleanup receipts.

Acceptance: An external target is discovered without private Manager/Workbench imports and is launched only by an explicit command after owner admission; Stop proves drain.

These items describe a missing contract. The CDK does not declare them implemented and does not recommend a workaround through internal objects of the application.

## Scoped run and inspection data/action port

In the "Run and inspect" window `host.service("runtime.workspace")` is available with the
GUI-thread methods `describe()`, `snapshot()`, `actions()`,
`submit_action(action_id,payload,*,expected_revision:int)`,
`command_status(command_id,correlation_id)` and
`cancel_command(command_id,correlation_id,*,expected_revision:int)`.
This is limited access to an **already connected** session. The port does not open a target,
does not register a provider and does not get the authority of someone else's controller.

Snapshot: `{owner_id,attachment_generation:int|null,lifecycle,session:{session_id,
target_instance_id,backend_contract_version}|null,revision:int|null,state:dict,
target:{target_id,provider_id,target_version,display_name,risk_class}|null}`.
Each `snapshot()` call reads the current owner state and
executes no action. The instance fixes the first observed attached session;
after detach/rebind the old instance is rejected. There is no raw state payload,
inspection pixels, paths, provider credentials or arbitrary target config.
State is a finite status projection: state (token ≤80 characters), running,
cleanup_complete and preview_only (bool only, if the owner publishes them).
The remaining arbitrary backend state is not passed. The catalog is limited to 128 actions.

`actions()` returns `{owner_id,session_id,revision,observation_supported,
cancel_supported,actions:[{action_id,capability_id,version,effect,available,
unavailable_reason,payload_schema,safety}]}`. Use the exact
action ID and JSON schema, never derive a capability from a label. The metadata
effect/availability does not cancel backend safety admission. A launch requires a
meaningful explicit command of the user; the catalog is not a permission.

`submit_action` accepts a finite JSON object of up to 65536 bytes and a mandatory
non-negative revision from a fresh snapshot. The existing controller reads the
backend state and rejects a mismatch without raising an old intent to a new
revision. The same controller/client builds the envelope, checks CAS and executes
the owner action; there is no second dispatcher. Receipt:
`{owner_id,command_id,correlation_id,session_id,target_instance_id,action_id,status,
ack_valid,revision,owner_result_ref,state,terminal,execution_verified,
request_accepted,observation_supported,cancel_supported,error_code}`. Interpret the
real ACK `status`; the fact of dispatch does not prove completed work. In a new receipt
`state` is `unobserved` and `execution_verified` is `false`.

`command_status` and `cancel_command` accept only a command submitted through the same
port instance and return its updated receipt. If the target publishes command outcomes,
`state` becomes `pending`, `running`, `completed`, `failed` or `cancelled`, and the
receipt also contains `cleanup_complete` and the owner's `result`. `cancel_command` needs
a fresh revision and `cancel_supported=true`; otherwise it raises an error. The built-in
targets do not publish command outcomes: for them both `*_supported` fields are `false`
and `state` stays `unobserved`. Follow their progress through `snapshot()`.
An instance keeps up to 64 receipts. At the limit it drops finished and rejected commands;
if none can be dropped, `submit_action` raises `runtime_command_receipts_full`.

Unmount revokes further plugin calls; it does not stop the target or
someone else's work. Stop is available only as a published action of the current owner with
the same identity/revision/admission. The library provider/catalog APIs above
are not an external registry of the live application.
