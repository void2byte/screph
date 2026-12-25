"""General authoring contribution."""
from mode_plugins.api import PluginHandle, PluginSpec
from PySide6.QtCore import QT_TRANSLATE_NOOP
from ._profiles import FEATURE_KINDS, FULL_CAPABILITIES


def agent_provider():
    from screen_selector.cv.general_agent_provider import GeneralImageCvAgentProvider
    return GeneralImageCvAgentProvider()


def install(host):
    from mode_plugins.platform_ui import with_platform_controls
    return with_platform_controls(host, PluginHandle(), "general")


def plugin():
    from ._platforms import CV, ROS2
    return PluginSpec(
        id="screph.general", mode="general",
        title=QT_TRANSLATE_NOOP("ProgramModePresentation", "Общий"),
        translation_context="ProgramModePresentation",
        cv_profile={"surface": "general_cv_workspace"},
        selector_profile={
            "capabilities": FULL_CAPABILITIES, "allowed_feature_kinds": FEATURE_KINDS,
            "note": "General selector authoring with selection-area feature ownership.",
            "surface": "general_selector_workspace",
        },
        agent_provider=agent_provider, install=install,
        platforms=(CV, ROS2), default_platform="screph_cv",
    )
