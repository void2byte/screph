#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Dedicated packaged entry point for Screph Pro Agent and Screph Code GUI."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from utils.dll_directories import add_persistent_dll_directories
from utils.runtime_detection import configure_compiled_executable

configure_compiled_executable(module_globals=globals())


PROJECT_ROOT = Path(__file__).parent.absolute()

# A compiled Pro Agent is also a possible parent of the shared Codex server.
if (__name__ == "__main__" and sys.platform == "linux"
        and sys.argv[1:2] == ["--internal-linux-process-supervisor"]):
    from screph_process.linux_scope_worker import main as _linux_process_supervisor_main
    raise SystemExit(_linux_process_supervisor_main(sys.argv[2:]))

if (__name__ == "__main__" and sys.platform == "linux"
        and sys.argv[1:] == ["--internal-x11-window-worker"]):
    from screph_capture.x11_window_worker import main as _x11_window_worker_main
    raise SystemExit(_x11_window_worker_main())

if (__name__ == "__main__" and sys.platform == "linux"
        and sys.argv[1:] == ["--screph-x11-hotkeys-worker"]):
    from screen_selector.tray.x11_hotkey_worker import worker_main as _x11_hotkey_worker_main
    raise SystemExit(_x11_hotkey_worker_main())

if (__name__ == "__main__" and sys.platform == "win32"
        and sys.argv[1:] == ["--internal-win32-window-worker"]):
    from screph_capture.win32_window_worker import main as _win32_window_worker_main
    raise SystemExit(_win32_window_worker_main())


def _resolve_shared_runtime_root(bundle_root: Path) -> Path | None:
    bundle_name = bundle_root.name.lower()
    agent_name = "pro_agent.exe" if sys.platform == "win32" else "pro_agent"
    if bundle_name != "pro_agent" and not (bundle_root / agent_name).is_file():
        return None

    candidate = bundle_root.parent
    if candidate == bundle_root:
        return None

    main_name = "screph.exe" if sys.platform == "win32" else "screph"
    markers = (main_name, "protected", "torch", "openai", "PySide6")
    if any((candidate / marker).exists() for marker in markers):
        return candidate.resolve()
    return None


def _resolve_runtime_roots(bundle_root: Path) -> tuple[Path, ...]:
    roots: list[Path] = []
    seen: set[str] = set()
    for candidate in (bundle_root, _resolve_shared_runtime_root(bundle_root)):
        if candidate is None or not candidate.exists() or not candidate.is_dir():
            continue
        resolved = candidate.resolve()
        normalized = str(resolved)
        if normalized in seen:
            continue
        seen.add(normalized)
        roots.append(resolved)
    return tuple(roots)


def _prepend_import_roots(*directories: Path) -> list[str]:
    existing = list(sys.path)
    new_entries: list[str] = []
    for directory in directories:
        resolved = str(directory.resolve())
        if resolved in existing or resolved in new_entries:
            continue
        new_entries.append(resolved)

    if new_entries:
        sys.path[:0] = new_entries

    return new_entries


RUNTIME_ROOTS = _resolve_runtime_roots(PROJECT_ROOT)
_prepend_import_roots(*RUNTIME_ROOTS)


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


def _configure_packaged_qt_runtime(*base_dirs: Path) -> list[str]:
    if sys.platform != "win32":
        return []

    runtime_dirs: list[Path] = []
    seen: set[str] = set()
    for base_dir in base_dirs:
        pyside_dir = base_dir / "PySide6"
        shiboken_dir = base_dir / "shiboken6"
        for candidate in (base_dir, pyside_dir, shiboken_dir):
            if not candidate.exists() or not candidate.is_dir():
                continue
            resolved = candidate.resolve()
            normalized = str(resolved)
            if normalized in seen:
                continue
            seen.add(normalized)
            runtime_dirs.append(resolved)

    if not runtime_dirs:
        return []

    _prepend_runtime_path_entries(*runtime_dirs)
    return add_persistent_dll_directories(*runtime_dirs)


_configure_packaged_qt_runtime(*RUNTIME_ROOTS)

from utils.protected_runtime import configure_protected_runtime
from utils.vendored_runtime import configure_vendored_runtime

for runtime_root in RUNTIME_ROOTS:
    configure_vendored_runtime(runtime_root)
    configure_protected_runtime(runtime_root)

# Keep Flake8's stdin/stdout separate from Pro Agent and GUI bootstrap.
if (__name__ == "__main__"
        and sys.argv[1:2] == ["--internal-codegen-flake8"]):
    from ide_interaction.codegen.packaged_flake8 import run_flake8_worker

    raise SystemExit(run_flake8_worker(sys.argv[2:]))


def parse_arguments():
    parser = argparse.ArgumentParser(
        description="Screph Pro Agent runtime",
    )
    parser.add_argument(
        "--codegen-gui",
        action="store_true",
        help="Run Screph Code GUI instead of the Pro Agent server",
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
        "--packaged-codegen-lsp-smoke",
        action="store_true",
        help=argparse.SUPPRESS,
    )
    return parser.parse_args()


def run_pro_agent_server() -> int:
    from ide_interaction.codegen.pro_agent_server import main as pro_agent_main

    return int(pro_agent_main())


def run_codegen_gui() -> int:
    from ide_interaction.codegen.gui_entry import main as codegen_gui_main

    return int(codegen_gui_main())


def run_codegen_python_lsp() -> int:
    from ide_interaction.codegen.language_server_entry import main as lsp_main

    return int(lsp_main())


def run_codegen_terminal_worker(config_path: str) -> int:
    from ide_interaction.codegen.terminal.worker import main as terminal_worker_main

    return int(terminal_worker_main(config_path))


def run_codegen_remote_workspace_smoke(workspace_root: str) -> int:
    from settings_modules.settings_manager import SettingsManager
    from ide_interaction.codegen.agent_core.openhands_remote_smoke import (
        run_configured_remote_workspace_smoke_cli,
    )

    return int(run_configured_remote_workspace_smoke_cli(
        workspace_root, settings_manager=SettingsManager.instance()
    ))


def run_packaged_codegen_lsp_smoke() -> int:
    import json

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


def main() -> int:
    args = parse_arguments()
    if getattr(args, "codegen_python_lsp", False):
        return run_codegen_python_lsp()
    if getattr(args, "codegen_terminal_worker", None):
        return run_codegen_terminal_worker(args.codegen_terminal_worker)
    remote_workspace_root = getattr(
        args,
        "codegen_remote_workspace_smoke",
        None,
    )
    if remote_workspace_root:
        return run_codegen_remote_workspace_smoke(remote_workspace_root)
    if getattr(args, "packaged_codegen_lsp_smoke", False):
        return run_packaged_codegen_lsp_smoke()
    if getattr(args, "codegen_gui", False):
        return run_codegen_gui()
    return run_pro_agent_server()


if __name__ == "__main__":
    raise SystemExit(main())
