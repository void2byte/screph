"""Per-turn MCP composition of the editor's guarded workspace tools."""
from __future__ import annotations

import json
from threading import Event, RLock
from types import SimpleNamespace

from jsonschema import validate

from runtime.agent_hosts.mcp_server import McpToolSpec, McpToolResult
from runtime.agent_skills.tools import skill_tool_spec
from ide_interaction.agent_handoff_v2.write_policy import WritePolicyEvaluator
from .workspace_tools import WorkspaceToolService, WorkspaceToolResult
from .workspace_recovery import WorkspaceJournalError


def _schema(properties, required=()):
    return {"type": "object", "properties": properties, "required": list(required),
            "additionalProperties": False}


TEXT = {"type": "string"}
CONTEXT_KEYS = {
    "get_editor_snapshot": None, "get_open_documents": "open_documents",
    "get_selection": "selection", "get_unsaved_buffer": "unsaved_buffer",
    "get_runtime_debug": "runtime_debug", "get_diagnostics_bundle": "diagnostics_bundle",
    "get_project_handoff": "project_handoff", "get_action_requests": "action_requests",
    "list_attachments": "attachments",
}


class CodegenCodexTools:
    def __init__(self, *, request, context, workspace_root, write_policy, dirty_buffer_guards,
                 journal, on_progress=None, should_stop=None, supports_images=True, skill_turn=None):
        self.request, self.context, self.journal = request, context, journal
        self.on_progress, self.should_stop = on_progress, should_stop
        self.supports_images = supports_images
        self.skill_turn = skill_turn
        self._lock = RLock()
        self._closed = False
        self._revoked = Event()
        self._consumed_command_approvals = set()
        self.integrity_failure = None
        self.has_images = False
        self.tasks = []
        self.calls = 0
        self.steps, self.timeline, self.policy_violations = [], [], []
        self.workspace = WorkspaceToolService(workspace_root=workspace_root,
            owner_reserved_roots=([request.action_request_store_path] if request.action_request_store_path else []),
            write_policy=(WritePolicyEvaluator.from_payload(workspace_root=workspace_root,
                          write_policy=write_policy) if write_policy else None),
            dirty_buffer_guards=dirty_buffer_guards, should_stop=self.cancelled)
        self.journal.bind_write_policy(self.workspace.write_policy)
        commands = ["view"] if request.tool_policy == "read_only" else ["view", "create", "str_replace", "insert", "undo_edit"]
        self._catalog = [
            McpToolSpec("screph_file", "Read text or images, or edit workspace files. Mutations obey the project write policy and unsaved editor guards.",
                _schema({"command": {"enum": commands}, "path": TEXT, "file_text": TEXT,
                         "old_str": TEXT, "new_str": TEXT, "insert_line": {"type": "integer", "minimum": 0},
                         "view_range": {"type": "array", "items": {"type": "integer"}, "minItems": 2, "maxItems": 2}}, ("command", "path"))),
            McpToolSpec("screph_workspace", "Inspect the current workspace: summary, list, tree or stat.",
                _schema({"command": {"enum": ["summary", "list", "tree", "stat"]}, "path": TEXT,
                         "depth": {"type": "integer", "minimum": 0, "maximum": 6},
                         "include_hidden": {"type": "boolean"}, "glob": TEXT,
                         "max_entries": {"type": "integer", "minimum": 1, "maximum": 200}}, ("command",))),
            McpToolSpec("screph_search", "Search workspace text; returns matching paths, lines and previews.",
                _schema({"pattern": TEXT, "path": TEXT, "include": TEXT, "case_sensitive": {"type": "boolean"},
                         "max_results": {"type": "integer", "minimum": 1, "maximum": 120}}, ("pattern",))),
            McpToolSpec("screph_context", "Inspect editor documents, selection, unsaved buffers, diagnostics, attachments or validated project handoff.",
                _schema({"command": {"enum": list(CONTEXT_KEYS)}}, ("command",))),
            McpToolSpec("task_tracker", "Maintain the visible task plan. Use plan to replace tasks or view to read them.",
                _schema({"command": {"enum": ["view", "plan"]}, "task_list": {"type": "array", "items":
                    _schema({"title": TEXT, "notes": TEXT, "status": {"enum": ["todo", "in_progress", "done"]}}, ("title", "status"))}}, ("command",))),
        ]
        if skill_turn is not None:
            self._catalog.append(skill_tool_spec())
        if request.action_request_store_path and request.session_id and request.conversation_id:
            self._catalog.append(McpToolSpec("screph_request_action",
                "Create or read a durable request to the user, Agent or Screph. Creating a request never executes or approves it.",
                _schema({"command": {"enum": ["create", "list", "get"]}, "request_id": TEXT,
                         "target": {"enum": ["user", "ai_agent", "screph"]},
                         "request_kind": {"enum": ["question", "approval", "consultation", "action"]},
                         "title": {"type": "string", "maxLength": 160},
                         "prompt": {"type": "string", "maxLength": 8000}, "action_kind": TEXT,
                         "payload": {"type": "object"}, "requires_confirmation": {"type": "boolean"}}, ("command",))))
        if request.tool_policy == "full" and request.terminal_access_approved:
            self._catalog.append(McpToolSpec("screph_command", "Run a command under the user's explicit full-agent permission. Shell edits are outside the file rollback journal.",
                _schema({"command": {"type": "string", "minLength": 1, "maxLength": 6000}, "cwd": TEXT,
                         "timeout_seconds": {"type": "number", "minimum": .1, "maximum": 600}}, ("command",))))

    def catalog(self):
        with self._lock:
            self._require_open()
            return list(self._catalog)

    def _require_open(self):
        if self._closed or self.cancelled():
            raise RuntimeError("codegen_tool_lease_closed")

    def cancelled(self):
        return self._revoked.is_set() or bool(self.should_stop and self.should_stop())

    def close(self):
        self._revoked.set()
        with self._lock:
            self._closed = True
            if self.skill_turn is not None:
                self.skill_turn.close()

    def call_tool(self, name, arguments):
        with self._lock:
            self._require_open()
            spec = next((item for item in self._catalog if item.name == name), None)
            if spec is None:
                raise ValueError("Tool is not admitted for this request")
            validate(arguments, spec.input_schema)
            self.calls += 1
            if name == "screph_skills":
                payload = self.skill_turn.call(arguments)
                result = WorkspaceToolResult(json.dumps(payload, ensure_ascii=False))
            elif name == "task_tracker":
                if arguments["command"] == "plan":
                    self.tasks = list(arguments.get("task_list", []))
                    self.timeline.append({"kind": "task_update", "tool_name": name,
                                          "tasks": self.tasks, "summary": "Task plan updated"})
                result = WorkspaceToolResult(json.dumps(self.tasks, ensure_ascii=False))
            elif name == "screph_context":
                key = CONTEXT_KEYS[arguments["command"]]
                value = self.context if key is None else self.context.get(key, {})
                result = WorkspaceToolResult(json.dumps(value, ensure_ascii=False))
            elif name == "screph_request_action":
                result = self._action_request(arguments)
            elif name == "screph_command":
                from .handoff_command_authority import validate_handoff_command_grant
                try:
                    validate_handoff_command_grant(self.request)
                    if self.request.permission_mode == "confirm":
                        from .command_confirmation import confirm_command
                        result = confirm_command(self, arguments)
                    else:
                        result = self.workspace.execute({**arguments, "tool": "command"})
                finally:
                    try:
                        validate_handoff_command_grant(self.request)
                    except Exception as exc:
                        self.integrity_failure = exc
                        self._revoked.set()
                        raise
            else:
                # The host chooses the discriminator. Model fields cannot turn a
                # file read into a command, even if called outside MCP validation.
                result = self.workspace.execute({**arguments, "tool": name.removeprefix("screph_")})
            try:
                self.journal.record_observation(tool_name=name,
                    observation=SimpleNamespace(is_error=result.is_error, **result.data))
            except WorkspaceJournalError as error:
                self.integrity_failure = error
                self._revoked.set()
                result = WorkspaceToolResult(str(error), is_error=True,
                    error_code=error.code, data=dict(result.data))
            summary = name + ": " + str(arguments.get("path") or arguments.get("command") or arguments.get("pattern") or "")[:160]
            self.steps.append({"kind": "action", "tool_name": name, "summary": summary})
            self.timeline.append({"kind": "tool_result", "tool_name": name, "summary": summary,
                                  "is_error": result.is_error, "error_code": result.error_code})
            if result.error_code == "write_policy_violation":
                self.policy_violations.append({"error_code": result.error_code, "tool_name": name, "summary": summary})
            if self.on_progress:
                self.on_progress(summary)
            content = [{"type": "text", "text": result.text}]
            if result.image_data_url:
                if not self.supports_images:
                    return McpToolResult(content=[{"type": "text", "text": "The selected model does not support images."}], is_error=True)
                header, encoded = result.image_data_url.split(",", 1)
                self.has_images = True
                content.append({"type": "image", "mimeType": header[5:].split(";", 1)[0], "data": encoded})
            return McpToolResult(content=content, is_error=result.is_error)

    def _action_request(self, arguments):
        from ..agent_ide import AgentIdeActionRequest, AgentIdeActionRequestStore
        store = AgentIdeActionRequestStore(self.request.action_request_store_path)
        command = arguments["command"]
        if command == "list":
            records = store.list_records(session_id=self.request.session_id,
                conversation_id=self.request.conversation_id,
                targets=("user", "ai_agent", "screph"))[-20:]
            return WorkspaceToolResult(json.dumps([record.as_dict() for record in records], ensure_ascii=False))
        if command == "get":
            record = store.get(arguments.get("request_id", ""))
            if (record.request.session_id != self.request.session_id
                    or record.request.conversation_id != self.request.conversation_id
                    or record.request.target == "feedback"):
                raise ValueError("Request belongs to another conversation")
        else:
            from .command_confirmation import COMMAND_CONFIRMATION_KIND
            if arguments.get("action_kind") == COMMAND_CONFIRMATION_KIND:
                raise ValueError("Command confirmations are owned by the host")
            if str(arguments.get("target") or "").strip().lower() == "feedback":
                raise ValueError("Feedback requests are private to the editor")
            record = store.submit(AgentIdeActionRequest.create(
                session_id=self.request.session_id, conversation_id=self.request.conversation_id,
                target=arguments.get("target", "user"), kind=arguments.get("request_kind", "question"),
                title=arguments.get("title", ""), prompt=arguments.get("prompt", ""),
                action_kind=arguments.get("action_kind", ""), payload=arguments.get("payload", {}),
                requires_confirmation=arguments.get("requires_confirmation", True)))
        return WorkspaceToolResult(json.dumps(record.as_dict(), ensure_ascii=False))
