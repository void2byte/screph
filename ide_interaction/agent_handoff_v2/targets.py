"""Single production catalog for agent-IDE handoff targets."""

from __future__ import annotations

from dataclasses import dataclass

from .errors import UnsupportedTargetError


@dataclass(frozen=True)
class AgentIdeTarget:
    target_id: str
    display_name: str
    adapter_profile_id: str
    generation_supported: bool
    selection_supported: bool
    automatic_transport: bool
    workspace_source: str


_TARGETS = (
    AgentIdeTarget(
        target_id="codex_cli", display_name="Codex for Windows",
        adapter_profile_id="codex_cli_managed", generation_supported=True,
        selection_supported=True, automatic_transport=True,
        workspace_source="canonical_parent",
    ),
    AgentIdeTarget(
        target_id="codex_vscode",
        display_name="Codex VS Code",
        adapter_profile_id="codex_vscode_manual_bridge",
        generation_supported=True,
        selection_supported=True,
        automatic_transport=True,
        workspace_source="codex_vscode_settings",
    ),
    AgentIdeTarget(
        target_id="trae",
        display_name="Trae",
        adapter_profile_id="trae_window_manual",
        generation_supported=True,
        selection_supported=True,
        automatic_transport=True,
        workspace_source="canonical_parent",
    ),
    AgentIdeTarget(
        target_id="pearai",
        display_name="PearAI",
        adapter_profile_id="pearai_manual",
        generation_supported=True,
        selection_supported=True,
        automatic_transport=True,
        workspace_source="pearai_settings",
    ),
    AgentIdeTarget(
        target_id="codegen",
        display_name="Screph Code",
        adapter_profile_id="screph_code",
        generation_supported=True,
        selection_supported=True,
        automatic_transport=True,
        workspace_source="canonical_parent",
    ),
    AgentIdeTarget(
        target_id="generic_manual",
        display_name="Generic manual bundle",
        adapter_profile_id="generic_manual_bundle",
        generation_supported=True,
        selection_supported=True,
        automatic_transport=False,
        workspace_source="canonical_parent",
    ),
)
_BY_ID = {target.target_id: target for target in _TARGETS}


def agent_ide_targets() -> tuple[AgentIdeTarget, ...]:
    return _TARGETS


def get_agent_ide_target(target_id: str) -> AgentIdeTarget:
    normalized = str(target_id or "").strip().lower()
    try:
        return _BY_ID[normalized]
    except KeyError as exc:
        raise UnsupportedTargetError(
            f"unknown agent IDE target: {normalized}"
        ) from exc


def generation_target_ids() -> tuple[str, ...]:
    return tuple(
        target.target_id for target in _TARGETS if target.generation_supported
    )


def selection_target_ids() -> tuple[str, ...]:
    return tuple(
        target.target_id for target in _TARGETS if target.selection_supported
    )


__all__ = [
    "AgentIdeTarget",
    "agent_ide_targets",
    "generation_target_ids",
    "get_agent_ide_target",
    "selection_target_ids",
]
