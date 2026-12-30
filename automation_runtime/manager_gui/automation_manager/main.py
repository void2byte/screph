from __future__ import annotations

import logging
import os
import sys
from pathlib import Path
from PySide6.QtCore import QtMsgType, qInstallMessageHandler
from PySide6.QtWidgets import QApplication

from utils.app_paths import get_runtime_file


def _qt_message_handler(mode, context, message):
    if "QPainter" in message:
        return
    logger = logging.getLogger("automation_manager.qt")
    if mode == QtMsgType.QtWarningMsg:
        print(f"Qt Warning: {message}", file=sys.stderr)
        logger.warning(message)
    elif mode == QtMsgType.QtCriticalMsg:
        print(f"Qt Critical: {message}", file=sys.stderr)
        logger.error(message)
    elif mode == QtMsgType.QtFatalMsg:
        print(f"Qt Fatal: {message}", file=sys.stderr)
        logger.critical(message)


qInstallMessageHandler(_qt_message_handler)


def _setup_logging() -> Path | None:
    try:
        log_level = os.environ.get("AM_LOG_LEVEL", "INFO").strip().upper()
        level = getattr(logging, log_level, logging.INFO)

        from logging_config import (
            AUTOMATION_MANAGER_FILE_LOGGING,
            setup_logging,
        )

        log_file = None
        log_path_env = os.environ.get("AM_LOG_FILE", "").strip()
        log_to_file_env = os.environ.get("AM_LOG_TO_FILE", "").strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }
        if log_path_env or AUTOMATION_MANAGER_FILE_LOGGING or log_to_file_env:
            if log_path_env:
                log_file = str(Path(log_path_env).expanduser())
            else:
                log_file = str(
                    get_runtime_file(
                        "automation_runtime",
                        "manager_gui",
                        "automation_manager",
                        "logs",
                        "automation_manager.log",
                    )
                )

        setup_logging(
            log_level=level,
            log_file=log_file,
            clear_log=os.environ.get("AM_LOG_CLEAR", "").strip().lower() in {"1", "true", "yes", "on"},
        )

        if log_file:
            logging.getLogger("automation_manager").info("File logging enabled: %s", log_file)
            return Path(log_file)
        return None
    except Exception:
        return None


def _ensure_project_root_on_syspath() -> None:
    try:
        try:
            from .config import get_project_root
            project_root = get_project_root()
        except Exception:
            if getattr(sys, "frozen", False):
                exe_dir = Path(sys.executable).resolve().parent
                project_root = exe_dir.parent if exe_dir.name.lower() == "automation_manager" else exe_dir
            else:
                here = Path(__file__).resolve()
                project_root = None
                for parent in here.parents:
                    if (parent / "automation_runtime").is_dir():
                        project_root = parent
                        break
                if project_root is None:
                    project_root = here.parents[3]
        if str(project_root) not in sys.path:
            sys.path.insert(0, str(project_root))
    except Exception:
        pass


def main() -> None:
    _ensure_project_root_on_syspath()
    _setup_logging()
    logger = logging.getLogger("automation_manager")
    logger.info("Starting Automation Manager (pid=%s, exe=%s)", os.getpid(), sys.executable)
    from settings_modules.settings_manager import SettingsManager
    from i18n.translation_manager import get_translation_manager
    import automation_runtime.manager_gui.automation_manager.config as config
    from automation_runtime.manager_gui.automation_manager.window import (
        AutomationManagerWindow,
    )

    apply_theme = config.apply_theme

    app = QApplication(sys.argv)
    settings_manager = SettingsManager.instance()
    get_translation_manager(settings_manager).enable_settings_auto_reload(
        parent=app
    )
    apply_theme(app, settings_manager=settings_manager)

    initial_script = sys.argv[1] if len(sys.argv) > 1 else None
    logger.info("initial_script=%s", initial_script)
    window = AutomationManagerWindow(
        initial_script_path=initial_script,
        settings_manager=settings_manager,
    )
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()

