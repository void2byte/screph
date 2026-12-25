"""Agent role resolution for generic workspace chat turns."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping


class AgentRoleResolutionError(ValueError):
    """Raised when a fail-closed competence cannot resolve its exact role."""


@dataclass(frozen=True)
class AgentRole:
    key: str
    competence: str = "agent"
    surface: str = "workspace"
    role_hint: str = "agent"
    title: str = "Agent"
    purpose: str = "General agent for runtime program work."
    safety_scope: str = "runtime"
    can_prepare_actions: bool = True
    can_execute_actions: bool = False
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "key": str(self.key or "agent"),
            "competence": str(self.competence or "agent"),
            "surface": str(self.surface or "workspace"),
            "role_hint": str(self.role_hint or self.key or "agent"),
            "title": str(self.title or ""),
            "purpose": str(self.purpose or ""),
            "safety_scope": str(self.safety_scope or "runtime"),
            "can_prepare_actions": bool(self.can_prepare_actions),
            "can_execute_actions": bool(self.can_execute_actions),
            "metadata": dict(self.metadata or {}),
        }


_ROLE_PROFILES: dict[str, dict[str, Any]] = {
    "agent": {
        "title": "Screph agent",
        "purpose": "General agent for runtime program work.",
    },
    "canvas": {
        "title": "Canvas agent",
        "purpose": "Helps explain and prepare canvas element operations.",
    },
    "cv": {
        "title": "CV agent",
        "purpose": "Explains processing state and prepares processing operations for review.",
    },
    "codegen": {
        "title": "Screph Code agent",
        "purpose": "Works with in-program Screph Code tasks and handoffs.",
    },
    "model_training": {
        "title": "Screph model-training agent",
        "purpose": (
            "Explains sanitized Learning readiness, dataset, model, recipe, "
            "and deterministic Recipe Advisor evidence without changing state."
        ),
    },
    "semantic_selection": {
        "title": "Selection semantics",
        "purpose": "Interprets semantic annotations for Selector objects.",
    },
    "capture": {
        "title": "Capture agent",
        "purpose": "Explains capture timeline, sources, and runtime recordings.",
    },
    "tree_modules": {
        "title": "Tree modules agent",
        "purpose": "Explains project tree modules, exports, and artifacts.",
    },
    "automation": {
        "title": "Automation agent",
        "purpose": "Prepares automation actions that require explicit confirmation.",
    },
    "settings_dependencies": {
        "title": "Settings agent",
        "purpose": "Explains settings and runtime dependency state.",
    },
    "support": {
        "title": "Support agent",
        "purpose": "Explains account, update, and crash support diagnostics.",
    },
    "i18n_docs": {
        "title": "I18n and docs agent",
        "purpose": "Explains translation and documentation runtime workflows.",
    },
}


_DEFAULT_COMPETENCE_ROLES: dict[str, str] = {
    "agent": "agent",
    "canvas": "canvas",
    "cv": "cv",
    "codegen": "codegen",
    "model_training": "model_training",
    "voice": "agent",
    "capture": "capture",
    "tree_modules": "tree_modules",
    "automation": "automation",
    "settings": "settings_dependencies",
    "settings_dependencies": "settings_dependencies",
    "account_crash_support": "support",
    "updates": "support",
    "i18n": "i18n_docs",
    "i18n_docs": "i18n_docs",
}


def resolve_agent_role(
    invocation_context: Mapping[str, Any],
    *,
    settings: Any = None,
    context_snapshot: Mapping[str, Any] | None = None,
) -> AgentRole:
    invocation = _mapping(invocation_context)
    snapshot_payload = _mapping(_mapping(context_snapshot).get("payload"))
    competence = _first_text(
        invocation.get("competence"),
        snapshot_payload.get("competence"),
        "agent",
    )
    surface = _first_text(
        invocation.get("surface"),
        invocation.get("source"),
        snapshot_payload.get("source"),
        "workspace",
    )
    role_hint = _first_text(invocation.get("role_hint"), competence, "agent")
    role_override = _settings_role_override(settings, competence)
    if competence == "model_training":
        if role_override and role_override != "model_training":
            raise AgentRoleResolutionError(
                "model_training competence cannot fall back to another agent role"
            )
        role_key = "model_training"
    else:
        role_key = _normalize_role_key(
            role_override
            or _DEFAULT_COMPETENCE_ROLES.get(
                competence,
                role_hint,
            )
        )
        if role_key == "model_training":
            raise AgentRoleResolutionError(
                "model_training role is reserved for model_training competence"
            )
    profile = dict(_ROLE_PROFILES.get(role_key) or _ROLE_PROFILES["agent"])
    return AgentRole(
        key=role_key,
        competence=competence,
        surface=surface,
        role_hint=role_hint,
        title=str(profile.get("title") or role_key),
        purpose=str(profile.get("purpose") or ""),
        safety_scope=str(invocation.get("safety_scope") or "runtime"),
        can_prepare_actions=_can_prepare_actions(role_key),
        can_execute_actions=_can_execute_actions(role_key, invocation),
        metadata={
            "resolver": "default_competence_role_resolver",
            "project_bound": bool(invocation.get("project_bound")),
            "action": str(invocation.get("action") or ""),
            "override_used": bool(role_override),
        },
    )


def llm_feature_for_role(role_key: str, competence: str) -> str:
    """One model-role mapping for execution and every model selector."""
    if competence == "model_training":
        return "model_training"
    if role_key in {"cv", "codegen", "semantic_selection", "model_training"}:
        return role_key
    if role_key:
        return "agent"
    if competence in {"cv", "codegen", "model_training"}:
        return competence
    return "agent"


def _settings_role_override(settings: Any, competence: str) -> str:
    roles = _mapping(getattr(settings, "competence_roles", None))
    if not roles:
        roles = _mapping(getattr(settings, "llm_competence_roles", None))
    if not roles:
        llm = _mapping(getattr(settings, "llm", None))
        roles = _mapping(llm.get("competence_roles"))
    value = str(roles.get(competence) or "").strip()
    return value


def _normalize_role_key(value: str) -> str:
    text = str(value or "").strip() or "agent"
    return text if text in _ROLE_PROFILES else "agent"


def _can_prepare_actions(role_key: str) -> bool:
    return role_key not in {"support", "i18n_docs", "model_training"}


def _can_execute_actions(role_key: str, invocation: Mapping[str, Any]) -> bool:
    if role_key in {"automation", "tree_modules"}:
        return False
    policy_gates = _mapping(invocation.get("policy_gates"))
    if role_key == "codegen":
        return bool(policy_gates.get("codegen_review_enabled"))
    return False


def _first_text(*values: Any) -> str:
    for value in values:
        text = str(value or "").strip()
        if text:
            return text
    return ""


def _mapping(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    return {}
