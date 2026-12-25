# codegen/gui/codegen_widget.py
"""
Code generator widget for embedding into the application.
"""

from ui_common import notifications
from ui_common.application_shutdown import application_shutdown_barrier
from ui_common.non_blocking_dialogs import show_non_blocking_dialog
from ui_common.palette import make_secondary

import json
import logging
import os
import time
from html import escape
from pathlib import Path
import traceback
import weakref
from typing import Any, Callable, Mapping, Optional, List, Sequence

from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTextEdit,
    QProgressBar,
    QComboBox,
    QGroupBox,
    QFormLayout,
    QFileDialog,
    QLineEdit,
    QCheckBox,
    QMenu,
    QApplication,
    QAbstractSpinBox,
    QDialog,
)
from PySide6.QtCore import Qt, QEvent, QByteArray, Slot
from PySide6.QtGui import QFontMetrics, QPalette
from shiboken6 import isValid

from .dialogs import (
    show_edit_history_dialog,
)
from .ui_generation_tab import retranslate_generation_tab, setup_generation_tab
from .workers import CodegenChatWorker, LLMStatusWorker
from .tasks import (
    TaskController,
    TaskControllerCallbacks,
    TaskUIControls,
    TaskUIState,
)
from .agent_chat_controller import AgentChatPorts, CodegenAgentChatController
from .agent_activity_controller import AgentActivityController
from .agent_request_builder import CodegenAgentRequestBuilder
from .agent_result_presenter import CodegenAgentResultPresenter
from .agent_turn_dispatcher import CodegenAgentTurnDispatcher
from .chat_attachment_controller import ChatAttachmentController
from .chat_voice_controller import ChatVoiceController
from .conversation_replay_controller import CodegenConversationReplayController
from .editor_session_controller import CodegenEditorSessionController
from .external_handoff_controller import CodegenExternalHandoffController
from .settings_dependencies_controller import CodegenSettingsDependenciesController
from .runtime_diagnostics_controller import (
    CodegenRuntimeDiagnosticsController,
    RuntimeDiagnosticsPorts,
)
from .runtime_execution_controller import (
    CodegenRuntimeExecutionController,
    RuntimeExecutionPorts,
    RuntimeExecutionView,
)
from .materials_controller import (
    CodegenMaterialsController,
    MaterialsPorts,
    MaterialsView,
)
from .workspace_change_presenter import CodegenWorkspaceChangePresenter
from ..local_state_service import CodegenLocalStateService
from ..editor_documents import read_editor_file, atomic_write_editor_file
from ..editor_documents.write_guards import editor_write_guard
from ..editor_host import (
    MonacoEditorConfiguration,
    MonacoLanguageServiceCapability,
)
from ..settings import EditorSettings
from .shell_services import (
    build_codegen_widget_shell_controller,
    build_codegen_widget_shell_services,
)
from utils.app_paths import get_runtime_file

logger = logging.getLogger(__name__)
DEFAULT_PROJECTS_DIR = os.fspath(get_runtime_file("automation_runtime", "project"))


def _plain_tooltip_html(text: str) -> str:
    safe_text = escape(str(text or ""), quote=False).replace("\n", "<br>")
    return f"<qt>{safe_text}</qt>"


def _atomic_write_history_text(path: Path, text: str) -> None:
    atomic_write_editor_file(path, text)


class CodegenWidget(
    QWidget,
):
    """Code generator widget."""

    def __init__(
        self,
        parent=None,
        *,
        settings_manager,
        voice_session_runtime=None,
        workspace_only: bool = False,
        workspace_root: Path | None = None,
    ):
        super().__init__(parent)
        if settings_manager is None:
            raise ValueError("CodegenWidget requires an injected settings_manager")
        declared_workspace = workspace_root is not None
        workspace_root = (
            Path(workspace_root) if declared_workspace else Path(DEFAULT_PROJECTS_DIR)
        )
        if not declared_workspace:
            workspace_root.mkdir(parents=True, exist_ok=True)
        workspace_root = workspace_root.resolve(strict=True)
        if not workspace_root.is_dir():
            raise ValueError("The code workspace must be an existing directory.")
        self.settings_manager = settings_manager
        self._workspace_only = bool(workspace_only)
        self._voice_session_runtime = voice_session_runtime
        self._agent_request_builder = CodegenAgentRequestBuilder()
        self._agent_turn_dispatcher = CodegenAgentTurnDispatcher()
        shell_services = build_codegen_widget_shell_services(
            host=self,
            append_runtime_log=self._append_runtime_log_text,
            set_runtime_status=self._set_runtime_status,
            set_runtime_summary=self._set_runtime_summary,
        )
        self._shell_controller = build_codegen_widget_shell_controller(
            shell_services=shell_services,
        )
        self._status_worker = None
        self._background_tasks_stopping = False
        self._last_action = None
        self._history = shell_services.history
        self._chat = shell_services.chat_transcript
        self._tasks = shell_services.task_manager
        self._task_ui = TaskUIState(TaskUIControls())
        self._task_controller = None
        self._project_json: Optional[Path] = None
        self._output_dir: Optional[Path] = workspace_root if declared_workspace else None
        self._builder_include_guides = True
        self._builder_include_project_json = True
        self._codegen_log_handler = None
        self._effective_guide_paths: list[Path] = []
        self._document_store = shell_services.document_store
        self.editor_session_controller: CodegenEditorSessionController | None = None
        self.settings_dependencies_controller = (
            CodegenSettingsDependenciesController(
                parent=self,
                settings_manager=self.settings_manager,
                translate=self.tr,
                apply_editor_settings=self._apply_editor_settings,
                language_service_capabilities=(
                    self._editor_language_service_capabilities
                ),
            )
        )
        self._file_runner_manager = shell_services.file_runner_manager
        self._codegen_local_state_service = shell_services.local_state
        self._setup_ui(workspace_root)
        from ..plugin_ports import CodeWorkspaceOwner
        from ..plugin_host import add_code_task_badge
        self.code_workspace_owner = CodeWorkspaceOwner(self, workspace_root)
        self.code_plugin_host = None
        add_code_task_badge(self)
        self.agent_title_label.setText(self.tr("Агент"))
        application_shutdown_barrier().watch_tasks(self, self.describe_active_shutdown_tasks)

    def _editor_session(self) -> CodegenEditorSessionController:
        controller = self.editor_session_controller
        if controller is None:
            raise RuntimeError("Codegen Monaco editor session is not initialized.")
        return controller

    def _ensure_document_store(self):
        return self._document_store

    def _ensure_editor_host(self):
        return self._editor_session().host

    def _editor_language_service_capabilities(
        self,
    ) -> tuple[MonacoLanguageServiceCapability, ...]:
        return self._ensure_editor_host().language_service_capabilities()

    def _apply_editor_settings(self, settings: EditorSettings) -> None:
        settings.validate()
        theme = {
            "light": "vs",
            "dark": "vs-dark",
            "high_contrast": "hc-black",
        }.get(settings.theme_mode)
        if theme is None:
            window_color = self.palette().color(QPalette.ColorRole.Window)
            theme = "vs-dark" if window_color.lightness() < 128 else "vs"
        self._ensure_editor_host().configure_editor(
            MonacoEditorConfiguration(
                theme=theme,
                font_size=settings.font_size,
                tab_size=settings.tab_size,
                insert_spaces=settings.insert_spaces,
                word_wrap=settings.word_wrap,
                minimap_enabled=settings.minimap_enabled,
                render_whitespace=settings.render_whitespace,
                bracket_pair_colorization=(
                    settings.bracket_pair_colorization
                ),
            )
        )

    def _get_active_editor_text(self) -> str:
        return self._editor_session().active_text()

    def _get_active_editor_snapshot(self):
        return self._editor_session().active_snapshot()

    def _get_active_editor_file_path(self) -> Path | None:
        return self._editor_session().active_file_path()

    def _capture_editor_selection(self) -> str:
        return self._editor_session().capture_selection()

    @staticmethod
    def _read_code_file_text(file_path: Path) -> str:
        return read_editor_file(file_path)

    def _set_editor_code_text(
        self,
        text: str,
        *,
        file_path: Path | None = None,
        clean: bool = True,
    ) -> None:
        self._editor_session().set_text(
            text,
            file_path=file_path,
            clean=clean,
        )

    def _editor_is_bound_to_path(self, file_path: Path | None) -> bool:
        return self._editor_session().is_bound_to_path(file_path)

    def _prepare_editor_for_run(self, file_path: Path, done) -> None:
        self._editor_session().prepare_run(file_path, done)

    def _open_code_file(self) -> None:
        self._editor_session().open_file_dialog()

    def _open_code_path(self, file_path: Path) -> None:
        self._editor_session().open_path(file_path)

    def _save_code_file(self, *, done=None) -> None:
        self._editor_session().save(done=done)

    def _save_code_file_as(self) -> None:
        self._editor_session().save_as()

    def _reload_active_code_file(self) -> None:
        self._editor_session().reload_active()

    def _on_document_tab_changed(self, index: int) -> None:
        self._editor_session().on_tab_changed(index)

    def _on_document_tab_close_requested(self, index: int) -> None:
        self._editor_session().on_tab_close_requested(index)

    def _show_editor_diff_preview(
        self,
        *,
        original_text: str,
        modified_text: str,
        file_path: Path | None = None,
        title: str = "",
    ) -> None:
        self._editor_session().show_diff(
            original_text=original_text,
            modified_text=modified_text,
            file_path=file_path,
            title=title,
        )

    def _set_editor_diagnostics(
        self,
        *,
        document_id: str,
        diagnostics: Sequence[Mapping[str, Any]],
    ):
        return self._editor_session().set_diagnostics(
            document_id=document_id,
            diagnostics=diagnostics,
        )

    def _compose_runtime_fix_message(self) -> str:
        return self.runtime_diagnostics_controller.compose_fix_message()

    def _stage_runtime_context_for_chat(self) -> bool:
        return self.runtime_diagnostics_controller.stage_runtime_context()

    def _stage_diagnostics_bundle_for_chat(self, bundle_dir: Path) -> bool:
        return self.runtime_diagnostics_controller.stage_bundle(bundle_dir)

    def _start_runtime_fix_preview(self) -> None:
        self.runtime_diagnostics_controller.start_fix_preview()

    def _collect_runtime_fix_attachment_paths(self) -> list[Path]:
        return self.runtime_diagnostics_controller.collect_fix_attachment_paths()

    def _set_runtime_summary(self, summary: dict[str, object]) -> None:
        self.runtime_diagnostics_controller.set_summary(summary)

    def _show_run_history_dialog(self) -> None:
        self.runtime_diagnostics_controller.show_history()

    def _export_run_diagnostics(self) -> None:
        self.runtime_diagnostics_controller.export_bundle()

    def _show_runtime_diagnostics_dialog(self) -> None:
        self.runtime_diagnostics_controller.show_diagnostics()

    def _set_runtime_current_file(self, file_path: Path) -> None:
        self._current_code_file = str(file_path)

    def _get_selected_explorer_file(self) -> Path | None:
        explorer = getattr(self, "file_explorer", None)
        if explorer is None:
            return None
        try:
            selected = explorer.selected_path()
        except Exception:
            return None
        if selected is None:
            return None
        return Path(selected)

    def _compose_preflight_fix_message(self, report: dict) -> str:
        return self.runtime_execution_controller.compose_preflight_fix_message(report)

    def _start_preflight_fix_preview(self, report: dict) -> None:
        self.runtime_execution_controller.start_preflight_fix(report)

    def _debug_code_file(self) -> None:
        if getattr(self, 'desktop_transition', None) is not None and self.desktop_transition.busy:
            return
        self.debug_controller.start()

    def _run_code_file(self) -> None:
        if getattr(self, "desktop_transition", None) is not None and self.desktop_transition.busy:
            return
        self.runtime_execution_controller.run()

    def _stop_code_run(self) -> None:
        if self.debug_controller.active:
            self.debug_controller.stop()
            return
        self.runtime_execution_controller.stop()

    def _restart_code_run(self) -> None:
        if getattr(self, "desktop_transition", None) is not None and self.desktop_transition.busy:
            return
        self.runtime_execution_controller.restart()

    def _append_runtime_log_text(self, text: str) -> None:
        self.runtime_execution_controller.append_log(text)

    def _set_runtime_status(self, text: str, color: str) -> None:
        self.runtime_execution_controller.set_runtime_status(text, color)

    def _open_runtime_log_file(self) -> None:
        self.runtime_execution_controller.open_log_file()

    def _open_runtime_workdir(self) -> None:
        self.runtime_execution_controller.open_workdir()

    def _refresh_runtime_controls(self) -> None:
        self.runtime_execution_controller.refresh_controls()

    def _clear_current_code_file(self) -> None:
        self._current_code_file = None

    def _show_code_tab(self) -> None:
        self.code_panel.show()

    def _get_selected_material_id(self) -> Optional[str]:
        return self.materials_controller.selected_material_id()

    def _get_selected_change_id(self) -> Optional[str]:
        return self.materials_controller.selected_change_id()

    def _open_selected_change_in_code(self) -> None:
        self.materials_controller.open_selected_change()

    def _open_selected_material_in_code(self) -> None:
        self.materials_controller.open_selected_material()

    def _delete_selected_material(self) -> None:
        self.materials_controller.delete_selected()

    def _copy_selected_change_diff(self) -> None:
        self.materials_controller.copy_selected_change_diff()

    def _add_material(
        self,
        *,
        title: str,
        kind: str,
        text: str,
        op: str = "",
        is_draft: bool = False,
        metadata: Optional[dict[str, object]] = None,
    ) -> str:
        return self.materials_controller.add(
            title=title,
            kind=kind,
            text=text,
            op=op,
            is_draft=is_draft,
            metadata=metadata,
        )

    def _add_change_entry(self, **kwargs) -> str:
        return self.materials_controller.add_change(**kwargs)

    def _update_change_entry(self, material_id: str, **kwargs) -> None:
        self.materials_controller.update_change(material_id, **kwargs)

    def _begin_draft_material(self, *, kind: str, op: str) -> None:
        self.materials_controller.begin_draft(kind=kind, op=op)

    def _append_to_draft(self, delta: str) -> None:
        self.materials_controller.append_to_draft(delta)

    def _finalize_draft(
        self,
        *,
        final_text: str,
        title: Optional[str] = None,
    ) -> None:
        self.materials_controller.finalize_draft(
            final_text=final_text,
            title=title,
        )

    def _refresh_material_views(
        self,
        *,
        select_material_id: Optional[str] = None,
        select_change_id: Optional[str] = None,
    ) -> None:
        self.materials_controller.refresh(
            select_material_id=select_material_id,
            select_change_id=select_change_id,
        )

    def _append_chat(
        self,
        role: str,
        text: str,
        *,
        kind: str = "",
        meta: dict[str, object] | None = None,
    ) -> None:
        self.agent_chat_controller.append_chat(
            role,
            text,
            kind=kind,
            meta=meta,
        )

    def _clear_chat(self) -> None:
        self.agent_chat_controller.clear_chat()

    def _get_selected_code(self) -> str:
        return self._capture_editor_selection()

    def _set_chat_input_message(
        self,
        message: str,
        *,
        only_if_empty: bool = False,
    ) -> None:
        self.agent_chat_controller.set_input_message(
            message,
            only_if_empty=only_if_empty,
        )

    def _build_chat_request(
        self,
        *,
        user_message: str,
        extra_paths: Optional[list[Path]] = None,
    ):
        return self.agent_chat_controller.build_request(
            user_message=user_message,
            extra_paths=extra_paths,
        )

    def _send_chat_message(self) -> None:
        if getattr(self, 'debug_controller', None) and self.debug_controller.active:
            self._set_status_message(self.tr('Остановите отладчик перед изменением кода агентом.'), color='orange')
            return
        if getattr(self, "desktop_transition", None) is not None and self.desktop_transition.busy:
            return
        self.agent_chat_controller.send()

    def _open_codex_desktop(self) -> None:
        self.desktop_transition.open()

    def _on_builder_progress(self, status: str) -> None:
        self.agent_chat_controller.on_progress(status)

    def _on_builder_token(self, delta: str) -> None:
        self.agent_chat_controller.on_token(delta)

    def _refresh_action_requests(self) -> None:
        self.agent_chat_controller.refresh_action_requests()

    def _on_action_request_resolved(self, record_payload: object) -> None:
        self.agent_chat_controller.on_action_request_resolved(record_payload)

    def _append_code_spoiler(
        self,
        *,
        title: str,
        code_text: str,
        max_chars: int = 18_000,
    ) -> None:
        self.agent_chat_controller.append_code_spoiler(
            title=title,
            code_text=code_text,
            max_chars=max_chars,
        )

    def _append_llm_runtime_metrics(self, metrics: object) -> None:
        self.agent_chat_controller.append_runtime_metrics(metrics)

    def _record_agent_assistant_message(self, message: str) -> None:
        self.agent_chat_controller.record_assistant_message(message)

    def _store_agent_response_material(self, message: str, mode: str) -> str:
        return self.agent_chat_controller.store_response_material(message, mode)

    def _on_chat_finished(self, result) -> None:
        self.agent_chat_controller.on_finished(result)

    def _on_active_editor_document(self, snapshot) -> None:
        file_path = str(getattr(snapshot, "file_path", "") or "").strip()
        if file_path:
            self._current_code_file = file_path
            self._set_current_file_display(file_path)
            return
        self._current_code_file = None
        self._set_current_file_display(
            self.tr("Несохранённый документ"),
            color="orange",
        )

    def _select_editor_explorer_path(self, path: Path) -> None:
        explorer = getattr(self, "file_explorer", None)
        if explorer is None:
            return
        try:
            explorer.select_path(path)
        except Exception:
            pass

    def _show_builder_tab(self) -> None:
        action = getattr(self, "workspace_panel_actions", {}).get("codegenAgentPanel")
        if action is not None:
            action.setChecked(True)
        chat_input = getattr(self, "chat_input", None)
        if chat_input is None:
            return
        try:
            chat_input.setFocus()
        except Exception:
            pass

    def _refresh_codegen_chat_model_picker(self, *, reload_models: bool = False) -> None:
        try:
            from .ui_settings_tab import refresh_codegen_llm_section

            refresh_codegen_llm_section(self, reload_models=reload_models)
        except Exception:
            logger.exception("Failed to refresh Codegen chat model picker")

    def _on_codegen_chat_model_changed(self) -> None:
        try:
            from .ui_settings_tab import _save_codegen_model_selection

            _save_codegen_model_selection(self, "codegen_chat_model_combo")
            self._refresh_codegen_conversation_identity()
        except Exception:
            logger.exception("Failed to save Codegen chat model selection")

    def _refresh_codegen_conversation_identity(self) -> bool:
        """Switch the in-memory transcript when engine/profile scope changes."""
        controller = getattr(self, "agent_conversation_replay_controller", None)
        if controller is None:
            return False
        try:
            from ..agent_core.conversation_replay import (
                current_codegen_conversation_identity,
            )

            combo = getattr(self, "codegen_chat_backend_combo", None)
            backend = str(combo.currentData() or "") if combo is not None else ""
            workspace_root = getattr(self, "_output_dir", None)
            if workspace_root is None:
                project_json = getattr(self, "_project_json", None)
                workspace_root = project_json.parent if project_json is not None else None
            identity = current_codegen_conversation_identity(
                settings_manager=self.settings_manager,
                backend=backend,
                workspace_root=workspace_root,
            )
        except Exception:
            logger.exception("Failed to refresh Codegen conversation identity")
            return False

        previous = controller.identity
        history = getattr(self, "chat_history_controller", None)
        if history is not None:
            try:
                identity = history.set_scope(identity)
            except (ValueError, OSError, RuntimeError) as exc:
                self._set_status_message(self.tr("Не удалось открыть историю диалогов: ") + str(exc), color="red")
                return False
        changed = (
            previous.conversation_id != identity.conversation_id
            or previous.backend != identity.backend
        )
        controller.set_identity(identity)
        if changed and history is None:
            chat_controller = getattr(self, "agent_chat_controller", None)
            if chat_controller is not None:
                chat_controller.clear_chat()
            else:
                self._chat.clear()
                self.chat_view.clear()
        return changed

    def _on_codegen_chat_backend_changed(self) -> None:
        combo = getattr(self, "codegen_chat_backend_combo", None)
        if combo is None:
            return
        try:
            value = str(combo.currentData() or "auto").strip()
            self.settings_manager.set_setting("codegen.agent_backend", value)
            self._refresh_codegen_chat_model_picker(reload_models=False)
            self._refresh_codegen_conversation_identity()
            self._check_llm_status()
        except Exception:
            logger.exception("Failed to save Codegen chat backend selection")

    def _show_execution_tab(self) -> None:
        self._show_workspace_tool("runtime")
        dock = getattr(self, "_runtime_console_dock", None)
        if dock is None:
            return
        try:
            dock.show()
            dock.raise_()
            self.runtime_log_text.setFocus()
        except Exception:
            pass

    def toggle_terminal_panel(self) -> None:
        dock = getattr(self, "_runtime_console_dock", None)
        if (dock is not None and dock.isVisible() and
                self.workspace_tools_tabs.currentWidget() is self.terminal_panel):
            dock.hide()
            return
        self._show_workspace_tool("terminal")
        self.terminal_panel.focus_terminal()

    def new_terminal(self) -> None:
        self._show_workspace_tool("terminal")
        self.terminal_panel.new_terminal()

    def set_runtime_console_dock(self, dock) -> None:
        """Connect the run-log presenter to the window-owned console dock."""
        self._runtime_console_dock = dock

    def _show_workspace_tool(self, name: str) -> None:
        self.workspace_tools_tabs.setCurrentIndex(getattr(self, "_tools_" + name + "_index"))
        dock = getattr(self, "_runtime_console_dock", None)
        if dock is not None:
            dock.show()
            dock.raise_()

    def _show_plan_tab(self) -> None:
        self._show_workspace_tool("plan")

    def _show_changes_tab(self) -> None:
        self._show_workspace_tool("changes")

    def _show_tasks_tab(self) -> None:
        self._show_workspace_tool("tasks")

    def _show_materials_tab(self) -> None:
        self._show_workspace_tool("materials")

    def _resume_agent_conversation(self) -> None:
        self.agent_conversation_replay_controller.resume()

    def _replay_agent_conversation(self) -> None:
        self.agent_conversation_replay_controller.replay_latest()

    def _project_state_file(self) -> Optional[Path]:
        return self._shell_controller.project_state_file(self._project_json)

    def _save_project_state(self) -> None:
        self._shell_controller.save_project_state(self)
        history = getattr(self, "chat_history_controller", None)
        if history is not None:
            history.save()

    def _load_project_state(self) -> None:
        self._shell_controller.load_project_state(self)

    def _flush_project_state(self) -> None:
        self._save_project_state()

    def _setup_ui(self, workspace_root: Path):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        root = QWidget(self)
        setup_generation_tab(self, root, workspace_root=workspace_root)
        self.editor_session_controller = CodegenEditorSessionController(
            parent=self,
            editor=self.result_text,
            document_tabs=self.document_tabs,
            document_store=self._document_store,
            default_projects_dir=workspace_root,
            translate=self.tr,
            on_active_document=self._on_active_editor_document,
            set_status=self._set_status_message,
            select_explorer_path=self._select_editor_explorer_path,
        )
        from .explorer.file_operations import file_operation_dispatcher
        file_operation_dispatcher().changed.connect(self._on_workspace_structure_changed)
        self.editor_session_controller.busy_changed.connect(self._on_document_busy_changed)
        from .code_navigation_controller import CodeNavigationController
        self.code_navigation_controller = CodeNavigationController(self)
        self.file_explorer.file_operation_completed.connect(self._on_explorer_operation_completed)
        from .chat_panel import sync_handoff_access
        self.external_handoff_controller = CodegenExternalHandoffController(
            parent=self,
            get_project_json=lambda: self._project_json,
            get_output_dir=lambda: self._output_dir,
            set_project=self.set_project,
            set_guide_paths=self._set_external_guide_paths,
            set_include_options=self._set_builder_include_options,
            set_message=self.chat_input.setPlainText,
            dispatch=self._send_chat_message,
            on_state_changed=lambda state: sync_handoff_access(
                self, state.schema == "screph.agent_handoff.v2"
            ),
        )
        self.chat_attachment_controller = ChatAttachmentController(
            parent=self,
            bar=self.chat_attachments_bar,
            layout=self.chat_attachments_layout,
            translate=self.tr,
            set_status=self._set_status_message,
        )
        self.materials_controller = CodegenMaterialsController(
            parent=self,
            translate=self.tr,
            view=MaterialsView(
                materials_list=self.materials_list,
                material_preview=self.material_preview,
                material_open_button=self.material_open_in_code_btn,
                material_delete_button=self.material_delete_btn,
                changes_list=self.changes_list,
                change_preview=self.change_preview,
                change_recovery_label=self.change_recovery_label,
                change_open_button=self.change_open_in_code_btn,
                change_copy_button=self.change_copy_diff_btn,
                changes_summary=self.changes_summary,
            ),
            ports=MaterialsPorts(
                get_project_json=lambda: self._project_json,
                get_output_dir=lambda: self._output_dir,
                get_current_file=self._get_active_editor_file_path,
                get_guide_paths=lambda: tuple(self._effective_guide_paths),
                show_editor_diff=self._show_editor_diff_preview,
                set_editor_text=self._set_editor_code_text,
                clear_current_file=self._clear_current_code_file,
                set_current_file_display=self._set_current_file_display,
                show_code_tab=self._show_code_tab,
                show_changes_tab=self._show_changes_tab,
                save_state=self._save_project_state,
            ),
        )
        self.runtime_diagnostics_controller = CodegenRuntimeDiagnosticsController(
            parent=self,
            manager=self._file_runner_manager,
            summary_label=self.runtime_summary_label,
            translate=self.tr,
            ports=RuntimeDiagnosticsPorts(
                set_chat_input=self._set_chat_input_message,
                show_builder=self._show_builder_tab,
                add_material=self._add_material,
                material_title=self.materials_controller.material_title,
                append_chat=self._append_chat,
                send_chat=self._send_chat_message,
                add_attachments=self.chat_attachment_controller.add_paths,
                attachment_path_key=self.chat_attachment_controller.path_key,
                set_status=self._set_status_message,
            ),
        )
        self.runtime_execution_controller = CodegenRuntimeExecutionController(
            parent=self,
            manager=self._file_runner_manager,
            translate=self.tr,
            view=RuntimeExecutionView(
                runtime_log=self.runtime_log_text,
                run_button=self.run_btn,
                stop_button=self.stop_run_btn,
                restart_button=self.restart_run_btn,
                open_log_button=self.open_runtime_log_btn,
                open_directory_button=self.open_runtime_dir_btn,
                fix_button=self.fix_runtime_btn,
                history_button=self.runtime_history_btn,
                export_button=self.runtime_export_btn,
                diagnostics_button=self.runtime_view_btn,
                directory_action=self.runtime_dir_action,
                history_action=self.runtime_history_action,
            ),
            ports=RuntimeExecutionPorts(
                get_current_file=self._get_active_editor_file_path,
                set_current_file=self._set_runtime_current_file,
                get_explorer_file=self._get_selected_explorer_file,
                persist_editor=self._prepare_editor_for_run,
                cancel_preparation=self.editor_session_controller.cancel_pending,
                set_current_file_display=self._set_current_file_display,
                set_status=self._set_status_message,
                set_chat_input=self._set_chat_input_message,
                show_builder=self._show_builder_tab,
                append_chat=self._append_chat,
                send_chat=self._send_chat_message,
                set_summary=self._set_runtime_summary,
                show_execution=self._show_execution_tab,
                has_runtime_summary=lambda: bool(
                    self.runtime_diagnostics_controller.state.last_summary
                ),
                external_execution_active=lambda: bool(getattr(self, 'debug_controller', None) and self.debug_controller.active),
            ),
        )
        from .debug_controller import CodeDebugController
        self.debug_controller = CodeDebugController(self)
        self.chat_voice_controller = ChatVoiceController(
            parent=self,
            settings_manager=self.settings_manager,
            session_runtime=self._voice_session_runtime,
            chat_input=self.chat_input,
            translate=self.tr,
            set_status=self._set_status_message,
        )
        self.agent_activity_controller = AgentActivityController(
            plan_list=self.plan_list,
            plan_preview=self.plan_preview,
            plan_summary_label=self.plan_summary_label,
            tasks_list=self.tasks_list,
            task_preview=self.task_preview,
            tasks_summary_label=self.tasks_summary_label,
            translate=self.tr,
            save_state=self._save_project_state,
            show_plan_tab=self._show_plan_tab,
            show_tasks_tab=self._show_tasks_tab,
        )
        self.agent_conversation_replay_controller = (
            CodegenConversationReplayController(
                activity=self.agent_activity_controller,
                translate=self.tr,
                append_chat=self._append_chat,
                set_status=self._set_status_message,
                focus_composer=self._show_builder_tab,
            )
        )
        self.agent_conversation_replay_controller.initialize(
            self.conversation_identity_label
        )
        from .conversation_history_controller import CodegenConversationHistoryController
        self.chat_history_controller = CodegenConversationHistoryController(self)
        self._refresh_codegen_conversation_identity()
        self._workspace_change_presenter = CodegenWorkspaceChangePresenter(
            translate=self.tr,
            add_change_entry=self._add_change_entry,
            record_edit=self._history.record_edit,
            save_state=self._save_project_state,
            append_chat=self._append_chat,
        )
        self._agent_result_presenter = CodegenAgentResultPresenter(
            activity=self.agent_activity_controller,
            translate=self.tr,
            append_chat=self._append_chat,
            refresh_action_requests=self._refresh_action_requests,
            append_runtime_metrics=self._append_llm_runtime_metrics,
            record_workspace_changes=self._workspace_change_presenter.present,
            add_assistant_message=self._record_agent_assistant_message,
            store_large_response=self._store_agent_response_material,
        )
        layout.addWidget(root, 1)
        self._refresh_runtime_controls()

        self._restore_ui_state()
        self._install_gui_event_filters()
        self.editor_session_controller.initialize()
        self.settings_dependencies_controller.apply_editor_settings()
        self._setup_chat_context_menu()
        self._connect_ui_persistence()
        self.materials_controller.initialize()
        self.agent_activity_controller.initialize()
        self.chat_attachment_controller.initialize()

        self._task_ui = TaskUIState(
            TaskUIControls(
                chat_send_btn=getattr(self, "chat_send_btn", None),
                chat_regen_btn=getattr(self, "chat_regen_btn", None),
                chat_apply_edit_btn=getattr(self, "chat_apply_edit_btn", None),
            )
        )
        self._task_controller = TaskController(
            tasks=self._tasks,
            ui=self._task_ui,
            callbacks=TaskControllerCallbacks(
                set_progress_visible=self.progress_bar.setVisible,
                set_progress_value=self.progress_bar.setValue,
                update_buttons=self._update_generate_button,
            ),
        )
        self.agent_chat_controller = CodegenAgentChatController(
            parent=self,
            translate=self.tr,
            ports=AgentChatPorts(
                save_project_state=self._save_project_state,
                set_status=self._set_status_message,
                get_project_json=lambda: self._project_json,
                get_output_dir=lambda: self._output_dir,
                get_current_code_file=lambda: str(self._current_code_file or ""),
                get_active_snapshot=self._get_active_editor_snapshot,
                get_active_file_path=self._get_active_editor_file_path,
                get_active_text=self._get_active_editor_text,
                get_open_snapshots=lambda: self._ensure_document_store().snapshots(),
                get_selected_code=self._capture_editor_selection,
                get_guide_paths=lambda: tuple(self._effective_guide_paths),
                include_project_json=lambda: bool(self._builder_include_project_json),
                get_task_controller=lambda: self._task_controller,
            ),
            chat_transcript=self._chat,
            chat_view=self.chat_view,
            chat_input=self.chat_input,
            tool_policy_combo=self.agent_tool_policy_combo,
            backend_combo=self.codegen_chat_backend_combo,
            model_combo=self.codegen_chat_model_combo,
            skills_controller=self.chat_skills_controller,
            history_controller=self.chat_history_controller,
            terminal_approval_checkbox=self.agent_terminal_approval_checkbox,
            action_requests_panel=self.action_requests_panel,
            settings_manager=self.settings_manager,
            request_builder=self._agent_request_builder,
            turn_dispatcher=self._agent_turn_dispatcher,
            attachment_controller=self.chat_attachment_controller,
            external_handoff_controller=self.external_handoff_controller,
            runtime_diagnostics_controller=self.runtime_diagnostics_controller,
            agent_activity_controller=self.agent_activity_controller,
            task_manager=self._tasks,
            task_ui=self._task_ui,
            result_presenter=self._agent_result_presenter,
            workspace_change_presenter=self._workspace_change_presenter,
            materials_controller=self.materials_controller,
        )

        from .desktop_transition import CodegenDesktopTransition
        self.desktop_transition = CodegenDesktopTransition(self)

        if self._output_dir is not None:
            self._sync_explorer_root()
        if not self._workspace_only:
            if self._output_dir is None:
                self._set_default_project()
            self.external_handoff_controller.start_polling()
            self.external_handoff_controller.apply()
        self._refresh_project_path_labels()

    def retranslate_ui(self) -> None:
        badge = getattr(self, "code_task_badge", None)
        if badge is not None:
            badge.setText(self.tr("Код"))
            badge.setAccessibleName(self.tr("Работа с кодом"))
            badge.setToolTip(self.tr("Агент · Работа с кодом"))
        retranslate_generation_tab(self)
        editor = getattr(self, "editor_session_controller", None)
        if editor is not None:
            editor.refresh_tabs()
        self._chat.retranslate_view(self.chat_view)
        materials = getattr(self, "materials_controller", None)
        if materials is not None:
            materials.retranslate_ui()
        explorer = getattr(self, "file_explorer", None)
        if explorer is not None and hasattr(explorer, "retranslate_ui"):
            explorer.retranslate_ui()
        navigation = getattr(self, "code_navigation_controller", None)
        if navigation is not None:
            navigation.retranslate_ui()
        debugger = getattr(self, 'debug_controller', None)
        if debugger is not None:
            debugger.retranslate_ui()
        try:
            self._refresh_codegen_chat_model_picker(reload_models=False)
        except Exception:
            pass
        self._update_generate_button()
        if badge is not None:
            self.agent_title_label.setText(self.tr("Агент"))

    def changeEvent(self, event) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        elif (
            event.type() == QEvent.Type.PaletteChange
            and getattr(self, "editor_session_controller", None) is not None
            and getattr(self, "settings_dependencies_controller", None)
            is not None
        ):
            self.settings_dependencies_controller.apply_editor_settings()
        super().changeEvent(event)

    def _open_codegen_settings_dialog(self) -> None:
        self._open_builder_settings_dialog()

    def _open_builder_settings_dialog(self) -> None:
        dlg = self._ensure_builder_settings_dialog()
        if dlg is None:
            return
        try:
            from .ui_settings_tab import refresh_codegen_llm_section

            refresh_codegen_llm_section(self, reload_models=True)
        except Exception:
            pass
        try:
            dlg.show()
            dlg.raise_()
            dlg.activateWindow()
        except Exception:
            logger.exception("Failed to show Builder settings")

    def _ensure_builder_settings_dialog(self) -> QDialog | None:
        existing = getattr(self, "builder_settings_dialog", None)
        if existing is not None:
            return existing
        try:
            from .ui_settings_tab import setup_settings_tab

            dialog = QDialog(self)
            dialog.setWindowTitle(self.tr("Настройки Screph Code"))
            dialog.resize(920, 680)
            layout = QVBoxLayout(dialog)
            layout.setContentsMargins(10, 10, 10, 10)
            layout.setSpacing(8)

            codegen_page = QWidget(dialog)
            setup_settings_tab(
                self,
                codegen_page,
                default_projects_dir=DEFAULT_PROJECTS_DIR,
                embedded=False,
            )
            self.settings_dependencies_controller.bind_view(
                project_dir_edit=self.project_dir_edit,
                output_dir_edit=self.output_dir_edit,
                dependencies_status_label=self.deps_status_label,
                editor_theme_combo=self.editor_theme_combo,
                editor_font_size_spin=self.editor_font_size_spin,
                editor_tab_size_spin=self.editor_tab_size_spin,
                editor_insert_spaces_checkbox=(
                    self.editor_insert_spaces_checkbox
                ),
                editor_word_wrap_combo=self.editor_word_wrap_combo,
                editor_minimap_checkbox=self.editor_minimap_checkbox,
                editor_render_whitespace_combo=(
                    self.editor_render_whitespace_combo
                ),
                editor_bracket_colorization_checkbox=(
                    self.editor_bracket_colorization_checkbox
                ),
                language_services_status_label=(
                    self.language_services_status_label
                ),
                openhands_workspace_mode_combo=(
                    self.openhands_workspace_mode_combo
                ),
                openhands_remote_host_edit=self.openhands_remote_host_edit,
                openhands_remote_working_dir_edit=(
                    self.openhands_remote_working_dir_edit
                ),
                openhands_remote_api_key_secret_id_edit=(
                    self.openhands_remote_api_key_secret_id_edit
                ),
                openhands_remote_timeout_spin=(
                    self.openhands_remote_timeout_spin
                ),
                openhands_workspace_status_label=(
                    self.openhands_workspace_status_label
                ),
            )
            self.settings_dependencies_controller.load_settings()
            layout.addWidget(codegen_page, 1)

            self.builder_settings_dialog = dialog
            return dialog
        except Exception:
            logger.exception("Failed to create Builder settings dialog")
            return None

    def _save_settings(self) -> None:
        self.settings_dependencies_controller.save_settings()

    def _reset_settings(self) -> None:
        self.settings_dependencies_controller.reset_settings()

    def _refresh_openhands_workspace_status(self) -> None:
        controller = getattr(self, "settings_dependencies_controller", None)
        if controller is None:
            return
        controller.refresh_openhands_workspace_status()

    def _select_default_project_dir(self) -> None:
        self.settings_dependencies_controller.select_default_project_dir()

    def _select_default_output_dir(self) -> None:
        self.settings_dependencies_controller.select_default_output_dir()

    def _check_all_dependencies(self) -> None:
        self.settings_dependencies_controller.check_all_dependencies()

    def _install_python(self) -> None:
        self.settings_dependencies_controller.select_python_runtime()

    def _install_pyautogui(self) -> None:
        self.settings_dependencies_controller.select_automation_runtime()

    def _restore_ui_state(self) -> None:
        self._shell_controller.restore_ui_state(self)

    def _local_state(self) -> CodegenLocalStateService:
        return getattr(self, "_codegen_local_state_service")

    def _connect_ui_persistence(self) -> None:
        self._shell_controller.connect_ui_persistence(self)

    def _save_splitter_state(self) -> None:
        self._shell_controller.save_splitter_state(self)

    def _install_gui_event_filters(self) -> None:
        for w in (
            getattr(self, "chat_input", None),
            getattr(self, "json_path_label", None),
            getattr(self, "output_path_label", None),
            getattr(self, "status_label", None),
        ):
            if w is None:
                continue
            try:
                w.installEventFilter(self)
            except Exception:
                pass

        try:
            for w in self.findChildren(QWidget):
                if isinstance(w, (QAbstractSpinBox, QComboBox)):
                    w.installEventFilter(self)
        except Exception:
            pass

    def _setup_chat_context_menu(self) -> None:
        view = getattr(self, "chat_view", None)
        if view is not None:
            try:
                view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
                view.customContextMenuRequested.connect(self._open_chat_context_menu)
            except Exception:
                pass
        chat_input = getattr(self, "chat_input", None)
        if chat_input is not None:
            try:
                chat_input.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
                chat_input.customContextMenuRequested.connect(
                    self._open_chat_input_context_menu
                )
            except Exception:
                pass

    def _open_chat_context_menu(self, pos) -> None:
        view = getattr(self, "chat_view", None)
        if view is None:
            return
        try:
            menu = view.createStandardContextMenu()
        except Exception:
            menu = QMenu(self)

        try:
            menu.addSeparator()
            act = menu.addAction(self.tr("Копировать последний ответ"))
            act.triggered.connect(self._copy_last_assistant_message)
        except Exception:
            pass

        try:
            menu.exec(view.mapToGlobal(pos))
        except Exception:
            return

    def _chat_context_current_file(self) -> Optional[Path]:
        getter = getattr(self, "_get_active_editor_file_path", None)
        candidate = None
        if callable(getter):
            try:
                candidate = getter()
            except Exception:
                candidate = None
        if candidate is None:
            raw = getattr(self, "_current_code_file", None)
            if raw:
                try:
                    candidate = Path(raw)
                except Exception:
                    candidate = None
        try:
            path = Path(candidate) if candidate is not None else None
        except Exception:
            path = None
        if path is not None and path.exists() and path.is_file():
            return path
        return None

    def _chat_context_selected_project_file(self) -> Optional[Path]:
        explorer = getattr(self, "file_explorer", None)
        if explorer is None:
            return None
        try:
            selected = explorer.selected_path()
        except Exception:
            selected = None
        try:
            path = Path(selected) if selected is not None else None
        except Exception:
            path = None
        if path is not None and path.exists() and path.is_file():
            return path
        return None

    def _attach_chat_context_file(self, path: Optional[Path]) -> None:
        if path is None:
            return
        self.chat_attachment_controller.add_paths([path])

    def _insert_chat_prompt_text(self, text: str) -> None:
        view = getattr(self, "chat_input", None)
        value = str(text or "").strip()
        if view is None or not value:
            return
        try:
            current = str(view.toPlainText() or "")
            if current.strip():
                prefix = current
                if not prefix.endswith("\n"):
                    prefix += "\n"
                view.setPlainText(prefix + value)
            else:
                view.setPlainText(value)
            cursor = view.textCursor()
            cursor.movePosition(cursor.MoveOperation.End)
            view.setTextCursor(cursor)
            view.setFocus()
        except Exception:
            return

    def _chat_context_current_file_reference(self) -> str:
        path = self._chat_context_current_file()
        if path is None:
            return ""
        return f"@file:{path}"

    def _chat_context_selection_reference(self) -> str:
        getter = getattr(self, "_get_active_editor_snapshot", None)
        snapshot = None
        if callable(getter):
            try:
                snapshot = getter()
            except Exception:
                snapshot = None
        selection = getattr(snapshot, "selection", None)
        selected_text = str(getattr(selection, "selected_text", "") or "")
        if not selected_text.strip():
            return ""

        raw_path = str(getattr(selection, "file_path", "") or "").strip()
        if not raw_path:
            raw_path = str(getattr(snapshot, "file_path", "") or "").strip()
        if not raw_path:
            path = self._chat_context_current_file()
            raw_path = str(path) if path is not None else ""
        target = raw_path or str(getattr(selection, "uri", "") or "").strip()
        if not target:
            return ""

        start = getattr(selection, "start", None)
        end = getattr(selection, "end", None)
        if start is not None and end is not None:
            return f"@selection:{target}:{start}-{end}"
        return f"@selection:{target}"

    def _insert_current_file_reference_to_chat(self) -> None:
        self._insert_chat_prompt_text(self._chat_context_current_file_reference())

    def _insert_selection_reference_to_chat(self) -> None:
        self._insert_chat_prompt_text(self._chat_context_selection_reference())

    def _open_chat_input_context_menu(self, pos) -> None:
        view = getattr(self, "chat_input", None)
        if view is None:
            return
        try:
            menu = view.createStandardContextMenu()
        except Exception:
            menu = QMenu(self)

        current_file = self._chat_context_current_file()
        selected_file = self._chat_context_selected_project_file()
        current_file_reference = self._chat_context_current_file_reference()
        selection_reference = self._chat_context_selection_reference()
        try:
            menu.addSeparator()
            current_reference_action = menu.addAction(
                self.tr("Вставить ссылку на текущий файл")
            )
            current_reference_action.setEnabled(bool(current_file_reference))
            current_reference_action.triggered.connect(
                lambda _checked=False: self._insert_current_file_reference_to_chat()
            )
            selection_reference_action = menu.addAction(
                self.tr("Вставить ссылку на выделение")
            )
            selection_reference_action.setEnabled(bool(selection_reference))
            selection_reference_action.triggered.connect(
                lambda _checked=False: self._insert_selection_reference_to_chat()
            )
            menu.addSeparator()
            current_action = menu.addAction(self.tr("Прикрепить текущий файл"))
            current_action.setEnabled(current_file is not None)
            current_action.triggered.connect(
                lambda _checked=False, _path=current_file: self._attach_chat_context_file(
                    _path
                )
            )
            selected_action = menu.addAction(self.tr("Прикрепить выбранный файл проекта"))
            selected_action.setEnabled(selected_file is not None)
            selected_action.triggered.connect(
                lambda _checked=False, _path=selected_file: self._attach_chat_context_file(
                    _path
                )
            )
        except Exception:
            pass

        try:
            menu.exec(view.mapToGlobal(pos))
        except Exception:
            return

    def _copy_last_assistant_message(self) -> None:
        last = ""
        try:
            for m in reversed(self._chat.messages):
                if str(m.get("role") or "").strip() == "assistant":
                    last = str(m.get("content") or "")
                    break
        except Exception:
            last = ""
        if not last.strip():
            return
        try:
            QApplication.clipboard().setText(last)
        except Exception:
            return

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Wheel and isinstance(obj, (QAbstractSpinBox, QComboBox)):
            try:
                event.ignore()
            except Exception:
                pass
            return True

        if obj is getattr(self, "status_label", None) and event.type() == QEvent.Type.ToolTip:
            try:
                obj.setToolTip(_plain_tooltip_html(str(obj.text() or "")))
            except Exception:
                pass
            return False

        if obj in (getattr(self, "json_path_label", None), getattr(self, "output_path_label", None)):
            if event.type() == QEvent.Type.Resize:
                try:
                    self._refresh_project_path_labels()
                except Exception:
                    pass
                return False

        return super().eventFilter(obj, event)

    def _include_guides_enabled(self) -> bool:
        return bool(getattr(self, "_builder_include_guides", True))

    def _include_project_json_enabled(self) -> bool:
        return bool(getattr(self, "_builder_include_project_json", True))

    def _set_external_guide_paths(self, paths: tuple[Path, ...]) -> None:
        unique_paths: list[Path] = []
        seen: set[str] = set()
        for item in paths:
            path = Path(item)
            key = str(path).lower()
            if key in seen:
                continue
            seen.add(key)
            unique_paths.append(path)
        self._effective_guide_paths = unique_paths

    def _set_builder_include_options(
        self,
        include_project_json: bool,
        include_guides: bool,
    ) -> None:
        self._builder_include_project_json = bool(include_project_json)
        self._builder_include_guides = bool(include_guides)

    def _refresh_project_path_labels(self) -> None:
        json_label = getattr(self, "json_path_label", None)
        out_label = getattr(self, "output_path_label", None)
        if json_label is not None:
            self._set_elided_path_label(json_label, self._project_json, empty_text=self.tr("Не выбран"))
        if out_label is not None:
            self._set_elided_path_label(out_label, self._output_dir, empty_text=self.tr("Не выбрана"))

    def _set_elided_path_label(self, label: QLabel, path: Optional[Path], *, empty_text: str) -> None:
        if path is None:
            try:
                label.setTextFormat(Qt.TextFormat.PlainText)
                label.setProperty("full_path_text", "")
                label.setText(empty_text)
                label.setToolTip("")
            except Exception:
                pass
            return

        full = os.fspath(path)
        try:
            label.setProperty("full_path_text", full)
        except Exception:
            pass
        try:
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setToolTip(_plain_tooltip_html(full))
        except Exception:
            pass

        try:
            avail = int(label.width() or 0)
            if avail < 60:
                label.setText(str(Path(full).name))
                return
            metrics = QFontMetrics(label.font())
            label.setText(metrics.elidedText(full, Qt.TextElideMode.ElideMiddle, avail))
        except Exception:
            try:
                label.setText(str(Path(full).name))
            except Exception:
                label.setText(full)

    def _set_current_file_display(
        self,
        text: str,
        *,
        color: str | None = None,
    ) -> None:
        display_text = str(text or "").strip() or self.tr("Файл не открыт")
        for attr_name in ("current_file_label", "code_tab_file_label"):
            label = getattr(self, attr_name, None)
            if label is None:
                continue
            try:
                label.setTextFormat(Qt.TextFormat.PlainText)
                label.setText(Path(display_text).name if attr_name == "current_file_label" else display_text)
                display_color = color or label.palette().color(QPalette.ColorRole.Link).name()
                label.setStyleSheet(f"color: {display_color};")
                label.setToolTip(_plain_tooltip_html(display_text) if display_text else "")
            except Exception:
                pass

    def _set_status_message(
        self,
        text: str,
        *,
        color: str = "#6b7482",
        tooltip: str | None = None,
    ) -> None:
        label = getattr(self, "status_label", None)
        if label is None:
            return
        message = str(text or "").strip()
        try:
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setText(message)
            label.setStyleSheet(f"color: {color}; font-size: 11px;")
            tip = tooltip if tooltip is not None else message
            label.setToolTip(_plain_tooltip_html(tip) if tip else "")
        except Exception:
            pass

    def _set_default_project(self):
        """Sets the default project."""
        default_json = get_runtime_file(
            "automation_runtime",
            "project",
            "my_pyautogui_project",
            "my_pyautogui_project.json",
        )
        default_output = get_runtime_file(
            "automation_runtime", "project", "my_pyautogui_project"
        )

        if default_json.exists():
            owner = getattr(self, "code_workspace_owner", None)
            if owner is not None:
                owner.invalidate()
            self._project_json = default_json
            self._output_dir = default_output
            self._refresh_project_path_labels()
            self._update_generate_button()
            self._sync_explorer_root()
            self._load_project_state()

    def _sync_explorer_root(self) -> None:
        explorer = getattr(self, "file_explorer", None)
        if explorer is None:
            return

        root: Optional[Path] = None
        if self._output_dir is not None:
            root = self._output_dir
        elif self._project_json is not None:
            try:
                root = self._project_json.parent
            except Exception:
                root = None

        if root is None:
            root = Path(DEFAULT_PROJECTS_DIR)

        try:
            explorer.set_root_path(root)
        except Exception:
            return
        if self.editor_session_controller is not None:
            self.editor_session_controller.set_workspace_root(root)
        terminal_panel = getattr(self, "terminal_panel", None)
        if terminal_panel is not None:
            terminal_panel.set_workspace_root(root)
        navigation = getattr(self, "code_navigation_controller", None)
        if navigation is not None:
            navigation.configure(root, self._project_json)
        if getattr(self, "chat_history_controller", None) is not None:
            self._refresh_codegen_conversation_identity()

        plugins = getattr(self, "code_plugin_host", None)
        if plugins is not None:
            plugins.refresh()

    def describe_active_shutdown_tasks(self) -> list[str]:
        tasks = []
        if self.debug_controller.active:
            tasks.append(self.tr('Отладчик выполняется; выход остановит программу и дождётся завершения процессов.'))
        plugins = getattr(self, "code_plugin_host", None)
        if plugins is not None and (reason := plugins.transition_blocker()):
            tasks.append(reason)
        if self._tasks.any_running():
            tasks.append(self.tr("Screph Code выполняет запрос; выход отменит генерацию и дождётся безопасного завершения."))
        if self._file_runner_manager.active_status()["is_running"]:
            tasks.append(self.tr("Программа Final Code выполняется; выход остановит её."))
        return tasks

    def stop_background_tasks(self, *, done: Callable[[], None] | None = None) -> None:
        self._background_tasks_stopping = True

        def stop(label: str, action: Callable[[], None]) -> None:
            try:
                action()
            except Exception:
                logger.exception("Failed to stop Codegen %s", label)

        terminal_panel = getattr(self, "terminal_panel", None)
        if terminal_panel is not None:
            stop("terminal panel", terminal_panel.shutdown)
        transition = getattr(self, "desktop_transition", None)
        if transition is not None:
            stop("desktop transition", transition.shutdown)
        navigation = getattr(self, "code_navigation_controller", None)
        if navigation is not None:
            stop("code navigation", navigation.close)
        explorer = getattr(self, "file_explorer", None)
        if explorer is not None:
            stop("explorer operation", explorer.cancel_file_operation)
        stop("voice controller", self.chat_voice_controller.close)
        skills_controller = getattr(self, "chat_skills_controller", None)
        if skills_controller is not None:
            stop("skills controller", skills_controller.close)
        if self.editor_session_controller is not None:
            stop("editor requests", self.editor_session_controller.cancel_pending)
        stop("Final Code runner", self._file_runner_manager.shutdown_active)
        stop("runtime controls", self._refresh_runtime_controls)
        if self._task_controller is not None:
            stop("task controller", lambda: self._task_controller.stop_all(wait_ms=0))
        else:
            stop("tasks", lambda: self._tasks.stop_all(wait_ms=0))
        status_worker = self._status_worker
        self._status_worker = None
        stop("idle chat worker", self.agent_chat_controller.release_worker_if_idle)
        stop("history requests", self._history.cancel_pending)
        # Acknowledgements only join cleanup requests; native ownership remains
        # with the application barrier. Both idle services may complete inline.
        pending = {"language", "debugger"}
        plugins = getattr(self, "code_plugin_host", None)
        if plugins is not None:
            pending.add("plugins")
        if status_worker is not None and isValid(status_worker):
            pending.add("status")

        def stopped(part: str) -> None:
            nonlocal done
            pending.discard(part)
            if not pending and done is not None:
                callback, done = done, None
                callback()

        if "status" in pending:
            stop("status worker", lambda: status_worker.close(done=lambda: stopped("status")))
        self.debug_controller.close(done=lambda: stopped('debugger'))
        if plugins is not None:
            stop("plugins", lambda: plugins.shutdown(on_complete=lambda: stopped("plugins")))
        if self.editor_session_controller is not None:
            self.editor_session_controller.close_language_services(done=lambda: stopped("language"))
        else:
            stopped("language")

    def _stop_current_tasks(self) -> None:
        self.editor_session_controller.cancel_pending()
        if self._task_controller is not None:
            self._task_controller.stop_all()
        else:
            self._tasks.stop_all()
        chat_still_running = self._tasks.is_running("chat")
        if not chat_still_running:
            self.agent_chat_controller.release_worker_if_idle()

        self._history.cancel_pending()
        if chat_still_running:
            self._set_status_message(
                self.tr("Остановка: ожидается безопасный откат изменений Screph Code…"),
                color="orange",
            )
        else:
            self._set_status_message(self.tr("Отменено пользователем"), color="gray")

    def _check_llm_status(self):
        """Checks the LLM status in a background thread."""
        if getattr(self, "_background_tasks_stopping", False):
            return
        if self._status_worker and self._status_worker.isRunning():
            return

        self.llm_status_label.setText(self.tr("⏳ Проверка статуса LLM..."))
        make_secondary(self.llm_status_label)
        self.check_llm_btn.setEnabled(False)

        workspace_root = self._output_dir
        if workspace_root is None and self._project_json is not None:
            workspace_root = Path(self._project_json).parent
        worker = LLMStatusWorker(
            settings_manager=self.settings_manager,
            preferred_backend=self.settings_manager.get_setting("codegen.agent_backend", "auto"),
            workspace_root=workspace_root,
        )
        self._status_worker = worker
        worker.status_ready.connect(self._on_llm_status_finished)
        owner_ref = weakref.ref(self)

        def finished():
            owner = owner_ref()
            if owner is not None and isValid(owner) and owner._status_worker is worker:
                owner._status_worker = None

        worker.finished.connect(finished)
        worker.start()

    def _on_llm_status_finished(self, status: dict):
        """Handling the result of the LLM status check."""
        if getattr(self, "_background_tasks_stopping", False):
            return
        self.check_llm_btn.setEnabled(True)

        llm_status = status.get("llm_status") if isinstance(status.get("llm_status"), dict) else status

        if llm_status.get("available"):
            provider = str(
                llm_status.get("profile_label") or llm_status.get("provider") or "N/A"
            )
            model = str(llm_status.get("model_label") or llm_status.get("model") or "N/A")
            self.llm_status_label.setText(f"LLM: {model} · {provider}")
            self.llm_status_label.setStyleSheet("color: green;")
            try:
                self.llm_status_label.setToolTip(
                    _plain_tooltip_html(
                        self.tr('Готово\nИсточник: {0}\nМодель: {1}').format(provider, model)
                    )
                )
            except Exception:
                pass
        else:
            details = llm_status.get("details") or ""
            if llm_status.get("error_code") in {"chatgpt_unsupported", "codegen_connection_required"}:
                from llm.ui.codegen_connection import codegen_connection_help
                details = codegen_connection_help()
            text = f"LLM: {details}".strip()
            if len(text) > 60:
                text = text[:57] + "…"
            self.llm_status_label.setText(text)
            self.llm_status_label.setStyleSheet("color: red;")
            try:
                self.llm_status_label.setToolTip(_plain_tooltip_html(details))
            except Exception:
                pass

    def _open_llm_settings(self):
        """Opens the model connections section."""
        try:
            from gui.llm_settings_tab import LLMSettingsTab
            from PySide6.QtWidgets import QDialog, QVBoxLayout, QDialogButtonBox
            from gui.theme import resolve_theme_settings_manager

            dlg = QDialog(self)
            dlg.setWindowTitle(self.tr("Подключения к моделям"))
            dlg.setObjectName("codegenLlmSettings")
            dlg.setMinimumSize(500, 600)

            layout = QVBoxLayout(dlg)
            tab = LLMSettingsTab(
                resolve_theme_settings_manager(QApplication.instance()),
                parent=dlg,
            )
            layout.addWidget(tab)

            buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
            buttons.rejected.connect(dlg.reject)
            layout.addWidget(buttons)

            show_non_blocking_dialog(
                dlg, owner=self, on_finished=lambda _result: self._check_llm_status()
            )

        except Exception as e:
            notifications.warning(self, self.tr("Ошибка"), str(e))

    def _select_project_json(self):
        if getattr(self, 'debug_controller', None) and self.debug_controller.active:
            self._set_status_message(self.tr('Остановите отладчик перед сменой проекта.'), color='orange')
            return
        """Choosing the project JSON file."""
        initial_dir = DEFAULT_PROJECTS_DIR
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            self.tr("Выберите JSON проекта"),
            initial_dir,
            self.tr("Файлы JSON (*.json)"),
        )
        if file_path:
            self.set_project(Path(file_path))

    def _select_output_dir(self):
        if getattr(self, 'debug_controller', None) and self.debug_controller.active:
            self._set_status_message(self.tr('Остановите отладчик перед сменой рабочей папки.'), color='orange')
            return
        """Choosing the output folder."""
        initial_dir = DEFAULT_PROJECTS_DIR
        dir_path = QFileDialog.getExistingDirectory(
            self, self.tr("Выберите папку для сохранения кода"), initial_dir
        )
        if dir_path:
            owner = getattr(self, "code_workspace_owner", None)
            if owner is not None:
                owner.invalidate()
            self._output_dir = Path(dir_path)
            self._refresh_project_path_labels()
            self._update_generate_button()
            self._sync_explorer_root()
            self._save_project_state()

    def _update_generate_button(self):
        """Updates the availability of the generate button."""
        enabled = (
            self._project_json is not None
            and self._output_dir is not None
            and self._project_json.exists()
        )
        editor_busy = self.editor_session_controller.document_operation_busy if getattr(self, "editor_session_controller", None) is not None else False
        if editor_busy:
            self._task_ui.set_busy(True)
        elif not self._tasks.any_running():
            self._task_ui.set_busy(False)
            if hasattr(self, "chat_regen_btn"):
                self.chat_regen_btn.setEnabled(bool(enabled))
            if hasattr(self, "chat_apply_edit_btn"):
                self.chat_apply_edit_btn.setEnabled(bool(enabled))
        self.undo_btn.setEnabled(self._history.can_undo())
        self.history_btn.setEnabled(self._history.can_undo())
        explorer = getattr(self, "file_explorer", None)
        if explorer is not None:
            debugger = getattr(self, 'debug_controller', None)
            explorer.set_mutations_enabled(not self._tasks.any_running() and not editor_busy and not (debugger and debugger.active))

    @Slot(bool)
    def _on_document_busy_changed(self, _busy):
        self._update_generate_button()
        if not _busy and getattr(self, "_close_when_editor_idle", None) is not None:
            from PySide6.QtCore import QTimer
            QTimer.singleShot(0, self._resume_document_close)

    def request_close(self, done):
        if self.editor_session_controller.document_operation_busy:
            self._close_when_editor_idle = done
            self.editor_session_controller.cancel_pending()
        else:
            self.editor_session_controller.request_close(done)

    def has_open_documents(self) -> bool:
        return bool(self.editor_session_controller.document_store.snapshots())

    def _resume_document_close(self):
        done = self._close_when_editor_idle
        self._close_when_editor_idle = None
        self.editor_session_controller.request_close(done)

    @Slot(object)
    def _on_workspace_structure_changed(self, result):
        def moved(path):
            if path is None:
                return None
            try:
                relative = Path(path).relative_to(result.plan.source)
            except ValueError:
                return path
            return result.plan.destination / relative if result.plan.destination is not None else None

        previous = (str(self._project_json), str(self._output_dir), tuple(map(str, self._effective_guide_paths)))
        project_json, output_dir = moved(self._project_json), moved(self._output_dir)
        if (project_json, output_dir) != (self._project_json, self._output_dir):
            owner = getattr(self, "code_workspace_owner", None)
            if owner is not None:
                owner.invalidate()
        self._project_json, self._output_dir = project_json, output_dir
        self._effective_guide_paths = [target for path in self._effective_guide_paths if (target := moved(path)) is not None]
        current = (str(self._project_json), str(self._output_dir), tuple(map(str, self._effective_guide_paths)))
        if current != previous:
            self._stop_current_tasks()
            if self._output_dir is not None:
                self.editor_session_controller.set_workspace_root(self._output_dir)
            else:
                self.editor_session_controller.close_language_services()
            self._refresh_project_path_labels()
            self.code_navigation_controller.configure(self._output_dir, self._project_json)
        self._update_generate_button()

    @Slot(object)
    def _on_explorer_operation_completed(self, result):
        if result.code == "cancelled":
            return
        titles = {
            "create_file": self.tr("Создание файла"),
            "create_folder": self.tr("Создание папки"),
            "rename": self.tr("Переименование"),
            "trash": self.tr("Перемещение в корзину"),
        }
        title = titles[result.plan.operation]
        details = [title, str(result.plan.source)]
        if result.plan.destination is not None:
            details.append("→ " + str(result.plan.destination))
        if result.success and result.plan.operation == "trash":
            details.append(self.tr("Восстановление доступно через системную корзину."))
        if not result.success:
            details.append(result.error)
        self.materials_controller.add(
            title=title, kind="change", text="\n".join(details), op="file_explorer",
            metadata={"file_operation": result.as_receipt(), "change_source": "file_explorer",
                      "change_status": "applied" if result.success else "failed",
                      "file_path": str(result.plan.destination or result.plan.source),
                      "request_id": result.plan.operation_id},
        )

    def set_project(self, project_json: Path, output_dir: Optional[Path] = None):
        """Sets the project for generation."""
        if getattr(self, 'debug_controller', None) and self.debug_controller.active:
            raise RuntimeError(self.tr('Остановите отладчик перед сменой проекта.'))
        owner = getattr(self, "code_workspace_owner", None)
        if owner is not None:
            owner.invalidate()
        self._project_json = project_json

        if output_dir:
            self._output_dir = output_dir
        else:
            self._output_dir = project_json.parent
        self._refresh_project_path_labels()

        self._update_generate_button()
        self._sync_explorer_root()
        self._load_project_state()

    def _restore_history_entry(self, entry: dict) -> tuple[bool, str]:
        path = entry.get("file_path")
        if not path:
            return self._restore_history_entry_locked(entry)
        try:
            with editor_write_guard(path) as dirty:
                if dirty:
                    return False, self.tr("Сохраните или закройте изменённый документ перед откатом.")
                return self._restore_history_entry_locked(entry)
        except Exception as exc:
            return False, str(exc)

    def _restore_history_entry_locked(self, entry: dict) -> tuple[bool, str]:
        before_code = str(entry.get("before_code") or "")
        after_code = str(entry.get("after_code") or "")
        file_path = entry.get("file_path")
        before_exists = bool(entry.get("before_exists", True))
        after_exists = bool(entry.get("after_exists", True))

        if not file_path:
            self._set_editor_code_text(before_code, file_path=None, clean=True)
            return True, ""

        try:
            path = Path(file_path)
            current_exists = path.exists()
            if current_exists != after_exists:
                return (
                    False,
                    self.tr(
                        "Файл изменился после записи в History; откат не применён: {path}"
                    ).format(path=path),
                )
            if after_exists:
                if not path.is_file():
                    return False, self.tr("Путь больше не является файлом: {path}").format(path=path)
                current_bytes = path.read_bytes()
                if current_bytes != after_code.encode("utf-8"):
                    return (
                        False,
                        self.tr(
                            "Содержимое файла изменилось после записи в History; "
                            "откат не применён: {path}"
                        ).format(path=path),
                    )

            if before_exists:
                _atomic_write_history_text(path, before_code)
            else:
                path.unlink(missing_ok=True)

            self._set_editor_code_text(
                before_code,
                file_path=path,
                clean=True,
            )
            self._current_code_file = str(path)
            self._set_current_file_display(str(path), color="orange")
            return True, ""
        except Exception as exc:
            return False, str(exc)

    def _undo_last_edit(self):
        entry = self._history.peek_last()
        if not entry:
            notifications.information(
                self, self.tr("История правок"), self.tr("История правок пуста.")
            )
            return

        self._history.cancel_pending()
        self._last_action = "undo"
        restored, error = self._restore_history_entry(entry)
        if restored:
            self._history.pop_last()
            self._set_status_message(
                self.tr("↩️ Откат выполнен"),
                color="orange",
            )
            self._save_project_state()
        else:
            self._set_status_message(
                self.tr("❌ Безопасный откат отклонён: {error}").format(error=error),
                color="red",
            )
        self._update_generate_button()

    def _show_edit_history(self):
        entries = self._history.entries
        if not entries:
            notifications.information(
                self, self.tr("История правок"), self.tr("История правок пуста.")
            )
            return

        idx = show_edit_history_dialog(self, entries)
        if idx is None:
            return

        self._history.cancel_pending()
        self._last_action = "undo"
        target_index = int(idx)
        restored_count = 0
        error = ""
        while len(self._history.entries) > target_index:
            entry = self._history.peek_last()
            if entry is None:
                break
            restored, error = self._restore_history_entry(entry)
            if not restored:
                break
            self._history.pop_last()
            restored_count += 1
        if error:
            self._set_status_message(
                self.tr(
                    "❌ Откат остановлен после {count} правок: {error}"
                ).format(count=restored_count, error=error),
                color="red",
            )
        else:
            self._set_status_message(
                self.tr("↩️ Откат выполнен: {count} правок").format(
                    count=restored_count
                ),
                color="orange",
            )
        self._save_project_state()
        self._update_generate_button()
