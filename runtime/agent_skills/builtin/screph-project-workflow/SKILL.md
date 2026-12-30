---
name: screph-project-workflow
description: Create, find, open, save and verify Screph projects; edit the Canvas structure through the owners' current tools. Suitable for the built-in agent and an external MCP client, including an installed program without sources.
---

# Screph projects

Choose the route by the interface you actually have. An external MCP client keeps
its own role and its own chat and has no direct access to Screph's Python/Qt. It
reads `screph_app_instructions` and the current `screph_context`. The built-in
agent uses the catalog issued for the current task.

## What a project is

- A Selector project is an editable canonical JSON with stable IDs, source
  images, elements, features, relations and artifacts that belong to their
  owners. A `schema_version` in arbitrary JSON does not make it a project.
- The resulting project and `SCREPH_SOURCE_PROJECT` are linked by the persistence
  owner. The entry file of a result may lead to the canonical JSON. Use the
  returned paths and receipts; do not guess them from a folder name.
- A program's working folder contains sources and may contain several Canvas
  projects. `kind=workspace` means browsing the nested projects, not a document
  that can be opened. The user's program does not become part of Screph;
  domain integration with the UI, if ordered, is built as a plugin.
- Autosave is recovery of the working state. It does not replace a named save
  and does not prove that there is a common project for all working folders.

## Working through MCP

1. On an application connection, check `screph_app_status`, read
   `screph_app_instructions` and select the needed skills through
   `screph_app_skills`. On a task connection, read `screph_context`,
   `screph_catalog`, `screph_skills`. The current tool schema outweighs an
   example from a skill.
2. Find projects through `screph_app_list_projects`. For a working folder, repeat
   the request with its path as `root`. If `has_more=true`, narrow the folder or
   open `screph_app_show_projects` and continue the search in the project browser.
3. Before replacing the Canvas, read the document revision through
   `screph_app_inspect_document`. For an existing project, pass its `open_path`
   from the list to `screph_app_inspect_project` and get the SHA-256. Then call
   `screph_app_open_document` with the same path, `kind=project`, this hash and
   the fresh revision. For a new project, call `screph_app_new_document`. After
   either call read `screph_app_document_operation_status` until the operation is
   completed: being queued is not completion. If the document has unsaved changes or is in
   quarantine, or a task is active, save or finish through Screph first. Do not
   change the JSON on disk.
4. For editing, call `screph_app_open_task`. Its four required fields are
   a fresh `idempotency_key` for this task, the user's full goal as `objective`,
   `execution="external"` and the user's actual consent to images as
   `artifact_consent`. Leave `mode` out: changes are then made at once. Pass
   `mode="manual"` only when the user has asked to approve every change. Reusing the key in
   this session with the same arguments returns the existing task's status.
   Changing the arguments under the same key causes a conflict.
   Pass an absolute `output_root` for saving results. When the person asked
   for this work in Screph, include the `message_id` from `screph_app_inbox`
   and report the result with `screph_app_reply`. Pass the `control_task_id`
   from `screph_app_open_task` as `task_id` to `screph_app_task_tool`. Inside it,
   `screph_call` calls a domain command by name. After `agent.use_competence`,
   read the catalog again.
5. Edit the structure by the [Canvas and saving rules](references/project-operations.md).
   After each proposal, read the owner's result and the fresh revision.
6. Save through `project.save_current` in the issued output scope. Check
   `saved_receipt`, the canonical publication and the artifact diagnostics.
   Saving, export, handoff to Code and program execution are different results.
   Without an active task, save an already saved project in place through
   `screph_app_save_document` with the revision from `screph_app_inspect_document`,
   then read the result through `screph_app_document_operation_status`. With an
   unsaved document, `screph_app_shutdown` answers
   `agent.control.document_unsaved`: save first. Pass `discard_unsaved=true` with
   `expected_revision` only by the user's decision.
7. Before switching projects, finish the current task; its references,
   `query_ref`, previews and saved receipts do not carry over to the new document.
   When the transport result is unknown, read the status and receipts first; do
   not repeat the write.

## Building a script from the agent's own actions

If the user asks the agent to act in the interface itself and to make a script,
annotation or automation from these actions, **use this approach first**:
[a fast direct walk](references/direct-action-exploration.md). Keep one input session
open, look at the screenshots yourself, press through the input library in short
batches and save a full frame and coordinates of every step. Annotate and write code
afterwards, in one batch.

## Connecting an application program

The program keeps its own code, scripts, success conditions, checkpoints and
recovery rules. Start from its usual entry point. Find the places where the image
source, the recognition client and the executor are created. Connect Screph there,
through the program's own adapters. Keep the existing algorithms and the way of
launching. If only the order of actions or the success criterion changes and the
device capabilities stay the same, edit only the application code. Do not register
the script and its steps in Runtime.

For an application that controls equipment, use the contracts of its camera and
controller. The notions of window, focus and mouse apply only to a window
adapter. The agent calls the same available functions as the program. Check the
rights to read, control and change settings separately. The MCP tools for editing
a project give no right to input.

### Placement and image

Check the actual composition of the installation and the profile. `server` and
`client` denote where the same code runs. The source, the recognition method and
the executor are assigned independently. For one process use a direct call.
Between processes Runtime uses Zenoh. A host and a virtual machine are different
nodes with their own OS. For a window on another node, check the existing pairing:
the file named in `access` of the client's `installation` settings and the three
channels `frames`, `commands`, `control`. On failure, do not replace the device
with a local one and do not start a copy of the program over SSH.

Use the configured methods of the project. CV may run in the process or through a
service on this or another computer. For a standalone service on the same PC,
check that it was started with `--runtime-loopback` and that the receiver actually
gets frames over shared memory (SHM). For another node, check the assigned ports
of the service. Return a refusal or busy state to the program. Keep the binding to
the project revision and the source. Pass one immutable frame for a group of
requests. Recognition v3 defaults to `frame_mode="fast"`. Reuse the same
immutable array and read `frame_id` on a successful evaluation. Choose
`frame_mode="verified"` to check pixel content and read `frame_sha256`.
A Zenoh session authenticates both peers when it opens. Use `verified` for
independent checks of shared memory. For remote capture decoded on the same
PC as the service, pass `frame_size_px=(width, height)` to `service_client`
once at startup to size the local image pool.
Keep the source frame for window actions. The program defines the meaning
of the result.

### The window as a resource

If `runtime.host_execution.window_port` is available, read the issued reference
through `WindowResource.read`. Open
`open_window(route, resource, history=history, stopped=stop_requested, access="observe")`
with a `RunHistory` technical log and an independent STOP check. The run owner
uses `with RunHistory(...) as history` for a new file and keeps that context
through all window sessions and the last event. Stop dependent actions if a
write fails. A window session borrows the writer. After a pause or a long
calculation on borrowed pixels, call `frame.check_pixels()` before using the
result. Discard the result on failure. Always pass
`access`: the default is `"input"`. The node kit version `screph.window.windows.17`
by itself does not confirm that a direct port exists. The old `WindowRun` and plans
are needed to analyse earlier runs. Do not create a new algorithm or a fallback
connection path on their model.

- In observe mode `capture()` returns a frame, `info()` gives the current window
  properties. Compare `frame.reference` and `info().reference`. Bind the CV cache
  to the source's `session_id` and `spec`. A dropped frame, a change of instance
  and a transport failure require separate diagnosis.
- Getting focus uses a separate mode, `access="focus"`.
  Check `info().foreground`, and call `focus(frame=f)` if necessary.
  Before the next open, close the session and check the release.
- In `access="input"` the permitted calls `move_to_area`, `click_area`,
  `scroll`, `drag_from_to`, `press_key`, `press_hotkey`, `type_text` receive
  `frame=f` with the latest frame of this opening. Use coordinates in frame
  pixels. The movement duration when dragging is given in seconds. The library
  adds pauses. Do not pass secrets.
- Choose `input_warning_timer` and `input_warning_ms` in the client's
  `installation` or for one opening with input. By default, a recognised VM shows
  the input warning without a countdown; on a physical or unknown device the
  countdown takes 4000 ms. In the input library `configure_input_warning` sets the
  values for the process; the same parameters are available for one call. Choosing
  client parameters does not require loading its driver on the host.

### Checking a command

Match the call ID, the source frame, the receipt and the release of the device.
`completed` reports technical execution. The program checks the application
result itself, for example on `capture(after_ns=receipt.boundary_ns)`. Take time
from the source's clock. `rejected` means that the command was refused before it
was applied: assess the state again. `interrupted` means that a pointer movement
or a scroll may have been performed in part: capture a new frame before the next
decision. `interrupted`, `unknown`, a lost connection or a missing event do not
permit a retry.

To reconcile a previous ID of this opening without sending, use
`window.receipt(command_id)`; it adds a `reconcile` event to the log. After
closing, call `read_receipt` with the same route, resource, access mode, `grant`
and `command_id`. It does not change the log and does not start the device. Check
`settled` and `stop_report`. Keep the lock when the result is unknown. Do not
publish the title, PID, HWND, keys, private destination, typed text or source
pixels.

`control()` reports pause, stop and the reason. To revoke, use `request_stop()`.
After exit, check `stop_report` and `cleanup_complete`.
When the connection changes, the old frame and the input right are invalid.
Recover the task itself from the application program's log.

### Local diagnostics without a device

In an environment with `runtime.program`, run
`python -B -S -m runtime.program self-test`. It simulates a lost response in memory,
without physical input: `ProgramSession` reconciles the ID through `reconcile()`
and calls `verify(timeout=…)` for the observed result. For your own offline tests
use `runtime.program.testing.RecordingExecutor`: it keeps the admitted commands in
memory. An application program may be connected to resources directly, keeping its
own way of verification.

## Working with the current session and its history

When control tools are present, check their capabilities with the owner.
The absence of a GUI or chat does not prevent the program from working
autonomously. Report errors through `runtime.program.notices` outside the control
loop. The `python -m runtime.program` commands `inbox` and `status` read the
mailbox. Send the processing receipt with `ack` only after the episode has been
analysed. A message grants no rights and does not permit repeating a command.

If a message contains `last_runtime_step`, match `run_id`, `session_id` and
`step_id` against the assigned record. In the CLI use
`python -B -S -m runtime.program history --file FILE --run-id RUN --incidents`,
then `--step-id STEP` instead of `--incidents`. Over MCP, check that `program.steps` and `program.step` exist. When
`program.replay` exists, recompute the step on a permitted copy.
`program.compare` matches two assigned records. Check `first_difference` and the
outcome against the control frame. Identical behaviour can reproduce an error.
`receipt_missing` requires reconciliation with the executor before further
actions. To check a fix, use the `program.review` issued by the owner with
`step_id` and `candidate_step_id`. In the CLI, run `runtime.program review` in a
trusted environment. Each example needs a separate offline run with one step; if
the step sends a command, record it with `RecordingExecutor`. Compare the result
with an independent reference. The reference may also be an expected refusal to
act. A match gives no permission for input or publication.

If the owner has assigned a running program, check `program.state`.
Match `run_id`, `session_id` and `attachment_id`, the source and the target
generation. Read `program.events` within this session and pass the returned
`cursor` as `after` for the next page. For a permitted transition, use the current
`revision` as `expected_revision`. Check the admission state by `program.receipt` with the original `command_id` and
`correlation_id`. Look for the device result and the frame check in
`program.step`. After a reconnection, missed events or a stale revision, first
reconcile the state with the owner. Do not repeat the action.

For a check without a chat, give the user "Run and verify → Project map", the
run, the step and the stage. Match the UUIDs of the Canvas objects, the
annotation version, the regions in the frame, the method's response and the
receipt. The active draft may differ from the run's version. Permission to view
gives no right to change the course of the program.

If the task was opened from "Run and verify", check whether
`runtime.workbench.inspect` and `runtime.workbench.actions` are available in the
current catalog. Read the state and capabilities of the assigned session. Use the
program's `session_id` from the owner's response. `conversation_id` denotes the
dialogue, `task_id` the task, `request_id` its current request.

When the connection or the operation schema changes, check the target and rights
again. Old correspondence gives information about previous work. Do not reapply
saved commands, confirmations and rights from it. If the outcome of a command is
unknown, first reconcile the receipt with its owner. Stopping the agent's task by
itself does not confirm that the program has stopped.

## Several authors of one project

When several agents annotate one project, each works in its own Git clone, its
own branch and its own Screph instance. An external MCP client manages branches
with the command `screph_app_project_vcs` (`status`, `preview_merge`, `commit`,
`merge`, `resolve`, `abort_merge`, `init`); from sources,
`scripts/screph_project_git.py` performs `init`, `commit` and `resolve`. Commit
after Save with one of these commands, not with a bare `git add`. Each author
decides when to merge: releases the document, runs `merge`, checks and saves the
result in Screph and commits. Procedure, merge report and limitations:
[Git branches](references/version-control.md). An installed `git` is required;
`fetch` and `push` are run in a shell, the task catalog contains no Git operations.

The skill describes the owners' work and grants no additional rights. Do not
change trust settings, the model or the permission mode, and do not run input or
a program merely to remove a block. An installed Screph serves this skill and its
references through MCP; there is no need to look for a source checkout to read it.
