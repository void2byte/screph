"""Shared mutable settings contract for integration-style test doubles."""

from __future__ import annotations

from typing import Any


class SettingsPatchTestDouble:
    """Apply a checked batch to in-memory settings with infallible writes."""

    def apply_settings_patch(self, patch, expected_values):
        if any(
            self.get_setting(key, "") != value
            for key, value in expected_values.items()
        ):
            return False
        return all(self.set_setting(key, value) is not False for key, value in patch.items())


class MutableSettingsTestDouble:
    """Supply the mandatory write half of the injected settings contract."""

    def set_setting(self, key: str, value: Any) -> bool:
        for attribute in ("values", "_values", "data"):
            storage = getattr(self, attribute, None)
            if isinstance(storage, dict):
                storage[str(key)] = value
                return True
        written = getattr(self, "_written_settings", None)
        if not isinstance(written, dict):
            written = {}
            self._written_settings = written
        written[str(key)] = value
        return True

    def update_settings(self, values: dict[str, Any]) -> bool:
        return all(self.set_setting(key, value) for key, value in values.items())
