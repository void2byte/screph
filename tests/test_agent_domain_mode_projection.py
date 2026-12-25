from types import SimpleNamespace

import pytest

from ai_agent.adapters.cv import CVAgentAdapter
from ai_agent.adapters.cv_modes.projection import domain_action_available
from ai_agent.contracts import ActionRequest, ActionSpec, ActionStatus
from runtime.agent_skills.access import current_program_mode
from tests.test_program_mode_transition import _Settings


def panel(mode="general", selector=None):
    return SimpleNamespace(settings_manager=_Settings({
        "cv.app_mode": mode, "selector.app_mode": selector or mode,
    }))


@pytest.mark.parametrize("mode,domains", [
    ("general", {"general", "gui_automation", "industrial", "uav"}),
    ("gui_automation", {"gui_automation"}),
    ("industrial", {"industrial"}),
    ("uav", {"uav"}),
    ("ground_robotics", set()),
    ("unknown", set()),
])
def test_new_domain_actions_follow_same_projection_as_gui(mode, domains):
    owner = panel(mode)
    for domain in ("general", "gui_automation", "industrial", "uav", "ground_robotics"):
        assert domain_action_available(owner, f"cv.{domain}.create_plan_draft") == (domain in domains)
        assert domain_action_available(owner, f"cv.{domain}.summarize_run")
        assert domain_action_available(owner, f"cv.{domain}.prepare_export_draft")


def test_direct_agent_dispatch_cannot_bypass_mode_projection():
    owner = panel("gui_automation")
    adapter = CVAgentAdapter(owner)
    spec = ActionSpec(kind="cv.uav.create_plan_draft", competence="cv", title="new task", input_schema={"type": "object", "properties": {}})
    assert not adapter.action_is_available(spec)
    result = adapter.apply(ActionRequest(kind=spec.kind, confirmed=True), spec)
    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.cv.domain_action_unavailable"
    assert not hasattr(owner, "uav_cv_plan")


def test_misaligned_mode_rejects_new_action_and_unknown_skill_context():
    assert not domain_action_available(panel("uav", "general"), "cv.uav.create_plan_draft")
    assert current_program_mode(None) == ""
    assert current_program_mode(SimpleNamespace(get_setting=lambda key, default: default)) == ""


def test_tool_catalog_rechecks_projection_after_switch_without_replacing_owner():
    from ai_agent.chat.tool_session import AgentToolSession
    from ai_agent.settings_access import AIAgentSettingsAccess

    owner = panel()
    adapter = CVAgentAdapter(owner)
    spec = ActionSpec(kind="cv.uav.create_plan_draft", competence="cv", title="new task", input_schema={"type": "object", "properties": {}})
    session = object.__new__(AgentToolSession)
    session.runtime = SimpleNamespace(action_router=SimpleNamespace(policy=None),
                                      settings_access=AIAgentSettingsAccess(owner.settings_manager))
    session._adapters = {spec.adapter_key: adapter}
    session._specs = session._available_specs = {spec.kind: spec}
    session._active_competence = "cv"
    assert [tool["name"] for tool in session.catalog] == [spec.kind]
    owner.settings_manager.values.update({"cv.app_mode": "gui_automation", "selector.app_mode": "gui_automation"})
    assert session.catalog == ()
    owner.settings_manager.values.update({"cv.app_mode": "general", "selector.app_mode": "general"})
    assert [tool["name"] for tool in session.catalog] == [spec.kind]
