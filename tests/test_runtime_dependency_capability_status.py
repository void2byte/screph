"""An explicit platform denial must survive the passive capability projection."""
from types import SimpleNamespace

from capability_registry.contracts import CapabilityState, utc_now_iso
from capability_registry.providers.runtime_dependencies import RuntimeDependenciesPassiveProvider
from capability_registry.registry import CapabilityRegistry
from runtime.dependencies.manifest import DependencyComponent, RuntimeDependencyManifest
from runtime.dependencies.state_store import RuntimeDependencyComponentState


def test_saved_platform_denial_publishes_a_blocker_without_an_active_probe():
    component = DependencyComponent(
        id="test.runtime", title="Test runtime", group="test", feature_gate="test",
        estimated_local_size_mb=0,
    )
    saved = RuntimeDependencyComponentState(
        id=component.id, title=component.title, group=component.group,
        feature_gate=component.feature_gate, selected_source="local",
        effective_source="local", status="unavailable", local_status="unavailable",
        global_status="unavailable", enabled=True, platform="linux",
    )
    snapshot = SimpleNamespace(components=(saved,), last_probe_at=utc_now_iso())
    registry = CapabilityRegistry()
    registry.register(RuntimeDependenciesPassiveProvider(
        state_store=SimpleNamespace(load=lambda: snapshot),
        manifest=RuntimeDependencyManifest(components=(component,)),
    ))

    published, = registry.refresh_passive(max_workers=1)

    assert published.state is CapabilityState.UNAVAILABLE
    assert not published.incomplete and not published.stale
    blocker, = published.blockers
    assert blocker.code == "runtime_dependency_unavailable"
    assert not blocker.retryable
    assert blocker.repair_action_id == "open_runtime_dependencies:test.runtime"
    assert published.evidence[0].facts["status"] == "unavailable"
