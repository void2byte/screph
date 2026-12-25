"""Typed settings access for IDE interaction UI bindings."""

from __future__ import annotations

import logging
from copy import deepcopy
from dataclasses import dataclass, field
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
STORE_NAME = "IdeInteractionSettingsAccess"
SETTINGS_MANAGER_PATH = "<SettingsManager:settings_modules/settings.json>"
IN_MEMORY_PATH = "<in-memory:ide_interaction.settings>"

_REPORTED_ISSUES: set[tuple[str, str, str]] = set()


def _default(key: str, fallback: Any = None) -> Any:
    return deepcopy(get_nested(IDE_INTERACTION_USER_DEFAULTS, key, fallback))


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
                    "Проверьте раздел «Код и IDE» или выполните явный сброс IDE "
                    "interaction settings.",
                )
            ),
        )
    )


def _report_missing_backend_once(context: str) -> None:
    _report_once(
        key="ide.settings_backend_missing",
        message=(
            translate(
                "CodeIntegrationMessages",
                "IDE interaction settings UI запущен без backend настроек. Используются "
                "in-memory/default значения до закрытия окна.",
            )
        ),
        reason="settings_backend_missing",
        details=translate(
            "CodeIntegrationMessages",
            "{context} не получил injected settings_manager.",
        ).format(context=context),
        fallback_value="IDE interaction defaults",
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
    logger.exception("Failed to load IDE interaction setting %s", key)
    _report_once(
        key=key,
        message=(
            translate(
                "CodeIntegrationMessages",
                "Не удалось загрузить настройку IDE interaction. Будет использовано "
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
        logger.exception("Failed to save IDE interaction setting %s", key)
        _report_once(
            key=key,
            message=translate(
                "CodeIntegrationMessages",
                "Не удалось сохранить настройку IDE interaction.",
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
                "Backend настроек отказался сохранить настройку IDE interaction.",
            ),
            reason="save_failed",
            details=f"Context: {context}",
            fallback_value=value,
            context=context,
        )
        return False
    return True


_FIELD_SPECS: dict[str, tuple[str, type]] = {
    "selected_ide": ("ide.selected_ide", str),
    "send_to_ide_enabled": ("ide.send_to_ide_enabled", bool),
    "project_file_policy": ("agent_handoff.project_file_policy", dict),
    "ask_project_file_policy": ("agent_handoff.ask_project_file_policy", bool),
    "default_projection_strategy": (
        "agent_handoff.default_projection_strategy",
        str,
    ),
    "retention_settled_age_days": (
        "agent_handoff.retention_settled_age_days",
        int,
    ),
    "retention_max_deliveries_per_workspace": (
        "agent_handoff.retention_max_deliveries_per_workspace",
        int,
    ),
    "retention_max_workspace_mib": (
        "agent_handoff.retention_max_workspace_mib",
        int,
    ),
    "retention_generation_age_days": (
        "agent_handoff.retention_generation_age_days",
        int,
    ),
    "retention_max_generations_per_project": (
        "agent_handoff.retention_max_generations_per_project",
        int,
    ),
    "retention_background_enabled": (
        "agent_handoff.retention_background_enabled",
        bool,
    ),
    "code_mode": ("code.mode", str),
    "pearai_executable_path": ("pearai.executable_path", str),
    "pearai_workspace": ("pearai.workspace", str),
    "pearai_extra_args": ("pearai.extra_args", str),
    "codex_vscode_executable_path": ("codex_vscode.executable_path", str),
    "codex_vscode_workspace": ("codex_vscode.workspace", str),
    "codex_vscode_extra_args": ("codex_vscode.extra_args", str),
    "codex_vscode_readiness_strategy": ("codex_vscode.readiness_strategy", str),
    "codex_vscode_readiness_fixed_delay_ms": (
        "codex_vscode.readiness_fixed_delay_ms",
        int,
    ),
    "codegen_project_dir": ("codegen.project_dir", str),
    "codegen_output_dir": ("codegen.output_dir", str),
}


@dataclass(frozen=True)
class IdeInteractionSettingsPayload:
    project_file_policy: dict = field(default_factory=lambda: _default("agent_handoff.project_file_policy"))
    ask_project_file_policy: bool = _default("agent_handoff.ask_project_file_policy")
    selected_ide: Any = _default("ide.selected_ide")
    send_to_ide_enabled: Any = _default("ide.send_to_ide_enabled")
    default_projection_strategy: Any = _default(
        "agent_handoff.default_projection_strategy"
    )
    retention_settled_age_days: Any = _default(
        "agent_handoff.retention_settled_age_days"
    )
    retention_max_deliveries_per_workspace: Any = _default(
        "agent_handoff.retention_max_deliveries_per_workspace"
    )
    retention_max_workspace_mib: Any = _default(
        "agent_handoff.retention_max_workspace_mib"
    )
    retention_generation_age_days: Any = _default(
        "agent_handoff.retention_generation_age_days"
    )
    retention_max_generations_per_project: Any = _default(
        "agent_handoff.retention_max_generations_per_project"
    )
    retention_background_enabled: Any = _default(
        "agent_handoff.retention_background_enabled"
    )
    code_mode: Any = _default("code.mode")
    pearai_executable_path: Any = _default("pearai.executable_path")
    pearai_workspace: Any = _default("pearai.workspace")
    pearai_extra_args: Any = _default("pearai.extra_args")
    codex_vscode_executable_path: Any = _default("codex_vscode.executable_path")
    codex_vscode_workspace: Any = _default("codex_vscode.workspace")
    codex_vscode_extra_args: Any = _default("codex_vscode.extra_args")
    codex_vscode_readiness_strategy: Any = _default(
        "codex_vscode.readiness_strategy"
    )
    codex_vscode_readiness_fixed_delay_ms: Any = _default(
        "codex_vscode.readiness_fixed_delay_ms"
    )
    codegen_project_dir: Any = _default("codegen.project_dir")
    codegen_output_dir: Any = _default("codegen.output_dir")

    @classmethod
    def load(
        cls,
        settings_manager: Any,
        *,
        context: str = "IdeInteractionSettingsPayload",
    ) -> "IdeInteractionSettingsPayload":
        values: dict[str, Any] = {}
        for field_name, (key, expected_type) in _FIELD_SPECS.items():
            values[field_name] = _load_value(
                settings_manager,
                key=key,
                expected_type=expected_type,
                context=context,
            )
        return cls(**values)

    def persist(
        self,
        settings_manager: Any,
        *,
        context: str = "IdeInteractionSettingsPayload",
    ) -> bool:
        ok = True
        for field_name, (key, _expected_type) in _FIELD_SPECS.items():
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
