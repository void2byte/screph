"""ground_robotics optional composition; domain imports stay behind this entrypoint."""
from mode_plugins.api import PluginHandle, PluginSpec
from PySide6.QtCore import QT_TRANSLATE_NOOP
from ._profiles import REGION_CAPABILITIES, workflow_profile


def agent_provider():
    from screen_selector.cv.ground_robotics.agent_provider import GroundRoboticsCvAgentProvider
    return GroundRoboticsCvAgentProvider()


def install(host):
    from screen_selector.cv.ground_robotics.workflow_status import ground_robotics_dev_workspace_enabled
    if not ground_robotics_dev_workspace_enabled():
        return PluginHandle()
    from mode_plugins.owner_adapter import install_workspace
    from screen_selector.cv.panel.ground_robotics_workspace import (
        install_ground_robotics_cv_workspace, refresh_ground_robotics_cv_workspace,
    )
    workspace = install_workspace(
        host, install_ground_robotics_cv_workspace, refresh_ground_robotics_cv_workspace,
        "ground_robotics_cv_workspace", "ground_robotics.workspace",
    )
    from mode_plugins.platform_ui import with_platform_controls
    return with_platform_controls(host, workspace, "ground_robotics")


def plugin():
    from ._platforms import ROS2, NAV2
    from screen_selector.cv.ground_robotics.workflow_status import ground_robotics_workflow_status
    profile = workflow_profile(ground_robotics_workflow_status())
    return PluginSpec(
        id="screph.ground_robotics", mode="ground_robotics", experimental=True,
        title=QT_TRANSLATE_NOOP("ProgramModePresentation", "Наземная робототехника (отложено)"),
        translation_context="ProgramModePresentation",
        selectable=False,
        unavailable_reason='Ground robotics selector mode is deferred and will be implemented later.',
        surface_id="ground_robotics.workspace",
        cv_profile=profile,
        selector_profile={**profile,
            "capabilities": frozenset(),
            "allowed_feature_kinds": (),
            "note": 'Ground robotics is deferred and will be implemented later.',
        },
        agent_provider=agent_provider, install=install,
        platforms=(ROS2, NAV2), default_platform="ros2",
    )
