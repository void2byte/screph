"""Dedicated GUI entry point for Screph Code runtime launches."""

from __future__ import annotations

import atexit
import json
import logging
import os
import sys
import ctypes
import inspect
from functools import partial
from pathlib import Path
from typing import Optional


_RUN_AS_SCRIPT = __package__ in (None, "")
if _RUN_AS_SCRIPT:
    project_root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(project_root))
if __name__ == "__main__":  # before every other project import: a loaded module cannot be replaced
    from runtime.program_changes.startup import activate_worker

    activate_worker()
if _RUN_AS_SCRIPT:
    from ide_interaction.codegen.session_runtime import ensure_current_process_codegen_session
    from ide_interaction.codegen.agent_runtime import (
        create_codegen_instance,
        register_codegen_instance,
        unregister_codegen_instance,
    )
else:
    from .session_runtime import ensure_current_process_codegen_session
    from .agent_runtime import create_codegen_instance, register_codegen_instance, unregister_codegen_instance


GUI_ENTRY_MODULE = "ide_interaction.codegen.gui_entry"
PARENT_CONSOLE_ATTACH_ENV = "SCREPH_CODEGEN_ATTACH_PARENT_CONSOLE"
_TERMINAL_LOG_HANDLER_FLAG = "_screph_codegen_terminal_log_handler"
_TERMINAL_STREAMS: list[object] = []


def resolve_codegen_gui_entry_command(*, executable: str | None = None) -> tuple[str, ...]:
    resolved_executable = str(executable or getattr(sys, "executable", "") or "").strip()
    if not resolved_executable:
        return ()
    # The process works in the opened folder. Without -P that folder would come
    # first on the module search path and could replace any imported module.
    return (resolved_executable, "-P", "-m", GUI_ENTRY_MODULE)


def _smoke_autoclose_delay_ms() -> int:
    raw = str(os.environ.get("SCREPH_CODEGEN_SMOKE_AUTOCLOSE_MS", "") or "").strip()
    if not raw:
        return 0
    try:
        return max(0, int(raw))
    except Exception:
        return 0


def _truthy_env(env_name: str) -> bool:
    value = str(os.environ.get(env_name, "") or "").strip().lower()
    return value in {"1", "true", "yes", "on"}


def _open_parent_console_stream():
    if sys.platform != "win32":
        return None
    if not _truthy_env(PARENT_CONSOLE_ATTACH_ENV):
        return None
    try:
        kernel32 = ctypes.windll.kernel32
        attached = bool(kernel32.AttachConsole(ctypes.c_ulong(-1).value))
        if not attached:
            error_code = int(ctypes.GetLastError())
            # ERROR_ACCESS_DENIED means the process is already attached to a console.
            if error_code != 5:
                return None
        stream = open("CONOUT$", "w", encoding="utf-8", errors="replace", buffering=1)
        _TERMINAL_STREAMS.append(stream)
        return stream
    except Exception:
        return None


def _resolve_terminal_log_stream():
    stderr = getattr(sys, "stderr", None)
    try:
        if stderr is not None and callable(getattr(stderr, "isatty", None)) and stderr.isatty():
            return stderr
    except Exception:
        pass
    return _open_parent_console_stream()


def _install_terminal_log_handler() -> None:
    root_logger = logging.getLogger()
    for handler in list(root_logger.handlers):
        if bool(getattr(handler, _TERMINAL_LOG_HANDLER_FLAG, False)):
            return

    stream = _resolve_terminal_log_stream()
    if stream is None:
        return

    try:
        from logging_config import attach_global_module_filter
    except Exception:
        attach_global_module_filter = None

    handler = logging.StreamHandler(stream)
    handler.setFormatter(
        logging.Formatter("%(asctime)s - %(name)s - %(levelname)s - %(message)s")
    )
    if callable(attach_global_module_filter):
        attach_global_module_filter(handler)
    setattr(handler, "_screph_preserve_on_setup", True)
    setattr(handler, _TERMINAL_LOG_HANDLER_FLAG, True)
    root_logger.addHandler(handler)


def _configure_codegen_startup_logging() -> None:
    root_logger = logging.getLogger()
    if root_logger.hasHandlers():
        return

    _install_terminal_log_handler()

    try:
        from settings_modules.logging_settings_service import LoggingSettingsService
        from settings_modules.settings_manager import SettingsManager

        mode = str(
            os.environ.get("SCREPH_RUNTIME_MODE")
            or os.environ.get("SCREPH_APP_MODE")
            or "dev"
        ).strip().lower()
        verbose = _truthy_env("SCREPH_VERBOSE") or _truthy_env("SCREPH_CODEGEN_VERBOSE")
        settings_manager = SettingsManager.instance()
        service = LoggingSettingsService(settings_manager)
        service.configure_startup(mode=mode, verbose=verbose, explicit_log_file=None)
    except Exception:
        try:
            from logging_config import setup_logging

            level = logging.DEBUG if (
                _truthy_env("SCREPH_VERBOSE") or _truthy_env("SCREPH_CODEGEN_VERBOSE")
            ) else logging.INFO
            setup_logging(log_level=level, log_file=None, clear_log=False)
        except Exception:
            logging.basicConfig(
                level=logging.INFO,
                format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
            )
            logging.getLogger(__name__).exception(
                "Failed to configure standalone Codegen logging via settings/logging_config"
            )


def _schedule_codegen_smoke_autoclose(app, window) -> None:
    delay_ms = _smoke_autoclose_delay_ms()
    if delay_ms <= 0:
        return
    try:
        from PySide6.QtCore import QTimer

        QTimer.singleShot(delay_ms, window.close)
    except Exception:
        logging.getLogger(__name__).exception(
            "Failed to schedule Codegen smoke autoclose"
        )


def _print_codegen_startup_diagnostics_if_requested(window) -> None:
    enabled = str(
        os.environ.get("SCREPH_CODEGEN_STARTUP_DIAGNOSTICS_STDOUT", "") or ""
    ).strip().lower()
    if enabled not in {"1", "true", "yes", "on"}:
        return
    try:
        if hasattr(window, "startup_diagnostics"):
            print(json.dumps(window.startup_diagnostics(), ensure_ascii=False), flush=True)
    except Exception:
        logging.getLogger(__name__).exception(
            "Failed to print Codegen startup diagnostics"
        )


def _present_codegen_window(window) -> None:
    try:
        window.showNormal()
    except Exception:
        pass
    try:
        window.raise_()
    except Exception:
        pass
    try:
        window.activateWindow()
    except Exception:
        pass


def _show_missing_editor_build(message: str) -> None:
    """Explain the failed start: this process has no console of its own."""
    logging.getLogger(__name__).error("Screph Code cannot start: the Monaco editor is not built")
    if _smoke_autoclose_delay_ms() > 0:
        return
    from PySide6.QtWidgets import QMessageBox

    box = QMessageBox(QMessageBox.Icon.Warning, "Screph Code", message)
    _present_codegen_window(box)
    box.exec()


def launch_codegen_gui(
    project_json: Optional[Path] = None,
    output_dir: Optional[Path] = None,
) -> int:
    from PySide6.QtWidgets import QApplication
    from ui_common.qt_application import create_application

    _configure_codegen_startup_logging()

    try:
        from ide_interaction.codegen.editor_host.startup import (
            preload_monaco_qtwebengine_if_requested,
        )

        preload_monaco_qtwebengine_if_requested(logger=logging.getLogger(__name__))
    except Exception:
        logging.getLogger(__name__).exception(
            "Failed to preload QtWebEngine for standalone Codegen Monaco editor"
        )

    if _RUN_AS_SCRIPT:
        from ide_interaction.codegen.gui.codegen_window import CodegenWindow
    else:
        from .gui.codegen_window import CodegenWindow

    try:
        from gui.theme import configure_platform_darkmode

        configure_platform_darkmode()
    except Exception:
        pass

    app = QApplication.instance() or create_application(sys.argv)
    registered_codegen_instance = False
    session = ensure_current_process_codegen_session()
    instance = create_codegen_instance(
        session_id=session.session_id,
        context_path=str(session.context_path),
        shutdown_request_path=str(session.shutdown_request_path),
    )
    cleanup_registration = partial(unregister_codegen_instance, instance)

    from settings_modules.settings_manager import SettingsManager

    settings_manager = SettingsManager.instance()
    voice_session_runtime = None
    try:
        from i18n.translation_manager import get_translation_manager

        from voice_control.settings_access import set_voice_settings_backend
        from voice_control.screph_integration.session_runtime import (
            ScrephVoiceSessionRuntime,
        )

        set_voice_settings_backend(settings_manager)
        voice_session_runtime = ScrephVoiceSessionRuntime(settings_manager)
        app.aboutToQuit.connect(voice_session_runtime.close)
        # Standalone Codegen launches do not go through gui.app.Application,
        # so translations need to be initialized explicitly here.
        get_translation_manager(settings_manager).enable_settings_auto_reload(
            parent=app
        )
    except Exception:
        logging.getLogger(__name__).debug(
            "Failed to initialize translations for standalone Codegen GUI",
            exc_info=True,
        )

    try:
        import gui.theme as theme_module

        attach_settings_manager = getattr(
            theme_module,
            "attach_theme_settings_manager",
            None,
        )
        if settings_manager is not None and callable(attach_settings_manager):
            attach_settings_manager(app, settings_manager)
        theme_module.apply_global_theme(app)
        theme_module.connect_color_scheme_listener(app)
        theme_module.apply_titlebar_scheme_from_settings()
    except Exception:
        pass

    try:
        window_kwargs = {
            "project_json": project_json,
            "output_dir": output_dir,
            "runtime_instance": instance,
            "settings_manager": settings_manager,
        }
        if (
            voice_session_runtime is not None
            and "voice_session_runtime"
            in inspect.signature(CodegenWindow).parameters
        ):
            window_kwargs["voice_session_runtime"] = voice_session_runtime
        try:
            win = CodegenWindow(**window_kwargs)
        except RuntimeError as exc:
            from ide_interaction.codegen.editor_host.monaco_widget import MonacoBuildMissingError

            if not isinstance(exc, MonacoBuildMissingError):
                raise
            _show_missing_editor_build(str(exc))
            return 1
        win.show()
        _present_codegen_window(win)
        _print_codegen_startup_diagnostics_if_requested(win)
        _schedule_codegen_smoke_autoclose(app, win)
        try:
            register_codegen_instance(instance)
            atexit.register(cleanup_registration)
            registered_codegen_instance = True
        except Exception:
            win.close()
            raise
        return int(app.exec())
    finally:
        if voice_session_runtime is not None:
            try:
                voice_session_runtime.close()
            except Exception:
                logging.getLogger(__name__).debug(
                    "Failed to close Codegen voice session runtime",
                    exc_info=True,
                )
        if registered_codegen_instance:
            try:
                cleanup_registration()
                atexit.unregister(cleanup_registration)
            except Exception:
                logging.getLogger(__name__).debug(
                    "Failed to unregister Codegen process on exit",
                    exc_info=True,
                )


def main() -> int:
    from ide_interaction.codegen.program_search import exclude_working_directory_programs

    exclude_working_directory_programs()
    return int(launch_codegen_gui())


if __name__ == "__main__":
    raise SystemExit(main())
