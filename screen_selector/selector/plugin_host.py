"""Selector explicitly grants its work surfaces, never the settings window."""
from application_plugins.workspace_host import install_workspace_host
from application_plugins.workspace_ui import action_binding
from .plugin_ports import build_plugin_services


def install_selector_plugins(window, *, surfaces, contributions=None):
    services = build_plugin_services(window)
    from gui.settings_plugin_port import build_plugin_services as appearance_services
    services.update(appearance_services(window.settings_manager))
    actions = []
    for key, dock in (("tools", window.tools_dock), ("inspector", window.info_dock),
                      ("image_work", window.capture_dock)):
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
