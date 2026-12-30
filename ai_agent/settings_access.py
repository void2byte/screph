"""Typed access to AI agent settings."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from runtime.agent_hosts.general_stop import CODE as ALL_STOPPED, general_stop, stopped_text
from screph_process.messages import translate

from .permissions import AgentPolicy
from .settings_schema import DEFAULT_ACTION_DISPLAY_MODE, DEFAULT_CODEX_REASONING_EFFORT
from .settings_view_model import DEFAULT_LLM_COMPETENCE_ROLES

# The saved switch keeps its name; the actions of its owner are named differently.
_COMPETENCE_SETTINGS = {"crash_support": "account_crash_support"}


@dataclass(frozen=True)
class AIAgentSettings:
    enabled: bool
    activation_mode: str
    proactive_min_priority: int
    proactive_cooldown_seconds: int
    proactive_snooze_minutes: int
    proactive_repeat_escalation_count: int
    proactive_repeat_priority_boost: int
    context_payload_mode: str
    allow_images: bool
    allow_artifacts: bool
    require_artifact_consent: bool
    attachment_retention_mode: str
    policy: AgentPolicy
    llm_competence_roles: dict[str, str]
    action_display_mode: str = DEFAULT_ACTION_DISPLAY_MODE
    connected_agents_enabled: bool = True

    @property
    def proactive_enabled(self) -> bool:
        return self.enabled and self.activation_mode == "proactive"

    @property
    def button_only(self) -> bool:
        return self.activation_mode == "button_only"


def agent_refusal(settings, context=None, *, reading=False) -> str:
    """The code which stops the agent running this work, or an empty string.

    ``ai_agent.enabled`` is about the model which Screph calls itself. An agent connected by the
    person (``context.connected_agent``) is limited only by the access of connected agents: the broker
    refuses its calls and stops its tasks, here the closed access keeps back a change which is already
    on its way and leaves ``reading``. Without a context the work needs Screph's own agent, whoever
    asked for it. The person's stop of all agents leaves ``reading`` to both.
    """
    if getattr(context, "connected_agent", False):
        if not (reading or settings.connected_agents_enabled):
            return "agent.connected_agents_disabled"
    elif not settings.enabled:
        return "agent.disabled"
    return ALL_STOPPED if not reading and general_stop().active() else ""


def agent_refusal_text(code: str) -> str:
    """The same refusal for the person: what is switched off and where to switch it on."""
    if code == "agent.connected_agents_disabled":
        return translate("AgentMessages", "Доступ подключённых агентов к Screph закрыт. Открыть его можно в "
                                          "настройках, раздел «Агенты».")
    if code == ALL_STOPPED:
        return stopped_text()
    return translate("AgentMessages", "Агент Screph выключен. Включить его можно в настройках, раздел «Агенты».")


class AIAgentSettingsAccess:
    def __init__(self, settings_manager: Any) -> None:
        if settings_manager is None:
            raise ValueError("AIAgentSettingsAccess requires settings_manager")
        self._settings = settings_manager

    def load(self) -> AIAgentSettings:
        return AIAgentSettings(
            enabled=self._get_bool("ai_agent.enabled", False),
            connected_agents_enabled=self.connected_agents_enabled(),
            action_display_mode=self.action_display_mode(),
            activation_mode=self._get_str(
                "ai_agent.activation_mode",
                "button_only",
            ),
            proactive_min_priority=max(
                0,
                min(
                    100,
                    self._get_int("ai_agent.proactive.min_priority", 50),
                ),
            ),
            proactive_cooldown_seconds=max(
                1,
                self._get_int("ai_agent.proactive.cooldown_seconds", 30),
            ),
            proactive_snooze_minutes=max(
                1,
                self._get_int("ai_agent.proactive.snooze_minutes", 10),
            ),
            proactive_repeat_escalation_count=max(
                1,
                self._get_int(
                    "ai_agent.proactive.repeat_escalation_count",
                    3,
                ),
            ),
            proactive_repeat_priority_boost=max(
                0,
                min(
                    100,
                    self._get_int(
                        "ai_agent.proactive.repeat_priority_boost",
                        15,
                    ),
                ),
            ),
            context_payload_mode=self._get_str(
                "ai_agent.context.default_payload_mode",
                "text_only",
            ),
            allow_images=self._get_bool(
                "ai_agent.context.allow_images",
                False,
            ),
            allow_artifacts=self._get_bool(
                "ai_agent.context.allow_artifacts",
                False,
            ),
            require_artifact_consent=self._get_bool(
                "ai_agent.context.require_per_turn_artifact_consent",
                True,
            ),
            attachment_retention_mode=self._get_str(
                "ai_agent.context.attachment_retention_mode",
                "metadata_only",
            ),
            policy=self.load_policy(),
            llm_competence_roles={
                key: self._get_str(f"ai_agent.llm.competence_roles.{key}", default)
                for key, default in DEFAULT_LLM_COMPETENCE_ROLES.items()
            },
        )

    def connected_agents_enabled(self) -> bool:
        return self._get_bool("ai_agent.connected_agents.enabled", True)

    def adds_agent_records(self) -> bool:
        """Whether agents get the record about Screph without a question, see ``external.agent_records``."""
        return self._get_bool("ai_agent.connected_agents.add_records", False)

    def offers_agent_records(self) -> bool:
        return self._get_bool("ai_agent.connected_agents.offer_records", True)

    def codex_reasoning_effort(self) -> str:
        return self._get_str("ai_agent.agent.codex_reasoning_effort", DEFAULT_CODEX_REASONING_EFFORT)

    def action_display_mode(self) -> str:
        from .settings_schema import normalize_action_display_mode
        return normalize_action_display_mode(
            self._get_str("ai_agent.action_display_mode", DEFAULT_ACTION_DISPLAY_MODE))

    def load_policy(self) -> AgentPolicy:
        from .settings_schema import valid_denied_actions
        denied = self._settings.get_setting("ai_agent.policy.denied_actions", [])
        if not valid_denied_actions(denied):
            raise ValueError("Invalid agent action restrictions")
        return AgentPolicy(
            denied_actions=frozenset(denied),
            codegen_review_enabled=self._get_bool(
                "ai_agent.policy.codegen_review_enabled",
                True,
            ),
            automation_execution_enabled=self._get_bool(
                "ai_agent.policy.automation_execution_enabled",
                True,
            ),
            support_prepare_diagnostics_enabled=self._get_bool(
                "ai_agent.policy.support_prepare_diagnostics_enabled",
                True,
            ),
            cv_mode_plan_mutation_enabled=self._get_bool(
                "ai_agent.policy.cv_mode_plan_mutation_enabled",
                True,
            ),
            cv_mode_review_enabled=self._get_bool(
                "ai_agent.policy.cv_mode_review_enabled",
                True,
            ),
            cv_mode_export_enabled=self._get_bool(
                "ai_agent.policy.cv_mode_export_enabled",
                True,
            ),
            runtime_dependency_execute_enabled=self._get_bool(
                "ai_agent.policy.runtime_dependency_execute_enabled",
                True,
            ),
            tree_module_apply_enabled=self._get_bool(
                "ai_agent.policy.tree_module_apply_enabled",
                True,
            ),
            update_actions_mode=self._get_str(
                "ai_agent.policy.update_actions_mode",
                "explain_only",
            ),
            i18n_actions_mode=self._get_str(
                "ai_agent.policy.i18n_actions_mode",
                "open_explain_only",
            ),
        )

    def competence_enabled(self, competence: str) -> bool:
        key = f"ai_agent.competencies.{_COMPETENCE_SETTINGS.get(competence, competence)}.enabled"
        return self._get_bool(key, True)

    def _get_bool(self, key: str, default: bool) -> bool:
        return bool(
            self._settings.get_setting(key, default, expected_type=bool)
        )

    def _get_str(self, key: str, default: str) -> str:
        return str(
            self._settings.get_setting(key, default, expected_type=str)
        )

    def _get_int(self, key: str, default: int) -> int:
        return int(
            self._settings.get_setting(key, default, expected_type=int)
        )
