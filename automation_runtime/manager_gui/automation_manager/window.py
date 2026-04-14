from __future__ import annotations

import logging
from pathlib import Path
from typing import Callable, Optional

import cv2
import numpy as np
from PySide6.QtCore import Qt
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
    QMessageBox,
    QScrollArea,
    QStackedWidget,
    QTextEdit,
)

from utils.app_paths import get_runtime_file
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
from settings_modules.settings_manager import SettingsManager
from ide_interaction.code_interaction import CodeInteractionManager

validate_project: Optional[Callable[[str | Path], tuple[bool, list[str]]]]
try:
    from automation_runtime import validate_project
except ImportError:
    validate_project = None

PROJECT_ROOT = get_project_root()


logger = logging.getLogger("automation_manager.window")


class AutomationManagerWindow(QMainWindow):
    def __init__(
        self,
        initial_script_path: Optional[str] = None,
        theme_mode: Optional[str] = None,
    ):
        super().__init__()
        logger.info("Window init initial_script_path=%s theme_mode=%s", initial_script_path, theme_mode)
        self.runner: Optional[ScriptRunner] = None
        self._last_screen_image: Optional[np.ndarray] = None
        self._stop_requested = False
        self._max_actions = 500
        self._code_interaction_manager = CodeInteractionManager()
        self._setup_ui(initial_script_path)
        self._setup_connections()

    def _setup_ui(self, initial_script_path: Optional[str] = None):
        self.setWindowTitle("Automation Manager")
        self.setMinimumSize(1100, 650)
        central = QWidget()
        self.setCentralWidget(central)
        main_layout = QHBoxLayout(central)

        # Левая панель со скроллом
        left_scroll = QScrollArea()
        left_scroll.setWidgetResizable(True)
        left_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        left_scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        
        left_panel = QWidget()
        left_layout = QVBoxLayout(left_panel)
        left_layout.setContentsMargins(0, 0, 0, 0)

        script_group = QGroupBox("Сценарий")
        script_layout = QVBoxLayout(script_group)
        
        # История скриптов
        self.script_history = ScriptHistoryWidget()
        script_layout.addWidget(self.script_history)
        
        # Путь и кнопка обзора
        path_row = QHBoxLayout()
        self.script_path_edit = QLineEdit()
        self.browse_btn = QPushButton("Обзор")
        path_row.addWidget(self.script_path_edit)
        path_row.addWidget(self.browse_btn)
        script_layout.addLayout(path_row)
        
        left_layout.addWidget(script_group)

        if initial_script_path:
            self.script_path_edit.setText(str(Path(initial_script_path)))

        params_group = QGroupBox("Параметры")
        params_layout = QFormLayout(params_group)
        self.threshold_spin = QDoubleSpinBox()
        self.threshold_spin.setRange(0.1, 1.0)
        self.threshold_spin.setSingleStep(0.05)
        self.threshold_spin.setValue(0.6)
        self.timeout_spin = QDoubleSpinBox()
        self.timeout_spin.setRange(1.0, 300.0)
        self.timeout_spin.setSingleStep(1.0)
        self.timeout_spin.setValue(30.0)
        self.interval_spin = QDoubleSpinBox()
        self.interval_spin.setRange(0.1, 5.0)
        self.interval_spin.setSingleStep(0.1)
        self.interval_spin.setValue(0.5)
        params_layout.addRow("Порог:", self.threshold_spin)
        params_layout.addRow("Таймаут:", self.timeout_spin)
        params_layout.addRow("Интервал:", self.interval_spin)

        self.use_recording_checkbox = QCheckBox("Использовать запись вместо скриншотов")
        self.recording_loop_checkbox = QCheckBox("Зациклить запись")
        self.recording_path_edit = QLineEdit()
        self.recording_path_edit.setPlaceholderText("Папка с кадрами или файл видео")
        self.recording_file_btn = QPushButton("Файл")
        self.recording_dir_btn = QPushButton("Папка")
        recording_path_layout = QHBoxLayout()
        recording_path_layout.addWidget(self.recording_path_edit)
        recording_path_layout.addWidget(self.recording_file_btn)
        recording_path_layout.addWidget(self.recording_dir_btn)
        recording_path_widget = QWidget()
        recording_path_widget.setLayout(recording_path_layout)

        params_layout.addRow(self.use_recording_checkbox)
        params_layout.addRow("Источник записи:", recording_path_widget)
        params_layout.addRow(self.recording_loop_checkbox)
        
        # OCR Status и язык
        self.ocr_status = OcrStatusWidget()
        params_layout.addRow("Распознавание:", self.ocr_status)
        
        left_layout.addWidget(params_group)
        
        # Контролы воспроизведения
        self.playback_controls = PlaybackControlsWidget()
        left_layout.addWidget(self.playback_controls)

        control_group = QGroupBox("Управление")
        control_layout = QVBoxLayout(control_group)
        primary_controls_row = QHBoxLayout()
        integration_controls_row = QHBoxLayout()
        self.start_btn = QPushButton("Запустить сценарий")
        self.stop_btn = QPushButton("Остановить")
        self.stop_btn.setEnabled(False)
        self.code_mode_checkbox = QCheckBox()
        self.code_tool_btn = QPushButton()


        primary_controls_row.addWidget(self.start_btn)
        primary_controls_row.addWidget(self.stop_btn)
        primary_controls_row.addStretch(1)
        integration_controls_row.addWidget(self.code_mode_checkbox)
        integration_controls_row.addWidget(self.code_tool_btn)
        
        # Кнопка валидации
        self.validate_btn = QPushButton("Проверить проект")
        if validate_project is None:
            self.validate_btn.setEnabled(False)
            self.validate_btn.setToolTip("Модуль validate_project не найден")
        integration_controls_row.addWidget(self.validate_btn)
        integration_controls_row.addStretch(1)
        control_layout.addLayout(primary_controls_row)
        control_layout.addLayout(integration_controls_row)
        
        left_layout.addWidget(control_group)

        progress_group = QGroupBox("Прогресс")
        progress_layout = QVBoxLayout(progress_group)
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.status_label = QLabel("Готов")
        self.status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        progress_layout.addWidget(self.progress_bar)
        progress_layout.addWidget(self.status_label)
        left_layout.addWidget(progress_group)
        left_layout.addStretch()
        
        # Устанавливаем панель в scroll area
        left_scroll.setWidget(left_panel)

        right_panel = QWidget()
        right_layout = QVBoxLayout(right_panel)
        right_layout.setContentsMargins(0, 0, 0, 0)

        preview_group = QGroupBox("Превью")
        preview_layout = QHBoxLayout(preview_group)

        template_layout = QVBoxLayout()
        self.template_label = QLabel("Шаблон")
        
        # Стек для переключения между изображением и текстом
        self.template_stack = QStackedWidget()
        self.template_preview = ZoomablePreviewWidget()
        self.text_search_edit = QTextEdit()
        self.text_search_edit.setReadOnly(True)
        self.text_search_edit.setPlaceholderText("Здесь появится найденный текст.")
        self.template_stack.addWidget(self.template_preview)  # index 0
        self.template_stack.addWidget(self.text_search_edit)  # index 1
        
        template_layout.addWidget(self.template_label)
        template_layout.addWidget(self.template_stack)

        screen_layout = QVBoxLayout()
        screen_label = QLabel("Экран")
        self.screen_preview = ZoomablePreviewWidget()
        screen_layout.addWidget(screen_label)
        screen_layout.addWidget(self.screen_preview)

        preview_layout.addLayout(template_layout)
        preview_layout.addLayout(screen_layout)
        right_layout.addWidget(preview_group)

        actions_group = QGroupBox("Действия сценария")
        actions_layout = QVBoxLayout(actions_group)
        self.actions_list = QListWidget()
        actions_layout.addWidget(self.actions_list)
        right_layout.addWidget(actions_group)

        self.log_toolbar = LogToolbar()
        right_layout.addWidget(self.log_toolbar)
        
        self.log_panel = LogPanel()
        right_layout.addWidget(self.log_panel)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(left_scroll)  # Используем scroll area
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
        
        # Новые подключения
        self.script_history.script_selected.connect(self._on_history_script_selected)
        self.validate_btn.clicked.connect(self._on_validate_clicked)
        self.playback_controls.pause_toggled.connect(self._on_pause_toggled)
        self.playback_controls.speed_changed.connect(self._on_speed_changed)
        self.log_toolbar.clear_requested.connect(self._on_clear_log)
        self.log_toolbar.export_requested.connect(self._on_export_log)
        
        # Горячие клавиши
        self._setup_shortcuts()
        self._refresh_code_mode_controls()
    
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
            self.log_panel.log("Укажите путь к скрипту")
            return False
        script_path = Path(path_text)
        if not script_path.exists():
            self.log_panel.log(f"Скрипт не найден: {script_path}")
            return False
        self.runner = ScriptRunner(script_path, self)
        self.runner.log_message.connect(
            self._on_runner_log, type=Qt.ConnectionType.QueuedConnection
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
        self.runner.state_changed.connect(
            self._on_state_changed, type=Qt.ConnectionType.QueuedConnection
        )
        self.runner.finished.connect(
            self._on_finished, type=Qt.ConnectionType.QueuedConnection
        )
        self.runner.log_message.emit("Runner подключён")
        return True

    def _on_browse_clicked(self):
        scripts_root = get_runtime_file("automation_runtime", "project")
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Выбор Python-скрипта",
            str(scripts_root),
            "Python scripts (*.py)",
        )
        if path:
            self.script_path_edit.setText(path)

    def _on_start_clicked(self):
        if not self._ensure_runner():
            return
        self._stop_requested = False
        params = {
            "threshold": self.threshold_spin.value(),
            "timeout": self.timeout_spin.value(),
            "interval": self.interval_spin.value(),
            "speed_factor": self.playback_controls.get_speed(),
            "ocr_lang": self.ocr_status.get_language(),
        }
        if self.use_recording_checkbox.isChecked():
            recording_path = self.recording_path_edit.text().strip()
            if recording_path:
                params["recording_path"] = recording_path
                params["recording_loop"] = int(self.recording_loop_checkbox.isChecked())
        
        # Добавляем в историю
        script_path = self.script_path_edit.text().strip()
        self.script_history.add_script(script_path)
        
        # Сбрасываем и запускаем
        logger.info("Start clicked script=%s params=%s", script_path, params)
        self.progress_bar.setValue(0)
        self.start_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)
        self.playback_controls.set_enabled_controls(True)
        self.log_toolbar.start_timer()
        self.status_label.setText("Запуск")
        self.log_panel.log("Запуск сценария")
        self.runner.start(params)

    def _on_stop_clicked(self):
        if self.runner is None:
            return
        logger.info("Stop clicked")
        self._stop_requested = True
        self.log_panel.log("Остановка сценария")
        self.runner.stop()

    def _on_code_tool_clicked(self):
        output_dir = None
        script_path = self.script_path_edit.text().strip()

        if script_path:
            p = Path(script_path)
            if p.suffix == ".py":
                output_dir = p.parent

        backend = self._code_interaction_manager.get_backend()
        if backend is None:
            self.log_panel.log("Не задан режим работы с кодом")
            return

        if not self.code_mode_checkbox.isChecked():
            self.log_panel.log("Интеграция отключена")
            return

        workspace = output_dir or get_runtime_file("automation_runtime", "project")
        if backend.open(Path(workspace)):
            self.log_panel.log(f"{backend.display_name or 'Инструмент'} запущен")
        else:
            self.log_panel.log(f"Не удалось запустить {backend.display_name or 'инструмент'}")

    def _on_code_mode_toggled(self, checked: bool):
        mode = self._get_code_mode()
        key = self._get_mode_enabled_key(mode)
        if key:
            SettingsManager.instance().set_setting(key, bool(checked))

    def _get_code_mode(self) -> str:
        mode = SettingsManager.instance().get_setting("code.mode", "pearai")
        return str(mode or "pearai").lower()

    def _get_mode_enabled_key(self, mode: str) -> str:
        if mode == "pearai":
            return "pearai.enabled"
        if mode == "codex_vscode":
            return "codex_vscode.enabled"
        if mode == "codegen":
            return "codegen.enabled"
        if mode == "trae":
            return "trae.enabled"
        if mode:
            return f"{mode}.enabled"
        return ""

    def _refresh_code_mode_controls(self):
        mode = self._get_code_mode()
        backend = self._code_interaction_manager.set_mode(mode)
        name = backend.display_name if backend else mode
        self.code_tool_btn.setText(name or "Код")
        self.code_mode_checkbox.setText(f"Включить {name}")
        key = self._get_mode_enabled_key(mode)
        enabled = True
        if key:
            enabled = SettingsManager.instance().get_setting(key, True, expected_type=bool)
        self.code_mode_checkbox.setChecked(bool(enabled))

    def showEvent(self, event):
        super().showEvent(event)
        self._refresh_code_mode_controls()

    def _on_recording_file_clicked(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Выбор файла записи",
            "",
            "Видео файлы (*.mkv *.avi *.mp4 *.mov);;Все файлы (*)",
        )
        if path:
            self.recording_path_edit.setText(path)

    def _on_recording_dir_clicked(self):
        path = QFileDialog.getExistingDirectory(self, "Выбор папки с кадрами")
        if path:
            self.recording_path_edit.setText(path)

    def _on_runner_log(self, message: str):
        logger.info("runner.log: %s", message)
        self.log_panel.log(message)

    def _on_screen_updated(self, image: np.ndarray, description: str):
        logger.info("runner.screen_updated: %s shape=%s", description, getattr(image, "shape", None))
        self._last_screen_image = image.copy()
        self.screen_preview.set_image(image, description)

    def _on_template_updated(self, image: np.ndarray, description: str):
        logger.info("runner.template_updated: %s shape=%s", description, getattr(image, "shape", None))
        # Переключаемся на изображение
        self.template_stack.setCurrentIndex(0)
        self.template_label.setText("Шаблон")
        self.template_preview.set_image(image, description)
    
    def _on_text_search_updated(self, text: str, description: str):
        logger.info("runner.text_search_updated: %s", description)
        # Переключаемся на текст
        self.template_stack.setCurrentIndex(1)
        self.template_label.setText("Поиск текста")
        self.text_search_edit.setPlainText(f'"{text}"')
        self.text_search_edit.setToolTip(description)

    def _on_match_detected(self, confidence: float, x: int, y: int, w: int, h: int):
        if self._last_screen_image is None:
            self.log_panel.log(
                f"Обнаружено совпадение {confidence:.1%} в области ({x}, {y}, {w}, {h})"
            )
            return
        image = self._last_screen_image.copy()
        color = (0, 255, 0)
        cv2.rectangle(image, (x, y), (x + w, y + h), color, 2)
        text = f"{confidence:.0%}"
        cv2.putText(
            image,
            text,
            (x, max(0, y - 5)),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.6,
            color,
            2,
            cv2.LINE_AA,
        )
        self.screen_preview.set_image(image, "Совпадение")
        self.log_panel.log(
            f"Совпадение {confidence:.1%} в области ({x}, {y}, {w}, {h})"
        )

    def _on_progress_changed(self, current: int, total: int, label: str):
        logger.info("runner.progress: %s/%s label=%s", current, total, label)
        if total > 0:
            value = max(0, min(100, int(current / total * 100)))
            self.progress_bar.setValue(value)
        if label:
            self.status_label.setText(label)

    def _on_action_event(self, message: str):
        logger.info("runner.step: %s", message)
        item = QListWidgetItem(message)
        self.actions_list.addItem(item)
        self.actions_list.scrollToItem(item)
        while self.actions_list.count() > self._max_actions:
            self.actions_list.takeItem(0)

    def _on_state_changed(self, state: str):
        logger.info("runner.state_changed: %s", state)
        if state == "starting":
            self.status_label.setText("Запуск")
        elif state == "running":
            self.status_label.setText("Работает")
        elif state == "stopping":
            self.status_label.setText("Остановка")
        elif state == "finished":
            self.status_label.setText("Завершено")
        elif state == "error":
            self.status_label.setText("Ошибка")
        elif state == "stopped":
            self.status_label.setText("Остановлен")

    def _on_finished(self, success: bool):
        logger.info("runner.finished: success=%s stop_requested=%s", success, self._stop_requested)
        self.start_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)
        self.playback_controls.set_enabled_controls(False)
        self.log_toolbar.stop_timer()
        if self._stop_requested and not success:
            self.progress_bar.setValue(0)
            self._stop_requested = False
            return
        self.progress_bar.setValue(100 if success else 0)
        if success:
            self.log_panel.log("Сценарий завершён успешно")
        else:
            self.log_panel.log("Сценарий завершён")
        self._stop_requested = False
    
    # ===== Новые обработчики =====
    
    def _on_history_script_selected(self, path: str):
        """Скрипт выбран из истории."""
        self.script_path_edit.setText(path)
    
    def _on_validate_clicked(self):
        """Валидация проекта."""
        if validate_project is None:
            self.log_panel.log("Модуль validate_project недоступен")
            return
        
        script_path = self.script_path_edit.text().strip()
        if not script_path:
            self.log_panel.log("Укажите путь к скрипту для валидации")
            return
        
        # Пытаемся найти JSON проекта
        p = Path(script_path)
        project_json = None
        
        if p.suffix == ".py":
            potential_json = p.with_suffix(".json")
            if potential_json.exists():
                project_json = potential_json
            else:
                jsons = list(p.parent.glob("*.json"))
                if jsons:
                    project_json = jsons[0]
        elif p.suffix == ".json":
            project_json = p
        
        if project_json is None:
            self.log_panel.log("Не найден JSON-файл проекта")
            return
        
        self.log_panel.log(f"Валидация проекта: {project_json.name}")
        is_valid, errors = validate_project(str(project_json))
        
        if is_valid:
            self.log_panel.log("✅ Проект валиден")
            QMessageBox.information(self, "Валидация", "Проект валиден!")
        else:
            self.log_panel.log(f"❌ Найдено ошибок: {len(errors)}")
            for err in errors:
                self.log_panel.log(f"  - {err}")
            QMessageBox.warning(
                self, 
                "Валидация", 
                f"Найдено ошибок: {len(errors)}\n\n" + "\n".join(errors[:5])
            )
    
    def _on_pause_toggled(self, paused: bool):
        """Пауза/возобновление воспроизведения."""
        if self.runner:
            self.runner.set_paused(paused)
            self.log_panel.log("Пауза" if paused else "Возобновление")
    
    def _on_speed_changed(self, speed: float):
        """Изменение скорости воспроизведения."""
        if self.runner:
            self.runner.set_speed(speed)
            self.log_panel.log(f"Скорость: {speed:.1f}x")
    
    def _toggle_pause(self):
        """Переключение паузы (для горячей клавиши)."""
        if self.runner and self.stop_btn.isEnabled():
            current = self.playback_controls.is_paused()
            self.playback_controls.pause_btn.setChecked(not current)
            self._on_pause_toggled(not current)
    
    def _on_clear_log(self):
        """Очистка лога."""
        self.log_panel.clear()
        self.actions_list.clear()
        self.log_panel.log("Лог очищен")
    
    def _on_export_log(self, path: str):
        """Экспорт лога в файл."""
        try:
            with open(path, "w", encoding="utf-8") as f:
                # Экспортируем историю лога
                f.write(f"=== Automation Manager Log ===\n")
                f.write(f"Elapsed time: {self.log_toolbar.get_elapsed_time()}\n\n")
                
                # Действия
                f.write("=== Actions ===\n")
                for i in range(self.actions_list.count()):
                    item = self.actions_list.item(i)
                    f.write(f"{item.text()}\n")
                
                f.write("\n=== Log ===\n")
                f.write(self.log_panel.toPlainText())
            
            self.log_panel.log(f"Лог экспортирован: {path}")
        except Exception as e:
            self.log_panel.log(f"Ошибка экспорта: {e}")
