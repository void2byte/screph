from __future__ import annotations

import pytest

from ai_agent.action_registry import build_default_action_registry
from ai_agent.adapters.cv_modes.context import (
    _is_cv_mode_action,
)
from ai_agent.contracts import ActionRiskLevel
from screen_selector.cv.agent_provider_registry import (
    CVModeAgentProviderRegistry,
    CVModeAgentProviderRegistryError,
    get_cv_mode_agent_provider_registry,
    reset_cv_mode_agent_provider_registry_for_tests,
)
from screen_selector.cv.ground_robotics.agent_provider import (
    GroundRoboticsCvAgentProvider,
)
from screen_selector.cv.general_agent_provider import GeneralImageCvAgentProvider
from screen_selector.cv.gui_automation_agent_provider import (
    GuiAutomationCvAgentProvider,
)
from screen_selector.cv.industrial.agent_provider import (
    IndustrialCvAgentProvider,
)
from screen_selector.cv.uav.agent_provider import UavCvAgentProvider


class _FakeProvider:
    def __init__(self, cv_mode: str) -> None:
        self.cv_mode = cv_mode


def teardown_module(_module: object) -> None:
    reset_cv_mode_agent_provider_registry_for_tests()


def test_register_and_require_returns_same_provider():
    registry = CVModeAgentProviderRegistry()
    provider = IndustrialCvAgentProvider()

    registry.register(provider)

    assert registry.require("industrial") is provider
    assert registry.get("industrial") is provider
    assert registry.providers() == (provider,)


def test_register_rejects_duplicate_cv_mode():
    registry = CVModeAgentProviderRegistry()
    first = _FakeProvider("industrial")
    second = _FakeProvider("industrial")

    registry.register(first)

    with pytest.raises(
        CVModeAgentProviderRegistryError,
        match=r"Duplicate CV mode agent provider for mode 'industrial'\.",
    ):
        registry.register(second)


def test_require_rejects_missing_provider():
    registry = CVModeAgentProviderRegistry()

    with pytest.raises(
        CVModeAgentProviderRegistryError,
        match=r"No CV mode agent provider registered for mode 'industrial'\.",
    ):
        registry.require("industrial")


def test_register_rejects_empty_cv_mode():
    registry = CVModeAgentProviderRegistry()

    with pytest.raises(
        CVModeAgentProviderRegistryError,
        match=r"CV mode agent provider must declare cv_mode\.",
    ):
        registry.register(_FakeProvider(""))


def test_global_registry_contains_industrial_provider():
    registry = get_cv_mode_agent_provider_registry()

    provider = registry.require("industrial")
    assert isinstance(provider, IndustrialCvAgentProvider)
    assert provider.cv_mode == "industrial"


def test_global_registry_contains_general_provider():
    registry = get_cv_mode_agent_provider_registry()

    provider = registry.require("general")
    assert isinstance(provider, GeneralImageCvAgentProvider)
    assert provider.cv_mode == "general"


def test_global_registry_contains_gui_automation_provider():
    registry = get_cv_mode_agent_provider_registry()

    provider = registry.require("gui_automation")
    assert isinstance(provider, GuiAutomationCvAgentProvider)
    assert provider.cv_mode == "gui_automation"


def test_global_registry_contains_uav_provider():
    registry = get_cv_mode_agent_provider_registry()

    provider = registry.require("uav")
    assert isinstance(provider, UavCvAgentProvider)
    assert provider.cv_mode == "uav"


def test_global_registry_contains_ground_robotics_provider():
    registry = get_cv_mode_agent_provider_registry()

    provider = registry.require("ground_robotics")
    assert isinstance(provider, GroundRoboticsCvAgentProvider)
    assert provider.cv_mode == "ground_robotics"


def test_default_agent_action_registry_exposes_all_mode_provider_actions():
    provider_registry = get_cv_mode_agent_provider_registry()
    action_registry = build_default_action_registry()
    missing: list[str] = []

    for provider in provider_registry.providers():
        for item in provider.action_catalog:
            kind = str(item["kind"])
            if action_registry.get(kind) is None:
                missing.append(kind)

    assert missing == []


def test_default_agent_action_registry_marks_mode_mutations_as_confirmed():
    provider_registry = get_cv_mode_agent_provider_registry()
    action_registry = build_default_action_registry()
    missing_mutation_specs: list[str] = []

    for provider in provider_registry.providers():
        for item in provider.action_catalog:
            if not bool(item.get("mutates_state")):
                continue
            kind = str(item["kind"])
            spec = action_registry.get(kind)
            if spec is None:
                missing_mutation_specs.append(kind)
                continue
            assert spec.risk_level is ActionRiskLevel.MEDIUM
            assert spec.permission_required is True

    assert missing_mutation_specs == []


def test_default_agent_action_registry_keeps_mode_read_actions_permission_free():
    provider_registry = get_cv_mode_agent_provider_registry()
    action_registry = build_default_action_registry()
    missing_read_specs: list[str] = []

    for provider in provider_registry.providers():
        for item in provider.action_catalog:
            if bool(item.get("mutates_state")):
                continue
            kind = str(item["kind"])
            spec = action_registry.get(kind)
            if spec is None:
                missing_read_specs.append(kind)
                continue
            assert spec.risk_level is ActionRiskLevel.READ_ONLY
            assert spec.permission_required is False

    assert missing_read_specs == []


def test_default_agent_action_registry_matches_provider_confirmation_flags():
    provider_registry = get_cv_mode_agent_provider_registry()
    action_registry = build_default_action_registry()
    mismatches: list[str] = []

    for provider in provider_registry.providers():
        for item in provider.action_catalog:
            kind = str(item["kind"])
            spec = action_registry.get(kind)
            if spec is None:
                continue
            expected = bool(item.get("requires_confirmation"))
            if spec.permission_required is not expected:
                mismatches.append(kind)

    assert mismatches == []


def test_domain_mode_mutating_actions_are_policy_gated_fail_closed():
    action_registry = build_default_action_registry()

    expected = {
        "cv.industrial.create_plan_draft": "cv_mode_plan_mutation",
        "cv.industrial.create_preset_plan_draft": "cv_mode_plan_mutation",
        "cv.industrial.patch_plan_draft": "cv_mode_plan_mutation",
        "cv.industrial.create_review_draft": "cv_mode_review",
        "cv.industrial.prepare_markup_promotion_patch": "cv_mode_review",
        "cv.industrial.prepare_export_draft": "cv_mode_export",
        "cv.uav.create_plan_draft": "cv_mode_plan_mutation",
        "cv.uav.patch_plan_draft": "cv_mode_plan_mutation",
        "cv.uav.create_review_draft": "cv_mode_review",
        "cv.uav.prepare_markup_promotion_patch": "cv_mode_review",
        "cv.uav.prepare_export_draft": "cv_mode_export",
        "cv.ground_robotics.create_plan_draft": "cv_mode_plan_mutation",
        "cv.ground_robotics.patch_plan_draft": "cv_mode_plan_mutation",
        "cv.ground_robotics.create_review_draft": "cv_mode_review",
        "cv.ground_robotics.prepare_markup_promotion_patch": "cv_mode_review",
        "cv.ground_robotics.prepare_export_draft": "cv_mode_export",
    }

    for kind, gate in expected.items():
        spec = action_registry.get(kind)
        assert spec is not None
        assert spec.policy_gate == gate
        assert spec.permission_required is True

    assert action_registry.get("cv.industrial.explain_context").policy_gate == ""
    assert action_registry.get("cv.uav.explain_context").policy_gate == ""
    assert action_registry.get("cv.ground_robotics.explain_context").policy_gate == ""


def test_cv_adapter_recognizes_every_provider_action_namespace():
    provider_registry = get_cv_mode_agent_provider_registry()
    missed: list[str] = []

    for provider in provider_registry.providers():
        for item in provider.action_catalog:
            kind = str(item["kind"])
            if not _is_cv_mode_action(kind):
                missed.append(kind)

    assert missed == []
