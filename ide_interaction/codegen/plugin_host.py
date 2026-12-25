"""Code-owned mounts over the shared application plugin host."""
from PySide6.QtCore import QCoreApplication, QSignalBlocker
from PySide6.QtWidgets import QLabel

from application_plugins.qt_host import QtPluginHost
from application_plugins.workspace_ui import WorkspaceUi, WorkspaceSurface, action_binding, gated_surface


def _tab_slot(tabs, changed=None):
    def mount(widget, title):
        tabs.addTab(widget, title)
        if changed is not None:
            changed()
        def undo():
            index = tabs.indexOf(widget)
            if index >= 0:
                tabs.removeTab(index)
                if changed is not None:
                    changed()
            widget.hide()
            widget.deleteLater()
        return undo
    return mount


def _tab_surface(tabs, widget, changed=None):
    state = {}
    def apply(allowed):
        index = tabs.indexOf(widget)
        if index < 0:
            return
        changed_state = False
        with QSignalBlocker(tabs):
            if not allowed and not state:
                changed_state = True
                state.update(visible=tabs.isTabVisible(index), current=tabs.currentWidget())
                tabs.set_plugin_tab_allowed(index, False)
                state["fallback"] = tabs.currentWidget()
            elif allowed and state:
                changed_state = True
                tabs.set_plugin_tab_allowed(index, True)
                if tabs.isTabVisible(index) and tabs.currentWidget() is state["fallback"] and state["current"] is widget:
                    tabs.setCurrentWidget(widget)
                state.clear()
        if changed is not None and changed_state:
            changed()
    return apply


def install_code_plugins(window, *, contributions=None):
    widget = window.codegen_widget
    menu = widget.workspace_extensions_menu
    refresh_tools = window.runtime_console_dock.refresh_pages
    def action_slot(action):
        menu.addAction(action)
        return lambda: menu.removeAction(action)
    surfaces = {"code.files": _tab_surface(widget.project_tabs, widget.file_explorer),
                "code.objects": _tab_surface(widget.project_tabs, widget.objects_panel)}
    published = []
    for identity, tabs, page in (("code.files", widget.project_tabs, widget.file_explorer),
                                 ("code.objects", widget.project_tabs, widget.objects_panel)):
        published.append(_publish_tab(identity, tabs, page, surfaces[identity]))
    for name in ("runtime", "terminal", "plan", "changes", "tasks", "requests", "materials"):
        index = getattr(widget, "_tools_" + name + "_index", None)
        if index is not None:
            identity = "code." + name
            page = widget.workspace_tools_tabs.widget(index)
            surfaces[identity] = _tab_surface(widget.workspace_tools_tabs, page, refresh_tools)
            published.append(_publish_tab(identity, widget.workspace_tools_tabs, page, surfaces[identity]))
    action = widget.workspace_panel_actions.get(widget.agent_panel.objectName())
    if not hasattr(widget, "_agent_plugin_surface"):
        widget._agent_plugin_surface = gated_surface("code.agent", widget.agent_panel,
                                                     splitter=widget._main_splitter, title=QCoreApplication.translate("CodePluginHost", "Агент"))
    surfaces["code.agent"] = widget._agent_plugin_surface.allow
    published.append(widget._agent_plugin_surface)
    ui = WorkspaceUi("code", surfaces=published,
                     actions=[action_binding("code.toggle_agent", action, agent_invocable=True)] if action is not None else [])
    from .plugin_ports import build_plugin_services
    return QtPluginHost(window, host_kind="code", workspace_kind="code", workspace_ui=ui,
                        settings_manager=widget.settings_manager,
                        workspace_ports={"code.workspace": widget.code_workspace_owner.draft_port},
                        widget_slots={"code.sidebar": _tab_slot(widget.project_tabs),
                                      "code.panel": _tab_slot(widget.workspace_tools_tabs, refresh_tools)},
                        action_slots={"code.menu": action_slot},
                        services=build_plugin_services(widget),
                        surface_controls={key: lambda allowed, key=key: ui.set_allowed(key, allowed) for key in surfaces},
                        contributions=contributions,
                        port_access={"ui.workspace": "read_write_presentation", "code.workspace": "read_write_draft",
                                     "code.documents": "read_write_reviewed_documents",
                                     "settings.appearance": "read_only_appearance",
                                     "plugin.preferences": "read_write_plugin_private"})


def _publish_tab(identity, tabs, page, apply):
    return WorkspaceSurface(identity, identity,
                            lambda: tabs.indexOf(page) >= 0 and tabs.isTabVisible(tabs.indexOf(page)), apply,
                            lambda: tabs.tabText(tabs.indexOf(page)),
                            lambda title: tabs.setTabText(tabs.indexOf(page), title))


def add_code_task_badge(widget):
    """One Agent, with an explicit task type; no runtime/backend is changed."""
    label = QLabel(widget.agent_panel)
    label.setObjectName("codegenAgentTaskKind")
    label.setText(QCoreApplication.translate("CodePluginHost", "Код"))
    label.setAccessibleName(QCoreApplication.translate("CodePluginHost", "Работа с кодом"))
    label.setToolTip(QCoreApplication.translate("CodePluginHost", "Агент · Работа с кодом"))
    widget.agent_panel.layout().insertWidget(1, label)
    widget.code_task_badge = label


__all__ = ["install_code_plugins"]
