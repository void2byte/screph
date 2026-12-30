"""Real Qt extension host with lightweight owners and isolated removal probes."""
from pathlib import Path
from types import SimpleNamespace
import os
import subprocess
import sys

import numpy as np
import pytest
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QLabel, QMenu, QVBoxLayout, QWidget
from shiboken6 import isValid

from mode_plugins.api import PluginHandle, PluginSpec, ProcessingPolicy
from mode_plugins.catalog import PluginRegistry, PluginUnavailable
from mode_plugins.qt_host import (
    install_panel_extensions, panel_extension_blocker, refresh_panel_extensions,
    shutdown_panel_extensions,
)


def _use_registry(monkeypatch, specs):
    registry = PluginRegistry(specs)
    monkeypatch.setattr("mode_plugins.catalog.get_registry", lambda: registry)
    monkeypatch.setattr("mode_plugins.qt_host.get_registry", lambda: registry)
    return registry


def _panel(qtbot, mode="industrial", context="default"):
    panel = QWidget()
    qtbot.addWidget(panel)
    outer = QVBoxLayout(panel)
    workspace = QWidget(panel)
    outer.addWidget(workspace)
    layout = QVBoxLayout(workspace)
    panel.video_cv_workspace = QLabel("Shared video", workspace)
    layout.addWidget(panel.video_cv_workspace)
    pixels = np.zeros((4, 6, 3), dtype=np.uint8)
    snapshot = SimpleNamespace(
        image=pixels, canonical_source_ref="artifact:source", source_revision=7,
        rect=(1.0, 2.0, 6.0, 4.0),
    )
    panel.execution_context = SimpleNamespace(
        method_catalog_mode=mode, method_catalog_submode=context,
    )
    panel.context_ports = SimpleNamespace(
        input=SimpleNamespace(
            capture_selected_roi=lambda _panel: snapshot,
            capture_full_image=lambda _panel: snapshot,
        ),
        close_callbacks=[],
    )
    panel.mw = SimpleNamespace(_selector_file_menu=QMenu(panel))
    panel.show()
    return panel, layout, pixels


def _contribution(records, name, *, slot="cv.workspace"):
    def install(host):
        widget = QLabel(name, host.parent)
        widget.setObjectName("pluginWidget_" + name)
        action = QAction(name, host.parent)
        action.setObjectName("pluginAction_" + name)
        host.add_widget(widget, slot=slot)
        host.add_action(action)
        record = SimpleNamespace(
            host=host, widget=widget, action=action, refreshes=0, stops=0, busy=False,
        )
        records[name] = record
        def refresh():
            record.refreshes += 1
        def shutdown():
            record.stops += 1
        return PluginHandle(
            refresh=refresh, shutdown=shutdown,
            transition_blocker=lambda: "test_runtime_active" if record.busy else None,
        )
    return install


def _set_context(panel, mode, context):
    panel.execution_context = SimpleNamespace(
        method_catalog_mode=mode, method_catalog_submode=context,
    )


def test_mode_host_exposes_real_scoped_readonly_appearance(qtbot, monkeypatch):
    captured = {}
    reads = []

    def install(host):
        captured["host"] = host
        return PluginHandle()

    _use_registry(monkeypatch, (
        PluginSpec(id="test.base", mode="industrial", title="Industrial"),
        PluginSpec(id="test.appearance", mode="industrial", context="appearance", title="Appearance", install=install),
    ))
    panel, layout, _pixels = _panel(qtbot, context="appearance")
    values = {"language": "ru_RU", "ui.theme": "dark", "private.key": "not-public"}

    def get_setting(key):
        reads.append(key)
        return values[key]

    settings = SimpleNamespace(get_setting=get_setting)
    panel.mw.settings_manager = settings
    manager = install_panel_extensions(panel, layout)
    qtbot.waitUntil(lambda: "host" in captured)
    host = captured["host"]
    try:
        from gui.settings_plugin_port import AppearancePreferencesPort
        descriptor = host.describe()["services"]["settings.appearance"]
        assert descriptor == AppearancePreferencesPort(settings, lambda: None).describe()
        assert descriptor["access"] == "read_only" and not descriptor["controls_main_window"]
        assert {row["key"] for row in descriptor["keys"]} == {"language", "ui.theme"}
        port = host.service("settings.appearance")
        assert port.snapshot() == {"access": "read_only", "values": {"language": "ru_RU", "ui.theme": "dark"}}
        assert reads == ["language", "ui.theme"]
        result = port.snapshot()
        result["values"]["language"] = "zh_CN"
        assert port.snapshot()["values"]["language"] == "ru_RU"
        assert not hasattr(port, "replace") and not hasattr(port, "set_setting")
        panel.mw.settings_manager = None
        assert "settings.appearance" not in host.describe()["services"]
        with pytest.raises(ValueError, match="service_unavailable"):
            host.service("settings.appearance")
        with pytest.raises(RuntimeError, match="owner_changed"):
            port.snapshot()
        panel.mw.settings_manager = settings
        before = list(reads)
        shutdown_panel_extensions(panel)
        for call in (port.describe, port.snapshot):
            with pytest.raises(RuntimeError, match="context_inactive"):
                call()
        assert reads == before
    finally:
        shutdown_panel_extensions(panel)


@pytest.mark.parametrize("owner", ["missing", "none"])
def test_mode_host_does_not_advertise_or_issue_appearance_without_settings(qtbot, monkeypatch, owner):
    captured = {}

    def install(host):
        captured["host"] = host
        return PluginHandle()

    _use_registry(monkeypatch, (
        PluginSpec(id="test.appearance", mode="industrial", title="Appearance", install=install),
    ))
    panel, layout, _pixels = _panel(qtbot)
    if owner == "none":
        panel.mw.settings_manager = None
    install_panel_extensions(panel, layout)
    qtbot.waitUntil(lambda: "host" in captured)
    try:
        host = captured["host"]
        assert "settings.appearance" not in host.describe()["services"]
        with pytest.raises(ValueError, match="service_unavailable"):
            host.service("settings.appearance")
    finally:
        shutdown_panel_extensions(panel)


def test_plain_qt_contributions_mount_switch_and_restore_without_losing_draft(qtbot, monkeypatch):
    records = {}
    _use_registry(monkeypatch, (
        PluginSpec(id="test.base", mode="industrial", title="Industrial"),
        PluginSpec(id="test.a", mode="industrial", context="a", title="A",
                   install=_contribution(records, "a", slot="cv.header"),
                   policy=ProcessingPolicy(hidden_surfaces=frozenset({"video.workspace"}))),
        PluginSpec(id="test.b", mode="industrial", context="b", title="B",
                   install=_contribution(records, "b")),
    ))
    panel, layout, _pixels = _panel(qtbot, context="a")
    manager = install_panel_extensions(panel, layout)
    qtbot.waitUntil(lambda: "a" in records)
    first = records["a"]
    first.widget.setText("retained author draft")
    assert first.action in panel.mw._selector_file_menu.actions()
    assert first.action.isVisible() and first.action.isEnabled()
    assert first.widget.isVisible()
    assert not manager.common_surfaces["video.workspace"].isVisible()

    _set_context(panel, "industrial", "b")
    refresh_panel_extensions(panel)
    second = records["b"]
    assert not first.widget.isVisible() and not first.widget.isEnabled()
    assert not first.action.isVisible() and not first.action.isEnabled()
    assert second.widget.isVisible() and second.action.isEnabled()
    assert manager.common_surfaces["video.workspace"].isVisible()
    assert first.stops == 0

    _set_context(panel, "industrial", "a")
    refresh_panel_extensions(panel)
    assert records["a"] is first
    assert first.widget.text() == "retained author draft"
    assert first.widget.isVisible() and first.widget.isEnabled()
    assert first.action.isVisible() and first.action.isEnabled()
    assert not second.widget.isVisible()
    assert not manager.common_surfaces["video.workspace"].isVisible()
    shutdown_panel_extensions(panel)


def test_snapshot_is_detached_readonly_and_old_context_cannot_request_new_input(qtbot, monkeypatch):
    records = {}
    _use_registry(monkeypatch, (
        PluginSpec(id="test.base", mode="industrial", title="Industrial"),
        PluginSpec(id="test.a", mode="industrial", context="a", title="A", install=_contribution(records, "a")),
        PluginSpec(id="test.b", mode="industrial", context="b", title="B"),
    ))
    panel, layout, pixels = _panel(qtbot, context="a")
    manager = install_panel_extensions(panel, layout)
    qtbot.waitUntil(lambda: "a" in records)
    host = records["a"].host
    snapshot = host.image_snapshot()
    pixels[:] = 255
    assert not snapshot.image.any()
    assert not snapshot.image.flags.writeable
    assert not np.shares_memory(snapshot.image, pixels)
    assert snapshot.source_ref == "artifact:source" and snapshot.source_revision == 7
    assert snapshot.rect == (1.0, 2.0, 6.0, 4.0)
    with pytest.raises(ValueError):
        snapshot.image[0, 0] = 1

    # Guard reads the current owner even before the pending GUI refresh.
    _set_context(panel, "industrial", "b")
    with pytest.raises(RuntimeError, match="extension_context_inactive"):
        host.image_snapshot()
    with pytest.raises(RuntimeError, match="extension_context_inactive"):
        host.service("industrial.program")
    manager.shutdown()


@pytest.mark.parametrize("shutdown_fails", (False, True))
def test_general_isolates_broken_factory_and_retains_unknown_drain(qtbot, monkeypatch, shutdown_fails):
    records = {}
    stops = []
    def stop_partial():
        stops.append("partial")
        if shutdown_fails:
            raise RuntimeError("optional backend cleanup failed")
    def broken(host):
        host.own_lifecycle(PluginHandle(shutdown=stop_partial))
        widget = QLabel("partial", host.parent)
        widget.setObjectName("partialPluginWidget")
        host.add_widget(widget)
        action = QAction("partial", host.parent)
        action.setObjectName("partialPluginAction")
        host.add_action(action)
        records["partial"] = (widget, action)
        raise ModuleNotFoundError("optional backend removed")
    _use_registry(monkeypatch, (
        PluginSpec(id="test.general", mode="general", title="General", install=_contribution(records, "good")),
        PluginSpec(id="test.broken", mode="uav", title="Broken", install=broken),
    ))
    panel, layout, _pixels = _panel(qtbot, mode="general")
    manager = install_panel_extensions(panel, layout)
    qtbot.waitUntil(lambda: "test.broken" in manager.failed_installs)
    assert manager.error == ""
    assert records["good"].widget.isVisible() and records["good"].action.isEnabled()
    assert manager.notice.isVisible()
    if shutdown_fails:
        assert "test.broken" in manager.mounts
        assert "extension_shutdown_failed" in manager.transition_blocker()
        assert all(isValid(item) for item in records["partial"])
        assert not records["partial"][0].isVisible()
        assert not records["partial"][1].isEnabled()
    else:
        assert "test.broken" not in manager.mounts
        assert all(action.objectName() != "partialPluginAction" for action in panel.mw._selector_file_menu.actions())
        qtbot.waitUntil(lambda: not isValid(records["partial"][0]))
    assert stops == ["partial"]
    manager.shutdown()
    assert stops == ["partial"]


def test_failed_install_revokes_before_stop_and_retains_qt_owner_until_drain(qtbot, monkeypatch):
    records, effects, state = {}, [], {"busy": True}

    class Port:
        def __init__(self, guard):
            self.guard = guard

        def revoke(self):
            effects.append("revoke")

    monkeypatch.setattr("mode_plugins.owner_adapter.owner_service",
                        lambda panel, name, guard: Port(guard))

    def broken(host):
        records["host"] = host
        records["port"] = host.service("owned")
        def stop():
            # Cancellation itself must observe revocation of the host lease.
            with pytest.raises(RuntimeError, match="extension_context_inactive"):
                records["port"].guard()
            effects.append("stop")
        host.own_lifecycle(PluginHandle(shutdown=stop,
                            transition_blocker=lambda: "worker_pending" if state["busy"] else None))
        widget = QLabel("pending", host.parent)
        host.add_widget(widget)
        action = QAction("pending", host.parent)
        host.add_action(action)
        records["partial"] = widget, action
        raise RuntimeError("install failed after worker registration")

    _use_registry(monkeypatch, (
        PluginSpec(id="test.general", mode="general", title="General", install=_contribution(records, "good")),
        PluginSpec(id="test.broken", mode="uav", title="Broken", install=broken),
    ))
    panel, layout, _pixels = _panel(qtbot, mode="general")
    manager = install_panel_extensions(panel, layout)
    qtbot.waitUntil(lambda: "test.broken" in manager.failed_installs)
    assert effects == ["revoke", "stop"]
    assert manager.transition_blocker() == "worker_pending"
    assert all(isValid(item) for item in records["partial"])
    assert not records["partial"][0].isVisible()
    assert not records["partial"][1].isEnabled()
    assert records["good"].widget.isVisible() and records["good"].action.isEnabled()
    manager.refresh()  # Refresh must never reactivate the retained failed mount.
    assert not records["partial"][1].isVisible()
    state["busy"] = False
    qtbot.waitUntil(lambda: "test.broken" not in manager.mounts)
    qtbot.waitUntil(lambda: all(not isValid(item) for item in records["partial"]))
    assert manager.transition_blocker() is None
    manager.shutdown()
    assert effects == ["revoke", "stop"]


def test_shutdown_failure_does_not_leave_other_extensions_active(qtbot, monkeypatch):
    records = {}
    _use_registry(monkeypatch, (
        PluginSpec(id="test.general", mode="general", title="General", install=_contribution(records, "bad")),
        PluginSpec(id="test.industrial", mode="industrial", title="Industrial", install=_contribution(records, "good")),
    ))
    panel, layout, _pixels = _panel(qtbot, mode="general")
    manager = install_panel_extensions(panel, layout)
    qtbot.waitUntil(lambda: "good" in records)
    def fail_shutdown():
        records["bad"].stops += 1
        raise RuntimeError("broken shutdown")
    manager.mounts["test.general"].handle.shutdown = fail_shutdown
    manager.shutdown()
    manager.shutdown()
    assert records["bad"].stops == records["good"].stops == 1
    assert all(not record.action.isEnabled() and not record.action.isVisible() for record in records.values())


def test_external_diagnostics_preserve_original_install_type_and_do_not_retain_host(qtbot, monkeypatch):
    import gc
    import weakref
    from PySide6.QtCore import QCoreApplication, QEvent
    from application_plugins.diagnostics import runtime_diagnostics
    from mode_plugins.qt_host import PanelExtensions

    # Pytest log handlers retain exception tracebacks and their refresh locals.
    # Isolate the registry's weak ownership from those independent observers.
    monkeypatch.setattr("mode_plugins.qt_host.logger.exception", lambda *args, **kwargs: None)

    def broken(host):
        raise ValueError("private-source-and-token-must-not-escape")

    _use_registry(monkeypatch, (
        PluginSpec(id="test.general", mode="general", title="General"),
        PluginSpec(id="test.broken", mode="uav", title="Broken", install=broken),
    ))
    panel, layout, _pixels = _panel(qtbot, mode="general")
    manager = PanelExtensions(panel, layout)
    manager.refresh()
    manager.refresh()  # Cached failure must not become a synthetic RuntimeError issue.
    instance = manager.instance_id
    rows = [row for row in runtime_diagnostics() if row["instance_id"] == instance]
    assert rows == [{"plugin_id": "test.broken", "host_kind": "mode", "workspace_kind": "cv",
                     "instance_id": instance, "stage": "install", "error_type": "ValueError",
                     "error_code": "plugin_install_failed"}]
    assert "private-source" not in repr(rows)
    manager.shutdown()
    assert manager._drained
    assert not any(row["instance_id"] == instance for row in runtime_diagnostics())
    reference = weakref.ref(manager)
    manager.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    del manager
    gc.collect()
    assert reference() is None


def test_failed_cleanup_blocks_close_until_only_remaining_cleanup_succeeds(qtbot, monkeypatch):
    from mode_plugins.qt_host import PanelExtensions

    state, records, removed = {"allow_cleanup": False}, {}, []

    def broken(host):
        host.own_lifecycle(PluginHandle())
        host.add_widget(QLabel("partial", host.parent))
        for name in ("blocked", "done"):
            action = QAction(name, host.parent)
            action.setObjectName(name)
            records[name] = action
            host.add_action(action)
        raise ValueError("partial installation")

    _use_registry(monkeypatch, (
        PluginSpec(id="test.general", mode="general", title="General"),
        PluginSpec(id="test.broken", mode="uav", title="Broken", install=broken),
    ))
    panel, layout, _pixels = _panel(qtbot, mode="general")
    menu = panel.mw._selector_file_menu
    original_remove = menu.removeAction

    def remove(action):
        if action is records["blocked"] and not state["allow_cleanup"]:
            raise RuntimeError("owner cleanup pending")
        removed.append(action.objectName())
        original_remove(action)

    monkeypatch.setattr(menu, "removeAction", remove)
    manager = PanelExtensions(panel, layout)
    manager.refresh()
    mount = manager.mounts["test.broken"]
    assert removed == ["done"]
    assert "extension_cleanup_failed" in manager.transition_blocker()
    assert mount.shutdown_error == ""
    manager.shutdown()
    assert not manager._drained
    assert "extension_cleanup_failed" in manager.transition_blocker()
    assert removed == ["done"]
    state["allow_cleanup"] = True
    qtbot.waitUntil(lambda: manager._drained)
    assert removed == ["done", "blocked"]
    assert mount.cleanup_error == ""
    assert manager.transition_blocker() is None
    assert "test.broken" not in manager.mounts


def test_shutdown_diagnostics_wait_for_actual_drain(qtbot, monkeypatch):
    from application_plugins.diagnostics import runtime_diagnostics
    records = {}
    _use_registry(monkeypatch, (
        PluginSpec(id="test.base", mode="industrial", title="Industrial",
                   install=_contribution(records, "runtime")),
    ))
    panel, layout, _pixels = _panel(qtbot)
    manager = install_panel_extensions(panel, layout)
    qtbot.waitUntil(lambda: "runtime" in records)
    mount = manager.mounts["test.base"]

    def unknown_drain():
        raise LookupError("private drain details")

    mount.handle.transition_blocker = unknown_drain
    manager.shutdown()
    assert not manager._drained
    rows = [row for row in runtime_diagnostics() if row["instance_id"] == manager.instance_id]
    assert len(rows) == 1 and rows[0]["stage"] == "drain"
    assert rows[0]["error_type"] == "LookupError"
    mount.handle.transition_blocker = lambda: None
    qtbot.waitUntil(lambda: manager._drained)
    assert not any(row["instance_id"] == manager.instance_id for row in runtime_diagnostics())


def test_busy_owner_is_exposed_and_shutdown_happens_once(qtbot, monkeypatch):
    records = {}
    _use_registry(monkeypatch, (
        PluginSpec(id="test.base", mode="industrial", title="Industrial", install=_contribution(records, "runtime")),
    ))
    panel, layout, _pixels = _panel(qtbot)
    manager = install_panel_extensions(panel, layout)
    qtbot.waitUntil(lambda: "runtime" in records)
    runtime = records["runtime"]
    assert panel_extension_blocker(panel) is None
    runtime.busy = True
    assert panel_extension_blocker(panel) == "test_runtime_active"
    assert runtime.stops == 0
    runtime.busy = False
    shutdown_panel_extensions(panel)
    shutdown_panel_extensions(panel)
    for callback in panel.context_ports.close_callbacks:
        callback()
    assert manager.closed and runtime.stops == 1
    with pytest.raises(RuntimeError, match="extension_context_inactive"):
        runtime.host.image_snapshot()


def test_deleted_qt_host_revokes_retained_port_before_owner_access(qtbot, monkeypatch):
    from shiboken6 import delete
    records = {}
    _use_registry(monkeypatch, (
        PluginSpec(id="test.base", mode="industrial", title="Industrial",
                   install=_contribution(records, "runtime")),
    ))
    panel, layout, _pixels = _panel(qtbot)
    manager = install_panel_extensions(panel, layout)
    qtbot.waitUntil(lambda: "runtime" in records)
    retained = records["runtime"].host
    retained.require_active()
    delete(manager)  # Python wrapper and panel survive native host destruction.
    with pytest.raises(RuntimeError, match="extension_context_inactive"):
        retained.require_active()


def test_removed_active_contribution_revokes_old_host_requests(qtbot, monkeypatch):
    records = {}
    base = PluginSpec(id="test.base", mode="industrial", title="Industrial")
    active = PluginSpec(
        id="test.optional", mode="industrial", context="optional", title="Optional",
        install=_contribution(records, "optional"),
    )
    _use_registry(monkeypatch, (base, active))
    panel, layout, _pixels = _panel(qtbot, context="optional")
    manager = install_panel_extensions(panel, layout)
    qtbot.waitUntil(lambda: "optional" in records)
    host = records["optional"].host
    _use_registry(monkeypatch, (base,))
    with pytest.raises(PluginUnavailable):
        refresh_panel_extensions(panel)
    assert not records["optional"].action.isVisible()
    with pytest.raises((RuntimeError, PluginUnavailable)):
        host.image_snapshot()
    manager.shutdown()


def test_missing_saved_context_is_preserved_then_explicit_default_recovers(monkeypatch):
    from mode_plugins.builtin.general import plugin as general
    from mode_plugins.builtin.industrial import plugin as industrial
    from screen_selector.program_mode_transition_service import ProgramModeTransitionService
    from screen_selector.program_submode import CONTEXTS_SETTING_KEY, program_submode_from_settings
    from tests.test_program_mode_transition import _Settings, _owner

    _use_registry(monkeypatch, (general(), industrial()))
    settings = _Settings({
        "cv.app_mode": "industrial", "selector.app_mode": "industrial",
        CONTEXTS_SETTING_KEY: {"industrial": "removed.plugin", "uav": "keep.unavailable"},
    })
    owner = _owner(settings)
    before = dict(settings.values)
    coordinator = ProgramModeTransitionService(owner=owner, settings_manager=settings)
    result = coordinator.publish_current_state()
    assert not result.ok and "program_submode_invalid" in result.error
    assert settings.values == before and not settings.writes
    with pytest.raises(PluginUnavailable, match="removed.plugin"):
        program_submode_from_settings(settings, "industrial")
    recovered = coordinator.transition("industrial", submode="default")
    assert recovered.ok and recovered.effective_submode == "default"
    assert settings.values[CONTEXTS_SETTING_KEY] == {"industrial": "default", "uav": "keep.unavailable"}


@pytest.mark.parametrize("blocked,mode,context", (
    ("cnc_runtime", "industrial", "cnc_planar"),
    ("mode_plugins.welding", "industrial", "welding"),
    ("mode_plugins.builtin.industrial", "industrial", "default"),
    ("mode_plugins.builtin.uav", "uav", "default"),
    ("mode_plugins.builtin.gui_automation", "gui_automation", "default"),
    ("mode_plugins.builtin.ground_robotics", "ground_robotics", "default"),
))
def test_core_import_and_picker_survive_optional_package_removal(blocked, mode, context):
    source = r'''
import sys
blocked, mode, context = sys.argv[1:]
class MissingPackage:
    def find_spec(self, fullname, path=None, target=None):
        if fullname == blocked or fullname.startswith(blocked + "."):
            raise ModuleNotFoundError("simulated physical removal: " + fullname)
sys.meta_path.insert(0, MissingPackage())
from screen_selector.selector.ui.cv_panel import CVPanel
from mode_plugins.qt_picker import ContextPicker
from mode_plugins.catalog import PluginUnavailable, discover_plugins
from PySide6.QtWidgets import QApplication
registry = discover_plugins(external=False)
assert registry.mode("general").selectable
try:
    registry.resolve(mode, context)
except PluginUnavailable:
    pass
else:
    raise AssertionError("Removed plugin remained available")
assert not any(name == blocked or name.startswith(blocked + ".") for name in sys.modules)
app = QApplication.instance() or QApplication([])
picker = ContextPicker()
assert picker.context_index("general", "default") >= 0
assert picker.context_index(mode, context) < 0
picker.deleteLater()
app.processEvents()
print("optional-removal-ok")
'''
    result = subprocess.run(
        [sys.executable, "-c", source, blocked, mode, context],
        cwd=Path(__file__).resolve().parents[1],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "optional-removal-ok" in result.stdout
