"""Finite local application-control contract, separate from task domain tools."""
from runtime.agent_hosts.mcp_server import McpToolSpec
from ai_agent.chat.task_grant import DEFAULT_TASK_MODE, TASK_MODES

from .client import VCS_READS
from .message_tools import INBOX, REPLY, RESOLVE, message_catalog

# These wait for no running change: they stop, only read, or answer the window
# which that change may have opened. The session of a task decides about its own tools.
_BESIDE_CHANGES = frozenset({
    "screph_app_cancel_task", "screph_app_input_emergency_stop",
    "screph_app_status", "screph_app_instructions", "screph_app_skills", "screph_app_view",
    "screph_app_input_safety", "screph_app_dialogs", "screph_app_dialog_inspect", "screph_app_dialog_respond",
    "screph_app_dialog_operation_status", "screph_app_task_status", "screph_app_list_tasks", "screph_app_task_tool",
    "screph_app_inspect_document", "screph_app_program_mode", "screph_app_list_projects",
    "screph_app_inspect_project", "screph_app_document_operation_status", "screph_app_code_instances",
    INBOX, REPLY, RESOLVE})
# All that an agent may still call when the person has closed Screph to connected agents:
# the state of the program, its own tasks and the stop of input. A tool not named here is closed.
WITHOUT_ACCESS = frozenset({
    "screph_app_status", "screph_app_instructions", "screph_app_list_tasks", "screph_app_task_status",
    "screph_app_cancel_task", "screph_app_close_task", "screph_app_input_emergency_stop"})


def changes_application(name, arguments) -> bool:
    """Whether the broker runs the call one at a time with other changes. An unnamed tool is a change."""
    if name == "screph_app_project_vcs":
        return arguments.get("operation") not in VCS_READS
    return name not in _BESIDE_CHANGES


def _schema(properties=None, required=()):
    return {"type": "object", "properties": properties or {}, "required": list(required),
            "additionalProperties": False}


def control_catalog():
    from .control_task_bridge import task_tool_schema
    identity = {"task_id": {"type": "string", "minLength": 1, "maxLength": 128,
                            "description": "control_task_id of screph_app_open_task."}}
    code_reference = _schema({
        "pid": {"type": "integer", "minimum": 1},
        "process_create_time": {"type": "number", "exclusiveMinimum": 0},
        "instance_id": {"type": "string", "pattern": "^[a-f0-9]{32}$"},
        "session_id": {"type": "string", "minLength": 1, "maxLength": 4096}},
        ("pid", "process_create_time", "instance_id", "session_id"))
    return (
        McpToolSpec("screph_app_status", "Read this exact running application instance. Then prefer the relevant available Screph skills via screph_app_skills before doing application work. "
                    "With ui_busy=true the window thread is busy: the answer is the last known state, snapshot_age_seconds old, and running_change names what holds it.", _schema()),
        McpToolSpec("screph_app_view", "See what the person has in front of them in the Selector now: open tab, project, shown frame, selected "
                    "objects with their short numbers, timeline range. Needs no task, works during another agent's task and changes nothing. "
                    "window is null when the Selector is closed.", _schema()),
        *message_catalog(),
        McpToolSpec("screph_app_instructions", "Read the external MCP workflow, shared Screph application rules, skill guidance and differences from the embedded agent. Use at connection start; current task context supplies task-specific instructions.", _schema()),
        McpToolSpec("screph_app_skills", "List and read packaged Screph skills without source files or a task. Prefer enabled skills relevant to the user's task; read only the relevant references. Preserves user skill preferences.", _schema({
            "operation": {"enum": ["list", "read"]},
            "skill_id": {"type": "string", "minLength": 1, "maxLength": 128},
            "resource": {"type": "string", "minLength": 1, "maxLength": 512}})),
        McpToolSpec("screph_app_input_safety", "Read this process's input emergency latch and native dialog without opening input. Operator responses use the reviewed dialogs.respond_input_safety task tool.", _schema()),
        McpToolSpec("screph_app_input_emergency_stop", "Latch this process's input stop and discard pending commands, at once and even while Screph is busy. Does not resume input or terminate the application.", _schema({
            "reason": {"type": "string", "minLength": 1, "maxLength": 200}})),
        McpToolSpec("screph_app_code_instances", "List identity-verified detached Screph Code instances; registry presence is not a close acknowledgement.", _schema()),
        McpToolSpec("screph_app_open_code_context", "Open an existing scoped code file and stage a Code agent draft without sending or running it. Optional Canvas project must already be current at the expected revision. Exact idempotency-key retries reuse the lease receipt.", _schema({
            "idempotency_key": {"type": "string", "minLength": 1, "maxLength": 128},
            "workspace": {"type": "string", "minLength": 1, "maxLength": 4096},
            "file_path": {"type": "string", "minLength": 1, "maxLength": 4096},
            "expected_sha256": {"type": "string", "pattern": "^[a-f0-9]{64}$"},
            "message": {"type": "string", "minLength": 1, "maxLength": 16000},
            "project_json": {"type": "string", "minLength": 1, "maxLength": 4096},
            "expected_document_revision": {"type": "string", "pattern": "^[a-f0-9]{64}$"}},
            ("idempotency_key", "workspace", "file_path", "expected_sha256")) | {
                "dependentRequired": {"project_json": ["expected_document_revision"],
                                      "expected_document_revision": ["project_json"]}}),
        McpToolSpec("screph_app_code_request_shutdown", "Request graceful close only for explicitly named Code references; preserves unsaved prompts and returns unknown closure status.", _schema({
            "instances": {"type": "array", "minItems": 1, "maxItems": 32,
                          "uniqueItems": True, "items": code_reference},
            "reason": {"type": "string", "maxLength": 512}}, ("instances",))),
        McpToolSpec("screph_app_dialogs", "List visible application dialogs, including startup blockers.", _schema()),
        McpToolSpec("screph_app_dialog_inspect", "Inspect dialog text, finite buttons and editable fields. human_only marks what only the person answers.", _schema({
            "dialog_id": {"type": "string", "pattern": "^[a-f0-9]{32}$"}}, ("dialog_id",))),
        McpToolSpec("screph_app_dialog_respond", "Invoke the selected owner dialog button with revision and field guards. "
                    "human_only dialogs and controls wait for the person and return dialogs.human_only.", _schema({
            "dialog_id": {"type": "string", "pattern": "^[a-f0-9]{32}$"},
            "expected_revision": {"type": "string", "pattern": "^[a-f0-9]{64}$"},
            "action_id": {"type": "string", "minLength": 1, "maxLength": 64},
            "fields": {"type": "object", "maxProperties": 32,
                       "propertyNames": {"pattern": "^[a-f0-9]{32}$"},
                       "additionalProperties": {"anyOf": [{"type": "string", "maxLength": 4096},
                                                          {"type": "boolean"}, {"type": "integer"}]}}},
            ("dialog_id", "expected_revision", "action_id"))),
        McpToolSpec("screph_app_dialog_operation_status", "Read a scheduled dialog action's observed result.", _schema({
            "operation_id": {"type": "string", "pattern": "^[a-f0-9]{32}$"}}, ("operation_id",))),
        McpToolSpec("screph_app_open_task", (
            "Open a task: only inside one you change the project, and Screph reviews what you do. It belongs to your "
            "conversation with the person: pass message_id when they asked for this work in Screph; without a "
            "conversation of yours in the open project a new one begins. Returns conversation_id. One task is open "
            "at a time."), _schema({
            "idempotency_key": {"type": "string", "minLength": 1, "maxLength": 128},
            "objective": {"type": "string", "minLength": 1, "maxLength": 1048576,
                          "description": "What you are going to do; the person reads it in the conversation."},
            "conversation_id": {"type": "string", "minLength": 1, "maxLength": 32,
                                "description": "Needed only when you have several conversations in this project."},
            "message_id": {"type": "string", "minLength": 1, "maxLength": 64,
                           "description": f"The message from {INBOX} which asks for this work."},
            "surface": {"enum": ["selector", "settings"]},
            "execution": {"enum": ["external", "embedded"],
                          "description": "Use external for independent MCP work. embedded starts Screph's model and requires the user's explicit instruction to involve it."},
            "mode": {"enum": list(TASK_MODES),
                     "description": f"Leave it out: {DEFAULT_TASK_MODE} is the usual mode, where with full_access changes are made at once, without questions or change prompts. Use manual only when the person has asked to approve every change: nothing appears on their Canvas until they do. The confirm setting still requires review. Neither mode authorizes an embedded model or changes execution=external."},
            "artifact_consent": {"type": "boolean"},
            "output_root": {"type": "string", "maxLength": 4096},
            "code_scope": _schema({
                "workspace": {"type": "string", "minLength": 1, "maxLength": 4096},
                "primary_file": {"type": "string", "minLength": 1, "maxLength": 512},
                "write_allow_patterns": {"type": "array", "minItems": 1, "maxItems": 64,
                                         "uniqueItems": True,
                                         "items": {"type": "string", "minLength": 1, "maxLength": 512}}},
                ("workspace", "primary_file", "write_allow_patterns"))},
            ("idempotency_key", "objective", "execution", "artifact_consent"))),
        McpToolSpec("screph_app_task_status", "Read task readiness, exact connection and owner receipts.", _schema(identity, ("task_id",))),
        McpToolSpec("screph_app_task_tool", "Call one of the six task tools through its exact active lease. Read context/catalog first; preserve review, image consent and owner receipts. Never retry an unknown effect.", task_tool_schema()),
        McpToolSpec("screph_app_list_tasks", "List your tasks with their history references and views. Of the tasks of "
                    "other agents it tells only who works, since when and in what state.", _schema()),
        McpToolSpec("screph_app_cancel_task", "Stop only the named application task, at once and even while Screph is busy: an action which has started finishes, no other one starts. "
                    "Returns stop_requested; read screph_app_task_status until the task has ended.", _schema(identity, ("task_id",))),
        McpToolSpec("screph_app_close_task", "Close only a named terminal task view after cleanup drains; active tasks require explicit cancel first. History is preserved: closed receipts later move to a bounded archive that status still reads.", _schema(identity, ("task_id",))),
        McpToolSpec("screph_app_inspect_document", "Read Selector document revision before replacement.", _schema()),
        McpToolSpec("screph_app_program_mode", "Read the whole-program mode, the Canvas markup type catalog it selects "
                    "and the mode choices, without a task. Changing the mode is the reviewed task action "
                    "application.set_program_mode (competence application) with the returned surface_ref.", _schema()),
        McpToolSpec("screph_app_list_projects", "List saved projects and configured code workspaces without opening a document. Browse a workspace by passing its path as root; has_more requires a narrower root or the project browser.", _schema({
            "root": {"type": "string", "minLength": 1, "maxLength": 4096},
            "limit": {"type": "integer", "minimum": 1, "maximum": 1000}})),
        McpToolSpec("screph_app_inspect_project", "Validate a saved project, inspect counts and obtain its entry SHA-256 for guarded open_document. A workspace folder is browsable, not a Canvas document.", _schema({
            "path": {"type": "string", "minLength": 1, "maxLength": 4096}}, ("path",))),
        McpToolSpec("screph_app_show_projects", "Show the shared Selector project browser, optionally at an absolute folder, without replacing the current document.", _schema({
            "root": {"type": "string", "minLength": 1, "maxLength": 4096}})),
        McpToolSpec("screph_app_new_document", "Schedule the Selector New Project workflow with normal Save/Discard/Cancel dialogs.", _schema({
            "expected_revision": {"type": "string", "pattern": "^[a-f0-9]{64}$"}}, ("expected_revision",))),
        McpToolSpec("screph_app_document_operation_status", "Read the observed result of a scheduled document operation: Open, New Project, Save or a project_vcs mutation.", _schema({
            "operation_id": {"type": "string", "pattern": "^[a-f0-9]{32}$"}}, ("operation_id",))),
        McpToolSpec("screph_app_project_vcs", (
            "Git branches of one saved Selector project, one clone and branch per author. status and "
            "preview_merge are read-only (preview reports added/changed/renumbered elements and conflicts "
            "without writing). init, commit, merge, resolve and abort_merge run as document operations: "
            "poll screph_app_document_operation_status. merge, resolve and abort_merge refuse while the "
            "project is this instance's document: Save, finish the task, release it with "
            "screph_app_new_document, then reopen the result to check and Save it before commit. "
            "Requires installed git; fetch and push stay with git in your shell."), _schema({
            "operation": {"enum": ["status", "preview_merge", "init", "commit", "merge", "resolve", "abort_merge"]},
            "path": {"type": "string", "minLength": 1, "maxLength": 4096,
                     "description": "Absolute project folder (repository root) or its canonical .json."},
            "ref": {"type": "string", "minLength": 1, "maxLength": 255,
                    "description": "Branch, remote branch or commit for preview_merge and merge, e.g. origin/main."},
            "message": {"type": "string", "minLength": 1, "maxLength": 2000,
                        "description": "Commit message for commit."},
            "resolutions": {"type": "object", "maxProperties": 256,
                            "propertyNames": {"minLength": 1, "maxLength": 200},
                            "additionalProperties": {"enum": ["ours", "theirs"]},
                            "description": 'Side per conflict subject from the report, e.g. {"element 1173": "theirs"}.'},
            "dry_run": {"type": "boolean", "description": "resolve only: report without writing."}},
            ("operation", "path"))),
        McpToolSpec("screph_app_open_document", "Open a hash-checked image or project with owner revision guard. Runs as a document operation: "
                    "poll screph_app_document_operation_status.", _schema({
            "path": {"type": "string", "minLength": 1, "maxLength": 4096},
            "kind": {"enum": ["image", "project"]},
            "expected_revision": {"type": "string", "pattern": "^[a-f0-9]{64}$"},
            "sha256": {"type": "string", "pattern": "^[a-f0-9]{64}$"}},
            ("path", "kind", "expected_revision", "sha256"))),
        McpToolSpec("screph_app_save_document", "Save the named current Selector project in place without a task or file dialog, "
                    "guarded by the revision from screph_app_inspect_document. Runs as a document operation: poll "
                    "screph_app_document_operation_status. Refuses while a task is active; a new or recovery "
                    "project needs a task with project.save_current.", _schema({
            "expected_revision": {"type": "string", "pattern": "^[a-f0-9]{64}$"}}, ("expected_revision",))),
        McpToolSpec("screph_app_shutdown", "Cancel controlled tasks and request exit of this application instance. "
                    "Refuses with agent.control.document_unsaved while the Selector document is unsaved: save it "
                    "with screph_app_save_document, or pass discard_unsaved=true with the document revision. "
                    "Exit is asynchronous: read screph_app_status (status shutting_down, shutdown.blocking_dialogs) "
                    "and answer a blocking close-time dialog with screph_app_dialog_respond.", _schema({
            "discard_unsaved": {"type": "boolean",
                                "description": "Exit even though unsaved changes are lost (only the recovery autosave remains)."},
            "expected_revision": {"type": "string", "pattern": "^[a-f0-9]{64}$",
                                  "description": "Revision of the unsaved document being discarded."}}) | {
                "dependentRequired": {"discard_unsaved": ["expected_revision"]}}),
    )
