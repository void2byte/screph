"""Typed settings access for selector shell UI helpers."""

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
STORE_NAME = "SelectorShellSettings"
SETTINGS_MANAGER_PATH = "<SettingsManager:settings_modules/settings.json>"
IN_MEMORY_PATH = "<in-memory:screen_selector.selector.shell>"

TOOLTIPS_ENABLED_KEY = "ui.tooltips_enabled"
TOOLTIP_SHOW_DELAY_MS_KEY = "ui.tooltip_show_delay_ms"
TOOLTIP_MAX_WIDTH_PX_KEY = "ui.tooltip_max_width_px"
TOOLTIP_SPOILER_ENABLED_KEY = "ui.tooltip_spoiler_enabled"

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
                    "Проверьте настройки shell UI selector или выполните явный сброс "
                    "selector settings.",
                )
            ),
        )
    )


def _report_missing_backend_once(context: str) -> None:
    _report_once(
        key="selector.shell.settings_backend_missing",
        message=(
            translate(
                "SelectorMessages",
                "Selector shell запущен без backend настроек. Используются in-memory "
                "значения по умолчанию.",
            )
        ),
        reason="settings_backend_missing",
        details=translate(
            "SelectorMessages",
            "{context} не получил injected settings_manager.",
        ).format(context=context),
        fallback_value="selector shell defaults",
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
    logger.exception("Failed to load selector shell setting %s", key)
    _report_once(
        key=key,
        message=(
            translate(
                "SelectorMessages",
                "Не удалось загрузить настройку selector shell. Будет использовано "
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
    return deepcopy(default)


def _load_value(
    settings_manager: Any,
    *,
    key: str,
    default: Any,
    context: str,
) -> Any:
    if settings_manager is None:
        _report_missing_backend_once(context)
        return deepcopy(default)
    try:
        return settings_manager.get_setting(key, deepcopy(default))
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
        logger.exception("Failed to save selector shell setting %s", key)
        _report_once(
            key=key,
            message=translate("SelectorMessages", "Не удалось сохранить настройку selector shell."),
            reason="save_failed",
            details=translate(
                "SelectorMessages",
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
                "SelectorMessages",
                "Backend настроек отказался сохранить настройку selector shell.",
            ),
            reason="save_failed",
            details=f"Context: {context}",
            fallback_value=value,
            context=context,
        )
        return False
    return True


def _normalize_bool(
    value: Any,
    *,
    key: str,
    default: bool,
    context: str,
) -> bool:
    if isinstance(value, bool):
        return value
    _report_once(
        key=key,
        message=(
            translate(
                "SelectorMessages",
                "Настройка selector shell имеет некорректный тип. Будет использовано "
                "значение по умолчанию.",
            )
        ),
        reason="default_fallback",
        details=translate(
            "SelectorMessages",
            "Context: {context}\n"
            "Значение: {value!r}; ожидался bool.",
        ).format(context=context, value=value),
        fallback_value=default,
        context=context,
    )
    return bool(default)


def _normalize_int(
    value: Any,
    *,
    key: str,
    default: int,
    min_value: int,
    context: str,
) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        _report_once(
            key=key,
            message=(
                translate(
                    "SelectorMessages",
                    "Настройка selector shell имеет некорректный тип. Будет использовано "
                    "значение по умолчанию.",
                )
            ),
            reason="default_fallback",
            details=translate(
                "SelectorMessages",
                "Context: {context}\n"
                "Значение: {value!r}; ожидался int.",
            ).format(context=context, value=value),
            fallback_value=default,
            context=context,
        )
        return int(default)
    if value < min_value:
        _report_once(
            key=key,
            message=(
                translate(
                    "SelectorMessages",
                    "Настройка selector shell вне допустимого диапазона. Будет "
                    "использовано значение по умолчанию.",
                )
            ),
            reason="default_fallback",
            details=(
                translate(
                    "SelectorMessages",
                    "Context: {context}\n"
                    "Значение: {value!r}; минимум: {min_value}.",
                ).format(context=context, value=value, min_value=min_value)
            ),
            fallback_value=default,
            context=context,
        )
        return int(default)
    return int(value)


def normalize_tooltip_delay_ms(
    value: Any,
    *,
    context: str = "SelectorTooltipSettings",
) -> int:
    return _normalize_int(
        value,
        key=TOOLTIP_SHOW_DELAY_MS_KEY,
        default=int(_default(TOOLTIP_SHOW_DELAY_MS_KEY, 1000)),
        min_value=0,
        context=context,
    )


def normalize_tooltip_max_width_px(
    value: Any,
    *,
    context: str = "SelectorTooltipSettings",
) -> int:
    return _normalize_int(
        value,
        key=TOOLTIP_MAX_WIDTH_PX_KEY,
        default=int(_default(TOOLTIP_MAX_WIDTH_PX_KEY, 380)),
        min_value=120,
        context=context,
    )


def _settings_manager_for_window(window: Any) -> Any:
    return getattr(window, "settings_manager", None) if window is not None else None


@dataclass(frozen=True)
class TooltipSettings:
    enabled: bool = bool(_default(TOOLTIPS_ENABLED_KEY, True))
    delay_ms: int = int(_default(TOOLTIP_SHOW_DELAY_MS_KEY, 1000))
    max_width_px: int = int(_default(TOOLTIP_MAX_WIDTH_PX_KEY, 380))
    spoiler_enabled: bool = bool(_default(TOOLTIP_SPOILER_ENABLED_KEY, True))

    @classmethod
    def load(
        cls,
        settings_manager: Any,
        *,
        context: str = "SelectorTooltipSettings",
    ) -> "TooltipSettings":
        return cls(
            enabled=_normalize_bool(
                _load_value(
                    settings_manager,
                    key=TOOLTIPS_ENABLED_KEY,
                    default=_default(TOOLTIPS_ENABLED_KEY, True),
                    context=context,
                ),
                key=TOOLTIPS_ENABLED_KEY,
                default=bool(_default(TOOLTIPS_ENABLED_KEY, True)),
                context=context,
            ),
            delay_ms=normalize_tooltip_delay_ms(
                _load_value(
                    settings_manager,
                    key=TOOLTIP_SHOW_DELAY_MS_KEY,
                    default=_default(TOOLTIP_SHOW_DELAY_MS_KEY, 1000),
                    context=context,
                ),
                context=context,
            ),
            max_width_px=normalize_tooltip_max_width_px(
                _load_value(
                    settings_manager,
                    key=TOOLTIP_MAX_WIDTH_PX_KEY,
                    default=_default(TOOLTIP_MAX_WIDTH_PX_KEY, 380),
                    context=context,
                ),
                context=context,
            ),
            spoiler_enabled=_normalize_bool(
                _load_value(
                    settings_manager,
                    key=TOOLTIP_SPOILER_ENABLED_KEY,
                    default=_default(TOOLTIP_SPOILER_ENABLED_KEY, True),
                    context=context,
                ),
                key=TOOLTIP_SPOILER_ENABLED_KEY,
                default=bool(_default(TOOLTIP_SPOILER_ENABLED_KEY, True)),
                context=context,
            ),
        )


def load_tooltip_settings(
    settings_manager: Any,
    *,
    context: str = "SelectorTooltipSettings",
) -> TooltipSettings:
    return TooltipSettings.load(settings_manager, context=context)


def tooltip_settings_for_window(
    window: Any,
    *,
    context: str = "SelectorTooltipSettings",
) -> TooltipSettings:
    return load_tooltip_settings(
        _settings_manager_for_window(window),
        context=context,
    )


def save_tooltips_enabled(
    settings_manager: Any,
    enabled: Any,
    *,
    context: str = "SelectorTooltipSettings",
) -> bool:
    return _persist_value(
        settings_manager,
        key=TOOLTIPS_ENABLED_KEY,
        value=_normalize_bool(
            enabled,
            key=TOOLTIPS_ENABLED_KEY,
            default=bool(_default(TOOLTIPS_ENABLED_KEY, True)),
            context=context,
        ),
        context=context,
    )


def save_tooltip_delay_ms(
    settings_manager: Any,
    delay_ms: Any,
    *,
    context: str = "SelectorTooltipSettings",
) -> bool:
    return _persist_value(
        settings_manager,
        key=TOOLTIP_SHOW_DELAY_MS_KEY,
        value=normalize_tooltip_delay_ms(delay_ms, context=context),
        context=context,
    )


def save_tooltip_max_width_px(
    settings_manager: Any,
    max_width_px: Any,
    *,
    context: str = "SelectorTooltipSettings",
) -> bool:
    return _persist_value(
        settings_manager,
        key=TOOLTIP_MAX_WIDTH_PX_KEY,
        value=normalize_tooltip_max_width_px(max_width_px, context=context),
        context=context,
    )


def save_tooltip_spoiler_enabled(
    settings_manager: Any,
    enabled: Any,
    *,
    context: str = "SelectorTooltipSettings",
) -> bool:
    return _persist_value(
        settings_manager,
        key=TOOLTIP_SPOILER_ENABLED_KEY,
        value=_normalize_bool(
            enabled,
            key=TOOLTIP_SPOILER_ENABLED_KEY,
            default=bool(_default(TOOLTIP_SPOILER_ENABLED_KEY, True)),
            context=context,
        ),
        context=context,
    )
