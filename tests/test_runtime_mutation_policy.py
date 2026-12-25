"""Cached mutation selection must still match policy, without native discovery."""
import copy
from dataclasses import replace

import pytest

from runtime.dependencies.manifest import DependencyComponent, DependencyPackage, RuntimeDependencyManifest
from runtime.dependencies.service import RuntimeDependencyPolicyError, RuntimeDependencyService
from runtime.dependencies.state_store import RuntimeDependencySnapshot, RuntimeDependencyStateStore


class Settings:
    def __init__(self):
        self.values = {}

    def get_setting(self, key, default=None, expected_type=None):
        return copy.deepcopy(self.values.get(key, default))


@pytest.fixture
def saved_policy(tmp_path, monkeypatch):
    monkeypatch.setattr("screph_process.platform_support.current_platform", lambda: "windows")
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "runtime"))
    component = DependencyComponent("fixture.runtime", "Fixture", "test", "test", 1,
        local_path_parts=("deps", "venvs", "fixture", "Scripts", "python.exe"),
        packages=(DependencyPackage("demo", "Demo", "demo", ("demo",), 1),))
    settings = Settings()
    service = RuntimeDependencyService(settings_manager=settings,
        manifest=RuntimeDependencyManifest((component,)),
        state_store=RuntimeDependencyStateStore(tmp_path / "state.json"))
    snapshot = service.load_snapshot()
    # Readiness/path are observations, not an alternative policy authority.
    observed = replace(snapshot.components[0], status="valid", local_status="broken",
        global_status="valid", version="observed-version", path="observed-external-python",
        last_error="previous observation", installed_by_screph=True)
    service.state_store.save(replace(snapshot, components=(observed,)))

    def forbidden(*args, **kwargs):
        pytest.fail("policy admission must not probe, inspect caches, refresh or save")

    for name in ("probe_python_environment", "probe_executable", "probe_executable_command",
                 "detect_global_python_candidates", "detect_global_executable_candidates",
                 "inspect_external_pack_download_cache"):
        monkeypatch.setattr("runtime.dependencies.service." + name, forbidden)
    for name in ("refresh_status", "_probe_component", "_snapshot_from_manifest",
                 "_external_payload_state_for_component"):
        monkeypatch.setattr(service, name, forbidden)
    monkeypatch.setattr(service.state_store, "save", forbidden)
    return service, settings, observed


def test_saved_current_policy_accepts_different_readiness_without_changes(saved_policy):
    service, settings, observed = saved_policy
    disk_before = service.state_store.path.read_bytes()
    snapshot = service.load_snapshot()
    assert snapshot.components[0] == observed
    assert service.require_current_policy(snapshot) is None
    assert snapshot.components[0].status == "valid"
    assert snapshot.components[0].path == "observed-external-python"
    assert service.state_store.path.read_bytes() == disk_before and settings.values == {}


@pytest.mark.parametrize("field,value", [
    ("enabled", False),
    ("selected_source", "global"),
    ("custom_path", "custom-python"),
    ("external_payload_path", "other-pack.zip"),
    ("package_overrides", {"demo": {"enabled": False}}),
    ("local_path", "deps/venvs/other/Scripts/python.exe"),
])
def test_real_loaded_saved_selection_is_rejected_after_policy_change(saved_policy, field, value):
    service, settings, observed = saved_policy
    settings.values["runtime_dependencies.components"] = {observed.id: {field: value}}
    # Existing load_snapshot intentionally returns cached observations, rather
    # than silently refreshing or rebasing the old user's admitted selection.
    cached = service.load_snapshot()
    assert cached.components[0] == observed
    with pytest.raises(RuntimeDependencyPolicyError) as caught:
        service.require_current_policy(cached)
    assert caught.value.code == "runtime_dependency_policy_stale"
    assert cached.components[0] == observed


def test_current_runtime_layout_change_rejects_saved_local_path(saved_policy, tmp_path, monkeypatch):
    service, _, _ = saved_policy
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "changed-runtime"))
    with pytest.raises(RuntimeDependencyPolicyError):
        service.require_current_policy(service.load_snapshot())


def test_available_sources_change_rejects_same_ids_and_policy(saved_policy):
    service, _, _ = saved_policy
    component = replace(service.manifest.components[0], allowed_sources=("local", "global"))
    service.manifest = RuntimeDependencyManifest((component,))
    with pytest.raises(RuntimeDependencyPolicyError):
        service.require_current_policy(service.load_snapshot())


def test_captured_other_platform_is_not_current_policy(saved_policy):
    service, _, _ = saved_policy
    cached = service.load_snapshot()
    other = replace(cached, components=(replace(cached.components[0], platform="linux"),))
    with pytest.raises(RuntimeDependencyPolicyError):
        service.require_current_policy(other)


def test_nested_enabled_integer_is_not_the_boolean_owner_choice(saved_policy):
    service, _, _ = saved_policy
    cached = service.load_snapshot()
    tampered = replace(cached.components[0], package_overrides={"demo": {"enabled": 1}})
    assert tampered.package_overrides == cached.components[0].package_overrides
    with pytest.raises(RuntimeDependencyPolicyError):
        service.require_current_policy(replace(cached, components=(tampered,)))


@pytest.mark.parametrize("components", [(), ("duplicate", "duplicate")])
def test_incomplete_or_duplicate_component_projection_is_stale(saved_policy, components):
    service, _, observed = saved_policy
    cached = RuntimeDependencySnapshot(components=tuple(observed for _ in components))
    with pytest.raises(RuntimeDependencyPolicyError):
        service.require_current_policy(cached)
