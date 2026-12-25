from settings_core.stores import get_nested, set_nested
from settings_modules.settings_registry import build_settings_registry, provider_defaults

from selection_semantics.settings_view_model import (
    SelectionSemanticsSettingsViewModel,
)


class _FakeSettingsManager:
    def __init__(self, data=None):
        self.data = dict(data or {})

    def get_setting(self, key, default=None, expected_type=None):
        value = get_nested(self.data, key, default)
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value

    def set_setting(self, key, value):
        set_nested(self.data, key, value)
        return True


def test_selection_semantics_provider_is_registered():
    registry = build_settings_registry()

    assert registry.get("selection_semantics.enabled") is not None
    assert registry.get("selection_semantics.decision_mode") is not None
    assert (
        registry.get("selection_semantics.voice_annotation_semantic_policy")
        is not None
    )
    assert registry.get("selection_semantics.context.include_full_map") is not None
    assert registry.get("selection_semantics.context.recent_element_limit") is not None
    assert registry.get("selection_semantics.rules.catalog_path") is not None
    assert registry.get("selection_semantics.debug.store_last_decision") is not None
    assert registry.get("selection_semantics.visual_context_input_mode") is not None

    defaults = provider_defaults(registry)
    assert get_nested(defaults, "selection_semantics.enabled") is True
    assert (
        get_nested(defaults, "selection_semantics.decision_mode")
        == "rules_then_llm_assistive"
    )
    assert (
        get_nested(defaults, "selection_semantics.voice_annotation_semantic_policy")
        == "fast_skip_non_commands"
    )
    assert get_nested(defaults, "selection_semantics.context.include_full_map") is False
    assert get_nested(defaults, "selection_semantics.context.recent_element_limit") == 5
    assert get_nested(defaults, "selection_semantics.rules.catalog_path") == ""
    assert (
        get_nested(defaults, "selection_semantics.visual_context_input_mode")
        == "disabled_diagnostic"
    )


def test_selection_semantics_provider_rejects_invalid_decision_mode():
    spec = build_settings_registry().get("selection_semantics.decision_mode")

    assert spec is not None
    assert spec.validate("rules_only") == "rules_only"
    try:
        spec.validate("silent_magic")
    except Exception as exc:
        assert "selection_semantics.decision_mode" in str(exc)
    else:
        raise AssertionError("decision_mode accepted invalid value")


def test_selection_semantics_view_model_roundtrip():
    manager = _FakeSettingsManager(
        {
            "selection_semantics": {
                "enabled": False,
                "decision_mode": "rules_only",
                "voice_annotation_semantic_policy": "rules_only",
                "min_rule_confidence_to_apply": 0.81,
                "context": {
                    "include_full_map": True,
                    "recent_element_limit": 9,
                },
                "rules": {"catalog_path": "C:/tmp/semantic_rules.json"},
                "visual_context_input_mode": "llm_visual_context_analysis",
                "debug": {"store_last_decision": False},
            }
        }
    )

    model = SelectionSemanticsSettingsViewModel.load(manager)
    payload = model.to_settings_dict()

    assert model.enabled is False
    assert model.decision_mode == "rules_only"
    assert model.voice_annotation_semantic_policy == "rules_only"
    assert model.min_rule_confidence_to_apply == 0.81
    assert model.context_include_full_map is True
    assert model.context_recent_element_limit == 9
    assert model.rules_catalog_path == "C:/tmp/semantic_rules.json"
    assert model.visual_context_input_mode == "llm_visual_context_analysis"
    assert get_nested(payload, "selection_semantics.context.include_full_map") is True
    assert get_nested(payload, "selection_semantics.context.recent_element_limit") == 9
    assert (
        get_nested(payload, "selection_semantics.rules.catalog_path")
        == "C:/tmp/semantic_rules.json"
    )
    assert get_nested(payload, "selection_semantics.debug.store_last_decision") is False
    assert (
        get_nested(payload, "selection_semantics.voice_annotation_semantic_policy")
        == "rules_only"
    )
    assert (
        get_nested(payload, "selection_semantics.visual_context_input_mode")
        == "llm_visual_context_analysis"
    )
