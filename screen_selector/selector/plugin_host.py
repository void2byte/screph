"""Selector explicitly grants its work surfaces, never the settings window."""
from application_plugins.workspace_host import install_workspace_host
from application_plugins.workspace_ui import gated_surface, action_binding
from .plugin_ports import build_plugin_services


def install_selector_plugins(window, *, contributions=None):
    services = build_plugin_services(window)
    from gui.settings_plugin_port import build_plugin_services as appearance_services
    services.update(appearance_services(window.settings_manager))
    surfaces = []
    actions = []
    # The right panel also holds the chat, which is no part of the inspector.
    inspector = window.info_panel_scroll
    for key, dock, content, mount in (
            ("tools", window.tools_dock, window.tools_dock.widget(), {"dock": window.tools_dock}),
            ("inspector", window.info_dock, inspector, {"layout": inspector.parentWidget().layout()}),
            ("image_work", window.capture_dock, window.capture_dock.widget(), {"dock": window.capture_dock})):
        surfaces.append(gated_surface("selector." + key, content, **mount,
                                      get_title=dock.windowTitle, set_title=dock.setWindowTitle))
        actions.append(action_binding("selector.toggle_" + key, dock.toggleViewAction(), agent_invocable=True))
    return install_workspace_host(window, workspace_kind="selector", services=services,
                                  settings_manager=window.settings_manager,
                                  surfaces=surfaces, actions=actions, main_window=True,
                                  port_access={"selector.commands": "read_write_reviewed_markup",
                                               "selector.authoring": "read_write_reviewed_markup",
                                               "cv.authoring": "read_write_pipeline",
                                               "project.target": "read_write_target",
                                               "settings.appearance": "read_only_appearance"},
                                  contributions=contributions)


__all__ = ["install_selector_plugins"]
