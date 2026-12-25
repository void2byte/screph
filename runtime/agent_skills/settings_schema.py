"""User-owned skill admission preferences shared by all managed agents."""

from copy import deepcopy

from settings_core import FallbackPolicy, SettingSpec, SettingsProvider, SettingsScope

MODES = ("general", "gui_automation", "industrial", "uav", "ground_robotics")
AGENTS = ("assistant", "code")
SOURCES = ("builtin", "repo", "user", "system", "admin")
DEFAULTS = {
    "mode_policy": "follow_program",
    "agent_policy": "specialized",
    "unclassified_policy": "general_only",
    "sources": list(SOURCES),
    "rules": {},
}


def valid_subset(value, choices):
    return (isinstance(value, list) and len(value) <= len(choices)
            and all(isinstance(item, str) and item in choices for item in value)
            and len(set(value)) == len(value))


def valid_rule(value):
    return (isinstance(value, dict) and not set(value) - {"enabled", "modes", "agents"}
            and ("enabled" not in value or type(value["enabled"]) is bool)
            and ("modes" not in value or valid_subset(value["modes"], MODES))
            and ("agents" not in value or valid_subset(value["agents"], AGENTS)))


def valid_rules(value):
    return (isinstance(value, dict) and len(value) <= 512
            and all(isinstance(key, str) and 0 < len(key) <= 4096
                    and not any(c in key for c in "\x00\r\n") and valid_rule(rule)
                    for key, rule in value.items()))


def get_agent_skills_provider():
    common = dict(scope=SettingsScope.USER, owner="agent_skills",
                  fallback_policy=FallbackPolicy.FAIL_CLOSED)
    return SettingsProvider(owner="agent_skills", specs=(
        SettingSpec(key="agent_skills.mode_policy", value_type=str,
                    default=DEFAULTS["mode_policy"], choices=("follow_program", "all"),
                    description="Filter skill knowledge by the active program mode.", **common),
        SettingSpec(key="agent_skills.agent_policy", value_type=str,
                    default=DEFAULTS["agent_policy"],
                    choices=("shared", "specialized", "assistant_includes_code"),
                    description="Task knowledge profile; shared explicitly shows all skills. Individual rules take precedence.", **common),
        SettingSpec(key="agent_skills.unclassified_policy", value_type=str,
                    default=DEFAULTS["unclassified_policy"], choices=("general_only", "all_modes"),
                    description="Availability of skills without mode classification.", **common),
        SettingSpec(key="agent_skills.sources", value_type=list, default=list(SOURCES),
                    validator=lambda value: valid_subset(value, SOURCES),
                    description="Enabled skill catalogue sources; grants no tool permissions.", **common),
        SettingSpec(key="agent_skills.rules", value_type=dict, default={}, validator=valid_rules,
                    description="Per-skill enabled/mode/agent overrides, keyed by builtin ID or external path.",
                    **common),
    ))


def policy_settings(settings):
    values = {}
    for spec in get_agent_skills_provider().specs:
        name = spec.key.removeprefix("agent_skills.")
        value = settings.get_setting(spec.key, deepcopy(DEFAULTS[name])) if settings else deepcopy(DEFAULTS[name])
        # Do not rely on a legacy settings facade silently replacing malformed values.
        spec.validate(value)
        values[name] = deepcopy(value)
    return values
