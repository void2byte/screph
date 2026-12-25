"""Agent workspace presentation, without permissions over account settings."""
from application_plugins.workspace_host import install_workspace_host
from application_plugins.workspace_ui import gated_surface, action_binding
from .plugin_ports import build_plugin_services


def install_agent_plugins(window, *, contributions=None):
    views = window.views
    services = build_plugin_services(window)
    surfaces = getattr(window, "_workspace_plugin_surfaces", None)
    if surfaces is None:
        surfaces = [gated_surface("agent.history", views.history_panel, splitter=views.history_splitter),
                    gated_surface("agent.transcript", views.transcript_view,
                                  layout=views.transcript_view.parentWidget().layout()),
                    gated_surface("agent.composer", views.composer_frame,
                                  layout=views.composer_frame.parentWidget().layout())]
        window._workspace_plugin_surfaces = surfaces
    actions = [action_binding("agent.clear_draft", views.clear_input_action, agent_invocable=True,
                              revision=lambda: window._plugin_workspace_owner.port(lambda: None).snapshot()),
               action_binding("agent.skills", views.skills_action, agent_invocable=True)]
    return install_workspace_host(window, workspace_kind="agent", services=services,
                                  settings_manager=window.runtime.settings_manager,
                                  workspace_ports={"agent.workspace": window._plugin_workspace_owner.port},
                                  surfaces=surfaces, actions=actions, panel_layout=window.layout(),
                                  port_access={"agent.workspace": "read_write_draft",
                                               "settings.appearance": "read_only_appearance"},
                                  menu=views.composer_menu, contributions=contributions)


__all__ = ["install_agent_plugins"]
