"""Shared settings access for namespace applicators."""

from __future__ import annotations

import logging
from copy import deepcopy
from typing import Any

from settings_core.issues import (
    SettingsIssue,
    SettingsIssueSeverity,
    report_settings_issue,
)
from screph_process.messages import translate

logger = logging.getLogger(__name__)

OWNER = "settings_modules.applicators"
STORE_NAME = "NamespaceApplicatorSettings"
SETTINGS_MANAGER_PATH = "<SettingsManager:settings_modules/settings.json>"
IN_MEMORY_PATH = "<in-memory:settings_modules.applicators>"

_REPORTED_ISSUES: set[tuple[str, str, str]] = set()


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
                    "ApplicationMessages",
                    "Проверьте настройки применяемого namespace или выполните явный сброс "
                    "settings.",
                )
            ),
        )
    )


def _report_missing_backend_once(context: str) -> None:
    _report_once(
        key="applicators.settings_backend_missing",
        message=(
            translate(
                "ApplicationMessages",
                "Settings applicator запущен без backend настроек. Используются default "
                "значения до закрытия окна.",
            )
        ),
        reason="settings_backend_missing",
        details=translate(
            "ApplicationMessages",
            "{context} не получил injected settings_manager.",
        ).format(context=context),
        fallback_value="namespace applicator defaults",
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
    logger.exception("Failed to load namespace applicator setting %s", key)
    _report_once(
        key=key,
        message=(
            translate(
                "ApplicationMessages",
                "Не удалось загрузить настройку namespace applicator. Будет использовано "
                "значение по умолчанию.",
            )
        ),
        reason="default_fallback",
        details=translate(
            "ApplicationMessages",
            "Context: {context}\n"
            "Ошибка: {exc}",
        ).format(context=context, exc=exc),
        fallback_value=default,
        context=context,
    )
    return deepcopy(default)


def load_applicator_setting(
    settings_manager: Any,
    key: str,
    default: Any,
    *,
    expected_type: type | None = None,
    context: str = "NamespaceApplicator",
) -> Any:
    if settings_manager is None:
        _report_missing_backend_once(context)
        return deepcopy(default)
    try:
        if expected_type is None:
            return settings_manager.get_setting(key, deepcopy(default))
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
