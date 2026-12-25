#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""
Main file of the Screph project.
Provides the entry point for launching the GUI application.
"""

import argparse
import json
import logging
import os
import sys
import tempfile
import traceback
from pathlib import Path

# Changes that the developer signed for this copy take the place of its modules in memory.
# This must stay the first project import: a module that is already loaded cannot be replaced.
from runtime.program_changes import startup as program_changes

if __name__ in ("__main__", "__mp_main__"):
    program_changes.activate(worker=True if __name__ == "__mp_main__" else None)

from screph_process.messages import translate

# OpenBLAS commits a 32 MiB buffer per thread when numpy is first imported
# (384 MiB on 12 cores) although the GUI process rarely multiplies matrices.
# An explicit user or launcher value wins; child processes inherit the limit.
os.environ.setdefault("OPENBLAS_NUM_THREADS", str(min(4, os.cpu_count() or 1)))

import utils.launch_identity  # noqa: F401 - the process start time for window titles
from utils.dll_directories import add_persistent_dll_directories
from utils.runtime_detection import configure_compiled_executable

configure_compiled_executable(module_globals=globals())

# Add the project root directory to the module search path
PROJECT_ROOT = Path(__file__).parent.absolute()
sys.path.insert(0, str(PROJECT_ROOT))

# This supervisor must run before GUI, auth, or dependency initialization.
if (__name__ == "__main__" and sys.platform == "linux"
        and sys.argv[1:2] == ["--internal-linux-process-supervisor"]):
    from screph_process.linux_scope_worker import main as _linux_process_supervisor_main
    raise SystemExit(_linux_process_supervisor_main(sys.argv[2:]))

# Nuitka standalone executables cannot be treated as a Python interpreter.
# This internal mode must run before GUI/runtime bootstrap so the filesystem
# preflight can prove lock contention using the shipped executable itself.
if (
    __name__ == "__main__"
    and len(sys.argv) >= 2
    and sys.argv[1] == "--internal-project-lock-probe"
):
    from project_core.lock_probe_helper import main as _project_lock_probe_main

    raise SystemExit(_project_lock_probe_main(sys.argv[2:]))


# Isolated live camera/URL worker must never enter GUI bootstrap.
if __name__ == "__main__" and sys.argv[1:2] == ["--internal-camera-calibration-worker"]:
    from camera_calibration.application.worker import main as _calibration_worker_main
    raise SystemExit(_calibration_worker_main(sys.argv[2:]))

if __name__ == "__main__" and sys.argv[1:] == ["--internal-live-capture-worker"]:
    from screen_selector.capture.application.live_worker import main as _live_worker_main
    raise SystemExit(_live_worker_main())

# Xlib error handlers and blocking acquisition belong to this isolated helper.
if (__name__ == "__main__" and sys.platform == "linux"
        and sys.argv[1:] == ["--internal-x11-window-worker"]):
    from screph_capture.x11_window_worker import main as _x11_window_worker_main
    raise SystemExit(_x11_window_worker_main())

# Passive X11 key observation is isolated from the GUI and auth bootstrap.
if (__name__ == "__main__" and sys.platform == "linux"
        and sys.argv[1:] == ["--screph-x11-hotkeys-worker"]):
    from screen_selector.tray.x11_hotkey_worker import worker_main as _x11_hotkey_worker_main
    raise SystemExit(_x11_hotkey_worker_main())

# Retained WinRT items and D3D acquisition share the same isolated protocol.
if (__name__ == "__main__" and sys.platform == "win32"
        and sys.argv[1:] == ["--internal-win32-window-worker"]):
    from screph_capture.win32_window_worker import main as _win32_window_worker_main
    raise SystemExit(_win32_window_worker_main())

# The recorder of user actions and its background owner run without the GUI.
if (__name__ == "__main__" and sys.platform == "win32"
        and sys.argv[1:] == ["--internal-action-recording-node"]):
    from screph_action_recording.node import main as _action_recording_node_main
    raise SystemExit(_action_recording_node_main())
if (__name__ == "__main__" and sys.platform == "win32"
        and sys.argv[1:] == ["--internal-action-recording-control"]):
    from screph_action_recording.control import main as _action_recording_control_main
    raise SystemExit(_action_recording_control_main())

def _is_project_module_name(module_name: str) -> bool:
    top_level = str(module_name or "").strip().split(".", 1)[0]
    if not top_level:
        return False
    return (PROJECT_ROOT / top_level).exists() or (
        PROJECT_ROOT / f"{top_level}.py"
    ).exists()


def _log_missing_dependency_hint(exc: ModuleNotFoundError) -> None:
    missing_name = str(getattr(exc, "name", "") or "").strip()
    if not missing_name or _is_project_module_name(missing_name):
        return

    top_level = missing_name.split(".", 1)[0]
    if top_level in sys.stdlib_module_names:
        logging.getLogger(__name__).error(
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

    logging.getLogger(__name__).error(
        "Missing external dependency '%s'. The active environment may be out of sync with the platform dependency profile. "
        "Verify with `%s`, resync with `%s`, or recreate the .venv with `%s`.",
        missing_name,
        verify_cmd,
        sync_cmd,
        rebuild_cmd,
    )


def _prepend_runtime_path_entries(*directories: Path) -> list[str]:
    current_path = os.environ.get("PATH", "")
    path_parts = current_path.split(os.pathsep) if current_path else []
    new_entries: list[str] = []

    for directory in directories:
        if not directory.exists() or not directory.is_dir():
            continue
        resolved = str(directory.resolve())
        if resolved in path_parts or resolved in new_entries:
            continue
        new_entries.append(resolved)

    if new_entries:
        os.environ["PATH"] = os.pathsep.join(new_entries + path_parts)

    return new_entries


def _configure_packaged_qt_runtime(base_dir: Path) -> list[str]:
    if sys.platform != "win32":
        return []

    pyside_dir = base_dir / "PySide6"
    shiboken_dir = base_dir / "shiboken6"
    if not pyside_dir.exists() and not shiboken_dir.exists():
        return []

    _prepend_runtime_path_entries(base_dir, pyside_dir, shiboken_dir)
    return add_persistent_dll_directories(base_dir, pyside_dir, shiboken_dir)


_configure_packaged_qt_runtime(PROJECT_ROOT)

from utils.vendored_runtime import configure_vendored_runtime
from utils.protected_runtime import configure_protected_runtime

configure_vendored_runtime(PROJECT_ROOT)
configure_protected_runtime(PROJECT_ROOT)

# The shipped Flake8 CLI uses its own stdin/stdout protocol. Dispatch before
# GUI, auth, logging-settings and managed-ML startup, after runtime imports.
if (__name__ == "__main__"
        and sys.argv[1:2] == ["--internal-codegen-flake8"]):
    from ide_interaction.codegen.packaged_flake8 import run_flake8_worker

    raise SystemExit(run_flake8_worker(sys.argv[2:]))

# Recognition helpers use the shipped executable for imports and exit before GUI startup.
if __name__ == "__main__" and sys.argv[1:2] == ["--internal-recognition-lan-server"]:
    from automation_runtime.recognition_lan_server import main as _recognition_server_main

    raise SystemExit(_recognition_server_main(sys.argv[2:]))

if __name__ == "__main__" and sys.argv[1:2] == ["--internal-ocr-lan-client-probe"]:
    from vision.ocr_lan_client import main as _ocr_lan_client_main

    raise SystemExit(_ocr_lan_client_main(sys.argv[2:]))

# The chat helper must answer its IPC handshake before GUI, logging-settings,
# and managed-ML startup work. The controller launches this exact command.
if __name__ == "__main__" and sys.argv[1:] == ["--support-chat-helper"]:
    from auth.chat.helper_process import main as _support_chat_helper_main

    raise SystemExit(_support_chat_helper_main())

# Hint for pydub so it does not scan the system looking for ffmpeg
os.environ.setdefault("FFMPEG_BINARY", "ffmpeg")

# Workaround: prevent debugpy/IPython from trying to integrate Qt via the obsolete
# QtGui.QApplication. In debug mode, force the non-interactive Matplotlib backend
# and explicitly specify PySide6 for Qt.
try:
    if "debugpy" in sys.modules:
        os.environ.setdefault("QT_API", "pyside6")
        os.environ.setdefault("MPLBACKEND", "Agg")
        matplotlib = sys.modules.get("matplotlib")
        if matplotlib is not None:
            # Use a non-interactive backend so that enable_gui('qt') is not called
            matplotlib.use(os.environ["MPLBACKEND"])
            try:
                matplotlib.interactive(False)
            except Exception:
                # Some matplotlib versions may not have interactive()
                pass
except Exception:
    # If something goes wrong, just continue without changes
    logging.getLogger(__name__).error("Error setting up Qt backend", exc_info=True)
    pass

from utils.dev_server_launcher import (
    format_process_output as _dev_server_format_process_output,
)
from utils.dev_server_launcher import (
    get_default_dev_server_supervisor,
)
from utils.dev_server_launcher import (
    start_dev_server_if_needed as _start_dev_server_if_needed_impl,
)
from utils.app_version import get_app_version
from utils.crash_reporting import (
    initialize_crash_reporting,
    register_exception_logger,
    report_handled_exception,
    shutdown_crash_reporting,
)
from utils.runtime_mode import (
    get_default_mode_for_runtime,
    setup_environment_mode as _setup_environment_mode_impl,
)

# Set up logging for main.py
logger = logging.getLogger(__name__)


def _handle_oauth_callback_process(app, callback_uri: str) -> int:
    try:
        result = app.handle_oauth_callback(callback_uri)
        exit_code = int(result.exit_code)
    except Exception:
        # Callback exceptions may contain credentials. Keep them out of the
        # general startup exception logger and crash-reporting path.
        exit_code = 1
    if exit_code == 0:
        logger.info("OAuth callback process completed successfully")
    else:
        logger.error("OAuth callback process failed")
    return exit_code


def report_settings_default_fallback(**kwargs) -> None:
    try:
        from settings_modules.settings_fallback_notifier import (
            report_settings_default_fallback as _report_settings_default_fallback,
        )
    except Exception:
        logging.getLogger(__name__).error(
            "Failed to report startup settings fallback.",
            exc_info=True,
        )
        return
    _report_settings_default_fallback(**kwargs)


def _record_critical_startup_exception(kind: str, exc: BaseException) -> None:
    try:
        report_handled_exception(
            kind,
            exc,
            context={"phase": "main", "executable": sys.executable},
        )
    except Exception:
        logging.getLogger(__name__).error(
            "Failed to persist critical startup exception.",
            exc_info=True,
        )


def start_dev_server_if_needed():
    return _start_dev_server_if_needed_impl()


def _format_process_output(stdout: str | None, stderr: str | None) -> str:
    return _dev_server_format_process_output(stdout, stderr)


def setup_environment_mode(mode: str, start_server: bool = True):
    return _setup_environment_mode_impl(mode, start_server=start_server)


def _configure_startup_logging(args):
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


def parse_arguments():
    """
    Parse command-line arguments.

    Returns:
        argparse.Namespace: Parsed arguments
    """
    default_mode = get_default_mode_for_runtime()

    parser = argparse.ArgumentParser(
        # program_changes.activate() reads its options before this parser and knows only full names.
        allow_abbrev=False,
        description="Screph - Screen Element Management Application",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=translate(
            "ApplicationMessages",
            "\n"
            "Примеры использования:\n  "
            "python main.py                    # dev, если рядом есть папка WebSite, иначе "
            "prod\n  "
            "python main.py --mode dev         # Явный запуск в режиме разработки\n  "
            "python main.py --mode prod        # Запуск в продакшен режиме\n  "
            "python main.py --server-only      # Проверить/запустить локальный "
            "dev-сервер\n  "
            "python main.py --codegen-gui      # Запуск Screph Code GUI вместо основного "
            "окна\n  "
            "python main.py --verbose          # Включить подробное логирование\n  "
            "python main.py --mode prod -v     # Продакшен + подробные логи\n\n"
            "Режимы работы:\n  "
            "dev:  Source/development checkout с локальным HTTPS server bundle\n  "
            "prod: Продакшен с сервером screph.com\n        ",
        ),
    )

    parser.add_argument(
        "--mode",
        "-m",
        choices=["dev", "prod"],
        default=default_mode,
        help=translate(
            "ApplicationMessages",
            "Режим работы приложения (default: {default_mode})",
        ).format(default_mode=default_mode),
    )

    parser.add_argument(
        "--verbose",
        "-v",
        action="store_true",
        help=(
            translate(
                "ApplicationMessages",
                "Включить подробное логирование (DEBUG уровень) и подробную диагностику "
                "сбоев",
            )
        ),
    )

    parser.add_argument("--log-file", type=str, help=translate(
        "ApplicationMessages",
        "Путь к файлу логов (опционально)",
    ))

    parser.add_argument(
        program_changes.SWITCH_OFF,
        action="store_true",
        help=translate(
            "ApplicationMessages",
            "Запустить исходную программу без полученных изменений",
        ),
    )

    parser.add_argument(
        "--config-dir",
        type=str,
        help=(
            translate(
                "ApplicationMessages",
                "Корень runtime-данных: settings, logs, caches, models и другие "
                "ScrephData-файлы (опционально)",
            )
        ),
    )

    parser.add_argument(
        "--oauth-callback",
        type=str,
        help=translate("ApplicationMessages", "OAuth callback URI для обработки авторизации"),
    )
    parser.add_argument("--agent-control-dir", type=str,
                        help="Opt in to authenticated local agent control using a new exact directory.")
    parser.add_argument("--agent-name", type=str, default="",
                        help="Name of the agent (its chat) that starts this instance; shown in window titles.")

    parser.add_argument(
        "--server-only",
        action="store_true",
        help=(
            translate(
                "ApplicationMessages",
                "Проверить/запустить локальный HTTPS dev-сервер и завершить launcher "
                "(только для --mode dev)",
            )
        ),
    )

    parser.add_argument(
        "--profile-startup",
        action="store_true",
        help=(
            translate(
                "ApplicationMessages",
                "Профилировать выбранную GUI-сессию до её завершения и вывести статистику "
                "в console",
            )
        ),
    )

    parser.add_argument(
        "--pro-agent",
        action="store_true",
        help=(
            translate(
                "ApplicationMessages",
                "Запустить внутренний Screph Pro Agent JSON-RPC/stdin-stdout process "
                "вместо GUI",
            )
        ),
    )

    parser.add_argument(
        "--codegen-gui",
        action="store_true",
        help=translate(
            "ApplicationMessages",
            "Запустить Screph Code GUI вместо основного окна приложения",
        ),
    )

    parser.add_argument(
        "--codegen-python-lsp",
        action="store_true",
        help=argparse.SUPPRESS,
    )

    parser.add_argument(
        "--codegen-terminal-worker", type=str, metavar="CONFIG_PATH",
        help=argparse.SUPPRESS,
    )

    parser.add_argument(
        "--codegen-remote-workspace-smoke",
        type=str,
        metavar="WORKSPACE_ROOT",
        help=argparse.SUPPRESS,
    )

    parser.add_argument(
        "--packaged-llm-smoke",
        action="store_true",
        help=argparse.SUPPRESS,
    )

    parser.add_argument(
        "--packaged-app-contract-smoke",
        action="store_true",
        help=argparse.SUPPRESS,
    )

    parser.add_argument(
        "--packaged-runtime-import-smoke",
        action="store_true",
        help=argparse.SUPPRESS,
    )

    parser.add_argument(
        "--packaged-linux-native-smoke",
        action="store_true",
        help=argparse.SUPPRESS,
    )

    parser.add_argument(
        "--packaged-codegen-openhands-smoke",
        action="store_true",
        help=argparse.SUPPRESS,
    )

    parser.add_argument(
        "--packaged-codegen-lsp-smoke",
        action="store_true",
        help=argparse.SUPPRESS,
    )

    parser.add_argument(
        "--packaged-runtime-import-manifest",
        type=str,
        help=argparse.SUPPRESS,
    )

    parser.add_argument(
        "--application-test-lab",
        action="store_true",
        help=translate("ApplicationMessages", "Открыть графическую лабораторию тестов Screph"),
    )

    parser.add_argument(
        "--application-test-session",
        type=str,
        help=argparse.SUPPRESS,
    )

    parser.add_argument("--application-demo-helper", choices=("encode", "decode-video", "capture-target", "screen-capture"), help=argparse.SUPPRESS)
    parser.add_argument("--application-demo-arguments", nargs=argparse.REMAINDER, default=[], help=argparse.SUPPRESS)

    parser.add_argument(
        "--application-test-workspace",
        type=str,
        help=argparse.SUPPRESS,
    )

    parser.add_argument(
        "--application-test-python",
        type=str,
        help=argparse.SUPPRESS,
    )

    parser.add_argument(
        "--runtime-dependencies",
        choices=["manifest", "check", "install", "remove", "configure", "download"],
        help=argparse.SUPPRESS,
    )

    parser.add_argument(
        "--runtime-dependency-component",
        action="append",
        default=[],
        help=argparse.SUPPRESS,
    )

    parser.add_argument(
        "--runtime-dependency-output",
        type=str,
        help=argparse.SUPPRESS,
    )

    parser.add_argument(
        "--runtime-dependency-pretty",
        action="store_true",
        help=argparse.SUPPRESS,
    )

    parser.add_argument(
        "--runtime-dependency-no-save",
        action="store_true",
        help=argparse.SUPPRESS,
    )

    parser.add_argument(
        "--runtime-dependency-dry-run",
        action="store_true",
        help=argparse.SUPPRESS,
    )

    parser.add_argument(
        "--runtime-dependency-repair",
        action="store_true",
        help=argparse.SUPPRESS,
    )

    parser.add_argument(
        "--runtime-dependency-source",
        type=str,
        help=argparse.SUPPRESS,
    )

    parser.add_argument(
        "--runtime-dependency-enabled",
        type=str,
        help=argparse.SUPPRESS,
    )

    parser.add_argument(
        "--runtime-dependency-custom-path",
        type=str,
        help=argparse.SUPPRESS,
    )

    parser.add_argument(
        "--runtime-dependency-external-payload-path",
        type=str,
        help=argparse.SUPPRESS,
    )

    parser.add_argument(
        "--runtime-dependency-advanced",
        type=str,
        help=argparse.SUPPRESS,
    )

    parser.add_argument(
        "--runtime-dependency-package-enabled",
        action="append",
        default=[],
        help=argparse.SUPPRESS,
    )

    parser.add_argument(
        "--runtime-dependency-use-detected-globals",
        action="store_true",
        help=argparse.SUPPRESS,
    )

    parser.add_argument(
        "--runtime-dependency-download-url",
        type=str,
        help=argparse.SUPPRESS,
    )

    parser.add_argument(
        "--runtime-dependency-download-dir",
        type=str,
        help=argparse.SUPPRESS,
    )

    parser.add_argument(
        "--runtime-dependency-expected-signer-thumbprint",
        type=str,
        help=argparse.SUPPRESS,
    )

    parser.add_argument(
        "--runtime-dependency-require-trusted-chain",
        type=str,
        help=argparse.SUPPRESS,
    )

    return parser.parse_known_args()


def run_pro_agent_server() -> int:
    from ide_interaction.codegen.pro_agent_server import main as pro_agent_main

    return int(pro_agent_main())


def run_codegen_gui() -> int:
    from ide_interaction.codegen.gui_entry import main as codegen_gui_main

    return int(codegen_gui_main())


def run_codegen_python_lsp() -> int:
    from ide_interaction.codegen.language_server_entry import main as lsp_main

    return int(lsp_main())


def run_codegen_remote_workspace_smoke(workspace_root: str) -> int:
    from settings_modules.settings_manager import SettingsManager
    from ide_interaction.codegen.agent_core.openhands_remote_smoke import (
        run_configured_remote_workspace_smoke_cli,
    )

    return int(run_configured_remote_workspace_smoke_cli(
        workspace_root, settings_manager=SettingsManager.instance()
    ))


def run_packaged_codegen_lsp_smoke() -> int:
    from ide_interaction.codegen.editor_host.external_lsp_smoke import (
        run_python_lsp_stdio_smoke,
    )

    try:
        result = run_python_lsp_stdio_smoke(timeout_seconds=20.0)
    except Exception as exc:
        print(
            json.dumps(
                {
                    "smoke": "packaged-codegen-python-lsp",
                    "runtime_ready": False,
                    "error": f"{type(exc).__name__}: {exc}",
                },
                ensure_ascii=False,
            )
        )
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


def run_packaged_llm_smoke() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
        force=True,
    )
    smoke_logger = logging.getLogger("packaged.llm_smoke")
    result = {
        "smoke": "packaged-llm",
        "runtime": "litellm",
        "project_root": str(PROJECT_ROOT),
    }

    try:
        import litellm  # noqa: F401
        from llm.core import LLMInvokeRequest, LLMProfile, LLMProfileService  # noqa: F401

        result["runtime_available"] = True
        result["contracts_available"] = True
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except Exception as exc:
        smoke_logger.exception("Packaged LLM smoke failed")
        result["runtime_available"] = False
        result["error_type"] = type(exc).__name__
        result["error"] = str(exc)
        print(json.dumps(result, ensure_ascii=False))
        return 1


def run_packaged_app_contract_smoke() -> int:
    """Exercise critical application contracts inside the compiled executable."""

    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
        force=True,
    )
    smoke_logger = logging.getLogger("packaged.app_contract_smoke")
    build_profile = str(
        os.environ.get("SCREPH_PACKAGE_PROFILE") or "full"
    ).strip().lower()
    result = {
        "smoke": "packaged-app-contract",
        "build_profile": build_profile,
        "project_root": str(PROJECT_ROOT),
        "checks": {},
    }

    try:
        from gui.app import Application as ScrephApplication
        from optional_features.registry import (
            clear_optional_feature_registry_cache,
            get_optional_feature_registry,
        )
        from screen_selector.selector.application.save_profile_service import (
            get_code_tool_display_name,
            iter_code_tool_options,
        )

        if not isinstance(ScrephApplication, type):
            raise RuntimeError("Packaged GUI application entry point is unavailable.")
        result["checks"]["gui_startup_import"] = True

        if build_profile == "full":
            # Demonstrations load QtTest lazily. GUI startup alone misses a
            # pruned Qt6Test.dll and leaves the installed playback unusable.
            from application_test_lab.journeys.base import LiveJourneyExecution

            if not isinstance(LiveJourneyExecution, type):
                raise RuntimeError("Packaged demonstration engine is unavailable.")
            result["checks"]["demonstration_engine_import"] = True

            from PySide6.QtMultimedia import QMediaPlayer
            from PySide6.QtWidgets import QApplication

            smoke_app = QApplication.instance() or QApplication([])
            media_player = QMediaPlayer(smoke_app)
            if not media_player.isAvailable():
                raise RuntimeError(
                    "Packaged Qt Multimedia backend is unavailable: "
                    + media_player.errorString()
                )
            result["checks"]["demonstration_audio_backend"] = True

        options = iter_code_tool_options()
        normalized_modes = [str(mode or "").strip().lower() for _, mode in options]
        if not normalized_modes or any(not mode for mode in normalized_modes):
            raise RuntimeError("Save-profile code tool options contain an empty mode.")
        if len(normalized_modes) != len(set(normalized_modes)):
            raise RuntimeError("Save-profile code tool options contain duplicate modes.")
        if get_code_tool_display_name("codegen") != "Screph Code":
            raise RuntimeError("Save-profile display name resolution failed for codegen.")
        result["checks"]["save_profile_code_tools"] = {
            "count": len(options),
            "modes": normalized_modes,
        }

        clear_optional_feature_registry_cache()
        optional_features = get_optional_feature_registry()
        removed_monetization_bindings = (
            "monetization_service",
            "balance_widget",
            "voice_monetization_tab",
        )
        if any(hasattr(optional_features, name) for name in removed_monetization_bindings):
            raise RuntimeError("Removed monetization bindings remain in packaged Screph.")
        result["checks"]["monetization_removed"] = True

        from learning_workspace.packaged_smoke import (
            run_learning_gui_cpu_contract,
        )

        with tempfile.TemporaryDirectory(
            prefix="screph-packaged-learning-contract-"
        ) as learning_contract_root:
            result["checks"]["learning_gui_cpu_contract"] = (
                run_learning_gui_cpu_contract(learning_contract_root)
            )

        if build_profile == "full":
            from ide_interaction.codegen.file_runner import (
                CodegenFileRunnerManager,
                FinalCodeFileRunner,
            )
            from ide_interaction.codegen.target_files.resolver import (
                DEFAULT_TARGET_PROFILE,
                resolve_codegen_target_profile,
            )

            runner_manager = CodegenFileRunnerManager()
            if len(runner_manager._runners) != 1 or not isinstance(
                runner_manager._runners[0], FinalCodeFileRunner
            ):
                raise RuntimeError("Unexpected Codegen file-runner registry contents.")
            if resolve_codegen_target_profile() != DEFAULT_TARGET_PROFILE:
                raise RuntimeError("Unexpected default Codegen target profile.")
            result["checks"]["codegen_static_services"] = True

        result["passed"] = True
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except Exception as exc:
        smoke_logger.exception("Packaged application contract smoke failed")
        result.update(
            {
                "passed": False,
                "error_type": type(exc).__name__,
                "error": str(exc),
                "traceback": traceback.format_exc(),
            }
        )
        print(json.dumps(result, ensure_ascii=False))
        return 1


def run_packaged_runtime_import_smoke(manifest_path: str | None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
        force=True,
    )
    smoke_logger = logging.getLogger("packaged.runtime_import_smoke")
    result = {
        "smoke": "packaged-runtime-import",
        "project_root": str(PROJECT_ROOT),
        "manifest_path": str(manifest_path or ""),
    }

    try:
        if not manifest_path:
            raise ValueError("Runtime import smoke manifest path was not provided.")

        manifest_file = Path(manifest_path)
        payload = json.loads(manifest_file.read_text(encoding="utf-8"))
        modules = [
            str(module).strip()
            for module in payload.get("modules", [])
            if str(module).strip()
        ]
        failures = []
        imported = []

        for module_name in modules:
            try:
                __import__(module_name)
                imported.append(module_name)
            except Exception as exc:
                smoke_logger.warning(
                    "Packaged runtime import smoke failed for module '%s': %s: %s",
                    module_name,
                    type(exc).__name__,
                    exc,
                    exc_info=True,
                )
                failures.append(
                    {
                        "module": module_name,
                        "error_type": type(exc).__name__,
                        "error": str(exc),
                        "traceback": traceback.format_exc(),
                    }
                )

        result["module_count"] = len(modules)
        result["imported"] = imported
        result["failures"] = failures
        print(json.dumps(result, ensure_ascii=False))
        return 0 if not failures else 2
    except Exception as exc:
        smoke_logger.exception("Packaged runtime import smoke failed")
        result["error_type"] = type(exc).__name__
        result["error"] = str(exc)
        print(json.dumps(result, ensure_ascii=False))
        return 1


def run_packaged_codegen_openhands_smoke() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
        force=True,
    )
    smoke_logger = logging.getLogger("packaged.codegen_openhands_smoke")
    result = {
        "smoke": "packaged-codegen-openhands",
        "project_root": str(PROJECT_ROOT),
    }

    try:
        from ide_interaction.codegen.agent_core.openhands_action_request_tool import (
            ScrephActionRequestAction,
            ScrephActionRequestObservation,
        )
        from ide_interaction.codegen.agent_core.openhands_probe import (
            load_openhands_runtime_primitives,
            probe_openhands_runtime,
        )
        from ide_interaction.codegen.agent_core.openhands_project_context import (
            build_openhands_agent_context,
            register_openhands_full_mode_subagents,
        )

        probe = probe_openhands_runtime(try_import=True)
        primitives = load_openhands_runtime_primitives()
        with tempfile.TemporaryDirectory(
            prefix="screph-packaged-openhands-context-"
        ) as workspace_dir:
            workspace_root = Path(workspace_dir)
            (workspace_root / "AGENTS.md").write_text(
                "Packaged modern project instruction.\n",
                encoding="utf-8",
            )
            legacy_dir = workspace_root / ".openhands" / "skills"
            legacy_dir.mkdir(parents=True)
            (legacy_dir / "legacy.md").write_text(
                "---\nname: packaged-legacy-sentinel\n---\nLegacy.\n",
                encoding="utf-8",
            )
            _context, context_diagnostics = build_openhands_agent_context(
                primitives=primitives,
                workspace_root=workspace_root,
                system_prompt="Packaged Screph Code system prompt.",
            )
            subagent_diagnostics = register_openhands_full_mode_subagents(
                primitives=primitives,
                workspace_root=workspace_root,
            )

        action_properties = ScrephActionRequestAction.model_json_schema().get(
            "properties", {}
        )
        observation_properties = (
            ScrephActionRequestObservation.model_json_schema().get(
                "properties", {}
            )
        )
        action_fields = tuple(action_properties.keys())
        observation_fields = tuple(observation_properties.keys())
        project_context_ready = bool(
            "agents" in context_diagnostics.skill_names
            and "screph-code-runtime" in context_diagnostics.skill_names
            and "packaged-legacy-sentinel" not in context_diagnostics.skill_names
        )
        feedback_tool_ready = bool(
            "request_kind" in action_fields
            and "request_kind" in observation_fields
            and action_properties.get("kind", {}).get("const")
            == "ScrephActionRequestAction"
            and observation_properties.get("kind", {}).get("const")
            == "ScrephActionRequestObservation"
        )
        result.update(
            {
                "runtime_source": str(getattr(probe.layout, "source", "") or "unknown"),
                "runtime_repo_root": str(probe.layout.repo_root),
                "vendored_repo_root": str(probe.layout.repo_root),
                "source_roots": [str(path) for path in probe.layout.source_roots],
                "runtime_source_present": bool(probe.layout.present),
                "vendored_sdk_present": bool(probe.layout.present),
                "missing_required_imports": list(probe.missing_required_imports),
                "missing_optional_imports": list(probe.missing_optional_imports),
                "import_error": str(probe.import_error or ""),
                "runtime_ready": bool(probe.runtime_ready),
                "reasons": list(probe.reasons),
                "project_context_ready": project_context_ready,
                "project_skill_names": list(context_diagnostics.skill_names),
                "builtin_subagent_names": list(
                    subagent_diagnostics.builtin_agent_names
                ),
                "feedback_tool_ready": feedback_tool_ready,
                "feedback_action_fields": list(action_fields),
                "feedback_observation_fields": list(observation_fields),
            }
        )
        ready = (
            bool(probe.runtime_ready)
            and not probe.missing_required_imports
            and not str(probe.import_error or "").strip()
            and project_context_ready
            and feedback_tool_ready
            and set(subagent_diagnostics.builtin_agent_names)
            == {"screph-code-explorer", "screph-test-runner"}
        )
        print(json.dumps(result, ensure_ascii=False))
        return 0 if ready else 2
    except Exception as exc:
        smoke_logger.exception("Packaged Codegen OpenHands runtime smoke failed")
        result.update(
            {
                "vendored_sdk_present": False,
                "runtime_source_present": False,
                "runtime_source": "unknown",
                "missing_required_imports": [],
                "missing_optional_imports": [],
                "import_error": f"{type(exc).__name__}: {exc}",
                "runtime_ready": False,
                "reasons": ["probe_exception"],
                "error_type": type(exc).__name__,
                "error": str(exc),
                "traceback": traceback.format_exc(),
            }
        )
        print(json.dumps(result, ensure_ascii=False))
        return 1


# Ending such a process, also by force, does not mean that a received change broke the start.
_MODES_WITHOUT_MAIN_WINDOW = (
    "application_demo_helper", "application_test_lab", "codegen_gui", "codegen_python_lsp",
    "codegen_remote_workspace_smoke", "codegen_terminal_worker", "oauth_callback", "packaged_app_contract_smoke",
    "packaged_codegen_lsp_smoke", "packaged_codegen_openhands_smoke", "packaged_linux_native_smoke",
    "packaged_llm_smoke", "packaged_runtime_import_smoke", "pro_agent", "runtime_dependencies", "server_only",
)


def main():
    """
    Main function of the project.
    Creates and runs the application with support for operating modes.
    """
    # Parse command-line arguments
    try:
        args, extra_args = parse_arguments()
    except SystemExit:  # --help or a wrong argument
        program_changes.finish_start(confirm=False)
        raise
    if extra_args or any(getattr(args, name, None) for name in _MODES_WITHOUT_MAIN_WINDOW):
        program_changes.finish_start(confirm=False)
    test_session_name = str(
        getattr(args, "application_test_session", "") or ""
    ).strip()
    test_workspace = str(
        getattr(args, "application_test_workspace", "") or ""
    ).strip()
    if bool(test_session_name) != bool(test_workspace):
        print(
            "ERROR: --application-test-session and "
            "--application-test-workspace must be provided together",
            file=sys.stderr,
        )
        return 2
    from utils.launch_identity import (
        LAUNCHER_MCP_AGENT,
        LAUNCHER_TEST_LAB,
        LAUNCHER_USER,
        record_launch,
    )

    # Window titles name who started this process (several instances run at once).
    record_launch(
        LAUNCHER_TEST_LAB if test_session_name
        else LAUNCHER_MCP_AGENT if args.agent_control_dir
        else LAUNCHER_USER,
        agent_name=str(getattr(args, "agent_name", "") or ""),
    )
    automation_manager_path = None
    if extra_args:
        manager_path = Path(extra_args[0])
        if (
            manager_path.name in {"main.py", "manager.py"}
            and "automation_manager" in manager_path.parts
            and manager_path.exists()
        ):
            automation_manager_path = manager_path
        else:
            print(
                "ERROR: unrecognized arguments: " + " ".join(extra_args),
                file=sys.stderr,
            )
            return 2

    if getattr(args, "application_demo_helper", None):
        from application_test_lab.runtime_commands import run_helper
        return run_helper(args.application_demo_helper, args.application_demo_arguments)
    if args.config_dir:
        os.environ["SCREPH_CONFIG_DIR"] = args.config_dir
    if getattr(args, "packaged_linux_native_smoke", False):
        from runtime.linux_native_smoke import main as linux_native_smoke_main

        return linux_native_smoke_main()
    if test_session_name:
        from application_test_lab.model_budget import install_test_model_budget

        install_test_model_budget()
        from application_test_lab.model_access import initialize_model_access

        initialize_model_access()
    if getattr(args, "application_test_lab", False):
        from application_test_lab.window import run_application_test_lab

        return run_application_test_lab(project_root=PROJECT_ROOT)
    from utils.ml_cache_environment import configure_managed_ml_cache_environment

    configure_managed_ml_cache_environment()
    if getattr(args, "runtime_dependencies", None):
        from runtime.dependencies.cli import run_from_main_args

        return run_from_main_args(args)
    if automation_manager_path is not None:
        sys.argv = [str(automation_manager_path)] + extra_args[1:]
        from automation_runtime.manager_gui.automation_manager.main import main as am_main

        am_main()
        return 0

    if getattr(args, "pro_agent", False):
        return run_pro_agent_server()

    if getattr(args, "codegen_python_lsp", False):
        return run_codegen_python_lsp()

    if getattr(args, "codegen_terminal_worker", None):
        from ide_interaction.codegen.terminal.worker import main as terminal_worker_main

        return terminal_worker_main(args.codegen_terminal_worker)

    remote_workspace_root = getattr(
        args,
        "codegen_remote_workspace_smoke",
        None,
    )
    if remote_workspace_root:
        return run_codegen_remote_workspace_smoke(remote_workspace_root)

    if getattr(args, "packaged_llm_smoke", False):
        return run_packaged_llm_smoke()

    if getattr(args, "packaged_app_contract_smoke", False):
        return run_packaged_app_contract_smoke()

    if getattr(args, "packaged_runtime_import_smoke", False):
        return run_packaged_runtime_import_smoke(
            getattr(args, "packaged_runtime_import_manifest", None)
        )

    if getattr(args, "packaged_codegen_openhands_smoke", False):
        return run_packaged_codegen_openhands_smoke()

    if getattr(args, "packaged_codegen_lsp_smoke", False):
        return run_packaged_codegen_lsp_smoke()

    # Handle server-only mode
    if args.server_only:
        if args.mode != "dev":
            print("ERROR: --server-only can only be used with --mode dev")
            return 1

        print("Starting development server only...")
        # Configure the mode without starting the server (we will start it manually)
        setup_environment_mode(args.mode, start_server=False)
        return 0 if start_dev_server_if_needed() else 1

        # Launch the server only
        # if start_dev_server_if_needed():
        #     print("\nDevelopment server started successfully!")
        #     print("Press Ctrl+C to stop the server...")
        #     try:
        #         # Keep the process alive
        #         import time
        #         while True:
        #             time.sleep(1)
        #     except KeyboardInterrupt:
        #         print("\nStopping server...")
        #         # Server shutdown can be added here
        #         return 0
        # else:
        #     print("Failed to start development server")
        #     return 1

    # Set up the operating mode (normal launch)
    setup_environment_mode(args.mode)

    # Logging setup
    settings_manager, log_file = _configure_startup_logging(args)
    try:
        register_exception_logger(__name__)
        # CRASH DIAGNOSTICS - read this before analysing a crash or freeze.
        # The minimal level always runs: faulthandler.log, session.json that
        # stays "running" unless the exit was clean, Python exception hooks
        # (logs/crash_reports/<session>/). The DETAILED level - GUI input
        # breadcrumbs (breadcrumbs.jsonl) and 5 s runtime_state.json
        # heartbeats - is OFF by default: it wrote to disk on every mouse
        # event and cost 50-90 ms per click. Turn it on to reproduce a crash:
        #   * SCREPH_CRASH_DIAGNOSTICS=1 (0 forces it off), for one run;
        #   * python main.py --verbose (a debug run; dev mode alone does not);
        #   * Selector menu "File -> Detailed crash diagnostics" or setting
        #     logging.crash_reports.detailed_enabled=true (applies at once).
        # Owner and contract: utils/crash_reporting.py, DetailedDiagnosticsState;
        # docs/implementation/CRASH_REPORTING.md.
        initialize_crash_reporting(
            settings_manager=settings_manager,
            log_file=log_file,
            app_version=get_app_version(),
            debug_run=bool(getattr(args, "verbose", False)),
        )
    except Exception as e:
        print(f"Failed to initialize crash reporting: {e}")

    logger = logging.getLogger(__name__)
    logger.info(f"Starting Screph in mode: {args.mode.upper()}")
    logger.info(f"API URL: {os.environ.get('SCREPH_API_BASE_URL')}")

    # Set up additional configuration paths
    if args.config_dir:
        logger.info(f"Configuration directory: {args.config_dir}")

    dev_server_supervisor = (
        get_default_dev_server_supervisor()
        if args.mode == "dev"
        and not args.server_only
        and not getattr(args, "codegen_gui", False)
        else None
    )

    exit_code = 1
    test_lifecycle = None
    try:
        if args.profile_startup:
            import cProfile
            import pstats
            import io
            pr = cProfile.Profile()
            pr.enable()
            result = 1
            try:
                from gui.app import Application
                app = Application(
                    sys.argv,
                    agent_control_dir=args.agent_control_dir,
                    dev_server_supervisor=dev_server_supervisor,
                    selector_learning_workspace_root=(
                        test_workspace if test_session_name else None
                    ),
                    startup_background_services_enabled=(
                        not bool(test_session_name or args.agent_control_dir)
                    ),
                )
                if dev_server_supervisor is not None:
                    dev_server_supervisor.start()
                if args.oauth_callback:
                    logger.info("OAuth callback received")
                    result = _handle_oauth_callback_process(
                        app,
                        args.oauth_callback,
                    )
                else:
                    result = app.run()
                exit_code = result
            finally:
                pr.disable()
                s = io.StringIO()
                ps = pstats.Stats(pr, stream=s).sort_stats("cumtime")
                ps.print_stats(50)
                print(s.getvalue())
            return result
        # Create and run the application without profiling
        if getattr(args, "codegen_gui", False):
            exit_code = run_codegen_gui()
            return exit_code

        from gui.app import Application
        app = Application(
            sys.argv,
            agent_control_dir=args.agent_control_dir,
            dev_server_supervisor=dev_server_supervisor,
            selector_learning_workspace_root=(
                test_workspace if test_session_name else None
            ),
            startup_background_services_enabled=not bool(test_session_name or args.agent_control_dir),
            test_dialog_guard_root=test_workspace if test_session_name else None,
        )
        application_test_session = None
        if test_session_name:
            from application_test_lab.session_server import (
                install_application_test_session,
            )

            application_test_session = install_application_test_session(
                app,
                server_name=test_session_name,
                workspace_root=test_workspace,
                python_executable=(
                    getattr(args, "application_test_python", None)
                    or sys.executable
                ),
            )
            from application_test_lab.lifecycle_diagnostics import record_test_lifecycle
            def test_lifecycle(phase, **details):
                record_test_lifecycle(test_workspace, phase, application=app, **details)
        if dev_server_supervisor is not None:
            dev_server_supervisor.start()

        # Handle the OAuth callback if one was passed
        if args.oauth_callback:
            logger.info("OAuth callback received")
            exit_code = _handle_oauth_callback_process(
                app,
                args.oauth_callback,
            )
            return exit_code

        if test_lifecycle is not None:
            test_lifecycle("app_run_enter")
        from PySide6.QtCore import QTimer

        # Counted from the running event loop: building the window can itself take longer than that.
        QTimer.singleShot(0, lambda: QTimer.singleShot(10_000, program_changes.finish_start))
        exit_code = app.run()
        if test_lifecycle is not None:
            test_lifecycle("app_run_returned", snapshot=True, exit_code=exit_code)
        if application_test_session is not None:
            test_lifecycle("session_close_enter")
            application_test_session.close()
            test_lifecycle("session_close_returned")
        return exit_code

    except KeyboardInterrupt:
        logger.info("Application interrupted by the user")
        exit_code = 0
        return 0
    except ModuleNotFoundError as e:
        _log_missing_dependency_hint(e)
        logger.error(f"Critical application error: {e}", exc_info=True)
        _record_critical_startup_exception("main.module_not_found", e)
        exit_code = 1
        return 1
    except Exception as e:
        logger.error(f"Critical application error: {e}", exc_info=True)
        _record_critical_startup_exception("main.critical_exception", e)
        exit_code = 1
        return 1
    finally:
        if exit_code == 0:
            program_changes.finish_start()
        if test_lifecycle is not None:
            test_lifecycle("crash_reporting_shutdown_enter")
        shutdown_crash_reporting(exit_code=exit_code)
        if test_lifecycle is not None:
            test_lifecycle("crash_reporting_shutdown_returned")
            test_lifecycle("main_returning", snapshot=True, exit_code=exit_code)


if __name__ == "__main__":
    sys.exit(main())
