"""Owner slots retain cleanup and revoke services before worker drain."""
import pytest
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QVBoxLayout, QWidget

from application_plugins.api import PluginContribution, PluginHandle
from application_plugins.qt_host import QtPluginHost


def test_shutdown_revokes_port_then_waits_for_drain_before_unmount(qtbot):
    parent = QWidget()
    qtbot.addWidget(parent)
    layout = QVBoxLayout(parent)
    seen, effects, state = {}, [], {"busy": True}
    def slot(widget, title):
        layout.addWidget(widget)
        return lambda: (effects.append("unmount"), layout.removeWidget(widget), widget.deleteLater())
    def install(host):
        seen["host"] = host
        seen["port"] = host.service("owned")
        host.add_widget(QWidget(), slot="panel")
        return PluginHandle(shutdown=lambda: effects.append("cancel"),
                            transition_blocker=lambda: "busy" if state["busy"] else None)
    host = QtPluginHost(parent, host_kind="code", widget_slots={"panel": slot}, action_slots={},
                        services={"owned": lambda guard: guard},
                        contributions=[PluginContribution("example", "Example", install)])
    assert not host.errors
    seen["port"]()
    host.shutdown(lambda: effects.append("closed"))
    assert effects == ["cancel"]
    with pytest.raises(RuntimeError, match="inactive"):
        seen["port"]()
    state["busy"] = False
    qtbot.waitUntil(lambda: effects == ["cancel", "unmount", "closed"])


def test_failed_install_uses_early_owned_handle_and_keeps_other_plugin(qtbot):
    parent = QWidget()
    qtbot.addWidget(parent)
    effects, saved, visibility = [], {}, []
    def slot(widget, title):
        widget.setParent(parent)
        return lambda: effects.append("unmount")
    def broken(host):
        host.own_lifecycle(PluginHandle(shutdown=lambda: effects.append("stop")))
        host.add_widget(QWidget(), slot="panel")
        raise ValueError("broken")
    def working(host):
        saved["port"] = host.service("owned")
        return PluginHandle()
    spec = PluginContribution("working", "Good", working, hidden_surfaces=frozenset({"tools"}))
    host = QtPluginHost(parent, host_kind="code", widget_slots={"panel": slot}, action_slots={},
                        services={"owned": lambda guard: guard}, surface_controls={"tools": visibility.append},
                        contributions=[PluginContribution("broken", "Broken", broken), spec, spec])
    assert effects == ["stop", "unmount"]
    assert "broken" in host.errors and "working" in host.errors
    saved["port"]()  # A duplicate descriptor must not revoke the first mount.
    assert visibility == [False]
    host.shutdown()
    assert visibility == [False, True]


def test_failed_install_drains_and_restores_overlay_without_closing_healthy_host(qtbot):
    from PySide6.QtWidgets import QGroupBox
    from shiboken6 import isValid
    from application_plugins.workspace_ui import WorkspaceUi, gated_surface

    parent = QWidget()
    qtbot.addWidget(parent)
    layout = QVBoxLayout(parent)
    owner_panel = QGroupBox("Owner", parent)
    layout.addWidget(owner_panel)
    surface = gated_surface("work.panel", owner_panel, layout=layout,
                            get_title=owner_panel.title, set_title=owner_panel.setTitle)
    ui = WorkspaceUi("code", surfaces=[surface])
    state, saved, effects = {"busy": True}, {}, []

    def slot(widget, title):
        layout.addWidget(widget)
        def remove():
            effects.append("unmount")
            layout.removeWidget(widget)
            widget.deleteLater()
        return remove

    def broken(host):
        saved["failed_port"] = host.service("ui.workspace")
        host.own_lifecycle(PluginHandle(shutdown=lambda: effects.append("stop"),
                            transition_blocker=lambda: "busy" if state["busy"] else None))
        saved["child"] = QWidget()
        host.add_widget(saved["child"], slot="panel")
        port = saved["failed_port"]
        port.set_surface("work.panel", expected_revision=port.catalog()["revision"],
                         visible=False, title="Temporary")
        raise ValueError("partial installation")

    def healthy(host):
        saved["healthy_port"] = host.service("ui.workspace")
        return PluginHandle()

    host = QtPluginHost(parent, host_kind="code", workspace_ui=ui,
        widget_slots={"panel": slot}, action_slots={}, services={},
        contributions=[PluginContribution("broken", "Broken", broken),
                       PluginContribution("healthy", "Healthy", healthy)])
    assert effects == ["stop"] and "broken" in host.mounts
    assert isValid(saved["child"]) and saved["child"].isHidden()
    assert not saved["child"].isEnabled() and not surface.visible()
    with pytest.raises(RuntimeError, match="inactive"):
        saved["failed_port"].catalog()
    state["busy"] = False
    qtbot.waitUntil(lambda: not isValid(saved["child"]))
    assert effects == ["stop", "unmount"]
    assert "broken" not in host.mounts and "broken" in host.errors
    assert owner_panel.title() == "Owner" and surface.visible()
    assert not host.closed and not host._drained and not host._timer.isActive()
    assert saved["healthy_port"].catalog()["surfaces"][0]["visible"]
    host.shutdown()
    assert host._drained
