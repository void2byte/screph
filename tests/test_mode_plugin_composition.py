"""Optional composition must preserve core profiles and isolate missing owners."""
from types import SimpleNamespace

import pytest

from mode_plugins.api import PluginSpec
from mode_plugins.catalog import PluginRegistry, PluginUnavailable, discover_plugins
from screen_selector.cv.app_mode_profile import cv_app_mode_profile
from screen_selector.selector.application.selector_mode import (
    SelectorCapability, selector_mode_profile,
)


def _registry(monkeypatch, specs):
    registry = PluginRegistry(specs)
    monkeypatch.setattr("mode_plugins.catalog.get_registry", lambda: registry)
    return registry


def test_builtin_profiles_preserve_owner_capabilities(monkeypatch):
    from mode_plugins.builtin.general import plugin as general
    from mode_plugins.builtin.industrial import plugin as industrial
    _registry(monkeypatch, (general(), industrial()))
    assert cv_app_mode_profile("general").workflow_ready
    assert selector_mode_profile("general").allows(SelectorCapability.FEATURE_AUTHOR)
    profile = selector_mode_profile("industrial")
    assert profile.allows_applied_feature_kind("region")
    assert not profile.allows(SelectorCapability.FEATURE_AUTHOR)
    assert not cv_app_mode_profile("industrial").workflow_ready


def test_missing_mode_is_explicitly_unavailable_without_another_domain(monkeypatch):
    _registry(monkeypatch, ())
    cv = cv_app_mode_profile("industrial")
    selector = selector_mode_profile("industrial")
    assert cv.mode.value == selector.mode.value == "industrial"
    assert not cv.workflow_ready and "mode_plugin_unavailable" in cv.blocked_reason
    assert not selector.workflow_ready and not selector.capabilities


def test_context_failure_uses_core_denial_profile(monkeypatch):
    from screen_selector.selector.application import mode_feature_profiles
    monkeypatch.setattr(mode_feature_profiles, "selector_mode_for_owner", lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("missing owner")))
    _registry(monkeypatch, ())
    profile = mode_feature_profiles.feature_profile_for_owner(None)
    assert not profile.capabilities
    assert profile.blocked_reason == "selector_mode_context_unavailable"


def test_discovery_keeps_present_core_when_optional_module_is_missing():
    registry = discover_plugins(
        modules=("mode_plugins.builtin.general", "mode_plugins.builtin.not_installed"),
        external=False,
    )
    assert registry.mode("general").selectable
    assert "mode_plugins.builtin.not_installed" in registry.errors


def test_broken_agent_provider_does_not_remove_other_provider(monkeypatch):
    from screen_selector.cv import agent_provider_registry as owner
    provider = SimpleNamespace(cv_mode="general")
    def unavailable():
        raise ModuleNotFoundError("removed owner")
    _registry(monkeypatch, (
        PluginSpec(id="test.general", mode="general", title="General", agent_provider=lambda: provider),
        PluginSpec(id="test.gui", mode="gui_automation", title="GUI", agent_provider=unavailable),
    ))
    owner.reset_cv_mode_agent_provider_registry_for_tests()
    try:
        registry = owner.get_cv_mode_agent_provider_registry()
        assert registry.require("general") is provider
        with pytest.raises(owner.CVModeAgentProviderRegistryError, match="removed owner"):
            registry.require("gui_automation")
    finally:
        owner.reset_cv_mode_agent_provider_registry_for_tests()


def test_general_temporal_union_uses_available_contributions(monkeypatch):
    from screen_selector.cv.providers import composition
    calls = []
    _registry(monkeypatch, (
        PluginSpec(id="test.general", mode="general", title="General"),
        PluginSpec(id="test.uav", mode="uav", title="UAV", temporal_providers=lambda registry: calls.append(registry)),
    ))
    marker = object()
    monkeypatch.setattr(composition, "build_default_temporal_provider_registry", lambda **_k: marker)
    assert composition.build_temporal_provider_registry("general") is marker
    assert calls == [marker]
    with pytest.raises(PluginUnavailable):
        composition.build_temporal_provider_registry("industrial")


def test_removed_optional_temporal_owner_keeps_general_available(monkeypatch):
    from screen_selector.cv.providers import composition
    def unavailable(registry):
        raise ModuleNotFoundError("removed temporal owner")
    _registry(monkeypatch, (
        PluginSpec(id="test.general", mode="general", title="General"),
        PluginSpec(id="test.uav", mode="uav", title="UAV", temporal_providers=unavailable),
    ))
    marker = object()
    monkeypatch.setattr(composition, "build_default_temporal_provider_registry", lambda **_k: marker)
    assert composition.build_temporal_provider_registry("general") is marker
    with pytest.raises(ModuleNotFoundError, match="removed temporal owner"):
        composition.build_temporal_provider_registry("uav")


def test_workspace_adapter_checks_jobs_and_stops_owner_without_resetting_data(qtbot):
    from PySide6.QtWidgets import QWidget
    from mode_plugins.owner_adapter import install_workspace

    panel = QWidget()
    qtbot.addWidget(panel)
    calls = []
    mount = SimpleNamespace(surfaces={})
    host = SimpleNamespace(
        parent=panel, _manager=SimpleNamespace(panel=panel), _mount=mount,
        add_widget=lambda widget: None,
        own_lifecycle=lambda handle: setattr(mount, "handle", handle),
    )
    def install(owner, layout):
        workspace = QWidget()
        jobs = SimpleNamespace(is_running=True)
        def stop():
            calls.append("stop")
            jobs.is_running = False  # Bindings are released only after a real drain.
        jobs.shutdown = stop
        workspace._jobs = jobs
        workspace.program_mode_transition_blocker = lambda: None
        owner.test_workspace = workspace
        owner.test_action = lambda: None
        owner.retained_result = {"run_id": "original"}
        layout.addWidget(workspace)
    handle = install_workspace(host, install, lambda _owner: None, "test_workspace", "test.workspace")
    assert handle.transition_blocker() == "test.workspace:operation_active"
    handle.shutdown()
    handle.shutdown()
    assert calls == ["stop"]
    assert not hasattr(panel, "test_workspace") and not hasattr(panel, "test_action")
    assert panel.retained_result == {"run_id": "original"}


def test_workspace_partial_install_retains_cleanup_handle(qtbot):
    from PySide6.QtWidgets import QWidget
    from mode_plugins.owner_adapter import install_workspace

    panel = QWidget()
    qtbot.addWidget(panel)
    stopped = []
    mount = SimpleNamespace(surfaces={})
    host = SimpleNamespace(
        parent=panel, _manager=SimpleNamespace(panel=panel), _mount=mount,
        add_widget=lambda widget: None,
        own_lifecycle=lambda handle: setattr(mount, "handle", handle),
    )
    def install(owner, layout):
        workspace = QWidget()
        workspace._jobs = SimpleNamespace(shutdown=lambda: stopped.append(True))
        owner.partial_workspace = workspace
        layout.addWidget(workspace)
        raise RuntimeError("factory failed")
    with pytest.raises(RuntimeError, match="factory failed"):
        install_workspace(host, install, lambda _owner: None, "partial_workspace", "test.workspace")
    mount.handle.shutdown()
    assert stopped == [True]
    assert not hasattr(panel, "partial_workspace")
