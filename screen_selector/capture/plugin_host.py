"""Capture-owned UI registration; source/recording authority stays in ports."""
from application_plugins.workspace_host import install_workspace_host
from application_plugins.workspace_ui import gated_surface
from .plugin_ports import build_plugin_services


def install_capture_plugins(widget, *, contributions=None):
    ui = widget.controller.view.ui_manager
    services = build_plugin_services(widget)
    settings = widget.controller.settings_manager
    if settings is not None:
        from gui.settings_plugin_port import build_plugin_services as appearance_services
        services.update(appearance_services(settings))
    surfaces = [gated_surface("capture.source", ui.source_panel, layout=ui._top_row),
                gated_surface("capture.options", ui.settings_group, layout=ui._top_row,
                              get_title=ui.settings_group.title, set_title=ui.settings_group.setTitle),
                gated_surface("capture.statistics", ui.statistics_panel, layout=ui._bottom_row),
                gated_surface("capture.export", ui.export_panel, layout=ui._bottom_row)]
    return install_workspace_host(widget, workspace_kind="capture", services=services,
                                  surfaces=surfaces, panel_layout=ui._main_layout,
                                  port_access={"capture.workspace": "read_write_reviewed_timeline_selection",
                                               "settings.appearance": "read_only_appearance"},
                                  contributions=contributions)


__all__ = ["install_capture_plugins"]
