#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""
Основной файл проекта Screph.
Предоставляет точку входа для запуска GUI приложения.
"""

import argparse
import logging
import os
import sys
from pathlib import Path

from utils.dll_directories import add_persistent_dll_directories

# Добавление корневой директории проекта в путь поиска модулей
PROJECT_ROOT = Path(__file__).parent.absolute()
sys.path.insert(0, str(PROJECT_ROOT))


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

    verify_cmd = r"powershell -ExecutionPolicy Bypass -File scripts\verify_python_venv.ps1"
    sync_cmd = r".\venv\Scripts\python.exe -m pip install -r requirements.txt"
    rebuild_cmd = r".\.python\python.exe scripts\setup\setup_venv.py"

    logging.getLogger(__name__).error(
        "Missing external dependency '%s'. The active project venv is likely out of sync with requirements.txt. "
        "Verify with `%s`, resync with `%s`, or recreate the venv with `%s`.",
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

# Подсказка pydub, чтобы не сканировал систему в поисках ffmpeg
os.environ.setdefault("FFMPEG_BINARY", "ffmpeg")

# Workaround: предотвратить попытку debugpy/IPython интегрировать Qt через устаревший QtGui.QApplication.
# В режиме отладки принудительно используем неинтерактивный backend Matplotlib,
# и явно указываем использование PySide6 для Qt.
try:
    if "debugpy" in sys.modules:
        os.environ.setdefault("QT_API", "pyside6")
        os.environ.setdefault("MPLBACKEND", "Agg")
        import matplotlib

        # Используем неинтерактивный backend, чтобы не вызывать enable_gui('qt')
        matplotlib.use(os.environ["MPLBACKEND"])
        try:
            matplotlib.interactive(False)
        except Exception:
            # Некоторые версии matplotlib могут не иметь interactive()
            pass
except Exception:
    # Если что-то пошло не так, просто продолжаем без изменений
    logging.getLogger(__name__).error("Error setting up Qt backend", exc_info=True)
    pass

from logging_config import setup_logging
from utils.dev_server_launcher import (
    format_process_output as _dev_server_format_process_output,
)
from utils.dev_server_launcher import (
    notify_server_failed as _dev_server_notify_server_failed,
)
from utils.dev_server_launcher import (
    set_dev_server_result_callback as _set_dev_server_result_callback_impl,
)
from utils.dev_server_launcher import (
    start_dev_server_async as _start_dev_server_async_impl,
)
from utils.dev_server_launcher import (
    start_dev_server_if_needed as _start_dev_server_if_needed_impl,
)
from utils.app_paths import get_default_log_file_path
from utils.app_version import get_app_version
from utils.crash_reporting import (
    initialize_crash_reporting,
    register_exception_logger,
    shutdown_crash_reporting,
)
from utils.runtime_mode import (
    get_default_mode_for_runtime,
    setup_environment_mode as _setup_environment_mode_impl,
)

# Настройка логирования для main.py
logger = logging.getLogger(__name__)


def start_dev_server_if_needed():
    return _start_dev_server_if_needed_impl()


def start_dev_server_async():
    return _start_dev_server_async_impl()


def _format_process_output(stdout: str | None, stderr: str | None) -> str:
    return _dev_server_format_process_output(stdout, stderr)


def _notify_server_failed(title: str, message: str):
    return _dev_server_notify_server_failed(title, message)


def set_dev_server_result_callback(callback):
    return _set_dev_server_result_callback_impl(callback)


def setup_environment_mode(mode: str, start_server: bool = True):
    return _setup_environment_mode_impl(mode, start_server=start_server)


def parse_arguments():
    """
    Парсинг аргументов командной строки.

    Returns:
        argparse.Namespace: Распарсенные аргументы
    """
    default_mode = get_default_mode_for_runtime()

    parser = argparse.ArgumentParser(
        description="Screph - Screen Element Management Application",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Примеры использования:
  python main.py                    # Запуск в режиме разработки (по умолчанию)
  python main.py --mode dev         # Явный запуск в режиме разработки
  python main.py --mode prod        # Запуск в продакшен режиме
  python main.py --server-only      # Запуск только сервера разработки
  python main.py --pro-agent        # Запуск Screph Pro Agent вместо GUI
  python main.py --codegen-gui      # Запуск Screph Code GUI вместо основного окна
  python main.py --verbose          # Включить подробное логирование
  python main.py --mode prod -v     # Продакшен + подробные логи

Режимы работы:
  dev:  Разработка с HTTPS сервером на localhost (автоматический запуск)
  prod: Продакшен с сервером screph.com
        """,
    )

    parser.add_argument(
        "--mode",
        "-m",
        choices=["dev", "prod"],
        default=default_mode,
        help=f"Режим работы приложения (default: {default_mode})",
    )

    parser.add_argument(
        "--verbose",
        "-v",
        action="store_true",
        help="Включить подробное логирование (DEBUG уровень)",
    )

    parser.add_argument("--log-file", type=str, help="Путь к файлу логов (опционально)")

    parser.add_argument(
        "--config-dir",
        type=str,
        help="Директория для файлов конфигурации (опционально)",
    )

    parser.add_argument(
        "--oauth-callback",
        type=str,
        help="OAuth callback URI для обработки авторизации",
    )

    parser.add_argument(
        "--server-only",
        action="store_true",
        help="Запустить только сервер разработки (только для режима dev)",
    )

    parser.add_argument(
        "--profile-startup",
        action="store_true",
        help="Профилировать запуск приложения и вывести статистику",
    )

    parser.add_argument(
        "--pro-agent",
        action="store_true",
        help="Запустить Screph Pro Agent вместо GUI приложения",
    )

    parser.add_argument(
        "--codegen-gui",
        action="store_true",
        help="Запустить Screph Code GUI вместо основного окна приложения",
    )

    return parser.parse_known_args()


def run_pro_agent_server() -> int:
    from ide_interaction.codegen.pro_agent_server import main as pro_agent_main

    return int(pro_agent_main())


def run_codegen_gui() -> int:
    from ide_interaction.codegen.gui_entry import main as codegen_gui_main

    return int(codegen_gui_main())


def main():
    """
    Основная функция проекта.
    Создает и запускает приложение с поддержкой режимов работы.
    """
    # Парсинг аргументов командной строки
    args, extra_args = parse_arguments()
    if args.config_dir:
        os.environ["SCREPH_CONFIG_DIR"] = args.config_dir
    if extra_args:
        manager_path = Path(extra_args[0])
        if (
            manager_path.name in {"main.py", "manager.py"}
            and "automation_manager" in manager_path.parts
            and manager_path.exists()
        ):
            sys.argv = [str(manager_path)] + extra_args[1:]
            from automation_runtime.manager_gui.automation_manager.main import main as am_main
            am_main()
            return 0

    if getattr(args, "pro_agent", False):
        return run_pro_agent_server()

    # Обработка режима server-only
    if args.server_only:
        if args.mode != "dev":
            print("ERROR: --server-only can only be used with --mode dev")
            return 1

        print("Starting development server only...")
        # Настройка режима без запуска сервера (мы его запустим вручную)
        setup_environment_mode(args.mode, start_server=False)
        return 0 if start_dev_server_if_needed() else 1

        # Запуск только сервера
        # if start_dev_server_if_needed():
        #     print("\nDevelopment server started successfully!")
        #     print("Press Ctrl+C to stop the server...")
        #     try:
        #         # Держим процесс живым
        #         import time
        #         while True:
        #             time.sleep(1)
        #     except KeyboardInterrupt:
        #         print("\nStopping server...")
        #         # Здесь можно добавить остановку сервера
        #         return 0
        # else:
        #     print("Failed to start development server")
        #     return 1

    # Настройка режима работы (обычный запуск)
    setup_environment_mode(args.mode)

    # Определение уровня логирования
    if args.verbose:
        log_level = logging.DEBUG
    elif args.mode == "prod":
        log_level = logging.WARNING
    else:
        log_level = logging.INFO

    # Настройка логирования
    log_file = args.log_file
    clear_log = False
    settings_manager = None

    # Если файл логов не передан в аргументах, проверяем настройки
    if not log_file:
        try:
            from settings_modules.settings_manager import SettingsManager

            settings_manager = SettingsManager.instance()
            # По умолчанию True для развернутой программы, False для режима разработки
            default_log_to_file = getattr(sys, "frozen", False)
            if settings_manager.get_setting(
                "logging.to_file", default_log_to_file, expected_type=bool
            ):
                log_file = os.fspath(get_default_log_file_path())
                clear_log = True
        except Exception as e:
            print(f"Failed to load logging settings: {e}")
    elif settings_manager is None:
        try:
            from settings_modules.settings_manager import SettingsManager

            settings_manager = SettingsManager.instance()
        except Exception as e:
            print(f"Failed to load settings manager: {e}")

    setup_logging(log_level=log_level, log_file=log_file, clear_log=clear_log)
    try:
        register_exception_logger(__name__)
        initialize_crash_reporting(
            settings_manager=settings_manager,
            log_file=log_file,
            app_version=get_app_version(),
        )
    except Exception as e:
        print(f"Failed to initialize crash reporting: {e}")

    logger = logging.getLogger(__name__)
    logger.info(f"Запуск Screph в режиме: {args.mode.upper()}")
    logger.info(f"API URL: {os.environ.get('SCREPH_API_BASE_URL')}")

    # Настройка дополнительных путей конфигурации
    if args.config_dir:
        logger.info(f"Директория конфигурации: {args.config_dir}")

    if args.mode == "dev" and not args.server_only and not getattr(args, "codegen_gui", False):
        start_dev_server_async()

    exit_code = 1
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
                app = Application(sys.argv)
                if args.oauth_callback:
                    logger.info(f"Получен OAuth callback: {args.oauth_callback}")
                    if hasattr(app, "handle_oauth_callback"):
                        app.handle_oauth_callback(args.oauth_callback)
                    else:
                        logger.warning("Метод handle_oauth_callback не найден в приложении")
                    result = 0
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
        # Создание и запуск приложения без профилирования
        if getattr(args, "codegen_gui", False):
            exit_code = run_codegen_gui()
            return exit_code

        from gui.app import Application
        app = Application(sys.argv)

        # Обработка OAuth callback если передан
        if args.oauth_callback:
            logger.info(f"Получен OAuth callback: {args.oauth_callback}")
            # Передаем callback в приложение для обработки
            if hasattr(app, "handle_oauth_callback"):
                app.handle_oauth_callback(args.oauth_callback)
            else:
                logger.warning("Метод handle_oauth_callback не найден в приложении")
            exit_code = 0
            return 0  # Завершаем после обработки callback

        exit_code = app.run()
        return exit_code

    except KeyboardInterrupt:
        logger.info("Приложение прервано пользователем")
        exit_code = 0
        return 0
    except ModuleNotFoundError as e:
        _log_missing_dependency_hint(e)
        logger.error(f"Критическая ошибка приложения: {e}", exc_info=True)
        exit_code = 1
        return 1
    except Exception as e:
        logger.error(f"Критическая ошибка приложения: {e}", exc_info=True)
        exit_code = 1
        return 1
    finally:
        shutdown_crash_reporting(exit_code=exit_code)


if __name__ == "__main__":
    sys.exit(main())
