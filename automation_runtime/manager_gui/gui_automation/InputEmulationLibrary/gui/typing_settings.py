"""User-owned text input preferences; no transport or action execution."""

from PySide6.QtCore import QCoreApplication

from PySide6.QtWidgets import QCheckBox, QComboBox, QFormLayout, QLabel, QWidget


class TypingSettingsWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        form = QFormLayout(self)
        form.setContentsMargins(0, 0, 0, 0)
        self.profile_label = QLabel(self)
        self.profile = QComboBox(self)
        self.profile.setObjectName("inputTypingProfile")
        self.profile.addItem("", "exact")
        self.profile.addItem("", "humanlike")
        self.profile_label.setBuddy(self.profile)
        form.addRow(self.profile_label, self.profile)
        self.layout_label = QLabel(self)
        self.keyboard_layout = QComboBox(self)
        self.keyboard_layout.setObjectName("inputKeyboardLayout")
        self.keyboard_layout.addItem("English (US)", "en_US")
        self.keyboard_layout.addItem(QCoreApplication.translate('TypingSettingsWidget', 'Русская'), "ru_RU")
        self.layout_label.setBuddy(self.keyboard_layout)
        form.addRow(self.layout_label, self.keyboard_layout)
        self.errors = QCheckBox(self)
        self.errors.setObjectName("inputTypingErrors")
        self.pauses = QCheckBox(self)
        self.pauses.setObjectName("inputTypingRandomPauses")
        self.pauses.setChecked(True)
        form.addRow(self.errors)
        form.addRow(self.pauses)
        self.hint = QLabel(self)
        self.hint.setWordWrap(True)
        form.addRow(self.hint)
        self.profile.currentIndexChanged.connect(self._refresh_enabled)
        self.retranslate_ui()
        self._refresh_enabled()

    def _refresh_enabled(self):
        humanlike = self.profile.currentData() == "humanlike"
        self.errors.setEnabled(humanlike)
        self.pauses.setEnabled(humanlike)

    def set_values(self, settings):
        self.profile.setCurrentIndex(self.profile.findData(settings["typing_profile"]))
        self.keyboard_layout.setCurrentIndex(self.keyboard_layout.findData(settings["keyboard_layout"]))
        self.errors.setChecked(settings["typing_errors"])
        self.pauses.setChecked(settings["typing_random_pauses"])
        self._refresh_enabled()

    def values(self):
        return {"typing_profile": self.profile.currentData(),
                "keyboard_layout": self.keyboard_layout.currentData(),
                "typing_errors": self.errors.isChecked(),
                "typing_random_pauses": self.pauses.isChecked()}

    def retranslate_ui(self):
        self.keyboard_layout.setItemText(1, QCoreApplication.translate('TypingSettingsWidget', 'Русская'))
        self.profile_label.setText(self.tr("Режим печати:"))
        self.profile.setItemText(0, self.tr("Точный"))
        self.profile.setItemText(1, self.tr("С имитацией поведения человека"))
        self.layout_label.setText(self.tr("Раскладка целевого компьютера:"))
        self.errors.setText(self.tr("Имитировать опечатки с исправлением"))
        self.pauses.setText(self.tr("Добавлять случайные паузы"))
        self.hint.setText(self.tr("Выберите раскладку, уже активную на целевом компьютере, и выключите Caps Lock. Изменения применяются со следующей операции ввода."))
