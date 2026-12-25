"""Window-message settings backed by the owning IDE settings provider."""

from PySide6.QtCore import QEvent, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ..settings_access import (
    WindowCommanderSettingsPayload,
    default_window_commander_settings,
    reset_legacy_window_commander_settings_file_if_present,
)


class SettingsTab(QWidget):
    settings_changed = Signal(dict)

    def __init__(self, logger, settings_manager):
        super().__init__()
        self.logger, self.settings_manager = logger, settings_manager
        reset_legacy_window_commander_settings_file_if_present()
        self.settings = WindowCommanderSettingsPayload.load(settings_manager).to_dict()
        layout = QVBoxLayout(self)
        self.description = QLabel()
        self.description.setWordWrap(True)
        layout.addWidget(self.description)
        self.form = QFormLayout()
        self.form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        layout.addLayout(self.form)
        self.char_delay_spin = QSpinBox()
        self.char_delay_spin.setRange(0, 100)
        self.default_delay_spin = QSpinBox()
        self.default_delay_spin.setRange(1, 10)
        self.click_duration_spin = QSpinBox()
        self.click_duration_spin.setRange(0, 500)
        self.message_timeout_spin = QSpinBox()
        self.message_timeout_spin.setRange(50, 2000)
        self.operation_timeout_spin = QSpinBox()
        self.operation_timeout_spin.setRange(1, 120)
        self.fields = {
            "char_delay": self.char_delay_spin,
            "default_delay": self.default_delay_spin,
            "click_duration": self.click_duration_spin,
            "message_timeout_ms": self.message_timeout_spin,
            "operation_timeout_s": self.operation_timeout_spin,
        }
        self.labels = {}
        for key, widget in self.fields.items():
            widget.setObjectName("windowSetting_" + key)
            label = QLabel()
            label.setBuddy(widget)
            self.labels[key] = label
            self.form.addRow(label, widget)
        self.clear_after_send = QCheckBox()
        self.clear_after_send.setObjectName("windowSetting_clear_after_send")
        self.form.addRow(self.clear_after_send)
        self.status_label = QLabel()
        layout.addWidget(self.status_label)
        buttons = QHBoxLayout()
        self.save_button, self.reset_button = QPushButton(), QPushButton()
        self.save_button.clicked.connect(self.save_settings_clicked)
        self.reset_button.clicked.connect(self.reset_settings_clicked)
        buttons.addWidget(self.save_button)
        buttons.addWidget(self.reset_button)
        layout.addLayout(buttons)
        layout.addStretch()
        self._load_widgets(self.settings)
        self.retranslate_ui()

    def _load_widgets(self, values):
        for key, widget in self.fields.items():
            widget.setValue(values[key])
        self.clear_after_send.setChecked(values["clear_after_send"])

    def get_current_settings(self):
        return {
            **{key: widget.value() for key, widget in self.fields.items()},
            "clear_after_send": self.clear_after_send.isChecked(),
        }

    def save_settings(self, values):
        return WindowCommanderSettingsPayload.from_mapping(values).persist(
            self.settings_manager
        )

    def save_settings_clicked(self):
        values = self.get_current_settings()
        if self.save_settings(values):
            self.settings = values
            self.settings_changed.emit(values)
            self.status_label.setText(self.tr("Настройки сохранены"))
        else:
            self.status_label.setText(self.tr("Не удалось сохранить настройки"))

    def reset_settings_clicked(self):
        self._load_widgets(default_window_commander_settings())

    def retranslate_ui(self):
        self.description.setText(
            self.tr(
                "Текст передаётся через WM_CHAR без изменения буфера обмена. "
                "Настройки фиксируются при запуске операции. Таймаут не означает, что сообщение не было доставлено."
            )
        )
        self.labels["char_delay"].setText(self.tr("Задержка между символами:"))
        self.labels["default_delay"].setText(
            self.tr("Задержка перед отправкой по умолчанию:")
        )
        self.labels["click_duration"].setText(self.tr("Длительность клика:"))
        self.labels["message_timeout_ms"].setText(self.tr("Таймаут одного сообщения:"))
        self.labels["operation_timeout_s"].setText(self.tr("Общее время отправки:"))
        for key in ("char_delay", "click_duration", "message_timeout_ms"):
            self.fields[key].setSuffix(self.tr(" мс"))
        for key in ("default_delay", "operation_timeout_s"):
            self.fields[key].setSuffix(self.tr(" сек"))
        self.clear_after_send.setText(
            self.tr("Очищать поле после передачи всех сообщений")
        )
        self.save_button.setText(self.tr("Сохранить настройки"))
        self.reset_button.setText(self.tr("Сбросить к значениям по умолчанию"))

    def changeEvent(self, event):
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)
