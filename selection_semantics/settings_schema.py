"""Settings provider for semantic selector commands."""

from __future__ import annotations

from typing import Any

from settings_core import (
    FallbackPolicy,
    SettingSpec,
    SettingsProvider,
    SettingsScope,
)


DECISION_MODES = ("rules_only", "rules_then_llm_assistive", "llm_required")
VOICE_ANNOTATION_SEMANTIC_POLICIES = (
    "fast_skip_non_commands",
    "disabled",
    "rules_only",
    "decision_mode",
    "async_decision_mode",
)
VISUAL_CONTEXT_INPUT_MODES = (
    "disabled_diagnostic",
    "llm_visual_context_analysis",
)

SELECTION_SEMANTICS_DEFAULTS: dict[str, Any] = {
    "selection_semantics": {
        "enabled": True,
        "process_voice_annotations": True,
        "voice_annotation_semantic_policy": "fast_skip_non_commands",
        "process_manual_text": True,
        "decision_mode": "rules_then_llm_assistive",
        "auto_apply_high_confidence": True,
        "min_rule_confidence_to_apply": 0.72,
        "min_llm_confidence_to_apply": 0.72,
        "require_confirmation_for_llm": True,
        "require_confirmation_on_conflict": True,
        "show_diagnostics": True,
        "visual_context_input_mode": "disabled_diagnostic",
        "rules": {
            "catalog_path": "",
        },
        "context": {
            "include_full_map": False,
            "recent_element_limit": 5,
        },
        "debug": {
            "store_last_decision": True,
        },
    }
}

_CHOICES: dict[str, tuple[Any, ...]] = {
    "selection_semantics.decision_mode": DECISION_MODES,
    "selection_semantics.voice_annotation_semantic_policy": (
        VOICE_ANNOTATION_SEMANTIC_POLICIES
    ),
    "selection_semantics.visual_context_input_mode": VISUAL_CONTEXT_INPUT_MODES,
}


def _between(minimum: float, maximum: float):
    def _validate(value) -> bool:
        numeric = float(value)
        return minimum <= numeric <= maximum

    return _validate


_VALIDATORS = {
    "selection_semantics.min_rule_confidence_to_apply": _between(0.0, 1.0),
    "selection_semantics.min_llm_confidence_to_apply": _between(0.0, 1.0),
    "selection_semantics.context.recent_element_limit": _between(1, 50),
}


def _spec(key: str, default: Any) -> SettingSpec:
    return SettingSpec(
        key=key,
        value_type=type(default),
        default=default,
        choices=_CHOICES.get(key),
        validator=_VALIDATORS.get(key),
        scope=SettingsScope.USER,
        owner="selection_semantics",
        fallback_policy=FallbackPolicy.REPORT_AND_DEFAULT,
        description=f"Selection semantics setting {key}.",
    )


def iter_selection_semantics_specs() -> tuple[SettingSpec, ...]:
    specs: list[SettingSpec] = []
    for key, default in _flatten_defaults(SELECTION_SEMANTICS_DEFAULTS):
        specs.append(_spec(key, default))
    return tuple(specs)


def get_selection_semantics_provider() -> SettingsProvider:
    return SettingsProvider(
        owner="selection_semantics",
        specs=iter_selection_semantics_specs(),
    )


def _flatten_defaults(data: dict[str, Any], prefix: str = ""):
    for key, value in data.items():
        dotted = f"{prefix}.{key}" if prefix else str(key)
        if isinstance(value, dict):
            yield from _flatten_defaults(value, dotted)
        else:
            yield dotted, value
