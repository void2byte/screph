"""Finite UI authority, independent overlays, stale revisions and native drain."""
import pytest
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QGroupBox, QVBoxLayout, QWidget

from application_plugins.api import PluginContribution, PluginHandle
from application_plugins.qt_host import QtPluginHost
from application_plugins.workspace_host import close_workspace_plugins, install_workspace_host
from application_plugins.workspace_ui import WorkspaceUi, action_binding, gated_surface


def test_overlays_preserve_owner_edits_combine_and_revoke(qtbot):
    root = QWidget()
    qtbot.addWidget(root)
    layout = QVBoxLayout(root)
    child = QGroupBox("Owner", root)
    layout.addWidget(child)
    surface = gated_surface("work.section", child, layout=layout,
                            get_title=child.title, set_title=child.setTitle)
    ui = WorkspaceUi("test", surfaces=[surface])
    ports = {}
    hosts = {}
    def install(host):
        ports[host.describe()["plugin_id"]] = host.service("ui.workspace")
        hosts[host.describe()["plugin_id"]] = host
        return PluginHandle()
    host = QtPluginHost(root, host_kind="workspace", workspace_ui=ui,
                        widget_slots={}, action_slots={}, services={},
                        contributions=[PluginContribution(name, name, install) for name in ("one", "two")])
    one, two = ports.values()
    first = one.catalog()
    one.set_surface("work.section", expected_revision=first["revision"], visible=False, title="Plugin")
    assert child.title() == "Plugin" and not surface.visible()
    with pytest.raises(RuntimeError, match="revision_stale"):
        two.set_surface("work.section", expected_revision=first["revision"], visible=True)
    two.set_surface("work.section", expected_revision=two.catalog()["revision"], visible=False)
    one.reset_surface("work.section", expected_revision=one.catalog()["revision"])
    assert not surface.visible() and child.title() == "Owner"
    # Fresh service wrappers preserve the mount's single presentation lease.
    fresh_two = hosts["two"].service("ui.workspace")
    fresh_two.reset_surface("work.section", expected_revision=fresh_two.catalog()["revision"])
    assert surface.visible()
    two.set_surface("work.section", expected_revision=two.catalog()["revision"], visible=False)
    child.hide()  # Owner eligibility/user visibility changes behind the gate.
    child.setTitle("Renamed by owner")
    two.reset_surface("work.section", expected_revision=two.catalog()["revision"])
    assert not surface.visible() and child.title() == "Renamed by owner"
    child.show()
    child.setEnabled(False)
    current = one.catalog()
    assert current["surfaces"][0]["enabled"] is False
    host.shutdown()
    with pytest.raises(RuntimeError, match="inactive"):
        one.catalog()
    assert child.title() == "Renamed by owner" and not child.isHidden()


def test_action_revision_enabled_and_explicit_slots(qtbot):
    root = QWidget()
    qtbot.addWidget(root)
    layout = QVBoxLayout(root)
    action = QAction("Owner action", root)
    calls, saved = [], {}
    action.triggered.connect(lambda: calls.append(True))
    def install(host):
        saved["description"] = host.describe()
        saved["port"] = host.service("ui.workspace")
        child = QWidget()
        child.setObjectName("conformancePanel")
        host.add_widget(child, slot="workspace.panel")
        host.add_action(QAction("Extension", root), slot="workspace.toolbar")
        return PluginHandle()
    host = install_workspace_host(root, workspace_kind="test", services={}, panel_layout=layout,
                                   actions=[action_binding("work.action", action)],
                                   contributions=[PluginContribution("example", "Example", install)])
    assert not host.errors
    assert saved["description"]["workspace_kind"] == "test"
    assert "workspace.menu" not in saved["description"]["action_slots"]
    port = saved["port"]
    before = port.catalog()
    action.setEnabled(False)
    with pytest.raises(RuntimeError, match="revision_stale"):
        port.invoke_action("work.action", expected_revision=before["revision"])
    with pytest.raises(RuntimeError, match="disabled"):
        port.invoke_action("work.action", expected_revision=port.catalog()["revision"])
    action.setEnabled(True)
    port.invoke_action("work.action", expected_revision=port.catalog()["revision"])
    assert calls == [True]
    host.shutdown()
    assert host._drained


def test_protected_root_rejected_before_factory(qtbot):
    root = QWidget()
    qtbot.addWidget(root)
    called = []
    with pytest.raises(ValueError, match="protected_root"):
        QtPluginHost(root, root_kind="settings.main", host_kind="workspace", widget_slots={},
                     action_slots={}, services={}, contributions=[PluginContribution(
                         "example", "Example", lambda host: called.append(host))])
    assert called == []


def test_fresh_service_ports_all_revoked_before_stop(qtbot):
    root = QWidget()
    qtbot.addWidget(root)
    events, saved = [], []
    class Port:
        def revoke(self):
            events.append("revoke")
    def install(host):
        saved.extend([host.service("owned"), host.service("owned")])
        return PluginHandle(shutdown=lambda: events.append("stop"))
    host = QtPluginHost(root, host_kind="workspace", widget_slots={}, action_slots={},
                        services={"owned": lambda guard: Port()},
                        contributions=[PluginContribution("example", "Example", install)])
    assert saved[0] is not saved[1]
    host.shutdown()
    assert events == ["revoke", "revoke", "stop"]


def test_close_waits_for_native_plugin_ack(qtbot):
    state = {"busy": True}
    class Window(QWidget):
        def closeEvent(self, event):
            if not close_workspace_plugins(self, event):
                return
            event.accept()
    root = Window()
    qtbot.addWidget(root)
    root.show()
    root.workspace_plugin_host = QtPluginHost(root, host_kind="workspace", widget_slots={},
        action_slots={}, services={}, contributions=[PluginContribution("example", "Example",
        lambda host: PluginHandle(transition_blocker=lambda: "busy" if state["busy"] else None))])
    assert root.close() is False
    assert root.isVisible()
    state["busy"] = False
    qtbot.waitUntil(lambda: not root.isVisible())
    assert root.workspace_plugin_host._drained


def test_language_refresh_does_not_outlive_owner(qapp):
    from shiboken6 import isValid
    root = QWidget()
    host = QtPluginHost(root, host_kind="workspace", widget_slots={}, action_slots={}, services={}, contributions=[])
    calls = []
    host.refresh = lambda: calls.append(True)
    host.eventFilter(root, QEvent(QEvent.Type.LanguageChange))
    root.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert not isValid(host)
    qapp.processEvents()
    assert calls == []
