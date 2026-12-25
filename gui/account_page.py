"""Personal account composition; authentication remains owned by auth."""

import logging

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QTabWidget, QVBoxLayout, QWidget

from gui.account_updates import AccountUpdatesWidget, UpdateCheckController


class AccountPage(QWidget):
    def __init__(self, account_widget, settings_manager, *, support_available, parent=None):
        super().__init__(parent)
        self._cleaned_up = False
        self.account_widget = account_widget
        self.settings_manager = settings_manager
        self.support_available = support_available
        self.support_widget = None
        self.support_session_provider = None
        self.support_view_configurator = None
        self.tabs = QTabWidget(self)
        self.tabs.setObjectName("accountSections")
        self.tabs.addTab(account_widget, "")
        self.updates_controller = UpdateCheckController(settings_manager, self)
        self.updates_widget = AccountUpdatesWidget(settings_manager, self, controller=self.updates_controller)
        self.tabs.addTab(self.updates_widget, "")
        if support_available:
            self.tabs.addTab(QWidget(self.tabs), "")
        QVBoxLayout(self).addWidget(self.tabs)
        self.tabs.currentChanged.connect(self._section_changed)
        self.retranslate_ui()

    def _section_changed(self, index):
        if index == 2 and self.support_available and self.support_widget is None:
            from auth.chat.widget import DeveloperSupportChatWidget

            placeholder = self.tabs.widget(2)
            self.support_widget = DeveloperSupportChatWidget(
                auth_manager=getattr(self.account_widget, "auth_manager", None),
                settings_manager=self.settings_manager,
                session=self.support_session_provider() if self.support_session_provider else None,
                parent=self.tabs,
            )
            if self.support_view_configurator:
                self.support_view_configurator(self.support_widget)
            self.tabs.blockSignals(True)
            self.tabs.removeTab(2)
            self.tabs.insertTab(2, self.support_widget, self.tr("Поддержка"))
            self.tabs.setCurrentIndex(2)
            self.tabs.blockSignals(False)
            placeholder.deleteLater()

    def open_section(self, section):
        if self._cleaned_up:
            return False
        indices = {"profile": 0, "updates": 1, "support": 2}
        if section not in indices or (section == "support" and not self.support_available):
            return False
        self.tabs.setCurrentIndex(indices[section])
        return True

    def retranslate_ui(self):
        self.tabs.setTabText(0, self.tr("Аккаунт"))
        self.tabs.setTabText(1, self.tr("Обновления"))
        if self.support_available:
            self.tabs.setTabText(2, self.tr("Поддержка"))
        for widget in (self.account_widget, self.updates_widget, self.support_widget):
            translate = getattr(widget, "retranslate_ui", None)
            if callable(translate):
                translate()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()

    def cleanup(self):
        if self._cleaned_up:
            return
        self._cleaned_up = True
        # Disconnect chat from authentication before shutting down its owner.
        for widget in (self.support_widget, self.updates_controller, self.account_widget):
            cleanup = getattr(widget, "cleanup", None)
            if callable(cleanup):
                try:
                    cleanup()
                except Exception:
                    logging.getLogger(__name__).exception("Account section cleanup failed")
