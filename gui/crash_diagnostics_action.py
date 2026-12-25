"""Main-menu toggle for the detailed level of crash diagnostics.

The action reflects and changes ``logging.crash_reports.detailed_enabled``,
the same preference as the logging settings page, and applies it at once:
``sync_gui_crash_diagnostics`` installs or removes the GUI recorder. An
environment variable or a debug run fixes the level for the process; the
action then shows that state and is disabled.
"""

from __future__ import annotations

import logging

from PySide6.QtCore import QCoreApplication, QT_TRANSLATE_NOOP
from PySide6.QtGui import QAction

from gui.crash_diagnostics import sync_gui_crash_diagnostics
from settings_modules.history_ui_actions import user_settings_action
from utils.crash_reporting import (
    DETAILED_DIAGNOSTICS_SETTING,
    get_crash_report_manager,
    get_detailed_crash_diagnostics,
)


logger = logging.getLogger(__name__)
_CONTEXT = "CrashDiagnosticsAction"


def _text(source: str) -> str:
    return QCoreApplication.translate(_CONTEXT, source)


class DetailedCrashDiagnosticsAction(QAction):
    def __init__(self, settings_manager, parent=None) -> None:
        super().__init__(parent)
        self.settings_manager = settings_manager
        self.setObjectName("detailedCrashDiagnosticsAction")
        self.setCheckable(True)
        # ``triggered`` is user activation only; refresh() may set the state.
        self.triggered.connect(self._on_triggered)
        self.refresh()

    def refresh(self) -> None:
        """Show the current level; also the retranslation path."""
        state = get_detailed_crash_diagnostics(self.settings_manager)
        reporting = get_crash_report_manager() is not None
        self.setChecked(state.active)
        self.setEnabled(reporting and state.user_controllable)
        if not reporting:
            text = _text(QT_TRANSLATE_NOOP(
                "CrashDiagnosticsAction",
                "Подробная диагностика сбоев (сохранение отчётов выключено)",
            ))
        elif state.source == "environment":
            text = _text(QT_TRANSLATE_NOOP(
                "CrashDiagnosticsAction",
                "Подробная диагностика сбоев (задана SCREPH_CRASH_DIAGNOSTICS)",
            ))
        elif state.source == "debug_run":
            text = _text(QT_TRANSLATE_NOOP(
                "CrashDiagnosticsAction",
                "Подробная диагностика сбоев (запуск с --verbose)",
            ))
        else:
            text = _text(QT_TRANSLATE_NOOP("CrashDiagnosticsAction", "Подробная диагностика сбоев"))
        self.setText(text)
        hint = _text(
            QT_TRANSLATE_NOOP(
                "CrashDiagnosticsAction",
                "Записывать последние щелчки, клавиши и окна для разбора сбоев. Замедляет "
                "отклик интерфейса; по умолчанию выключено.",
            )
        )
        self.setToolTip(hint)
        self.setStatusTip(hint)

    @user_settings_action
    def _store(self, enabled: bool) -> None:
        self.settings_manager.set_setting(DETAILED_DIAGNOSTICS_SETTING, enabled)

    def _on_triggered(self, checked: bool) -> None:
        try:
            self._store(bool(checked))
            sync_gui_crash_diagnostics(self.settings_manager)
        except Exception:
            logger.exception("Failed to change detailed crash diagnostics")
        self.refresh()


def install_detailed_crash_diagnostics_action(
    menu, settings_manager, parent
) -> DetailedCrashDiagnosticsAction:
    action = DetailedCrashDiagnosticsAction(settings_manager, parent)
    menu.addAction(action)
    # The settings page or an agent may change the preference meanwhile.
    menu.aboutToShow.connect(action.refresh)
    return action


__all__ = [
    "DetailedCrashDiagnosticsAction",
    "install_detailed_crash_diagnostics_action",
]
