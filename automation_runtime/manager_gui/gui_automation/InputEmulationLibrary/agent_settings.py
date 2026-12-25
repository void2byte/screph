"""Agent settings port for the module's local store; never sends input."""
from copy import deepcopy

from settings_core import SettingSpec, SettingsRegistry
from settings_modules.agent_settings import AgentSettingsService, AgentSettingError, value_revision
from screph_input import settings as owner
from .settings_schema import get_input_emulation_provider

PREFIX = "INPUT_EMULATION."
_PROFILE_FIELDS = frozenset({"hid_vendor_id", "hid_product_id", "hid_usage_page", "hid_usage",
    "hid_interface_number", "hid_control_report_id", "hid_control_method"})


class InputSettingsService(AgentSettingsService):
    def __init__(self, history=None, *, include_profile_fields=False):
        self.history = history
        registry = SettingsRegistry()
        registry.register_provider(get_input_emulation_provider())
        choices = {
            "connection_mode": tuple(sorted(owner.INPUT_CONNECTION_MODES)),
            "usb_profile": tuple(sorted(owner.ARDUINO_USB_PROFILES)),
            "baud_rate": (115200,),
        }
        for key, default in owner.default_input_emulation_settings().items():
            if (key in _PROFILE_FIELDS and not include_profile_fields) or registry.get(PREFIX + key) is not None:
                continue
            registry.register(SettingSpec(key=PREFIX + key,
                value_type=(int, float) if isinstance(default, float) else type(default), default=default,
                choices=choices.get(key),
                owner="input_emulation", description="Input library preference; applies to the next input operation."))
        self._snapshot = None
        super().__init__(self, registry)

    def get_setting(self, key, default=None):
        return self._values().get(key.removeprefix(PREFIX), default)

    def _values(self):
        if self._snapshot is not None:
            return self._snapshot
        try:
            return owner.load_input_emulation_settings(allow_missing=True)
        except owner.InputEmulationSettingsError as exc:
            raise AgentSettingError("input_store_unavailable") from exc

    def read(self, key):
        values = self._values()
        old, self._snapshot = self._snapshot, values
        try:
            result = super().read(key)
            # A USB profile changes related values. Bind every read to the
            # complete store and its current location, never just one leaf.
            result["revision"] = value_revision({"store": str(owner.settings_file_path()), "values": values})
            result["apply_boundary"] = "next_input_operation"
            result["store"] = "input_emulation"
            return result
        finally:
            self._snapshot = old

    def prepare(self, patch, expected_revisions):
        values = self._values()
        old, self._snapshot = self._snapshot, values
        try:
            before, after = super().prepare(patch, expected_revisions)
            candidate = self._candidate(values, after)
            owner._validate_input_emulation_settings(candidate)
            # Report every implied USB-profile change in the reviewed receipt.
            for key, value in candidate.items():
                if values.get(key) != value:
                    before[PREFIX + key] = deepcopy(values.get(key))
                    after[PREFIX + key] = deepcopy(value)
            return before, after
        except owner.InputEmulationSettingsError as exc:
            raise AgentSettingError("value_invalid") from exc
        finally:
            self._snapshot = old

    @staticmethod
    def _candidate(values, patch):
        candidate = deepcopy(values)
        profile = patch.get(PREFIX + "usb_profile")
        if profile is not None:
            candidate.update(owner.arduino_usb_profile_settings(profile))
        candidate.update({key.removeprefix(PREFIX): deepcopy(value) for key, value in patch.items()})
        return candidate

    def apply(self, patch, expected_revisions):
        receipt = {}
        def transform(current):
            old, self._snapshot = self._snapshot, current
            try:
                before, after = self.prepare(patch, expected_revisions)
                receipt.update(before=before, after=after)
                return self._candidate(current, after)
            finally:
                self._snapshot = old
        saved = owner.update_input_emulation_settings(transform, history=self.history)
        revision = value_revision({"store": str(owner.settings_file_path()), "values": saved})
        return {**receipt, "persisted": True, "store": "input_emulation",
                "revisions": {key: revision for key in receipt["after"]},
                "apply_boundaries": {key: "next_input_operation" for key in receipt["after"]}}
