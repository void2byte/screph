"""Settings provider for the built-in AI agent."""

from __future__ import annotations

from typing import Any
import re

from settings_core import (
    FallbackPolicy,
    SettingSpec,
    SettingsProvider,
    SettingsScope,
)

from .backends.contracts import SCREPH_BACKENDS

DEFAULT_ACTION_DISPLAY_MODE = "optimized"
# Showing applied Agent actions: "full" paces the task by each presentation,
# "optimized" never waits and lets the next action interrupt an unfinished
# one, "quiet" applies without presentation. "show_all" is the value stored
# before 2026-11-18, when the only visible mode existed; it reads as
# "optimized" (see normalize_action_display_mode).
ACTION_DISPLAY_MODES = ("full", "optimized", "quiet")
LEGACY_ACTION_DISPLAY_MODES = {"show_all": "optimized"}
DEFAULT_EXECUTION_SURFACE = "embedded"
DEFAULT_CODEX_REASONING_EFFORT = "low"


AI_AGENT_USER_DEFAULTS: dict[str, Any] = {
    "ai_agent": {
        "enabled": False,
        "connected_agents": {"enabled": True, "add_records": False, "offer_records": True},
        "agent": {"default_backend": "openhands", "execution_surface": DEFAULT_EXECUTION_SURFACE,
                  "codex_reasoning_effort": DEFAULT_CODEX_REASONING_EFFORT},
        "activation_mode": "button_only",
        "action_display_mode": DEFAULT_ACTION_DISPLAY_MODE,
        "proactive": {
            "min_priority": 50,
            "cooldown_seconds": 30,
            "snooze_minutes": 10,
            "repeat_escalation_count": 3,
            "repeat_priority_boost": 15,
        },
        "workspace": {
            "open_long_tasks_in_workspace": True,
            "default_view": "chat_actions",
            "show_action_timeline": True,
            "show_context_chips": True,
            "show_cost_usage": True,
        },
        "competencies": {
            "application": {"enabled": True},
            "canvas": {"enabled": True},
            "cv": {"enabled": True},
            "codegen": {"enabled": True},
            "voice": {"enabled": True},
            "capture": {"enabled": True},
            "tree_modules": {"enabled": True},
            "automation": {"enabled": True},
            "settings_dependencies": {"enabled": True},
            "account_crash_support": {"enabled": True},
            "i18n_docs": {"enabled": True},
            "model_training": {"enabled": True},
            "demonstrations": {"enabled": True},
        },
        "policy": {
            "denied_actions": [],
            "codegen_review_enabled": True,
            "automation_execution_enabled": True,
            "support_prepare_diagnostics_enabled": True,
            "cv_mode_plan_mutation_enabled": True,
            "cv_mode_review_enabled": True,
            "cv_mode_export_enabled": True,
            "runtime_dependency_execute_enabled": True,
            "tree_module_apply_enabled": True,
            "update_actions_mode": "explain_only",
            "i18n_actions_mode": "open_explain_only",
        },
        "context": {
            "default_payload_mode": "text_only",
            "allow_images": False,
            "allow_artifacts": False,
            "require_per_turn_artifact_consent": True,
            "attachment_retention_mode": "metadata_only",
        },
        "llm": {
            "routing_mode": "shared_agent_competence_roles",
            "default_role": "agent",
            "competence_roles": {
                "cv": "cv",
                "codegen": "codegen",
                "settings": "agent",
                "capture": "agent",
                "automation": "agent",
            },
        },
        "history": {
            "compress_images_after_days": 30,
            "archive_after_days": 90,
            "mirror_project_history": True,
            "auto_save_turn_docs": True,
        },
        "cv": {
            "auto_save_turn_docs": True,
            "export_include_previews": False,
        },
    }
}


AI_AGENT_LOCAL_STATE_DEFAULTS: dict[str, Any] = {
    "ai_agent": {
        "workspace_state": {
            "selected_session_id": "",
            "active_tab": "chat",
            "left_splitter_sizes": [],
            "right_splitter_sizes": [],
        },
        "cv_panel": {
            "agent_tab_active": False,
            "selected_session_id": "",
            "selected_context_chips": [],
            "workspace_open": False,
            "left_splitter_sizes": [],
            "right_splitter_sizes": [],
        },
    }
}


_CHOICES: dict[str, tuple[Any, ...]] = {
    "ai_agent.agent.default_backend": tuple(backend.id for backend in SCREPH_BACKENDS),
    "ai_agent.agent.execution_surface": ("embedded", "codex_desktop"),
    "ai_agent.activation_mode": ("proactive", "button_only"),
    "ai_agent.action_display_mode": (*ACTION_DISPLAY_MODES, *LEGACY_ACTION_DISPLAY_MODES),
    "ai_agent.workspace.default_view": ("chat_actions", "timeline", "artifacts"),
    "ai_agent.policy.update_actions_mode": ("explain_only",),
    "ai_agent.policy.i18n_actions_mode": ("open_explain_only",),
    "ai_agent.context.default_payload_mode": (
        "text_only",
        "text_with_images",
        "text_with_artifacts",
        "selected_full_context",
    ),
    "ai_agent.context.attachment_retention_mode": (
        "metadata_only",
        "thumbnails",
        "full_project_artifacts",
    ),
    "ai_agent.llm.routing_mode": ("shared_agent_competence_roles",),
    "ai_agent.workspace_state.active_tab": (
        "chat",
        "hints",
        "actions",
        "sessions",
        "timeline",
        "context",
        "artifacts",
        "settings",
    ),
}


def normalize_action_display_mode(value: object) -> str:
    """Return one current display mode for a stored or legacy value."""
    mode = LEGACY_ACTION_DISPLAY_MODES.get(str(value), str(value))
    return mode if mode in ACTION_DISPLAY_MODES else DEFAULT_ACTION_DISPLAY_MODE


def _positive(value: int) -> bool:
    return int(value) > 0


def _priority(value: int) -> bool:
    number = int(value)
    return 0 <= number <= 100


def _non_negative_priority(value: int) -> bool:
    number = int(value)
    return 0 <= number <= 100


def valid_denied_actions(value: object) -> bool:
    return (isinstance(value, list) and len(value) <= 10000
            and all(isinstance(item, str) and re.fullmatch(r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+", item)
                    for item in value) and len(set(value)) == len(value))


def _reasoning_effort(value: str) -> bool:
    """Each model of Codex names its own depths, so only the form is known here."""
    return re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", value) is not None


_FALLBACK_POLICIES = {
    "ai_agent.policy.denied_actions": FallbackPolicy.FAIL_CLOSED,
    # They came with updates: their absence from the file of an earlier version is no damage.
    "ai_agent.connected_agents.enabled": FallbackPolicy.IGNORE_MISSING,
    "ai_agent.connected_agents.add_records": FallbackPolicy.IGNORE_MISSING,
    "ai_agent.connected_agents.offer_records": FallbackPolicy.IGNORE_MISSING,
}

_VALIDATORS = {
    "ai_agent.agent.codex_reasoning_effort": _reasoning_effort,
    "ai_agent.policy.denied_actions": valid_denied_actions,
    "ai_agent.history.compress_images_after_days": _positive,
    "ai_agent.history.archive_after_days": _positive,
    "ai_agent.proactive.min_priority": _priority,
    "ai_agent.proactive.cooldown_seconds": _positive,
    "ai_agent.proactive.snooze_minutes": _positive,
    "ai_agent.proactive.repeat_escalation_count": _positive,
    "ai_agent.proactive.repeat_priority_boost": _non_negative_priority,
}


_FLEXIBLE_KEYS = {
    "ai_agent.workspace_state.left_splitter_sizes",
    "ai_agent.workspace_state.right_splitter_sizes",
    "ai_agent.cv_panel.left_splitter_sizes",
    "ai_agent.cv_panel.right_splitter_sizes",
    "ai_agent.cv_panel.selected_context_chips",
}


def iter_ai_agent_specs() -> tuple[SettingSpec, ...]:
    specs: list[SettingSpec] = []
    for key, default in _flatten_defaults(AI_AGENT_USER_DEFAULTS):
        specs.append(_spec(key, default, scope=SettingsScope.USER))
    for key, default in _flatten_defaults(AI_AGENT_LOCAL_STATE_DEFAULTS):
        specs.append(_spec(key, default, scope=SettingsScope.LOCAL_STATE))
    return tuple(specs)


def get_ai_agent_provider() -> SettingsProvider:
    return SettingsProvider(
        owner="ai_agent",
        specs=iter_ai_agent_specs(),
    )


def _spec(
    key: str,
    default: Any,
    *,
    scope: SettingsScope,
) -> SettingSpec:
    value_type: type | tuple[type, ...]
    if key in _FLEXIBLE_KEYS:
        value_type = object
    else:
        value_type = type(default)
    return SettingSpec(
        key=key,
        value_type=value_type,
        default=default,
        choices=_CHOICES.get(key),
        validator=_VALIDATORS.get(key),
        scope=scope,
        owner="ai_agent",
        fallback_policy=_FALLBACK_POLICIES.get(key, FallbackPolicy.REPORT_AND_DEFAULT),
        description=f"AI agent setting {key}.",
    )


def _flatten_defaults(data: dict[str, Any], prefix: str = ""):
    for key, value in data.items():
        dotted = f"{prefix}.{key}" if prefix else str(key)
        if isinstance(value, dict):
            yield from _flatten_defaults(value, dotted)
        else:
            yield dotted, value
