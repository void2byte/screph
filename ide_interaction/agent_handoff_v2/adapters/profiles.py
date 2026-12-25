"""Truthful, versioned profiles for production handoff adapters."""

from __future__ import annotations

from dataclasses import dataclass

from ..capabilities import AgentCapability
from ..errors import UnsupportedTargetError


@dataclass(frozen=True)
class AdapterProfile:
    profile_id: str
    version: str
    transport_capabilities: tuple[AgentCapability, ...]
    agent_environment_capabilities: tuple[AgentCapability, ...]
    host_enforced_guarantees: tuple[str, ...]
    observable_events: tuple[str, ...]
    maximum_state: str
    write_enforcement: str
    result_observability: str
    production: bool = True

    @property
    def capabilities(self) -> tuple[AgentCapability, ...]:
        """Compatibility projection for the current v2 transport schema."""

        ordered: list[AgentCapability] = []
        for capability in (
            *self.transport_capabilities,
            *self.agent_environment_capabilities,
        ):
            if capability not in ordered:
                ordered.append(capability)
        return tuple(ordered)


_PROFILES = {
    "codex_desktop": AdapterProfile(
        profile_id="codex_desktop", version="2.0.0",
        transport_capabilities=(AgentCapability.RESOURCE_DELIVERY,),
        agent_environment_capabilities=(AgentCapability.WORKSPACE_READ, AgentCapability.WORKSPACE_WRITE),
        host_enforced_guarantees=("bundle_integrity",),
        observable_events=("bundle_materialized", "transport_accepted"),
        maximum_state="adapter_accepted", write_enforcement="observed_only",
        result_observability="unobserved",
    ),
    "codex_cli_managed": AdapterProfile(
        profile_id="codex_cli_managed", version="2.0.0",
        transport_capabilities=(AgentCapability.RESOURCE_DELIVERY, AgentCapability.CANCELLATION,
                                AgentCapability.TURN_EVENTS, AgentCapability.RESULT_RETURN),
        agent_environment_capabilities=(AgentCapability.WORKSPACE_READ, AgentCapability.WORKSPACE_WRITE),
        host_enforced_guarantees=("bundle_integrity",),
        observable_events=("bundle_materialized", "transport_accepted", "turn_started", "turn_completed", "change_observed", "result_collected"),
        maximum_state="terminal", write_enforcement="observed_only",
        result_observability="runtime",
    ),
    "codex_vscode_manual_bridge": AdapterProfile(
        profile_id="codex_vscode_manual_bridge",
        version="2.0.0",
        transport_capabilities=(
            AgentCapability.RESOURCE_DELIVERY,
            AgentCapability.CANCELLATION,
        ),
        agent_environment_capabilities=(AgentCapability.WORKSPACE_READ,),
        host_enforced_guarantees=("bundle_integrity",),
        observable_events=(
            "bundle_materialized",
            "transport_accepted",
            "prompt_copied_for_user",
        ),
        maximum_state="prepared_for_user",
        write_enforcement="observed_only",
        result_observability="unobserved",
    ),
    "screph_code": AdapterProfile(
        profile_id="screph_code",
        version="2.0.0",
        transport_capabilities=(
            AgentCapability.RESOURCE_DELIVERY,
            AgentCapability.TURN_SUBMIT,
            AgentCapability.CANCELLATION,
        ),
        agent_environment_capabilities=(
            AgentCapability.WORKSPACE_READ,
            AgentCapability.WORKSPACE_WRITE,
            AgentCapability.TURN_EVENTS,
            AgentCapability.DIFF_OBSERVE,
            AgentCapability.RESULT_RETURN,
        ),
        host_enforced_guarantees=(
            "file_tool_workspace_containment",
            "file_tool_write_policy",
            "explicit_host_command_authority",
        ),
        observable_events=(
            "bundle_materialized",
            "turn_started",
            "turn_completed",
            "change_observed",
            "verification_observed",
            "result_collected",
        ),
        maximum_state="terminal",
        write_enforcement="enforced_by_host",
        result_observability="runtime",
    ),
    "pearai_manual": AdapterProfile(
        profile_id="pearai_manual",
        version="2.0.0",
        transport_capabilities=(AgentCapability.RESOURCE_DELIVERY,),
        agent_environment_capabilities=(),
        host_enforced_guarantees=("bundle_integrity",),
        observable_events=("transport_accepted",),
        maximum_state="adapter_accepted",
        write_enforcement="observed_only",
        result_observability="unobserved",
    ),
    "trae_window_manual": AdapterProfile(
        profile_id="trae_window_manual",
        version="2.0.0",
        transport_capabilities=(),
        agent_environment_capabilities=(),
        host_enforced_guarantees=(),
        observable_events=("transport_accepted",),
        maximum_state="adapter_accepted",
        write_enforcement="observed_only",
        result_observability="unobserved",
    ),
    "codex_app_server_research": AdapterProfile(
        profile_id="codex_app_server_research",
        version="2.0.0",
        transport_capabilities=(
            AgentCapability.RESOURCE_DELIVERY,
            AgentCapability.TURN_SUBMIT,
            AgentCapability.TURN_EVENTS,
            AgentCapability.CANCELLATION,
        ),
        agent_environment_capabilities=(
            AgentCapability.WORKSPACE_READ,
            AgentCapability.WORKSPACE_WRITE,
        ),
        host_enforced_guarantees=(),
        observable_events=("turn_started",),
        maximum_state="running",
        write_enforcement="unsupported",
        result_observability="unverified",
        production=False,
    ),
    "generic_manual_bundle": AdapterProfile(
        profile_id="generic_manual_bundle",
        version="2.0.0",
        transport_capabilities=(AgentCapability.RESOURCE_DELIVERY,),
        agent_environment_capabilities=(),
        host_enforced_guarantees=("bundle_integrity",),
        observable_events=("bundle_materialized",),
        maximum_state="materialized",
        write_enforcement="observed_only",
        result_observability="unobserved",
    ),
}


def get_adapter_profile(profile_id: str) -> AdapterProfile:
    normalized = str(profile_id or "").strip()
    profile = _PROFILES.get(normalized)
    if profile is None:
        raise UnsupportedTargetError(f"unknown v2 adapter profile: {normalized}")
    return profile


def production_profiles() -> tuple[AdapterProfile, ...]:
    return tuple(profile for profile in _PROFILES.values() if profile.production)
