"""GUI Automation composition owns its workspace and provider imports."""
from mode_plugins.api import PluginSpec
from PySide6.QtCore import QT_TRANSLATE_NOOP
from ._profiles import FEATURE_KINDS, FULL_CAPABILITIES


def agent_provider():
    from screen_selector.cv.gui_automation_agent_provider import GuiAutomationCvAgentProvider
    return GuiAutomationCvAgentProvider()


def install(host):
    from mode_plugins.owner_adapter import install_workspace
    from screen_selector.cv.panel.gui_automation_workspace import (
        install_gui_automation_cv_workspace, refresh_gui_automation_cv_workspace,
    )
    workspace = install_workspace(
        host, install_gui_automation_cv_workspace, refresh_gui_automation_cv_workspace,
        "gui_automation_cv_workspace", "gui_automation.workspace",
    )
    from mode_plugins.platform_ui import with_platform_controls
    return with_platform_controls(host, workspace, "gui_automation")


def plugin():
    from ._platforms import AUTOMATION, PYAUTOGUI
    return PluginSpec(
        id="screph.gui_automation", mode="gui_automation",
        title=QT_TRANSLATE_NOOP("ProgramModePresentation", "Автоматизация GUI"),
        translation_context="ProgramModePresentation",
        surface_id="gui_automation.workspace",
        cv_profile={"surface": "gui_automation_cv_workspace"},
        selector_profile={
            "capabilities": FULL_CAPABILITIES, "allowed_feature_kinds": FEATURE_KINDS,
            "note": "GUI automation enables selection-area feature auto ownership.",
            "surface": "gui_automation_workspace",
        },
        agent_provider=agent_provider, install=install,
        platforms=(AUTOMATION, PYAUTOGUI), default_platform="screph_automate",
    )
