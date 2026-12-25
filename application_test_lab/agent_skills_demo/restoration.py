"""Restore only demo-owned preference data, including an originally absent group."""
from copy import deepcopy


class SkillSettingsRestoration:
    def __init__(self, settings):
        self.settings = settings
        values = settings.get_all_settings()
        self.was_present = "agent_skills" in values
        self.saved = deepcopy(values.get("agent_skills"))
        self.closed = False

    def state(self):
        values = self.settings.get_all_settings()
        return {"present": "agent_skills" in values, "value": values.get("agent_skills")}

    def close(self):
        if self.closed:
            return
        values = self.settings.get_all_settings()
        if self.was_present:
            values["agent_skills"] = deepcopy(self.saved)
        else:
            values.pop("agent_skills", None)
        if self.settings.save_settings(values) is False:
            raise RuntimeError("Cannot restore demonstration skill preferences")
        self.closed = True
