"""IDE diagnostics and schema defaults for the shared settings boundary."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from ide_interaction.settings_schema import IDE_INTERACTION_USER_DEFAULTS
from screph_process.messages import translate
from settings_core.access_boundary import SettingsAccessBoundary
from settings_core.stores import MISSING, get_nested


def ide_default(key: str) -> Any:
    value = get_nested(IDE_INTERACTION_USER_DEFAULTS, key)
    if value is MISSING:
        raise KeyError(f"Undeclared IDE setting: {key}")
    return deepcopy(value)


@dataclass(frozen=True)
class IdeSettingsAccess:
    """Keep translated diagnostics local to each IDE component."""

    boundary: SettingsAccessBoundary
    missing_key: str
    missing_message: str
    missing_fallback: str
    read_message: str
    save_message: str
    declined_message: str

    def report_missing(self, context: str) -> None:
        self.boundary.report_missing_backend_once(
            key=self.missing_key,
            message=translate("CodeIntegrationMessages", self.missing_message),
            context=context,
            fallback_value=self.missing_fallback,
        )

    def load(
        self, manager: Any, *, key: str, context: str, raise_on_error: bool = False,
    ) -> Any:
        default = ide_default(key)
        if manager is None:
            self.report_missing(context)
            return default
        return self.boundary.load_value(
            manager,
            key=key,
            default=default,
            expected_type=type(default),
            context=context,
            missing_backend_key=self.missing_key,
            failure_message=translate("CodeIntegrationMessages", self.read_message),
            raise_on_error=raise_on_error,
        )

    def save(self, manager: Any, *, key: str, value: Any, context: str) -> bool:
        if manager is None:
            self.report_missing(context)
            return False
        return self.boundary.save_value(
            manager,
            key=key,
            value=value,
            context=context,
            missing_backend_key=self.missing_key,
            failure_message=translate("CodeIntegrationMessages", self.save_message),
            backend_declined_message=translate("CodeIntegrationMessages", self.declined_message),
        )
