"""Qt-free knowledge admission. It does not authorize application actions."""

from dataclasses import replace

from .models import SkillError
from .settings_schema import AGENTS, MODES, policy_settings


def current_program_mode(settings):
    """Only the existing coordinated Selector/CV mode can select a specialization."""
    if settings is None:
        return ""
    cv_mode = settings.get_setting("cv.app_mode", None)
    selector_mode = settings.get_setting("selector.app_mode", None)
    if cv_mode not in MODES or selector_mode != cv_mode:
        return ""
    return cv_mode


def read_policy(settings):
    try:
        return policy_settings(settings)
    except (TypeError, ValueError, KeyError) as exc:
        raise SkillError("Invalid skill access preferences.", code="invalid_skill_preferences") from exc


def apply_access(entry, policy, *, agent, mode):
    if agent not in AGENTS:
        raise SkillError("Unknown skill consumer.", code="invalid_skill_agent")
    rule = policy["rules"].get(entry.id or entry.path, {})
    modes = tuple(rule.get("modes", entry.modes))
    recommended = tuple(entry.agents) or AGENTS
    allowed_agents = AGENTS
    if policy["agent_policy"] == "specialized":
        allowed_agents = recommended
    elif policy["agent_policy"] == "assistant_includes_code":
        allowed_agents = tuple(set(recommended) | {"assistant"})
    if "agents" in rule:
        allowed_agents = tuple(rule["agents"])
    reason = "available"
    if entry.access_reason in {"invalid_metadata", "invalid_content"}:
        reason = entry.access_reason
    elif not entry.enabled or rule.get("enabled") is False:
        reason = "disabled"
    elif entry.scope not in policy["sources"]:
        reason = "source_disabled"
    elif agent not in allowed_agents:
        reason = "agent_mismatch"
    elif "modes" in rule and not modes:
        reason = "mode_mismatch"
    elif policy["mode_policy"] == "follow_program":
        if not mode:
            reason = "mode_unresolved"
        elif mode != "general":
            if not modes and policy["unclassified_policy"] != "all_modes":
                reason = "unclassified"
            elif modes and mode not in modes:
                reason = "mode_mismatch"
    return replace(entry, enabled=reason == "available", source_enabled=entry.enabled,
                   access_reason=reason, effective_modes=modes, effective_agents=tuple(allowed_agents))
