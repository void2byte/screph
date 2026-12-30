import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from utils.runtime_detection import is_packaged_runtime

CORE_LOGGING = True
VOICE_CONTROL_LOGGING = False
VISION_LOGGING = True
SCREEN_SELECTOR_LOGGING = True
CANVAS_LOGGING = False
SEQUENCE_LOGGING = True
TIMELINE_LOGGING = False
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

DEFAULT_LIBRARY_LOG_LEVELS = {
    "PySide6": logging.WARNING,
    "httpcore": logging.WARNING,
    "httpx": logging.WARNING,
    "LiteLLM": logging.WARNING,
    "LiteLLM Proxy": logging.WARNING,
    "LiteLLM Router": logging.WARNING,
    "ide_interaction.code_interaction": logging.INFO,
    "openai": logging.WARNING,
    "vosk": logging.INFO,
}

_owned_console_streams = None
_previous_console_streams = None
_allocated_console = False


def _win_console_api():
    import ctypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32.GetConsoleWindow.argtypes = []
    kernel32.GetConsoleWindow.restype = ctypes.c_void_p
    kernel32.AllocConsole.argtypes = []
    kernel32.AllocConsole.restype = ctypes.c_int
    kernel32.FreeConsole.argtypes = []
    kernel32.FreeConsole.restype = ctypes.c_int
    user32.GetSystemMenu.argtypes = [ctypes.c_void_p, ctypes.c_int]
    user32.GetSystemMenu.restype = ctypes.c_void_p
    user32.EnableMenuItem.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint]
    user32.EnableMenuItem.restype = ctypes.c_uint
    user32.DrawMenuBar.argtypes = [ctypes.c_void_p]
    user32.DrawMenuBar.restype = ctypes.c_int
    return kernel32, user32


def _disable_owned_console_close(kernel32, user32) -> None:
    """Keep the diagnostic console's Close button from ending the GUI process."""
    import ctypes

    hwnd = kernel32.GetConsoleWindow()
    if hwnd:
        menu = user32.GetSystemMenu(hwnd, False)
        if menu:
            if user32.EnableMenuItem(menu, 0xF060, 0x0001) == 0xFFFFFFFF:
                raise OSError(ctypes.get_last_error(), "Could not disable console Close")
            if not user32.DrawMenuBar(hwnd):
                raise OSError(ctypes.get_last_error(), "Could not update console menu")


def _set_packaged_console_enabled(enabled: bool) -> bool:
    """Own a console only for the windowed, packaged GUI process."""
    global _owned_console_streams, _previous_console_streams, _allocated_console
    if sys.platform != "win32" or not is_packaged_runtime(module_globals=globals()):
        return sys.stdout is not None

    if enabled:
        if _owned_console_streams is not None:
            return True
        import ctypes

        kernel32, user32 = _win_console_api()
        allocated = not bool(kernel32.GetConsoleWindow())
        if allocated and not kernel32.AllocConsole():
            raise OSError(ctypes.get_last_error(), "Could not open application console")
        try:
            if allocated:
                _disable_owned_console_close(kernel32, user32)
            stdout = open("CONOUT$", "w", encoding="utf-8", errors="replace", buffering=1)
            try:
                stderr = open("CONOUT$", "w", encoding="utf-8", errors="replace", buffering=1)
            except BaseException:
                stdout.close()
                raise
        except BaseException:
            if allocated:
                kernel32.FreeConsole()
            raise
        _previous_console_streams = (sys.stdout, sys.stderr)
        _owned_console_streams = (stdout, stderr)
        _allocated_console = allocated
        sys.stdout, sys.stderr = stdout, stderr
        _configure_windows_stdio_utf8()
        return True

    if _owned_console_streams is not None:
        sys.stdout, sys.stderr = _previous_console_streams
        for stream in _owned_console_streams:
            stream.close()
        _owned_console_streams = None
        _previous_console_streams = None
        if _allocated_console:
            kernel32, _user32 = _win_console_api()
            kernel32.FreeConsole()
        _allocated_console = False
    return False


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
        }
    )
    _CORE_LOGGER_NAMES = frozenset(
        {
            "__main__",
            "main",
            "runtime.startup.diagnostics",
            "runtime.startup.environment",
            "runtime.startup.session",
            "i18n.translation_manager",
            "utils.secrets_config",
        }
    )
    _INPUT_DEVICE_PREFIXES = (
        "InputEmulator",
        "automation_runtime.manager_gui.gui_automation.InputEmulationLibrary",
        "resources.InputEmulationLibrary",
    )

    @staticmethod
    def _is_canvas_logger(logger_name: str) -> bool:
        return (
            logger_name == "screen_selector.canvas_runtime"
            or logger_name.startswith("screen_selector.canvas_runtime.")
            or logger_name.startswith(
                "screen_selector.selector.application.canvas"
            )
            or logger_name.startswith("screen_selector.selector.ui.canvas")
        )

    @classmethod
    def is_enabled_for_logger(
        cls,
        logger_name: str,
        levelno: int = logging.INFO,
    ) -> bool:
        name = str(logger_name or "").strip()
        if not name:
            return True

        root_name = name.split(".", 1)[0]

        if name in cls._CORE_LOGGER_NAMES:
            return bool(CORE_LOGGING)

        if not VOICE_CONTROL_LOGGING:
            if name.startswith("voice_control"):
                return False
            if root_name in cls._VOICE_CONTROL_CLASS_LOGGERS:
                return False

        if not TIMELINE_LOGGING and (
            name.startswith("screen_selector.cv.timeline")
            or name == "cv.timeline"
            or name.startswith("cv.timeline.")
        ):
            return False

        if not SEQUENCE_LOGGING and (
            name == "screen_selector.cv.sequence_runtime"
            or name.startswith("screen_selector.cv.sequence_runtime.")
        ):
            return False

        if (
            not CANVAS_LOGGING
            and cls._is_canvas_logger(name)
            and int(levelno) < logging.WARNING
        ):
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
        return self.is_enabled_for_logger(record.name, record.levelno)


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


def configure_library_logger_levels() -> None:
    """Apply stable defaults for noisy third-party loggers."""
    for logger_name, logger_level in DEFAULT_LIBRARY_LOG_LEVELS.items():
        logging.getLogger(logger_name).setLevel(logger_level)


def setup_logging(log_level=logging.DEBUG, log_file=None, clear_log=False, show_console=None):
    """Configure root logging for the main application."""
    _configure_windows_stdio_utf8()
    if show_console is None:
        show_console = not is_packaged_runtime(module_globals=globals())
    # Allocation can fail; keep the previous file/crash handlers until it succeeds.
    console_ready = _set_packaged_console_enabled(True) if show_console else False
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

    sequence_logger = logging.getLogger("screen_selector.cv.sequence_runtime")
    sequence_logger.disabled = not SEQUENCE_LOGGING
    canvas_logger = logging.getLogger("screen_selector.canvas_runtime")
    canvas_logger.disabled = False

    if show_console and console_ready and sys.stdout is not None:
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

    if not show_console:
        _set_packaged_console_enabled(False)
    if not root_logger.handlers:
        # Prevent logging.warning/error from implicitly adding a stderr handler.
        root_logger.addHandler(logging.NullHandler())

    configure_library_logger_levels()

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

