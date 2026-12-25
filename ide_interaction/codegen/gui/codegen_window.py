from __future__ import annotations

import json
import os
import tempfile
import weakref
from pathlib import Path
from typing import Any, Optional

import logging

from PySide6.QtCore import QCoreApplication, QEvent, Qt, QTimer
from PySide6.QtWidgets import QApplication, QHBoxLayout, QMainWindow, QWidget
from PySide6.QtGui import QAction
from shiboken6 import isValid

from application_plugins.window_kinds import mark_window
from gui.settings_view_model import SettingsViewModel
from ide_interaction.codegen.agent_runtime import CodegenInstance, get_codegen_shutdown_request_from_path
from .codegen_widget import CodegenWidget
from .workspace_output import WorkspaceOutputDock
from .ui_generation_tab import DEFAULT_WORKSPACE_PANEL_SIZES
from settings_core.issues import (
    SettingsIssue,
    SettingsIssueSeverity,
    report_settings_issue,
)
from ui_common.agents_button import AgentsButton, CodeAgent, agents_port
from ui_common.agents_stop import watch_stop_keys
from ui_common.application_surfaces import bring_forward


logger = logging.getLogger(__name__)


def _truthy_env(name: str) -> bool:
    value = str(os.environ.get(name, "") or "").strip().lower()
    return value in {"1", "true", "yes", "on"}


def _int_env(name: str, default: int) -> int:
    raw = str(os.environ.get(name, "") or "").strip()
    if not raw:
        return int(default)
    try:
        return int(raw)
    except Exception:
        return int(default)


class CodegenWindow(QMainWindow):
    def __init__(
        self,
        project_json: Optional[Path] = None,
        output_dir: Optional[Path] = None,
        *,
        settings_manager,
        voice_session_runtime=None,
        runtime_instance: CodegenInstance | None = None,
        workspace_only: bool = False,
    ):
        super().__init__(None)
        self.setWindowTitle(self.tr("Screph Code"))
        self.setMinimumSize(800, 720)
        self._closing_for_external_shutdown = False
        self._close_pending = False
        self._close_approved = False
        self._background_stop_pending = False
        self._background_stop_complete = False
        self._shutdown_request_id = ""
        self._runtime_instance = runtime_instance
        self._workspace_layout_initialized = False
        self._flow_smoke_tempdir: tempfile.TemporaryDirectory[str] | None = None

        self._init_theme_menu()
        watch_stop_keys(self)

        if settings_manager is None:
            raise ValueError("CodegenWindow requires the application settings manager")
        mark_window(self, "code", settings_manager)
        workspace_root = output_dir
        if workspace_root is None and project_json is not None:
            workspace_root = project_json.parent
        self.codegen_widget = CodegenWidget(
            self,
            settings_manager=settings_manager,
            voice_session_runtime=voice_session_runtime,
            workspace_only=workspace_only,
            workspace_root=workspace_root,
        )
        self.setCentralWidget(self.codegen_widget)
        chrome = getattr(self.codegen_widget, "workspace_menu_bar", None)
        if chrome is not None:
            theme_menu = getattr(self, "_theme_menu", None)
            if theme_menu is not None:
                theme_menu.setParent(chrome, theme_menu.windowFlags())
                chrome.addMenu(theme_menu)
            self.setMenuBar(chrome)
        from application_test_lab.context_help import DemoHelpButton
        corner = QWidget(self.menuBar())
        corner_row = QHBoxLayout(corner)
        corner_row.setContentsMargins(0, 0, 0, 0)
        corner_row.setSpacing(4)
        self.agents_button = AgentsButton(corner)
        self.demonstration_help_button = DemoHelpButton("code", settings_manager, corner)
        corner_row.addWidget(self.agents_button)
        corner_row.addWidget(self.demonstration_help_button)
        self.menuBar().setCornerWidget(corner, Qt.Corner.TopRightCorner)
        self._init_runtime_console_dock()

        if project_json:
            self.codegen_widget.set_project(project_json, output_dir)

        from ..feedback.integration import install_codegen_feedback
        install_codegen_feedback(self)

        from ..plugin_host import install_code_plugins
        self.codegen_widget.code_plugin_host = install_code_plugins(self)

        self.codegen_widget._check_llm_status()
        self._init_shutdown_polling()
        self._agent_timer = QTimer(self)
        self._agent_timer.setInterval(1000)
        self._agent_timer.timeout.connect(self._tell_agent)
        self._agent_timer.start()
        self.retranslate_ui()
        self._maybe_schedule_flow_smoke()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._workspace_layout_initialized:
            self._workspace_layout_initialized = True
            # Child mounting and the first real window geometry must precede
            # splitter sizing; hidden construction can normalize it to 100 px.
            self.codegen_widget._restore_ui_state()

    def _tell_agent(self) -> None:
        """What the chat of this window does, for the list and the button «Агенты»."""
        agent = None
        if self.isVisible():
            question = self.codegen_widget.action_requests_panel.question
            state = "question" if question else "working" if self.codegen_widget._tasks.is_running("chat") else "free"
            agent = CodeAgent(state, question, self.show_agent)
        agents_port().tell_code(hex(id(self)), agent)

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self._tell_agent()  # closed; a minimized window stays in the list

    def show_agent(self) -> None:
        bring_forward(self)
        panel = self.codegen_widget.action_requests_panel
        if panel.question:
            panel.attention_requested.emit()

    def _init_shutdown_polling(self) -> None:
        if self._runtime_instance is None:
            return
        self._shutdown_timer = QTimer(self)
        self._shutdown_timer.setInterval(500)
        self._shutdown_timer.timeout.connect(self._poll_shutdown_request)
        self._shutdown_timer.start()
        # Target identity rejects stale files, so an early valid request need not
        # be discarded just because it was written before polling started.
        QTimer.singleShot(0, self._poll_shutdown_request)

    def _poll_shutdown_request(self) -> None:
        instance = self._runtime_instance
        if instance is None:
            return
        try:
            request = get_codegen_shutdown_request_from_path(Path(instance.shutdown_request_path))
        except Exception as exc:
            logger.debug("Failed to poll Codegen shutdown request: %s", exc)
            return

        if request is None or instance.instance_id not in request.target_instance_ids:
            return
        request_id = request.request_id
        if request_id == self._shutdown_request_id:
            return

        self._shutdown_request_id = request_id
        self._close_for_external_shutdown(request.reason)

    def _close_for_external_shutdown(self, reason: str = "") -> None:
        if self._closing_for_external_shutdown:
            return

        self._closing_for_external_shutdown = True
        logger.info(
            "Closing Codegen window due to external shutdown request: %s",
            reason or "unspecified",
        )

        QTimer.singleShot(0, self.close)

    def closeEvent(self, event) -> None:
        if self._close_approved and self.codegen_widget.has_open_documents():
            # A queued generation result may have opened a document after the
            # acknowledgement and before this deferred window-close event.
            self._close_approved = False
        if not self._close_approved:
            event.ignore()
            if not self._close_pending:
                self._close_pending = True
                owner_ref = weakref.ref(self)

                def decided(approved):
                    owner = owner_ref()
                    if owner is not None and isValid(owner):
                        owner._document_close_decided(approved)

                self.codegen_widget.request_close(decided)
            return
        if not self._background_stop_complete:
            # Keep the last top-level window alive so QApplication continues
            # dispatching LSP replies and process-finished signals.
            event.ignore()
            if not self._background_stop_pending:
                self._background_stop_pending = True
                self.codegen_widget.setEnabled(False)
                owner_ref = weakref.ref(self)

                def stopped():
                    owner = owner_ref()
                    if owner is not None and isValid(owner):
                        owner._background_tasks_stopped()

                try:
                    self.codegen_widget.stop_background_tasks(done=stopped)
                except Exception:
                    # Do not accept the last-window close without the process
                    # acknowledgement, even if cleanup registration failed.
                    logger.exception("Failed to register Codegen shutdown completion")
            return
        try:
            timer = getattr(self, "_shutdown_timer", None)
            if timer is not None:
                timer.stop()
        except Exception:
            pass

        try:
            if hasattr(self.codegen_widget, "_flush_project_state"):
                self.codegen_widget._flush_project_state()
        except Exception as exc:
            logger.debug("Failed to flush Codegen state on close: %s", exc)

        self._save_runtime_console_state()

        try:
            tempdir = getattr(self, "_flow_smoke_tempdir", None)
            if tempdir is not None:
                tempdir.cleanup()
                self._flow_smoke_tempdir = None
        except Exception as exc:
            logger.debug("Failed to cleanup Codegen flow smoke tempdir: %s", exc)

        super().closeEvent(event)

    def _background_tasks_stopped(self) -> None:
        if self._background_stop_complete:
            return
        self._background_stop_pending = False
        self._background_stop_complete = True
        owner_ref = weakref.ref(self)

        def close_if_alive():
            owner = owner_ref()
            if owner is not None and isValid(owner):
                owner.close()

        QTimer.singleShot(0, close_if_alive)

    def _document_close_decided(self, approved):
        self._close_pending = False
        if not approved:
            self._closing_for_external_shutdown = False
            return
        self._close_approved = True
        QTimer.singleShot(0, self.close)

    def retranslate_ui(self) -> None:
        self.setWindowTitle(self.tr("Screph Code"))
        if hasattr(self, "_view_menu"):
            self._view_menu.setTitle(self.tr("Вид"))
        if hasattr(self, "runtime_console_dock"):
            self.runtime_console_dock.setWindowTitle(self.tr("Вывод и инструменты"))
            self.runtime_console_dock.setAccessibleName(
                self.tr("Вывод и инструменты")
            )
        if hasattr(self, "_runtime_console_toggle"):
            self._runtime_console_toggle.setText(self.tr("Вывод и инструменты"))
        if hasattr(self, "_reset_workspace_action"):
            self._reset_workspace_action.setText(self.tr("Восстановить расположение панелей"))
        if hasattr(self, "_theme_menu"):
            self._theme_menu.setTitle(self.tr("Тема"))
        if hasattr(self, "_theme_act_system"):
            self._theme_act_system.setText(self.tr("Системная"))
        if hasattr(self, "_theme_act_light"):
            self._theme_act_light.setText(self.tr("Светлая"))
        if hasattr(self, "_theme_act_dark"):
            self._theme_act_dark.setText(self.tr("Тёмная"))
        if hasattr(self.codegen_widget, "retranslate_ui"):
            self.codegen_widget.retranslate_ui()
        if hasattr(self, "runtime_console_dock"):
            self.runtime_console_dock.retranslate_ui()

    def changeEvent(self, event) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    def _init_theme_menu(self) -> None:
        settings_manager = self._theme_settings_manager()
        if settings_manager is None:
            return

        menu = self.menuBar().addMenu(self.tr("Тема"))
        self._theme_menu = menu

        current = self._load_theme_mode(settings_manager)

        def set_mode(mode: str) -> None:
            manager = self._theme_settings_manager()
            if manager is None:
                self._report_theme_settings_issue(
                    key="codegen.theme.settings_backend_missing",
                    message=(
                        QCoreApplication.translate(
                            "CodeIntegrationMessages",
                            "Окно Codegen не получило backend настроек темы. Тема не будет "
                            "сохранена.",
                        )
                    ),
                    reason="settings_backend_missing",
                    fallback_value=mode,
                    severity=SettingsIssueSeverity.WARNING,
                )
                return
            if not self._save_theme_mode(manager, mode):
                return
            self._apply_theme()
            try:
                self._update_theme_checks(mode)
            except Exception:
                pass

        self._theme_act_system = QAction(self.tr("Системная"), self, checkable=True)
        self._theme_act_light = QAction(self.tr("Светлая"), self, checkable=True)
        self._theme_act_dark = QAction(self.tr("Тёмная"), self, checkable=True)

        self._theme_act_system.triggered.connect(lambda *_: set_mode("system"))
        self._theme_act_light.triggered.connect(lambda *_: set_mode("light"))
        self._theme_act_dark.triggered.connect(lambda *_: set_mode("dark"))

        menu.addAction(self._theme_act_system)
        menu.addAction(self._theme_act_light)
        menu.addAction(self._theme_act_dark)

        self._update_theme_checks(current)

    def _init_runtime_console_dock(self) -> None:
        panel = getattr(self.codegen_widget, "workspace_tools_tabs", None)
        if not isinstance(panel, QWidget):
            return

        host = self.codegen_widget.workspace_center_host
        dock = WorkspaceOutputDock(host, panel, self.codegen_widget.code_panel)
        self.runtime_console_dock = dock
        self.codegen_widget.set_runtime_console_dock(dock)

        self._view_menu = self.codegen_widget.workspace_view_menu
        self._runtime_console_toggle = dock.toggleViewAction()
        self._runtime_console_toggle.setObjectName("codegenRuntimeConsoleToggle")
        self._runtime_console_toggle.setShortcut("Ctrl+J")
        self._view_menu.addAction(self._runtime_console_toggle)
        self._view_menu.addSeparator()
        self._reset_workspace_action = self._view_menu.addAction(
            self.tr("Восстановить расположение панелей")
        )
        self._reset_workspace_action.triggered.connect(self._reset_workspace_layout)

        self._restore_runtime_console_state()
        dock.visibilityChanged.connect(self._save_runtime_console_state)

    def _reset_workspace_layout(self) -> None:
        widget = self.codegen_widget
        self.runtime_console_dock.close()
        for action in widget.workspace_panel_actions.values():
            action.setChecked(True)
        widget._main_splitter.setSizes(list(DEFAULT_WORKSPACE_PANEL_SIZES))
        widget._show_workspace_tool("runtime")
        widget.workspace_center_host.resizeDocks(
            [self.runtime_console_dock],
            [self.fontMetrics().lineSpacing() * 10],
            Qt.Orientation.Vertical,
        )
        widget._shell_controller.save_splitter_state(widget)
        self._save_runtime_console_state()

    def _runtime_console_state_service(self):
        local_state = getattr(self.codegen_widget, "_local_state", None)
        if not callable(local_state):
            return None
        try:
            return local_state()
        except Exception:
            return None

    def _restore_runtime_console_state(self) -> None:
        dock = getattr(self, "runtime_console_dock", None)
        service = self._runtime_console_state_service()
        if dock is None or service is None:
            return
        try:
            state = service.load_widget_ui_state()
            height = int(state.runtime_console_height)
            if height <= 0:
                height = self.fontMetrics().lineSpacing() * 10
            if height > 0:
                QTimer.singleShot(
                    0,
                    lambda: self.codegen_widget.workspace_center_host.resizeDocks(
                        [dock], [height], Qt.Orientation.Vertical
                    ),
                )
            dock.setVisible(bool(state.runtime_console_visible))
        except Exception as exc:
            logger.debug("Failed to restore Codegen runtime console state: %s", exc)

    def _save_runtime_console_state(self, *_args) -> None:
        dock = getattr(self, "runtime_console_dock", None)
        service = self._runtime_console_state_service()
        if dock is None or service is None:
            return
        try:
            service.save_runtime_console_state(
                height=dock.normal_height(),
                visible=not dock.isHidden(),
            )
        except Exception as exc:
            logger.debug("Failed to save Codegen runtime console state: %s", exc)

    def _update_theme_checks(self, mode: Optional[str] = None) -> None:
        if mode is None:
            manager = self._theme_settings_manager()
            if manager is None:
                mode = "system"
            else:
                mode = self._load_theme_mode(manager)
        if mode not in {"system", "light", "dark"}:
            mode = "system"

        self._theme_act_system.setChecked(mode == "system")
        self._theme_act_light.setChecked(mode == "light")
        self._theme_act_dark.setChecked(mode == "dark")

    def _theme_settings_manager(self) -> Any:
        try:
            from gui.theme import resolve_theme_settings_manager

            return resolve_theme_settings_manager(app=QApplication.instance())
        except Exception:
            return None

    def _load_theme_mode(self, settings_manager: Any) -> str:
        try:
            return SettingsViewModel.load(settings_manager).theme
        except Exception as exc:
            logger.exception("Failed to load Codegen theme setting")
            self._report_theme_settings_issue(
                key="codegen.theme.load",
                message=(
                    QCoreApplication.translate(
                        "CodeIntegrationMessages",
                        "Не удалось загрузить настройку темы для окна Codegen. Будет "
                        "использована системная тема.",
                    )
                ),
                reason="default_fallback",
                details=QCoreApplication.translate(
                    "CodeIntegrationMessages",
                    "Ошибка: {exc}",
                ).format(exc=exc),
                fallback_value="system",
            )
            return "system"

    def _save_theme_mode(self, settings_manager: Any, mode: str) -> bool:
        try:
            SettingsViewModel.load(settings_manager).with_theme(mode).persist(
                settings_manager
            )
            return True
        except Exception as exc:
            logger.exception("Failed to save Codegen theme setting")
            self._report_theme_settings_issue(
                key="codegen.theme.save",
                message=QCoreApplication.translate(
                    "CodeIntegrationMessages",
                    "Не удалось сохранить настройку темы для окна Codegen.",
                ),
                reason="save_failed",
                details=QCoreApplication.translate(
                    "CodeIntegrationMessages",
                    "Ошибка: {exc}",
                ).format(exc=exc),
                fallback_value=mode,
            )
            return False

    def _report_theme_settings_issue(
        self,
        *,
        key: str,
        message: str,
        reason: str,
        details: str = "",
        fallback_value=None,
        severity: SettingsIssueSeverity = SettingsIssueSeverity.ERROR,
    ) -> None:
        report_settings_issue(
            SettingsIssue(
                key=key,
                owner="codegen",
                store="CodegenWindowThemeSettings",
                path="<QApplication:attached_settings_manager>",
                reason=reason,
                message=message,
                details=details,
                fallback_value=fallback_value,
                severity=severity,
                user_action=(
                    QCoreApplication.translate(
                        "CodeIntegrationMessages",
                        "Проверьте общие настройки UI/theme или перезапустите Codegen из "
                        "основного окна Screph.",
                    )
                ),
            )
        )

    def _apply_theme(self) -> None:
        try:
            from PySide6.QtWidgets import QApplication

            app = QApplication.instance()
            if not app:
                return
            from gui.theme import (
                apply_global_theme,
                apply_titlebar_scheme_from_settings,
            )

            apply_global_theme(app)
            apply_titlebar_scheme_from_settings()
        except Exception:
            return

    def startup_diagnostics(self) -> dict[str, object]:
        editor = getattr(self.codegen_widget, "result_text", None)
        layout_widget = editor.widget() if callable(getattr(editor, "widget", None)) else editor
        host_name = ""
        language_services: list[dict[str, object]] = []
        try:
            host = self.codegen_widget._ensure_editor_host()
            host_name = type(host).__name__
            language_services = [
                {
                    "capability_id": capability.capability_id,
                    "languages": list(capability.languages),
                    "mode": capability.mode,
                    "provider": capability.provider,
                    "features": list(capability.features),
                }
                for capability in host.language_service_capabilities()
            ]
        except Exception:
            host_name = ""
            language_services = []
        return {
            "window_type": type(self).__name__,
            "editor_type": type(editor).__name__ if editor is not None else "",
            "layout_widget_type": type(layout_widget).__name__ if layout_widget is not None else "",
            "editor_has_dispatch_command": callable(getattr(editor, "dispatch_command", None)),
            "editor_host_type": host_name,
            "monaco_required": True,
            "language_services": language_services,
        }

    def _maybe_schedule_flow_smoke(self) -> None:
        if not _truthy_env("SCREPH_CODEGEN_FLOW_SMOKE_STDOUT"):
            return
        delay_ms = max(0, _int_env("SCREPH_CODEGEN_FLOW_SMOKE_DELAY_MS", 250))
        QTimer.singleShot(delay_ms, self._run_flow_smoke)

    def _run_flow_smoke(self) -> None:
        payload = self.startup_diagnostics()
        payload["flow_smoke"] = True
        try:
            tempdir = tempfile.TemporaryDirectory(prefix="screph-codegen-window-flow-")
            self._flow_smoke_tempdir = tempdir
            target = Path(tempdir.name) / "flow_smoke.py"
            initial_text = "print('window flow')\n"
            changed_text = "print('window changed')\n"
            target.write_text(initial_text, encoding="utf-8")

            widget = self.codegen_widget
            widget._open_code_path(target)
            widget._set_editor_code_text(changed_text, file_path=target, clean=False)

            widget._save_code_file(
                done=lambda success: self._finish_flow_smoke(payload, target, changed_text, success)
            )
        except Exception as exc:
            payload.update({"flow_error_type": type(exc).__name__, "flow_error": str(exc)})
            logger.exception("Failed to start Codegen flow smoke")
            print(json.dumps(payload, ensure_ascii=False), flush=True)

    def _finish_flow_smoke(self, payload, target, changed_text, success) -> None:
        try:
            if not success:
                raise RuntimeError("The editor did not complete the flow-smoke save.")
            widget = self.codegen_widget
            host = widget._ensure_editor_host()
            snapshot = widget._get_active_editor_snapshot()
            binding = host.bridge.document_binding(snapshot.document_id) if snapshot is not None else None
            if binding is None:
                raise RuntimeError("The saved flow-smoke document is not published in Monaco.")
            host.qt_bridge.postEvent(
                json.dumps(
                    {
                        "type": "selectionChanged",
                        "payload": {**binding, "selectedText": "print", "start": 0, "end": 5},
                    }
                )
            )

            snapshot = widget._get_active_editor_snapshot()
            selection = getattr(snapshot, "selection", None) if snapshot is not None else None
            saved_text = target.read_text(encoding="utf-8")
            payload.update(
                {
                    "current_text": getattr(snapshot, "current_text", "") if snapshot is not None else "",
                    "current_file_path": getattr(snapshot, "file_path", "") if snapshot is not None else "",
                    "dirty": bool(getattr(snapshot, "dirty", False)) if snapshot is not None else False,
                    "selected_text": getattr(selection, "selected_text", "") if selection is not None else "",
                    "selection_start": getattr(selection, "start", None) if selection is not None else None,
                    "selection_end": getattr(selection, "end", None) if selection is not None else None,
                    "saved_file_matches": saved_text == changed_text,
                }
            )
        except Exception as exc:
            payload.update(
                {
                    "flow_error_type": type(exc).__name__,
                    "flow_error": str(exc),
                }
            )
            logger.exception("Failed to run Codegen flow smoke")
        print(json.dumps(payload, ensure_ascii=False), flush=True)
