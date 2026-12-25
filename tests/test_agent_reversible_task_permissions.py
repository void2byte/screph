"""Registry-backed authority and user-owned live action restrictions."""
from dataclasses import replace
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt

from ai_agent.contracts import ActionRequest, ActionSpec, ActionStatus, ActionRiskLevel
from ai_agent.settings_access import AIAgentSettingsAccess
from ai_agent.settings_schema import iter_ai_agent_specs
from tests.test_ai_agent_element_commands import commands
from tests.test_ai_agent_execution_permissions import _begin
from tests.test_ai_agent_task_lifecycle import window_for


@pytest.mark.parametrize("mode,permission,automatic", [
    ("manual", "full_access", False), ("delegated", "confirm", False),
    ("adaptive", "full_access", True), ("delegated", "full_access", True),
])
def test_new_registered_owner_action_needs_no_grant_allowlist(commands, tmp_path, qtbot, mode, permission, automatic):
    commands.settings.set_setting("codex_agent.permission_mode", permission)
    spec = ActionSpec("test_owner.reversible_edit", "canvas", "Owner action", adapter_key="test_owner",
                      risk_level=ActionRiskLevel.DESTRUCTIVE, permission_required=True,
                      input_schema={"type": "object", "properties": {}, "additionalProperties": False})
    commands.runtime.action_router.registry.register(spec)
    commands.runtime.action_router.adapters["test_owner"] = SimpleNamespace()
    window = window_for(commands, tmp_path, qtbot)
    try:
        _begin(window, mode=mode)
        delegated = window._delegated_execution
        if mode == "manual":
            assert delegated.grant is None
        else:
            assert spec.kind in delegated.grant.allowed_actions
            assert "canvas.delete_elements" in delegated.grant.allowed_actions
        delegated.queue([{"action_kind": spec.kind}])
        assert bool(delegated._records) is automatic
        assert spec.permission_required and spec.risk_level is ActionRiskLevel.DESTRUCTIVE
    finally:
        window.stop_task()
        window.close()


def test_defaults_allow_registered_actions_but_keep_explicit_user_restrictions(commands):
    policy = AIAgentSettingsAccess(commands.settings).load_policy()
    for gate in ("codegen_review", "automation_execution", "support_prepare_diagnostics",
                 "cv_mode_plan_mutation", "cv_mode_review", "cv_mode_export", "runtime_dependency_execute", "tree_module_apply"):
        assert policy.is_gate_enabled(gate)
    assert all(policy.is_action_enabled(spec.kind) for spec in commands.runtime.action_router.registry.specs())
    commands.settings.set_setting("ai_agent.policy.cv_mode_review_enabled", False)
    commands.settings.set_setting("ai_agent.policy.denied_actions", ["canvas.delete_elements"])
    policy = AIAgentSettingsAccess(commands.settings).load_policy()
    assert not policy.is_gate_enabled("cv_mode_review")
    assert not policy.is_action_enabled("canvas.delete_elements")
    assert policy.is_action_enabled("canvas.undo")


def test_live_user_denial_blocks_old_preview_and_read_without_reusing_token(commands):
    query = commands.service.query({"element_ids": ["2"]})
    request = ActionRequest("canvas.delete_elements", {"query_ref": query["query_ref"]}, commands.context)
    preview = commands.runtime.preview_action(request)
    assert preview.status is ActionStatus.PREVIEW
    commands.settings.set_setting("ai_agent.policy.denied_actions", ["canvas.delete_elements", "canvas.query_elements"])
    assert commands.runtime.preview_action(request).error_code == "agent.action_disabled"
    assert commands.runtime.preview_action(ActionRequest("canvas.query_elements", {}, commands.context)).error_code == "agent.action_disabled"
    approved = replace(request, confirmed=True, preview_token=preview.preview_token)
    assert commands.runtime.apply_action(approved).error_code == "agent.action_disabled"
    assert commands.history.stack.count() == 0 and "2" in commands.canvas.elements_cache
    commands.settings.set_setting("ai_agent.policy.denied_actions", [])
    assert commands.runtime.apply_action(approved).status is ActionStatus.BLOCKED


def test_full_access_does_not_expand_read_only_tool_scope(commands, tmp_path, qtbot):
    commands.settings.set_setting("codex_agent.permission_mode", "full_access")
    window = window_for(commands, tmp_path, qtbot)
    try:
        request = _begin(window)
        request = replace(request, invocation_context={
            "allowed_actions": ["canvas.query_elements"],
            "policy_gates": {"enforce_allowed_actions": True},
        })
        session = commands.runtime.create_tool_session(request, window.context)
        query = session.invoke("canvas.query_elements", {"element_ids": ["2"]})
        rejected = session.invoke("canvas.delete_elements", {"query_ref": query.payload["output"]["query_ref"]})
        assert rejected.payload["error_code"] == "agent.tool_not_allowed"
        assert commands.history.stack.count() == 0
        session.cancel()
    finally:
        window.stop_task()
        window.close()


@pytest.mark.parametrize("denied", ["canvas.delete_elements", [1], ["bad"], ["canvas.undo", "canvas.undo"]])
def test_invalid_action_restrictions_do_not_fall_back_to_all_allowed(commands, denied):
    commands.settings.set_setting("ai_agent.policy.denied_actions", denied)
    with pytest.raises(ValueError, match="restrictions"):
        AIAgentSettingsAccess(commands.settings).load_policy()
    spec = next(s for s in iter_ai_agent_specs() if s.key == "ai_agent.policy.denied_actions")
    with pytest.raises(ValueError):
        spec.validate(denied)


def test_action_permission_ui_search_persistence_unknown_ids_and_retranslation(commands, qtbot):
    from ai_agent.settings_tab import AIAgentSettingsTab
    commands.settings.set_setting("ai_agent.policy.denied_actions", ["canvas.delete_elements", "optional_plugin.old_action"])
    tab = AIAgentSettingsTab(commands.settings)
    qtbot.addWidget(tab)
    page = tab.action_permissions
    assert tab.open_section("actions")
    assert page.denied_actions() == ["canvas.delete_elements", "optional_plugin.old_action"]
    page.search.setText("canvas.delete_elements")
    visible = [page.tree.topLevelItem(i) for i in range(page.tree.topLevelItemCount())
               if not page.tree.topLevelItem(i).isHidden()]
    assert len(visible) == 1
    emitted = []
    tab.settings_changed.connect(emitted.append)
    visible[0].setCheckState(0, Qt.CheckState.Checked)
    assert emitted[-1]["ai_agent"]["policy"]["denied_actions"] == ["optional_plugin.old_action"]
    tab.retranslate_ui()
    assert page.denied_actions() == ["optional_plugin.old_action"]
    commands.settings.set_setting("ai_agent.policy.denied_actions", ["canvas.undo"])
    tab.load_config()
    assert page.denied_actions() == ["canvas.undo"]
    page.allow_all.click()
    assert tab.get_settings()["ai_agent"]["policy"]["denied_actions"] == []
