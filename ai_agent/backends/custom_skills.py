"""Read-only skills alongside the Custom Agent's existing GUI dispatcher."""

from copy import deepcopy
from dataclasses import replace

from runtime.agent_skills.tools import skill_tool_spec

from ..chat.tool_session import ToolExecution


class SkillDispatcher:
    """Add instruction reads without changing application tool authority.

    Application calls and image validation still go through the GUI owner.
    A competence switch replaces domain tools, while the current skill lease
    stays available until the original planning loop stops or prepares a proposal.
    """

    def __init__(self, dispatcher, skills):
        self.dispatcher = dispatcher
        self.skills = skills
        self.catalog = self._with_skills(dispatcher.catalog if dispatcher is not None else ())

    @staticmethod
    def _with_skills(catalog):
        spec = skill_tool_spec()
        return (*deepcopy(tuple(catalog)), {
            "name": spec.name, "title": "SKILL.md",
            "description": spec.description, "input_schema": dict(spec.input_schema),
            "execution_mode": "read_only",
        })

    def invoke(self, kind, arguments):
        if kind == "screph_skills":
            return ToolExecution({"status": "completed", "output": self.skills.call(arguments)})
        if self.dispatcher is None:
            raise ValueError("Application tools are unavailable in this turn.")
        execution = self.dispatcher.invoke(kind, arguments)
        if execution.catalog is not None:
            self.catalog = self._with_skills(execution.catalog)
            execution = replace(execution, catalog=self.catalog)
        return execution

    def validate_images(self):
        if self.dispatcher is None:
            raise ValueError("Image source validation is unavailable.")
        self.dispatcher.validate_images()
