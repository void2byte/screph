"""Exact Agent access to timeline preferences through their module owner."""
from dataclasses import asdict

from settings_core import SettingSpec, SettingsRegistry
from settings_modules.agent_settings import AgentSettingError, AgentSettingsService, value_revision
from . import settings as owner

PREFIX = "timeline_module."


class TimelineSettingsService(AgentSettingsService):
    def __init__(self, history=None):
        self.history = history
        registry = SettingsRegistry()
        choices = {
            "implementation": owner.TIMELINE_IMPLEMENTATIONS,
            "presentation_mode": owner.PRESENTATION_MODES,
            "interaction_tool": owner.INTERACTION_TOOLS,
        }
        for key, default in asdict(owner.TimelineModuleSettings()).items():
            registry.register(SettingSpec(key=PREFIX + key, owner="timeline_module", default=default,
                value_type=(int, float) if type(default) is float else type(default),
                choices=choices.get(key, (False, True) if type(default) is bool else None),
                description="Timeline preference; applied when the timeline is refreshed or recreated."))
        self._snapshot = None
        super().__init__(self, registry)

    def _values(self):
        if self._snapshot is not None:
            return self._snapshot
        try:
            return asdict(owner.load_timeline_settings_strict())
        except owner.TimelineSettingsError as exc:
            raise AgentSettingError("timeline_store_unavailable") from exc

    def get_setting(self, key, default=None):
        return self._values().get(key.removeprefix(PREFIX), default)

    def read(self, key):
        values = self._values()
        previous, self._snapshot = self._snapshot, values
        try:
            result = super().read(key)
            result.update(revision=value_revision({"store": str(owner.timeline_settings_path()), "values": values}),
                          store="timeline_module", apply_boundary="timeline_recreation")
            return result
        finally:
            self._snapshot = previous

    def prepare(self, patch, expected_revisions):
        values = self._values()
        previous, self._snapshot = self._snapshot, values
        try:
            # SettingSpec may coerce values; this owner requires exact raw types.
            if isinstance(patch, dict):
                owner.validate_timeline_settings({**values, **{
                    key.removeprefix(PREFIX) if isinstance(key, str) else key: value
                    for key, value in patch.items()}})
            before, after = super().prepare(patch, expected_revisions)
            owner.validate_timeline_settings({**values, **{key.removeprefix(PREFIX): value for key, value in after.items()}})
            return before, after
        except owner.TimelineSettingsError as exc:
            raise AgentSettingError("value_invalid") from exc
        finally:
            self._snapshot = previous

    def apply(self, patch, expected_revisions):
        receipt = {}
        def transform(current):
            previous, self._snapshot = self._snapshot, current
            try:
                before, after = self.prepare(patch, expected_revisions)
                receipt.update(before=before, after=after)
                return {**current, **{key.removeprefix(PREFIX): value for key, value in after.items()}}
            finally:
                self._snapshot = previous
        try:
            saved = owner.update_timeline_settings(transform, history=self.history)
        except owner.TimelineSettingsError as exc:
            raise AgentSettingError("timeline_store_unavailable") from exc
        revision = value_revision({"store": str(owner.timeline_settings_path()), "values": asdict(saved)})
        return {**receipt, "persisted": True, "store": "timeline_module",
                "revisions": {key: revision for key in receipt["after"]},
                "apply_boundaries": {key: "timeline_recreation" for key in receipt["after"]}}
