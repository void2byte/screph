"""Dialog-local settings backend: reads are cached, writes never leave the draft."""

from copy import deepcopy

from settings_core.stores import MISSING, get_nested, set_nested
from settings_modules.settings_registry import build_settings_registry


class SelectorSettingsDraft:
    def __init__(self, source):
        self._source = source
        self._registry = build_settings_registry()
        self._reads = {}
        self._writes = {}
        self._controls = {}

    def get_setting(self, key, default=None, expected_type=None):
        if key not in self._reads:
            spec = self._registry.get(key)
            fallback = spec.default_value() if spec is not None and default is None else default
            self._reads[key] = deepcopy(self._source.get_setting(
                key, fallback, expected_type=expected_type,
            ))
        value = deepcopy(self._reads[key])
        for changed, replacement in self._writes.items():
            if changed == key:
                value = deepcopy(replacement)
            elif changed.startswith(key + ".") and isinstance(value, dict):
                set_nested(value, changed[len(key) + 1:], deepcopy(replacement))
            elif key.startswith(changed + "."):
                value = deepcopy(get_nested(replacement, key[len(changed) + 1:], default))
        return value

    def set_setting(self, key, value):
        spec = self._registry.get(key)
        if spec is None:
            raise KeyError(f"Unknown draft setting: {key}")
        self.get_setting(key, spec.default_value())
        self._writes[key] = deepcopy(spec.validate(value))
        return True

    def update_settings(self, payload):
        values = list(self._flatten(payload))
        # Validate the entire nested write before changing the local overlay.
        validated = {key: self._registry.get(key).validate(value) for key, value in values}
        for key, value in validated.items():
            self.set_setting(key, value)
        return True

    def reload_if_changed(self):
        # Nested skill views must not replace the draft with the live backend.
        return False

    def capture_controls(self, payload):
        self._controls = deepcopy(payload)
        for key, value in self._flatten(payload):
            self.get_setting(key, value)

    def _flatten(self, payload, prefix=""):
        for name, value in payload.items():
            key = f"{prefix}.{name}" if prefix else name
            if self._registry.get(key) is not None:
                yield key, value
            elif isinstance(value, dict) and self._registry.descendants(key):
                yield from self._flatten(value, key)
            else:
                raise KeyError(f"Unknown draft setting: {key}")

    def changes(self, controls):
        patch = {key: deepcopy(value) for key, value in self._writes.items()
                 if value != self._reads[key]}
        baseline = dict(self._flatten(self._controls))
        for key, value in self._flatten(controls):
            if value != baseline.get(key, MISSING):
                patch[key] = deepcopy(value)
        return patch, {key: deepcopy(self._reads[key]) for key in patch}

    def applied(self, controls, patch):
        for key, value in patch.items():
            self._reads[key] = deepcopy(value)
            for cached, previous in self._reads.items():
                if key.startswith(cached + ".") and isinstance(previous, dict):
                    set_nested(previous, key[len(cached) + 1:], deepcopy(value))
        self._writes.clear()
        self.capture_controls(controls)

    @staticmethod
    def nested(patch):
        payload = {}
        for key, value in patch.items():
            set_nested(payload, key, deepcopy(value))
        return payload
