"""
Модуль содержит класс панели инструментов для приложения выделения элементов.
"""

import logging
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QPushButton,
    QGroupBox,
    QButtonGroup,
    QFrame,
    QLabel,
    QHBoxLayout,
    QSlider,
    QSizePolicy,
    QGridLayout,
    QScrollArea,
    QCheckBox,
    QToolButton,
    QMenu,
    QComboBox,
)
from PySide6.QtGui import (
    QIcon,
    QPixmap,
    QKeySequence,
    QShortcutEvent,
    QKeyEvent,
    QShortcut,
)
from PySide6.QtCore import Qt, Signal, QSignalBlocker, QSize
from PySide6.QtCore import QTimer
from typing import Dict
import os
from ide_interaction.extensions import iter_code_mode_entries
from optional_features.codegen import (
    CODEGEN_FALLBACK_MODE,
    is_codegen_mode_available,
)
from settings_modules.settings_manager import SettingsManager

logger = logging.getLogger(__name__)


class ToolsPanel(QWidget):
    """
    Панель инструментов с кнопками для выбора режима работы и других действий.
    """

    # Сигналы для уведомления о действиях пользователя
    mode_changed = Signal(str)
    delete_requested = Signal()
    screenshot_requested = Signal()
    save_requested = Signal()
    save_pyautogui_project_requested = Signal()  # Сохранить с PyAutoGUI
    save_clickermann_project_requested = Signal()  # Сохранить с Clickermann
    quick_save_requested = Signal()  # Быстрое сохранение
    load_requested = Signal()  # Новый сигнал
    update_background_requested = Signal()  # Обновление скриншота в окне canvas
    voice_annotation_requested = Signal()  # Сигнал для голосовой аннотации
    magnifier_toggle_requested = Signal(bool)  # Изменено
    # Добавляем сигналы управления масштабом
    zoom_in_requested = Signal()
    zoom_out_requested = Signal()
    reset_zoom_requested = Signal()
    zoom_value_changed = Signal(float)
    pan_x_changed = Signal(int)
    pan_y_changed = Signal(int)
    settings_requested = Signal()
    use_cv_toggled = Signal(bool)
    code_tool_toggled = Signal(bool)  # Сигнал включения инструмента кода
    code_tool_mode_changed = Signal(str)  # Сигнал смены редактора кода
    code_tool_open_requested = Signal()  # Сигнал открытия инструмента кода
    current_project_requested = Signal()
    automation_manager_requested = Signal()

    # Размеры кнопок
    BTN_WIDTH_L = 100
    BTN_WIDTH_M = 40
    BTN_WIDTH_S = 20
    BTN_HEIGHT = 20

    def __init__(self, parent=None, translation_manager=None):
        super().__init__(parent)
        self.setAutoFillBackground(True)
        self.translation_manager = translation_manager
        if self.translation_manager:
            self.translation_manager.register_widget(self)
        self._codegen_mode_available = is_codegen_mode_available()

        # Словарь для хранения кнопок режимов
        self.mode_buttons: Dict[str, QPushButton] = {}

        # Создаем основной макет
        self.layout = QVBoxLayout(self)
        self.layout.setContentsMargins(6, 6, 6, 6)
        self.layout.setSizeConstraint(
            QVBoxLayout.SizeConstraint.SetMinAndMaxSize
        )  # Виджет будет подстраиваться под размер содержимого
        try:
            from PySide6.QtWidgets import QSizePolicy

            self.setSizePolicy(
                QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred
            )  # Фиксируем ширину на уровне политики размера
        except Exception:
            pass

        self.modes_group = QGroupBox()
        self.modes_layout = QVBoxLayout(self.modes_group)
        self.actions_group = QGroupBox()
        self.actions_layout = QVBoxLayout(self.actions_group)
        # self.view_group = QGroupBox()
        # self.view_layout = QHBoxLayout(self.view_group)
        self.view_group = QGroupBox()
        self.view_layout = QVBoxLayout(self.view_group)  # Changed back to QVBoxLayout
        try:
            from PySide6.QtWidgets import QSizePolicy

            self.view_group.setSizePolicy(
                QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding
            )
            self.view_layout.setSpacing(6)
            self.view_layout.setContentsMargins(6, 6, 6, 6)
        except Exception:
            pass
        self.project_group = QGroupBox()
        self.project_layout = QVBoxLayout(self.project_group)
        self._current_project_name: str | None = None

        # Инициализация элементов UI
        self.init_ui()

        # Группы добавляются напрямую в основной макет
        self.layout.addWidget(self.modes_group)
        self.layout.addWidget(self.actions_group)
        self.layout.addWidget(self.view_group)
        self.layout.addStretch(1)
        self.layout.addWidget(self.project_group)

        self.retranslate_ui()

    def init_ui(self):
        """Инициализирует элементы интерфейса."""
        self.mode_buttons["select"] = QPushButton()
        self.mode_buttons["select"].clicked.connect(lambda: self.set_mode("select"))

        self.mode_buttons["select"].setFixedSize(self.BTN_WIDTH_L, self.BTN_HEIGHT)
        self.modes_layout.addWidget(self.mode_buttons["select"])
        self.select_shortcut = QShortcut(QKeySequence("S"), self)
        self.select_shortcut.activated.connect(lambda: self.set_mode("select"))

        self.mode_buttons["create"] = QPushButton()
        self.mode_buttons["create"].clicked.connect(lambda: self.set_mode("create"))

        self.mode_buttons["create"].setFixedSize(self.BTN_WIDTH_L, self.BTN_HEIGHT)
        self.modes_layout.addWidget(self.mode_buttons["create"])
        self.create_shortcut = QShortcut(QKeySequence("C"), self)
        self.create_shortcut.activated.connect(lambda: self.set_mode("create"))

        self.mode_buttons["create_ellipse"] = QPushButton()
        self.mode_buttons["create_ellipse"].clicked.connect(
            lambda: self.set_mode("create_ellipse")
        )

        self.mode_buttons["create_ellipse"].setFixedSize(
            self.BTN_WIDTH_L, self.BTN_HEIGHT
        )
        self.modes_layout.addWidget(self.mode_buttons["create_ellipse"])
        self.ellipse_shortcut = QShortcut(QKeySequence("E"), self)
        self.ellipse_shortcut.activated.connect(lambda: self.set_mode("create_ellipse"))

        self.mode_buttons["create_polygon"] = QPushButton()
        self.mode_buttons["create_polygon"].clicked.connect(
            lambda: self.set_mode("create_polygon")
        )

        self.mode_buttons["create_polygon"].setFixedSize(
            self.BTN_WIDTH_L, self.BTN_HEIGHT
        )
        self.modes_layout.addWidget(self.mode_buttons["create_polygon"])
        self.polygon_shortcut = QShortcut(QKeySequence("P"), self)
        self.polygon_shortcut.activated.connect(lambda: self.set_mode("create_polygon"))

        self.mode_buttons["create_lasso"] = QPushButton()
        self.mode_buttons["create_lasso"].clicked.connect(
            lambda: self.set_mode("create_lasso")
        )

        self.mode_buttons["create_lasso"].setFixedSize(
            self.BTN_WIDTH_L, self.BTN_HEIGHT
        )
        self.modes_layout.addWidget(self.mode_buttons["create_lasso"])
        self.lasso_shortcut = QShortcut(QKeySequence("L"), self)
        self.lasso_shortcut.activated.connect(lambda: self.set_mode("create_lasso"))
        self.mode_buttons["move"] = QPushButton()
        self.mode_buttons["move"].clicked.connect(lambda: self.set_mode("move"))

        self.mode_buttons["move"].setFixedSize(self.BTN_WIDTH_L, self.BTN_HEIGHT)
        self.modes_layout.addWidget(self.mode_buttons["move"])
        self.move_shortcut = QShortcut(QKeySequence("M"), self)
        self.move_shortcut.activated.connect(lambda: self.set_mode("move"))

        self.mode_buttons["resize"] = QPushButton()
        self.mode_buttons["resize"].clicked.connect(lambda: self.set_mode("resize"))

        self.mode_buttons["resize"].setFixedSize(self.BTN_WIDTH_L, self.BTN_HEIGHT)
        self.modes_layout.addWidget(self.mode_buttons["resize"])
        self.resize_shortcut = QShortcut(QKeySequence("R"), self)
        self.resize_shortcut.activated.connect(lambda: self.set_mode("resize"))

        self.mode_buttons["hierarchy"] = QPushButton()
        self.mode_buttons["hierarchy"].clicked.connect(
            lambda: self.set_mode("hierarchy")
        )

        self.mode_buttons["hierarchy"].setFixedSize(self.BTN_WIDTH_L, self.BTN_HEIGHT)
        self.modes_layout.addWidget(self.mode_buttons["hierarchy"])
        self.hierarchy_shortcut = QShortcut(QKeySequence("H"), self)
        self.hierarchy_shortcut.activated.connect(lambda: self.set_mode("hierarchy"))

        self.delete_btn = QPushButton()
        self.delete_btn.clicked.connect(self.delete_requested.emit)

        self.delete_btn.setFixedSize(self.BTN_WIDTH_L, self.BTN_HEIGHT)
        self.actions_layout.addWidget(self.delete_btn)
        self.delete_shortcut = QShortcut(QKeySequence("Del"), self)
        self.delete_shortcut.activated.connect(self.delete_requested.emit)

        self.update_bg_button = QPushButton()
        self.update_bg_button.clicked.connect(self.update_background_requested.emit)

        self.update_bg_button.setFixedSize(self.BTN_WIDTH_L, self.BTN_HEIGHT)
        self.actions_layout.addWidget(self.update_bg_button)
        # сочетание клавиш (Ctrl+Alt+S) обрабатывается в app_tray.py -> app.py launch_main_window()

        self.voice_annotate_btn = QPushButton()
        self.voice_annotate_btn.clicked.connect(self.voice_annotation_requested.emit)

        self.voice_annotate_btn.setFixedSize(self.BTN_WIDTH_L, self.BTN_HEIGHT)
        self.actions_layout.addWidget(self.voice_annotate_btn)
        self.voice_annotate_shortcut = QShortcut(QKeySequence("V"), self)
        self.voice_annotate_shortcut.activated.connect(
            self.voice_annotation_requested.emit
        )

        # Компоновка: Слева Zoom Slider, Центр Controls, Справа Pan Y Slider

        # 1. Zoom Slider (Vertical, Left)
        # self.zoom_slider = QSlider(Qt.Vertical)
        # self.zoom_slider.setRange(20, 600)
        # self.zoom_slider.setValue(100)
        # self.zoom_slider.setTickPosition(QSlider.TickPosition.NoTicks)
        # self.zoom_slider.setToolTip(self.tr("Масштаб холста"))
        # self.zoom_slider.valueChanged.connect(lambda v: self.zoom_value_changed.emit(float(v) / 100.0))
        # self.zoom_slider.setFixedWidth(18)
        # self.view_layout.addWidget(self.zoom_slider)

        # 2. Controls Column (Center)
        # center_col = QVBoxLayout()
        # center_col.setSpacing(6)
        # center_col.setContentsMargins(0, 0, 0, 0)
        # self.view_layout.addLayout(center_col)

        self.magnifier_btn = QPushButton()
        self.magnifier_btn.setCheckable(True)
        self.magnifier_btn.toggled.connect(self.on_magnifier_toggled)
        self.magnifier_btn.setFixedSize(self.BTN_WIDTH_L, self.BTN_HEIGHT)
        self.view_layout.addWidget(self.magnifier_btn)

        self.zoom_row_layout = QHBoxLayout()
        self.zoom_row_layout.setSpacing(4)
        self.zoom_row_layout.setContentsMargins(0, 0, 0, 0)
        self.zoom_plus_btn = QPushButton("+")
        self.zoom_plus_btn.setToolTip(self.tr("Увеличить масштаб холста"))
        self.zoom_plus_btn.clicked.connect(self.zoom_in_requested.emit)
        self.zoom_plus_btn.setFixedSize(self.BTN_WIDTH_S, self.BTN_HEIGHT)  # 20px width

        self.zoom_reset_btn = QPushButton("100%")
        self.zoom_reset_btn.setToolTip(self.tr("Сбросить масштаб до 100%"))
        self.zoom_reset_btn.clicked.connect(self.reset_zoom_requested.emit)
        self.zoom_reset_btn.setFixedSize(self.BTN_WIDTH_M, self.BTN_HEIGHT)

        self.zoom_minus_btn = QPushButton("−")
        self.zoom_minus_btn.setToolTip(self.tr("Уменьшить масштаб холста"))
        self.zoom_minus_btn.clicked.connect(self.zoom_out_requested.emit)
        self.zoom_minus_btn.setFixedSize(
            self.BTN_WIDTH_S, self.BTN_HEIGHT
        )  # 20px width

        self.zoom_row_layout.addWidget(self.zoom_plus_btn)
        self.zoom_row_layout.addWidget(self.zoom_reset_btn)
        self.zoom_row_layout.addWidget(self.zoom_minus_btn)
        self.zoom_row_layout.addStretch(1)
        self.view_layout.addLayout(self.zoom_row_layout)

        self.nav_label = QLabel(self.tr("Навигация"))  # Shortened label
        self.view_layout.addWidget(self.nav_label)

        # self.pan_x_slider = QSlider(Qt.Horizontal)
        # self.pan_x_slider.setRange(-100, 0)
        # self.pan_x_slider.setSingleStep(10)
        # self.pan_x_slider.setPageStep(50)
        # self.pan_x_slider.setToolTip(self.tr("Панорама по горизонтали"))
        # self.pan_x_slider.valueChanged.connect(self.pan_x_changed.emit)
        # center_col.addWidget(self.pan_x_slider)

        # Кнопка переключения полноэкранного режима
        self.fullscreen_btn = QPushButton()
        # Кнопка будет вызывать метод toggle_full_screen_mode у родительского MainWindow
        # Проверяем, что родитель существует и имеет нужный метод
        if self.parent() and hasattr(self.parent(), "toggle_full_screen_mode"):
            self.fullscreen_btn.clicked.connect(self.parent().toggle_full_screen_mode)
        else:
            logger.warning(
                "Не удалось подключить кнопку полноэкранного режима: родитель или метод не найдены."
            )
            self.fullscreen_btn.setEnabled(False)
        self.fullscreen_btn.setFixedSize(self.BTN_WIDTH_L, self.BTN_HEIGHT)
        self.view_layout.addWidget(self.fullscreen_btn)

        # self.view_layout.addLayout(center_col)

        # 3. Pan Y Slider (Vertical, Right)
        # self.pan_y_slider = QSlider(Qt.Vertical)
        # self.pan_y_slider.setRange(-100, 0)
        # self.pan_y_slider.setSingleStep(10)
        # self.pan_y_slider.setPageStep(50)
        # self.pan_y_slider.setToolTip(self.tr("Панорама по вертикали"))
        # self.pan_y_slider.valueChanged.connect(self.pan_y_changed.emit)
        # self.view_layout.addWidget(self.pan_y_slider)

        # Горячие клавиши для масштабирования
        self.zoom_in_shortcut = QShortcut(QKeySequence("Ctrl+="), self)
        self.zoom_in_shortcut.activated.connect(self.zoom_in_requested.emit)
        self.zoom_out_shortcut = QShortcut(QKeySequence("Ctrl+-"), self)
        self.zoom_out_shortcut.activated.connect(self.zoom_out_requested.emit)
        self.reset_zoom_shortcut = QShortcut(QKeySequence("Ctrl+0"), self)
        self.reset_zoom_shortcut.activated.connect(self.reset_zoom_requested.emit)

        # Установка ширины панели
        self.setFixedWidth(self.BTN_WIDTH_L + 20)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)

        # Создаем горячие клавиши для скриншота (F5) и сохранения (Ctrl+S)
        for g in [
            self.modes_group,
            self.actions_group,
            self.view_group,
            self.project_group,
        ]:
            g.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)

        self.new_project_btn = QPushButton()
        self.new_project_btn.clicked.connect(self.screenshot_requested.emit)

        self.new_project_btn.setFixedSize(self.BTN_WIDTH_L, self.BTN_HEIGHT)
        self.project_layout.addWidget(self.new_project_btn)
        self.new_project_shortcut = QShortcut(
            QKeySequence("F5"), self
        )  # Сигнал остается screenshot_requested
        self.new_project_shortcut.activated.connect(self.screenshot_requested.emit)

        self.save_btn = QPushButton()
        self.save_btn.clicked.connect(self.save_requested.emit)
        self.save_btn.setFixedSize(self.BTN_WIDTH_L, self.BTN_HEIGHT)
        self.project_layout.addWidget(self.save_btn)

        # Создаем QToolButton с выпадающим меню для вариантов сохранения
        self.save_tool_btn = QToolButton()
        self.save_tool_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.save_tool_btn.setFixedSize(self.BTN_WIDTH_L, self.BTN_HEIGHT)

        # Создаем меню сохранения
        self.save_menu = QMenu(self)
        self.save_action = self.save_menu.addAction(self.tr("Сохранить проект"))
        self.save_action.triggered.connect(self.save_requested.emit)

        self.save_pyautogui_action = self.save_menu.addAction(
            self.tr("Сохранить с PyAutoGUI")
        )
        self.save_pyautogui_action.triggered.connect(
            self.save_pyautogui_project_requested.emit
        )

        self.save_clickermann_action = self.save_menu.addAction(
            self.tr("Сохранить с Clickermann")
        )
        self.save_clickermann_action.triggered.connect(
            self.save_clickermann_project_requested.emit
        )

        self.save_menu.addSeparator()

        self.save_as_action = self.save_menu.addAction(self.tr("Сохранить как..."))
        self.save_as_action.triggered.connect(
            self.save_requested.emit
        )  # Используем save_requested

        self.save_menu.addSeparator()

        self.quick_save_action = self.save_menu.addAction(
            self.tr("Быстрое сохранение (Ctrl+S)")
        )
        self.quick_save_action.triggered.connect(self.quick_save_requested.emit)

        self.save_tool_btn.setMenu(self.save_menu)
        self.project_layout.addWidget(self.save_tool_btn)

        # Инструмент кода: чекбокс и кнопка на отдельных строках
        self.code_tool_layout = QVBoxLayout()
        self.code_tool_layout.setSpacing(4)
        self.code_tool_layout.setContentsMargins(0, 0, 0, 0)

        self.code_tool_mode_combo = QComboBox()
        self.code_tool_mode_combo.setFixedSize(self.BTN_WIDTH_L, self.BTN_HEIGHT)
        self.code_tool_mode_combo.currentIndexChanged.connect(
            self._on_code_tool_mode_combo_changed
        )
        self.code_tool_layout.addWidget(self.code_tool_mode_combo)

        self.code_tool_checkbox = QCheckBox()
        self.code_tool_checkbox.setChecked(False)
        self.code_tool_checkbox.toggled.connect(self.code_tool_toggled.emit)
        self.code_tool_layout.addWidget(self.code_tool_checkbox)

        self.code_tool_btn = QPushButton()
        self.code_tool_btn.setFixedSize(self.BTN_WIDTH_L, self.BTN_HEIGHT)
        self.code_tool_btn.clicked.connect(self.code_tool_open_requested.emit)
        self.code_tool_layout.addWidget(self.code_tool_btn)

        self.project_layout.addLayout(self.code_tool_layout)
        self._code_tool_timer = QTimer(self)
        self._code_tool_timer.setInterval(1000)
        self._code_tool_timer.timeout.connect(self._refresh_code_tool_controls)

        self.load_btn = QPushButton()
        self.load_btn.clicked.connect(self.load_requested.emit)

        self.load_btn.setFixedSize(self.BTN_WIDTH_L, self.BTN_HEIGHT)
        self.project_layout.addWidget(self.load_btn)

        self.settings_btn = QPushButton()
        self.settings_btn.clicked.connect(self.settings_requested.emit)

        self.settings_btn.setFixedSize(self.BTN_WIDTH_L, self.BTN_HEIGHT)
        self.project_layout.addWidget(self.settings_btn)

        self.current_project_label = QLabel()
        self.current_project_label.setFixedHeight(self.BTN_HEIGHT)
        self.project_layout.addWidget(self.current_project_label)

        self.current_project_btn = QPushButton()
        self.current_project_btn.clicked.connect(self.current_project_requested.emit)
        self.current_project_btn.setFixedSize(self.BTN_WIDTH_L, self.BTN_HEIGHT)
        self.project_layout.addWidget(self.current_project_btn)

        self.automation_runtime_btn = QPushButton()
        self.automation_runtime_btn.clicked.connect(
            self.automation_manager_requested.emit
        )
        self.automation_runtime_btn.setFixedSize(self.BTN_WIDTH_L, self.BTN_HEIGHT)
        self.project_layout.addWidget(self.automation_runtime_btn)

        self._code_tool_timer.start()
        self._refresh_code_tool_controls()

        # Устанавливаем расширенный фокус, чтобы получать события клавиатуры
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def set_zoom_slider_scale(self, scale: float):
        try:
            value = int(round(max(0.2, min(6.0, float(scale))) * 100))
            self.zoom_slider.setValue(value)
        except Exception:
            pass

    def set_mode(self, mode):
        """
        Устанавливает режим работы и отправляет сигнал об изменении.

        Args:
            mode: Режим работы ("select", "create", "move", "resize", "hierarchy")
        """
        logger.debug(f"Выбран режим: {mode}")
        self.mode_changed.emit(mode)
        self.set_current_mode_display(mode)

    def set_current_mode_display(self, mode_name: str):
        """Обновляет отображение кнопок режимов, выделяя активный."""
        for name, button in self.mode_buttons.items():
            if name == mode_name:
                button.setStyleSheet(
                    "background-color: palette(highlight); color: palette(highlighted-text); border: 1px solid palette(dark);"
                )
                button.setDown(
                    True
                )  # Можно использовать setDown для более "встроенного" вида
            else:
                button.setStyleSheet("")  # Сброс стиля для неактивных кнопок
                button.setDown(False)
        logger.debug(f"ToolsPanel: Отображение режима обновлено на '{mode_name}'")

    def on_magnifier_toggled(self, checked: bool):
        logger.debug(f"Magnifier button toggled: {checked}")
        self.magnifier_toggle_requested.emit(checked)  # Изменено

    def set_code_tool_autostart_checked(self, checked: bool):
        blocker = QSignalBlocker(self.code_tool_checkbox)
        self.code_tool_checkbox.setChecked(bool(checked))
        del blocker

    def set_magnifier_button_checked(self, checked: bool):
        self.magnifier_btn.setChecked(checked)

    def keyPressEvent(self, event):
        """
        Обрабатывает нажатия клавиш на клавиатуре.

        Args:
            event: Событие клавиатуры (QKeyEvent)
        """
        # Передаем событие родительскому классу для обработки стандартных событий
        super().keyPressEvent(event)

    def set_current_project_name(self, name: str | None):
        self._current_project_name = name or ""
        label_text = self.tr("Текущий проект: ") + (self._current_project_name or "—")
        if hasattr(self, "current_project_label"):
            self.current_project_label.setText(label_text)

    def _code_mode_entries(self) -> list[tuple[str, str]]:
        entries: list[tuple[str, str]] = [
            ("Trae", "trae"),
            ("PearAI", "pearai"),
            ("Codex VS Code", "codex_vscode"),
        ]
        if self._codegen_mode_available:
            entries.append(("Screph Code", "codegen"))
        known_modes = {mode for _, mode in entries}
        for label, mode in iter_code_mode_entries():
            if mode not in known_modes:
                entries.append((label, mode))
                known_modes.add(mode)
        return entries

    def _code_mode_badge(self, mode: str) -> str:
        normalized = str(mode or "").strip().lower()
        if normalized == "codegen":
            return self.tr("Встроенный")
        return self.tr("Внешний")

    def _format_code_mode_label(self, label: str, mode: str) -> str:
        base_label = str(label or mode or "").strip() or str(mode or "").strip()
        return f"{base_label} [{self._code_mode_badge(mode)}]"

    def _get_selected_code_tool_mode(self) -> str:
        try:
            settings = SettingsManager.instance()
            if hasattr(settings, "reload_if_changed"):
                settings.reload_if_changed()
            return str(settings.get_setting("code.mode", "pearai") or "pearai")
        except Exception:
            return "pearai"

    def _get_code_mode_base_label(self, mode: str) -> str:
        normalized = str(mode or "").strip().lower()
        for label, entry_mode in self._code_mode_entries():
            if str(entry_mode or "").strip().lower() == normalized:
                return str(label or entry_mode or "").strip()
        return str(mode or "").strip() or "IDE"

    def _sync_code_tool_mode_combo(
        self, selected_mode: str | None = None, force: bool = False
    ) -> None:
        if not hasattr(self, "code_tool_mode_combo"):
            return

        target_mode = str(selected_mode or self._get_selected_code_tool_mode() or "pearai")
        entries = self._code_mode_entries()
        target_modes = tuple(str(mode or "") for _, mode in entries)
        previous_modes = getattr(self, "_code_tool_combo_modes", tuple())
        current_mode = str(
            self.code_tool_mode_combo.currentData() or self.code_tool_mode_combo.currentText() or ""
        )
        should_rebuild = force or target_modes != previous_modes

        blocker = QSignalBlocker(self.code_tool_mode_combo)
        if should_rebuild:
            self.code_tool_mode_combo.clear()
            for label, mode in entries:
                self.code_tool_mode_combo.addItem(
                    self._format_code_mode_label(label, mode), mode
                )
            self._code_tool_combo_modes = target_modes

        if current_mode != target_mode or should_rebuild:
            index = self.code_tool_mode_combo.findData(target_mode)
            if index < 0:
                fallback_mode = CODEGEN_FALLBACK_MODE
                fallback_index = self.code_tool_mode_combo.findData(fallback_mode)
                if fallback_index < 0:
                    fallback_index = 0
                index = fallback_index
                fallback_data = self.code_tool_mode_combo.itemData(index)
                resolved_mode = str(fallback_data or fallback_mode or "").strip()
                if resolved_mode:
                    try:
                        SettingsManager.instance().set_setting("code.mode", resolved_mode)
                    except Exception:
                        logger.exception(
                            "Не удалось обновить code.mode после удаления режима"
                        )
            if index >= 0:
                self.code_tool_mode_combo.setCurrentIndex(index)
        del blocker

    def _on_code_tool_mode_combo_changed(self, index: int) -> None:
        if index < 0 or not hasattr(self, "code_tool_mode_combo"):
            return
        selected_mode = str(self.code_tool_mode_combo.itemData(index) or "").strip()
        if not selected_mode:
            return
        self.code_tool_mode_changed.emit(selected_mode)
        self._refresh_code_tool_controls()

    def set_pan_x_range(self, min_x: int, max_x: int):
        if hasattr(self, "pan_x_slider"):
            self.pan_x_slider.setMinimum(int(min_x))
            self.pan_x_slider.setMaximum(int(max_x))
            self.pan_x_slider.setEnabled(min_x != max_x)

    def set_pan_y_range(self, min_y: int, max_y: int):
        if hasattr(self, "pan_y_slider"):
            self.pan_y_slider.setMinimum(int(min_y))
            self.pan_y_slider.setMaximum(int(max_y))
            self.pan_y_slider.setEnabled(min_y != max_y)

    def set_pan_slider_values(self, x: int | None = None, y: int | None = None):
        if x is not None and hasattr(self, "pan_x_slider"):
            blocker = QSignalBlocker(self.pan_x_slider)
            self.pan_x_slider.setValue(int(x))
        if y is not None and hasattr(self, "pan_y_slider"):
            blocker = QSignalBlocker(self.pan_y_slider)
            self.pan_y_slider.setValue(int(y))

    def retranslate_ui(self):
        w = 0
        try:
            w = int(
                SettingsManager.instance().get_setting(
                    "ui.tooltip_max_width_px", 380, expected_type=int
                )
            )
        except Exception:
            w = 380
        self.modes_group.setTitle(self.tr("Режимы"))
        self.actions_group.setTitle(self.tr("Действия"))
        self.view_group.setTitle(self.tr("Просмотр"))
        self.project_group.setTitle(self.tr("Проект"))
        self.mode_buttons["select"].setText(self.tr("Выбрать (S)"))
        tip_select = self.tr(
            "<html><body><div style='width:{w}px'>Выбор элементов на холсте. ЛКМ — выбрать; клик по пустому месту — снять выделение. Горячая клавиша: S.</div></body></html>"
        )
        self.mode_buttons["select"].setToolTip(tip_select.format(w=w))
        self.mode_buttons["create"].setText(self.tr("▭ Прямоугольник (C)"))
        tip_create = self.tr(
            "<html><body><div style='width:{w}px'>Создание прямоугольника: ЛКМ — начать, потяните мышью — размер, отпустите — создать. Минимальные размеры (selection.min_width, selection.min_height) настраиваются во вкладке 'Настройки' → 'Выделение'. После создания элемент выбирается и открывается виджет голосовой аннотации. Горячая клавиша: C.</div></body></html>"
        )
        self.mode_buttons["create"].setToolTip(tip_create.format(w=w))
        self.mode_buttons["create_ellipse"].setText(self.tr("◯ Эллипс (E)"))
        tip_ellipse = self.tr(
            "<html><body><div style='width:{w}px'>Создание эллипса: ЛКМ — начать, потяните мышью — размер, отпустите — создать. После создания элемент выбирается и открывается виджет голосовой аннотации. Горячая клавиша: E.</div></body></html>"
        )
        self.mode_buttons["create_ellipse"].setToolTip(tip_ellipse.format(w=w))
        self.mode_buttons["create_polygon"].setText(self.tr("⬠ Полигон (P)"))
        tip_polygon = self.tr(
            "<html><body><div style='width:{w}px'>Создание полигона: кликайте для добавления вершин; наведите курсор к стартовой точке и кликните для замыкания или выполните двойной клик. Параметры замыкания (selection.geometry.close_polygon_default) и радиус примагничивания к стартовой точке (selection.geometry.close_snap_radius) настраиваются во вкладке 'Настройки' → 'Выделение' → 'Геометрия'. После создания элемент выбирается и открывается виджет голосовой аннотации. Горячая клавиша: P.</div></body></html>"
        )
        self.mode_buttons["create_polygon"].setToolTip(tip_polygon.format(w=w))
        self.mode_buttons["create_lasso"].setText(self.tr("✏️ Лассо (L)"))
        tip_lasso = self.tr(
            "<html><body><div style='width:{w}px'>Свободное лассо: удерживайте ЛКМ и рисуйте контур, отпустите для завершения (минимум 3 точки). Автозамыкание (selection.geometry.always_close_lasso) и упрощение контура (selection.geometry.path_simplify_tolerance) настраиваются во вкладке 'Настройки' → 'Выделение' → 'Геометрия'. После создания элемент выбирается и открывается виджет голосовой аннотации. Горячая клавиша: L.</div></body></html>"
        )
        self.mode_buttons["create_lasso"].setToolTip(tip_lasso.format(w=w))
        self.mode_buttons["move"].setText(self.tr("Переместить (M)"))
        tip_move = self.tr(
            "<html><body><div style='width:{w}px'>Перемещение элемента: ЛКМ по элементу — выбрать; потяните для переноса. Для полигонов/путей перемещаются все точки. По окончании перемещения выполняется автосохранение. Горячая клавиша: M.</div></body></html>"
        )
        self.mode_buttons["move"].setToolTip(tip_move.format(w=w))
        self.mode_buttons["resize"].setText(self.tr("Изменить размер (R)"))
        tip_resize = self.tr(
            "<html><body><div style='width:{w}px'>Изменение размера/вершин: перетяните маркеры рамки; для полигона/пути перетаскивайте вершины. Размер маркеров вершин (selection.geometry.vertex_handle_size) и ширина хитов для путей (selection.geometry.path_hit_width) настраиваются во вкладке 'Настройки' → 'Выделение' → 'Геометрия'. ПКМ — контекстное меню вершин (вставка/удаление). Enter — вставить вершину в ближайший сегмент. По окончании — автосохранение. Горячая клавиша: R.</div></body></html>"
        )
        self.mode_buttons["resize"].setToolTip(tip_resize.format(w=w))
        self.mode_buttons["hierarchy"].setText(self.tr("Иерархия (H)"))
        tip_hierarchy = self.tr(
            "<html><body><div style='width:{w}px'>Режим работы с иерархией элементов. Горячая клавиша: H.</div></body></html>"
        )
        self.mode_buttons["hierarchy"].setToolTip(tip_hierarchy.format(w=w))
        self.delete_btn.setText(self.tr("Удалить (Del)"))
        tip_delete = self.tr(
            "<html><body><div style='width:{w}px'>Удалить выбранный элемент. Запрашивает подтверждение, обновляет дерево и холст, выполняет автосохранение. Горячая клавиша: Del.</div></body></html>"
        )
        self.delete_btn.setToolTip(tip_delete.format(w=w))
        self.update_bg_button.setText(self.tr("Обновить фон (Ctrl+Alt+S)"))
        tip_update_bg = self.tr(
            "<html><body><div style='width:{w}px'>Сделать новый скриншот экрана и установить его как фон холста, не удаляя элементы. Горячая клавиша: Ctrl+Alt+S.</div></body></html>"
        )
        self.update_bg_button.setToolTip(tip_update_bg.format(w=w))
        self.voice_annotate_btn.setText(self.tr("Голос. аннот. (V)"))
        self._refresh_code_tool_controls()

    def _refresh_code_tool_controls(self):
        w = 380
        # logger.debug(f"ToolsPanel: SettingsManager ID: {id(SettingsManager.instance())}")
        try:
            settings = SettingsManager.instance()
            if hasattr(settings, "reload_if_changed"):
                settings.reload_if_changed()
            w = int(settings.get_setting("ui.tooltip_max_width_px", 380, expected_type=int))
        except Exception:
            settings = None
            w = 380
        current_mode = self._get_selected_code_tool_mode()
        self._sync_code_tool_mode_combo(current_mode)
        display_name = None
        try:
            from ide_interaction.code_interaction import CodeInteractionManager

            # Создаем экземпляр и получаем display_name через get_display_name(),
            # который теперь корректно возвращает имя активного backend-а
            display_name = CodeInteractionManager().get_display_name()
            # logger.debug(f"ToolsPanel: Got display name '{display_name}' from CodeInteractionManager")
        except Exception as e:
            # logger.error(f"ToolsPanel: Error getting display name: {e}")
            pass
        if not display_name:
            display_name = self._get_code_mode_base_label(current_mode)

        code_tool_badge = self._code_mode_badge(current_mode)
        current_mode_label = self._format_code_mode_label(display_name, current_mode)

        combo_tip = self.tr(
            "<html><body><div style='width:{w}px'>Выбор редактора кода для этой панели и вкладки настроек IDE. Список дублирует настройку <b>Редактор кода</b> из общих настроек Screph и сохраняет значение в <code>code.mode</code>. Текущий выбор: <b>{current_mode_label}</b>. Встроенный режим открывает редактор внутри Screph, внешние режимы запускают соответствующую IDE или интеграцию. Этот выбор влияет на кнопку ниже и на автозапуск редактора после сохранения проекта, но не меняет формат автоматизации проекта.</div></body></html>"
        ).format(w=w, current_mode_label=current_mode_label)
        checkbox_tip = self.tr(
            "<html><body><div style='width:{w}px'>Если опция включена, после сохранения проекта Screph автоматически откроет выбранный редактор <b>{display_name}</b> и, где это поддерживается, подготовит для него контекст текущего проекта. Текущий тип редактора: <b>{code_tool_badge}</b>. Опция использует тот же глобальный выбор редактора, что и вкладка настроек IDE. Она не меняет формат автоматизации, не сохраняет проект сама по себе и влияет только на действие после успешного сохранения.</div></body></html>"
        ).format(w=w, display_name=display_name, code_tool_badge=code_tool_badge)
        button_tip = self.tr(
            "<html><body><div style='width:{w}px'>Открывает выбранный редактор <b>{display_name}</b> для текущего проекта. Если проект уже сохранён, используется его папка; если ещё нет, открывается рабочая директория по умолчанию для automation runtime. Кнопка не выполняет сохранение, не меняет формат автоматизации и всегда использует редактор, выбранный в списке выше и во вкладке настроек IDE.</div></body></html>"
        ).format(w=w, display_name=display_name)

        if hasattr(self, "code_tool_mode_combo"):
            self.code_tool_mode_combo.setToolTip(combo_tip)
        if hasattr(self, "code_tool_checkbox"):
            self.code_tool_checkbox.setText(
                self.tr("Автостарт: {display_name}").format(
                    display_name=display_name
                )
            )
            self.code_tool_checkbox.setToolTip(checkbox_tip)
        if hasattr(self, "code_tool_btn"):
            self.code_tool_btn.setText(str(display_name))
            self.code_tool_btn.setToolTip(button_tip)
        tip_voice = self.tr(
            "<html><body><div style='width:{w}px'>Запуск голосовой аннотации для выбранного элемента. Если элемент не выбран — будет показано уведомление. Горячая клавиша: V.</div></body></html>"
        )
        self.voice_annotate_btn.setToolTip(tip_voice.format(w=w))
        self.magnifier_btn.setText(self.tr("Лупа (Ctrl+M)"))
        tip_magnifier = self.tr(
            "<html><body><div style='width:{w}px'>Показать/скрыть экранную лупу для точного выбора и редактирования. Горячая клавиша: Ctrl+M.</div></body></html>"
        )
        self.magnifier_btn.setToolTip(tip_magnifier.format(w=w))
        # Кнопки масштабирования: символы и центр "100%"
        if hasattr(self, "zoom_plus_btn"):
            tip_zoom_plus = self.tr(
                "<html><body><div style='width:{w}px'>Увеличить масштаб холста. Обновляет статус‑бар значением масштаба.</div></body></html>"
            )
            self.zoom_plus_btn.setToolTip(tip_zoom_plus.format(w=w))
        if hasattr(self, "zoom_reset_btn"):
            self.zoom_reset_btn.setText("100%")
            tip_zoom_reset = self.tr(
                "<html><body><div style='width:{w}px'>Сбросить масштаб до 100%. Обновляет статус‑бар.</div></body></html>"
            )
            self.zoom_reset_btn.setToolTip(tip_zoom_reset.format(w=w))
        if hasattr(self, "zoom_minus_btn"):
            tip_zoom_minus = self.tr(
                "<html><body><div style='width:{w}px'>Уменьшить масштаб холста. Обновляет статус‑бар.</div></body></html>"
            )
            self.zoom_minus_btn.setToolTip(tip_zoom_minus.format(w=w))
        self.fullscreen_btn.setText(self.tr("Полный экран (F11)"))
        tip_fullscreen = self.tr(
            "<html><body><div style='width:{w}px'>Переключить полноэкранный режим: скрывает док‑панели и меню, включает безрамочный режим. Повторное нажатие — выход и восстановление панелей. Горячая клавиша: F11.</div></body></html>"
        )
        self.fullscreen_btn.setToolTip(tip_fullscreen.format(w=w))
        self.new_project_btn.setText(self.tr("Новый проект (F5)"))
        tip_new_project = self.tr(
            "<html><body><div style='width:{w}px'>Создать новый проект из скриншота экрана: очистит текущие элементы и обновит фон. При несохраненных изменениях спросит подтверждение. Горячая клавиша: F5.</div></body></html>"
        )
        self.new_project_btn.setToolTip(tip_new_project.format(w=w))
        self.save_btn.setText(self.tr("Сохранить"))
        tip_save = self.tr(
            "<html><body><div style='width:{w}px'>Сохранить проект текущим способом.</div></body></html>"
        )
        self.save_btn.setToolTip(tip_save.format(w=w))
        self.save_tool_btn.setText(self.tr("Формат ▼"))
        tip_save_menu = self.tr(
            "<html><body><div style='width:{w}px'>Формат автоматизации: PyAutoGUI, Clickermann и быстрые команды.</div></body></html>"
        )
        self.save_tool_btn.setToolTip(tip_save_menu.format(w=w))
        # Обновляем тексты пунктов меню
        if hasattr(self, "save_action"):
            self.save_action.setText(self.tr("Сохранить проект"))
        if hasattr(self, "save_pyautogui_action"):
            self.save_pyautogui_action.setText(self.tr("Сохранить с PyAutoGUI"))
        if hasattr(self, "save_clickermann_action"):
            self.save_clickermann_action.setText(
                self.tr("Сохранить с Clickermann")
            )
        if hasattr(self, "save_as_action"):
            self.save_as_action.setText(self.tr("Сохранить как..."))
        if hasattr(self, "quick_save_action"):
            self.quick_save_action.setText(self.tr("Быстрое сохранение (Ctrl+S)"))
        self.load_btn.setText(self.tr("Загрузить (Ctrl+O)"))
        tip_load = self.tr(
            "<html><body><div style='width:{w}px'>Загрузить элементы из JSON‑файла: текущие данные будут очищены, статус‑бар обновится. Горячая клавиша: Ctrl+O.</div></body></html>"
        )
        self.load_btn.setToolTip(tip_load.format(w=w))
        if hasattr(self, "settings_btn"):
            self.settings_btn.setText(self.tr("Настройки"))
            tip_settings = self.tr(
                "<html><body><div style='width:{w}px'>Открыть диалог настроек селектора. Ключевые параметры: selection.min_width, selection.min_height, selection.geometry.close_polygon_default, selection.geometry.close_snap_radius, selection.geometry.always_close_lasso, selection.geometry.path_simplify_tolerance, selection.geometry.vertex_handle_size, selection.geometry.path_hit_width.</div></body></html>"
            )
            self.settings_btn.setToolTip(tip_settings.format(w=w))
        if hasattr(self, "pan_x_slider"):
            tip_pan_x = self.tr(
                "<html><body><div style='width:{w}px'>Панорама по горизонтали: смещает изображение относительно вида; доступно, если изображение больше области просмотра.</div></body></html>"
            )
            self.pan_x_slider.setToolTip(tip_pan_x.format(w=w))
        if hasattr(self, "pan_y_slider"):
            tip_pan_y = self.tr(
                "<html><body><div style='width:{w}px'>Панорама по вертикали: смещает изображение относительно вида; доступно, если изображение больше области просмотра.</div></body></html>"
            )
            self.pan_y_slider.setToolTip(tip_pan_y.format(w=w))

        current_name = self._current_project_name or "—"
        if hasattr(self, "current_project_label"):
            label_text = self.tr("Текущий проект: ") + current_name
            self.current_project_label.setText(label_text)
        if hasattr(self, "current_project_btn"):
            self.current_project_btn.setText(self.tr("Текущий проект"))
        if hasattr(self, "automation_runtime_btn"):
            self.automation_runtime_btn.setText(self.tr("Automation Runtime"))
