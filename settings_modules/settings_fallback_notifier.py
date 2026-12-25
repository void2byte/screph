"""User-visible reporting for automatic settings fallback events."""

from __future__ import annotations

import logging
import os
import threading
from dataclasses import dataclass
from typing import Any

from settings_core.issues import (
    SettingsIssue,
    SettingsIssueSeverity,
    get_settings_issue_reporter,
    report_settings_issue,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SettingsFallbackNotice:
    key: str
    title: str
    message: str
    details: str = ""


_pending_notices: list[SettingsFallbackNotice] = []
_shown_or_queued_keys: set[str] = set()
_notice_titles: dict[str, str] = {}


def _try_show_notice(
    notice: SettingsFallbackNotice,
    parent: Any = None,
) -> bool:
    try:
        from PySide6.QtWidgets import QApplication, QMessageBox
        from ui_common.non_blocking_dialogs import show_non_blocking_message_box
    except Exception:
        return False

    try:
        if os.environ.get("QT_QPA_PLATFORM", "").split(":", 1)[0].lower() == "offscreen":
            return False
        if os.environ.get("PYTEST_CURRENT_TEST"):
            return False
        if threading.current_thread() is not threading.main_thread():
            return False
        if QApplication.instance() is None:
            return False
        show_non_blocking_message_box(
            parent,
            icon=QMessageBox.Icon.Warning,
            title=notice.title,
            text=notice.message,
            detailed_text=notice.details,
        )
        return True
    except Exception:
        logger.exception(
            "Failed to show settings fallback dialog key=%s",
            notice.key,
        )
        return False


def report_settings_default_fallback(
    *,
    key: str,
    message: str,
    details: str = "",
    parent: Any = None,
    title: str = "Settings Restored From Defaults",
) -> None:
    """Log and surface an automatic fallback to default settings."""
    safe_key = str(key or "settings.default_fallback")
    _notice_titles[safe_key] = title

    report_settings_issue(
        SettingsIssue(
            key=safe_key,
            severity=SettingsIssueSeverity.ERROR,
            message=message,
            details=details,
            reason="default_fallback",
        )
    )


def report_settings_persistence_failure(
    *,
    key: str,
    message: str,
    details: str = "",
    parent: Any = None,
    title: str = "Settings Save Failed",
) -> None:
    """Log and surface a settings write that did not reach durable storage."""
    del parent  # The reporter handler supplies the active GUI parent when flushed.
    safe_key = str(key or "settings.persistence_failure")
    _notice_titles[safe_key] = title
    report_settings_issue(
        SettingsIssue(
            key=safe_key,
            severity=SettingsIssueSeverity.ERROR,
            message=message,
            details=details,
            reason="persistence_failure",
        )
    )


def _handle_reported_settings_issue(issue: SettingsIssue) -> None:
    if not _is_user_visible_fallback_issue(issue):
        return
    safe_key = str(issue.key or "settings.default_fallback")
    if safe_key in _shown_or_queued_keys:
        return
    _shown_or_queued_keys.add(safe_key)

    details = issue.details or ""
    if issue.fallback_value is not None:
        details = (
            f"{details}\n" if details else ""
        ) + f"Default value: {issue.fallback_value!r}"
    notice = SettingsFallbackNotice(
        key=safe_key,
        title=_notice_titles.pop(
            safe_key,
            "Settings Restored From Defaults",
        ),
        message=issue.message,
        details=details,
    )
    if _try_show_notice(notice):
        return
    _pending_notices.append(notice)


def _is_user_visible_fallback_issue(issue: SettingsIssue) -> bool:
    if issue.reason in {"default_fallback", "persistence_failure"}:
        return True
    if issue.fallback_value is not None:
        return True
    return "default" in str(issue.message or "").lower()


def flush_pending_settings_fallback_notices(parent: Any = None) -> None:
    """Show fallback notices that were queued before QApplication existed."""
    if not _pending_notices:
        return

    pending = list(_pending_notices)
    _pending_notices.clear()
    for index, notice in enumerate(pending):
        if not _try_show_notice(notice, parent=parent):
            _pending_notices[:0] = pending[index:]
            break


def clear_settings_fallback_notices_for_tests() -> None:
    _pending_notices.clear()
    _shown_or_queued_keys.clear()
    _notice_titles.clear()


get_settings_issue_reporter().add_handler(_handle_reported_settings_issue)
