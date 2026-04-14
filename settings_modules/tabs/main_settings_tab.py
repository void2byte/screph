"""
Модуль с виджетом основных настроек для диалога настроек выбора элементов.
"""

import logging
from PySide6.QtCore import Qt, QEvent
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QGroupBox,
    QComboBox,
    QLabel,
    QHBoxLayout,
    QSizePolicy,
    QFormLayout,
    QCheckBox,
)

from settings_modules.tabs.base_settings_tab import BaseSettingsTab

logger = logging.getLogger(__name__)


class MainSettingsTab(BaseSettingsTab):
    """Вкладка общих настроек для диалога настроек выбора элементов"""

    def __init__(self, settings_manager, parent=None):
        """
        Инициализация вкладки основных настроек

        Args:
            settings_manager: Менеджер настроек
            parent: Родительский виджет
        """
        super().__init__(settings_manager, parent)
        self._init_ui()
        self._load_settings()

    def _init_ui(self):
        """Инициализация интерфейса"""
        layout = QVBoxLayout()
        self.setLayout(layout)

        # Группа настроек режима работы
        self.mode_group = QGroupBox(self.tr("Режим работы"))
        mode_layout = QFormLayout()
        mode_layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.mode_group.setLayout(mode_layout)

        self.mode_label = QLabel(self.tr("Режим после распознавания:"))
        self.mode_combo = QComboBox()
        self.mode_combo.addItems(
            [
                self.tr("Обычный режим"),
                self.tr("Копировать и скрыть"),
                self.tr("Копировать, очистить и скрыть"),
            ]
        )

        mode_layout.addRow(self.mode_label, self.mode_combo)

        layout.addWidget(self.mode_group)

        # Группа общих настроек голосовой аннотации
        self.va_group = QGroupBox(self.tr("Голосовая аннотация"))
        va_layout = QFormLayout()
        va_layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.va_group.setLayout(va_layout)

        self.va_quality_label = QLabel(self.tr("Качество записи:"))
        self.va_quality_combo = QComboBox()
        self.va_quality_combo.addItems(
            [self.tr("Низкое"), self.tr("Среднее"), self.tr("Высокое")]
        )
        va_layout.addRow(self.va_quality_label, self.va_quality_combo)

        self.va_auto_recognition_check = QCheckBox(
            self.tr("Автоматическое распознавание после записи")
        )
        va_layout.addRow(self.va_auto_recognition_check)

        layout.addWidget(self.va_group)

        # Группа настроек уведомлений (две колонки)
        self.notifications_group = QGroupBox(self.tr("Уведомления"))
        notifications_layout = QHBoxLayout()
        self.notifications_group.setLayout(notifications_layout)

        # Левая колонка - типы уведомлений
        left_col = QVBoxLayout()
        self.startup_notify = QCheckBox(self.tr("При запуске приложения"))
        self.capture_notify = QCheckBox(self.tr("При захвате экрана"))
        self.save_notify = QCheckBox(self.tr("При сохранении файла"))
        left_col.addWidget(self.startup_notify)
        left_col.addWidget(self.capture_notify)
        left_col.addWidget(self.save_notify)
        left_col.addStretch()

        # Правая колонка - звуковые эффекты
        right_col = QVBoxLayout()
        self.sound_enabled = QCheckBox(self.tr("Звуковые уведомления"))
        right_col.addWidget(self.sound_enabled)
        right_col.addStretch()

        notifications_layout.addLayout(left_col)
        notifications_layout.addLayout(right_col)

        layout.addWidget(self.notifications_group)

        layout.addStretch()

        # Подключаем сигналы
        self.mode_combo.currentIndexChanged.connect(self._on_settings_changed)
        self.va_quality_combo.currentIndexChanged.connect(self._on_settings_changed)
        self.va_auto_recognition_check.toggled.connect(self._on_settings_changed)

        # Сигналы для уведомлений
        self.startup_notify.toggled.connect(self._on_settings_changed)
        self.capture_notify.toggled.connect(self._on_settings_changed)
        self.save_notify.toggled.connect(self._on_settings_changed)
        self.sound_enabled.toggled.connect(self._on_settings_changed)

        self.retranslate_ui()
        self._apply_layout_standards()

    def _load_settings(self):
        """Загрузка настроек"""
        # Режим работы
        mode = self.settings_manager.get_setting("main.recognition_mode", 0)
        self.mode_combo.setCurrentIndex(mode)

        # Общие настройки голосовой аннотации
        quality_map = {"low": 0, "medium": 1, "high": 2}
        quality = self.settings_manager.get_setting(
            "voice_annotation.audio_quality", "medium"
        )
        self.va_quality_combo.setCurrentIndex(quality_map.get(quality, 1))

        auto_recognition = self.settings_manager.get_setting(
            "voice_annotation.auto_recognition", True
        )
        self.va_auto_recognition_check.setChecked(bool(auto_recognition))

        # Настройки уведомлений
        self.startup_notify.setChecked(
            self.settings_manager.get_setting("notifications.show_on_startup", True)
        )
        self.capture_notify.setChecked(
            self.settings_manager.get_setting("notifications.show_on_capture", True)
        )
        self.save_notify.setChecked(
            self.settings_manager.get_setting("notifications.show_on_save", True)
        )
        self.sound_enabled.setChecked(
            self.settings_manager.get_setting("notifications.sound_enabled", True)
        )

    def _on_settings_changed(self):
        """Обработчик изменения настроек"""
        settings = self.get_settings()
        self.settings_changed.emit(settings)

    def get_settings(self) -> dict:
        """Получение текущих настроек вкладки"""
        quality_keys = ["low", "medium", "high"]
        q_index = self.va_quality_combo.currentIndex()
        if 0 <= q_index < len(quality_keys):
            quality_key = quality_keys[q_index]
        else:
            quality_key = "medium"
        return {
            "main": {"recognition_mode": self.mode_combo.currentIndex()},
            "voice_annotation": {
                "audio_quality": quality_key,
                "auto_recognition": self.va_auto_recognition_check.isChecked(),
            },
            "notifications": {
                "show_on_startup": self.startup_notify.isChecked(),
                "show_on_capture": self.capture_notify.isChecked(),
                "show_on_save": self.save_notify.isChecked(),
                "sound_enabled": self.sound_enabled.isChecked(),
            },
        }

    def retranslate_ui(self):
        """Обновляет переводы интерфейса"""
        self.mode_group.setTitle(self.tr("Режим работы"))
        self.mode_label.setText(self.tr("Режим после распознавания:"))
        self.mode_combo.setItemText(0, self.tr("Обычный режим"))
        self.mode_combo.setItemText(1, self.tr("Копировать и скрыть"))
        self.mode_combo.setItemText(2, self.tr("Копировать, очистить и скрыть"))
        self.mode_combo.setToolTip(self.tr("Определяет поведение после распознавания"))

        self.va_group.setTitle(self.tr("Голосовая аннотация"))
        self.va_quality_label.setText(self.tr("Качество записи:"))
        self.va_quality_combo.setToolTip(
            self.tr("Качество аудиозаписи голосовой аннотации")
        )
        current_quality = self.va_quality_combo.currentIndex()
        self.va_quality_combo.clear()
        self.va_quality_combo.addItems(
            [self.tr("Низкое"), self.tr("Среднее"), self.tr("Высокое")]
        )
        self.va_quality_combo.setCurrentIndex(current_quality)
        self.va_auto_recognition_check.setText(
            self.tr("Автоматическое распознавание после записи")
        )
        self.va_auto_recognition_check.setToolTip(
            self.tr(
                "Если включено, распознавание запускается автоматически после завершения записи"
            )
        )

        # Уведомления
        self.notifications_group.setTitle(self.tr("Уведомления"))
        self.startup_notify.setText(self.tr("При запуске приложения"))
        self.capture_notify.setText(self.tr("При захвате экрана"))
        self.save_notify.setText(self.tr("При сохранении файла"))
        self.sound_enabled.setText(self.tr("Звуковые уведомления"))
        self.startup_notify.setToolTip(self.tr("Показывать уведомление при запуске"))
        self.capture_notify.setToolTip(self.tr("Показывать уведомление при захвате"))
        self.save_notify.setToolTip(self.tr("Показывать уведомление при сохранении"))
        self.sound_enabled.setToolTip(self.tr("Включать звуковые уведомления"))

    def changeEvent(self, event):
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    def _apply_layout_standards(self):
        if isinstance(self.layout(), QVBoxLayout):
            self.layout().setContentsMargins(12, 12, 12, 12)
            self.layout().setSpacing(8)
        for grp in (self.mode_group, self.va_group, self.notifications_group):
            lay = grp.layout()
            if lay:
                lay.setContentsMargins(8, 8, 8, 8)
                lay.setSpacing(8)
        for combo in (self.mode_combo, self.va_quality_combo):
            combo.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
            combo.setMinimumContentsLength(1)
