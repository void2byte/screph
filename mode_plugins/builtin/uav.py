"""uav optional composition; domain imports stay behind this entrypoint."""
from mode_plugins.api import PluginHandle, PluginSpec
from PySide6.QtCore import QT_TRANSLATE_NOOP
from ._profiles import REGION_CAPABILITIES, workflow_profile


def agent_provider():
    from screen_selector.cv.uav.agent_provider import UavCvAgentProvider
    return UavCvAgentProvider()


def install(host):
    from mode_plugins.owner_adapter import install_workspace
    from screen_selector.cv.panel.uav_workspace import (
        install_uav_cv_workspace, refresh_uav_cv_workspace,
    )
    workspace = install_workspace(
        host, install_uav_cv_workspace, refresh_uav_cv_workspace,
        "uav_cv_workspace", "uav.workspace",
    )
    from mode_plugins.platform_ui import with_platform_controls
    return with_platform_controls(host, workspace, "uav")


def temporal_providers(registry):
    from screen_selector.cv.uav.temporal_provider import register_uav_temporal_providers
    register_uav_temporal_providers(registry)


def plugin():
    from ._platforms import ROS2, CV
    from screen_selector.cv.uav.workflow_status import uav_workflow_status
    profile = workflow_profile(uav_workflow_status())
    return PluginSpec(
        id="screph.uav", mode="uav", experimental=True,
        title=QT_TRANSLATE_NOOP("ProgramModePresentation", "Автономные беспилотники"),
        translation_context="ProgramModePresentation",
        selectable=True,
        unavailable_reason='',
        surface_id="uav.workspace",
        cv_profile=profile,
        selector_profile={**profile,
            "capabilities": REGION_CAPABILITIES,
            "allowed_feature_kinds": ("region",),
            "note": 'UAV mode applies and edits canonical region features for AOI, tile, and change-region candidates.',
        },
        agent_provider=agent_provider, install=install,
        temporal_providers=temporal_providers,
        platforms=(ROS2, CV), default_platform="ros2",
    )
