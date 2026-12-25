from __future__ import annotations

from ui_common.compact_icons import set_compact_icon

from ui_common import notifications

import logging
import os
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Optional

import cv2
import numpy as np
from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtGui import QShortcut, QKeySequence
from PySide6.QtWidgets import (
    QMainWindow,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QGroupBox,
    QProgressBar,
    QSplitter,
    QDoubleSpinBox,
    QFormLayout,
    QFileDialog,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QCheckBox,
    QComboBox,
    QMessageBox,
    QScrollArea,
    QStackedWidget,
    QTextEdit,
)

from utils.app_paths import get_runtime_file
from automation_runtime.manager_gui.gui_automation.defaults import (
    DEFAULT_MATCH_THRESHOLD,
)
from screph_input.actuation import ActuationMode
from automation_runtime.manager_gui.gui_automation.project_validation import script_project_files
from automation_runtime.manager_gui.gui_automation.projects import validate_project
from ui_common.scroll_area import install_scroll_area_content_guard
from ui_common.application_shutdown import application_shutdown_barrier
from .config import get_project_root
from .runner import ScriptRunner
from .widgets import LogPanel

from .widgets import (
    PlaybackControlsWidget,
    LogToolbar,
    ScriptHistoryWidget,
    ZoomablePreviewWidget,
    OcrStatusWidget,
)
from ide_interaction.code_interaction import CodeInteractionManager
from ide_interaction.code_mode_settings import (
    CodeModeSettings,
    code_mode_settings_backend_or_default,
)
from runtime.dependencies import RuntimeDependencyService
from runtime.dependencies.probes import probe_python_environment
from runtime.control import (
    AckStatus,
    ControlCommandEnvelope,
    InProcessRuntimeControlClient,
    RuntimeControlError,
    RuntimeControlEvent,
    RuntimeSessionRef,
    RuntimeStateSnapshot,
)
from .control_backend import (
    CAPABILITY_VERSION,
    LAUNCH_READINESS_CAPABILITY,
    START_CAPABILITY,
    STOP_CAPABILITY,
    GuiAutomationControlBackend,
)

PROJECT_ROOT = get_project_root()


logger = logging.getLogger("automation_manager.window")


class AutomationManagerWindow(QMainWindow):
    _last_screen_origin: tuple[int, int] = (0, 0)  # screen point of the first frame pixel

    def __init__(
        self,
        initial_script_path: Optional[str] = None,
        settings_manager=None,
    ):
        super().__init__()
        logger.info("Window init initial_script_path=%s", initial_script_path)
        self.settings_manager = settings_manager
        self.runner: Optional[ScriptRunner] = None
        self._control_client: Optional[InProcessRuntimeControlClient] = None
        self._control_subscription = None
        self._control_session: Optional[RuntimeSessionRef] = None
        self._last_control_state: dict[str, object] = {}
        self._handled_terminal_run_id: Optional[str] = None
        self._last_screen_image: Optional[np.ndarray] = None
        self._stop_requested = False
        self._max_actions = 500
        self._status_state_key = "idle"
        self._code_mode_settings = CodeModeSettings()
        self._refreshing_code_controls = False
        self._code_settings_backend = code_mode_settings_backend_or_default(
            settings_manager,
            context="AutomationManagerWindow",
        )
        self._code_interaction_manager = CodeInteractionManager(
            settings_manager=self._code_settings_backend,
        )
        self._setup_ui(initial_script_path)
        self._setup_connections()
        self.retranslate_ui()
        self._on_launch_configuration_changed()
        application_shutdown_barrier().watch_tasks(self, self.active_task_descriptions)

    def active_task_descriptions(self) -> list[str]:
        if self.runner is not None and self.runner.is_running():
            return [self.tr("Выполнение автоматизации будет остановлено; приложение дождётся остановки процесса скрипта.")]
        return []

    def _setup_ui(self, initial_script_path: Optional[str] = None):
        self.setWindowTitle("")
        self.setMinimumSize(1100, 650)
        central = QWidget()
        self.setCentralWidget(central)
        main_layout = QHBoxLayout(central)

        # Left panel with scrolling
        left_scroll = QScrollArea()
        left_scroll.setWidgetResizable(True)
        left_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        left_scroll.setFrameShape(QScrollArea.Shape.NoFrame)

        left_panel = QWidget()
        left_layout = QVBoxLayout(left_panel)
        left_layout.setContentsMargins(0, 0, 0, 0)

        self.script_group = QGroupBox()
        script_layout = QVBoxLayout(self.script_group)

        # Script history
        self.script_history = ScriptHistoryWidget()
        script_layout.addWidget(self.script_history)
        self.feedback_header_host = self.script_history.layout()

        # Path and browse button
        path_row = QHBoxLayout()
        self.script_path_edit = QLineEdit()
        self.browse_btn = QPushButton()
        path_row.addWidget(self.script_path_edit)
        path_row.addWidget(self.browse_btn)
        script_layout.addLayout(path_row)

        left_layout.addWidget(self.script_group)

        if initial_script_path:
            self.script_path_edit.setText(str(Path(initial_script_path)))

        self.params_group = QGroupBox()
        params_layout = QFormLayout(self.params_group)
        self.threshold_spin = QDoubleSpinBox()
        self.threshold_spin.setRange(0.1, 1.0)
        self.threshold_spin.setSingleStep(0.05)
        self.threshold_spin.setValue(DEFAULT_MATCH_THRESHOLD)
        self.timeout_spin = QDoubleSpinBox()
        self.timeout_spin.setRange(1.0, 300.0)
        self.timeout_spin.setSingleStep(1.0)
        self.timeout_spin.setValue(30.0)
        self.interval_spin = QDoubleSpinBox()
        self.interval_spin.setRange(0.1, 5.0)
        self.interval_spin.setSingleStep(0.1)
        self.interval_spin.setValue(0.5)
        self.threshold_label = QLabel()
        self.timeout_label = QLabel()
        self.interval_label = QLabel()
        params_layout.addRow(self.threshold_label, self.threshold_spin)
        params_layout.addRow(self.timeout_label, self.timeout_spin)
        params_layout.addRow(self.interval_label, self.interval_spin)

        self.use_recording_checkbox = QCheckBox()
        self.recording_loop_checkbox = QCheckBox()
        self.recording_path_edit = QLineEdit()
        self.recording_file_btn = QPushButton()
        self.recording_dir_btn = QPushButton()
        recording_path_layout = QHBoxLayout()
        recording_path_layout.addWidget(self.recording_path_edit)
        recording_path_layout.addWidget(self.recording_file_btn)
        recording_path_layout.addWidget(self.recording_dir_btn)
        recording_path_widget = QWidget()
        recording_path_widget.setLayout(recording_path_layout)

        self.recording_source_label = QLabel()
        self.actuation_mode_label = QLabel()
        self.actuation_mode_combo = QComboBox()
        self.actuation_mode_combo.addItem("", ActuationMode.DISABLED.value)
        self.actuation_mode_combo.addItem("", ActuationMode.RECORD.value)
        self.actuation_mode_combo.addItem("", ActuationMode.LIVE.value)
        self.ocr_label = QLabel()
        params_layout.addRow(self.use_recording_checkbox)
        params_layout.addRow(self.recording_source_label, recording_path_widget)
        params_layout.addRow(self.recording_loop_checkbox)
        params_layout.addRow(
            self.actuation_mode_label,
            self.actuation_mode_combo,
        )
        self.actuation_readiness_title = QLabel()
        self.actuation_readiness_value = QLabel()
        self.actuation_readiness_value.setWordWrap(True)
        params_layout.addRow(
            self.actuation_readiness_title,
            self.actuation_readiness_value,
        )

        # OCR Status and language
        self.ocr_status = OcrStatusWidget()
        params_layout.addRow(self.ocr_label, self.ocr_status)

        left_layout.addWidget(self.params_group)

        # Playback controls
        self.playback_controls = PlaybackControlsWidget()
        left_layout.addWidget(self.playback_controls)

        self.control_group = QGroupBox()
        control_layout = QVBoxLayout(self.control_group)
        primary_controls_row = QHBoxLayout()
        integration_controls_row = QHBoxLayout()
        self.start_btn = QPushButton()
        self.stop_btn = QPushButton()
        self.stop_btn.setEnabled(False)
        self.code_mode_checkbox = QCheckBox()
        self.code_tool_btn = QPushButton()

        primary_controls_row.addWidget(self.start_btn)
        primary_controls_row.addWidget(self.stop_btn)
        primary_controls_row.addStretch(1)
        integration_controls_row.addWidget(self.code_mode_checkbox)
        integration_controls_row.addWidget(self.code_tool_btn)

        # Validation button
        self.validate_btn = QPushButton()
        integration_controls_row.addWidget(self.validate_btn)
        integration_controls_row.addStretch(1)
        control_layout.addLayout(primary_controls_row)
        control_layout.addLayout(integration_controls_row)

        left_layout.addWidget(self.control_group)

        self.progress_group = QGroupBox()
        progress_layout = QVBoxLayout(self.progress_group)
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.status_label = QLabel("")
        self.status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        progress_layout.addWidget(self.progress_bar)
        progress_layout.addWidget(self.status_label)
        left_layout.addWidget(self.progress_group)
        left_layout.addStretch()

        # Put the panel into the scroll area
        left_scroll.setWidget(left_panel)
        install_scroll_area_content_guard(left_scroll, left_panel)

        right_panel = QWidget()
        right_layout = QVBoxLayout(right_panel)
        right_layout.setContentsMargins(0, 0, 0, 0)

        self.preview_group = QGroupBox()
        preview_layout = QHBoxLayout(self.preview_group)

        template_layout = QVBoxLayout()
        self.template_label = QLabel("")

        # Stack for switching between image and text
        self.template_stack = QStackedWidget()
        self.template_preview = ZoomablePreviewWidget()
        self.text_search_edit = QTextEdit()
        self.text_search_edit.setReadOnly(True)
        self.text_search_edit.setPlaceholderText(self.tr("Здесь появится найденный текст."))
        self.template_stack.addWidget(self.template_preview)  # index 0
        self.template_stack.addWidget(self.text_search_edit)  # index 1

        template_layout.addWidget(self.template_label)
        template_layout.addWidget(self.template_stack)

        screen_layout = QVBoxLayout()
        self.screen_label = QLabel("")
        self.screen_preview = ZoomablePreviewWidget()
        screen_layout.addWidget(self.screen_label)
        screen_layout.addWidget(self.screen_preview)

        preview_layout.addLayout(template_layout)
        preview_layout.addLayout(screen_layout)
        right_layout.addWidget(self.preview_group)

        self.actions_group = QGroupBox()
        actions_layout = QVBoxLayout(self.actions_group)
        self.actions_list = QListWidget()
        actions_layout.addWidget(self.actions_list)
        right_layout.addWidget(self.actions_group)

        self.log_toolbar = LogToolbar()
        right_layout.addWidget(self.log_toolbar)

        self.log_panel = LogPanel()
        right_layout.addWidget(self.log_panel)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(left_scroll)  # Use a scroll area
        splitter.addWidget(right_panel)
        splitter.setSizes([350, 750])

        main_layout.addWidget(splitter)

    def _setup_connections(self):
        self.browse_btn.clicked.connect(self._on_browse_clicked)
        self.start_btn.clicked.connect(self._on_start_clicked)
        self.stop_btn.clicked.connect(self._on_stop_clicked)
        self.code_tool_btn.clicked.connect(self._on_code_tool_clicked)
        self.code_mode_checkbox.toggled.connect(self._on_code_mode_toggled)
        self.recording_file_btn.clicked.connect(self._on_recording_file_clicked)
        self.recording_dir_btn.clicked.connect(self._on_recording_dir_clicked)
        self.use_recording_checkbox.toggled.connect(self._on_recording_source_toggled)
        self.recording_loop_checkbox.toggled.connect(
            self._on_launch_configuration_changed
        )
        self.actuation_mode_combo.currentIndexChanged.connect(
            self._on_launch_configuration_changed
        )
        self.ocr_status.language_changed.connect(self._on_launch_configuration_changed)
        self.script_path_edit.editingFinished.connect(
            self._on_launch_configuration_changed
        )
        self.recording_path_edit.editingFinished.connect(
            self._on_launch_configuration_changed
        )

        # New connections
        self.script_history.script_selected.connect(self._on_history_script_selected)
        self.validate_btn.clicked.connect(self._on_validate_clicked)
        self.playback_controls.pause_toggled.connect(self._on_pause_toggled)
        self.playback_controls.speed_changed.connect(self._on_speed_changed)
        self.log_toolbar.clear_requested.connect(self._on_clear_log)
        self.log_toolbar.export_requested.connect(self._on_export_log)

        # Keyboard shortcuts
        self._setup_shortcuts()
        self._refresh_code_mode_controls()

    def _state_text(self, state: str) -> str:
        mapping = {
            "idle": self.tr("Готов"),
            "starting": self.tr("Запуск"),
            "running": self.tr("Работает"),
            "stopping": self.tr("Остановка"),
            "finished": self.tr("Завершено"),
            "error": self.tr("Ошибка"),
            "stopped": self.tr("Остановлен"),
        }
        return mapping.get(str(state or "").strip().lower(), self.tr("Готов"))

    def retranslate_ui(self) -> None:
        self.setWindowTitle(self.tr("Automation Manager"))
        self.script_group.setTitle(self.tr("Скрипт"))
        set_compact_icon(self.browse_btn, self.tr("Выбрать файл скрипта"), glyph="folder-open")
        self.params_group.setTitle(self.tr("Параметры"))
        self.threshold_label.setText(self.tr("Порог:"))
        self.timeout_label.setText(self.tr("Таймаут:"))
        self.interval_label.setText(self.tr("Интервал:"))
        self.use_recording_checkbox.setText(
            self.tr("Использовать запись вместо скриншотов")
        )
        self.recording_loop_checkbox.setText(self.tr("Зациклить запись"))
        self.recording_path_edit.setPlaceholderText(
            self.tr("Папка с кадрами или файл видео")
        )
        self.recording_file_btn.setText(self.tr("Файл"))
        self.recording_dir_btn.setText(self.tr("Папка"))
        self.recording_source_label.setText(self.tr("Источник записи:"))
        self.actuation_mode_label.setText(self.tr("Воздействие на ввод:"))
        self.actuation_readiness_title.setText(self.tr("Готовность запуска:"))
        self.actuation_mode_combo.setItemText(
            0,
            self.tr("Отключено"),
        )
        self.actuation_mode_combo.setItemText(
            1,
            self.tr("Только записывать действия"),
        )
        self.actuation_mode_combo.setItemText(
            2,
            self.tr("Реальный ввод"),
        )
        self.actuation_mode_combo.setToolTip(
            self.tr(
                "Реальный ввод требует явного подтверждения и проверки "
                "настроенного backend перед каждым запуском."
            )
        )
        self.ocr_label.setText(self.tr("Распознавание:"))
        self.control_group.setTitle(self.tr("Управление"))
        self.start_btn.setText(self.tr("Запустить скрипт"))
        self.stop_btn.setText(self.tr("Остановить"))
        self.validate_btn.setText(self.tr("Проверить проект"))
        self.validate_btn.setToolTip("")
        self.progress_group.setTitle(self.tr("Прогресс"))
        if self._status_state_key:
            self.status_label.setText(self._state_text(self._status_state_key))
        self.preview_group.setTitle(self.tr("Превью"))
        if self.template_stack.currentIndex() == 1:
            self.template_label.setText(self.tr("Поиск текста"))
        else:
            self.template_label.setText(self.tr("Шаблон"))
        self.screen_label.setText(self.tr("Экран"))
        self.actions_group.setTitle(self.tr("Действия скрипта"))
        if hasattr(self.script_history, "retranslate_ui"):
            self.script_history.retranslate_ui()
        if hasattr(self.playback_controls, "retranslate_ui"):
            self.playback_controls.retranslate_ui()
        if hasattr(self.log_toolbar, "retranslate_ui"):
            self.log_toolbar.retranslate_ui()
        if hasattr(self.log_panel, "retranslate_ui"):
            self.log_panel.retranslate_ui()
        if hasattr(self.ocr_status, "retranslate_ui"):
            self.ocr_status.retranslate_ui()
        if hasattr(self.screen_preview, "retranslate_ui"):
            self.screen_preview.retranslate_ui()
        if hasattr(self.template_preview, "retranslate_ui"):
            self.template_preview.retranslate_ui()
        self._refresh_code_mode_controls()

    def changeEvent(self, event) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    def _setup_shortcuts(self):
        """Setup keyboard shortcuts."""
        # F5 = Start
        start_shortcut = QShortcut(QKeySequence(Qt.Key_F5), self)
        start_shortcut.activated.connect(self._on_start_clicked)

        # Esc = Stop
        stop_shortcut = QShortcut(QKeySequence(Qt.Key_Escape), self)
        stop_shortcut.activated.connect(self._on_stop_clicked)

        # Space = Pause
        pause_shortcut = QShortcut(QKeySequence(Qt.Key_Space), self)
        pause_shortcut.activated.connect(self._toggle_pause)

    def _ensure_runner(self) -> bool:
        path_text = self.script_path_edit.text().strip()
        if not path_text:
            self.log_panel.log(QCoreApplication.translate(
                "AutomationMessages",
                "Укажите путь к скрипту",
            ))
            return False
        script_path = Path(path_text)
        if not script_path.exists():
            self.log_panel.log(QCoreApplication.translate(
                "AutomationMessages",
                "Скрипт не найден: {script_path}",
            ).format(script_path=script_path))
            return False
        if self._control_client is not None and self._control_session is not None:
            try:
                snapshot = self._control_client.get_state(self._control_session)
            except RuntimeControlError as exc:
                self.log_panel.log(str(exc))
                return False
            self._apply_control_snapshot(snapshot)
            owner_script = str(snapshot.state.get("script_path") or "").strip()
            if owner_script and Path(owner_script).resolve(
                strict=False
            ) == script_path.resolve(strict=False):
                return True
            if bool(snapshot.state.get("running")):
                self.log_panel.log(self.tr("Сначала остановите текущий скрипт"))
                return False
        if self._control_client is not None:
            try:
                self._control_client.close()
            except RuntimeControlError as exc:
                self.log_panel.log(str(exc))
                return False
            self._control_client = None
            self._control_subscription = None
            self._control_session = None
            self._last_control_state = {}
            self._handled_terminal_run_id = None

        self.runner = ScriptRunner(
            script_path,
            self,
            settings_manager=self.settings_manager,
        )
        backend = GuiAutomationControlBackend(
            self.runner,
            self,
        )
        self._control_client = InProcessRuntimeControlClient(
            backend,
            close_backend=True,
        )
        self._control_session, snapshot = self._control_client.attach()
        self._control_subscription = self._control_client.subscribe(
            self._control_session,
            self._on_control_event,
        )
        self.runner.log_message.connect(
            self._on_runner_log, type=Qt.ConnectionType.QueuedConnection
        )
        self.runner.runtime_dependency_error.connect(
            self._on_runtime_dependency_error,
            type=Qt.ConnectionType.QueuedConnection,
        )
        self.runner.screen_updated.connect(
            self._on_screen_updated, type=Qt.ConnectionType.QueuedConnection
        )
        self.runner.template_updated.connect(
            self._on_template_updated, type=Qt.ConnectionType.QueuedConnection
        )
        self.runner.text_search_updated.connect(
            self._on_text_search_updated, type=Qt.ConnectionType.QueuedConnection
        )
        self.runner.match_detected.connect(
            self._on_match_detected, type=Qt.ConnectionType.QueuedConnection
        )
        self.runner.progress_changed.connect(
            self._on_progress_changed, type=Qt.ConnectionType.QueuedConnection
        )
        self.runner.action_event.connect(
            self._on_action_event, type=Qt.ConnectionType.QueuedConnection
        )
        self._apply_control_snapshot(snapshot)
        self.log_panel.log(self.tr("Runner подключён"))
        return True

    def _submit_control_command(
        self,
        capability_id: str,
        payload: dict,
    ) -> bool:
        client = self._control_client
        session = self._control_session
        if client is None or session is None:
            self.log_panel.log(self.tr("Control client не подключён"))
            return False
        try:
            snapshot = client.get_state(session)
            self._control_session = snapshot.session
            command = ControlCommandEnvelope(
                command_id=uuid.uuid4().hex,
                correlation_id=uuid.uuid4().hex,
                session=snapshot.session,
                capability_id=capability_id,
                capability_version=CAPABILITY_VERSION,
                expected_state_revision=snapshot.session.state_revision,
                payload=payload,
            )
            ack = client.submit(snapshot.session, command)
            if ack.status in {AckStatus.REJECTED, AckStatus.FAILED}:
                details = str(ack.diagnostics.get("error") or ack.status.value)
                self.log_panel.log(
                    self.tr("Команда отклонена: {details}").format(details=details)
                )
                return False
            confirmed = client.get_state(snapshot.session)
            self._apply_control_snapshot(confirmed)
            return True
        except RuntimeControlError as exc:
            logger.warning("Runtime control command failed: %s", exc)
            self.log_panel.log(str(exc))
            return False

    def _on_browse_clicked(self):
        scripts_root = get_runtime_file("automation_runtime", "project")
        path, _ = QFileDialog.getOpenFileName(
            self,
            self.tr("Выбор Python-скрипта"),
            str(scripts_root),
            self.tr("Python scripts (*.py)"),
        )
        if path:
            self.script_path_edit.setText(path)
            self._on_launch_configuration_changed()

    def _on_start_clicked(self):
        readiness_params = self._launch_readiness_params()
        recording_path = str(readiness_params.get("recording_path") or "")
        actuation_mode = str(readiness_params["actuation_mode"])
        if not self._ensure_runner():
            return
        if not self._refresh_launch_readiness(readiness_params):
            return
        if (
            actuation_mode == ActuationMode.LIVE.value
            and not self._confirm_live_actuation(bool(recording_path))
        ):
            return

        self._stop_requested = False
        params = {
            "threshold": self.threshold_spin.value(),
            "timeout": self.timeout_spin.value(),
            "interval": self.interval_spin.value(),
            "speed_factor": self.playback_controls.get_speed(),
            "ocr_lang": self.ocr_status.get_language(),
            "actuation_mode": actuation_mode,
        }
        if actuation_mode == ActuationMode.LIVE.value:
            params["allow_live_actuation"] = 1
        if recording_path:
            params["recording_path"] = recording_path
            params["recording_loop"] = int(self.recording_loop_checkbox.isChecked())

        # Add to the history
        script_path = self.script_path_edit.text().strip()
        self.script_history.add_script(script_path)

        # Reset and run
        logger.info("Start clicked script=%s params=%s", script_path, params)
        self.progress_bar.setValue(0)
        self.log_panel.log(self.tr("Запуск скрипта"))
        if not self._submit_control_command(
            START_CAPABILITY,
            {"params": params},
        ):
            return
        # A match of the new run must not be drawn on the previous run's screen.
        self._last_screen_image = None
        self.log_toolbar.start_timer()

    def _confirm_live_actuation(self, recorded_replay: bool) -> bool:
        source_warning = (
            self.tr(
                "Источник — запись: найденные в ней координаты всё равно будут "
                "применены к текущему рабочему столу.\n\n"
            )
            if recorded_replay
            else ""
        )
        answer = QMessageBox.warning(
            self,
            self.tr("Разрешить реальный ввод"),
            source_warning
            + self.tr(
                "Скрипт сможет управлять мышью и клавиатурой через выбранный "
                "input backend. Перед запуском runtime проверит настройки и "
                "доступность устройства.\n\nПродолжить?"
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        return answer == QMessageBox.StandardButton.Yes

    def _on_launch_configuration_changed(self, *_args) -> None:
        if bool(self._last_control_state.get("running")):
            return
        path_text = self.script_path_edit.text().strip()
        if not path_text or not Path(path_text).expanduser().is_file():
            self.actuation_readiness_value.setText(
                self.tr("Выберите доступный скрипт для проверки.")
            )
            return
        if not self._ensure_runner():
            return
        self._refresh_launch_readiness(self._launch_readiness_params())

    def _launch_readiness_params(self) -> dict[str, object]:
        params: dict[str, object] = {
            "actuation_mode": str(
                self.actuation_mode_combo.currentData() or ActuationMode.DISABLED.value
            ),
            "ocr_lang": self.ocr_status.get_language(),
        }
        if self.use_recording_checkbox.isChecked():
            params["recording_path"] = self.recording_path_edit.text().strip()
            params["recording_loop"] = bool(self.recording_loop_checkbox.isChecked())
        return params

    def _refresh_launch_readiness(self, params: Mapping[str, object]) -> bool:
        if not self._submit_control_command(
            LAUNCH_READINESS_CAPABILITY,
            dict(params),
        ):
            return False
        client = self._control_client
        session = self._control_session
        if client is None or session is None:
            return False
        try:
            snapshot = client.get_state(session)
        except RuntimeControlError as exc:
            self.log_panel.log(str(exc))
            return False
        self._apply_control_snapshot(snapshot)
        readiness = snapshot.state.get("launch_readiness")
        if not isinstance(readiness, Mapping):
            self.log_panel.log(self.tr("Runtime не вернул готовность запуска."))
            return False
        ready = bool(readiness.get("ready"))
        if not ready:
            issues = readiness.get("issues")
            if isinstance(issues, list):
                for issue in issues:
                    if not isinstance(issue, Mapping):
                        continue
                    detail = str(issue.get("detail") or "").strip()
                    repair_hint = str(issue.get("repair_hint") or "").strip()
                    if detail:
                        self.log_panel.log(
                            detail if not repair_hint else f"{detail} {repair_hint}"
                        )
        return ready

    def _on_recording_source_toggled(self, enabled: bool) -> None:
        if enabled:
            live_index = self.actuation_mode_combo.findData(ActuationMode.LIVE.value)
            if self.actuation_mode_combo.currentIndex() == live_index:
                safe_index = self.actuation_mode_combo.findData(
                    ActuationMode.DISABLED.value
                )
                self.actuation_mode_combo.setCurrentIndex(safe_index)
                return
        self._on_launch_configuration_changed()

    def _on_stop_clicked(self):
        if self._control_client is None or self._control_session is None:
            return
        logger.info("Stop clicked")
        self._stop_requested = True
        self.log_panel.log(self.tr("Остановка скрипта"))
        if not self._submit_control_command(STOP_CAPABILITY, {}):
            self._stop_requested = False
            notifications.critical(
                self,
                self.tr("Ошибка остановки"),
                self.tr("Не удалось остановить процесс скрипта."),
            )

    def closeEvent(self, event) -> None:
        client = getattr(self, "_control_client", None)
        session = getattr(self, "_control_session", None)
        if client is not None and session is not None:
            try:
                client.close()
            except RuntimeControlError:
                logger.error("Automation runner did not stop during window close")
                notifications.critical(
                    self,
                    self.tr("Ошибка закрытия"),
                    self.tr(
                        "Процесс скрипта не остановлен. Окно останется открытым, "
                        "чтобы автоматизация не продолжила работу без контроля."
                    ),
                )
                event.ignore()
                return
            self._control_session = None
            self._control_client = None
            self._control_subscription = None
            self._last_control_state = {}
            self._handled_terminal_run_id = None
        else:
            runner = self.runner
            if runner is not None and runner.is_running():
                self._stop_requested = True
                stopped = runner.stop()
                finished = runner.wait_for_finished(timeout=5.0) if stopped else False
                if not stopped or not finished:
                    logger.error("Automation runner did not stop during window close")
                    notifications.critical(
                        self,
                        self.tr("Ошибка закрытия"),
                        self.tr(
                            "Процесс скрипта не остановлен. Окно останется открытым, "
                            "чтобы автоматизация не продолжила работу без контроля."
                        ),
                    )
                    event.ignore()
                    return
        super().closeEvent(event)

    def _on_code_tool_clicked(self):
        output_dir = None
        script_path = self.script_path_edit.text().strip()

        if script_path:
            p = Path(script_path)
            if p.suffix == ".py":
                output_dir = p.parent

        backend = self._code_interaction_manager.get_backend()
        if backend is None:
            self.log_panel.log(self.tr("Не задан режим работы с кодом"))
            return

        if not self.code_mode_checkbox.isChecked():
            self.log_panel.log(self.tr("Интеграция отключена"))
            return

        workspace = output_dir or get_runtime_file("automation_runtime", "project")
        if backend.open(Path(workspace)):
            self.log_panel.log(
                self.tr("{tool} запущен").format(
                    tool=(backend.display_name or self.tr("Инструмент"))
                )
            )
        else:
            self.log_panel.log(
                self.tr("Не удалось запустить {tool}").format(
                    tool=(backend.display_name or self.tr("инструмент"))
                )
            )

    def _on_code_mode_toggled(self, checked: bool):
        if self._refreshing_code_controls:
            return
        self._code_mode_settings = self._code_mode_settings.with_enabled(checked)
        self._code_mode_settings.persist_enabled(
            self._code_settings_backend,
            context="AutomationManagerWindow",
        )

    def _refresh_code_mode_controls(self):
        self._code_mode_settings = CodeModeSettings.load(
            self._code_settings_backend,
            context="AutomationManagerWindow",
        )
        mode = self._code_mode_settings.mode
        backend = self._code_interaction_manager.set_mode(mode)
        name = backend.display_name if backend else mode
        self.code_tool_btn.setText(name or self.tr("Код"))
        self.code_mode_checkbox.setText(self.tr('Включить {0}').format(name))
        self._refreshing_code_controls = True
        try:
            self.code_mode_checkbox.setChecked(bool(self._code_mode_settings.enabled))
        finally:
            self._refreshing_code_controls = False
        self.code_tool_btn.setText(name or self.tr("Код"))
        self.code_mode_checkbox.setText(
            self.tr("Включить {name}").format(name=(name or self.tr("Код")))
        )

    def showEvent(self, event):
        super().showEvent(event)
        self._refresh_code_mode_controls()

    def _on_recording_file_clicked(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            self.tr("Выбор файла записи"),
            "",
            self.tr("Видео файлы (*.mkv *.avi *.mp4 *.mov);;Все файлы (*)"),
        )
        if path:
            self.recording_path_edit.setText(path)
            self._on_launch_configuration_changed()

    def _on_recording_dir_clicked(self):
        path = QFileDialog.getExistingDirectory(self, self.tr("Выбор папки с кадрами"))
        if path:
            self.recording_path_edit.setText(path)
            self._on_launch_configuration_changed()

    def _on_runner_log(self, message: str):
        logger.info("runner.log: %s", message)
        self.log_panel.log(message)

    def _on_runtime_dependency_error(self, payload: dict):
        title = str(
            payload.get("title") or self.tr("Среда Python для скрипта не готова")
        )
        summary = str(payload.get("summary") or "")
        details = str(payload.get("details") or summary)
        logger.error("runner.runtime_dependency_error: %s\n%s", summary, details)

        self.log_panel.log(title)
        if summary:
            self.log_panel.log(summary)
        self.log_panel.log(
            self.tr(
                "Нажмите «Указать Python...» или используйте команды из "
                "подробностей ошибки."
            )
        )

        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Critical)
        box.setWindowTitle(title)
        box.setText(self.tr("Automation Manager не может запустить скрипт."))
        box.setInformativeText(
            summary or self.tr("Компонент script.runtime не готов к запуску скриптов.")
        )
        box.setDetailedText(details)
        choose_python_button = box.addButton(
            self.tr("Указать Python..."),
            QMessageBox.ButtonRole.ActionRole,
        )
        path_python_buttons: dict[object, Path] = {}
        for candidate_payload in self._valid_path_python_candidates(payload)[:3]:
            candidate_path = Path(str(candidate_payload.get("path") or ""))
            button = box.addButton(
                self.tr("Использовать из PATH: {name}").format(
                    name=self._short_python_path_label(candidate_path)
                ),
                QMessageBox.ButtonRole.ActionRole,
            )
            path_python_buttons[button] = candidate_path
        box.addButton(QMessageBox.StandardButton.Close)
        box.exec()

        clicked_button = box.clickedButton()
        if clicked_button is choose_python_button:
            self._select_automation_python_override(payload)
        elif clicked_button in path_python_buttons:
            self._apply_automation_python_override(path_python_buttons[clicked_button])

    def _valid_path_python_candidates(self, payload: dict) -> list[dict]:
        raw_candidates = payload.get("path_python_candidates") or []
        if not isinstance(raw_candidates, list):
            return []
        candidates: list[dict] = []
        for item in raw_candidates:
            if not isinstance(item, dict) or item.get("status") != "valid":
                continue
            path = Path(str(item.get("path") or ""))
            if path.is_file():
                candidates.append(item)
        return candidates

    def _short_python_path_label(self, path: Path) -> str:
        parent = path.parent.name
        if parent:
            return f"{parent}\\{path.name}"
        return path.name

    def _select_automation_python_override(self, payload: dict):
        detected_path_text = str(payload.get("detected_global_path") or "").strip()
        detected_path = Path(detected_path_text) if detected_path_text else None
        start_dir = (
            str(detected_path.parent)
            if detected_path is not None and detected_path.exists()
            else str(PROJECT_ROOT)
        )
        path, _ = QFileDialog.getOpenFileName(
            self,
            self.tr("Выбор среды Python для скриптов"),
            start_dir,
            self.tr("Python executable (python.exe);;Все файлы (*)"),
        )
        if not path:
            return

        self._apply_automation_python_override(Path(path))

    def _apply_automation_python_override(self, candidate: Path):
        if not candidate.is_file():
            message = self.tr("Выбранный путь не является файлом: {path}").format(
                path=candidate
            )
            logger.error(message)
            self.log_panel.log(message)
            notifications.critical(self, self.tr("Python runtime"), message)
            return

        probe = probe_python_environment(
            (str(candidate),),
            required_imports=("numpy", "PIL", "cv2", "pyautogui"),
        )
        if not probe.is_valid:
            message = self.tr(
                "Выбранный Python не подходит для скриптов:\n{error}"
            ).format(error=probe.error or probe.status)
            logger.error("Selected automation Python failed probe: %s", message)
            self.log_panel.log(message)
            notifications.critical(self, self.tr("Python runtime"), message)
            return

        os.environ["AM_PYTHON_EXECUTABLE"] = str(candidate)
        persist_message = self.tr("Путь применён для текущего запуска.")
        try:
            RuntimeDependencyService(
                settings_manager=self.settings_manager,
            ).set_component_custom_path("script.runtime", str(candidate))
            persist_message = self.tr("Путь сохранён как custom script.runtime.")
        except Exception as exc:
            logger.error(
                "Failed to persist custom script.runtime path: %s",
                exc,
                exc_info=True,
            )
            self.log_panel.log(
                self.tr(
                    "Не удалось сохранить custom script.runtime, но путь применён "
                    "для текущего запуска: {error}"
                ).format(error=exc)
            )

        message = self.tr(
            "Automation scripts будут запускаться через:\n{path}\n\n{note}"
        ).format(path=candidate, note=persist_message)
        logger.info("Automation Python override selected: %s", candidate)
        self.log_panel.log(message)
        notifications.information(self, self.tr("Python runtime"), message)

    def _on_screen_updated(
        self, image: np.ndarray, description: str, origin: tuple[int, int] = (0, 0)
    ):
        logger.info(
            "runner.screen_updated: %s shape=%s",
            description,
            getattr(image, "shape", None),
        )
        self._last_screen_image = image.copy()
        self._last_screen_origin = origin
        self.screen_preview.set_image(image, description)

    def _on_template_updated(self, image: np.ndarray, description: str):
        logger.info(
            "runner.template_updated: %s shape=%s",
            description,
            getattr(image, "shape", None),
        )
        # Switch to the image
        self.template_stack.setCurrentIndex(0)
        self.template_label.setText(self.tr("Шаблон"))
        self.template_preview.set_image(image, description)

    def _on_text_search_updated(self, text: str, description: str):
        logger.info("runner.text_search_updated: %s", description)
        # Switch to the text
        self.template_stack.setCurrentIndex(1)
        self.template_label.setText(self.tr("Поиск текста"))
        self.text_search_edit.setPlainText(f'"{text}"')
        self.text_search_edit.setToolTip(description)

    def _on_match_detected(
        self, confidence: Optional[float], x: int, y: int, w: int, h: int
    ):
        # Text matches carry no measured confidence; never show them as 0%.
        unmeasured = self.tr("Совпадение") + f": ({x}, {y}, {w}, {h})"
        if self._last_screen_image is None:
            self.log_panel.log(
                unmeasured
                if confidence is None
                else QCoreApplication.translate(
                    "AutomationMessages",
                    "Обнаружено совпадение {confidence:.1%} в области ({x}, {y}, {w}, {h})",
                ).format(confidence=confidence, x=x, y=y, w=w, h=h)
            )
            return
        image = self._last_screen_image.copy()
        color = (0, 255, 0)
        # The match is in screen coordinates; the frame may start elsewhere.
        left, top = x - self._last_screen_origin[0], y - self._last_screen_origin[1]
        cv2.rectangle(image, (left, top), (left + w, top + h), color, 2)
        if confidence is not None:
            cv2.putText(
                image,
                f"{confidence:.0%}",
                (left, max(0, top - 5)),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.6,
                color,
                2,
                cv2.LINE_AA,
            )
        self.screen_preview.set_image(image, self.tr("Совпадение"))
        self.log_panel.log(
            unmeasured
            if confidence is None
            else self.tr(
                "Совпадение {confidence:.1%} в области ({x}, {y}, {w}, {h})"
            ).format(
                confidence=confidence,
                x=x,
                y=y,
                w=w,
                h=h,
            )
        )

    def _on_progress_changed(self, current: int, total: int, label: str):
        logger.info("runner.progress: %s/%s label=%s", current, total, label)
        if total > 0:
            value = max(0, min(100, int(current / total * 100)))
            self.progress_bar.setValue(value)
        if label:
            self._status_state_key = ""
            self.status_label.setText(label)

    def _on_action_event(self, message: str):
        logger.info("runner.step: %s", message)
        item = QListWidgetItem(message)
        self.actions_list.addItem(item)
        self.actions_list.scrollToItem(item)
        while self.actions_list.count() > self._max_actions:
            self.actions_list.takeItem(0)

    def _on_control_event(self, event: RuntimeControlEvent):
        session = self._control_session
        client = self._control_client
        if session is None or client is None:
            return
        if (
            event.target_instance_id != session.target_instance_id
            or event.session_id != session.session_id
        ):
            return
        try:
            snapshot = client.get_state(session)
        except RuntimeControlError:
            logger.warning("Ignoring event from detached runtime control session")
            return
        self._apply_control_snapshot(snapshot)
        if event.event_type == "command.failed":
            reason = str(event.payload.get("reason") or "command failed")
            self.log_panel.log(reason)

    def _apply_control_snapshot(self, snapshot: RuntimeStateSnapshot) -> None:
        self._control_session = snapshot.session
        self._last_control_state = dict(snapshot.state)
        state = str(snapshot.state.get("state") or "error")
        self._on_state_changed(state)

        client = self._control_client
        if client is None:
            return
        descriptor = client.describe_target()
        capabilities = {
            capability.capability_id: capability
            for capability in descriptor.capabilities
        }
        start_capability = capabilities.get(START_CAPABILITY)
        stop_capability = capabilities.get(STOP_CAPABILITY)
        self.start_btn.setEnabled(bool(start_capability and start_capability.available))
        self.stop_btn.setEnabled(bool(stop_capability and stop_capability.available))

        readiness = snapshot.state.get("launch_readiness")
        if isinstance(readiness, Mapping):
            self._show_launch_readiness(readiness)

        active = state in {"starting", "running", "stopping"}
        self.playback_controls.set_enabled_controls(False)
        self.playback_controls.speed_spin.setEnabled(not active)
        if active:
            actuation_mode = str(
                snapshot.state.get("actuation_mode") or ActuationMode.DISABLED.value
            )
            mode_index = self.actuation_mode_combo.findData(actuation_mode)
            if mode_index >= 0:
                blocked = self.actuation_mode_combo.blockSignals(True)
                try:
                    self.actuation_mode_combo.setCurrentIndex(mode_index)
                finally:
                    self.actuation_mode_combo.blockSignals(blocked)
        self.actuation_mode_combo.setEnabled(not active)

        run_id = str(snapshot.state.get("run_id") or "").strip()
        if (
            run_id
            and state in {"finished", "stopped", "error"}
            and run_id != self._handled_terminal_run_id
        ):
            self._handled_terminal_run_id = run_id
            self._on_finished(state == "finished")

    def _show_launch_readiness(self, readiness: Mapping[str, object]) -> None:
        ocr_readiness = readiness.get("ocr_readiness")
        self.ocr_status.set_readiness(
            ocr_readiness if isinstance(ocr_readiness, Mapping) else None
        )
        ready = bool(readiness.get("ready"))
        state_text = self.tr("Готово") if ready else self.tr("Не готово")
        parts = [state_text]
        python_version = str(readiness.get("python_version") or "").strip()
        if python_version:
            parts.append(f"Python {python_version}")
        recording_kind = str(readiness.get("recording_kind") or "").strip()
        if recording_kind and recording_kind != "live":
            parts.append(recording_kind)
        issues = readiness.get("issues")
        if not ready and isinstance(issues, list):
            first_issue = next(
                (issue for issue in issues if isinstance(issue, Mapping)),
                None,
            )
            if first_issue is not None:
                detail = str(first_issue.get("detail") or "").strip()
                if detail:
                    parts.append(detail)
        self.actuation_readiness_value.setText(" — ".join(parts))

    def _on_state_changed(self, state: str):
        logger.info("runner.state_changed: %s", state)
        self._status_state_key = str(state or "").strip().lower()
        self.status_label.setText(self._state_text(state))

    def _on_finished(self, success: bool):
        logger.info(
            "runner.finished: success=%s stop_requested=%s",
            success,
            self._stop_requested,
        )
        self.log_toolbar.stop_timer()
        manifest_path = self._last_control_state.get("manifest_path")
        if manifest_path is not None:
            self.log_panel.log(
                self.tr("Диагностика запуска: {path}").format(path=manifest_path)
            )
        if self._stop_requested and not success:
            self.progress_bar.setValue(0)
            self._stop_requested = False
            return
        self.progress_bar.setValue(100 if success else 0)
        if success:
            self.log_panel.log(self.tr("Скрипт завершён успешно"))
        else:
            self.log_panel.log(self.tr("Скрипт завершён"))
        self._stop_requested = False

    # ===== New handlers =====

    def _on_history_script_selected(self, path: str):
        """A script was selected from the history."""
        self.script_path_edit.setText(path)
        self._on_launch_configuration_changed()

    def _on_validate_clicked(self):
        """Project validation."""
        script_path = self.script_path_edit.text().strip()
        if not script_path:
            self.log_panel.log(self.tr("Укажите путь к скрипту для валидации"))
            return

        # A result folder also holds service JSON files; only the project role counts.
        project_files = script_project_files(Path(script_path))
        if not project_files:
            self.log_panel.log(self.tr("Не найден JSON-файл проекта"))
            return

        errors = []
        for project_json in project_files:
            self.log_panel.log(
                self.tr("Валидация проекта: {name}").format(name=project_json.name)
            )
            errors.extend(validate_project(str(project_json))[1])

        if not errors:
            self.log_panel.log(self.tr("✅ Проект валиден"))
            notifications.information(
                self,
                self.tr("Валидация"),
                self.tr("Проект валиден!"),
            )
        else:
            self.log_panel.log(
                self.tr("❌ Найдено ошибок: {count}").format(count=len(errors))
            )
            for err in errors:
                self.log_panel.log(f"  - {err}")
            notifications.warning(
                self,
                self.tr("Валидация"),
                self.tr("Найдено ошибок: {count}\n\n").format(count=len(errors))
                + "\n".join(errors[:5]),
            )

    def _on_pause_toggled(self, paused: bool):
        """Pause is not published without the cooperative runtime capability."""
        self.playback_controls.pause_btn.setChecked(False)

    def _on_speed_changed(self, speed: float):
        """Speed is applied as a parameter of the next run."""
        return None

    def _toggle_pause(self):
        """Runtime pause is absent from the advertised capabilities."""
        return None

    def _on_clear_log(self):
        """Clearing the log."""
        self.log_panel.clear()
        self.actions_list.clear()
        self.log_panel.log(self.tr("Лог очищен"))

    def _on_export_log(self, path: str):
        """Export the log to a file."""
        try:
            with open(path, "w", encoding="utf-8") as f:
                # Export the log history
                f.write(f"=== Automation Manager Log ===\n")
                f.write(f"Elapsed time: {self.log_toolbar.get_elapsed_time()}\n\n")

                # Actions
                f.write("=== Actions ===\n")
                for i in range(self.actions_list.count()):
                    item = self.actions_list.item(i)
                    f.write(f"{item.text()}\n")

                f.write("\n=== Log ===\n")
                f.write(self.log_panel.toPlainText())

            self.log_panel.log(self.tr("Лог экспортирован: {path}").format(path=path))
        except Exception as e:
            self.log_panel.log(self.tr("Ошибка экспорта: {error}").format(error=e))
