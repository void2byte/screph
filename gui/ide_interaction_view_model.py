"""Typed view-model for the IDE interaction settings tab."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from copy import deepcopy
from typing import Any

from ide_interaction.launcher_settings import save_bridge_extension_consent
from ide_interaction.agent_handoff_v2.targets import selection_target_ids
from ide_interaction.settings_access import IdeInteractionSettingsPayload
from ide_interaction.settings_schema import IDE_INTERACTION_USER_DEFAULTS
from settings_core.stores import get_nested

_SELECTION_TARGET_IDS = set(selection_target_ids())

def _default(key: str) -> Any:
    return get_nested(IDE_INTERACTION_USER_DEFAULTS, key)


def _normalize_text(value: Any) -> str:
    return str(value or "").strip()


def _normalize_choice(value: Any, *, default_key: str, allowed: set[str]) -> str:
    text = _normalize_text(value)
    if text in allowed:
        return text
    return str(_default(default_key))


def _normalize_code_mode(value: Any) -> str:
    text = _normalize_text(value)
    return text or str(_default("code.mode"))


def _normalize_int_range(
    value: Any,
    *,
    default_key: str,
    minimum: int,
    maximum: int,
) -> int:
    try:
        parsed = int(value)
    except Exception:
        parsed = int(_default(default_key))
    return max(minimum, min(parsed, maximum))


@dataclass(frozen=True)
class IdeInteractionSettingsViewModel:
    project_file_policy: dict = field(default_factory=lambda: deepcopy(_default("agent_handoff.project_file_policy")))
    ask_project_file_policy: bool = bool(_default("agent_handoff.ask_project_file_policy"))
    selected_ide: str = str(_default("ide.selected_ide"))
    send_to_ide_enabled: bool = bool(_default("ide.send_to_ide_enabled"))
    default_projection_strategy: str = str(
        _default("agent_handoff.default_projection_strategy")
    )
    retention_settled_age_days: int = int(
        _default("agent_handoff.retention_settled_age_days")
    )
    retention_max_deliveries_per_workspace: int = int(
        _default("agent_handoff.retention_max_deliveries_per_workspace")
    )
    retention_max_workspace_mib: int = int(
        _default("agent_handoff.retention_max_workspace_mib")
    )
    retention_generation_age_days: int = int(
        _default("agent_handoff.retention_generation_age_days")
    )
    retention_max_generations_per_project: int = int(
        _default("agent_handoff.retention_max_generations_per_project")
    )
    retention_background_enabled: bool = bool(
        _default("agent_handoff.retention_background_enabled")
    )
    code_mode: str = str(_default("code.mode"))
    pearai_executable_path: str = str(_default("pearai.executable_path"))
    pearai_workspace: str = str(_default("pearai.workspace"))
    pearai_extra_args: str = str(_default("pearai.extra_args"))
    codex_vscode_executable_path: str = str(_default("codex_vscode.executable_path"))
    codex_vscode_workspace: str = str(_default("codex_vscode.workspace"))
    codex_vscode_extra_args: str = str(_default("codex_vscode.extra_args"))
    codex_vscode_readiness_strategy: str = str(
        _default("codex_vscode.readiness_strategy")
    )
    codex_vscode_readiness_fixed_delay_ms: int = int(
        _default("codex_vscode.readiness_fixed_delay_ms")
    )
    codegen_project_dir: str = str(_default("codegen.project_dir"))
    codegen_output_dir: str = str(_default("codegen.output_dir"))

    @classmethod
    def load(cls, settings_manager) -> "IdeInteractionSettingsViewModel":
        payload = IdeInteractionSettingsPayload.load(
            settings_manager,
            context="IdeInteractionSettingsViewModel.load",
        )
        return cls(
            project_file_policy=payload.project_file_policy,
            ask_project_file_policy=payload.ask_project_file_policy,
            selected_ide=_normalize_choice(
                payload.selected_ide,
                default_key="ide.selected_ide",
                allowed=_SELECTION_TARGET_IDS,
            ),
            send_to_ide_enabled=bool(payload.send_to_ide_enabled),
            default_projection_strategy=_normalize_choice(
                payload.default_projection_strategy,
                default_key="agent_handoff.default_projection_strategy",
                allowed={
                    "minimal_contract",
                    "indexed_bundle",
                    "contextual_resources",
                },
            ),
            retention_settled_age_days=_normalize_int_range(
                payload.retention_settled_age_days,
                default_key="agent_handoff.retention_settled_age_days",
                minimum=1,
                maximum=3650,
            ),
            retention_max_deliveries_per_workspace=_normalize_int_range(
                payload.retention_max_deliveries_per_workspace,
                default_key=(
                    "agent_handoff.retention_max_deliveries_per_workspace"
                ),
                minimum=1,
                maximum=10_000,
            ),
            retention_max_workspace_mib=_normalize_int_range(
                payload.retention_max_workspace_mib,
                default_key="agent_handoff.retention_max_workspace_mib",
                minimum=16,
                maximum=102_400,
            ),
            retention_generation_age_days=_normalize_int_range(
                payload.retention_generation_age_days,
                default_key="agent_handoff.retention_generation_age_days",
                minimum=1,
                maximum=3650,
            ),
            retention_max_generations_per_project=_normalize_int_range(
                payload.retention_max_generations_per_project,
                default_key=(
                    "agent_handoff.retention_max_generations_per_project"
                ),
                minimum=1,
                maximum=10_000,
            ),
            retention_background_enabled=bool(
                payload.retention_background_enabled
            ),
            code_mode=_normalize_code_mode(payload.code_mode),
            pearai_executable_path=_normalize_text(payload.pearai_executable_path),
            pearai_workspace=_normalize_text(payload.pearai_workspace),
            pearai_extra_args=_normalize_text(payload.pearai_extra_args),
            codex_vscode_executable_path=_normalize_text(
                payload.codex_vscode_executable_path
            ),
            codex_vscode_workspace=_normalize_text(payload.codex_vscode_workspace),
            codex_vscode_extra_args=_normalize_text(
                payload.codex_vscode_extra_args
            ),
            codex_vscode_readiness_strategy=_normalize_choice(
                payload.codex_vscode_readiness_strategy,
                default_key="codex_vscode.readiness_strategy",
                allowed={"fixed_delay"},
            ),
            codex_vscode_readiness_fixed_delay_ms=_normalize_int_range(
                payload.codex_vscode_readiness_fixed_delay_ms,
                default_key="codex_vscode.readiness_fixed_delay_ms",
                minimum=0,
                maximum=60000,
            ),
            codegen_project_dir=_normalize_text(payload.codegen_project_dir),
            codegen_output_dir=_normalize_text(payload.codegen_output_dir),
        )

    def with_code_mode(self, code_mode: str) -> "IdeInteractionSettingsViewModel":
        return replace(self, code_mode=_normalize_code_mode(code_mode))

    def from_widget_values(
        self,
        *,
        selected_ide: str,
        send_to_ide_enabled: bool,
        project_file_policy: dict | None = None,
        ask_project_file_policy: bool | None = None,
        default_projection_strategy: str | None = None,
        retention_settled_age_days: int | None = None,
        retention_max_deliveries_per_workspace: int | None = None,
        retention_max_workspace_mib: int | None = None,
        retention_generation_age_days: int | None = None,
        retention_max_generations_per_project: int | None = None,
        retention_background_enabled: bool | None = None,
        code_mode: str,
        pearai_executable_path: str,
        pearai_workspace: str,
        pearai_extra_args: str,
        codex_vscode_executable_path: str,
        codex_vscode_workspace: str,
        codex_vscode_extra_args: str,
        codegen_project_dir: str,
        codegen_output_dir: str,
        codex_vscode_readiness_strategy: str | None = None,
        codex_vscode_readiness_fixed_delay_ms: int | None = None,
    ) -> "IdeInteractionSettingsViewModel":
        return replace(
            self,
            project_file_policy=self.project_file_policy if project_file_policy is None else project_file_policy,
            ask_project_file_policy=self.ask_project_file_policy if ask_project_file_policy is None else ask_project_file_policy,
            selected_ide=_normalize_choice(
                selected_ide,
                default_key="ide.selected_ide",
                allowed=_SELECTION_TARGET_IDS,
            ),
            send_to_ide_enabled=bool(send_to_ide_enabled),
            default_projection_strategy=_normalize_choice(
                (
                    self.default_projection_strategy
                    if default_projection_strategy is None
                    else default_projection_strategy
                ),
                default_key="agent_handoff.default_projection_strategy",
                allowed={
                    "minimal_contract",
                    "indexed_bundle",
                    "contextual_resources",
                },
            ),
            retention_settled_age_days=_normalize_int_range(
                (
                    self.retention_settled_age_days
                    if retention_settled_age_days is None
                    else retention_settled_age_days
                ),
                default_key="agent_handoff.retention_settled_age_days",
                minimum=1,
                maximum=3650,
            ),
            retention_max_deliveries_per_workspace=_normalize_int_range(
                (
                    self.retention_max_deliveries_per_workspace
                    if retention_max_deliveries_per_workspace is None
                    else retention_max_deliveries_per_workspace
                ),
                default_key=(
                    "agent_handoff.retention_max_deliveries_per_workspace"
                ),
                minimum=1,
                maximum=10_000,
            ),
            retention_max_workspace_mib=_normalize_int_range(
                (
                    self.retention_max_workspace_mib
                    if retention_max_workspace_mib is None
                    else retention_max_workspace_mib
                ),
                default_key="agent_handoff.retention_max_workspace_mib",
                minimum=16,
                maximum=102_400,
            ),
            retention_generation_age_days=_normalize_int_range(
                (
                    self.retention_generation_age_days
                    if retention_generation_age_days is None
                    else retention_generation_age_days
                ),
                default_key="agent_handoff.retention_generation_age_days",
                minimum=1,
                maximum=3650,
            ),
            retention_max_generations_per_project=_normalize_int_range(
                (
                    self.retention_max_generations_per_project
                    if retention_max_generations_per_project is None
                    else retention_max_generations_per_project
                ),
                default_key=(
                    "agent_handoff.retention_max_generations_per_project"
                ),
                minimum=1,
                maximum=10_000,
            ),
            retention_background_enabled=(
                self.retention_background_enabled
                if retention_background_enabled is None
                else bool(retention_background_enabled)
            ),
            code_mode=_normalize_code_mode(code_mode),
            pearai_executable_path=_normalize_text(pearai_executable_path),
            pearai_workspace=_normalize_text(pearai_workspace),
            pearai_extra_args=_normalize_text(pearai_extra_args),
            codex_vscode_executable_path=_normalize_text(
                codex_vscode_executable_path
            ),
            codex_vscode_workspace=_normalize_text(codex_vscode_workspace),
            codex_vscode_extra_args=_normalize_text(codex_vscode_extra_args),
            codex_vscode_readiness_strategy=_normalize_choice(
                (
                    self.codex_vscode_readiness_strategy
                    if codex_vscode_readiness_strategy is None
                    else codex_vscode_readiness_strategy
                ),
                default_key="codex_vscode.readiness_strategy",
                allowed={"fixed_delay"},
            ),
            codex_vscode_readiness_fixed_delay_ms=_normalize_int_range(
                (
                    self.codex_vscode_readiness_fixed_delay_ms
                    if codex_vscode_readiness_fixed_delay_ms is None
                    else codex_vscode_readiness_fixed_delay_ms
                ),
                default_key="codex_vscode.readiness_fixed_delay_ms",
                minimum=0,
                maximum=60000,
            ),
            codegen_project_dir=_normalize_text(codegen_project_dir),
            codegen_output_dir=_normalize_text(codegen_output_dir),
        )

    def to_legacy_config_dict(self) -> dict[str, dict[str, Any]]:
        return {
            "IDE_INTERACTION": {
                "project_file_policy": self.project_file_policy,
                "ask_project_file_policy": self.ask_project_file_policy,
                "selected_ide": self.selected_ide,
                "send_to_ide_enabled": self.send_to_ide_enabled,
                "default_projection_strategy": (
                    self.default_projection_strategy
                ),
                "retention_settled_age_days": self.retention_settled_age_days,
                "retention_max_deliveries_per_workspace": (
                    self.retention_max_deliveries_per_workspace
                ),
                "retention_max_workspace_mib": self.retention_max_workspace_mib,
                "retention_generation_age_days": (
                    self.retention_generation_age_days
                ),
                "retention_max_generations_per_project": (
                    self.retention_max_generations_per_project
                ),
                "retention_background_enabled": (
                    self.retention_background_enabled
                ),
                "code_mode": self.code_mode,
                "pearai_executable_path": self.pearai_executable_path,
                "pearai_workspace": self.pearai_workspace,
                "pearai_extra_args": self.pearai_extra_args,
                "codex_vscode_executable_path": self.codex_vscode_executable_path,
                "codex_vscode_workspace": self.codex_vscode_workspace,
                "codex_vscode_extra_args": self.codex_vscode_extra_args,
                "codex_vscode_readiness_strategy": (
                    self.codex_vscode_readiness_strategy
                ),
                "codex_vscode_readiness_fixed_delay_ms": (
                    self.codex_vscode_readiness_fixed_delay_ms
                ),
                "codegen_project_dir": self.codegen_project_dir,
                "codegen_output_dir": self.codegen_output_dir,
            }
        }

    def persist(self, settings_manager) -> None:
        IdeInteractionSettingsPayload(
            project_file_policy=self.project_file_policy,
            ask_project_file_policy=self.ask_project_file_policy,
            selected_ide=self.selected_ide,
            send_to_ide_enabled=self.send_to_ide_enabled,
            default_projection_strategy=self.default_projection_strategy,
            retention_settled_age_days=self.retention_settled_age_days,
            retention_max_deliveries_per_workspace=(
                self.retention_max_deliveries_per_workspace
            ),
            retention_max_workspace_mib=self.retention_max_workspace_mib,
            retention_generation_age_days=self.retention_generation_age_days,
            retention_max_generations_per_project=(
                self.retention_max_generations_per_project
            ),
            retention_background_enabled=self.retention_background_enabled,
            code_mode=self.code_mode,
            pearai_executable_path=self.pearai_executable_path,
            pearai_workspace=self.pearai_workspace,
            pearai_extra_args=self.pearai_extra_args,
            codex_vscode_executable_path=self.codex_vscode_executable_path,
            codex_vscode_workspace=self.codex_vscode_workspace,
            codex_vscode_extra_args=self.codex_vscode_extra_args,
            codex_vscode_readiness_strategy=self.codex_vscode_readiness_strategy,
            codex_vscode_readiness_fixed_delay_ms=(
                self.codex_vscode_readiness_fixed_delay_ms
            ),
            codegen_project_dir=self.codegen_project_dir,
            codegen_output_dir=self.codegen_output_dir,
        ).persist(
            settings_manager,
            context="IdeInteractionSettingsViewModel.persist",
        )


def persist_bridge_extension_consent(
    settings_manager,
    namespace: str,
    accepted: bool,
) -> None:
    save_bridge_extension_consent(
        settings_manager,
        namespace,
        accepted,
        context="IdeInteractionSettingsViewModel.bridge_consent",
    )
