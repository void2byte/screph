"""Whole-program transitions stay with the live Selector owner."""
from dataclasses import replace
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QWidget, QVBoxLayout

from ai_agent.adapters.application_program_mode import ApplicationProgramModeAgentAdapter, application_program_mode_specs
from ai_agent.contracts import ActionRequest, ActionStatus, AgentContextSnapshot
from screen_selector.program_mode_transition_service import ProgramModeTransitionService
from screen_selector.selector.application.mode_transition_service import ModeTransitionService
from screen_selector.selector.application.selector_mode_settings import SELECTOR_APP_MODE_KEY
from settings_modules.tabs.program_mode_tab import ProgramModeSettingsTab
from ui_common.application_surfaces import application_surface_registry
from tests.test_program_mode_transition import _Settings, _owner, _SelectorRollbackFailingService


@pytest.fixture
def mode_owner(qtbot, monkeypatch):
    from screen_selector.selector.application import program_mode_workspace_refresh as refresh
    monkeypatch.setattr(refresh, "refresh_cv_mode_workspaces", lambda panel, context: ())
    settings = _Settings()
    owner = QWidget()
    qtbot.addWidget(owner)
    for key, value in vars(_owner(settings)).items():
        if key != "mode_transition_service":
            setattr(owner, key, value)
    owner.mode_transition_service = ModeTransitionService(owner, settings)
    owner.program_mode_transition_service = ProgramModeTransitionService(owner=owner, settings_manager=settings,
        workspace_projection=refresh.ProgramModeWorkspaceProjection(owner))
    ref = application_surface_registry().register("selector", owner, settings)
    adapter = ApplicationProgramModeAgentAdapter(settings_manager=settings)
    return adapter, owner, settings, ref


def spec(kind):
    return next(item for item in application_program_mode_specs() if item.kind == kind)


def read(adapter, ref):
    request = ActionRequest("application.read_program_mode", {"surface_ref": ref})
    result = adapter.apply(request, spec(request.kind))
    assert result.status is ActionStatus.APPLIED
    return result.output_payload


def prepared(adapter, ref, mode="industrial"):
    state = read(adapter, ref)
    request = ActionRequest("application.set_program_mode", {"surface_ref": ref,
        "mode": mode, "expected_revision": state["revision"]},
        context=AgentContextSnapshot("selector", competence="application", session_id="turn"), request_id="turn:mode")
    preview = adapter.preview(request, spec(request.kind))
    assert preview.status is ActionStatus.PREVIEW
    assert preview.preview_token
    return replace(request, confirmed=True, preview_token=preview.preview_token)


def test_read_and_preview_do_not_transition_and_apply_is_exactly_once(mode_owner, monkeypatch):
    adapter, owner, settings, ref = mode_owner
    state = read(adapter, ref)
    assert state["current"]["effective_mode"] == "general"
    assert {choice["mode"] for choice in state["choices"]} == {"general", "industrial", "gui_automation", "uav", "ground_robotics"}
    calls = []
    transition = owner.program_mode_transition_service.transition
    monkeypatch.setattr(owner.program_mode_transition_service, "transition", lambda mode: (calls.append(mode), transition(mode))[1])
    request = prepared(adapter, ref)
    assert not calls and not settings.writes
    result = adapter.apply(request, spec(request.kind))
    assert result.status is ActionStatus.APPLIED, result
    assert result.output_payload["current"]["effective_mode"] == "industrial"
    assert not result.output_payload["current"]["program_runtime"]["ready"]
    assert result.output_payload["mutation_applied"]
    assert calls == ["industrial"]
    assert adapter.apply(request, spec(request.kind)).status is ActionStatus.BLOCKED
    assert calls == ["industrial"]


def test_summary_names_mode_catalog_and_surface_and_follows_reviewed_transition(mode_owner, monkeypatch):
    from ai_agent.adapters.application_program_mode import selector_program_mode_summary
    adapter, owner, settings, ref = mode_owner
    owner.cv_panel_widget.mw = owner  # the live CV panel reads settings through its window
    calls = []
    transition = owner.program_mode_transition_service.transition
    monkeypatch.setattr(owner.program_mode_transition_service, "transition",
                        lambda mode: (calls.append(mode), transition(mode))[1])
    summary = selector_program_mode_summary(owner, choices=True)
    assert summary["program_mode"] == "general" and summary["surface_ref"] == ref
    assert summary["markup_catalog_id"] == "general_image" and "REGION" in summary["markup_type_ids"]
    choices = {choice["mode"]: choice for choice in summary["choices"]}
    assert choices["industrial"]["markup_catalog_id"] == "industrial"
    assert choices["gui_automation"]["markup_catalog_id"] == "gui_automation"
    assert "application.set_program_mode" in summary["switch"]
    assert not calls and not settings.writes
    request = prepared(adapter, ref)
    assert adapter.apply(request, spec(request.kind)).status is ActionStatus.APPLIED
    assert calls == ["industrial"]
    after = selector_program_mode_summary(owner)
    assert after["program_mode"] == "industrial" and after["markup_catalog_id"] == "industrial"
    assert "REGION" not in after["markup_type_ids"] and "choices" not in after


def test_broker_reads_program_mode_without_a_task_or_effect(mode_owner, qapp, qtbot, tmp_path, monkeypatch):
    from PySide6.QtCore import QObject
    from ai_agent.external.bootstrap import ApplicationControl
    from ai_agent.external.control_catalog import control_catalog
    from ai_agent.external.server_instructions import APPLICATION_MCP_INSTRUCTIONS
    _adapter, owner, settings, ref = mode_owner
    owner.cv_panel_widget.mw = owner
    application = QObject()
    application.app = qapp
    directory = tmp_path / "control"
    directory.mkdir()
    control = ApplicationControl(application, directory, start_transport=False)
    try:
        control.mark_ready()
        monkeypatch.setattr(control, "_selector", lambda: owner)
        reply = control._execute("screph_app_program_mode", {})
        assert reply["status"] == "observed" and reply["surface_ref"] == ref
        assert reply["program_mode"] == "general" and reply["markup_catalog_id"] == "general_image"
        assert {choice["mode"] for choice in reply["choices"]} >= {"industrial", "gui_automation"}
        assert not settings.writes and not control._tasks
        owner.program_mode_transition_service = None
        assert control._execute("screph_app_program_mode", {})["error_code"] == "agent.control.program_mode_unavailable"
    finally:
        control.close()
        qtbot.waitUntil(lambda: not control._cleanup.is_alive(), timeout=20000)
    spec_ = next(item for item in control_catalog() if item.name == "screph_app_program_mode")
    assert spec_.input_schema["properties"] == {}
    assert "application.set_program_mode" in spec_.description
    assert "screph_app_program_mode" in APPLICATION_MCP_INSTRUCTIONS


@pytest.mark.parametrize("change", ["manual", "service", "close", "unregister", "stop", "context"])
def test_changed_authority_blocks_before_any_new_transition(mode_owner, change):
    adapter, owner, settings, ref = mode_owner
    request = prepared(adapter, ref)
    if change == "manual":
        owner.program_mode_transition_service.transition("gui_automation")
    elif change == "service":
        owner.program_mode_transition_service = ProgramModeTransitionService(owner=owner, settings_manager=settings)
    elif change == "close":
        owner._selector_close_accepted = True
    elif change == "unregister":
        application_surface_registry().unregister(ref)
    elif change == "stop":
        adapter.discard_preview_token(request.preview_token)
    else:
        request = replace(request, context=replace(request.context, session_id="other"))
    before = list(settings.writes)
    assert adapter.apply(request, spec(request.kind)).status is ActionStatus.BLOCKED
    assert settings.writes == before
    assert adapter.apply(request, spec(request.kind)).status is ActionStatus.BLOCKED


def test_owner_failed_transition_receipt_preserves_actual_rollback_state(mode_owner):
    adapter, owner, settings, ref = mode_owner
    request = prepared(adapter, ref)
    settings.reject_keys.add(SELECTOR_APP_MODE_KEY)
    result = adapter.apply(request, spec(request.kind))
    assert result.status is ActionStatus.FAILED
    assert result.output_payload["transition"]["status"] == "failed_rolled_back"
    assert result.output_payload["transition"]["rollback_result"]["ok"]
    assert result.output_payload["current"]["effective_mode"] == "general"
    assert result.output_payload["mutation_applied"] is False


def test_owner_partial_failure_is_failed_with_actual_unresolved_snapshot(mode_owner):
    adapter, owner, settings, ref = mode_owner
    owner.mode_transition_service = _SelectorRollbackFailingService()
    owner.program_mode_transition_service = ProgramModeTransitionService(owner=owner,
        settings_manager=settings, selector_transition_service=owner.mode_transition_service)
    request = prepared(adapter, ref)
    result = adapter.apply(request, spec(request.kind))
    assert result.status is ActionStatus.FAILED
    assert not result.output_payload["transition"]["rollback_result"]["ok"]
    assert result.output_payload["current"]["effective_mode"] == ""
    assert result.output_payload["mutation_applied"] is True


def test_workspace_exception_reports_owner_rollback_instead_of_blocked(mode_owner, monkeypatch):
    from screen_selector.selector.application import program_mode_workspace_refresh as refresh
    adapter, owner, settings, ref = mode_owner
    request = prepared(adapter, ref)
    monkeypatch.setattr(refresh, "refresh_cv_mode_workspaces", lambda panel, context: ("refresh_failure",))
    result = adapter.apply(request, spec(request.kind))
    assert result.status is ActionStatus.FAILED
    assert result.output_payload["transition_exception"] == ""
    assert result.output_payload["transition"]["status"] == "partial_failed"
    assert result.output_payload["current"]["effective_mode"] == "general"


def test_existing_settings_page_refreshes_and_supplies_real_button(mode_owner, qtbot):
    adapter, owner, settings, ref = mode_owner
    window = QWidget()
    qtbot.addWidget(window)
    layout = QVBoxLayout(window)
    tab = ProgramModeSettingsTab(settings, active_element_selector=owner, parent=window)
    layout.addWidget(tab)
    window.settings_tab = SimpleNamespace(program_mode_tab=tab)
    application_surface_registry().register("settings", window, settings)
    window.show()
    request = prepared(adapter, ref)
    result = adapter.apply(request, spec(request.kind))
    assert result.output_payload["ui_refreshed"] == {"count": 1, "complete": True}
    assert tab._mode_buttons["industrial"].isChecked()
    step = adapter.presentation_steps(request, result)[0]
    assert step.resolve() is tab._mode_buttons["industrial"]
    owner._selector_close_accepted = True
    assert not step.is_current()
    assert adapter.presentation_steps(request, result) is None


def test_wrong_surface_scope_and_unselectable_profile_never_transition(mode_owner, qtbot):
    adapter, owner, settings, ref = mode_owner
    other = QWidget()
    qtbot.addWidget(other)
    wrong = application_surface_registry().register("settings", other, settings)
    assert adapter.apply(ActionRequest("application.read_program_mode", {"surface_ref": wrong}), spec("application.read_program_mode")).status is ActionStatus.BLOCKED
    foreign = ApplicationProgramModeAgentAdapter(settings_manager=_Settings())
    assert foreign.apply(ActionRequest("application.read_program_mode", {"surface_ref": ref}), spec("application.read_program_mode")).status is ActionStatus.BLOCKED
    state = read(adapter, ref)
    unavailable = next((choice for choice in state["choices"] if not choice["selectable"]), None)
    if unavailable is not None:
        request = ActionRequest("application.set_program_mode", {"surface_ref": ref, "mode": unavailable["mode"], "expected_revision": state["revision"]})
        assert adapter.preview(request, spec(request.kind)).status is ActionStatus.BLOCKED
    assert not settings.writes


def test_tool_session_stop_revokes_program_mode_proposal(mode_owner, tmp_path):
    from ai_agent import AIAgentRuntime
    from ai_agent.chat.contracts import AgentChatRequest
    from ai_agent.history import AgentHistoryStore
    adapter, owner, settings, ref = mode_owner
    settings.values.update({"ai_agent.enabled": True})
    runtime = AIAgentRuntime(settings_manager=settings, history_store=AgentHistoryStore(
        history_path=tmp_path / "mode-history.jsonl", mirror_project_history=False))
    runtime.action_router.adapters[adapter.key] = adapter
    owner.ai_agent_runtime = runtime
    context = AgentContextSnapshot("selector", competence="application", session_id="mode")
    request = AgentChatRequest("turn", "mode", "Change mode", invocation_context={"competence": "application",
        "allowed_actions": ["application.read_program_mode", "application.set_program_mode"]})
    session = runtime.create_tool_session(request, context)
    state = session.invoke("application.read_program_mode", {"surface_ref": ref}).payload["output"]
    proposal = session.invoke("application.set_program_mode", {"surface_ref": ref, "mode": "industrial",
        "expected_revision": state["revision"]}).proposed_actions[0]
    session.cancel()
    approved = ActionRequest(proposal["kind"], proposal["input_payload"], context=context,
        request_id=proposal["action_id"], confirmed=True, preview_token=proposal["preview_token"])
    assert runtime.apply_action(approved).status is ActionStatus.BLOCKED
    assert not settings.writes
