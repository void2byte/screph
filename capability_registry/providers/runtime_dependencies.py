"""Passive capability projection of the saved runtime dependency state."""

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


class RuntimeDependenciesPassiveProvider:
    provider_id = "runtime_dependencies"
    supported_probe_classes = frozenset({ProbeClass.PASSIVE})

    def __init__(self, *, state_store=None, manifest=None) -> None:
        if manifest is None:
            from runtime.dependencies.manifest import (
                default_runtime_dependency_manifest,
            )

            manifest = default_runtime_dependency_manifest()
        if state_store is None:
            from runtime.dependencies.state_store import RuntimeDependencyStateStore

            state_store = RuntimeDependencyStateStore()
        self._manifest = manifest
        self._state_store = state_store
        self._definitions = tuple(
            CapabilityDefinition(
                capability_id=_capability_id(component.id),
                title=component.title,
                description=component.description,
                category=f"runtime.{component.group}",
                owner_id=self.provider_id,
                maturity="active",
                repair_action_ids=(
                    f"open_runtime_dependencies:{component.id}",
                ),
            )
            for component in self._manifest.components
        )

    def definitions(self):
        return self._definitions

    def probe(self, request: ProbeRequest):
        if request.is_cancelled():
            return ()
        snapshot = self._state_store.load()
        state_by_id = {component.id: component for component in snapshot.components}
        checked_at = snapshot.last_probe_at or utc_now_iso()
        output = []
        for definition, component in zip(
            self._definitions,
            self._manifest.components,
            strict=True,
        ):
            saved = state_by_id.get(component.id)
            if saved is None:
                output.append(
                    CapabilitySnapshot.unknown(
                        definition.capability_id,
                        self.provider_id,
                        warning="runtime_dependency_snapshot_missing",
                    )
                )
                continue
            state = map_runtime_dependency_status(
                saved.status,
                enabled=saved.enabled,
            )
            blockers = ()
            if state in {
                CapabilityState.NEEDS_SETUP,
                CapabilityState.BLOCKED,
                CapabilityState.ERROR,
                CapabilityState.UNAVAILABLE,
            }:
                blockers = (
                    CapabilityBlocker(
                        code=f"runtime_dependency_{saved.status}",
                        message=(
                            f"{saved.title or component.title}: "
                            f"{saved.status}"
                        ),
                        source_id=self.provider_id,
                        repair_action_id=(
                            f"open_runtime_dependencies:{component.id}"
                        ),
                        retryable=state is not CapabilityState.UNAVAILABLE,
                    ),
                )
            output.append(
                CapabilitySnapshot(
                    capability_id=definition.capability_id,
                    provider_id=self.provider_id,
                    state=state,
                    checked_at=checked_at,
                    blockers=blockers,
                    evidence=(
                        CapabilityEvidence(
                            probe_id="runtime_dependency_saved_state",
                            facts={
                                "component_id": component.id,
                                "status": saved.status,
                                "enabled": saved.enabled,
                                "selected_source": saved.selected_source,
                                "effective_source": saved.effective_source,
                                "version": saved.version,
                                "installed_by_screph": saved.installed_by_screph,
                            },
                        ),
                    ),
                    stale=not bool(snapshot.last_probe_at),
                    incomplete=False,
                )
            )
        return tuple(output)


def _capability_id(component_id: str) -> str:
    return f"runtime.dependency.{str(component_id or '').strip().lower()}"


def map_runtime_dependency_status(
    status: str,
    *,
    enabled: bool,
) -> CapabilityState:
    if not enabled:
        return CapabilityState.UNAVAILABLE
    normalized = str(status or "unknown").strip().lower()
    if normalized == "valid":
        return CapabilityState.READY
    if normalized in {"missing", "active_missing", "not_downloaded"}:
        return CapabilityState.NEEDS_SETUP
    if normalized == "broken":
        return CapabilityState.ERROR
    if normalized in {"skipped", "disabled", "unavailable"}:
        return CapabilityState.UNAVAILABLE
    if normalized in {
        "active_downloaded",
        "active_external",
        "downloaded_not_selected",
    }:
        return CapabilityState.DEGRADED
    return CapabilityState.UNKNOWN


__all__ = [
    "RuntimeDependenciesPassiveProvider",
    "map_runtime_dependency_status",
]
