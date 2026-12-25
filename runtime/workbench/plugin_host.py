"""Run and inspect UI registration, independent of its session controller."""
from application_plugins.workspace_host import install_workspace_host
from application_plugins.workspace_ui import gated_surface, action_binding
from .plugin_ports import build_plugin_services


def install_runtime_plugins(window, *, contributions=None):
    surfaces = [gated_surface("runtime." + key, window.workspace_splitter.widget(index),
                              splitter=window.workspace_splitter)
                for index, key in enumerate(("targets", "viewport", "inspector"))]
    actions = [action_binding("runtime." + key, getattr(window, key + "_button"))
               for key in ("attach", "detach", "start", "stop", "refresh")]
    return install_workspace_host(window, workspace_kind="runtime", services=build_plugin_services(window.controller),
                                  settings_manager=window.settings_manager,
                                  surfaces=surfaces, actions=actions, main_window=True,
                                  port_access={"runtime.workspace": "read_write_guarded_runtime"},
                                  contributions=contributions)


__all__ = ["install_runtime_plugins"]
