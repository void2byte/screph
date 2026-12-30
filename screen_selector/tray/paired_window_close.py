"""Closing one window of a Screph process can close its partner window too.

Every process has the workspace (Selector) and the "Settings and tools"
window; several processes often run side by side. When the user closes one of
the two while the other is open, the tray (the owner of both) asks whether to
close the other one as well, unless the choice is remembered in
``main.paired_window_close`` (``ask``, ``both``, ``single``).

Only a close the user started in the window system (title bar, Alt+F4,
taskbar) asks: such a ``QCloseEvent`` is spontaneous. Programmatic closes of
the application exit, an update, agents and scenarios never ask.
"""

from __future__ import annotations

import logging

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QTimer
from PySide6.QtWidgets import QCheckBox, QMessageBox
from shiboken6 import isValid

logger = logging.getLogger(__name__)

SETTING_KEY = "main.paired_window_close"
ASK, BOTH, SINGLE, CANCEL = "ask", "both", "single", "cancel"


def window_open(window) -> bool:
    return bool(
        window is not None
        and isValid(window)
        and window.isVisible()
        and not getattr(window, "_selector_close_accepted", False)
        and not getattr(window, "_selector_closing", False)
    )


class PairedWindowClose(QObject):
    """Event filter on both windows of the process, owned by the tray."""

    def __init__(self, tray):
        super().__init__(tray)
        self._tray = tray

    def watch(self, window) -> None:
        if window is not None and isValid(window):
            window.installEventFilter(self)

    def eventFilter(self, watched, event):
        if event.type() != QEvent.Type.Close or not event.spontaneous():
            return False
        tray = self._tray
        if getattr(tray, "_cleanup_started", False) or getattr(tray, "_shutdown_admitted", False):
            return False
        selector, settings = tray.selector_window, tray.management_window
        if watched is selector and selector is not None:
            other, closing_selector = settings, True
        elif watched is settings and settings is not None:
            other, closing_selector = selector, False
        else:
            return False
        if not window_open(other):
            return False
        choice = self.choice(watched, closing_selector=closing_selector)
        if choice == CANCEL:
            event.ignore()
            return True
        if choice == SINGLE:
            return False
        if closing_selector:
            # The workspace still runs its own save checks and may stay open.
            QTimer.singleShot(0, lambda: self._close_settings_after(watched))
            return False
        if other.close():
            return False
        # The workspace kept itself open (the user chose to stay): keep both.
        event.ignore()
        return True

    def _close_settings_after(self, selector) -> None:
        if isValid(selector) and selector.isVisible() and not getattr(
            selector, "_selector_close_accepted", False
        ):
            return
        settings = self._tray.management_window
        if window_open(settings):
            settings.close()

    def choice(self, window, *, closing_selector: bool) -> str:
        settings_manager = getattr(self._tray, "settings_manager", None)
        remembered = settings_manager.get_setting(SETTING_KEY, ASK, expected_type=str)
        if remembered in {BOTH, SINGLE}:
            return remembered
        return self.ask(window, closing_selector=closing_selector)

    def ask(self, window, *, closing_selector: bool) -> str:
        from ai_agent.external.window_titles import process_details

        box = QMessageBox(window)
        box.setObjectName("pairedWindowCloseDialog")
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle(QCoreApplication.translate("PairedWindowClose", "Закрыть оба окна?"))
        box.setText(
            QCoreApplication.translate("PairedWindowClose", "Закрыть также окно «Настройки и инструменты» этого экземпляра Screph?")
            if closing_selector
            else QCoreApplication.translate("PairedWindowClose", "Закрыть также рабочее окно этого экземпляра Screph?")
        )
        box.setInformativeText(process_details())
        both = box.addButton(QCoreApplication.translate("PairedWindowClose", "Закрыть оба окна"), QMessageBox.ButtonRole.AcceptRole)
        single = box.addButton(QCoreApplication.translate("PairedWindowClose", "Только это окно"), QMessageBox.ButtonRole.DestructiveRole)
        cancel = box.addButton(QCoreApplication.translate("PairedWindowClose", "Отмена"), QMessageBox.ButtonRole.RejectRole)
        both.setObjectName("pairedWindowCloseBoth")
        single.setObjectName("pairedWindowCloseSingle")
        cancel.setObjectName("pairedWindowCloseCancel")
        box.setDefaultButton(both)
        box.setEscapeButton(cancel)
        remember = QCheckBox(
            QCoreApplication.translate("PairedWindowClose", "Запомнить выбор (изменить: Настройки трея → При закрытии одного из окон)"),
            box,
        )
        remember.setObjectName("pairedWindowCloseRemember")
        box.setCheckBox(remember)
        box.exec()
        clicked = box.clickedButton()
        choice = BOTH if clicked is both else SINGLE if clicked is single else CANCEL
        if choice != CANCEL and remember.isChecked():
            settings_manager = getattr(self._tray, "settings_manager", None)
            if settings_manager is None or settings_manager.set_setting(SETTING_KEY, choice) is False:
                logger.error("Paired window close choice was not saved: %s", choice)
        box.deleteLater()
        return choice
