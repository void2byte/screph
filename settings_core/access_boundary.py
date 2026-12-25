"""Small shared boundary for settings access with diagnostics."""

from __future__ import annotations

import os
import traceback
import weakref
from collections import OrderedDict
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass, field
from threading import RLock
from typing import Any

from .issues import (
    SettingsIssue,
    SettingsIssueSeverity,
    get_settings_issue_reporter,
    report_settings_issue,
)
from screph_process.messages import QT_TRANSLATE_NOOP, translate

DEFAULT_SETTINGS_MANAGER_PATH = "<SettingsManager:settings_modules/settings.json>"


class CommitOutcome:
    """Result of one grouped publication: ``saved`` is None until it is known."""

    __slots__ = ("saved",)

    def __init__(self) -> None:
        self.saved: bool | None = None


@contextmanager
def one_commit(settings_manager: Any):
    """Publish the settings written by one user action as one commit.

    The scope belongs to the settings owner (``SettingsManager.one_commit``):
    values become active at once and are saved together when the action ends.
    A store without it, such as an in-memory panel store or a dialog draft,
    writes each value as before, and the outcome stays unknown.
    """
    scope = getattr(settings_manager, "one_commit", None)
    if not callable(scope):
        yield CommitOutcome()
        return
    with scope() as outcome:
        yield outcome

_MAX_REPORTED_ISSUES = 256


@dataclass(frozen=True)
class SettingsAccessBoundary:
    """Report settings access failures without turning callers into a DI framework."""

    store: str
    owner: str
    default_path: str = DEFAULT_SETTINGS_MANAGER_PATH
    in_memory_path: str = "<in-memory:settings>"
    user_action: str = QT_TRANSLATE_NOOP(
        "SettingsMessages",
        "Проверьте настройки или выполните явный сброс.",
    )
    _reported: OrderedDict = field(default_factory=OrderedDict, init=False, repr=False, compare=False)
    _report_lock: Any = field(default_factory=RLock, init=False, repr=False, compare=False)

    def _issue_path(self, settings_manager: Any, path: str | None = None) -> str:
        if path:
            return os.fspath(path)
        for name in ("settings_path", "path"):
            try:
                value = getattr(settings_manager, name, None)
            except Exception:
                continue  # Diagnostics must still work for a failed backend.
            if isinstance(value, (str, os.PathLike)) and value:
                return os.fspath(value)
        return self.default_path

    def _issue_id(self, key, reason, context, path, settings_manager):
        normalized_path = path
        if path and not path.startswith(("<", ":")):
            normalized_path = os.path.normcase(os.path.abspath(path))
        return (
            get_settings_issue_reporter().generation,
            normalized_path, id(settings_manager), context, key, reason,
        )

    def _clear_failure(
        self, settings_manager, *, key: str, context: str, reason: str, path: str | None = None,
    ) -> None:
        issue_id = self._issue_id(key, reason, context, self._issue_path(settings_manager, path), settings_manager)
        with self._report_lock:
            self._reported.pop(issue_id, None)

    def report_once(
        self,
        *,
        key: str,
        message: str,
        reason: str,
        context: str,
        details: str = "",
        fallback_value: Any = None,
        severity: SettingsIssueSeverity = SettingsIssueSeverity.ERROR,
        path: str | None = None,
        dedupe: bool = True,
        settings_manager: Any = None,
    ) -> None:
        issue_path = self._issue_path(settings_manager, path)
        issue_id = self._issue_id(key, reason, context, issue_path, settings_manager)
        if dedupe:
            try:
                backend_ref = weakref.ref(settings_manager) if settings_manager is not None else None
            except TypeError:
                # A non-weak-referenceable backend is reported without dedupe;
                # retaining it or trusting a recyclable id would hide failures.
                dedupe = False
        if dedupe:
            with self._report_lock:
                if issue_id in self._reported:
                    previous = self._reported[issue_id]
                    if previous is None or previous() is settings_manager:
                        self._reported.move_to_end(issue_id)
                        return
                self._reported[issue_id] = backend_ref
                if len(self._reported) > _MAX_REPORTED_ISSUES:
                    self._reported.popitem(last=False)
        report_settings_issue(
            SettingsIssue(
                key=key,
                owner=self.owner,
                store=self.store,
                path=issue_path,
                reason=reason,
                message=message,
                details=details,
                fallback_value=fallback_value,
                severity=severity,
                user_action=translate("SettingsMessages", self.user_action),
            )
        )

    def report_missing_backend_once(
        self,
        *,
        key: str,
        message: str,
        context: str,
        fallback_value: Any,
        details: str | None = None,
    ) -> None:
        self.report_once(
            key=key,
            message=message,
            reason="settings_backend_missing",
            details=details or translate(
                "ApplicationMessages",
                "{context} не получил injected settings_manager.",
            ).format(context=context),
            fallback_value=fallback_value,
            severity=SettingsIssueSeverity.WARNING,
            path=self.in_memory_path,
            context=context,
        )

    def load_value(
        self,
        settings_manager: Any,
        *,
        key: str,
        default: Any,
        context: str,
        expected_type: type | None = None,
        failure_message: str | None = None,
        report_missing_backend: bool = True,
        missing_backend_key: str | None = None,
        missing_backend_message: str | None = None,
        missing_backend_fallback: Any = None,
        retry_without_expected_type_on_type_error: bool = False,
        dedupe_failures: bool = True,
    ) -> Any:
        if settings_manager is None:
            if report_missing_backend:
                self.report_missing_backend_once(
                    key=missing_backend_key or f"{key}.settings_backend_missing",
                    message=missing_backend_message
                    or (
                        translate(
                            "ApplicationMessages",
                            "Настройки запрошены без backend. Используется значение по "
                            "умолчанию.",
                        )
                    ),
                    context=context,
                    fallback_value=(
                        deepcopy(default)
                        if missing_backend_fallback is None
                        else missing_backend_fallback
                    ),
                )
            return deepcopy(default)

        self._clear_failure(
            None, key=missing_backend_key or f"{key}.settings_backend_missing",
            context=context, reason="settings_backend_missing", path=self.in_memory_path,
        )
        try:
            value = self._get_setting(
                settings_manager,
                key=key,
                default=default,
                expected_type=expected_type,
            )
            self._clear_failure(settings_manager, key=key, context=context, reason="default_fallback")
            return value
        except TypeError as exc:
            if expected_type is not None and retry_without_expected_type_on_type_error:
                try:
                    value = settings_manager.get_setting(key, deepcopy(default))
                    self._clear_failure(settings_manager, key=key, context=context, reason="default_fallback")
                    return value
                except Exception as retry_exc:
                    return self._fallback_after_read_error(
                        settings_manager=settings_manager,
                        key=key,
                        default=default,
                        context=context,
                        exc=retry_exc,
                        failure_message=failure_message,
                        dedupe=dedupe_failures,
                    )
            return self._fallback_after_read_error(
                settings_manager=settings_manager,
                key=key,
                default=default,
                context=context,
                exc=exc,
                failure_message=failure_message,
                dedupe=dedupe_failures,
            )
        except Exception as exc:
            return self._fallback_after_read_error(
                settings_manager=settings_manager,
                key=key,
                default=default,
                context=context,
                exc=exc,
                failure_message=failure_message,
                dedupe=dedupe_failures,
            )

    def save_value(
        self,
        settings_manager: Any,
        *,
        key: str,
        value: Any,
        context: str,
        failure_message: str | None = None,
        backend_declined_message: str | None = None,
        fallback_value: Any = None,
        dedupe_failures: bool = True,
        report_missing_backend: bool = True,
        missing_backend_key: str | None = None,
        missing_backend_message: str | None = None,
        missing_backend_fallback: Any = "in-memory settings defaults",
    ) -> bool:
        if settings_manager is None:
            if report_missing_backend:
                self.report_missing_backend_once(
                    key=missing_backend_key or f"{key}.settings_backend_missing",
                    message=missing_backend_message
                    or (
                        translate(
                            "ApplicationMessages",
                            "Настройки запрошены без backend. Изменения не будут сохранены.",
                        )
                    ),
                    context=context,
                    fallback_value=missing_backend_fallback,
                )
            return False
        self._clear_failure(
            None, key=missing_backend_key or f"{key}.settings_backend_missing",
            context=context, reason="settings_backend_missing", path=self.in_memory_path,
        )
        try:
            result = settings_manager.set_setting(key, value)
        except Exception as exc:
            self.report_once(
                settings_manager=settings_manager,
                key=key,
                message=failure_message or translate(
                    "ApplicationMessages",
                    "Не удалось сохранить настройку.",
                ),
                reason="save_failed",
                details=f"Context: {context}\n{''.join(traceback.format_exception(exc))}",
                fallback_value=fallback_value,
                context=context,
                dedupe=dedupe_failures,
            )
            return False
        if result is False:
            self.report_once(
                settings_manager=settings_manager,
                key=key,
                message=backend_declined_message
                or translate(
                    "ApplicationMessages",
                    "Backend настроек отказался сохранить настройку.",
                ),
                reason="save_failed",
                details=f"Context: {context}",
                fallback_value=fallback_value,
                context=context,
                dedupe=dedupe_failures,
            )
            return False
        self._clear_failure(settings_manager, key=key, context=context, reason="save_failed")
        return True

    def _fallback_after_read_error(
        self,
        *,
        settings_manager: Any,
        key: str,
        default: Any,
        context: str,
        exc: Exception,
        failure_message: str | None,
        dedupe: bool,
    ) -> Any:
        self.report_once(
            settings_manager=settings_manager,
            key=key,
            message=failure_message
            or (
                translate(
                    "ApplicationMessages",
                    "Не удалось загрузить настройку. Будет использовано значение по "
                    "умолчанию.",
                )
            ),
            reason="default_fallback",
            details=f"Context: {context}\n{''.join(traceback.format_exception(exc))}",
            fallback_value=default,
            context=context,
            dedupe=dedupe,
        )
        return deepcopy(default)

    @staticmethod
    def _get_setting(
        settings_manager: Any,
        *,
        key: str,
        default: Any,
        expected_type: type | None,
    ) -> Any:
        if expected_type is None:
            return settings_manager.get_setting(key, deepcopy(default))
        return settings_manager.get_setting(
            key,
            deepcopy(default),
            expected_type=expected_type,
        )
