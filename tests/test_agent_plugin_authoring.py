"""External authoring is a typed proposal using the current Agent lease."""
from dataclasses import replace
from threading import Event, get_ident
from types import SimpleNamespace

import pytest

from ai_agent.adapters.plugins import PluginsAgentAdapter
from ai_agent.contracts import ActionRequest, ActionResult, ActionStatus
from ai_agent.chat.tool_session import ToolCallCancelled
from ai_agent.tools.service import AgentApplicationToolService
from tests.test_agent_application_tools import approved, runtime_for, session_for
from ai_agent.chat.artifact_consent import ArtifactPolicy
from ai_agent.chat.contracts import AgentChatRequest
from ai_agent.contracts import AgentContextSnapshot
from ai_agent.ui.delegated_execution import DelegatedTaskExecution
from PySide6.QtWidgets import QLabel, QWidget


ARGUMENTS = {"plugin_id": "example.inspection", "title": "Inspection",
             "objective": "Create a recurring inspection UI"}


class AuthoringOwner:
    def __init__(self, tmp_path, *, opens=True):
        self.path = tmp_path / "external-plugins" / "example.inspection"
        self.prepared = []
        self.opened = []
        self.opens = opens
        self.worker_threads = []
        self.open_threads = []
        self.started = Event()
        self.release = None

    def prepare_authoring(self, **arguments):
        self.worker_threads.append(get_ident())
        self.started.set()
        if self.release is not None:
            assert self.release.wait(5), "test did not release its worker"
        self.prepared.append(arguments)
        return {"path": str(self.path), "state": "prepared", "code_task": "UI_TASK.md",
                "cdk_root": str(self.path / "cdk")}

    def authoring_draft(self, path):
        self.worker_threads.append(get_ident())
        return {"path": path, "message": "Prepared UI task"}

    def open_authoring_draft(self, draft, *, settings_manager=None):
        self.open_threads.append(get_ident())
        self.opened.append(draft["path"])
        return {"opened": self.opens, "task_submitted": False}


def runtime_with_owner(tmp_path):
    runtime = runtime_for(tmp_path)
    owner = AuthoringOwner(tmp_path)
    runtime.action_router.adapters["plugins"] = PluginsAgentAdapter(
        authoring=owner, settings_manager=runtime.settings_manager)
    return runtime, owner


def accept(runtime):
    context = AgentContextSnapshot("settings", competence="application", session_id="app")
    request = ActionRequest("plugins.prepare_authoring", ARGUMENTS, context=context, request_id="owned-turn")
    preview = runtime.preview_action(request)
    accepted = replace(request, confirmed=True, preview_token=preview.preview_token)
    result = runtime.apply_action(accepted)
    assert result.status is ActionStatus.APPLIED
    assert result.output_payload["state"] == "pending"
    return accepted, result.output_payload["operation_ref"]


def settled(qtbot, runtime, operation_ref):
    adapter = runtime.action_router.adapters["plugins"]
    qtbot.waitUntil(lambda: adapter._operations[operation_ref].controller is None, timeout=10000)


def task_waiter(qtbot, runtime, request, operation_ref, *, start=True):
    window = QWidget()
    qtbot.addWidget(window)
    window.runtime, window.context = runtime, request.context
    window._task_state = SimpleNamespace(task_id="task", request=AgentChatRequest(
        "task", "app", "Build plugin UI", metadata={"task_mode": "manual"}))
    execution = DelegatedTaskExecution(window)
    window._delegated_execution = execution
    waiter = execution.waiter
    waiter.completed.disconnect(execution._job_completed)
    waiter.failed.disconnect(execution._job_failed)
    completed, failed = [], []
    waiter.completed.connect(completed.append)
    waiter.failed.connect(failed.append)
    if start:
        waiter.start("plugins.authoring_status", {"operation_ref": operation_ref}, origin_request=request)
    return window, waiter, completed, failed


def status(runtime, request, operation_ref):
    return runtime.apply_action(ActionRequest("plugins.authoring_status",
        {"operation_ref": operation_ref}, context=request.context))


@pytest.mark.parametrize("extra", [
    {"path": "C:/arbitrary"}, {"cdk_root": "C:/private"}, {"host": "unknown"},
    {"plugin_id": "../../outside"}, {"objective": ""}, {"title": ""}, {"title": "x" * 161},
])
def test_schema_rejects_path_authority_and_invalid_requests(qtbot, tmp_path, extra):
    runtime, owner = runtime_with_owner(tmp_path)
    result = runtime.preview_action(ActionRequest("plugins.prepare_authoring", {**ARGUMENTS, **extra}))
    assert result.error_code == "agent.invalid_tool_arguments"
    assert not owner.prepared and not owner.opened


def test_preview_is_passive_exact_one_use_and_confirmation_required(qtbot, tmp_path):
    runtime, owner = runtime_with_owner(tmp_path)
    request = ActionRequest("plugins.prepare_authoring", ARGUMENTS, request_id="owned-turn")
    preview = runtime.preview_action(request)
    assert preview.status is ActionStatus.PREVIEW and preview.preview_token
    assert not owner.prepared and not owner.opened
    assert runtime.apply_action(replace(request, preview_token=preview.preview_token)).requires_confirmation
    changed = replace(request, confirmed=True, preview_token=preview.preview_token,
                      input_payload={**ARGUMENTS, "objective": "Another task"})
    assert runtime.apply_action(changed).status is ActionStatus.BLOCKED
    assert not owner.prepared and not owner.opened
    # A mismatch consumes that proposal. Only a new exact proposal can apply.
    preview = runtime.preview_action(request)
    accepted = replace(request, confirmed=True, preview_token=preview.preview_token)
    result = runtime.apply_action(accepted)
    assert result.status is ActionStatus.APPLIED
    assert result.output_payload["state"] == "pending" and not owner.opened
    operation_ref = result.output_payload["operation_ref"]
    settled(qtbot, runtime, operation_ref)
    assert owner.prepared == [{**ARGUMENTS, "host": "code"}]
    # A plain approved action/history receipt cannot borrow a live task.
    assert status(runtime, request, operation_ref).output_payload["state"] == "prepared"
    assert not owner.opened
    assert result.output_payload["task_submitted"] is False
    assert result.output_payload["connected"] is False
    assert runtime.apply_action(accepted).status is ActionStatus.BLOCKED
    assert len(owner.prepared) == 1


def test_prepared_package_follows_the_interface_language(qtbot, tmp_path):
    runtime, owner = runtime_with_owner(tmp_path)
    runtime.settings_manager.set_setting("language", "en_US")
    _accepted, operation_ref = accept(runtime)
    settled(qtbot, runtime, operation_ref)
    assert owner.prepared == [{**ARGUMENTS, "host": "code", "locale": "en_US"}]


@pytest.mark.parametrize("revocation", ["cancel", "owner_change"])
def test_real_agent_session_catalog_proposal_and_revocation(qtbot, tmp_path, revocation):
    runtime, owner = runtime_with_owner(tmp_path)
    session = session_for(runtime)
    service = AgentApplicationToolService(session, policy=ArtifactPolicy())
    try:
        catalog = service.describe_catalog()
        assert "plugins.prepare_authoring" in {row["name"] for row in catalog["tools"]}
        execution = service.invoke("plugins.prepare_authoring", ARGUMENTS)
        assert execution.payload["status"] == "preview"
        assert len(execution.proposed_actions) == 1
        assert not owner.prepared and not owner.opened
        with pytest.raises(ToolCallCancelled):
            service.invoke("plugins.prepare_authoring", ARGUMENTS)
        request = approved(execution.proposed_actions[0], session.context)
        if revocation == "cancel":
            session.cancel()
        else:
            runtime.action_router.adapters["plugins"] = PluginsAgentAdapter(authoring=AuthoringOwner(tmp_path))
        assert runtime.apply_action(request).status is ActionStatus.BLOCKED
        assert not owner.prepared and not owner.opened
    finally:
        service.close()
        session.cancel()


def test_partial_code_open_failure_retains_prepared_receipt_without_retry(qtbot, tmp_path):
    runtime, owner = runtime_with_owner(tmp_path)
    owner.opens = False
    accepted, operation_ref = accept(runtime)
    _window, waiter, completed, failed = task_waiter(qtbot, runtime, accepted, operation_ref)
    settled(qtbot, runtime, operation_ref)
    waiter._poll()
    result = status(runtime, accepted, operation_ref)
    assert result.output_payload["state"] == "failed" and failed and not completed
    assert result.output_payload["prepared"]["path"] == str(owner.path)
    assert result.output_payload["task_submitted"] is False
    assert runtime.apply_action(accepted).status is ActionStatus.BLOCKED
    assert len(owner.prepared) == len(owner.opened) == 1


def test_worker_prepare_then_exact_live_waiter_opens_once_without_another_permission(qtbot, tmp_path):
    runtime, owner = runtime_with_owner(tmp_path)
    accepted, operation_ref = accept(runtime)
    _window, waiter, completed, failed = task_waiter(qtbot, runtime, accepted, operation_ref)
    settled(qtbot, runtime, operation_ref)
    assert owner.worker_threads and all(thread != get_ident() for thread in owner.worker_threads)
    for _ in range(2):
        assert status(runtime, accepted, operation_ref).output_payload["state"] == "prepared"
    assert not owner.opened
    waiter._poll()
    assert not failed and completed[0]["output"]["state"] == "completed"
    assert owner.open_threads == [get_ident()]
    assert owner.opened == [str(owner.path)]
    waiter._poll()
    for _ in range(2):
        assert status(runtime, accepted, operation_ref).output_payload["state"] == "completed"
    assert owner.opened == [str(owner.path)]
    with pytest.raises(ValueError, match="scope_changed"):
        runtime.action_router.adapters["plugins"].claim_owned_operation(accepted, operation_ref)


def test_stop_during_slow_prepare_preserves_receipt_without_gui_open(qtbot, tmp_path):
    runtime, owner = runtime_with_owner(tmp_path)
    owner.release = Event()
    accepted, operation_ref = accept(runtime)
    _window, waiter, completed, failed = task_waiter(qtbot, runtime, accepted, operation_ref)
    qtbot.waitUntil(owner.started.is_set)
    # Stop uses the existing originating task waiter; it never blocks the GUI.
    waiter.cancel(cancel_owner=True)
    owner.release.set()
    settled(qtbot, runtime, operation_ref)
    waiter._poll()
    receipt = status(runtime, accepted, operation_ref).output_payload
    assert receipt["state"] == "cancelled"
    assert receipt["prepared"]["path"] == str(owner.path)
    assert not owner.opened and not completed and not failed


@pytest.mark.parametrize("change", ["revoked", "adapter", "owner", "session", "project", "task", "settings"])
def test_completed_prepare_cannot_open_after_scope_is_revoked(qtbot, tmp_path, change):
    runtime, owner = runtime_with_owner(tmp_path)
    accepted, operation_ref = accept(runtime)
    window, waiter, completed, failed = task_waiter(qtbot, runtime, accepted, operation_ref)
    settled(qtbot, runtime, operation_ref)
    assert not owner.opened
    adapter = runtime.action_router.adapters["plugins"]
    if change == "revoked":
        window._delegated_execution.revoke("Stop")
    elif change == "adapter":
        runtime.action_router.adapters["plugins"] = PluginsAgentAdapter(authoring=AuthoringOwner(tmp_path))
    elif change == "owner":
        adapter._authoring = AuthoringOwner(tmp_path)
    elif change == "session":
        window.context = replace(window.context, session_id="different")
    elif change == "project":
        window.context = replace(window.context, project_path="different")
    elif change == "task":
        window._task_state.task_id = "different"
    else:
        runtime.settings_manager.set_setting("ai_agent.enabled", False)
    waiter._poll()
    assert not owner.opened and not completed
    if change != "revoked":
        assert failed
    assert adapter._operations[operation_ref].state == "cancelled"


def test_scope_less_or_changed_status_never_opens_and_cannot_claim_continuation(qtbot, tmp_path):
    runtime, owner = runtime_with_owner(tmp_path)
    accepted, operation_ref = accept(runtime)
    settled(qtbot, runtime, operation_ref)
    result = runtime.apply_action(ActionRequest("plugins.authoring_status", {"operation_ref": operation_ref}))
    assert result.status is ActionStatus.BLOCKED and not owner.opened
    adapter = runtime.action_router.adapters["plugins"]
    with pytest.raises(ValueError, match="scope_changed"):
        adapter.claim_owned_operation(replace(accepted, request_id="another-action"), operation_ref)
    with pytest.raises(ValueError, match="scope_changed"):
        adapter.continue_owned_operation(operation_ref, continuation=object(), context=accepted.context)
    assert status(runtime, accepted, operation_ref).output_payload["state"] == "prepared"


def test_existing_delegated_execution_observes_pending_action_without_model_polling(qtbot, tmp_path):
    runtime, owner = runtime_with_owner(tmp_path)
    accepted, operation_ref = accept(runtime)
    window, waiter, completed, failed = task_waiter(qtbot, runtime, accepted, operation_ref, start=False)
    window._task_state.phase = "ready_to_resume"
    window._task_state.decisions = [{"action_id": accepted.request_id}]
    window.views = SimpleNamespace(set_chat_input_enabled=lambda *a, **kw: None,
                                   status_label=QLabel(window))
    window._delegated_execution.observe_applied(accepted, ActionResult(
        ActionStatus.APPLIED, accepted.kind, "application",
        output_payload={"state": "pending", "operation_ref": operation_ref}))
    assert waiter.active and window._task_state.phase == "awaiting_job"
    settled(qtbot, runtime, operation_ref)
    waiter._poll()
    assert len(owner.opened) == 1 and not failed
    assert completed[0]["output"]["state"] == "completed"


def test_worker_draft_failure_keeps_created_receipt_and_does_not_open(qtbot, tmp_path):
    runtime, owner = runtime_with_owner(tmp_path)
    def failed_draft(_path):
        raise RuntimeError("private owner diagnostic must not reach model")
    owner.authoring_draft = failed_draft
    accepted, operation_ref = accept(runtime)
    _window, waiter, completed, failed = task_waiter(qtbot, runtime, accepted, operation_ref)
    settled(qtbot, runtime, operation_ref)
    waiter._poll()
    receipt = status(runtime, accepted, operation_ref).output_payload
    assert receipt["state"] == "failed" and receipt["prepared"]["path"] == str(owner.path)
    assert receipt["error_code"] == "agent.plugins.authoring_failed"
    assert "private owner" not in str(receipt)
    assert failed and not completed and not owner.opened


def test_actual_owner_exports_bundled_cdk_off_gui_and_stages_only_verified_worker_draft(
        qtbot, tmp_path, monkeypatch):
    from application_plugins import authoring
    from pathlib import Path
    if not (Path(authoring.__file__).parent / "resources/screph-cdk-v1.zip").is_file():
        pytest.skip("the CDK archive is not built; run scripts/dev/export_screph_cdk.py")
    runtime = runtime_for(tmp_path)
    monkeypatch.setattr(authoring, "default_plugins_root", lambda: tmp_path / "personal")
    prepared_threads, draft_threads, opened = [], [], []
    real_prepare, real_draft = authoring.prepare_authoring, authoring.authoring_draft
    def prepare(**args):
        prepared_threads.append(get_ident())
        return real_prepare(**args)
    def draft(path):
        draft_threads.append(get_ident())
        return real_draft(path)
    def stage(value, *, settings_manager=None):
        assert get_ident() == gui_thread and settings_manager is runtime.settings_manager
        assert "UI_TASK.md" in value["message"]
        opened.append(value)
        return {"opened": True, "task_submitted": False}
    gui_thread = get_ident()
    monkeypatch.setattr(authoring, "prepare_authoring", prepare)
    monkeypatch.setattr(authoring, "authoring_draft", draft)
    monkeypatch.setattr(authoring, "open_authoring_draft", stage)
    runtime.action_router.adapters["plugins"] = PluginsAgentAdapter(
        authoring=authoring, settings_manager=runtime.settings_manager)
    accepted, operation_ref = accept(runtime)
    _window, waiter, completed, failed = task_waiter(qtbot, runtime, accepted, operation_ref)
    settled(qtbot, runtime, operation_ref)
    receipt = status(runtime, accepted, operation_ref).output_payload
    root = Path(receipt["prepared"]["path"])
    assert root.is_relative_to(tmp_path / "personal")
    assert (root / "cdk" / "START_HERE.md").is_file()
    assert (root / "screph-plugin.json").is_file() and not opened
    waiter._poll()
    assert not failed and completed[0]["output"]["state"] == "completed"
    assert len(opened) == 1
    assert prepared_threads == draft_threads and prepared_threads[0] != gui_thread


def test_missing_owner_is_not_published_as_a_callable_tool(qtbot, tmp_path):
    runtime, _ = runtime_with_owner(tmp_path)
    runtime.action_router.adapters["plugins"] = PluginsAgentAdapter(authoring=object())
    session = session_for(runtime)
    try:
        assert "plugins.prepare_authoring" not in {row["name"] for row in session.catalog}
    finally:
        session.cancel()
