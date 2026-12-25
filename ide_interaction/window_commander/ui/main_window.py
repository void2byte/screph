"""WindowCommander composition and cooperative close during input."""

from PySide6.QtCore import QEvent, QTimer, Qt, Slot
from PySide6.QtWidgets import QMainWindow, QTabWidget

from .window_tab import WindowTab
from .interaction_tab import InteractionTab
from .settings_tab import SettingsTab
from ..core.window_manager import WindowManager


class MainWindow(QMainWindow):
    def __init__(self, logger, settings_manager):
        super().__init__()
        self.logger, self.settings_manager = logger, settings_manager
        self._closing = False
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.resize(760, 650)
        self.window_manager = WindowManager(logger)
        self.tab_widget = QTabWidget()
        self.setCentralWidget(self.tab_widget)
        self.settings_tab = SettingsTab(logger, settings_manager)
        self.window_manager.apply_settings(self.settings_tab.settings)
        self.window_tab = WindowTab(logger, self.window_manager)
        self.interaction_tab = InteractionTab(logger, self.window_manager)
        for widget in (self.window_tab, self.interaction_tab, self.settings_tab):
            self.tab_widget.addTab(widget, "")
        self.window_tab.window_selected.connect(self.on_window_selected)
        self.settings_tab.settings_changed.connect(self.on_settings_changed)
        self.interaction_tab.busy_changed.connect(self._input_busy)
        self.retranslate_ui()
        # A persisted HWND is not an enduring target identity. Select it each session.

    @Slot(dict)
    def on_window_selected(self, info):
        self.interaction_tab.update_window_info()
        if info:
            self.tab_widget.setCurrentIndex(1)

    @Slot(dict)
    def on_settings_changed(self, settings):
        self.window_manager.apply_settings(settings)
        self.interaction_tab.apply_settings(settings)

    @Slot(bool)
    def _input_busy(self, busy):
        self.tab_widget.setTabEnabled(0, not busy)
        self.tab_widget.setTabEnabled(2, not busy)
        if self._closing and not busy:
            QTimer.singleShot(0, self.close)

    def closeEvent(self, event):
        if self.interaction_tab.busy:
            self._closing = True
            event.ignore()
            self.interaction_tab.cancel()
            return
        self.interaction_tab.controller.shutdown()
        event.accept()

    def retranslate_ui(self):
        self.setWindowTitle(self.tr("Window Commander - Взаимодействие с окнами"))
        self.tab_widget.setTabText(0, self.tr("Выбор окна"))
        self.tab_widget.setTabText(1, self.tr("Отправка команд"))
        self.tab_widget.setTabText(2, self.tr("Настройки"))

    def changeEvent(self, event):
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)
