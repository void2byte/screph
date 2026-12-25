"""CV-specific settings boundary defaults."""

from __future__ import annotations

from dataclasses import dataclass

from settings_core.access_boundary import (
    DEFAULT_SETTINGS_MANAGER_PATH,
    SettingsAccessBoundary,
)
from screph_process.messages import QT_TRANSLATE_NOOP

DEFAULT_USER_ACTION = (
    QT_TRANSLATE_NOOP(
        "SettingsMessages",
        "Проверьте настройки CV или выполните явный сброс CV settings.",
    )
)


@dataclass(frozen=True)
class CVSettingsBoundary(SettingsAccessBoundary):
    owner: str = "screen_selector.cv"
    default_path: str = DEFAULT_SETTINGS_MANAGER_PATH
    in_memory_path: str = "<in-memory:screen_selector.cv>"
    user_action: str = DEFAULT_USER_ACTION
