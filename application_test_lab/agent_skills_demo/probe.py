"""Disposable preferences and real library admission evidence; no inference engine."""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path

from runtime.agent_skills import SkillError, SkillLibrary
from runtime.agent_skills.packages import builtin_entries
from runtime.agent_skills.settings_schema import DEFAULTS, MODES


class SettingsSnapshot:
    """A private copy using the production get/set preference contract."""
    def __init__(self, values):
        self.values = deepcopy(values)

    def get_setting(self, key, default=None):
        value = self.values
        for part in key.split("."):
            if not isinstance(value, dict) or part not in value:
                return deepcopy(default)
            value = value[part]
        return deepcopy(value)

    def set_setting(self, key, value):
        target = self.values
        parts = key.split(".")
        for part in parts[:-1]:
            target = target.setdefault(part, {})
        target[parts[-1]] = deepcopy(value)
        return True


def _names(turn):
    return sorted(row["name"] for row in turn.call({"command": "list"})["skills"])


def _denied(operation, expected):
    try:
        operation()
    except SkillError as error:
        if error.code != expected:
            raise AssertionError(f"Expected {expected}, received {error.code}") from error
        return error.code
    raise AssertionError(f"Skill access should have failed with {expected}")


def verify_skill_distribution(values, workspace_root, *, should_stop=None):
    """Use SkillLibrary/SkillTurn and coordinated production mode resolution.

    Only disposable preference data and an empty test project are changed. The
    custom discovery backend reads documents and never starts a model runtime.
    """
    settings = SettingsSnapshot(values)
    settings.set_setting("agent_skills", {**deepcopy(DEFAULTS), "sources": ["builtin"],
                                         "agent_policy": "shared"})
    settings.set_setting("codex_agent.account_profile", {"mode": "isolated", "home": ""})
    project = Path(workspace_root) / "skill-probe-project"
    project.mkdir(parents=True, exist_ok=True)
    entries, errors = builtin_entries()
    if errors or not entries:
        raise AssertionError("The shipped skill packages must be intact")
    all_names = sorted(entry.name for entry in entries)
    gui_names = sorted(entry.name for entry in entries if "gui_automation" in entry.modes)
    libraries = {agent: SkillLibrary(settings, str(project), backend="custom", agent=agent)
                 for agent in ("assistant", "code")}
    turns = []

    def turn(agent="assistant", text=""):
        value = libraries[agent].prepare_turn(text, should_stop=should_stop)
        turns.append(value)
        return value

    def mode(value):
        settings.set_setting("cv.app_mode", value)
        settings.set_setting("selector.app_mode", value)

    evidence = {"model_called": False, "qualification": "knowledge_distribution",
                "mode_matrix": {}, "role_catalogs": {}, "denials": {}}
    try:
        for value in MODES:
            mode(value)
            actual = _names(turn())
            expected = all_names if value == "general" else sorted(
                entry.name for entry in entries if value in entry.modes)
            if actual != expected:
                raise AssertionError(f"Unexpected effective catalogue for {value}: {actual}")
            evidence["mode_matrix"][value] = actual
        mode("gui_automation")
        libraries["assistant"].set_policy("agent_policy", "specialized")
        for agent in libraries:
            actual = _names(turn(agent))
            expected = sorted(entry.name for entry in entries
                              if agent in entry.agents and entry.name in gui_names)
            if actual != expected or not actual:
                raise AssertionError(f"Unexpected specialization catalogue for {agent}")
            evidence["role_catalogs"][agent] = actual
        visual = next(entry for entry in entries if entry.name == "gui-visual-targets")
        active = turn(text="$gui-visual-targets")
        skill_ref = next(row["skill_ref"] for row in active.call({"command": "list"})["skills"]
                         if row["name"] == visual.name)
        body = active.call({"command": "read", "skill_ref": skill_ref})["text"]
        if not body or body not in active.selected_text() or active.native_inputs() != [
                {"type": "skill", "name": visual.name, "path": visual.path}]:
            raise AssertionError("Explicit selection did not deliver the real instruction text")
        reference = next(path for path in visual.files if path != "SKILL.md")
        reference_text = active.call({"command": "read", "skill_ref": skill_ref,
                                     "relative_path": reference})["text"]
        if not reference_text:
            raise AssertionError("The packaged reference was empty")
        evidence["read"] = {"skill": visual.name, "body_sha256": sha256(body.encode()).hexdigest(),
                            "reference": reference, "reference_sha256": sha256(reference_text.encode()).hexdigest()}
        evidence["denials"]["code_read_analysis"] = _denied(
            lambda: turn("code", text="$gui-visual-targets"), "disabled_skill")
        libraries["assistant"].set_rule(visual.id, {"enabled": False})
        evidence["denials"]["revoked_turn"] = _denied(
            lambda: active.call({"command": "read", "skill_ref": skill_ref}), "changed_skill_scope")
        evidence["denials"]["revoked_new_turn"] = _denied(
            lambda: turn(text="$gui-visual-targets"), "disabled_skill")
        for field in ("agents", "modes"):
            libraries["assistant"].set_rule(visual.id, {field: []})
            for agent in libraries:
                evidence["denials"][f"empty_{field}_{agent}"] = _denied(
                    lambda a=agent: turn(a, text="$gui-visual-targets"), "disabled_skill")
        libraries["assistant"].reset_rule(visual.id)
        libraries["assistant"].set_policy("agent_policy", "assistant_includes_code")
        if _names(turn()) != gui_names:
            raise AssertionError("The Agent did not receive the explicitly included Code knowledge")
        evidence["assistant_includes_code"] = gui_names
        mode("industrial")
        gui_only = {entry.name for entry in entries
                    if "gui_automation" in entry.modes and "industrial" not in entry.modes}
        if set(_names(turn())) & gui_only:
            raise AssertionError("GUI skills leaked into the industrial program mode")
        libraries["assistant"].set_policy("mode_policy", "all")
        if _names(turn()) != all_names:
            raise AssertionError("The explicit all-modes preference was not respected")
        libraries["assistant"].set_policy("mode_policy", "follow_program")
        settings.set_setting("selector.app_mode", "gui_automation")
        if _names(turn()):
            raise AssertionError("Uncoordinated program modes must fail closed")
        evidence["unresolved_mode"] = []
        mode("gui_automation")
        active = turn()
        mode("industrial")
        evidence["denials"]["changed_program_mode"] = _denied(active.prompt_catalog, "changed_skill_scope")
        libraries["assistant"].set_policy("sources", [])
        for agent in libraries:
            empty = turn(agent)
            if _names(empty) or empty.prompt_catalog():
                raise AssertionError("An empty source list must produce no model catalogue")
        evidence["empty_sources"] = []
        active = turns[0]
        active.close()
        evidence["denials"]["closed_turn"] = _denied(active.prompt_catalog, "closed_skill_turn")
        return evidence
    finally:
        for value in turns:
            value.close()
