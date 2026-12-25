"""Internal owner adapters for bundled legacy workspaces, outside the public API.

New extensions use ExtensionHost; private CVPanel/MainWindow methods are not API.
This is the single bridge to existing owner implementations during composition.
"""
from PySide6.QtWidgets import QWidget, QVBoxLayout
from .api import PluginHandle


def install_workspace(host, installer, refresher, attr_name, surface_id):
    panel = host._manager.panel
    previous_bindings = dict(vars(panel))
    surface = QWidget(host.parent)
    layout = QVBoxLayout(surface)
    layout.setContentsMargins(0, 0, 0, 0)
    host.add_widget(surface)
    host._mount.surfaces[surface_id] = surface
    owned_bindings = {}
    stopped = False
    workspace = None

    def release_bindings():
        for name, value in owned_bindings.items():
            if getattr(panel, name, None) is value:
                if name in previous_bindings:
                    setattr(panel, name, previous_bindings[name])
                else:
                    delattr(panel, name)

    def blocker():
        # The binding may have been replaced by another owner. Drain belongs
        # to this exact installed workspace, never to its replacement.
        custom = getattr(workspace, "program_mode_transition_blocker", None)
        if callable(custom):
            reason = custom()
            if reason:
                return reason
        jobs = getattr(workspace, "_jobs", None)
        if bool(getattr(jobs, "is_running", False)):
            return surface_id + ":operation_active"
        if stopped:
            release_bindings()
        return None

    def shutdown():
        nonlocal stopped
        if stopped:
            return
        close = getattr(workspace, "shutdown", None)
        if callable(close):
            close()
        else:
            # Existing Industrial/UAV widgets own Qt job controllers without
            # exposing a QWidget.shutdown method. Their owner must receive Stop.
            close_jobs = getattr(getattr(workspace, "_jobs", None), "shutdown", None)
            if callable(close_jobs):
                close_jobs()
        stopped = True
        blocker()  # Release bindings only after Stop has actually drained.

    handle = PluginHandle(refresh=lambda: refresher(panel), transition_blocker=blocker, shutdown=shutdown)
    # Retain cleanup before calling a legacy installer: a later contribution
    # factory failure must still release this already-created owner adapter.
    host.own_lifecycle(handle)
    try:
        installer(panel, layout)
    finally:
        current = getattr(panel, attr_name, None)
        if attr_name not in previous_bindings or current is not previous_bindings[attr_name]:
            workspace = current
        # Only the widget binding and newly installed callable ports belong to
        # this adapter. Authored results/settings added by owners remain intact.
        owned_bindings.update({
            name: value for name, value in vars(panel).items()
            if (name == attr_name and previous_bindings.get(name) is not value)
            or (name not in previous_bindings and callable(value))
        })

    return handle


def register_common_surfaces(manager):
    # Neutral surface IDs published by the existing CV owner. A wrapper preserves
    # its own visible/hidden state while another context restricts the surface.
    for surface_id, attribute in (("video.workspace", "video_cv_workspace"),
                                  ("general_image.workspace", "general_image_cv_workspace")):
        widget = getattr(manager.panel, attribute, None)
        if not isinstance(widget, QWidget):
            continue
        layout = manager.workspace_layout
        index = layout.indexOf(widget)
        if index < 0:
            continue
        layout.removeWidget(widget)
        wrapper = QWidget(manager.panel)
        inner = QVBoxLayout(wrapper)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.addWidget(widget)
        layout.insertWidget(index, wrapper)
        manager.common_surfaces[surface_id] = wrapper


def owner_service(panel, name, *, guard):
    if name == "settings.appearance":
        from gui.settings_plugin_port import AppearancePreferencesPort
        settings = getattr(getattr(panel, "mw", None), "settings_manager", None)
        if settings is None:
            raise ValueError("extension_service_unavailable:" + name)

        def require_settings_owner():
            guard()
            if getattr(getattr(panel, "mw", None), "settings_manager", None) is not settings:
                raise RuntimeError("extension_settings_owner_changed")

        return AppearancePreferencesPort(settings, require_settings_owner)
    if name == "selector.authoring":
        from .authoring import SelectorAuthoringService
        return SelectorAuthoringService(panel, guard=guard)
    if name == "cv.authoring":
        from .cv_authoring import CVAuthoringService
        return CVAuthoringService(panel, guard=guard)
    if name == "cv.results":
        from screen_selector.cv.panel.plugin_results import CVResultsService
        return CVResultsService(panel, guard=guard)
    if name == "project.target":
        from .project_target import ProjectTargetService
        return ProjectTargetService(panel, guard=guard)
    if name == "industrial.program":
        from screen_selector.selector.application.industrial_program_service import IndustrialProgramService
        handler = getattr(getattr(panel, "mw", None), "action_handler", None)
        if handler is None:
            raise ValueError("runtime_package_owner_unavailable")
        return IndustrialProgramService(handler, guard=guard)
    raise ValueError("extension_service_unavailable:" + str(name))
