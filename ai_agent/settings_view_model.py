"""Typed view-model for agent settings UI."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .settings_schema import (
    DEFAULT_ACTION_DISPLAY_MODE, DEFAULT_CODEX_REASONING_EFFORT, normalize_action_display_mode)


COMPETENCE_KEYS: tuple[str, ...] = (
    "application",
    "canvas",
    "cv",
    "codegen",
    "voice",
    "capture",
    "tree_modules",
    "automation",
    "settings_dependencies",
    "account_crash_support",
    "i18n_docs",
    "model_training",
    "demonstrations",
)

ROLE_KEYS: tuple[str, ...] = (
    "agent",
    "canvas",
    "cv",
    "codegen",
    "semantic_selection",
    "capture",
    "tree_modules",
    "automation",
    "settings_dependencies",
    "support",
    "i18n_docs",
)

LLM_COMPETENCE_ROLE_KEYS: tuple[str, ...] = (
    "cv",
    "codegen",
    "settings",
    "capture",
    "automation",
)

DEFAULT_LLM_COMPETENCE_ROLES: dict[str, str] = {
    "cv": "cv",
    "codegen": "codegen",
    "settings": "agent",
    "capture": "agent",
    "automation": "agent",
}


@dataclass(frozen=True)
class AIAgentSettingsViewModel:
    enabled: bool = False
    default_backend: str = "openhands"
    codex_reasoning_effort: str = DEFAULT_CODEX_REASONING_EFFORT
    activation_mode: str = "button_only"
    action_display_mode: str = DEFAULT_ACTION_DISPLAY_MODE
    proactive_min_priority: int = 50
    proactive_cooldown_seconds: int = 30
    proactive_snooze_minutes: int = 10
    proactive_repeat_escalation_count: int = 3
    proactive_repeat_priority_boost: int = 15
    open_long_tasks_in_workspace: bool = True
    workspace_default_view: str = "chat_actions"
    workspace_show_action_timeline: bool = True
    workspace_show_context_chips: bool = True
    workspace_show_cost_usage: bool = True
    context_payload_mode: str = "text_only"
    allow_images: bool = False
    allow_artifacts: bool = False
    require_artifact_consent: bool = True
    attachment_retention_mode: str = "metadata_only"
    show_redaction_report: bool = True
    codegen_review_enabled: bool = True
    automation_execution_enabled: bool = True
    support_prepare_diagnostics_enabled: bool = True
    cv_mode_plan_mutation_enabled: bool = True
    cv_mode_review_enabled: bool = True
    cv_mode_export_enabled: bool = True
    runtime_dependency_execute_enabled: bool = True
    tree_module_apply_enabled: bool = True
    update_actions_mode: str = "explain_only"
    i18n_actions_mode: str = "open_explain_only"
    llm_routing_mode: str = "shared_agent_competence_roles"
    llm_default_role: str = "agent"
    llm_competence_roles: dict[str, str] | None = None
    mirror_project_history: bool = True
    history_auto_save_turn_docs: bool = True
    compress_images_after_days: int = 30
    archive_after_days: int = 90
    cv_auto_save_turn_docs: bool = True
    cv_export_include_previews: bool = False
    competencies: dict[str, bool] | None = None

    @classmethod
    def load(cls, settings_manager: Any) -> "AIAgentSettingsViewModel":
        if settings_manager is None:
            raise ValueError("AIAgentSettingsViewModel requires settings_manager")
        competencies = {
            key: _get_bool(
                settings_manager,
                f"ai_agent.competencies.{key}.enabled",
                True,
            )
            for key in COMPETENCE_KEYS
        }
        return cls(
            action_display_mode=normalize_action_display_mode(
                _get_str(settings_manager, "ai_agent.action_display_mode", DEFAULT_ACTION_DISPLAY_MODE)),
            default_backend=_get_str(settings_manager, "ai_agent.agent.default_backend", "openhands"),
            codex_reasoning_effort=_get_str(settings_manager, "ai_agent.agent.codex_reasoning_effort",
                                            DEFAULT_CODEX_REASONING_EFFORT),
            enabled=_get_bool(settings_manager, "ai_agent.enabled", False),
            activation_mode=_get_str(
                settings_manager,
                "ai_agent.activation_mode",
                "button_only",
            ),
            proactive_min_priority=max(
                0,
                min(
                    100,
                    _get_int(
                        settings_manager,
                        "ai_agent.proactive.min_priority",
                        50,
                    ),
                ),
            ),
            proactive_cooldown_seconds=max(
                1,
                _get_int(
                    settings_manager,
                    "ai_agent.proactive.cooldown_seconds",
                    30,
                ),
            ),
            proactive_snooze_minutes=max(
                1,
                _get_int(
                    settings_manager,
                    "ai_agent.proactive.snooze_minutes",
                    10,
                ),
            ),
            proactive_repeat_escalation_count=max(
                1,
                _get_int(
                    settings_manager,
                    "ai_agent.proactive.repeat_escalation_count",
                    3,
                ),
            ),
            proactive_repeat_priority_boost=max(
                0,
                min(
                    100,
                    _get_int(
                        settings_manager,
                        "ai_agent.proactive.repeat_priority_boost",
                        15,
                    ),
                ),
            ),
            open_long_tasks_in_workspace=_get_bool(
                settings_manager,
                "ai_agent.workspace.open_long_tasks_in_workspace",
                True,
            ),
            workspace_default_view=_get_str(
                settings_manager,
                "ai_agent.workspace.default_view",
                "chat_actions",
            ),
            workspace_show_action_timeline=_get_bool(
                settings_manager,
                "ai_agent.workspace.show_action_timeline",
                True,
            ),
            workspace_show_context_chips=_get_bool(
                settings_manager,
                "ai_agent.workspace.show_context_chips",
                True,
            ),
            workspace_show_cost_usage=_get_bool(
                settings_manager,
                "ai_agent.workspace.show_cost_usage",
                True,
            ),
            context_payload_mode=_get_str(
                settings_manager,
                "ai_agent.context.default_payload_mode",
                "text_only",
            ),
            allow_images=_get_bool(
                settings_manager,
                "ai_agent.context.allow_images",
                False,
            ),
            allow_artifacts=_get_bool(
                settings_manager,
                "ai_agent.context.allow_artifacts",
                False,
            ),
            require_artifact_consent=_get_bool(
                settings_manager,
                "ai_agent.context.require_per_turn_artifact_consent",
                True,
            ),
            attachment_retention_mode=_get_str(
                settings_manager,
                "ai_agent.context.attachment_retention_mode",
                "metadata_only",
            ),
            show_redaction_report=_get_bool(
                settings_manager,
                "ai_agent.context.show_redaction_report",
                True,
            ),
            codegen_review_enabled=_get_bool(
                settings_manager,
                "ai_agent.policy.codegen_review_enabled",
                True,
            ),
            automation_execution_enabled=_get_bool(
                settings_manager,
                "ai_agent.policy.automation_execution_enabled",
                True,
            ),
            support_prepare_diagnostics_enabled=_get_bool(
                settings_manager,
                "ai_agent.policy.support_prepare_diagnostics_enabled",
                True,
            ),
            cv_mode_plan_mutation_enabled=_get_bool(
                settings_manager,
                "ai_agent.policy.cv_mode_plan_mutation_enabled",
                True,
            ),
            cv_mode_review_enabled=_get_bool(
                settings_manager,
                "ai_agent.policy.cv_mode_review_enabled",
                True,
            ),
            cv_mode_export_enabled=_get_bool(
                settings_manager,
                "ai_agent.policy.cv_mode_export_enabled",
                True,
            ),
            runtime_dependency_execute_enabled=_get_bool(
                settings_manager,
                "ai_agent.policy.runtime_dependency_execute_enabled",
                True,
            ),
            tree_module_apply_enabled=_get_bool(
                settings_manager,
                "ai_agent.policy.tree_module_apply_enabled",
                True,
            ),
            update_actions_mode=_get_str(
                settings_manager,
                "ai_agent.policy.update_actions_mode",
                "explain_only",
            ),
            i18n_actions_mode=_get_str(
                settings_manager,
                "ai_agent.policy.i18n_actions_mode",
                "open_explain_only",
            ),
            llm_routing_mode=_get_str(
                settings_manager,
                "ai_agent.llm.routing_mode",
                "shared_agent_competence_roles",
            ),
            llm_default_role=_get_str(
                settings_manager,
                "ai_agent.llm.default_role",
                "agent",
            ),
            llm_competence_roles={
                key: _get_str(
                    settings_manager,
                    f"ai_agent.llm.competence_roles.{key}",
                    DEFAULT_LLM_COMPETENCE_ROLES[key],
                )
                for key in LLM_COMPETENCE_ROLE_KEYS
            },
            mirror_project_history=_get_bool(
                settings_manager,
                "ai_agent.history.mirror_project_history",
                True,
            ),
            history_auto_save_turn_docs=_get_bool(
                settings_manager,
                "ai_agent.history.auto_save_turn_docs",
                True,
            ),
            compress_images_after_days=max(
                1,
                _get_int(
                    settings_manager,
                    "ai_agent.history.compress_images_after_days",
                    30,
                ),
            ),
            archive_after_days=max(
                1,
                _get_int(
                    settings_manager,
                    "ai_agent.history.archive_after_days",
                    90,
                ),
            ),
            cv_auto_save_turn_docs=_get_bool(
                settings_manager,
                "ai_agent.cv.auto_save_turn_docs",
                True,
            ),
            cv_export_include_previews=_get_bool(
                settings_manager,
                "ai_agent.cv.export_include_previews",
                False,
            ),
            competencies=competencies,
        )

    def to_settings_dict(self) -> dict[str, Any]:
        return {
            "ai_agent": {
                "enabled": self.enabled,
                "agent": {"default_backend": self.default_backend,
                          "codex_reasoning_effort": self.codex_reasoning_effort},
                "activation_mode": self.activation_mode,
                "action_display_mode": self.action_display_mode,
                "proactive": {
                    "min_priority": max(
                        0,
                        min(100, int(self.proactive_min_priority)),
                    ),
                    "cooldown_seconds": max(
                        1,
                        int(self.proactive_cooldown_seconds),
                    ),
                    "snooze_minutes": max(
                        1,
                        int(self.proactive_snooze_minutes),
                    ),
                    "repeat_escalation_count": max(
                        1,
                        int(self.proactive_repeat_escalation_count),
                    ),
                    "repeat_priority_boost": max(
                        0,
                        min(100, int(self.proactive_repeat_priority_boost)),
                    ),
                },
                "workspace": {
                    "open_long_tasks_in_workspace": (
                        self.open_long_tasks_in_workspace
                    ),
                    "default_view": self.workspace_default_view,
                    "show_action_timeline": self.workspace_show_action_timeline,
                    "show_context_chips": self.workspace_show_context_chips,
                    "show_cost_usage": self.workspace_show_cost_usage,
                },
                "context": {
                    "default_payload_mode": self.context_payload_mode,
                    "allow_images": self.allow_images,
                    "allow_artifacts": self.allow_artifacts,
                    "require_per_turn_artifact_consent": (
                        self.require_artifact_consent
                    ),
                    "attachment_retention_mode": self.attachment_retention_mode,
                    "show_redaction_report": self.show_redaction_report,
                },
                "competencies": {
                    key: {"enabled": bool(self.competencies_map.get(key, True))}
                    for key in COMPETENCE_KEYS
                },
                "policy": {
                    "codegen_review_enabled": self.codegen_review_enabled,
                    "automation_execution_enabled": self.automation_execution_enabled,
                    "support_prepare_diagnostics_enabled": (
                        self.support_prepare_diagnostics_enabled
                    ),
                    "cv_mode_plan_mutation_enabled": (
                        self.cv_mode_plan_mutation_enabled
                    ),
                    "cv_mode_review_enabled": self.cv_mode_review_enabled,
                    "cv_mode_export_enabled": self.cv_mode_export_enabled,
                    "runtime_dependency_execute_enabled": (
                        self.runtime_dependency_execute_enabled
                    ),
                    "tree_module_apply_enabled": self.tree_module_apply_enabled,
                    "update_actions_mode": self.update_actions_mode,
                    "i18n_actions_mode": self.i18n_actions_mode,
                },
                "llm": {
                    "routing_mode": self.llm_routing_mode,
                    "default_role": self.llm_default_role,
                    "competence_roles": {
                        key: str(self.llm_competence_roles_map.get(key) or "")
                        for key in LLM_COMPETENCE_ROLE_KEYS
                    },
                },
                "history": {
                    "mirror_project_history": self.mirror_project_history,
                    "auto_save_turn_docs": self.history_auto_save_turn_docs,
                    "compress_images_after_days": max(1, int(self.compress_images_after_days)),
                    "archive_after_days": max(1, int(self.archive_after_days)),
                },
                "cv": {
                    "auto_save_turn_docs": self.cv_auto_save_turn_docs,
                    "export_include_previews": self.cv_export_include_previews,
                },
            }
        }

    @property
    def competencies_map(self) -> dict[str, bool]:
        values = dict(self.competencies or {})
        for key in COMPETENCE_KEYS:
            values.setdefault(key, True)
        return values

    @property
    def llm_competence_roles_map(self) -> dict[str, str]:
        values = dict(self.llm_competence_roles or {})
        for key in LLM_COMPETENCE_ROLE_KEYS:
            values.setdefault(key, DEFAULT_LLM_COMPETENCE_ROLES[key])
        return values


def _get_bool(settings_manager: Any, key: str, default: bool) -> bool:
    return bool(settings_manager.get_setting(key, default, expected_type=bool))


def _get_str(settings_manager: Any, key: str, default: str) -> str:
    return str(settings_manager.get_setting(key, default, expected_type=str))


def _get_int(settings_manager: Any, key: str, default: int) -> int:
    return int(settings_manager.get_setting(key, default, expected_type=int))
