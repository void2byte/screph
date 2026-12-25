"""The native input stop is visible to agents and cannot resume by delegation."""
from dataclasses import replace

import pytest

from ai_agent.adapters.dialogs import DialogsAgentAdapter, dialog_specs, input_safety_snapshot
from ai_agent.action_registry import build_default_action_registry
from ai_agent.chat.tool_dispatcher import AgentToolDispatcher
from ai_agent.chat.tool_session import ToolExecution
from ai_agent.contracts import ActionRequest, ActionStatus, AgentContextSnapshot
from screph_input.input_devices import emergency
from tests.input_safety_test_support import ReadySafetyHost, SafetyClock


@pytest.fixture
def safety(monkeypatch):
    started = []
    class Platform(ReadySafetyHost):
        def start(self):
            started.append(True)
            super().start()
        def assert_dispatch_ready(self):
            if not started:
                raise RuntimeError("Test owner was not started")
    owner = emergency.InputSafetyCoordinator(platform_factory=Platform, _clock=SafetyClock())
    monkeypatch.setattr(emergency, "_GLOBAL", owner)
    return owner, started


def request_for(button, snapshot):
    return ActionRequest("dialogs.respond_input_safety", {
        "dialog_id": snapshot["dialog"]["dialog_id"],
        "generation": snapshot["dialog"]["generation"], "button": button},
        AgentContextSnapshot(source="application", competence="application"))


def wait_release(qtbot, owner):
    owner.service_latch()
    qtbot.waitUntil(lambda: owner.status().release_status == "confirmed")


def test_read_and_notification_do_not_start_input_without_qt_registry(safety, monkeypatch, qapp):
    owner, started = safety
    from ui_common import agent_dialogs
    monkeypatch.setattr(agent_dialogs, "dialog_registry", lambda: None)
    before = input_safety_snapshot()
    spec = next(x for x in dialog_specs() if x.kind == "dialogs.input_safety")
    adapter = DialogsAgentAdapter()
    result = adapter.preview(ActionRequest(spec.kind, {},
        AgentContextSnapshot(source="application", competence="application")), spec)
    assert result.status is ActionStatus.APPLIED
    assert before["status"]["platform_status"] == "not_started" and not started
    assert before["status"]["phase"] == "idle" and not before["status"]["armed"]
    assert before["status"]["remaining_ms"] == 0
    execution = ToolExecution({"status": "applied", "output": {"committed": True}})
    notified = AgentToolDispatcher._with_dialogs(execution)
    assert notified.payload["output"] == {"committed": True}
    assert notified.payload["input_safety"]["status"]["execution_ref"] == owner.status().execution_ref
    assert not started


def test_native_panic_appears_without_qt_dialog_and_close_retains_latch(safety, qtbot):
    owner, started = safety
    owner.latch("Escape x3")
    wait_release(qtbot, owner)
    snapshot = input_safety_snapshot()
    assert snapshot["dialog"]["pending"] and snapshot["status"]["state"] == "latched"
    assert not started
    adapter = DialogsAgentAdapter()
    spec = next(x for x in dialog_specs() if x.kind == "dialogs.respond_input_safety")
    request = request_for("close", snapshot)
    preview = adapter.preview(request, spec)
    assert preview.status is ActionStatus.PREVIEW and preview.requires_confirmation
    response = adapter.apply(replace(request, confirmed=True, preview_token=preview.preview_token), spec)
    assert response.status is ActionStatus.APPLIED
    assert response.output_payload["receipt"]["status"] == "close_requested"
    assert owner.status().state == "latched"
    assert owner.status().generation == snapshot["dialog"]["generation"]
    assert adapter.apply(replace(request, confirmed=True, preview_token=preview.preview_token), spec).status is ActionStatus.BLOCKED


def test_continue_needs_exact_review_and_old_ticket_never_revives(safety, qtbot):
    owner, _ = safety
    old = owner.capture_ticket()
    owner.latch("Escape x3")
    wait_release(qtbot, owner)
    adapter = DialogsAgentAdapter()
    spec = next(x for x in dialog_specs() if x.kind == "dialogs.respond_input_safety")
    request = request_for("continue", input_safety_snapshot())
    assert adapter.apply(replace(request, confirmed=True), spec).status is ActionStatus.BLOCKED
    preview = adapter.preview(request, spec)
    assert preview.status is ActionStatus.PREVIEW
    response = adapter.apply(replace(request, confirmed=True, preview_token=preview.preview_token), spec)
    assert response.status is ActionStatus.APPLIED and owner.status().state == "ready"
    with pytest.raises(emergency.InputEmergencyStopped):
        owner.check(old)


def test_changed_owner_state_revokes_prepared_response(safety, qtbot):
    owner, _ = safety
    owner.capture_ticket()
    owner.latch("Escape x3")
    wait_release(qtbot, owner)
    adapter = DialogsAgentAdapter()
    spec = next(x for x in dialog_specs() if x.kind == "dialogs.respond_input_safety")
    snapshot = input_safety_snapshot()
    request = request_for("finish", snapshot)
    preview = adapter.preview(request, spec)
    owner.resolve_dialog(dialog_id=snapshot["dialog"]["dialog_id"],
        generation=snapshot["dialog"]["generation"], button="close")
    response = adapter.apply(replace(request, confirmed=True, preview_token=preview.preview_token), spec)
    assert response.status is ActionStatus.BLOCKED and owner.status().state == "latched"


def test_operator_response_declares_its_user_answer_requirement():
    assert build_default_action_registry().get("dialogs.respond_input_safety").requires_user_response
    assert "dialogs.respond_input_safety" in {x.kind for x in dialog_specs()}


def test_failed_input_notification_preserves_domain_receipt(safety, monkeypatch, qapp):
    import ai_agent.adapters.dialogs as adapter
    from ui_common import agent_dialogs
    monkeypatch.setattr(agent_dialogs, "dialog_registry", lambda: None)
    monkeypatch.setattr(adapter, "input_safety_snapshot", lambda: (_ for _ in ()).throw(RuntimeError("unavailable")))
    result = AgentToolDispatcher._with_dialogs(ToolExecution({"output": {"receipt_id": "retained"}}))
    assert result.payload["output"] == {"receipt_id": "retained"}
    assert result.payload["input_safety"]["error_code"] == "dialogs.input_safety_snapshot_unavailable"


def test_authenticated_mcp_reports_exact_owner_and_exposes_stop_without_resume(safety, qtbot, qapp, tmp_path):
    from PySide6.QtCore import QObject
    from ai_agent.external.bootstrap import ApplicationControl
    from ai_agent.external.client import ScrephClient
    from tests.test_agent_external_session import payload, remote
    owner, started = safety
    application = QObject()
    application.app = qapp
    directory = tmp_path / "control"
    directory.mkdir()
    broker = ApplicationControl(application, directory)
    try:
        client = ScrephClient(broker.descriptor)
        snapshot = payload(remote(qtbot, lambda: client.tool("screph_app_input_safety")))
        assert snapshot["status"]["execution_ref"] == owner.status().execution_ref
        assert snapshot["status"]["phase"] == "idle" and not snapshot["status"]["armed"]
        assert not started
        stopped = payload(remote(qtbot, lambda: client.tool("screph_app_input_emergency_stop", {"reason": "operator test"})))
        assert stopped["status"] == "stop_requested" and owner.status().state == "latched"
        status = payload(remote(qtbot, lambda: client.tool("screph_app_status")))
        assert status["input_safety"]["dialog"]["pending"]
        names = {x["name"] for x in remote(qtbot, lambda: client.rpc("tools/list"))["tools"]}
        assert not any("resume" in x or "continue" in x for x in names)
        assert not started
    finally:
        broker.close()
        qtbot.waitUntil(lambda: not broker._cleanup.is_alive(), timeout=20000)
