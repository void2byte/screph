"""Typed access to code-tool mode settings."""

from __future__ import annotations

import logging
from copy import deepcopy
from dataclasses import dataclass, replace
from typing import Any

from ide_interaction.settings_schema import IDE_INTERACTION_USER_DEFAULTS
from settings_core.issues import (
    SettingsIssue,
    SettingsIssueSeverity,
    report_settings_issue,
)
from settings_core.stores import get_nested
from screph_process.messages import translate

logger = logging.getLogger(__name__)

OWNER = "ide_interaction"
STORE_NAME = "CodeModeSettings"
SETTINGS_MANAGER_PATH = "<SettingsManager:settings_modules/settings.json>"
IN_MEMORY_PATH = "<in-memory:ide_interaction.code_mode>"

CODE_MODE_KEY = "code.mode"
MODE_ENABLED_KEYS = {
    "codex_cli": "codex_cli.enabled",
    "pearai": "pearai.enabled",
    "codex_vscode": "codex_vscode.enabled",
    "codegen": "codegen.enabled",
    "trae": "trae.enabled",
    "window_commander": "window_commander.enabled",
    "generic_manual": "generic_manual.enabled",
}

_MISSING_BACKEND_CONTEXTS: set[str] = set()


def _default(key: str, fallback: Any = None) -> Any:
    return deepcopy(get_nested(IDE_INTERACTION_USER_DEFAULTS, key, fallback))


def normalize_code_mode_name(value: Any) -> str:
    return str(value or _default(CODE_MODE_KEY, "pearai")).strip().lower() or str(
        _default(CODE_MODE_KEY, "pearai")
    )


def mode_enabled_key(mode: str) -> str:
    return MODE_ENABLED_KEYS.get(normalize_code_mode_name(mode), "")


def _report_settings_issue(
    *,
    key: str,
    message: str,
    reason: str,
    details: str = "",
    fallback_value: Any = None,
    severity: SettingsIssueSeverity = SettingsIssueSeverity.ERROR,
    path: str = SETTINGS_MANAGER_PATH,
) -> None:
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
                    "Проверьте настройки интеграции с инструментами кода или выполните "
                    "явный сброс IDE/code settings.",
                )
            ),
        )
    )


def _report_missing_backend_once(context: str) -> None:
    if context in _MISSING_BACKEND_CONTEXTS:
        return
    _MISSING_BACKEND_CONTEXTS.add(context)
    _report_settings_issue(
        key="code.mode.settings_backend_missing",
        message=(
            translate(
                "CodeIntegrationMessages",
                "Интеграция с инструментами кода запущена без backend настроек. "
                "Используются in-memory значения до закрытия окна.",
            )
        ),
        reason="settings_backend_missing",
        details=translate(
            "CodeIntegrationMessages",
            "{context} не получил injected settings_manager.",
        ).format(context=context),
        fallback_value="in-memory code mode defaults",
        severity=SettingsIssueSeverity.WARNING,
        path=IN_MEMORY_PATH,
    )


def _load_value(
    settings_manager: Any,
    *,
    key: str,
    default: Any,
    expected_type: type,
    context: str,
) -> Any:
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
            logger.exception("Failed to load code mode setting %s", key)
            _report_settings_issue(
                key=key,
                message=(
                    translate(
                        "CodeIntegrationMessages",
                        "Не удалось загрузить настройку интеграции с инструментами кода. "
                        "Будет использовано значение по умолчанию.",
                    )
                ),
                reason="default_fallback",
                details=translate(
                    "CodeIntegrationMessages",
                    "Context: {context}\n"
                    "Ошибка: {exc}",
                ).format(context=context, exc=exc),
                fallback_value=default,
            )
            return deepcopy(default)
    except Exception as exc:
        logger.exception("Failed to load code mode setting %s", key)
        _report_settings_issue(
            key=key,
            message=(
                translate(
                    "CodeIntegrationMessages",
                    "Не удалось загрузить настройку интеграции с инструментами кода. Будет "
                    "использовано значение по умолчанию.",
                )
            ),
            reason="default_fallback",
            details=translate(
                "CodeIntegrationMessages",
                "Context: {context}\n"
                "Ошибка: {exc}",
            ).format(context=context, exc=exc),
            fallback_value=default,
        )
        return deepcopy(default)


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
        logger.exception("Failed to save code mode setting %s", key)
        _report_settings_issue(
            key=key,
            message=translate(
                "CodeIntegrationMessages",
                "Не удалось сохранить настройку интеграции с инструментами кода.",
            ),
            reason="save_failed",
            details=translate(
                "CodeIntegrationMessages",
                "Context: {context}\n"
                "Ошибка: {exc}",
            ).format(context=context, exc=exc),
        )
        return False
    if result is False:
        _report_settings_issue(
            key=key,
            message=(
                translate(
                    "CodeIntegrationMessages",
                    "Backend настроек отказался сохранить настройку интеграции с "
                    "инструментами кода.",
                )
            ),
            reason="save_failed",
            details=f"Context: {context}",
        )
        return False
    return True


@dataclass(frozen=True)
class CodeModeSettings:
    mode: str = str(_default(CODE_MODE_KEY, "pearai"))
    enabled: bool = True
    enabled_key: str = "pearai.enabled"

    @classmethod
    def load(
        cls,
        settings_manager: Any,
        *,
        context: str = "CodeModeSettings",
    ) -> "CodeModeSettings":
        if settings_manager is None:
            _report_missing_backend_once(context)
            mode = normalize_code_mode_name(None)
            return cls(mode=mode, enabled=True, enabled_key=mode_enabled_key(mode))

        mode = normalize_code_mode_name(
            _load_value(
                settings_manager,
                key=CODE_MODE_KEY,
                default=_default(CODE_MODE_KEY, "pearai"),
                expected_type=str,
                context=context,
            )
        )
        enabled_key = mode_enabled_key(mode)
        enabled_default = True if not enabled_key else bool(_default(enabled_key, True))
        enabled = True
        if enabled_key:
            enabled = bool(
                _load_value(
                    settings_manager,
                    key=enabled_key,
                    default=enabled_default,
                    expected_type=bool,
                    context=context,
                )
            )
        return cls(mode=mode, enabled=enabled, enabled_key=enabled_key)

    def with_enabled(self, checked: bool) -> "CodeModeSettings":
        return replace(self, enabled=bool(checked))

    def with_mode(self, mode: str) -> "CodeModeSettings":
        normalized_mode = normalize_code_mode_name(mode)
        return replace(
            self,
            mode=normalized_mode,
            enabled_key=mode_enabled_key(normalized_mode),
        )

    def persist_enabled(
        self,
        settings_manager: Any,
        *,
        context: str = "CodeModeSettings",
    ) -> bool:
        if not self.enabled_key:
            return True
        return _persist_value(
            settings_manager,
            key=self.enabled_key,
            value=bool(self.enabled),
            context=context,
        )

    def persist_mode(
        self,
        settings_manager: Any,
        *,
        context: str = "CodeModeSettings",
    ) -> bool:
        return _persist_value(
            settings_manager,
            key=CODE_MODE_KEY,
            value=normalize_code_mode_name(self.mode),
            context=context,
        )


def load_code_mode(
    settings_manager: Any,
    *,
    context: str = "CodeModeSettings",
) -> str:
    if settings_manager is None:
        _report_missing_backend_once(context)
        return normalize_code_mode_name(None)
    return normalize_code_mode_name(
        _load_value(
            settings_manager,
            key=CODE_MODE_KEY,
            default=_default(CODE_MODE_KEY, "pearai"),
            expected_type=str,
            context=context,
        )
    )


def save_code_mode(
    settings_manager: Any,
    mode: str,
    *,
    context: str = "CodeModeSettings",
) -> bool:
    return CodeModeSettings().with_mode(mode).persist_mode(
        settings_manager,
        context=context,
    )


class InMemoryCodeModeSettingsAdapter:
    """Small settings backend used when a host did not inject SettingsManager."""

    def __init__(self) -> None:
        self._values: dict[str, Any] = {
            CODE_MODE_KEY: _default(CODE_MODE_KEY, "pearai"),
        }
        for key in MODE_ENABLED_KEYS.values():
            self._values[key] = _default(key, True)

    def get_setting(self, key: str, default: Any = None, expected_type=None):
        value = self._values.get(key, default)
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value

    def set_setting(self, key: str, value: Any) -> bool:
        self._values[key] = value
        return True

    def reload_if_changed(self) -> None:
        return None


def code_mode_settings_backend_or_default(
    settings_manager: Any,
    *,
    context: str,
) -> Any:
    if settings_manager is not None:
        return settings_manager
    _report_missing_backend_once(context)
    return InMemoryCodeModeSettingsAdapter()
