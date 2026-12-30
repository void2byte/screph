"""
The module contains the main application window for selecting elements.
"""

from ui_common import notifications
from ui_common.interaction_policy import is_simplified_mode

import os
import logging
import weakref
from collections.abc import Mapping
from typing import Dict, Optional
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QApplication,
    QMainWindow,
    QMessageBox,
    QDockWidget,
    QToolBar,
)
from PySide6.QtCore import QEvent, QPointF, Qt, QT_TRANSLATE_NOOP, QTimer, Signal
from PySide6.QtGui import QCloseEvent, QKeySequence
from shiboken6 import isValid
from application_plugins.window_kinds import mark_window
from settings_modules.selector_settings_dialog import SelectorSettingsDialog

from screen_selector.selector.domain.graph import GraphManager
from screen_selector.selector.domain.magnifier_zoom import MagnifierZoomSettings
from screen_selector.selector.ui.canvas.connection_ui import (
    ConnectionUIManager,
)
from screen_selector.selector.application.mode_status_hints import mode_status_message
from screen_selector.selector.application.mode_feature_profiles import (
    feature_interaction_mode_allowed,
    feature_kind_for_interaction_mode,
    feature_profile_for_owner,
)
from screen_selector.selector.application.creation_tools import (
    is_creation_interaction_mode,
)
from screen_selector.selector.application.project_timeline_state_service import (
    restore_project_timeline_state,
)
from screen_selector.selector.application.screenshot_service import ScreenshotService
from screen_selector.selector.application.frame_service import SelectorFrameService
from screen_selector.selector.actions import (
    MainWindowActionHandler,
)
from screen_selector.selector.ui.shell.ui_manager import UIManager
from screen_selector.shared.translation import (
    get_translation_manager,
)
from screen_selector.selector.ui.canvas.workspace.authoring_status_bar import HeaderMessages
from screen_selector.selector.ui.zoom.zoom_manager import ZoomManager
from screen_selector.selector.ui.shell.tooltip_manager import TooltipManager
from screen_selector.selector.ui.shell.capture_tabs_translation import (
    retranslate_capture_tabs,
)
from screen_selector.selector.ui.shell.menu_builder import MenuBuilder
from screen_selector.selector.integrations.voice.voice_annotation_binder import (
    VoiceAnnotationBinder,
)
from screen_selector.selector.ui.shell.main_window_setup import (
    ensure_capture_ui as ensure_capture_ui_shell,
    finalize_main_window_ui,
    setup_canvas_area,
    setup_info_panel_and_selection,
    setup_tools_panel,
)
from screen_selector.selector.ui.shell.main_window_events import (
    handle_close_event,
    handle_key_press,
    refresh_after_project_load,
    refresh_ui,
    reset_panels_and_managers,
)
from screen_selector.selector.ui.shell.window_mode_manager import WindowModeManager
from screen_selector.selector.ui.shell.window_state import (
    load_window_state as restore_window_state,
)
from screen_selector.voice_annotation_settings import (
    VOICE_ANNOTATION_AUTOSTART_SETTING_KEY,
    voice_annotation_autostart_enabled,
)
from screen_selector.selector.application.mode_transition_service import (
    ModeTransitionService,
)
from screen_selector.selector.application.program_mode_workspace_refresh import (
    ProgramModeWorkspaceProjection,
)
from screen_selector.selector.application.recording_control import (
    RecordingControlResult,
    RecordingState,
)
from screen_selector.program_mode_transition_service import (
    ProgramModeTransitionService,
)
from screen_selector.program_mode import (
    parse_program_mode,
    program_mode_profiles,
)
from screen_selector.program_mode_presentation import program_mode_display_name
from screen_selector.selector.application.undo import (
    CVHistoryAdapter,
    ActionCvCheckpointHistoryAdapter,
    HistoryKey,
    HistoryText,
    MethodFlowHistoryAdapter,
    ProjectUndoService,
    QUndoStackHistoryAdapter,
    UndoContextRegistry,
    UndoRouter,
    TimelineHistoryAdapter,
    SnapshotHistoryAdapter,
    SnapshotHistoryStore,
)
from screen_selector.selector.ui.history import HistoryNavigatorWidget
from ui_common.non_blocking_dialogs import show_non_blocking_message_box
from utils.app_paths import get_runtime_file

logger = logging.getLogger(__name__)


class MainWindow(QMainWindow):
    """
    Main application window for selecting elements on the screen.
    """

    screenshot_captured = Signal()
    project_saved = Signal(str)
    # The open project is in another file now: the former path, the new one and whether it is
    # still the same project. A copy saved under another name is not.
    project_path_changed = Signal(str, str, bool)

    SESSION_DATA_SUBDIR = "session_data"  # Subdirectory name
    _messages: Optional[HeaderMessages] = None

    def __init__(
        self,
        settings_manager=None,
        default_save_dir=None,
        auto_save_base_dir: Optional[str] = None,
        translation_manager=None,
        on_settings_requested_callback=None,
        on_runtime_dependencies_requested_callback=None,
        on_related_settings_requested_callback=None,
        voice_session_runtime=None,
        learning_workspace_root=None,
    ):
        super().__init__()
        # Callback for opening settings (if passed)
        self.on_settings_requested_callback = on_settings_requested_callback
        self.on_runtime_dependencies_requested_callback = (
            on_runtime_dependencies_requested_callback
        )
        # A section of the main settings window ("storage", ...); None when Selector runs alone.
        self.on_related_settings_requested_callback = on_related_settings_requested_callback
        if settings_manager is None:
            raise ValueError(
                "Selector MainWindow requires an injected settings_manager; "
                "use screen_selector.selector.app.launch_main_window()."
            )
        self.settings_manager = settings_manager
        self.voice_session_runtime = voice_session_runtime
        self.learning_workspace_root = learning_workspace_root
        self.mode_transition_service = ModeTransitionService(
            self,
            settings_manager,
            parent=self,
        )
        self.program_mode_transition_service = ProgramModeTransitionService(
            owner=self,
            settings_manager=settings_manager,
            selector_transition_service=self.mode_transition_service,
            workspace_projection=ProgramModeWorkspaceProjection(self),
        )
        mark_window(self, "selector", settings_manager,
                    refresh_on=(self.mode_transition_service.transition_completed,))

        from screen_selector.selector.application.project_state import ProjectStateService
        from screen_selector.selector.project_io.history_store import (
            remember_saved_projects,
        )

        self.project_state = ProjectStateService(self, parent=self)
        remember_saved_projects(self.project_state)
        # TranslationManager initialization
        if translation_manager:
            self.translation_manager = translation_manager
        else:
            self.translation_manager = get_translation_manager(self.settings_manager)
        self.unsaved_changes = False
        self.last_annotation_screenshot_path: Optional[str] = None
        self.auto_save_base_dir = auto_save_base_dir  # <-- Saving

        self.original_window_flags = (
            self.windowFlags()
        )  # Save the original window flags
        self.is_true_fullscreen = False
        self.dock_widgets_visibility_before_fullscreen: Dict[str, bool] = {}
        self.tools_dock: Optional[QDockWidget] = None
        self.info_dock: Optional[QDockWidget] = None
        self.capture_dock: Optional[QDockWidget] = None
        self.action_cv_review_dock: Optional[QDockWidget] = None

        self.default_save_dir = default_save_dir  # Save default_save_dir

        self.selection_manager = GraphManager()
        self.connection_ui_manager = ConnectionUIManager(
            graph_manager=self.selection_manager, main_window=self
        )

        if self.auto_save_base_dir:
            base_selector_path = os.path.join(
                self.auto_save_base_dir, "selector"
            )
        else:
            base_selector_path = os.fspath(
                get_runtime_file(
                    "automation_runtime",
                    "project",
                    "autosave",
                    "selector",
                )
            )
        base_selector_path = os.path.abspath(base_selector_path)
        self.session_data_path = os.path.join(
            base_selector_path, self.SESSION_DATA_SUBDIR
        )

        self.setGeometry(100, 100, 1200, 800)

        # Do not show the window inside the constructor: heavy initialization of docks and widgets
        # comes below, and an early show leads to a white screen while the UI thread is blocked.
        # The maximized state and geometry are restored through window_state.load_window_state(),
        # and the actual showing happens in launch_main_window().

        # Set zero margins for the QMainWindow itself
        self.setContentsMargins(0, 0, 0, 0)

        self.screenshot_service = ScreenshotService(
            self, self.session_data_path, parent=self
        )
        self.screenshot_manager = self.screenshot_service

        # ActionHandler initialization
        self.action_handler = MainWindowActionHandler(
            self, default_save_dir=self.default_save_dir
        )

        # UIManager initialization
        self.ui_manager = UIManager(
            self,
            self.settings_manager,
            self.translation_manager,
            voice_session_runtime=voice_session_runtime,
        )
        self.voice_annotation_handler = self.ui_manager.voice_annotation_handler
        # ZoomManager initialization
        self.zoom_manager = ZoomManager()
        # Connecting the voice annotation diagnostic signals
        self.voice_binder = VoiceAnnotationBinder(self)
        self.voice_binder.connect()

        self.tooltip_manager = TooltipManager(self.settings_manager, self)
        self.tooltip_manager.apply_global_style()
        self.tooltip_manager.install()

        self.init_ui()
        try:
            self.mode_transition_service.refresh_current_mode_consumers()
            if not self.mode_transition_service.last_result.ok:
                self.mode_transition_service.publish_current_state()
        except Exception as exc:
            logger.exception(
                "ModeTransitionService: failed to apply startup selector profile."
            )
            show_non_blocking_message_box(
                self,
                icon=QMessageBox.Icon.Warning,
                title=self.tr("Ошибка режима селектора"),
                text=self.tr(
                    "Не удалось применить профиль режима селектора.\n{}"
                ).format(str(exc)),
            )

        self.frame_service = SelectorFrameService(self, startup_pending=True)
        self.frame_service.startup_completed.connect(self.project_state.frames_restored)
        self.screenshot_service.status_update.connect(self.update_status_bar)

        # Connect the signal about project data being loaded
        if hasattr(self.canvas_controller, "project_data_loaded"):
            self.canvas_controller.project_data_loaded.connect(
                self._handle_project_data_loaded
            )
        else:
            logger.warning(
                "CanvasController has no project_data_loaded signal. The UI update after loading may not work."
            )

        # Enable mouse tracking to update the magnifier
        self.setMouseTracking(True)

        if self.translation_manager:
            self.translation_manager.language_changed.connect(self._on_language_changed)

        self.retranslate_ui()

    def _on_language_changed(self, lang_code):
        self.retranslate_ui()

    def connect_voice_annotation_signals(self):
        self.voice_binder.connect()

    def _start_voice_annotation_safe(self, *args, **kwargs):
        """Safe launch of voice annotation with error diagnostics."""
        try:
            self.ui_manager.start_voice_annotation(*args, **kwargs)
        except Exception as e:
            logger.exception(
                "VA-MW-010: Error launching voice annotation", exc_info=True
            )
            notifications.critical(
                self,
                self.tr("Ошибка голосовой аннотации"),
                self.tr(
                    "Не удалось запустить голосовую аннотацию.\nКод: VA-MW-010\n{}"
                ).format(str(e)),
            )

    def _start_agent_voice_task_safe(self, *args, **kwargs):
        """Safe launch of a voice semantic command."""
        try:
            self.ui_manager.start_agent_voice_task(*args, **kwargs)
        except Exception as e:
            logger.exception("agent.voice_task_start_failed")
            notifications.critical(
                self,
                self.tr("Ошибка голосовой команды"),
                self.tr(
                    "Не удалось запустить голосовую команду.\nКод: agent.voice_task_start_failed\n{}"
                ).format(str(e)),
            )

    def _open_agent_workspace_safe(self, *args, **kwargs):
        """Opens the window «Агенты»."""
        del args, kwargs
        try:
            from ui_common.agent_ui_hooks import agent_ui_hooks

            agent_ui_hooks().open_agents_window(self)
        except Exception as e:
            logger.exception("agent.selector_workspace_open_failed")
            notifications.critical(
                self,
                self.tr("Ошибка агента"),
                self.tr(
                    "Не удалось открыть агента.\n"
                    "Код: agent.selector_workspace_open_failed\n{}"
                ).format(str(e)),
            )

    def _confirm_semantic_review_safe(self, *args, **kwargs):
        """Confirms the last pending semantic command."""
        del args, kwargs
        router = getattr(self, "semantic_command_router", None)
        confirmer = getattr(router, "confirm_review", None)
        if not callable(confirmer):
            logger.error(
                "selection_semantics.router_missing: semantic review confirm skipped"
            )
            self.update_status_bar(
                "selection_semantics.router_missing: semantic review confirm skipped"
            )
            return
        confirmer()

    def _reject_semantic_review_safe(self, *args, **kwargs):
        """Rejects the last pending semantic command."""
        del args, kwargs
        router = getattr(self, "semantic_command_router", None)
        rejecter = getattr(router, "reject_review", None)
        if not callable(rejecter):
            logger.error(
                "selection_semantics.router_missing: semantic review reject skipped"
            )
            self.update_status_bar(
                "selection_semantics.router_missing: semantic review reject skipped"
            )
            return
        rejecter(reason="toolbar")

    def _on_voice_annotation_error(self, code: str, detail: str):
        """Diagnostic handling of errors coming from VoiceAnnotationHandler."""
        try:
            self.statusBar().showMessage(
                self.tr("Голосовая аннотация: ошибка {code} — {detail}").format(
                    code=code,
                    detail=detail,
                ),
                5000,
            )
        except Exception:
            pass
        logger.error(f"VA-MW-020: {code}: {detail}")
        try:
            notifications.warning(
                self,
                self.tr("Голосовая аннотация — ошибка"),
                self.tr("{code}: {detail}").format(code=code, detail=detail),
            )
        except Exception:
            # If there is no UI context for a dialog, limit ourselves to the log
            logger.debug(
                "VA-MW-021: Cannot show a warning in the current context"
            )

    def _on_voice_recognition_error(self, detail: str):
        """Show a Selector-owned recognition error over the canvas."""

        message = str(detail or "").strip()
        if not message:
            return

        canvas_view = getattr(self, "canvas_view", None)
        if canvas_view is None:
            logger.error("VA-MW-023: Canvas view is unavailable for recognition error")
            return
        from ui_common.non_blocking_dialogs import show_non_blocking_dialog

        dialog = QMessageBox(canvas_view)
        dialog.setIcon(QMessageBox.Critical)
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setWindowTitle(self.tr("Ошибка распознавания речи"))
        dialog.setText(self.tr("Во время распознавания речи произошла ошибка."))
        dialog.setInformativeText(message[:2000])
        disable_checkbox = QCheckBox(
            self.tr(
                "Не показывать голосовую аннотацию автоматически после действий на канвасе"
            ),
            dialog,
        )
        disable_checkbox.setToolTip(
            self.tr(
                "Ручной запуск голосовой аннотации останется доступен через кнопку и горячую клавишу."
            )
        )
        dialog.setCheckBox(disable_checkbox)
        open_settings_button = dialog.addButton(
            self.tr("Открыть настройки"), QMessageBox.AcceptRole
        )
        dialog.addButton(QMessageBox.Close)

        def finished(_result):
            if disable_checkbox.isChecked():
                saved = self.settings_manager.set_setting(
                    VOICE_ANNOTATION_AUTOSTART_SETTING_KEY,
                    False,
                )
                if not saved:
                    logger.warning(
                        "VA-MW-022: Failed to persist automatic voice annotation setting"
                    )
                    self.update_status_bar(
                        self.tr(
                            "Не удалось отключить автоматический вызов голосовой аннотации."
                        )
                    )
                else:
                    self.update_status_bar(
                        self.tr(
                            "Автоматический вызов голосовой аннотации отключён; ручной запуск доступен."
                        )
                    )

            if dialog.clickedButton() == open_settings_button:
                self.voice_annotation_handler.open_recognition_settings()

        show_non_blocking_dialog(dialog, owner=self, on_finished=finished)

    def _on_recording_stopped_log(self):
        logger.info("VA-MW-030: recording_stopped received from the widget")

    def _on_recognition_started_log(self):
        logger.info("VA-MW-030S: recognition_started received from the widget")

    def _on_recognition_finished_log(self, text: str):
        safe_len = len(text) if isinstance(text, str) else 0
        logger.info(f"VA-MW-031: recognition_finished received; text length={safe_len}")

    def _on_annotation_updated_log(self, delivery):
        from .integrations.voice.target_authority import VoiceDelivery
        if not isinstance(delivery, VoiceDelivery) or not delivery.is_current(self):
            return
        element_id, text = delivery.request.target.ref, delivery.text
        safe_len = len(text) if isinstance(text, str) else 0
        logger.info(
            f"VA-MW-032: Annotation of element {element_id} updated; length={safe_len}"
        )

    def retranslate_ui(self):
        self.refresh_program_mode_header()
        self.undo_router.retranslate_ui()
        self.history_navigator_widget.retranslate_ui()
        MenuBuilder.retranslate(self)
        tools_panel = getattr(self, "tools_panel", None)
        if tools_panel is not None:
            tools_panel.retranslate_ui()
        if self.tools_dock:
            self.tools_dock.setWindowTitle(self.tr("Инструменты"))
        if self.info_dock:
            self.info_dock.setWindowTitle(self.tr("Информация"))
        if self.capture_dock:
            self.capture_dock.setWindowTitle(self.tr("Работа с изображениями"))
        action_cv_review_dock = getattr(self, "action_cv_review_dock", None)
        if action_cv_review_dock:
            action_cv_review_dock.setWindowTitle(self.tr("Разметка"))
        retranslate_capture_tabs(self)
        pixel_status = getattr(self, "pixel_status_widget", None)
        if pixel_status is not None:
            pixel_status.retranslate_ui()
        inspection_panel = getattr(self, "image_inspection_panel", None)
        if inspection_panel is not None:
            inspection_panel.retranslate_ui()
        presentation_stack = getattr(self, "presentation_processing_stack", None)
        if presentation_stack is not None:
            presentation_stack.retranslate_ui()
        info_panel = getattr(self, "info_panel_widget", None)
        if info_panel is not None and hasattr(info_panel, "retranslate_ui"):
            info_panel.retranslate_ui()
        if hasattr(self, "action_cv_review_widget") and hasattr(
            self.action_cv_review_widget, "retranslate_ui"
        ):
            try:
                self.action_cv_review_widget.retranslate_ui()
            except Exception:
                pass

        for timeline in tuple(getattr(self, "_routed_timeline_widgets", ())):
            retranslate = getattr(timeline, "retranslate_ui", None)
            if callable(retranslate):
                retranslate()

        # Recreate or update the menus and actions
        if hasattr(self, "ui_manager") and self.ui_manager:
            self.ui_manager.retranslate_ui()

        # Update other elements, if there are any
        # For example, messages in QMessageBox
        # This code will have to be called where dialogs are created
        # QMessageBox.critical(self, self.tr("Directory creation error"),
        #                              self.tr("Failed to create the session data directory: {}\n{}").format(dir_path, e))

    def _ensure_dir(self, dir_path: str):
        """Makes sure the directory exists and creates it if necessary."""
        if not os.path.exists(dir_path):
            try:
                os.makedirs(dir_path)
                logger.info(f"Directory created: {dir_path}")
            except OSError as e:
                logger.error(f"Failed to create directory {dir_path}: {e}")
                notifications.critical(
                    self,
                    self.tr("Ошибка создания директории"),
                    self.tr(
                        "Не удалось создать директорию для данных сессии: {}\n{}"
                    ).format(dir_path, e),
                )

    def show_selector_settings_dialog(self):
        """Opens the element selector settings dialog."""
        try:
            dialog = SelectorSettingsDialog(
                settings_manager=self.settings_manager, active_element_selector=self
            )
            from ui_common.non_blocking_dialogs import show_non_blocking_dialog

            show_non_blocking_dialog(dialog, owner=self)
        except Exception as e:
            logger.error(f"Failed to open the selector settings dialog: {e}")

    def apply_magnifier_settings(self, payload: Mapping[str, object]) -> None:
        """Apply the complete persisted magnifier preference payload live."""

        if not isinstance(payload, Mapping):
            raise TypeError("Magnifier settings payload must be a mapping")
        enabled = payload["enabled"]
        if not isinstance(enabled, bool):
            raise ValueError("magnifier.enabled must be bool")
        zoom_settings = MagnifierZoomSettings(
            relative_zoom=payload["relative_zoom"],
            static_zoom_enabled=payload["static_zoom_enabled"],
            static_zoom_factor=payload["static_zoom_factor"],
        )
        self.image_inspection_panel.magnifier_view.set_zoom_settings(zoom_settings)
        if self.ui_manager.is_magnifier_visible() != enabled:
            self.ui_manager.toggle_magnifier(enabled, persist=False)

    def open_runtime_dependencies_settings(self, component_id: str = "") -> None:
        callback = self.on_runtime_dependencies_requested_callback
        if callable(callback):
            callback(str(component_id or "ml.runtime"))

    def open_related_settings(self, section: str) -> None:
        """Open a page of the main settings window; a standalone Selector has none to open."""
        callback = self.on_related_settings_requested_callback
        if callable(callback):
            callback(str(section))
            return
        notifications.information(
            self,
            self.tr("Настройки Screph"),
            self.tr("Эта страница находится в окне настроек Screph. Запустите Screph из трея, чтобы открыть её."),
        )

    def init_ui(self):
        """Initializes the interface elements."""
        setup_tools_panel(self)
        self._setup_program_mode_header()
        self._setup_undo_history_header()
        setup_canvas_area(self)
        setup_info_panel_and_selection(self)
        from screen_selector.selector.ui.tools.panel_components.palette_settings import (
            CanvasPaletteSettingsAdapter,
        )

        self.tools_panel.canvas_palette_settings_adapter = (
            CanvasPaletteSettingsAdapter(self)
        )
        finalize_main_window_ui(self)
        from screen_selector.selector.integrations.feedback import install_selector_feedback
        from ui_common.agent_ui_hooks import agent_ui_hooks

        install_selector_feedback(self)
        agent_ui_hooks().follow_selector_project(self)

    def _setup_program_mode_header(self) -> None:
        menu_bar = self.menuBar()
        self.program_mode_toolbar = QToolBar(menu_bar)
        self.program_mode_toolbar.setObjectName("program_mode_header")
        self.program_mode_toolbar.setMovable(False)
        self.program_mode_toolbar.setFloatable(False)
        # Canvas controls are inserted later. Let the toolbar report their
        # required height to the menu corner instead of clipping taller rows.
        self.program_mode_toolbar.setStyleSheet(
            "QToolBar { padding: 1px 4px; spacing: 4px; "
            "border: 0; }"
        )

        from mode_plugins.qt_picker import ContextPicker
        self.program_mode_combo = ContextPicker(self.program_mode_toolbar)
        self.program_mode_combo.setObjectName("program_mode_header_combo")
        self.program_mode_combo.setFixedHeight(22)
        self.program_mode_combo.setMinimumWidth(150)
        self.program_mode_combo.setMaximumWidth(240)
        self.program_mode_combo.setStyleSheet(
            "QComboBox { padding: 0 5px; font-weight: 600; }"
        )
        self.program_mode_combo.currentIndexChanged.connect(
            self._on_program_mode_header_changed
        )
        self.program_mode_toolbar.addWidget(self.program_mode_combo)

        from ui_common.agents_stop import watch_stop_keys
        watch_stop_keys(self)
        from ui_common.agent_ui_hooks import agent_ui_hooks
        self.agents_button = agent_ui_hooks().install_agents_button(self.program_mode_toolbar)
        self.program_mode_toolbar.addWidget(self.agents_button)
        # The name of an agent-started instance arrives with its first MCP call.
        from ai_agent.external.activity import external_agent_activity
        external_agent_activity().changed.connect(self.refresh_window_title)

        from application_test_lab.context_help import DemoHelpButton
        self.overview_help_button = DemoHelpButton(
            "overview", self.settings_manager, self.program_mode_toolbar)
        self.program_mode_toolbar.addWidget(self.overview_help_button)
        menu_bar.setCornerWidget(
            self.program_mode_toolbar,
            Qt.Corner.TopRightCorner,
        )
        self.refresh_program_mode_header()

    def _setup_undo_history_header(self) -> None:
        """Create the single routed history surface before local panels."""

        self.project_undo_service = ProjectUndoService(
            project_generation=0,
            initially_clean=not self.unsaved_changes,
            parent=self,
        )
        self.undo_context_registry = UndoContextRegistry(
            project_generation=0,
            parent=self,
        )
        self.undo_router = UndoRouter(
            self.undo_context_registry,
            action_parent=self,
            parent=self,
        )
        self.undo_context_registry.register(
            self.project_undo_service.adapter,
            root_widget=self,
            project_fallback=True,
        )
        self.project_undo_service.clean_changed.connect(
            self._on_project_history_clean_changed
        )
        self.project_undo_service.history_replaced.connect(
            self._on_project_history_adapter_replaced
        )
        self.history_navigator_widget = HistoryNavigatorWidget(
            self.undo_context_registry,
            self.undo_router,
            parent=self.program_mode_toolbar,
        )
        mode_action = next(
            (
                action
                for action in self.program_mode_toolbar.actions()
                if self.program_mode_toolbar.widgetForAction(action)
                is self.program_mode_combo
            ),
            None,
        )
        if mode_action is None:
            self.program_mode_toolbar.addWidget(self.history_navigator_widget)
        else:
            self.program_mode_toolbar.insertWidget(
                mode_action,
                self.history_navigator_widget,
            )

    def _on_project_history_adapter_replaced(self, adapter) -> None:
        registry = getattr(self, "undo_context_registry", None)
        if registry is None:
            return
        if adapter.key.project_generation != registry.project_generation:
            return
        registry.register(adapter, root_widget=self, project_fallback=True)

    @property
    def unsaved_changes(self) -> bool:
        return self._unsaved_changes

    @unsaved_changes.setter
    def unsaved_changes(self, value: bool) -> None:
        # Several owners report dirtiness; project_state tells the surfaces.
        changed = value != getattr(self, "_unsaved_changes", None)
        self._unsaved_changes = bool(value)
        if changed:
            self.project_state.refresh()
        else:  # Loading reports a clean project although its name is new.
            self.project_state.refresh_soon()

    def _on_project_history_clean_changed(self, clean: bool) -> None:
        self.unsaved_changes = not clean

    def _reset_undo_history_for_current_project(
        self,
        *,
        initially_clean: bool,
    ) -> None:
        canvas = getattr(self, "canvas_controller", None)
        generation = int(getattr(canvas, "_project_generation", 0))
        self.undo_context_registry.reset_for_project_generation(generation)
        self.project_undo_service.reset_for_document(
            generation,
            initially_clean=initially_clean,
        )
        self._register_history_for_current_project()

    def _register_history_for_current_project(self) -> None:
        """Bind derived history projections after a document is accepted."""
        canvas = self.canvas_controller
        generation = canvas._project_generation
        temporal_owner = getattr(self, "temporal_markup_project_owner", None)
        if temporal_owner is not None:
            project_path = str(
                getattr(canvas, "current_project_file_path", "") or ""
            ).strip()
            if project_path:
                temporal_owner.resolve(
                    project_path,
                    project_generation=generation,
                    project_history=self.project_undo_service,
                )
            else:
                temporal_owner.clear()
        self._register_measurement_history()
        self._register_main_cv_history()
        self._register_action_cv_history()
        for host in tuple(getattr(self, "_routed_method_flow_hosts", ())):
            self._register_method_flow_history(host)
        for timeline in tuple(getattr(self, "_routed_timeline_widgets", ())):
            self._register_timeline_history(
                timeline,
                owner_id=getattr(timeline, "_history_owner_id", "timeline"),
            )
        for panel in tuple(getattr(self, "_routed_presentation_panels", ())):
            self._register_presentation_history(
                panel,
                presentation_id=getattr(
                    panel,
                    "_history_presentation_id",
                    "presentation",
                ),
                reset_history=True,
            )

    def _register_measurement_history(self, *_args) -> None:
        controller = getattr(self, "image_analysis_controller", None)
        root_widget = getattr(self, "image_analysis_widget", None)
        registry = getattr(self, "undo_context_registry", None)
        if controller is None or root_widget is None or registry is None:
            return
        previous = getattr(self, "measurement_history_adapter", None)
        was_active = bool(previous is not None and registry.active_key == previous.key)
        if previous is not None:
            registry.unregister(previous.key)
            previous.dispose()
        context = controller.history_context()
        pane_id = str(context.get("pane_id") or "primary")
        source_ref = str(context.get("source_ref") or "unbound")
        frame_ref = str(context.get("frame_ref") or "")
        sampled_layer = str(context.get("sampled_layer") or "material:source")
        material_revision = str(context.get("material_revision") or "0")
        fingerprint = "|".join(
            (
                pane_id,
                source_ref,
                frame_ref,
                sampled_layer,
                material_revision,
            )
        )
        adapter = QUndoStackHistoryAdapter(
            controller.undo_stack,
            key=HistoryKey(
                owner_kind="measurements",
                owner_instance_id=pane_id,
                project_generation=registry.project_generation,
                context_fingerprint=fingerprint,
            ),
            context_label=HistoryText.translated(
                "MainWindow",
                QT_TRANSLATE_NOOP("MainWindow", "Измерения · {pane}"),
                pane=pane_id,
            ),
        )
        registry.register(adapter, root_widget=root_widget)
        if was_active:
            registry.activate(adapter.key, reason="measurement-context")
        self.measurement_history_adapter = adapter

    def _move_measurement_history_previous(self) -> None:
        adapter = getattr(self, "measurement_history_adapter", None)
        if adapter is not None:
            self.undo_router.move_previous(key=adapter.key)

    def _move_measurement_history_next(self) -> None:
        adapter = getattr(self, "measurement_history_adapter", None)
        if adapter is not None:
            self.undo_router.move_next(key=adapter.key)

    def _register_main_cv_history(self, *_args) -> None:
        panel = getattr(self, "cv_panel_widget", None)
        manager = getattr(panel, "_history_manager", None)
        registry = getattr(self, "undo_context_registry", None)
        if panel is None or manager is None or registry is None:
            return
        connected_manager = getattr(self, "_routed_cv_history_manager", None)
        if connected_manager is not manager:
            if connected_manager is not None:
                try:
                    connected_manager.history_changed.disconnect(
                        self._register_main_cv_history
                    )
                except (RuntimeError, TypeError):
                    pass
            manager.history_changed.connect(self._register_main_cv_history)
            self._routed_cv_history_manager = manager
        context = manager.active_context
        previous = getattr(self, "main_cv_history_adapter", None)
        if (
            previous is not None
            and previous.key.project_generation == registry.project_generation
            and previous.key.context_fingerprint == context.stable_key
        ):
            return
        was_active = bool(previous is not None and registry.active_key == previous.key)
        if previous is not None:
            registry.unregister(previous.key)
            previous.dispose()
        owner_id = str(
            getattr(getattr(panel, "execution_context", None), "owner_id", "")
            or "main-roi"
        )
        subject = context.element_id or HistoryText.translated(
            "MainWindow",
            QT_TRANSLATE_NOOP("MainWindow", "без выделения"),
        )
        adapter = CVHistoryAdapter(
            manager,
            context=context,
            key=HistoryKey(
                owner_kind="cv",
                owner_instance_id=owner_id,
                project_generation=registry.project_generation,
                context_fingerprint=context.stable_key,
            ),
            context_label=HistoryText.translated(
                "MainWindow",
                "CV · {subject}",
                subject=subject,
            ),
            parent=panel,
        )
        registry.register(adapter, root_widget=panel)
        if was_active:
            registry.activate(adapter.key, reason="cv-context")
        panel._unified_history_adapter = adapter
        self.main_cv_history_adapter = adapter

    def _register_action_cv_history(self, *_args) -> None:
        """Expose completed Action CV checkpoints as one local history."""

        panel = getattr(self, "action_cv_review_widget", None)
        registry = getattr(self, "undo_context_registry", None)
        if panel is None or registry is None:
            return
        recording_dir = getattr(panel, "_recording_dir", None)
        owner_id = str(recording_dir or "unbound-action-cv")
        previous = getattr(self, "action_cv_history_adapter", None)
        was_active = bool(
            previous is not None
            and registry.active_key == previous.key
        )
        if (
            previous is not None
            and previous.key.project_generation == registry.project_generation
            and previous.key.context_fingerprint == owner_id
        ):
            # ActionCvCheckpointHistoryAdapter is connected directly to the
            # panel signal.  Re-emitting here notified the navigator twice for
            # every checkpoint update.
            return
        if previous is not None:
            registry.unregister(previous.key)
            previous.dispose()
        adapter = ActionCvCheckpointHistoryAdapter(
            panel,
            key=HistoryKey(
                owner_kind="action-cv-checkpoints",
                owner_instance_id=owner_id,
                project_generation=registry.project_generation,
                context_fingerprint=owner_id,
            ),
            context_label=HistoryText.translated(
                "MainWindow",
                "Action CV · {session}",
                session=owner_id,
            ),
            parent=panel,
        )
        registry.register(adapter, root_widget=panel)
        if was_active:
            registry.activate(adapter.key, reason="action-cv-session")
        self.action_cv_history_adapter = adapter

    def _register_method_flow_history(self, host) -> None:
        registry = getattr(self, "undo_context_registry", None)
        history = getattr(host, "_history", None)
        if registry is None or history is None:
            return
        hosts = getattr(self, "_routed_method_flow_hosts", None)
        if hosts is None:
            hosts = weakref.WeakSet()
            self._routed_method_flow_hosts = hosts
        hosts.add(host)
        previous = getattr(host, "_unified_history_adapter", None)
        was_active = bool(previous is not None and registry.active_key == previous.key)
        if previous is not None:
            registry.unregister(previous.key)
            previous.dispose()
        panel = getattr(host, "_panel", None)
        owner_id = str(
            getattr(getattr(panel, "execution_context", None), "owner_id", "")
            or "main-roi"
        )
        adapter = MethodFlowHistoryAdapter(
            history,
            restore_callback=host._apply_history_snapshot,
            restore_entry_callback=host._restore_history_entry,
            key=HistoryKey(
                owner_kind="method-flow",
                owner_instance_id=owner_id,
                project_generation=registry.project_generation,
                context_fingerprint=owner_id,
            ),
            context_label=HistoryText.translated(
                "MainWindow",
                QT_TRANSLATE_NOOP("MainWindow", "Граф обработки · {owner}"),
                owner=owner_id,
            ),
            parent=host,
        )
        registry.register(adapter, root_widget=host)
        if was_active:
            registry.activate(adapter.key, reason="method-flow-context")
        host._unified_history_adapter = adapter

    def _register_timeline_history(self, widget, *, owner_id: str) -> None:
        widgets = getattr(self, "_routed_timeline_widgets", None)
        if widgets is None:
            widgets = weakref.WeakSet()
            self._routed_timeline_widgets = widgets
        widgets.add(widget)

        registry = getattr(self, "undo_context_registry", None)
        controller = getattr(widget, "_selection_controller", None)
        coordinator = getattr(widget, "_selection_coordinator", None)
        if registry is None or controller is None or coordinator is None:
            return
        normalized_owner = str(owner_id or "timeline")
        widget._history_owner_id = normalized_owner
        previous = getattr(widget, "_unified_history_adapter", None)
        was_active = bool(previous is not None and registry.active_key == previous.key)
        service = getattr(widget, "timeline_history_service", None)
        project_service = getattr(self, "project_undo_service", None)
        if previous is not None and previous is not getattr(project_service, "adapter", None):
            registry.unregister(previous.key)
            previous.dispose()
        if service is project_service and service is not None:
            # Montage and interval changes are one chronological project history.
            # Focus falls through to the already registered project adapter.
            widget._unified_history_adapter = service.adapter
            for shortcut in getattr(widget, "_selection_shortcuts", ()):
                if shortcut.key().toString() in {"Ctrl+Z", "Ctrl+Y", "Ctrl+Shift+Z"}:
                    shortcut.setEnabled(False)
            if was_active:
                registry.activate_project(reason="timeline-context")
            return
        adapter = TimelineHistoryAdapter(
            controller,
            restore_callback=coordinator.apply_history_navigation_snapshot,
            key=HistoryKey(
                owner_kind="timeline-selection",
                owner_instance_id=normalized_owner,
                project_generation=registry.project_generation,
                context_fingerprint=normalized_owner,
            ),
            context_label=HistoryText.translated(
                "MainWindow",
                QT_TRANSLATE_NOOP("MainWindow", "Интервалы · {owner}"),
                owner=normalized_owner,
            ),
            parent=widget,
        )
        registry.register(adapter, root_widget=widget)
        if was_active:
            registry.activate(adapter.key, reason="timeline-context")
        widget._unified_history_adapter = adapter
        blocked_sequences = {
            sequence.toString()
            for standard in (
                QKeySequence.StandardKey.Undo,
                QKeySequence.StandardKey.Redo,
            )
            for sequence in QKeySequence.keyBindings(standard)
        }
        blocked_sequences.add(QKeySequence("Ctrl+Shift+Z").toString())
        for shortcut in getattr(widget, "_selection_shortcuts", ()):
            if shortcut.key().toString() in blocked_sequences:
                shortcut.setEnabled(False)

    def _register_presentation_history(
        self,
        panel,
        *,
        presentation_id: str,
        reset_history: bool = False,
    ) -> bool:
        """Attach optional local history without affecting editor lifecycle."""

        try:
            return self._register_presentation_history_unchecked(
                panel,
                presentation_id=presentation_id,
                reset_history=reset_history,
            )
        except Exception:
            logger.exception(
                "Presentation history unavailable; keeping CV editor usable: "
                "presentation=%s reset=%s",
                presentation_id,
                reset_history,
            )
            return False

    def _register_presentation_history_unchecked(
        self,
        panel,
        *,
        presentation_id: str,
        reset_history: bool = False,
    ) -> bool:
        panels = getattr(self, "_routed_presentation_panels", None)
        if not isValid(panel):
            if panels is not None:
                panels.discard(panel)
            return False
        registry = getattr(self, "undo_context_registry", None)
        snapshot_getter = getattr(panel, "presentation_local_state_snapshot", None)
        restore = getattr(panel, "restore_presentation_local_state", None)
        if registry is None or not callable(snapshot_getter) or not callable(restore):
            return False
        if panels is None:
            panels = weakref.WeakSet()
            self._routed_presentation_panels = panels
        if panel not in panels:
            panels.add(panel)
            panel_ref = weakref.ref(panel)

            def forget_panel(*_args):
                previous = panel_ref()
                if previous is not None:
                    panels.discard(previous)

            panel.destroyed.connect(forget_panel)
        normalized_id = str(presentation_id or "presentation")
        panel._history_presentation_id = normalized_id
        previous = getattr(panel, "_unified_history_adapter", None)
        was_active = bool(previous is not None and registry.active_key == previous.key)
        if previous is not None:
            registry.unregister(previous.key)
            previous.dispose()
        store = getattr(panel, "_presentation_snapshot_history", None)
        if store is None:
            store = SnapshotHistoryStore(
                snapshot_getter(),
                initial_label=HistoryText.translated(
                    "MainWindow",
                    QT_TRANSLATE_NOOP("MainWindow", "Исходные параметры представления"),
                ),
                parent=panel,
            )
            panel._presentation_snapshot_history = store
        elif reset_history:
            store.reset(
                snapshot_getter(),
                label=HistoryText.translated(
                    "MainWindow",
                    QT_TRANSLATE_NOOP("MainWindow", "Параметры нового проекта"),
                ),
            )
        adapter = SnapshotHistoryAdapter(
            store,
            restore_callback=restore,
            key=HistoryKey(
                owner_kind="presentation-processing",
                owner_instance_id=normalized_id,
                project_generation=registry.project_generation,
                context_fingerprint=normalized_id,
            ),
            context_label=HistoryText.translated(
                "MainWindow",
                QT_TRANSLATE_NOOP("MainWindow", "Представление · {name}"),
                name=normalized_id,
            ),
            impact_summary=HistoryText.translated(
                "MainWindow",
                QT_TRANSLATE_NOOP("MainWindow", "Параметры и pipeline обработки"),
            ),
            parent=panel,
        )
        registry.register(adapter, root_widget=panel)
        if was_active:
            registry.activate(adapter.key, reason="presentation-context")
        panel._unified_history_adapter = adapter
        return True

    def refresh_window_title(self) -> None:
        """Project with its mark, program, mode, who started this process, when, PID."""
        from ai_agent.external.window_titles import process_window_title
        from screen_selector.selector.application.project_state import titled_name

        mode_label = getattr(self, "_window_title_mode_label", None)
        if mode_label is None:
            return  # The mode header publishes the first title.
        program = self.tr("Screph Selector — {mode}").format(mode=mode_label)
        # The project goes first: a taskbar button shows only the beginning.
        project = titled_name(self.project_state.state)
        self.setWindowTitle(process_window_title(
            f"{project} — {program}" if project else program
        ))

    def refresh_program_mode_header(self) -> None:
        service = getattr(self, "program_mode_transition_service", None)
        publish = getattr(service, "publish_current_state", None)
        try:
            state = publish() if callable(publish) else None
            current_mode = parse_program_mode(
                getattr(state, "effective_mode", "")
            )
        except Exception:
            logger.exception("Program mode header cannot resolve current mode")
            current_mode = None
            mode_label = self.tr("Режим недоступен")
        else:
            mode_label = self.program_mode_combo.state_label(state)
        self._window_title_mode_label = mode_label
        self.refresh_window_title()
        combo = getattr(self, "program_mode_combo", None)
        if combo is not None:
            combo.blockSignals(True)
            try:
                combo.retranslate_ui()
                combo.apply_state(state)
            finally:
                combo.blockSignals(False)
            combo.setToolTip(
                self.tr(
                    "Режим программы: переключает CV-инструменты, разметку "
                    "и рабочую среду проекта."
                )
            )
            combo.setAccessibleName(self.tr("Режим программы"))

    def _on_program_mode_header_changed(self, index: int) -> None:
        combo = self.program_mode_combo
        requested_mode = combo.itemData(index)
        if not requested_mode:
            logger.error("Program mode header emitted an empty mode")
            self.refresh_program_mode_header()
            return
        try:
            result = combo.request_transition(index, self.transition_program_mode)
        except Exception as exc:
            logger.exception(
                "Program mode header transition raised requested=%s",
                requested_mode,
            )
            self.refresh_program_mode_header()
            notifications.critical(
                self,
                self.tr("Ошибка режима программы"),
                self.tr("Не удалось переключить режим программы.\n{error}").format(
                    error=str(exc)
                ),
            )
            return
        if not getattr(result, "ok", False):
            error = str(getattr(result, "error", "") or "unknown_error")
            logger.error(
                "Program mode header transition failed requested=%s error=%s",
                requested_mode,
                error,
            )
            self.refresh_program_mode_header()
            notifications.critical(
                self,
                self.tr("Ошибка режима программы"),
                self.tr("Не удалось переключить режим программы.\n{error}").format(
                    error=error
                ),
            )
            return
        self.refresh_program_mode_header()

    def _on_tooltips_toggled(self, checked: bool):
        try:
            self.tooltip_manager.set_enabled(bool(checked))
        except Exception:
            pass

    def mark_dirty(self):
        self.project_actions.mark_dirty()

    def mark_clean(self):
        self.project_actions.mark_clean()

    def refresh_project_identity(self) -> None:
        """The Canvas now holds another project path or name."""
        self.project_state.refresh()
        self._sync_capture_project_context()

    def _sync_capture_project_context(self) -> None:
        self._sync_capture_widget_project_context()
        canvas_controller = self.canvas_controller
        index_service = getattr(
            self,
            "frame_bound_image_series_index_service",
            None,
        )
        if index_service is not None:
            index_service.set_project_file_path(
                getattr(canvas_controller, "current_project_file_path", None)
            )

    def _sync_capture_widget_project_context(self) -> None:
        capture_widget = getattr(self, "screen_capture_widget", None)
        canvas_controller = getattr(self, "canvas_controller", None)
        setter = (
            getattr(capture_widget, "set_active_project_context", None)
            if capture_widget is not None
            else None
        )
        if not callable(setter) or canvas_controller is None:
            return
        setter(
            getattr(canvas_controller, "current_project_file_path", None),
            getattr(canvas_controller, "current_project_name", None),
        )

    def ensure_capture_ui(self, *, show: bool = False):
        return ensure_capture_ui_shell(self, show=show)

    def workspace_section_availability(self):
        from .application.workspace_navigation import workspace_section_availability
        return workspace_section_availability(self)

    def open_workspace_section(self, section: str) -> None:
        from .application.workspace_navigation import open_workspace_section
        open_workspace_section(self, section)

    def recording_state(self) -> RecordingState:
        capture = getattr(self, "screen_capture_widget", None)
        if capture is None:
            return RecordingState.UNAVAILABLE
        snapshot = getattr(capture, "recording_state", None)
        if not callable(snapshot):
            return RecordingState.UNAVAILABLE
        try:
            return RecordingState(snapshot())
        except Exception:
            logger.exception("Selector recording state is unavailable")
            return RecordingState.UNAVAILABLE

    def toggle_capture_recording(self) -> RecordingControlResult:
        capture = getattr(self, "screen_capture_widget", None)
        state = self.recording_state()
        if capture is None or state is RecordingState.UNAVAILABLE:
            error = "selector_recording_control_unavailable"
            logger.error(error)
            return RecordingControlResult(False, "failed", state, error)

        if state in {RecordingState.STARTING, RecordingState.STOPPING}:
            return RecordingControlResult(True, "unchanged", state)

        if state is RecordingState.PAUSED:
            method_name, status, expected = (
                "resume_recording",
                "resumed",
                RecordingState.RECORDING,
            )
        elif state is RecordingState.RECORDING:
            method_name, status, expected = (
                "pause_recording",
                "paused",
                RecordingState.PAUSED,
            )
        else:
            method_name, status, expected = (
                "start_recording",
                "started",
                RecordingState.RECORDING,
            )

        action = getattr(capture, method_name, None)
        if not callable(action):
            error = f"selector_recording_method_missing:{method_name}"
            logger.error(error)
            return RecordingControlResult(False, "failed", state, error)
        try:
            accepted = bool(action())
            effective = self.recording_state()
        except Exception as exc:
            logger.exception("Selector recording control failed: %s", method_name)
            return RecordingControlResult(
                False,
                "failed",
                self.recording_state(),
                f"selector_recording_action_failed:{type(exc).__name__}: {exc}",
            )
        valid_states = {expected}
        if method_name == "start_recording":
            valid_states.add(RecordingState.STARTING)
        if not accepted or effective not in valid_states:
            error = (
                f"selector_recording_transition_rejected:{method_name}:"
                f"accepted={accepted}:effective={effective.value}"
            )
            logger.error(error)
            return RecordingControlResult(False, "failed", effective, error)
        if effective is RecordingState.STARTING:
            status = "starting"
        return RecordingControlResult(True, status, effective)

    def stop_capture_recording(self) -> RecordingControlResult:
        capture = getattr(self, "screen_capture_widget", None)
        state = self.recording_state()
        if state is RecordingState.IDLE:
            return RecordingControlResult(True, "unchanged", state)
        if state is RecordingState.STOPPING:
            return RecordingControlResult(True, "unchanged", state)
        if capture is None or state is RecordingState.UNAVAILABLE:
            error = "selector_recording_control_unavailable"
            logger.error(error)
            return RecordingControlResult(False, "failed", state, error)
        stop = getattr(capture, "stop_recording", None)
        if not callable(stop):
            error = "selector_recording_method_missing:stop_recording"
            logger.error(error)
            return RecordingControlResult(False, "failed", state, error)
        try:
            accepted = bool(stop())
            effective = self.recording_state()
        except Exception as exc:
            logger.exception("Selector recording stop failed")
            return RecordingControlResult(
                False,
                "failed",
                self.recording_state(),
                f"selector_recording_stop_failed:{type(exc).__name__}: {exc}",
            )
        if not accepted or effective not in {
            RecordingState.IDLE, RecordingState.STOPPING, RecordingState.UNAVAILABLE,
        }:
            error = (
                "selector_recording_stop_rejected:"
                f"accepted={accepted}:effective={effective.value}"
            )
            logger.error(error)
            return RecordingControlResult(False, "failed", effective, error)
        status = "stopping" if effective is RecordingState.STOPPING else "stopped"
        return RecordingControlResult(True, status, effective)

    def has_unsaved_project_changes(self) -> bool:
        return bool(self.unsaved_changes) or self.project_state.has_unwritten_frames()

    def save_project_for_update(self) -> bool:
        self.handle_save_project()
        return not self.has_unsaved_project_changes()

    def close_for_update(self) -> bool:
        self._closing_for_update = True
        try:
            if self.isVisible() and not self.close():
                self._closing_for_update = False
                return False
            return True
        except Exception:
            self._closing_for_update = False
            raise

    def keyPressEvent(self, event):
        """Handles key presses for the whole window."""
        if not handle_key_press(self, event):
            super().keyPressEvent(event)

    def set_mode(self, mode_str: str):
        """Sets the operating mode in CanvasController."""
        feature_kind = feature_kind_for_interaction_mode(mode_str)
        if feature_kind and not feature_interaction_mode_allowed(
            self,
            mode_str,
            context="SelectorMainWindow.set_mode",
        ):
            profile = feature_profile_for_owner(
                self,
                context="SelectorMainWindow.set_mode.profile",
            )
            message = self.tr(
                "Режим признака '{mode}' недоступен для режима селектора "
                "'{selector_mode}'."
            ).format(mode=mode_str, selector_mode=profile.mode.value)
            logger.error(
                "MainWindow: feature mode blocked by selector mode profile "
                "mode=%s feature_kind=%s selector_mode=%s",
                mode_str,
                feature_kind,
                profile.mode.value,
            )
            self.update_status_bar(message)
            return
        try:
            if (
                is_creation_interaction_mode(mode_str)
                and hasattr(self, "cv_panel_widget")
                and hasattr(self.cv_panel_widget, "apply_or_save_if_dirty")
            ):
                self.cv_panel_widget.apply_or_save_if_dirty(self)
        except Exception:
            pass
        self.ui_manager.auto_finalize_if_pending()
        if self.canvas_controller:
            self.canvas_controller.set_mode(mode_str)
            self.update_status_bar(mode_status_message(mode_str, click_create=self.canvas_controller.click_create))

    def transition_selector_mode(self, mode: object):
        return self.mode_transition_service.transition(mode)

    def transition_program_mode(self, mode: object, **context):
        return self.program_mode_transition_service.transition(mode, **context)

    def on_voice_annotation_requested_on_canvas(self, element_id: str):
        """Slot for a special signal: launching the voice annotation widget.
        element_id is passed for logging; the selected target is already set.
        """
        if (
            is_simplified_mode(self.settings_manager)
            or not voice_annotation_autostart_enabled(self.settings_manager)
        ):
            logger.debug(
                "MainWindow: automatic voice annotation is disabled; "
                "request for target %s skipped",
                element_id,
            )
            return
        logger.debug(
            f"MainWindow: Voice annotation launch requested for target {element_id}"
        )
        try:
            self.ui_manager.start_voice_annotation(
                preferred_element_id=element_id, defer_ms=0
            )
        except Exception as e:
            logger.warning(f"Launching voice annotation from canvas failed: {e}")

    def on_element_double_clicked(self, element_id: str):
        """Handles a double click on an element."""
        logger.info(f"Double click on element {element_id}. Element ID: {element_id}")
        pass

    def statusBar(self):
        """Its place is the header row, see ``CanvasAuthoringStatusBar``: a row of its own would lift the whole window."""
        if self._messages is None:
            self._messages = HeaderMessages(self)
        return self._messages

    def update_status_bar(self, message: str):
        """Updates the message in the status bar."""
        self.statusBar().showMessage(message)

    # Canvas zoom control methods
    def zoom_in(self) -> float:
        return self.view_transform.zoom_in()

    def zoom_out(self) -> float:
        return self.view_transform.zoom_out()

    def reset_zoom(self) -> float:
        return self.view_transform.reset_zoom()

    def fit_zoom(self):
        return self.view_transform.fit_to_viewport()

    def set_pixel_grid_enabled(self, enabled: bool):
        hub = getattr(getattr(self, "canvas_controller", None), "projection_hub", None)
        publisher = getattr(hub, "publish_view_option", None)
        if callable(publisher):
            publisher("pixel_grid_enabled", bool(enabled))
        elif hasattr(self, "canvas_view") and self.canvas_view:
            self.canvas_view.set_pixel_grid_enabled(bool(enabled))
        inspection_panel = getattr(self, "image_inspection_panel", None)
        if inspection_panel is not None:
            grid_button = inspection_panel.grid_button
            if grid_button.isChecked() != bool(enabled):
                grid_button.blockSignals(True)
                grid_button.setChecked(bool(enabled))
                grid_button.blockSignals(False)
        action = getattr(self, "pixel_grid_action", None)
        if action is not None and action.isChecked() != bool(enabled):
            action.setChecked(bool(enabled))

    def zoom_in_at(self, widget_pos: QPointF) -> float:
        return self.view_transform.zoom_in_at(widget_pos)

    def zoom_out_at(self, widget_pos: QPointF) -> float:
        return self.view_transform.zoom_out_at(widget_pos)

    def wheel_zoom_at(self, widget_pos: QPointF, angle_delta: float) -> float:
        return self.view_transform.wheel_zoom_at(widget_pos, angle_delta)

    def smooth_wheel_zoom_at(self, widget_pos: QPointF, angle_delta: float, pixel_delta: float = 0.0) -> float:
        return self.view_transform.smooth_wheel_zoom_at(widget_pos, angle_delta, pixel_delta)

    def reset_panels_and_managers(self):
        reset_panels_and_managers(self)

    def open_project(self):
        """Opens a project through Project Manager."""
        logger.info("Opening a project through Project Manager.")
        self.action_handler.load_elements()

    def update_ui(self):
        refresh_ui(self)

    def event(self, event):
        event_type = event.type()
        if event_type == QEvent.Type.WindowActivate:
            # The day may have changed, or the project file been moved meanwhile.
            self.project_state.refresh_soon()
            self.project_state.check_record()
        if event_type in (QEvent.Type.Show, QEvent.Type.WindowActivate):
            active = QApplication.activeWindow()
            active_type = (
                f"{type(active).__module__}.{type(active).__name__}"
                if active is not None else "none"
            )
            logger.info(
                "Selector window event: type=%s visible=%s minimized=%s "
                "active_window=%s",
                event_type.name,
                self.isVisible(),
                self.isMinimized(),
                active_type,
            )
        return super().event(event)

    def closeEvent(self, event: QCloseEvent):
        """Handles the window close event."""
        handle_close_event(self, event)

    def disconnect_voice_annotation_signals(self):
        self.voice_binder.disconnect()

    def mark_dirty_from_canvas(self):
        """Slot for the elements_changed signal from CanvasController."""
        # A history restore emits the same domain signals as a user mutation;
        # it must not create a new dirty transition or command.
        canvas_controller = getattr(self, "canvas_controller", None)
        if bool(getattr(canvas_controller, "_history_replaying", False)):
            return
        # With the project command gateway installed, canonical canvas
        # mutations are owned by the stack.  These broad signals are then UI
        # invalidations, not evidence of a second external mutation.  Legacy
        # hosts without the service retain the old dirty bridge.
        if getattr(self, "project_undo_service", None) is not None:
            return
        self.mark_dirty()

    def set_image_on_canvas(self, image_path: str) -> None:
        """Sets the image on Canvas."""

    def handle_save_project(self):
        self.action_handler.quick_save()

    def on_project_loaded(self):
        try:
            self.project_actions.on_project_loaded()
        except Exception as error:
            self.canvas_controller.data_manager.record_project_load_projection_warning(
                "project_actions", type(error).__name__
            )
            logger.exception("Project loaded, but project-action projection failed")

    def _sync_learning_after_project_load(self):
        try:
            self.learning_workspace.sync_project_context()
        except Exception as error:
            self.canvas_controller.data_manager.record_project_load_projection_warning(
                "learning", type(error).__name__
            )
            logger.exception("Project loaded, but Learning context synchronization failed")

    def toggle_full_screen_mode(self):
        if not hasattr(self, "window_mode_manager") or self.window_mode_manager is None:
            self.window_mode_manager = WindowModeManager()
        self.window_mode_manager.toggle_fullscreen(self)

    def _handle_project_data_loaded(self):
        try:
            MainWindow._refresh_loaded_project_projections(self)
        except Exception as error:
            # This signal only follows canonical acceptance. Keep its receipt
            # even when a derived history/tool/Capture projection cannot bind.
            self.canvas_controller.data_manager.record_project_load_projection_warning(
                "main_window", type(error).__name__
            )
            logger.exception("Project loaded, but a UI projection failed")

    def _refresh_loaded_project_projections(self):
        try:
            capture_controller = getattr(
                self,
                "frame_bound_series_capture_controller",
                None,
            )
            reset_capture_state = getattr(
                capture_controller,
                "reset_project_state",
                None,
            )
            if not callable(reset_capture_state) or not reset_capture_state():
                raise RuntimeError(
                    "Frame-bound capture state could not be reset before project load."
                )
            service = getattr(
                self,
                "frame_bound_image_series_index_service",
                None,
            )
            project_path = getattr(
                self.canvas_controller,
                "current_project_file_path",
                None,
            )
            if service is None:
                raise RuntimeError(
                    "Frame-bound image-series index service is unavailable."
                )
            if project_path:
                service.load(project_path)
            marker_refresher = getattr(
                getattr(self, "screen_capture_widget", None),
                "refresh_frame_bound_series_markers",
                None,
            )
            if callable(marker_refresher):
                marker_refresher()
            else:
                logger.error(
                    "Capture widget cannot refresh frame-bound markers after load."
                )
        except Exception as error:
            self.canvas_controller.data_manager.record_project_load_projection_warning(
                "frame_bound_index", type(error).__name__
            )
            logger.exception("Failed to load the frame capture index")
            show_non_blocking_message_box(
                self,
                icon=QMessageBox.Icon.Warning,
                title=self.tr("Ошибка загрузки захватов рамок"),
                text=self.tr(
                    "Не удалось загрузить привязки захватов рамок к кадрам. "
                    "Подробности записаны в лог."
                ),
            )
        # Revoke/reset the old write owner before fallible history/tool work.
        # Independent derived projections cannot skip the index transition.
        try:
            self._register_history_for_current_project()
        except Exception as error:
            self.canvas_controller.data_manager.record_project_load_projection_warning(
                "history_registration", type(error).__name__
            )
            logger.exception("Project loaded, but history registration failed")
        try:
            self._sync_capture_widget_project_context()
        except Exception as error:
            self.canvas_controller.data_manager.record_project_load_projection_warning(
                "capture_context", type(error).__name__
            )
            logger.exception("Project loaded, but Capture context synchronization failed")
        try:
            self.action_handler.refresh_save_profile_from_project()
        except Exception as error:
            self.canvas_controller.data_manager.record_project_load_projection_warning(
                "save_profile", type(error).__name__
            )
            logger.exception("Failed to update the save profile after loading the project")
        try:
            refresh_after_project_load(self)
        except Exception as error:
            self.canvas_controller.data_manager.record_project_load_projection_warning(
                "project_ui", type(error).__name__
            )
            logger.exception("Project loaded, but UI refresh failed")
        opening = getattr(self, "frame_service", None)
        starting = opening is not None and opening.startup_pending
        try:
            if not starting:
                restore_project_timeline_state(self)
        except Exception as error:
            self.canvas_controller.data_manager.record_project_load_projection_warning(
                "timeline", type(error).__name__
            )
            logger.exception(
                "Failed to load the project timeline state"
            )
            show_non_blocking_message_box(
                self,
                icon=QMessageBox.Icon.Warning,
                title=self.tr("Ошибка загрузки таймлайна проекта"),
                text=self.tr(
                    "Не удалось загрузить сохранённое состояние таймлайна проекта. "
                    "Подробности записаны в лог."
                ),
            )
        if not starting:
            self.project_state.frames_restored()

    def load_window_state(self):
        restore_window_state(self)

    def _on_dock_visibility_changed(self, dock_widget_name: str, visible: bool):
        """Called when the state of a dock widget changes."""
        # logger.debug(f"MainWindow: Dock widget visibility changed {dock_widget_name}: {visible}")
        # self.settings_manager.setValue(f"Window/{dock_widget_name}_visible", visible)
