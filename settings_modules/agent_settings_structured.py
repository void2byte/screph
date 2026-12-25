"""Validate structured preferences through their existing module owners."""

from settings_core.stores import get_nested
from .agent_settings import AgentSettingError


def _proposed(patch, key, default):
    if key in patch:
        return patch[key]
    for parent, value in patch.items():
        if key.startswith(parent + "."):
            return get_nested(value, key[len(parent) + 1 :], default)
    return None


def validate_structured_settings(service, patch):
    key = "llm.profiles"
    if service.registry.get(key) is not None and any(
        key == p or key.startswith(p + ".") for p in patch
    ):
        from dataclasses import fields
        from llm.core.contracts import LLMProfile
        from llm.core.profiles import _profile_from_payload

        allowed_fields = {field.name for field in fields(LLMProfile)} - {"id"}

        profiles = _proposed(patch, key, service.registry.get(key).default_value())
        if not isinstance(profiles, dict):
            raise AgentSettingError("profile_invalid")
        try:
            for name, value in profiles.items():
                if (
                    not isinstance(name, str)
                    or not name.strip()
                    or not isinstance(value, dict)
                    or not set(value) <= allowed_fields
                ):
                    raise ValueError()
                _profile_from_payload(name, value)
        except (ValueError, TypeError, OverflowError, AttributeError):
            raise AgentSettingError("profile_invalid") from None
    key = "runtime_dependencies.components"
    if service.registry.get(key) is not None and any(
        key == p or key.startswith(p + ".") for p in patch
    ):
        from runtime.dependencies.service import RuntimeDependencyService

        runtime = RuntimeDependencyService(settings_manager=service.manager)
        values = _proposed(patch, key, service.registry.get(key).default_value())
        try:
            known = runtime.manifest.by_id()
            if not isinstance(values, dict):
                raise ValueError()
            for name, value in values.items():
                if name not in known or not isinstance(value, dict):
                    raise ValueError()
                if not set(value) <= set(known[name].default_settings):
                    raise ValueError()
                merged = dict(known[name].default_settings)
                merged.update(value)
                runtime._validate_component_policy(known[name], merged)
        except Exception:
            raise AgentSettingError("runtime_policy_invalid") from None
