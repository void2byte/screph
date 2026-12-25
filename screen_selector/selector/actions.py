from ui_common import notifications

import logging
from pathlib import Path
from typing import Optional, TYPE_CHECKING

import os
from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QMessageBox

from project_core.paths import ProjectPathService
from screen_selector.selector.persistence.save_strategies import (
    SaveStrategy,
    InputEmulationSaveStrategy,
    PyAutoGuiSaveStrategy,
)
from screen_selector.selector.application.save_profile_service import (
    get_code_tool_display_name,
    format_save_profile_view,
    is_default_save_profile,
    load_user_save_profile,
    normalize_save_profile,
    save_profile_to_dict,
    save_user_save_profile,
    saving_prepares_environment,
)
from utils.app_paths import get_runtime_file

if TYPE_CHECKING:
    from .main_window import MainWindow

logger = logging.getLogger(__name__)


def _default_managed_projects_dir() -> str:
    return os.fspath(ProjectPathService(get_runtime_file()).managed_projects_root)


def _create_code_interaction_manager(settings_manager):
    from ide_interaction.code_interaction import CodeInteractionManager

    return CodeInteractionManager(settings_manager=settings_manager)


class MainWindowActionHandler:
    def __init__(
        self, main_window_ref: "MainWindow", default_save_dir: Optional[str] = None
    ):
        self.main_window_ref = main_window_ref
        self.default_save_dir = os.fspath(
            Path(default_save_dir).expanduser().resolve(strict=False)
            if default_save_dir
            else Path(_default_managed_projects_dir())
        )
        self.code_tool_autostart_enabled = False
        self.last_exported_script_path: Optional[str] = None
        self._code_interaction_manager = _create_code_interaction_manager(
            getattr(main_window_ref, "settings_manager", None)
        )
        self._save_profile = load_user_save_profile(
            self._settings_manager(),
            context="MainWindowActionHandler.__init__",
            report_missing_backend=True,
        )
        self._sync_save_profile_runtime_state()

    def _show_detailed_dialog(
        self,
        title: str,
        text: str,
        details: str = "",
        icon: QMessageBox.Icon = QMessageBox.Icon.Warning,
    ) -> None:
        box = QMessageBox(self.main_window_ref)
        box.setIcon(icon)
        box.setWindowTitle(title)
        box.setText(text)
        if details:
            box.setDetailedText(details)
        box.exec()

    def _validate_elements(self) -> bool:
        """Checks whether there is project data, including an image without markup."""
        from screen_selector.selector.application.project_save_flow_service import has_project_content

        if not has_project_content(self):
            notifications.information(
                self.main_window_ref,
                QCoreApplication.translate('MainWindowActionHandler', "Нечего сохранять"),
                QCoreApplication.translate('MainWindowActionHandler', "Нет изображения, разметки, схем обработки или последовательности для сохранения."),
            )
            return False
        return True

    def _save_with_strategy(
        self, strategy: SaveStrategy, default_project_name: str = ""
    ) -> bool:
        from screen_selector.selector.application import project_save_flow_service

        return project_save_flow_service.save_with_strategy(
            self,
            strategy,
            default_project_name=default_project_name,
            default_project_dir=self.default_save_dir,
        )

    def _sync_save_profile_runtime_state(self) -> None:
        self.code_tool_autostart_enabled = bool(
            getattr(self._save_profile, "open_code_tool_after_save", False)
        )
        code_tool_mode = str(getattr(self._save_profile, "code_tool_mode", "") or "").strip()
        if code_tool_mode and code_tool_mode != "none":
            try:
                self._code_interaction_manager.set_mode(code_tool_mode)
            except Exception:
                logger.exception(
                    "Failed to prepare the code editor backend for mode: %s",
                    code_tool_mode,
                )

    def _settings_manager(self):
        return getattr(self.main_window_ref, "settings_manager", None)

    def _current_program_mode(self) -> str:
        service = getattr(self.main_window_ref, "program_mode_transition_service", None)
        publish = getattr(service, "publish_current_state", None)
        if not callable(publish):
            raise RuntimeError("program_mode_consumer_coordinator_missing")
        current = publish()
        runtime = dict(getattr(current, "program_runtime", {}) or {})
        mode = str(runtime.get("program_mode") or "")
        if not mode or not runtime.get("aligned") or runtime.get("errors"):
            raise RuntimeError("program_mode_consumer_context_unaligned")
        return mode

    def get_configured_save_profile(self):
        """Return the stored preferences before ProgramMode applicability."""
        return normalize_save_profile(self._save_profile)

    def get_save_profile(self):
        """Return common settings plus explicit targets for every ProgramMode."""
        return normalize_save_profile(self._save_profile)

    def set_save_profile(
        self,
        profile,
        *,
        update_ui: bool = True,
        persist_user_settings: bool = True,
    ) -> None:
        self._save_profile = normalize_save_profile(profile)
        self._sync_save_profile_runtime_state()
        canvas_controller = getattr(self.main_window_ref, "canvas_controller", None)
        data_manager = getattr(canvas_controller, "data_manager", None)
        if data_manager is not None:
            data_manager.set_current_save_profile_payload(
                save_profile_to_dict(self._save_profile)
            )
        if persist_user_settings:
            saved = save_user_save_profile(
                self._settings_manager(),
                self._save_profile,
                context="MainWindowActionHandler.set_save_profile",
            )
            if not saved:
                logger.error(
                    "Failed to store the save profile in user settings"
                )
        if update_ui:
            self.refresh_save_profile_ui()

    def reset_save_profile(self) -> None:
        self.set_save_profile(
            load_user_save_profile(
                self._settings_manager(),
                context="MainWindowActionHandler.reset_save_profile",
                report_missing_backend=True,
            ),
            persist_user_settings=False,
        )

    def refresh_save_profile_from_project(self) -> None:
        canvas_controller = getattr(self.main_window_ref, "canvas_controller", None)
        data_manager = getattr(canvas_controller, "data_manager", None)
        payload = data_manager.get_current_save_profile_payload() if data_manager else {}
        if payload:
            self.set_save_profile(payload, persist_user_settings=False)
        else:
            self.reset_save_profile()

    def refresh_save_profile_ui(self) -> None:
        tools_panel = getattr(self.main_window_ref, "tools_panel", None)
        if not tools_panel or not hasattr(tools_panel, "set_save_profile_view"):
            return
        profile = self.get_save_profile()
        prepares_environment = False
        try:
            program_mode = self._current_program_mode()
            from mode_plugins.project_target import capture_target_for_save
            profile = capture_target_for_save(self, profile, program_mode, capture=False)
            line1, line2, action_line = format_save_profile_view(
                profile, program_mode=program_mode,
            )
            prepares_environment = saving_prepares_environment(profile, program_mode)
        except (RuntimeError, ValueError) as exc:
            logger.error("Project consumer context unavailable: %s", exc)
            line1 = QCoreApplication.translate("ToolsPanel", "Режим проекта недоступен")
            line2 = QCoreApplication.translate("ToolsPanel", "Проверьте состояние режима в общих настройках")
            action_line = QCoreApplication.translate("ToolsPanel", "Изменить...")
        tools_panel.set_save_profile_view(
            line1=line1,
            line2=line2,
            action_line=action_line,
            is_default=is_default_save_profile(profile),
            prepares_environment=prepares_environment,
        )
        if hasattr(tools_panel, "set_code_tool_view"):
            code_tool_mode = str(profile.code_tool_mode or "").strip().lower()
            tools_panel.set_code_tool_view(
                editor_name=get_code_tool_display_name(code_tool_mode),
                enabled=bool(code_tool_mode and code_tool_mode != "none"),
            )

    def set_code_tool_autostart_enabled(self, enabled: bool):
        profile = self.get_configured_save_profile()
        self.set_save_profile(
            {
                **save_profile_to_dict(profile),
                "open_code_tool_after_save": bool(enabled),
            }
        )
        logger.info("Code tool post-save behavior updated: %s", enabled)

    def set_code_tool_mode(self, mode: str):
        normalized_mode = str(mode or "").strip().lower() or "pearai"
        profile = self.get_configured_save_profile()
        self.set_save_profile(
            {
                **save_profile_to_dict(profile),
                "code_tool_mode": normalized_mode,
            }
        )
        logger.info("Code editor updated in save profile: %s", normalized_mode)

    def open_code_tool(self):
        from screen_selector.selector.application import project_save_flow_service
        return project_save_flow_service.save_with_current_profile(
            self, default_project_dir=self.default_save_dir, explicit_handoff=True,
        )

    def save_only(self):
        from screen_selector.selector.application import project_save_flow_service
        return project_save_flow_service.save_with_current_profile(
            self, default_project_dir=self.default_save_dir, suppress_handoff=True,
        )

    def open_recording_codegen(self):
        from screen_selector.selector.application import recording_codegen_service

        recording_codegen_service.choose_recording_for_codegen(self)

    def open_save_settings(self):
        from screen_selector.selector.application import project_save_flow_service
        from screen_selector.selector.ui.dialogs.save_settings_dialog import (
            SaveSettingsDialog,
        )

        try:
            program_mode = self._current_program_mode()
        except (RuntimeError, ValueError) as exc:
            notifications.warning(
                self.main_window_ref,
                QCoreApplication.translate("ToolsPanel", "Режим проекта недоступен"),
                QCoreApplication.translate(
                    "ToolsPanel", "Проверьте состояние режима в общих настройках: {}"
                ).format(exc),
            )
            return

        current_name = (
            getattr(self.main_window_ref.canvas_controller, "current_project_name", "")
            or "project"
        )
        from mode_plugins.project_target import capture_target_for_save, project_target_description
        try:
            managed_target = project_target_description(self, program_mode)
            configured = capture_target_for_save(self, self.get_configured_save_profile(), program_mode, capture=False)
        except (RuntimeError, ValueError) as exc:
            notifications.warning(
                self.main_window_ref,
                QCoreApplication.translate("ToolsPanel", "Целевая платформа недоступна"),
                QCoreApplication.translate("ToolsPanel", "Выберите доступную платформу в панели активного режима. {}" ).format(exc),
            )
            return
        dialog = SaveSettingsDialog(
            configured,
            project_name=current_name,
            project_owner=self.main_window_ref,
            program_mode=program_mode,
            managed_target_title=managed_target["title"] if managed_target else "",
            parent=self.main_window_ref,
        )
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        self.set_save_profile(dialog.result_profile())
        if dialog.should_save_after_apply():
            self.save_elements()
        else:
            project_save_flow_service.rebuild_existing_result_project(
                self,
                dialog.result_profile(),
            )

    def save_elements(self):
        """Saves the current project elements to a JSON file."""
        from screen_selector.selector.application import project_file_service

        return project_file_service.save_elements(self, self.default_save_dir)

    def quick_save(self):
        """Quick save to the current project file without a dialog."""
        from screen_selector.selector.application import project_file_service

        return project_file_service.quick_save(self, self.default_save_dir)

    # save_as removed — it is equivalent to save_elements, use save_elements directly

    def save_full_project(self):
        """Saves the project with the Screph Automate profile for the automation_runtime library."""
        strategy = InputEmulationSaveStrategy()
        self._save_with_strategy(strategy)

    def _copy_guide(
        self,
        project_dir: str,
        guide_path: str,
        output_name: str | None = None,
    ) -> None:
        """Copies the guide file into the project folder for save strategies."""
        from screen_selector.selector.application import project_script_service

        project_script_service.copy_guide(project_dir, guide_path, output_name)

    def save_pyautogui_project(self):
        """Saves the project using PyAutoGUI for emulation."""
        strategy = PyAutoGuiSaveStrategy()
        self._save_with_strategy(strategy, default_project_name="my_pyautogui_project")

    def _generate_pyautogui_main_py(
        self,
        project_dir: str,
        project_name: str,
        language_code: str,
    ):
        """Generates main.py for the project using PyAutoGUI."""
        from screen_selector.selector.application import project_script_service

        exported_path = project_script_service.generate_pyautogui_main_py(
            self,
            project_dir,
            project_name,
            language_code,
        )
        if not exported_path:
            raise RuntimeError(QCoreApplication.translate(
                "SelectorMessages",
                "Не удалось создать main.py для проекта PyAutoGUI",
            ))
        self.last_exported_script_path = exported_path

    def _generate_project_main_py(
        self,
        project_dir: str,
        project_name: str,
        language_code: str,
    ):
        """Generates a basic main.py for the project."""
        from screen_selector.selector.application import project_script_service

        exported_path = project_script_service.generate_project_main_py(
            self,
            project_dir,
            project_name,
            language_code,
        )
        if not exported_path:
            raise RuntimeError(QCoreApplication.translate(
                "SelectorMessages",
                "Не удалось создать main.py для Screph Automate",
            ))
        self.last_exported_script_path = exported_path

    def export_to_script(self):
        """Exports the project elements to a Python automation script."""
        from screen_selector.selector.application import project_script_service

        project_script_service.export_to_script(self, self.default_save_dir)

    def load_elements(self):
        """Opens a project from a JSON file and loads its data into the editor."""
        from screen_selector.selector.project_io import service as project_io_service

        project_io_service.open_project_manager(
            self,
            default_project_dir=self.default_save_dir,
        )

    def open_project_manager(self):
        from screen_selector.selector.project_io import service as project_io_service

        project_io_service.open_project_manager(
            self,
            default_project_dir=self.default_save_dir,
        )

    @staticmethod
    def _recent_projects():
        from screen_selector.selector.project_io.history_store import ProjectHistoryStore

        return [(row["name"], row["path"]) for row in ProjectHistoryStore().entries()[:10]]

    def refresh_recent_projects_menu(self):
        """Fill "Recent projects" of the File menu when that submenu opens."""
        from screen_selector.selector.ui.tools.panel_components.project_open import populate_recent

        recent, error = (), ""
        try:
            recent = self._recent_projects()
        except Exception as exc:
            logger.exception("Failed to update the recent projects menu")
            error = str(exc)
        window = self.main_window_ref
        populate_recent(window._selector_recent_projects_menu, window.tools_panel, recent, error)

    def refresh_project_open_menu(self):
        from screen_selector.selector.project_io.service import project_library
        from screen_selector.selector.ui.tools.panel_components.project_open import populate
        try:
            recent = self._recent_projects()
            workspaces = [(entry.name, entry.path)
                          for entry in project_library(self).workspace_entries()]
            populate(self.main_window_ref.tools_panel, recent, workspaces)
        except Exception as exc:
            logger.exception("Failed to update project opening menu")
            populate(self.main_window_ref.tools_panel, error=str(exc))

    def open_project_file(self):
        from screen_selector.selector.project_io.service import choose_project_file
        choose_project_file(self)

    def open_project_path(self, path: str):
        from screen_selector.selector.project_io.service import request_project_open
        request_project_open(self, path)

    def browse_projects(self, path: str):
        from screen_selector.selector.project_io.service import open_project_manager
        return open_project_manager(self, default_project_dir=self.default_save_dir, browse_dir=path)

    # --- Screenshot and Project Handling ---

    def initiate_new_project(self):
        """Creates an empty project without a screenshot."""
        from screen_selector.selector.application import project_lifecycle_service

        project_lifecycle_service.initiate_new_project(self)

    def clear_current_project(self) -> None:
        from screen_selector.selector.ui.dialogs.clear_project_dialog import (
            confirm_clear_current_project,
        )

        confirm_clear_current_project(self)

    def capture_screenshot(self) -> bool:
        return self.main_window_ref.frame_service.request_explicit_capture()

    # --- Element Operations ---

    def handle_delete_selected_element(self):
        """Handles a request to delete the selected element."""
        canvas = getattr(self.main_window_ref, "canvas_controller", None)
        draft_command = getattr(canvas, "handle_region_draft_command", None)
        if callable(draft_command) and draft_command("undo"):
            return
        from screen_selector.selector.application import element_action_service

        element_action_service.delete_selected_element(self)

    # --- Magnifier Action --- (New section)
    def toggle_magnifier_action(self):
        """Handles the magnifier toggle action."""
        from screen_selector.selector.application import element_action_service

        element_action_service.toggle_magnifier(self)

    def open_automation_manager(self):
        from screen_selector.selector.application import external_tool_service

        external_tool_service.open_automation_manager(self)

    def open_run_inspection(self):
        from screen_selector.selector.application import external_tool_service

        external_tool_service.open_run_inspection(self)

    def open_current_project_folder(self):
        from screen_selector.selector.application import external_tool_service

        external_tool_service.open_current_project_folder(self)

    def open_result(self):
        from screen_selector.selector.application import result_open_service

        result_open_service.open_result(self)

    # --- Helper Methods (if needed) ---
    # def _some_helper_method(self):
    #     pass


# The rest of the file's code, if any...
