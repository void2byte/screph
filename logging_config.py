import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

CORE_LOGGING = True
VOICE_CONTROL_LOGGING = True
VISION_LOGGING = True
SCREEN_SELECTOR_LOGGING = True
GUI_LOGGING = True
SETTINGS_MODULES_LOGGING = True
LLM_LOGGING = True
UTILS_LOGGING = True
IDE_INTERACTION_LOGGING = True
CODEGEN_LOGGING = True
INPUT_DEVICES_LOGGING = True
AUTOMATION_MANAGER_LOGGING = True
AUTOMATION_RUNTIME_LOGGING = True
AUTOMATION_MANAGER_FILE_LOGGING = False
CODEGEN_LOG_LEVEL = logging.DEBUG


def _configure_windows_stdio_utf8() -> None:
    """Best-effort UTF-8 setup for Windows console stdout/stderr."""
    if sys.platform != "win32":
        return

    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        kernel32.SetConsoleOutputCP(65001)
        kernel32.SetConsoleCP(65001)
    except Exception:
        pass

    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    try:
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


class GlobalModuleFilter(logging.Filter):
    """Filter records according to the runtime logging flags above."""

    _VOICE_CONTROL_CLASS_LOGGERS = frozenset(
        {
            "VoiceRecognizer",
            "WhisperRecognizer",
            "GoogleCloudRecognizer",
            "VoskRecognizer",
            "VoskRecognizerCore",
            "BaseRecognizer",
            "ContainerProvider",
            "DIContainer",
            "SoundLevelController",
            "VoiceStreamingController",
        }
    )
    _CORE_LOGGER_NAMES = frozenset(
        {
            "__main__",
            "main",
            "translation_manager",
            "secrets_config",
        }
    )
    _INPUT_DEVICE_PREFIXES = (
    )

    @classmethod
    def is_enabled_for_logger(cls, logger_name: str) -> bool:
        name = str(logger_name or "").strip()
        if not name:
            return True

        root_name = name.split(".", 1)[0]

        if not CORE_LOGGING and name in cls._CORE_LOGGER_NAMES:
            return False

        if not VOICE_CONTROL_LOGGING:
            if name.startswith("voice_control"):
                return False
            if root_name in cls._VOICE_CONTROL_CLASS_LOGGERS:
                return False

        if not VISION_LOGGING and name.startswith("vision"):
            return False
        if not SCREEN_SELECTOR_LOGGING and (
            name.startswith("screen_selector") or name == "cv" or name.startswith("cv.")
        ):
            return False
        if not GUI_LOGGING and name.startswith("gui"):
            return False
        if not SETTINGS_MODULES_LOGGING and name.startswith("settings_modules"):
            return False
        if not LLM_LOGGING and name.startswith("llm"):
            return False
        if not UTILS_LOGGING and name.startswith("utils"):
            return False
        if not CODEGEN_LOGGING and name.startswith("ide_interaction.codegen"):
            return False
        if not IDE_INTERACTION_LOGGING and name.startswith("ide_interaction"):
            return False

        if not INPUT_DEVICES_LOGGING:
            for prefix in cls._INPUT_DEVICE_PREFIXES:
                if name.startswith(prefix):
                    return False

        if not AUTOMATION_RUNTIME_LOGGING and name.startswith("automation_runtime"):
            return False
        if not AUTOMATION_MANAGER_LOGGING and name.startswith("automation_manager"):
            return False

        return True

    def filter(self, record: logging.LogRecord) -> bool:
        return self.is_enabled_for_logger(record.name)


def build_global_module_filter() -> GlobalModuleFilter:
    return GlobalModuleFilter()


def attach_global_module_filter(handler: logging.Handler) -> logging.Handler:
    handler.addFilter(build_global_module_filter())
    return handler


def ensure_log_file_parent_dir(log_file) -> None:
    """Create the log file parent directory before file logging starts."""
    if not log_file:
        return
    Path(log_file).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)


def setup_logging(log_level=logging.DEBUG, log_file=None, clear_log=False):
    """Configure root logging for the main application."""
    _configure_windows_stdio_utf8()
    root_logger = logging.getLogger()

    preserved_handlers = []
    if root_logger.hasHandlers():
        existing_handlers = list(root_logger.handlers)
        preserved_handlers = [
            handler
            for handler in existing_handlers
            if bool(getattr(handler, "_screph_preserve_on_setup", False))
        ]
        for handler in existing_handlers:
            root_logger.removeHandler(handler)
            if handler in preserved_handlers:
                continue
            try:
                handler.close()
            except Exception:
                pass

    root_logger.setLevel(log_level)

    codegen_logger = logging.getLogger("ide_interaction.codegen")
    if CODEGEN_LOGGING:
        codegen_logger.disabled = False
        codegen_logger.setLevel(int(CODEGEN_LOG_LEVEL))
    else:
        codegen_logger.disabled = False
        codegen_logger.setLevel(logging.CRITICAL + 1)

    console_handler = logging.StreamHandler(sys.stdout)
    console_formatter = logging.Formatter(
        "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
    )
    console_handler.setFormatter(console_formatter)
    attach_global_module_filter(console_handler)
    root_logger.addHandler(console_handler)

    for handler in preserved_handlers:
        if handler not in root_logger.handlers:
            root_logger.addHandler(handler)

    if log_file:
        ensure_log_file_parent_dir(log_file)
        mode = "w" if clear_log else "a"
        file_handler = RotatingFileHandler(
            log_file,
            maxBytes=10 * 1024 * 1024,
            backupCount=5,
            encoding="utf-8",
            mode=mode,
        )
        file_formatter = logging.Formatter(
            "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
        )
        file_handler.setFormatter(file_formatter)
        attach_global_module_filter(file_handler)
        root_logger.addHandler(file_handler)

    logging.getLogger("PySide6").setLevel(logging.WARNING)
    logging.getLogger("vosk").setLevel(logging.INFO)
    logging.getLogger("ide_interaction.code_interaction").setLevel(logging.INFO)

    logging.info("Logging configured.")
    return root_logger


def ensure_logging_configured(
    log_level=logging.DEBUG,
    log_file=None,
    clear_log=False,
):
    """Configure root logging only when it has not been configured yet."""
    _configure_windows_stdio_utf8()
    root_logger = logging.getLogger()
    if root_logger.hasHandlers():
        return root_logger
    return setup_logging(
        log_level=log_level,
        log_file=log_file,
        clear_log=clear_log,
    )

