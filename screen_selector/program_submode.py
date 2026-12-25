"""Opaque plugin-context preferences, independent of installed domain modules."""
from mode_plugins.catalog import get_registry

CONTEXTS_SETTING_KEY = "program.contexts"


def parse_program_submode(mode: object, value: object) -> str:
    spec = get_registry().resolve(mode, value)
    if spec.context != "default" and not spec.selectable:
        raise ValueError(spec.unavailable_reason or "program_context_unavailable")
    return spec.context


def saved_contexts(settings) -> dict[str, str]:
    if settings is None:
        raise RuntimeError("program_context_settings_backend_missing")
    value = settings.get_setting(CONTEXTS_SETTING_KEY, {}, expected_type=dict)
    if not isinstance(value, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in value.items()):
        raise ValueError("program_context_settings_invalid")
    return dict(value)


def restore_contexts(settings, contexts) -> None:
    # Rollback preserves unavailable identities without resolving their plugin.
    if settings.set_setting(CONTEXTS_SETTING_KEY, dict(contexts)) is False:
        raise RuntimeError("program_context_settings_write_rejected")


def program_submode_from_settings(settings, mode: object) -> str:
    key = str(getattr(mode, "value", mode))
    return parse_program_submode(key, saved_contexts(settings).get(key, "default"))


def persist_program_submode(settings, mode: object, submode: object) -> None:
    key = str(getattr(mode, "value", mode))
    value = parse_program_submode(key, submode)
    contexts = saved_contexts(settings)
    contexts[key] = value
    restore_contexts(settings, contexts)
