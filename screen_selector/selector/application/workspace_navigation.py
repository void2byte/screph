"""Named workspace entry points shared by shell navigation and the tray."""

from PySide6.QtCore import QCoreApplication

from .mode_feature_profiles import selector_capability_allowed_for_owner
from .selector_mode import SelectorCapability
from screen_selector.program_mode_runtime import program_mode_projection_error


def workspace_section_availability(window):
    result = {key: (True, "") for key in ("projects", "learning", "agent", "code", "automation")}
    if getattr(window, "learning_workspace", None) is None:
        result["learning"] = (False, QCoreApplication.translate("WorkspaceNavigation", "Раздел обучения недоступен"))
    if not selector_capability_allowed_for_owner(
        window, SelectorCapability.WINDOWS_UI_AUTOMATION, context="WorkspaceNavigation.automation",
    ):
        result["automation"] = (False, QCoreApplication.translate("WorkspaceNavigation", "Автоматизация ввода недоступна в текущем режиме программы"))
    if program_mode_projection_error(window):
        reason = QCoreApplication.translate("WorkspaceNavigation", "Не удалось применить режим программы. Откройте общие настройки.")
        for key in ("learning", "agent", "code", "automation"):
            result[key] = (False, reason)
    return result


def open_workspace_section(window, section: str) -> None:
    available, reason = workspace_section_availability(window).get(section, (False, "unknown_workspace_section"))
    if not available:
        raise RuntimeError(reason)
    if section == "projects":
        window.action_handler.open_project_manager()
    elif section == "learning":
        window.learning_workspace.activate(open_canvas_sample=False)
    elif section == "agent":
        window._open_agent_workspace_safe()
    elif section == "code":
        window.action_handler.open_code_tool()
    elif section == "automation":
        window.action_handler.open_automation_manager()
