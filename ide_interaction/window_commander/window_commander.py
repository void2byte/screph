#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""
WindowCommander - an application for interacting with Windows windows.
Allows choosing windows and sending them commands and text without activation.

Author: Cascade AI
Date: 2025-04-09
"""

import os
import sys
import logging
import datetime
import subprocess
from pathlib import Path

if __name__ == "__main__":  # before every other project import: a loaded module cannot be replaced
    from runtime.program_changes.startup import activate_worker

    activate_worker()

from PySide6.QtWidgets import QApplication

from ide_interaction.code_interaction import CodeInteractionBase
from ide_interaction.runtime_paths import get_window_commander_log_dir
from settings_modules.settings_manager import SettingsManager

from .ui.main_window import MainWindow
from screph_process.messages import translate


# Logging setup
def setup_logging():
    # Create the logs folder if it does not exist
    logs_dir = get_window_commander_log_dir()
    logs_dir.mkdir(parents=True, exist_ok=True)

    # Build the log file name with the current date
    log_filename = os.path.join(
        str(logs_dir),
        f"window_commander_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.log",
    )

    # Configure the logger
    logging.basicConfig(
        level=logging.DEBUG,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
        handlers=[
            logging.FileHandler(log_filename, encoding="utf-8"),
            logging.StreamHandler(),
        ],
    )

    # Create a logger for the module
    logger = logging.getLogger("window_commander")
    logger.info(
        f"Launching the WindowCommander application. The log will be saved to {log_filename}"
    )
    return logger


class WindowCommanderInteraction(CodeInteractionBase):
    mode = "window_commander"
    display_name = "Window Commander"

    def open(self, workspace: Path | None = None) -> bool:
        try:
            subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "ide_interaction.window_commander.window_commander",
                ]
            )
            return True
        except Exception:
            logging.getLogger("window_commander").exception(
                "Failed to open Window Commander"
            )
            return False


def check_dependencies():
    """
    Checking that dependencies are present.

    Returns:
        tuple: (bool, str) - Check result and message
    """
    missing_deps = []

    try:
        import PySide6
    except ImportError:
        missing_deps.append("PySide6")

    if missing_deps:
        return False, translate(
            "CodeIntegrationMessages",
            "Отсутствуют необходимые библиотеки: {items}",
        ).format(items=', '.join(missing_deps))

    return True, translate("CodeIntegrationMessages", "Все зависимости установлены")


def main():
    """Main function for launching the application"""
    # Configure logging
    logger = setup_logging()

    # Check the dependencies
    deps_ok, deps_message = check_dependencies()
    if not deps_ok:
        logger.error(f"Error while checking dependencies: {deps_message}")
        print(f"Error: {deps_message}")
        print(
            "Run Window Commander from Screph or from a prepared dev/runtime "
            "environment; the system pip is not used as the default path."
        )
        return

    logger.info(deps_message)

    try:
        # Run the Qt application
        app = QApplication(sys.argv)
        app.setApplicationName("Window Commander")

        settings_manager = SettingsManager.instance()
        from i18n.translation_manager import get_translation_manager

        get_translation_manager(settings_manager).enable_settings_auto_reload()
        app.aboutToQuit.connect(settings_manager.flush_pending_save)

        # Create the main window
        window = MainWindow(logger, settings_manager)

        # Show the main window
        window.show()

        # Print information about the launch
        logger.info("The Window Commander application launched successfully")

        # Run the application main loop
        sys.exit(app.exec())
    except Exception as e:
        logger.error(f"Error while launching the application: {str(e)}", exc_info=True)


if __name__ == "__main__":
    main()
