"""Logging of the start and what is written down when the start fails."""

import logging
from pathlib import Path
import sys

from screph_process.messages import translate
from utils.crash_reporting import report_handled_exception

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def report_settings_default_fallback(**kwargs) -> None:
    try:
        from settings_modules.settings_fallback_notifier import (
            report_settings_default_fallback as _report_settings_default_fallback,
        )
    except Exception:
        logger.error("Failed to report startup settings fallback.", exc_info=True)
        return
    _report_settings_default_fallback(**kwargs)


def configure_startup_logging(args):
    """Return the settings manager and the log file; the manager is ``None`` after a failure."""
    try:
        from settings_modules.logging_settings_service import (
            LoggingSettingsService,
        )
        from settings_modules.settings_manager import SettingsManager

        settings_manager = SettingsManager.instance()
        service = LoggingSettingsService(settings_manager)
        result = service.configure_startup(
            mode=getattr(args, "mode", "dev"),
            verbose=bool(getattr(args, "verbose", False)),
            explicit_log_file=getattr(args, "log_file", None),
        )
        return result.settings_manager, result.log_file
    except Exception as e:
        print(f"Failed to configure startup logging: {e}")
        report_settings_default_fallback(
            key="logging.startup_settings",
            message=(
                translate(
                    "ApplicationMessages",
                    "Не удалось прочитать настройки логирования при старте. Приложение "
                    "использует стартовые значения по умолчанию.",
                )
            ),
            details=str(e),
        )
        from logging_config import setup_logging

        mode = str(getattr(args, "mode", "dev") or "").lower()
        level_name = (
            "DEBUG"
            if bool(getattr(args, "verbose", False))
            else ("WARNING" if mode == "prod" else "INFO")
        )
        log_file = getattr(args, "log_file", None)
        setup_logging(
            log_level=int(getattr(logging, level_name, logging.INFO)),
            log_file=log_file,
            clear_log=False,
        )
        return None, log_file


def record_critical_startup_exception(kind: str, exc: BaseException) -> None:
    try:
        report_handled_exception(
            kind,
            exc,
            context={"phase": "main", "executable": sys.executable},
        )
    except Exception:
        logger.error("Failed to persist critical startup exception.", exc_info=True)


def _is_project_module_name(module_name: str) -> bool:
    top_level = str(module_name or "").strip().split(".", 1)[0]
    if not top_level:
        return False
    return (PROJECT_ROOT / top_level).exists() or (
        PROJECT_ROOT / f"{top_level}.py"
    ).exists()


def log_missing_dependency_hint(exc: ModuleNotFoundError) -> None:
    """Tell how to restore the environment when a library of the program is absent."""
    missing_name = str(getattr(exc, "name", "") or "").strip()
    if not missing_name or _is_project_module_name(missing_name):
        return

    top_level = missing_name.split(".", 1)[0]
    if top_level in sys.stdlib_module_names:
        logger.error(
            "Missing Python standard-library module '%s'. The packaged runtime is incomplete and must be rebuilt.",
            missing_name,
        )
        return

    if sys.platform == "win32":
        verify_cmd = r"powershell -ExecutionPolicy Bypass -File scripts\verify_python_venv.ps1"
        sync_cmd = (r".\.venv\Scripts\python.exe -m pip install --require-hashes --no-deps "
                    r"--only-binary :all: --no-build-isolation -r requirements\locks\windows.lock.txt")
        rebuild_cmd = r"powershell -ExecutionPolicy Bypass -File scripts\setup_project.ps1 -RecreateVenv"
    else:
        verify_cmd = ".venv-portable/bin/python scripts/portable_source.py preflight"
        sync_cmd = (".venv-portable/bin/python -m pip install --require-hashes --no-deps "
                    "--only-binary :all: --no-build-isolation -r requirements/locks/portable.lock.txt")
        rebuild_cmd = "python3.12 scripts/portable_source.py setup"

    logger.error(
        "Missing external dependency '%s'. The active environment may be out of sync with the platform dependency profile. "
        "Verify with `%s`, resync with `%s`, or recreate the .venv with `%s`.",
        missing_name,
        verify_cmd,
        sync_cmd,
        rebuild_cmd,
    )
