"""Standalone development launcher for the desktop-owned LLM settings UI."""

from __future__ import annotations

import logging
import sys

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QApplication
from ui_common.qt_application import create_application

from gui.llm_settings_tab import LLMSettingsTab
from settings_modules.settings_manager import SettingsManager


def main() -> int:
    if not logging.getLogger().hasHandlers():
        from logging_config import ensure_logging_configured

        ensure_logging_configured(log_level=logging.INFO)
    app = create_application(sys.argv)
    window = LLMSettingsTab(settings_manager=SettingsManager.instance())
    window.setWindowTitle(
        QCoreApplication.translate("LLMSettingsTab", "Подключения к моделям")
    )
    window.resize(860, 900)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
