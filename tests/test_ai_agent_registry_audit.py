from __future__ import annotations

from ai_agent.action_registry import build_default_action_registry
from ai_agent.adapters import build_default_adapters
from ai_agent.runtime import AIAgentRuntime
from tests.settings_test_double import MutableSettingsTestDouble


class _SettingsManager(MutableSettingsTestDouble):
    def __init__(self) -> None:
        self.values: dict[str, object] = {}

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        return expected_type(value) if expected_type is not None else value


def test_every_registered_action_has_a_declared_adapter():
    # The runtime adds the conversation and dialog owners to the default set.
    router = AIAgentRuntime(settings_manager=_SettingsManager()).action_router
    registry, adapters = router.registry, router.adapters

    missing_adapter_keys = sorted(
        {
            spec.adapter_key
            for spec in registry.specs()
            if spec.adapter_key not in adapters
        }
    )

    assert missing_adapter_keys == []


def test_registry_does_not_route_actions_to_placeholder_adapter_shells():
    registry = build_default_action_registry()
    adapters = build_default_adapters(settings_manager=_SettingsManager())

    placeholder_actions = sorted(
        spec.kind
        for spec in registry.specs()
        if "notimplemented" in type(adapters.get(spec.adapter_key)).__name__.lower()
    )

    assert placeholder_actions == []
