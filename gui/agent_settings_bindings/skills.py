"""Projection of the loaded nested skills preferences and its explicit rule draft."""

from copy import deepcopy

from settings_modules.control_bindings import ControlBinding, control


class SkillsBinding(ControlBinding):
    def __init__(self, page):
        editor = page.policy_editor
        controls = {
            "agent_skills." + key: control(combo)
            for key, combo in editor.combos.items()
        }
        controls["agent_skills.sources"] = (
            lambda: [key for key, check in editor.source_checks.items() if check.isChecked()],
            lambda values: [check.setChecked(key in values) for key, check in editor.source_checks.items()],
            editor,
        )
        controls["agent_skills.rules"] = (page.rule_values, page.project_rules, page.rule_editor)
        super().__init__(page, controls, after_sync=lambda _: page.refresh_policy_catalog())

    def stored_values(self):
        return {"agent_skills." + key: deepcopy(value)
                for key, value in self.page._service.policy_settings().items()}
