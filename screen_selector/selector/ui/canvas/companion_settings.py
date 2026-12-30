"""The non-modal display controls shared by the toolbar and the agent monitor."""

from __future__ import annotations

from dataclasses import replace
from functools import partial

from PySide6.QtCore import QEvent, QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel, QTabWidget, QVBoxLayout, QWidget,
)

from screen_selector.selector.domain.companion_preferences import CompanionPreferences


class CompanionSettings(QDialog):
    """Apply a single explicit change at a time. Opening the window writes nothing."""

    def __init__(self, owner):
        super().__init__(owner.window)
        self.owner = owner
        self.setObjectName("canvasCompanionSettings")
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        layout = QVBoxLayout(self)
        self.enabled = QCheckBox()
        self.enabled.setObjectName("companionEnabled")
        self.enabled.toggled.connect(owner.button.setChecked)
        layout.addWidget(self.enabled)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs)
        self.motion = self._page()
        self.other = self._page()
        self.conversation = self._page()
        self.checks = {}
        for name in ("travel", "camera", "laser", "spotlight", "gestures", "idle"):
            self._check(self.motion, name)
        self._check(self.other, "preview")
        self._check(self.other, "collapsed")
        self._check(self.other, "detail")
        self._check(self.other, "inspect")
        self._check(self.other, "beside")
        size = QFormLayout()
        self.size_label = QLabel()
        self.preview_size = QComboBox()
        self.preview_size.setObjectName("companionPreviewSize")
        for value in ("small", "normal", "large"):
            self.preview_size.addItem("", value)
        self.preview_size.currentIndexChanged.connect(self._size)
        self.size_label.setBuddy(self.preview_size)
        size.addRow(self.size_label, self.preview_size)
        self.other.layout().addLayout(size)
        self.description = QLabel()
        self.description.setWordWrap(True)
        self.other.layout().addWidget(self.description)
        for name in ("voice", "speak", "memories"):
            self._check(self.conversation, name)
        for page in (self.motion, self.other, self.conversation):
            page.layout().addStretch()
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.close)
        self.defaults = buttons.addButton("", QDialogButtonBox.ButtonRole.ResetRole)
        self.defaults.clicked.connect(self._restore)
        layout.addWidget(buttons)
        self._translate()
        self.refresh()

    def _page(self):
        page = QWidget()
        QVBoxLayout(page).setSpacing(10)
        self.tabs.addTab(page, "")
        return page

    def _check(self, page, name):
        check = QCheckBox()
        check.setObjectName("companion_" + name)
        check.toggled.connect(partial(self._change, name))
        self.checks[name] = check
        page.layout().addWidget(check)

    @staticmethod
    def _show_value(box, value):
        with QSignalBlocker(box):
            box.setChecked(value)

    def refresh(self):
        owner = self.owner
        enabled = owner.button.isChecked()
        self._show_value(self.enabled, enabled)
        self.enabled.setEnabled(owner.button.isEnabled() and owner.button.isCheckable())
        preferences = owner.preferences
        for key, value in preferences.payload().items():
            if key != "size":
                self._show_value(self.checks[key], value)
        with QSignalBlocker(self.preview_size):
            self.preview_size.setCurrentIndex(self.preview_size.findData(preferences.size))
        self.motion.setEnabled(enabled)
        self.other.setEnabled(owner.monitor is not None)
        for control in (self.size_label, self.preview_size, self.checks["collapsed"], self.checks["detail"],
                        self.checks["inspect"]):
            control.setEnabled(preferences.preview)
        self.checks["beside"].setEnabled(preferences.preview and enabled)
        contact = owner.contact
        self.conversation.setEnabled(contact is not None and enabled)
        if contact:
            choices = contact.choices
            self._show_value(self.checks["voice"], choices.input == "voice")
            self._show_value(self.checks["speak"], choices.speak)
            self._show_value(self.checks["memories"], choices.memories)
            self.checks["voice"].setEnabled(getattr(owner.window, "ui_manager", None) is not None)

    def _change(self, name, checked):
        if name in ("voice", "speak", "memories"):
            contact = self.owner.contact
            change = {"input": "voice" if checked else "text"} if name == "voice" else {name: checked}
            contact.choose(replace(contact.choices, **change))
        else:
            self.owner.set_preferences(replace(self.owner.preferences, **{name: checked}))

    def _size(self, index):
        self.owner.set_preferences(replace(self.owner.preferences, size=self.preview_size.itemData(index)))

    def _restore(self):
        self.owner.set_preferences(CompanionPreferences())
        if self.owner.contact is not None:
            from .companion_talk import TalkChoices
            self.owner.contact.choose(TalkChoices())

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self._translate()

    def _translate(self):
        self.setWindowTitle(self.tr("Скреп и работа агента"))
        self.enabled.setText(self.tr("Показывать Скрепа"))
        self.tabs.setTabText(0, self.tr("На холсте"))
        self.tabs.setTabText(1, self.tr("Другой кадр"))
        self.tabs.setTabText(2, self.tr("Разговор"))
        self.checks["travel"].setText(self.tr("Подлетать к месту правки"))
        self.checks["camera"].setText(self.tr("Приближать правку и возвращать общий вид"))
        self.checks["laser"].setText(self.tr("Обводить контуры лазером"))
        self.checks["spotlight"].setText(self.tr("Светить прожектором и подсвечивать результаты"))
        self.checks["gestures"].setText(self.tr("Показывать рукой и отвечать жестами"))
        self.checks["idle"].setText(self.tr("Менять позу и место в ожидании"))
        self.checks["preview"].setText(self.tr("Показывать кадр агента внизу слева"))
        self.checks["collapsed"].setText(self.tr("Сворачивать миниатюру в значок"))
        self.checks["detail"].setText(self.tr("Приближать мелкие правки внутри миниатюры"))
        self.checks["inspect"].setText(self.tr("Показывать координаты под указателем"))
        self.checks["beside"].setText(self.tr("Подлетать к монитору и работать рядом"))
        self.size_label.setText(self.tr("Размер"))
        self.preview_size.setItemText(0, self.tr("Компактный"))
        self.preview_size.setItemText(1, self.tr("Обычный"))
        self.preview_size.setItemText(2, self.tr("Крупный"))
        self.description.setText(self.tr(
            "Щелчок по миниатюре меняет кадры местами. Повторный щелчок возвращает ваш кадр. Это работает и без Скрепа."))
        self.checks["voice"].setText(self.tr("Начинать диктовку по щелчку на Скрепе"))
        self.checks["speak"].setText(self.tr("Читать ответы вслух"))
        self.checks["memories"].setText(self.tr("Показывать последний ответ"))
        self.defaults.setText(self.tr("По умолчанию"))
