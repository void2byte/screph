"""A narrow lifecycle scenario on the window created by the regular main.py."""
from __future__ import annotations

import traceback

from PySide6.QtCore import QObject, QTimer

from .execution import ScenarioExecution


class MainWindowLifecycleExecution(ScenarioExecution):
    def __init__(self, context, parent=None):
        super().__init__(parent)
        self.context = context
        self.window = context.application.main_window
        self.tray = context.application.tray_app
        self.original_visible = self.window.isVisible()
        self.original_row = self.window.nav_list.currentRow()
        self.pages = {name: getattr(self.window, name, None)
                      for name in ("account_widget", "account_page")}
        self.support_widget = self.window.account_page.support_widget
        self.selector = self.tray.selector_window
        self.selector_visible = self.selector is not None and self.selector.isVisible()
        self.signals = []
        self.connection = None
        self.records = []
        self.done = False
        self.phase = "close"
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._advance)

    def start(self):
        try:
            self.connection = self.window.translation_manager.language_changed.connect(self.signals.append)
            self.window.show()
            # A Close of the sole user window now exits Screph. Reopen testing
            # therefore keeps another real application surface visible.
            if self.selector is None or not self.selector.isVisible():
                self.selector = self.tray.show_selector_window(
                    learning_workspace_root=self.context.application._selector_learning_workspace_root,
                )
            if self.selector is None or not self.selector.isVisible():
                raise RuntimeError("Не удалось открыть Selector для проверки нескольких окон")
            self.timer.start(0)
        except Exception as error:
            self._finish(str(error), traceback.format_exc())

    def cancel(self):
        self._finish("Lifecycle-сценарий отменён")

    def _advance(self):
        if self.done:
            return
        try:
            if self.phase == "close":
                self.window.close()
                self.phase = "hidden"
            elif self.phase == "hidden":
                if self.window.isVisible() or self.window._cleanup_started or self.tray._cleanup_started:
                    raise RuntimeError("Скрытие закрыло ресурсы или оставило окно видимым")
                if self.tray.selector_window is not self.selector:
                    raise RuntimeError("Закрытие главного окна заменило Selector")
                if not self.selector.isVisible():
                    raise RuntimeError("Закрытие главного окна скрыло Selector")
                # The tray menu's own "Settings" entry and its dispatch.
                self.tray._actions["settings"].trigger()
                self.phase = "reopened"
            else:
                if not self.window.isVisible() or self.tray.management_window is not self.window:
                    raise RuntimeError("Tray не открыл прежнее management window")
                if self.window._cleanup_started or self.tray._cleanup_started:
                    raise RuntimeError("Повторно открыто уже завершённое окно")
                for name, page in self.pages.items():
                    if getattr(self.window, name, None) is not page:
                        raise RuntimeError("При скрытии заменена страница " + name)
                if self.window.account_page.support_widget is not self.support_widget:
                    raise RuntimeError("При скрытии заменён чат поддержки")
                language = self.window.translation_manager.get_current_language()
                before = len(self.signals)
                self.window.translation_manager.language_changed.emit(language)
                if len(self.signals) != before + 1 or self.signals[-1] != language:
                    raise RuntimeError("Потеряна независимая подписка language_changed")
                if self.tray.current_language != language:
                    raise RuntimeError("Tray больше не получает language_changed")
                self.records.append({"cycle": len(self.records) + 1,
                                     "same_window": True, "pages_preserved": True,
                                     "independent_subscriber": True, "language": language})
                if len(self.records) == 3:
                    self._finish()
                    return
                self.phase = "close"
            self.timer.start(80)
        except Exception as error:
            self._finish(str(error), traceback.format_exc())

    def _finish(self, error="", details=""):
        if self.done:
            return
        self.done = True
        self.timer.stop()
        try:
            if self.connection is not None:
                QObject.disconnect(self.connection)
                self.connection = None
            self.window.nav_list.setCurrentRow(self.original_row)
            self.window.setVisible(self.original_visible)
            if self.selector is not None and not self.selector_visible:
                self.selector.hide()
        except Exception:
            details += "\nRestoration: " + traceback.format_exc()
            error = error or "Ошибка восстановления lifecycle-сценария"
        if error:
            self.failed.emit(error, details)
        else:
            self.completed.emit({
                "cycles": self.records,
                "account_type": type(self.pages["account_widget"]).__name__,
                "support_created": self.support_widget is not None,
                "selector_checked": True,
                "final_cleanup": "qualified separately by focused owner tests; process exit is owned by Test Lab",
            })
