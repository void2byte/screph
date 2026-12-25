"""Typed settings access for WindowCommander."""

from __future__ import annotations

import logging
import os
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from ide_interaction.settings_schema import IDE_INTERACTION_USER_DEFAULTS
from settings_core.issues import (
    SettingsIssue,
    SettingsIssueSeverity,
    report_settings_issue,
)
from settings_core.stores import get_nested
from utils.app_paths import get_runtime_file
from screph_process.messages import translate

logger = logging.getLogger(__name__)

OWNER = "window_commander"
STORE_NAME = "WindowCommanderSettings"
SETTINGS_MANAGER_PATH = "<SettingsManager:settings_modules/settings.json>"
IN_MEMORY_PATH = "<in-memory:window_commander.settings>"

_FIELDS: dict[str, tuple[str, type]] = {
    "char_delay": ("window_commander.char_delay", int),
    "message_timeout_ms": ("window_commander.message_timeout_ms", int),
    "operation_timeout_s": ("window_commander.operation_timeout_s", int),
    "default_delay": ("window_commander.default_delay", int),
    "clear_after_send": ("window_commander.clear_after_send", bool),
    "click_duration": ("window_commander.click_duration", int),
}

_REPORTED_ISSUES: set[tuple[str, str, str]] = set()


def _default(key: str, fallback: Any = None) -> Any:
    return deepcopy(get_nested(IDE_INTERACTION_USER_DEFAULTS, key, fallback))


def default_window_commander_settings() -> dict[str, Any]:
    return {field: _default(key) for field, (key, _type) in _FIELDS.items()}


def get_legacy_window_commander_settings_path() -> str:
    return os.fspath(
        get_runtime_file("ide_interaction", "window_commander", "settings.json")
    )


def _report_once(
    *,
    key: str,
    message: str,
    reason: str,
    details: str = "",
    fallback_value: Any = None,
    severity: SettingsIssueSeverity = SettingsIssueSeverity.ERROR,
    path: str = SETTINGS_MANAGER_PATH,
    context: str,
) -> None:
    issue_id = (context, key, reason)
    if issue_id in _REPORTED_ISSUES:
        return
    _REPORTED_ISSUES.add(issue_id)
    report_settings_issue(
        SettingsIssue(
            key=key,
            owner=OWNER,
            store=STORE_NAME,
            path=path,
            reason=reason,
            message=message,
            details=details,
            fallback_value=fallback_value,
            severity=severity,
            user_action=(
                translate(
                    "CodeIntegrationMessages",
                    "Проверьте настройки WindowCommander или выполните явный сброс "
                    "настроек WindowCommander.",
                )
            ),
        )
    )


def _report_missing_backend_once(context: str) -> None:
    _report_once(
        key="window_commander.settings_backend_missing",
        message=(
            translate(
                "CodeIntegrationMessages",
                "WindowCommander запущен без backend настроек. Используются "
                "in-memory/default значения до закрытия окна.",
            )
        ),
        reason="settings_backend_missing",
        details=translate(
            "CodeIntegrationMessages",
            "{context} не получил injected settings_manager.",
        ).format(context=context),
        fallback_value="WindowCommander defaults",
        severity=SettingsIssueSeverity.WARNING,
        path=IN_MEMORY_PATH,
        context=context,
    )


def _fallback_after_read_error(
    *,
    key: str,
    default: Any,
    context: str,
    exc: Exception,
) -> Any:
    logger.exception("Failed to load WindowCommander setting %s", key)
    _report_once(
        key=key,
        message=(
            translate(
                "CodeIntegrationMessages",
                "Не удалось загрузить настройку WindowCommander. Будет использовано "
                "значение по умолчанию.",
            )
        ),
        reason="default_fallback",
        details=translate(
            "CodeIntegrationMessages",
            "Context: {context}\n"
            "Ошибка: {exc}",
        ).format(context=context, exc=exc),
        fallback_value=default,
        context=context,
    )
    return deepcopy(default)


def _load_value(
    settings_manager: Any,
    *,
    key: str,
    expected_type: type,
    context: str,
) -> Any:
    default = _default(key)
    if settings_manager is None:
        _report_missing_backend_once(context)
        return deepcopy(default)
    try:
        return settings_manager.get_setting(
            key,
            deepcopy(default),
            expected_type=expected_type,
        )
    except TypeError:
        try:
            return settings_manager.get_setting(key, deepcopy(default))
        except Exception as exc:
            return _fallback_after_read_error(
                key=key,
                default=default,
                context=context,
                exc=exc,
            )
    except Exception as exc:
        return _fallback_after_read_error(
            key=key,
            default=default,
            context=context,
            exc=exc,
        )


def _persist_value(
    settings_manager: Any,
    *,
    key: str,
    value: Any,
    context: str,
) -> bool:
    if settings_manager is None:
        _report_missing_backend_once(context)
        return False
    try:
        result = settings_manager.set_setting(key, value)
    except Exception as exc:
        logger.exception("Failed to save WindowCommander setting %s", key)
        _report_once(
            key=key,
            message=translate(
                "CodeIntegrationMessages",
                "Не удалось сохранить настройку WindowCommander.",
            ),
            reason="save_failed",
            details=translate(
                "CodeIntegrationMessages",
                "Context: {context}\n"
                "Ошибка: {exc}",
            ).format(context=context, exc=exc),
            fallback_value=value,
            context=context,
        )
        return False
    if result is False:
        _report_once(
            key=key,
            message=translate(
                "CodeIntegrationMessages",
                "Backend настроек отказался сохранить настройку WindowCommander.",
            ),
            reason="save_failed",
            details=f"Context: {context}",
            fallback_value=value,
            context=context,
        )
        return False
    return True


def _coerce_value(field_name: str, value: Any) -> Any:
    key, expected_type = _FIELDS[field_name]
    default = _default(key)
    if expected_type is bool:
        return bool(value)
    try:
        return expected_type(value)
    except Exception:
        return deepcopy(default)


@dataclass(frozen=True)
class WindowCommanderSettingsPayload:
    char_delay: int = int(_default("window_commander.char_delay"))
    message_timeout_ms: int = int(_default("window_commander.message_timeout_ms"))
    operation_timeout_s: int = int(_default("window_commander.operation_timeout_s"))
    default_delay: int = int(_default("window_commander.default_delay"))
    clear_after_send: bool = bool(_default("window_commander.clear_after_send"))
    click_duration: int = int(_default("window_commander.click_duration"))

    @classmethod
    def load(
        cls,
        settings_manager: Any,
        *,
        context: str = "WindowCommanderSettingsPayload",
    ) -> "WindowCommanderSettingsPayload":
        values: dict[str, Any] = {}
        for field_name, (key, expected_type) in _FIELDS.items():
            values[field_name] = _load_value(
                settings_manager,
                key=key,
                expected_type=expected_type,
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
        for field_name, (key, _expected_type) in _FIELDS.items():
            ok = (
                _persist_value(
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
    _report_once(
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
        _report_once(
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
