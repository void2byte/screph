"""Command line of the program."""

import argparse

from runtime.program_changes import startup as program_changes
from screph_process.messages import translate
from utils.runtime_mode import get_default_mode_for_runtime


# Internal options of the installer, the build checks and Test Lab. ``--help`` does not show them.
_HIDDEN_FLAGS = (
    "--codegen-python-lsp",
    "--packaged-llm-smoke",
    "--packaged-app-contract-smoke",
    "--packaged-runtime-import-smoke",
    "--packaged-linux-native-smoke",
    "--packaged-codegen-openhands-smoke",
    "--packaged-codegen-lsp-smoke",
    "--runtime-dependency-pretty",
    "--runtime-dependency-no-save",
    "--runtime-dependency-dry-run",
    "--runtime-dependency-repair",
    "--runtime-dependency-use-detected-globals",
)
_HIDDEN_VALUES = (
    "--packaged-runtime-import-manifest",
    "--application-test-session",
    "--application-test-workspace",
    "--application-test-python",
    "--runtime-dependency-output",
    "--runtime-dependency-source",
    "--runtime-dependency-enabled",
    "--runtime-dependency-custom-path",
    "--runtime-dependency-external-payload-path",
    "--runtime-dependency-advanced",
    "--runtime-dependency-download-url",
    "--runtime-dependency-download-dir",
    "--runtime-dependency-expected-signer-thumbprint",
    "--runtime-dependency-require-trusted-chain",
)
_HIDDEN_LISTS = (
    "--runtime-dependency-component",
    "--runtime-dependency-package-enabled",
)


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
        "--application-test-lab",
        action="store_true",
        help=translate("ApplicationMessages", "Открыть графическую лабораторию тестов Screph"),
    )

    parser.add_argument("--application-demo-helper", choices=("encode", "decode-video", "capture-target", "screen-capture"), help=argparse.SUPPRESS)
    parser.add_argument("--application-demo-arguments", nargs=argparse.REMAINDER, default=[], help=argparse.SUPPRESS)

    parser.add_argument(
        "--runtime-dependencies",
        choices=["manifest", "check", "install", "remove", "configure", "download"],
        help=argparse.SUPPRESS,
    )

    for name in _HIDDEN_FLAGS:
        parser.add_argument(name, action="store_true", help=argparse.SUPPRESS)
    for name in _HIDDEN_VALUES:
        parser.add_argument(name, type=str, help=argparse.SUPPRESS)
    for name in _HIDDEN_LISTS:
        parser.add_argument(name, action="append", default=[], help=argparse.SUPPRESS)

    return parser.parse_known_args()
