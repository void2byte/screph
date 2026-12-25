"""Typed runtime access to selector-owned settings."""

from __future__ import annotations

import logging
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from screen_selector.settings_schema import SELECTOR_USER_DEFAULTS
from settings_core.issues import (
    SettingsIssue,
    SettingsIssueSeverity,
    report_settings_issue,
)
from settings_core.stores import get_nested
from screph_process.messages import translate

logger = logging.getLogger(__name__)

OWNER = "screen_selector"
STORE_NAME = "SelectorRuntimeSettings"
SETTINGS_MANAGER_PATH = "<SettingsManager:settings_modules/settings.json>"
IN_MEMORY_PATH = "<in-memory:screen_selector.selector>"

FILES_PNG_COMPRESSION_KEY = "files.png_compression"

_REPORTED_ISSUES: set[tuple[str, str, str]] = set()


def _default(key: str, fallback: Any = None) -> Any:
    return deepcopy(get_nested(SELECTOR_USER_DEFAULTS, key, fallback))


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
                    "SelectorMessages",
                    "Проверьте настройки файлов selector или выполните явный сброс "
                    "selector settings.",
                )
            ),
        )
    )


def _fallback_after_error(
    *,
    key: str,
    default: int,
    context: str,
    exc: Exception,
) -> int:
    logger.exception("Failed to load selector setting %s", key)
    _report_once(
        key=key,
        message=(
            translate(
                "SelectorMessages",
                "Не удалось загрузить файловую настройку selector. Будет использовано "
                "значение по умолчанию.",
            )
        ),
        reason="default_fallback",
        details=translate(
            "SelectorMessages",
            "Context: {context}\n"
            "Ошибка: {exc}",
        ).format(context=context, exc=exc),
        fallback_value=default,
        context=context,
    )
    return int(default)


def png_compression_level_to_qt_quality(level: int) -> int:
    """Translate the user PNG compression level (0..9) to Qt quality (100..0)."""
    if isinstance(level, bool) or not isinstance(level, int) or not 0 <= level <= 9:
        raise ValueError("PNG compression level must be an integer from 0 to 9")
    return 100 - round(100 * level / 9)


def _coerce_png_compression(value: Any, *, default: int, context: str) -> int:
    try:
        normalized = int(value)
    except (TypeError, ValueError) as exc:
        return _fallback_after_error(
            key=FILES_PNG_COMPRESSION_KEY,
            default=default,
            context=context,
            exc=exc,
        )
    if 0 <= normalized <= 9:
        return normalized
    _report_once(
        key=FILES_PNG_COMPRESSION_KEY,
        message=(
            translate(
                "SelectorMessages",
                "Настройка PNG-компрессии selector вне допустимого диапазона. Будет "
                "использовано значение по умолчанию.",
            )
        ),
        reason="default_fallback",
        details=translate(
            "SelectorMessages",
            "Context: {context}\n"
            "Значение: {value!r}; допустимо 0..9.",
        ).format(context=context, value=value),
        fallback_value=default,
        context=context,
    )
    return int(default)


def _read_png_compression(
    settings_manager: Any,
    *,
    default: int,
    context: str,
    report_missing_backend: bool,
) -> int:
    if settings_manager is None:
        if report_missing_backend:
            _report_once(
                key="selector.files.settings_backend_missing",
                message=(
                    translate(
                        "SelectorMessages",
                        "Selector file runtime запущен без backend настроек. Используется "
                        "PNG-компрессия по умолчанию.",
                    )
                ),
                reason="settings_backend_missing",
                details=translate(
                    "SelectorMessages",
                    "{context} не получил injected settings_manager.",
                ).format(context=context),
                fallback_value=default,
                severity=SettingsIssueSeverity.WARNING,
                path=IN_MEMORY_PATH,
                context=context,
            )
        return int(default)
    try:
        value = settings_manager.get_setting(
            FILES_PNG_COMPRESSION_KEY,
            deepcopy(default),
            expected_type=int,
        )
    except TypeError:
        try:
            value = settings_manager.get_setting(
                FILES_PNG_COMPRESSION_KEY,
                deepcopy(default),
            )
        except Exception as exc:
            return _fallback_after_error(
                key=FILES_PNG_COMPRESSION_KEY,
                default=default,
                context=context,
                exc=exc,
            )
    except Exception as exc:
        return _fallback_after_error(
            key=FILES_PNG_COMPRESSION_KEY,
            default=default,
            context=context,
            exc=exc,
        )
    return _coerce_png_compression(value, default=default, context=context)


@dataclass(frozen=True)
class SelectorFileSettings:
    png_compression: int = int(_default(FILES_PNG_COMPRESSION_KEY, 6))

    @classmethod
    def load(
        cls,
        settings_manager: Any,
        *,
        context: str = "SelectorFileRuntime",
        report_missing_backend: bool = False,
    ) -> "SelectorFileSettings":
        default = int(_default(FILES_PNG_COMPRESSION_KEY, 6))
        return cls(
            png_compression=_read_png_compression(
                settings_manager,
                default=default,
                context=context,
                report_missing_backend=report_missing_backend,
            )
        )


def selector_settings_manager_for_window(window: Any) -> Any:
    return getattr(window, "settings_manager", None) if window is not None else None


def selector_settings_manager_for_canvas_controller(controller: Any) -> Any:
    return (
        getattr(getattr(controller, "main_window_logic", None), "settings_manager", None)
        if controller is not None
        else None
    )


def selector_file_settings_for_window(
    window: Any,
    *,
    context: str = "SelectorFileRuntime",
) -> SelectorFileSettings:
    return SelectorFileSettings.load(
        selector_settings_manager_for_window(window),
        context=context,
        report_missing_backend=window is not None,
    )


def selector_file_settings_for_canvas_controller(
    controller: Any,
    *,
    context: str = "SelectorFileRuntime",
) -> SelectorFileSettings:
    return SelectorFileSettings.load(
        selector_settings_manager_for_canvas_controller(controller),
        context=context,
        report_missing_backend=controller is not None,
    )
