"""Actual published Code/Agent owners through the external application MCP."""
from dataclasses import replace
from hashlib import sha256
from types import SimpleNamespace

import pytest

from ai_agent import AIAgentRuntime
from ai_agent.contracts import ActionRequest, ActionStatus, AgentContextSnapshot
from ai_agent.chat.contracts import AgentChatRequest
from ai_agent.chat.workspace_state import AgentWorkspaceStateStore
from ai_agent.chat.workspace_store import AgentWorkspaceStore
from ai_agent.history import AgentHistoryStore
from ai_agent.ui.workspace import AgentWorkspaceWindow
from ai_agent.external.client import ScrephClient
from ai_agent.external.connection import write_connection, remove_connection
from ai_agent.external.session import ExternalAgentSession, external_catalog
from ai_agent.adapters.workspace_drafts import WorkspaceDraftsAgentAdapter, workspace_draft_specs
from runtime.agent_hosts.mcp_server import AuthenticatedLoopbackMcpServer
from ui_common.workspace_owners import workspace_owner_registry
from tests.test_codegen_initial_workspace import workspace_windows
from tests.test_ai_agent_chat_session_runtime import _FakeSettingsManager
from tests.test_agent_external_session import remote, payload, isolated_external_environment


@pytest.fixture
def owners(workspace_windows, qtbot, tmp_path):
    root = tmp_path / "code"
    root.mkdir()
    (root / "main.py").write_text("print('never executed')\n", encoding="utf-8")
    code = workspace_windows.create(output_dir=root, workspace_only=True)
    backend = code.codegen_widget.settings_manager
    settings = _FakeSettingsManager({"ai_agent.enabled": True})
    backend.get_setting, backend.set_setting = settings.get_setting, settings.set_setting
    def runtime(name):
        return AIAgentRuntime(settings_manager=backend,
            history_store=AgentHistoryStore(history_path=tmp_path / (name + ".jsonl"), mirror_project_history=False))
    leading = runtime("leading")
    target = AgentWorkspaceWindow(runtime=runtime("target"), context=AgentContextSnapshot(source="controlled_target", competence="application"),
        store=AgentWorkspaceStore(sessions_root=tmp_path / "target-sessions"),
        state_store=AgentWorkspaceStateStore(path=tmp_path / "target-state.json"))
    qtbot.addWidget(target)
    target.views.task_edit.setPlainText("  Human Agent draft  ")
    code.codegen_widget.chat_input.setPlainText("  Human Code draft  ")
    records = workspace_owner_registry().records(backend)
    refs = {row.kind: row.workspace_ref for row in records if row.kind in {"code", "agent"}}
    assert set(refs) == {"code", "agent"}
    return SimpleNamespace(code=code, agent=target, root=root, settings=backend, runtime=leading, refs=refs)


class _External:
    def __init__(self, owners, qtbot, tmp_path):
        self.runtime, self.qtbot = owners.runtime, qtbot
        self.context = AgentContextSnapshot(source="controlled_leading_agent", competence="application")
        self.session = ExternalAgentSession(self.runtime, status_provider=lambda: {"receipts": self.receipts})
        self.receipts, self.results, self.turn = [], [], 0
        self.session.result.connect(self.results.append)
        self.server = AuthenticatedLoopbackMcpServer(server_name="controlled_drafts", catalog=external_catalog, call_tool=self.session.call)
        self.server.__enter__()
        self.path = tmp_path / "private" / "connection.json"
        write_connection(self.path, self.server.config)
        self.client = ScrephClient(self.path)

    def call(self, name, arguments, *, mutate=False):
        if not self.session.waiting:
            self.turn += 1
            self.session.begin_turn(AgentChatRequest(f"draft-turn-{self.turn}", "driving-session",
                "Prepare exact draft edits in the separately selected workspace; never Send.",
                invocation_context={"surface": "application", "competence": "application"}), self.context)
        request = self.session.request
        result = payload(remote(self.qtbot, lambda: self.client.call(name, arguments)))
        assert result["status"] == ("preview" if mutate else "applied"), result
        if not mutate:
            return result["output"]
        self.qtbot.waitUntil(lambda: bool(self.results) and self.results[-1].request_id == request.request_id)
        proposal, = self.results[-1].proposed_actions
        candidate = ActionRequest(name, proposal["input_payload"], self.context, confirmed=True,
            request_id=proposal["action_id"], preview_token=proposal["preview_token"])
        owned = self.runtime.take_tool_preview(proposal["preview_token"], candidate,
            turn_id=request.request_id, task_id=request.request_id, context=self.context)
        assert owned is not None
        receipt = self.runtime.apply_action(owned)
        assert receipt.status is ActionStatus.APPLIED, receipt
        self.receipts.append({"kind": name, "status": receipt.status.value, "output": dict(receipt.output_payload)})
        observed = payload(remote(self.qtbot, self.client.status))
        return observed["task"]["receipts"][-1]["output"]

    def close(self):
        self.session.cancel()
        self.qtbot.waitUntil(lambda: self.session._cleanup_thread is not None and not self.session._cleanup_thread.is_alive())
        self.server.__exit__()
        remove_connection(self.path)


def test_http_actual_code_open_and_exact_code_agent_append_without_send(owners, qtbot, tmp_path):
    from jsonschema import Draft202012Validator
    for spec in workspace_draft_specs():
        Draft202012Validator.check_schema(spec.input_schema)
        assert owners.runtime.action_router.registry.get(spec.kind) is not None
    sent = []
    owners.agent.task_submitted.connect(sent.append)
    widget = owners.code.codegen_widget
    policy = (widget.codegen_chat_backend_combo.currentData(), widget.agent_tool_policy_combo.currentData(),
              widget.agent_terminal_approval_checkbox.isChecked())
    external = _External(owners, qtbot, tmp_path)
    try:
        catalog = external.call("workspace.drafts.list", {})
        assert {row["workspace_ref"] for row in catalog["workspaces"]} == set(owners.refs.values())
        code = external.call("workspace.drafts.inspect", {"workspace_ref": owners.refs["code"]})
        assert "text" not in code["snapshot"] and "transcript" not in code["snapshot"]
        opened = external.call("workspace.drafts.open_file", {"workspace_ref": owners.refs["code"],
            "expected_revision": code["revision"], "relative_path": "main.py"}, mutate=True)
        assert opened["receipt"]["opened"] and opened["receipt"]["document"]["path"] == "main.py"
        assert widget.editor_session_controller.active_text() == "print('never executed')\n"
        for kind, target in (("code", widget.chat_input), ("agent", owners.agent.views.task_edit)):
            inspected = external.call("workspace.drafts.inspect", {"workspace_ref": owners.refs[kind]})
            before = target.toPlainText()
            message = "  Keep every constraint.\n" * 3000 + "FINAL-CONSTRAINT  \n"
            assert len(message) > 70000
            staged = external.call("workspace.drafts.stage_task", {"workspace_ref": owners.refs[kind],
                "expected_revision": inspected["revision"], "message": message}, mutate=True)
            assert target.toPlainText() == before + "\n\n" + message
            assert staged["task_submitted"] is False and staged["receipt"]["task_submitted"] is False
            assert staged["receipt"]["editor_normalized"] is False
            inspected = external.call("workspace.drafts.inspect", {"workspace_ref": owners.refs[kind]})
            before = target.toPlainText()
            message = "CRLF\r\nparagraph\u2029tail\r"
            normalized = external.call("workspace.drafts.stage_task", {"workspace_ref": owners.refs[kind],
                "expected_revision": inspected["revision"], "message": message}, mutate=True)
            receipt = normalized["receipt"]
            assert receipt["editor_normalized"] is True
            assert receipt["requested_sha256"] == sha256((before + "\n\n" + message).encode("utf-8")).hexdigest()
            assert receipt["draft_sha256"] == sha256(target.toPlainText().encode("utf-8")).hexdigest()
        assert not sent and not owners.agent.is_chat_busy() and not widget._tasks.any_running()
        assert policy == (widget.codegen_chat_backend_combo.currentData(), widget.agent_tool_policy_combo.currentData(),
                          widget.agent_terminal_approval_checkbox.isChecked())
    finally:
        external.close()


def _preview(owners, kind="agent", operation="stage_task", **extra):
    adapter = owners.runtime.action_router.adapters["workspace_drafts"]
    spec = next(row for row in workspace_draft_specs() if row.kind == "workspace.drafts." + operation)
    inspect_spec = workspace_draft_specs()[1]
    context = AgentContextSnapshot(source="leading", session_id="owned-request")
    snapshot = adapter.apply(ActionRequest(inspect_spec.kind, {"workspace_ref": owners.refs[kind]}, context=context), inspect_spec)
    assert snapshot.status is ActionStatus.APPLIED, snapshot
    args = {"workspace_ref": owners.refs[kind], "expected_revision": snapshot.output_payload["revision"], **extra}
    args.update({"message": "Exact append"} if operation == "stage_task" else {"relative_path": "main.py"})
    request = ActionRequest(spec.kind, args, context=context, request_id="reviewed-request")
    preview = adapter.preview(request, spec)
    assert preview.status is ActionStatus.PREVIEW, preview
    return adapter, spec, replace(request, confirmed=True, preview_token=preview.preview_token)


@pytest.mark.parametrize("change", ["draft", "context", "conversation", "busy", "request", "payload", "closed"])
def test_agent_review_refuses_stale_or_cross_request_without_append(owners, monkeypatch, change):
    adapter, spec, request = _preview(owners)
    original_busy = owners.agent.is_chat_busy
    if change == "draft":
        owners.agent.views.task_edit.setPlainText("Human changed this draft")
    elif change == "context":
        owners.agent.set_invocation_context(replace(owners.agent.context, subject_id="other-subject"))
    elif change == "conversation":
        owners.agent.conversation_changed.emit("different-conversation")
    elif change == "busy":
        monkeypatch.setattr(owners.agent, "is_chat_busy", lambda: True)
    elif change == "request":
        request = replace(request, request_id="different-request")
    elif change == "payload":
        request = replace(request, input_payload={**request.input_payload, "message": "Changed message"})
    elif change == "closed":
        owners.agent.workspace_plugin_host.shutdown()
    before = owners.agent.views.task_edit.toPlainText()
    try:
        result = adapter.apply(request, spec)
        assert result.status is ActionStatus.BLOCKED, result
        assert owners.agent.views.task_edit.toPlainText() == before
    finally:
        if change == "busy":
            monkeypatch.setattr(owners.agent, "is_chat_busy", original_busy)


@pytest.mark.parametrize("change", ["project", "conversation", "draft", "draft_aba", "busy", "file"])
def test_code_review_refuses_changed_target(owners, monkeypatch, tmp_path, change):
    operation = "open_file" if change == "file" else "stage_task"
    adapter, spec, request = _preview(owners, "code", operation)
    widget = owners.code.codegen_widget
    original_busy = widget._tasks.any_running
    if change == "project":
        other = tmp_path / "different-workspace"
        other.mkdir()
        widget._output_dir = other
    elif change == "conversation":
        controller = widget.agent_conversation_replay_controller
        controller.set_identity(replace(controller.identity, conversation_id="different-conversation"))
    elif change == "draft":
        widget.chat_input.setPlainText("Human changed Code draft")
    elif change == "draft_aba":
        before = widget.chat_input.toPlainText()
        widget.chat_input.setPlainText("Temporary human edit")
        widget.chat_input.setPlainText(before)
    elif change == "busy":
        monkeypatch.setattr(widget._tasks, "any_running", lambda: True)
    elif change == "file":
        (owners.root / "main.py").write_text("changed after review", encoding="utf-8")
    before = widget.chat_input.toPlainText()
    try:
        result = adapter.apply(request, spec)
        assert result.status is ActionStatus.BLOCKED, result
        assert widget.chat_input.toPlainText() == before
    finally:
        if change == "busy":
            monkeypatch.setattr(widget._tasks, "any_running", original_busy)


def test_code_open_rejects_traversal_links_and_other_settings_owner(owners, tmp_path):
    adapter = owners.runtime.action_router.adapters["workspace_drafts"]
    inspected = adapter.apply(ActionRequest("workspace.drafts.inspect", {"workspace_ref": owners.refs["code"]}), workspace_draft_specs()[1])
    spec = workspace_draft_specs()[2]
    outside = tmp_path / "outside.py"
    outside.write_text("private fixture", encoding="utf-8")
    for path in ("../outside.py", str(outside), "C:outside.py", "main.py:stream", ".\\main.py"):
        result = adapter.preview(ActionRequest(spec.kind, {"workspace_ref": owners.refs["code"],
            "expected_revision": inspected.output_payload["revision"], "relative_path": path}), spec)
        assert result.status is ActionStatus.BLOCKED, result
    other = WorkspaceDraftsAgentAdapter(settings_manager=_FakeSettingsManager({}))
    result = other.apply(ActionRequest("workspace.drafts.inspect", {"workspace_ref": owners.refs["code"]}), workspace_draft_specs()[1])
    assert result.status is not ActionStatus.APPLIED
    link = owners.root / "link.py"
    try:
        link.symlink_to(outside)
    except OSError:
        # Windows without symlink privilege: directory junctions still exercise
        # the same owner component guard and do not require that privilege.
        import subprocess
        link = owners.root / "linked-directory"
        completed = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(tmp_path)], capture_output=True)
        assert completed.returncode == 0, completed.stderr
        relative = "linked-directory/outside.py"
    else:
        relative = "link.py"
    try:
        result = adapter.preview(ActionRequest(spec.kind, {"workspace_ref": owners.refs["code"],
            "expected_revision": inspected.output_payload["revision"], "relative_path": relative}), spec)
        assert result.status is ActionStatus.BLOCKED, result
    finally:
        link.rmdir() if link.is_junction() else link.unlink()


@pytest.mark.parametrize("kind", ["code", "agent"])
def test_append_then_owner_exception_is_failed_unknown_and_not_retried(owners, monkeypatch, kind):
    adapter, spec, request = _preview(owners, kind)
    composer = owners.code.codegen_widget.chat_input if kind == "code" else owners.agent.views.task_edit
    before = composer.toPlainText()
    original = composer.append_text
    calls = []
    def append_then_fail(text):
        original(text)
        calls.append(text)
        raise RuntimeError("controlled post-effect observer failure")
    with monkeypatch.context() as scoped:
        scoped.setattr(composer, "append_text", append_then_fail)
        result = adapter.apply(request, spec)
        assert result.status is ActionStatus.FAILED
        assert result.error_code == "agent.platform_execution_outcome_unknown"
        assert adapter.apply(request, spec).status is ActionStatus.BLOCKED
    assert calls == ["Exact append"]
    assert composer.toPlainText() == before + "\n\nExact append"
