"""Explicit owner composition helpers. This module imports no work domains."""
from __future__ import annotations

from PySide6.QtCore import QCoreApplication, QEvent, QTimer, Qt
from PySide6.QtWidgets import QDockWidget, QMenu, QToolBar

from .qt_host import QtPluginHost
from .workspace_ui import WorkspaceUi


class _WorkspaceMenu(QMenu):
    def __init__(self, parent):
        super().__init__(parent)
        self.setTitle(QCoreApplication.translate("ApplicationPlugins", "Расширения"))

    def changeEvent(self, event):
        if event.type() == QEvent.Type.LanguageChange:
            self.setTitle(QCoreApplication.translate("ApplicationPlugins", "Расширения"))
        super().changeEvent(event)


def layout_slot(layout):
    def add(widget, title):
        layout.addWidget(widget)
        def remove():
            layout.removeWidget(widget)
            widget.hide()
            widget.deleteLater()
        return remove
    return add


def action_slot(container):
    def add(action):
        container.addAction(action)
        def remove():
            container.removeAction(action)
            action.deleteLater()
        return remove
    return add


def install_workspace_host(root, *, workspace_kind, services, surfaces=(), actions=(),
                           panel_layout=None, menu=None, toolbar=None, main_window=False,
                           contributions=None, port_access=None, panel_slot=None,
                           settings_manager=None, workspace_ports=None):
    """Called by an owner after its actual UI and authority have been composed."""
    widgets, action_slots = {}, {}
    if panel_slot is not None:
        widgets["workspace.panel"] = panel_slot
    elif main_window:
        def dock_panel_slot(widget, title):
            dock = QDockWidget(title, root)
            dock.setObjectName("workspacePlugin_" + widget.objectName())
            dock.setWidget(widget)
            root.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, dock)
            def remove():
                root.removeDockWidget(dock)
                dock.hide()
                dock.deleteLater()
            return remove
        widgets["workspace.panel"] = dock_panel_slot
    elif panel_layout is not None:
        widgets["workspace.panel"] = layout_slot(panel_layout)
    # These are owner-created real actions/toolbar slots, never hidden Qt lookup.
    owned_toolbar = []
    def get_toolbar():
        if toolbar is not None:
            return toolbar
        if not owned_toolbar:
            bar = QToolBar(root)
            bar.setObjectName("workspacePluginToolbar_" + workspace_kind)
            bar.setMovable(False)
            if main_window:
                root.addToolBar(bar)
            elif panel_layout is not None:
                panel_layout.addWidget(bar)
            owned_toolbar.append(bar)
        return owned_toolbar[0]
    if main_window or panel_layout is not None or toolbar is not None:
        def toolbar_widget(widget, title):
            bar = get_toolbar()
            action = bar.addWidget(widget)
            def remove():
                bar.removeAction(action)
                action.deleteLater()
                widget.deleteLater()
                if not bar.actions() and bar in owned_toolbar:
                    bar.hide()
            bar.show()
            return remove
        widgets["workspace.toolbar"] = toolbar_widget
        def toolbar_action(action):
            bar = get_toolbar()
            bar.show()
            undo = action_slot(bar)(action)
            def remove():
                undo()
                if not bar.actions() and bar in owned_toolbar:
                    bar.hide()
            return remove
        action_slots["workspace.toolbar"] = toolbar_action
    owned_menu = []
    if main_window or menu is not None:
        def menu_action(action):
            target = menu
            if target is None:
                if not owned_menu:
                    target = _WorkspaceMenu(root)
                    target.setObjectName("workspacePluginMenu_" + workspace_kind)
                    root.menuBar().addMenu(target)
                    owned_menu.append(target)
                target = owned_menu[0]
            return action_slot(target)(action)
        action_slots["workspace.menu"] = menu_action
    ui = WorkspaceUi(workspace_kind, surfaces=surfaces, actions=actions)
    host = QtPluginHost(root, host_kind="workspace", workspace_kind=workspace_kind,
                        widget_slots=widgets, action_slots=action_slots, services=services,
                        workspace_ui=ui, contributions=contributions,
                        settings_manager=settings_manager, workspace_ports=workspace_ports,
                        surface_controls={surface.id: lambda allowed, key=surface.id: ui.set_allowed(key, allowed)
                                          for surface in surfaces},
                        port_access={**dict(port_access or {}), "ui.workspace": "read_write_presentation",
                                     "plugin.preferences": "read_write_plugin_private"})
    root.workspace_plugin_host = host
    def cleanup_containers():
        for bar in owned_toolbar:
            if main_window:
                root.removeToolBar(bar)
            elif panel_layout is not None:
                panel_layout.removeWidget(bar)
            bar.hide()
            bar.deleteLater()
        for target in owned_menu:
            root.menuBar().removeAction(target.menuAction())
            target.deleteLater()
    host._callbacks.append(cleanup_containers)
    return host


def close_workspace_plugins(owner, event, *, hosts=None):
    """After close admission, retain the real owner until all handles drain."""
    hosts = [host for host in (hosts if hosts is not None else
             [getattr(owner, "workspace_plugin_host", None)]) if host is not None]
    if all(host._drained for host in hosts):
        return True
    waiting = {id(host) for host in hosts if not host._drained}
    state = {"armed": False}
    def complete(host):
        waiting.discard(id(host))
        if not waiting and state["armed"]:
            QTimer.singleShot(0, owner, owner.close)
    for host in hosts:
        host.shutdown(lambda host=host: complete(host))
    if not waiting:
        return True
    state["armed"] = True
    event.ignore()
    return False


__all__ = ["install_workspace_host", "close_workspace_plugins", "layout_slot", "action_slot"]
