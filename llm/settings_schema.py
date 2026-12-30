"""Schema provider for generic LLM profiles."""

from __future__ import annotations

from typing import Any

from settings_core import (
    FallbackPolicy,
    SettingSpec,
    SettingsProvider,
    SettingsScope,
)


ROLE_KEYS = ("agent", "cv", "codegen", "test", "semantic_selection", "model_training")


LLM_DEFAULTS: dict[str, Any] = {
    "llm": {
        "profiles": {},
        "roles": {
            role: {"profile_id": "", "model_id": ""} for role in ROLE_KEYS
        },
    }
}


_FLEXIBLE_KEYS = {"llm.profiles"}


def iter_llm_specs() -> tuple[SettingSpec, ...]:
    specs: list[SettingSpec] = []
    for key, default in _flatten_defaults(LLM_DEFAULTS):
        value_type: type = object if key in _FLEXIBLE_KEYS else type(default)
        specs.append(
            SettingSpec(
                key=key,
                value_type=value_type,
                default=default,
                scope=SettingsScope.USER,
                owner="llm",
                fallback_policy=FallbackPolicy.REPORT_AND_DEFAULT,
                description=f"LLM setting {key}.",
            )
        )
    return tuple(specs)


def get_llm_provider() -> SettingsProvider:
    return SettingsProvider(owner="llm", specs=iter_llm_specs())


def _flatten_defaults(data: dict[str, Any], prefix: str = ""):
    for key, value in data.items():
        dotted = f"{prefix}.{key}" if prefix else str(key)
        if isinstance(value, dict):
            yield dotted, value
            yield from _flatten_defaults(value, dotted)
        else:
            yield dotted, value
