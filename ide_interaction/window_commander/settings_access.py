"""Typed settings access for WindowCommander."""

from __future__ import annotations

import logging
import os
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from ide_interaction.settings_io import IdeSettingsAccess, ide_default
from screph_process.messages import QT_TRANSLATE_NOOP, translate
from settings_core.access_boundary import SettingsAccessBoundary
from settings_core.issues import SettingsIssueSeverity
from utils.app_paths import get_runtime_file

logger = logging.getLogger(__name__)

_ACCESS = IdeSettingsAccess(
    boundary=SettingsAccessBoundary(
        store="WindowCommanderSettings",
        owner="window_commander",
        in_memory_path="<in-memory:window_commander.settings>",
        user_action=QT_TRANSLATE_NOOP(
            "CodeIntegrationMessages",
            "Проверьте настройки WindowCommander или выполните явный сброс настроек "
            "WindowCommander.",
        ),
        user_action_context="CodeIntegrationMessages",
    ),
    missing_key="window_commander.settings_backend_missing",
    missing_message=QT_TRANSLATE_NOOP(
        "CodeIntegrationMessages",
        "WindowCommander запущен без backend настроек. Используются in-memory/default значения "
        "до закрытия окна.",
    ),
    missing_fallback="WindowCommander defaults",
    read_message=QT_TRANSLATE_NOOP(
        "CodeIntegrationMessages",
        "Не удалось загрузить настройку WindowCommander. Будет использовано значение по "
        "умолчанию.",
    ),
    save_message=QT_TRANSLATE_NOOP("CodeIntegrationMessages", "Не удалось сохранить настройку WindowCommander."),
    declined_message=QT_TRANSLATE_NOOP(
        "CodeIntegrationMessages",
        "Backend настроек отказался сохранить настройку WindowCommander.",
    ),
)

_FIELDS = {
    "char_delay": "window_commander.char_delay",
    "message_timeout_ms": "window_commander.message_timeout_ms",
    "operation_timeout_s": "window_commander.operation_timeout_s",
    "default_delay": "window_commander.default_delay",
    "clear_after_send": "window_commander.clear_after_send",
    "click_duration": "window_commander.click_duration",
}


def default_window_commander_settings() -> dict[str, Any]:
    return {field: ide_default(key) for field, key in _FIELDS.items()}


def get_legacy_window_commander_settings_path() -> str:
    return os.fspath(
        get_runtime_file("ide_interaction", "window_commander", "settings.json")
    )


def _coerce_value(field_name: str, value: Any) -> Any:
    default = ide_default(_FIELDS[field_name])
    expected_type = type(default)
    if expected_type is bool:
        return bool(value)
    try:
        return expected_type(value)
    except Exception:
        return deepcopy(default)


@dataclass(frozen=True)
class WindowCommanderSettingsPayload:
    char_delay: int = int(ide_default("window_commander.char_delay"))
    message_timeout_ms: int = int(ide_default("window_commander.message_timeout_ms"))
    operation_timeout_s: int = int(ide_default("window_commander.operation_timeout_s"))
    default_delay: int = int(ide_default("window_commander.default_delay"))
    clear_after_send: bool = bool(ide_default("window_commander.clear_after_send"))
    click_duration: int = int(ide_default("window_commander.click_duration"))

    @classmethod
    def load(
        cls,
        settings_manager: Any,
        *,
        context: str = "WindowCommanderSettingsPayload",
    ) -> "WindowCommanderSettingsPayload":
        values: dict[str, Any] = {}
        for field_name, key in _FIELDS.items():
            values[field_name] = _ACCESS.load(
                settings_manager,
                key=key,
                context=context,
            )
        return cls(**values)

    @classmethod
    def from_mapping(
        cls,
        payload: Mapping[str, Any],
    ) -> "WindowCommanderSettingsPayload":
        return cls(
            **{
                field_name: _coerce_value(field_name, payload.get(field_name))
                for field_name in _FIELDS
            }
        )

    def to_dict(self) -> dict[str, Any]:
        return {field_name: getattr(self, field_name) for field_name in _FIELDS}

    def persist(
        self,
        settings_manager: Any,
        *,
        context: str = "WindowCommanderSettingsPayload",
    ) -> bool:
        ok = True
        for field_name, key in _FIELDS.items():
            ok = (
                _ACCESS.save(
                    settings_manager,
                    key=key,
                    value=getattr(self, field_name),
                    context=context,
                )
                and ok
            )
        return ok


def reset_legacy_window_commander_settings_file_if_present(
    settings_file: str | os.PathLike[str] | None = None,
    *,
    context: str = "WindowCommanderSettings.legacy_file",
) -> str:
    resolved = os.fspath(settings_file or get_legacy_window_commander_settings_path())
    if not os.path.exists(resolved):
        return resolved
    _ACCESS.boundary.report_once(
        key="window_commander.settings.legacy_file",
        message=(
            translate(
                "CodeIntegrationMessages",
                "Устаревший файл настроек WindowCommander больше не используется. "
                "Настройки будут взяты из общей системы настроек.",
            )
        ),
        reason="legacy_reset",
        details=translate("CodeIntegrationMessages", "Файл: {resolved}").format(resolved=resolved),
        fallback_value="window commander provider settings",
        path=resolved,
        context=context,
    )
    try:
        Path(resolved).unlink()
    except Exception as exc:
        logger.warning(
            "Failed to remove legacy WindowCommander settings file %s: %s",
            resolved,
            exc,
        )
        _ACCESS.boundary.report_once(
            key="window_commander.settings.legacy_file_remove_failed",
            message=translate(
                "CodeIntegrationMessages",
                "Не удалось удалить устаревший файл настроек WindowCommander.",
            ),
            reason="legacy_reset_failed",
            details=translate(
                "CodeIntegrationMessages",
                "Файл: {resolved}\n"
                "Ошибка: {exc}",
            ).format(resolved=resolved, exc=exc),
            fallback_value="window commander provider settings",
            severity=SettingsIssueSeverity.WARNING,
            path=resolved,
            context=context,
        )
    return resolved
