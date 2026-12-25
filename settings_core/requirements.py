"""Shared requirements for settings backend injection."""

from __future__ import annotations

from typing import Any

from settings_core.issues import (
    SettingsIssue,
    SettingsIssueSeverity,
    report_settings_issue,
)
from screph_process.messages import translate


def require_settings_manager(settings_manager: Any, *, owner: str) -> Any:
    """Require a host-provided settings manager before touching settings."""
    if settings_manager is not None:
        return settings_manager

    safe_owner = str(owner or "settings")
    report_settings_issue(
        SettingsIssue(
            key="settings.injection.backend_missing",
            owner=safe_owner,
            store="InjectedSettingsManager",
            path="<injected-settings-manager>",
            reason="settings_backend_missing",
            message=(
                translate(
                    "ApplicationMessages",
                    "Runtime component был создан без injected settings_manager. "
                    "Standalone fallback через SettingsManager.instance() запрещен.",
                )
            ),
            details=f"Owner: {safe_owner}",
            fallback_value=None,
            severity=SettingsIssueSeverity.ERROR,
            user_action=(
                translate(
                    "ApplicationMessages",
                    "Создавайте компонент через host/root Screph или передайте "
                    "settings_manager явно.",
                )
            ),
        )
    )
    raise ValueError(
        f"{safe_owner} requires an injected settings_manager from the host/root "
        "window. Standalone fallback via SettingsManager.instance() is not "
        "allowed in runtime component constructors."
    )
