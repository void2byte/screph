"""Passive capability projection for the portable local voice runtime."""

from __future__ import annotations

from capability_registry.contracts import (
    CapabilityBlocker,
    CapabilityDefinition,
    CapabilityEvidence,
    CapabilitySnapshot,
    CapabilityState,
    ProbeClass,
    ProbeRequest,
    utc_now_iso,
)
from voice_control.session.selection import (
    VOSK_BATCH_CAPABILITY_ID,
    VOSK_CAPABILITY_DESCRIPTORS,
    VOSK_LIVE_CAPABILITY_ID,
)

from .runtime_dependencies import map_runtime_dependency_status


VOICE_RUNTIME_COMPONENT_ID = "voice.local"
VOICE_RUNTIME_DEPENDENCY_CAPABILITY_ID = (
    f"runtime.dependency.{VOICE_RUNTIME_COMPONENT_ID}"
)
_DESCRIPTORS_BY_CAPABILITY = {
    descriptor.capability_id: descriptor
    for descriptor in VOSK_CAPABILITY_DESCRIPTORS
}


class VoiceRuntimePassiveProvider:
    """Describe usable Vosk modes from runtime-dependency-owned evidence."""

    provider_id = "voice_runtime"
    supported_probe_classes = frozenset({ProbeClass.PASSIVE})

    def __init__(self, *, state_store=None) -> None:
        if state_store is None:
            from runtime.dependencies.state_store import (
                RuntimeDependencyStateStore,
            )

            state_store = RuntimeDependencyStateStore()
        self._state_store = state_store
        self._definitions = (
            CapabilityDefinition(
                capability_id=VOSK_BATCH_CAPABILITY_ID,
                title="Vosk batch voice recognition",
                description=(
                    "Offline bounded-recording recognition through the "
                    "portable voice session lifecycle."
                ),
                category="voice.local",
                owner_id=self.provider_id,
                maturity=_DESCRIPTORS_BY_CAPABILITY[
                    VOSK_BATCH_CAPABILITY_ID
                ].maturity,
                required_capability_ids=(
                    VOICE_RUNTIME_DEPENDENCY_CAPABILITY_ID,
                ),
                repair_action_ids=(
                    f"open_runtime_dependencies:{VOICE_RUNTIME_COMPONENT_ID}",
                ),
                task_ids=("voice.recognize.batch",),
            ),
            CapabilityDefinition(
                capability_id=VOSK_LIVE_CAPABILITY_ID,
                title="Vosk live voice recognition",
                description=(
                    "Offline partial-transcript recognition through the "
                    "portable voice session lifecycle."
                ),
                category="voice.local",
                owner_id=self.provider_id,
                maturity=_DESCRIPTORS_BY_CAPABILITY[
                    VOSK_LIVE_CAPABILITY_ID
                ].maturity,
                required_capability_ids=(
                    VOICE_RUNTIME_DEPENDENCY_CAPABILITY_ID,
                ),
                repair_action_ids=(
                    f"open_runtime_dependencies:{VOICE_RUNTIME_COMPONENT_ID}",
                ),
                task_ids=("voice.recognize.live",),
            ),
        )

    def definitions(self):
        return self._definitions

    def probe(self, request: ProbeRequest):
        if request.is_cancelled():
            return ()
        dependency_snapshot = self._state_store.load()
        component = next(
            (
                item
                for item in dependency_snapshot.components
                if item.id == VOICE_RUNTIME_COMPONENT_ID
            ),
            None,
        )
        if component is None:
            return tuple(
                CapabilitySnapshot.unknown(
                    definition.capability_id,
                    self.provider_id,
                    warning="voice_runtime_dependency_snapshot_missing",
                )
                for definition in self._definitions
            )

        state = map_runtime_dependency_status(
            component.status,
            enabled=component.enabled,
        )
        blockers = _blockers_for_state(state, component.status)
        checked_at = dependency_snapshot.last_probe_at or utc_now_iso()
        return tuple(
            CapabilitySnapshot(
                capability_id=definition.capability_id,
                provider_id=self.provider_id,
                state=state,
                checked_at=checked_at,
                blockers=blockers,
                evidence=(
                    _descriptor_evidence(
                        definition.capability_id,
                        component,
                    ),
                ),
                stale=not bool(dependency_snapshot.last_probe_at),
                incomplete=False,
            )
            for definition in self._definitions
        )


def _descriptor_evidence(capability_id: str, component) -> CapabilityEvidence:
    descriptor = _DESCRIPTORS_BY_CAPABILITY[capability_id]
    audio_format = descriptor.default_audio_format
    return CapabilityEvidence(
        probe_id="voice_runtime_dependency_projection",
        facts={
            "component_id": VOICE_RUNTIME_COMPONENT_ID,
            "status": component.status,
            "enabled": component.enabled,
            "selected_source": component.selected_source,
            "effective_source": component.effective_source,
            "installed_by_screph": component.installed_by_screph,
            "provider_id": descriptor.provider_id,
            "mode": descriptor.mode.value,
            "transport": descriptor.transport,
            "supports_interim": descriptor.supports_interim,
            "maturity": descriptor.maturity,
            "requires_model_asset": descriptor.requires_model_asset,
            "audio_encoding": audio_format.encoding,
            "default_sample_rate_hz": audio_format.sample_rate_hz,
            "sample_rate_configurable": descriptor.sample_rate_configurable,
            "channels": audio_format.channels,
            "sample_width_bytes": audio_format.sample_width_bytes,
        },
    )


def _blockers_for_state(
    state: CapabilityState,
    dependency_status: str,
) -> tuple[CapabilityBlocker, ...]:
    if state in {
        CapabilityState.READY,
        CapabilityState.DEGRADED,
    }:
        return ()
    return (
        CapabilityBlocker(
            code=f"voice_runtime_dependency_{dependency_status or 'unknown'}",
            message=(
                "The managed local voice runtime or its pinned Vosk model "
                f"is not ready ({dependency_status or 'unknown'})."
            ),
            source_id="voice_runtime",
            repair_action_id=(
                f"open_runtime_dependencies:{VOICE_RUNTIME_COMPONENT_ID}"
            ),
            retryable=state is not CapabilityState.UNAVAILABLE,
        ),
    )


__all__ = [
    "VOICE_RUNTIME_COMPONENT_ID",
    "VOICE_RUNTIME_DEPENDENCY_CAPABILITY_ID",
    "VOSK_BATCH_CAPABILITY_ID",
    "VOSK_LIVE_CAPABILITY_ID",
    "VoiceRuntimePassiveProvider",
]
