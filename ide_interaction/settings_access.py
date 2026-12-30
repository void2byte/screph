"""Typed settings access for IDE interaction UI bindings."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from ide_interaction.settings_io import IdeSettingsAccess, ide_default
from screph_process.messages import QT_TRANSLATE_NOOP
from settings_core.access_boundary import SettingsAccessBoundary

IDE_SETTINGS = IdeSettingsAccess(
    boundary=SettingsAccessBoundary(
        store="IdeInteractionSettingsAccess",
        owner="ide_interaction",
        in_memory_path="<in-memory:ide_interaction.settings>",
        user_action=QT_TRANSLATE_NOOP(
            "CodeIntegrationMessages",
            "Проверьте раздел «Код и IDE» или выполните явный сброс IDE interaction settings.",
        ),
        user_action_context="CodeIntegrationMessages",
    ),
    missing_key="ide.settings_backend_missing",
    missing_message=QT_TRANSLATE_NOOP(
        "CodeIntegrationMessages",
        "IDE interaction settings UI запущен без backend настроек. Используются "
        "in-memory/default значения до закрытия окна.",
    ),
    missing_fallback="IDE interaction defaults",
    read_message=QT_TRANSLATE_NOOP(
        "CodeIntegrationMessages",
        "Не удалось загрузить настройку IDE interaction. Будет использовано значение по "
        "умолчанию.",
    ),
    save_message=QT_TRANSLATE_NOOP("CodeIntegrationMessages", "Не удалось сохранить настройку IDE interaction."),
    declined_message=QT_TRANSLATE_NOOP(
        "CodeIntegrationMessages",
        "Backend настроек отказался сохранить настройку IDE interaction.",
    ),
)

_FIELD_KEYS = {
    "selected_ide": "ide.selected_ide",
    "send_to_ide_enabled": "ide.send_to_ide_enabled",
    "project_file_policy": "agent_handoff.project_file_policy",
    "ask_project_file_policy": "agent_handoff.ask_project_file_policy",
    "default_projection_strategy": "agent_handoff.default_projection_strategy",
    "retention_settled_age_days": "agent_handoff.retention_settled_age_days",
    "retention_max_deliveries_per_workspace": "agent_handoff.retention_max_deliveries_per_workspace",
    "retention_max_workspace_mib": "agent_handoff.retention_max_workspace_mib",
    "retention_generation_age_days": "agent_handoff.retention_generation_age_days",
    "retention_max_generations_per_project": "agent_handoff.retention_max_generations_per_project",
    "retention_background_enabled": "agent_handoff.retention_background_enabled",
    "code_mode": "code.mode",
    "pearai_executable_path": "pearai.executable_path",
    "pearai_workspace": "pearai.workspace",
    "pearai_extra_args": "pearai.extra_args",
    "codex_vscode_executable_path": "codex_vscode.executable_path",
    "codex_vscode_workspace": "codex_vscode.workspace",
    "codex_vscode_extra_args": "codex_vscode.extra_args",
    "codex_vscode_readiness_strategy": "codex_vscode.readiness_strategy",
    "codex_vscode_readiness_fixed_delay_ms": "codex_vscode.readiness_fixed_delay_ms",
    "codegen_project_dir": "codegen.project_dir",
    "codegen_output_dir": "codegen.output_dir",
}


@dataclass(frozen=True)
class IdeInteractionSettingsPayload:
    project_file_policy: dict = field(default_factory=lambda: ide_default("agent_handoff.project_file_policy"))
    ask_project_file_policy: bool = ide_default("agent_handoff.ask_project_file_policy")
    selected_ide: Any = ide_default("ide.selected_ide")
    send_to_ide_enabled: Any = ide_default("ide.send_to_ide_enabled")
    default_projection_strategy: Any = ide_default(
        "agent_handoff.default_projection_strategy"
    )
    retention_settled_age_days: Any = ide_default(
        "agent_handoff.retention_settled_age_days"
    )
    retention_max_deliveries_per_workspace: Any = ide_default(
        "agent_handoff.retention_max_deliveries_per_workspace"
    )
    retention_max_workspace_mib: Any = ide_default(
        "agent_handoff.retention_max_workspace_mib"
    )
    retention_generation_age_days: Any = ide_default(
        "agent_handoff.retention_generation_age_days"
    )
    retention_max_generations_per_project: Any = ide_default(
        "agent_handoff.retention_max_generations_per_project"
    )
    retention_background_enabled: Any = ide_default(
        "agent_handoff.retention_background_enabled"
    )
    code_mode: Any = ide_default("code.mode")
    pearai_executable_path: Any = ide_default("pearai.executable_path")
    pearai_workspace: Any = ide_default("pearai.workspace")
    pearai_extra_args: Any = ide_default("pearai.extra_args")
    codex_vscode_executable_path: Any = ide_default("codex_vscode.executable_path")
    codex_vscode_workspace: Any = ide_default("codex_vscode.workspace")
    codex_vscode_extra_args: Any = ide_default("codex_vscode.extra_args")
    codex_vscode_readiness_strategy: Any = ide_default(
        "codex_vscode.readiness_strategy"
    )
    codex_vscode_readiness_fixed_delay_ms: Any = ide_default(
        "codex_vscode.readiness_fixed_delay_ms"
    )
    codegen_project_dir: Any = ide_default("codegen.project_dir")
    codegen_output_dir: Any = ide_default("codegen.output_dir")

    @classmethod
    def load(
        cls,
        settings_manager: Any,
        *,
        context: str = "IdeInteractionSettingsPayload",
    ) -> "IdeInteractionSettingsPayload":
        values: dict[str, Any] = {}
        for field_name, key in _FIELD_KEYS.items():
            values[field_name] = IDE_SETTINGS.load(
                settings_manager,
                key=key,
                context=context,
            )
        return cls(**values)


def save_ide_changes(settings_manager: Any, changes: Mapping[str, Any], *, context: str) -> bool:
    """Write only the fields edited by this caller."""
    unknown = changes.keys() - _FIELD_KEYS.keys()
    if unknown:
        raise ValueError(f"Unknown IDE settings fields: {unknown}")
    ok = True
    for name, value in changes.items():
        if not IDE_SETTINGS.save(settings_manager, key=_FIELD_KEYS[name], value=value, context=context):
            ok = False
    return ok
