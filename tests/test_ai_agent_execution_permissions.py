"""User execution rights and task participation are independent authorities."""

from dataclasses import replace

import pytest

from ai_agent import ActionRequest
from ai_agent.chat.contracts import AgentChatRequest
from ai_agent.contracts import ActionStatus, ProposedAction
from tests.test_ai_agent_element_commands import commands as commands_fixture
from tests.test_ai_agent_task_lifecycle import window_for
from tests.test_ai_agent_cv_pipeline_code_authoring import _code_runtime, _publish, _apply

commands = commands_fixture


def test_composer_and_mcp_offer_the_same_two_modes(commands, tmp_path, qtbot):
    from ai_agent.external.control_catalog import control_catalog
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    window = window_for(commands, tmp_path, qtbot)
    combo = window.views.task_mode_combo
    spec = next(tool for tool in control_catalog() if tool.name == "screph_app_open_task")
    modes = spec.input_schema["properties"]["mode"]["enum"]
    assert modes == [combo.itemData(i) for i in range(combo.count())] == ["manual", "delegated"]
    assert [combo.itemText(i) for i in range(2)] == ["Запрашивать подтверждение", "Полный доступ"]
    assert combo.currentData() == "delegated" and combo.display_text() == "Полный доступ"
    QTest.keyClick(combo, Qt.Key.Key_Up)
    assert combo.currentData() == "manual" and combo.display_text() == "Спрашивать"
    QTest.keyClick(combo, Qt.Key.Key_Down)
    assert combo.currentData() == "delegated" and combo.display_text() == "Полный доступ"
    with pytest.raises(ValueError, match="invalid_task_mode"):
        _begin(window, mode="adaptive")
    with pytest.raises(ValueError, match="invalid_execution"):
        window.start_controlled_task("Test", execution="external", mode="adaptive", artifact_consent=False)
    window.close()


def test_composer_reflects_shared_limit_without_changing_code_permissions(commands, tmp_path, qtbot):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    window = window_for(commands, tmp_path, qtbot)
    combo = window.views.task_mode_combo
    preference = window.views.settings_view.permissions.mode
    assert combo.currentData() == "delegated"
    window.views.set_chat_input_enabled(False, can_stop=True)
    QTest.keyClick(preference, Qt.Key.Key_Down)
    assert commands.settings.get_setting("codex_agent.permission_mode") == "confirm"
    assert combo.currentData() == "delegated"
    window.views.set_chat_input_enabled(True, can_stop=False)
    assert combo.currentData() == "manual"
    assert not combo.model().item(1).isEnabled()
    assert "отключён" in combo.toolTip()
    QTest.keyClick(preference, Qt.Key.Key_Up)
    assert combo.model().item(1).isEnabled()
    assert combo.currentData() == "manual"
    assert commands.settings.get_setting("codex_agent.permission_mode") == "full_access"
    window.close()


def test_agent_settings_show_shared_permission_default_and_reload(commands, qtbot):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from ai_agent.settings_tab import AIAgentSettingsTab

    tab = AIAgentSettingsTab(commands.settings)
    qtbot.addWidget(tab)
    tab.show()
    combo = tab.permissions.mode
    assert combo.currentData() == "full_access"
    assert combo.currentText() == "Полный доступ"
    QTest.keyClick(combo, Qt.Key.Key_Down)
    assert commands.settings.get_setting("codex_agent.permission_mode") == "confirm"
    commands.settings.set_setting("codex_agent.permission_mode", "full_access")
    tab.load_config()
    tab.retranslate_ui()
    assert combo.currentData() == "full_access"


def _begin(window, *, mode="delegated", metadata=None):
    request = AgentChatRequest("permission-task", window.store.session_id,
                               "Create and run a CV code block", metadata=metadata or {})
    request = window._delegated_execution.begin(request, mode=mode)
    window._task_state.begin(request, {})
    return request


def test_external_full_access_reports_no_count_limit_and_honours_stop(commands, tmp_path, qtbot, monkeypatch):
    commands.settings.set_setting("codex_agent.permission_mode", "full_access")
    window = window_for(commands, tmp_path, qtbot)
    monkeypatch.setattr(window._chat_execution, "start_external", lambda *args, **kwargs: None)
    try:
        state = window.start_controlled_task("Inspect Canvas", execution="external",
                                             mode="delegated", artifact_consent=False)
        assert state["status"] == "running"
        delegation = state["task"]["delegation"]
        assert delegation["max_actions"] is None
        assert delegation["duration_seconds"] == 3600
        window.request_controlled_stop()
        assert window._delegated_execution.grant.revoked_reason == "stopped"
    finally:
        window.cancel_controlled_task()
        window.close()


def test_permission_is_captured_from_settings_not_model_or_later_preference(commands, tmp_path, qtbot):
    commands.settings.set_setting("codex_agent.permission_mode", "confirm")
    _runtime, panel = _code_runtime()
    commands.runtime.attach("cv", panel)
    window = window_for(commands, tmp_path, qtbot)
    request = _begin(window, metadata={"permission_mode": "full_access"})
    grant = window._delegated_execution.grant
    assert request.metadata["permission_mode"] == "confirm"
    assert "cv.review_pipeline_code" in grant.allowed_actions
    commands.settings.set_setting("codex_agent.permission_mode", "full_access")
    resumed = window._delegated_execution.decorate(replace(request, metadata={"permission_mode": "full_access"}))
    assert resumed.metadata["permission_mode"] == "confirm"
    assert resumed.metadata["delegated_task"]["max_actions"] == 64
    assert grant.summary()["permission_mode"] == "confirm"
    assert "cv.review_pipeline_code" in grant.allowed_actions
    fresh = _begin(window)
    assert grant.revoked_reason == "new_task"
    assert fresh.metadata["permission_mode"] == "full_access"
    assert fresh.metadata["delegated_task"]["max_actions"] is None
    assert "cv.review_pipeline_code" in window._delegated_execution.grant.allowed_actions
    window.stop_task()
    assert window._delegated_execution.grant.revoked_reason == "stopped"


@pytest.mark.parametrize("permission,task_mode,stale,expected", [
    ("full_access", "delegated", False, True),
    ("confirm", "manual", False, False),
    ("full_access", "manual", False, False),
    ("confirm", "delegated", False, False),
    ("full_access", "delegated", True, False),
])
def test_exact_code_review_uses_real_preview_and_permission_grant(
    commands, tmp_path, qtbot, monkeypatch, permission, task_mode, stale, expected,
):
    commands.settings.set_setting("codex_agent.permission_mode", permission)
    commands.settings.set_setting("ai_agent.action_display_mode", "quiet")
    _runtime, panel = _code_runtime()
    commands.runtime.attach("cv", panel)
    request, preview = _publish(commands.runtime, panel)
    assert _apply(commands.runtime, request, preview).status is ActionStatus.APPLIED
    window = window_for(commands, tmp_path, qtbot)
    monkeypatch.setattr(window, "_resume_after_confirmation", lambda: None)
    _begin(window, mode=task_mode)
    step = panel.pipeline_editor.get_spec().steps[1]
    review_request = ActionRequest(kind="cv.review_pipeline_code", request_id="permission-task:code-review", context=window.context, input_payload={
        "step_id": step.id, "source_digest": step.params["source_digest"],
        "source_contract_digest": step.params["source_contract_digest"]})
    preview = commands.runtime.preview_action(review_request)
    assert preview.status is ActionStatus.PREVIEW
    spec = commands.runtime.action_router.registry.get(review_request.kind)
    commands.runtime.register_tool_preview(
        review_request, token=preview.preview_token, adapter_key=spec.adapter_key,
        owner=commands.runtime.action_router.adapters[spec.adapter_key],
        turn_id=window._task_state.request.request_id,
        task_id=window._task_state.task_id, revisions=(), images=(),
    )
    records = window._append_proposed_action_records(proposed_actions=[ProposedAction(
        action_id=review_request.request_id, kind=review_request.kind, competence=spec.competence,
        human_title=spec.title, human_summary=spec.summary,
        input_payload=review_request.input_payload, preview_payload=preview.preview_payload,
        preview_token=preview.preview_token, risk_level=spec.risk_level, permission_required=True,
    )], context_payload=window._context_payload(), agent_message={"id": "test-message"})
    if stale:
        changed, changed_preview = _publish(commands.runtime, panel, source="def process(inputs):\n    return {}\n")
        assert _apply(commands.runtime, changed, changed_preview).status is ActionStatus.APPLIED
    window._task_state.phase = "awaiting_confirmation"
    window._task_state.pending_action_ids = {review_request.request_id}
    window._delegated_execution.queue(records)
    window._delegated_execution.apply_pending()
    assert panel.pipeline_editor.get_spec().steps[1].params["trusted_code"] is expected, (
        window._delegated_execution.summary(), window.store.load_actions(limit=3))
    if permission == "full_access" and task_mode != "manual":
        receipt = window._delegated_execution.grant.receipts[review_request.request_id]
        assert receipt["status"] == ("failed" if stale else "applied")
        events = list(window.store.iter_timeline())
        authority = next(row for row in events if row["kind"] == "delegated_action_authorized")
        assert authority["metadata"]["permission_mode"] == "full_access"
    else:
        assert window._task_state.pending_action_ids == {review_request.request_id}
        assert window._task_state.phase == "awaiting_confirmation"
