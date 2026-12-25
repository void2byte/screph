"""Typed settings for the single point-prompt candidate tool."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import StrEnum
from typing import Any, Mapping


POINT_PROMPT_SETTINGS_KEY = "cv.point_prompt"


class PointPromptScope(StrEnum):
    ACTIVE_ROI = "active_roi"
    ACTIVE_OBJECT = "active_object"
    FULL_SOURCE = "full_source"


@dataclass(frozen=True, slots=True)
class PointPromptSettings:
    enabled: bool = False
    auto_method: bool = True
    method_id: str = "Point-Region-Grow"
    scope: PointPromptScope = PointPromptScope.FULL_SOURCE

    def __post_init__(self) -> None:
        if not isinstance(self.enabled, bool) or not isinstance(self.auto_method, bool):
            raise TypeError("Point-prompt enabled/auto_method settings must be booleans.")
        method_id = str(self.method_id or "").strip()
        if not method_id:
            raise ValueError("Point-prompt method_id is required.")
        object.__setattr__(self, "method_id", method_id)
        object.__setattr__(self, "scope", PointPromptScope(self.scope))

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any]) -> "PointPromptSettings":
        if not isinstance(payload, Mapping):
            raise TypeError("Point-prompt settings must be an object.")
        expected = {"enabled", "auto_method", "method_id", "scope"}
        if set(payload) != expected:
            raise ValueError("Point-prompt settings keys are invalid.")
        return cls(
            enabled=payload["enabled"],
            auto_method=payload["auto_method"],
            method_id=str(payload["method_id"]),
            scope=PointPromptScope(str(payload["scope"])),
        )

    @classmethod
    def load(cls, settings_manager: Any) -> "PointPromptSettings":
        if settings_manager is None:
            raise RuntimeError("Point-prompt settings backend is unavailable.")
        value = settings_manager.get_setting(
            POINT_PROMPT_SETTINGS_KEY,
            asdict(cls()),
            dict,
        )
        return cls.from_payload(value)

    def as_flat_settings(self) -> dict[str, Any]:
        return {
            f"{POINT_PROMPT_SETTINGS_KEY}.enabled": self.enabled,
            f"{POINT_PROMPT_SETTINGS_KEY}.auto_method": self.auto_method,
            f"{POINT_PROMPT_SETTINGS_KEY}.method_id": self.method_id,
            f"{POINT_PROMPT_SETTINGS_KEY}.scope": self.scope.value,
        }


def point_prompt_settings_for_panel(panel: Any) -> PointPromptSettings:
    manager = getattr(getattr(panel, "mw", None), "settings_manager", None)
    return PointPromptSettings.load(manager)


def save_point_prompt_settings_for_panel(
    panel: Any,
    settings: PointPromptSettings,
) -> None:
    manager = getattr(getattr(panel, "mw", None), "settings_manager", None)
    if manager is None:
        raise RuntimeError("Point-prompt settings backend is unavailable.")
    for key, value in settings.as_flat_settings().items():
        if not manager.set_setting(key, value):
            raise RuntimeError(f"Failed to persist point-prompt setting {key!r}.")


__all__ = [
    "POINT_PROMPT_SETTINGS_KEY",
    "PointPromptScope",
    "PointPromptSettings",
    "point_prompt_settings_for_panel",
    "save_point_prompt_settings_for_panel",
]
