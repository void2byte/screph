#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Development server launcher helpers for Screph."""

from __future__ import annotations

import logging
import os
import subprocess
import threading
from collections.abc import Mapping
from pathlib import Path

import requests


logger = logging.getLogger(__name__)

_dev_server_result_callback = None


def _project_root() -> Path:
    return Path(__file__).resolve().parent.parent


def get_website_root(project_root: Path | None = None) -> Path:
    root = project_root or _project_root()
    override = str(os.environ.get("SCREPH_WEBSITE_ROOT", "")).strip()
    if override:
        return Path(override).expanduser().resolve()

    direct = root / "WebSite"
    if direct.exists():
        return direct.resolve()

    sibling = root.parent / "WebSite"
    if sibling.exists():
        return sibling.resolve()

    return direct


def get_dev_server_start_script(project_root: Path | None = None) -> Path:
    return get_website_root(project_root) / "local_dev" / "start_https.ps1"


def get_dev_server_restart_script(project_root: Path | None = None) -> Path:
    return get_website_root(project_root) / "local_dev" / "restart_https.ps1"


def get_dev_server_pid_file(project_root: Path | None = None) -> Path:
    return get_website_root(project_root) / ".local_dev_server.pid"


def get_dev_server_cert_path(project_root: Path | None = None) -> Path:
    return get_website_root(project_root) / "certs" / "localhost.cert.pem"


def get_website_venv_root(project_root: Path | None = None) -> Path | None:
    website_root = get_website_root(project_root)
    for candidate in (website_root / ".venv", website_root / "venv"):
        for python_rel in ("Scripts/python.exe", "bin/python"):
            if (candidate / python_rel).exists():
                return candidate.resolve()
    return None


def get_website_venv_python(project_root: Path | None = None) -> Path | None:
    venv_root = get_website_venv_root(project_root)
    if venv_root is None:
        return None
    for python_rel in ("Scripts/python.exe", "bin/python"):
        candidate = venv_root / python_rel
        if candidate.exists():
            return candidate.resolve()
    return None


def is_running_in_vscode_terminal(env: Mapping[str, str] | None = None) -> bool:
    current_env = os.environ if env is None else env
    if str(current_env.get("TERM_PROGRAM", "")).lower() == "vscode":
        return True
    for key in ("VSCODE_PID", "VSCODE_IPC_HOOK", "VSCODE_CWD"):
        if current_env.get(key):
            return True
    return False


def get_dev_server_launch_mode(env: Mapping[str, str] | None = None) -> str:
    return "visible_console" if is_running_in_vscode_terminal(env) else "background"


def format_process_output(stdout: str | None, stderr: str | None) -> str:
    parts = []
    for chunk in (stdout, stderr):
        text = str(chunk or "").strip()
        if text:
            parts.append(text)
    if not parts:
        return ""
    lines = []
    for part in parts:
        lines.extend(line.strip() for line in part.splitlines() if line.strip())
    if not lines:
        return ""
    return "\n".join(lines[-8:])


def notify_server_failed(title: str, message: str) -> None:
    global _dev_server_result_callback
    if _dev_server_result_callback:
        try:
            _dev_server_result_callback(title, message)
        except Exception as exc:
            logger.error("Error calling server result callback: %s", exc)


def set_dev_server_result_callback(callback) -> None:
    global _dev_server_result_callback
    _dev_server_result_callback = callback


def _is_dev_server_running() -> bool:
    verify_target: str | bool = True
    cert_path = get_dev_server_cert_path()
    if cert_path.exists():
        verify_target = str(cert_path)

    try:
        response = requests.get(
            "https://127.0.0.1:8000/api/v1/health/",
            headers={"User-Agent": "ScrephDevServerLauncher/1.0"},
            timeout=2,
            verify=verify_target,
        )
        return response.status_code == 200
    except requests.RequestException:
        return False


def _build_server_env(
    project_root: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> dict[str, str]:
    server_env = dict(os.environ if env is None else env)
    server_env["DJANGO_LOCAL_DEV"] = "1"
    server_env["DJANGO_SETTINGS_MODULE"] = "backend.settings"
    server_env["DEBUG"] = "True"
    server_env.pop("PYTHONHOME", None)

    website_venv_root = get_website_venv_root(project_root)
    website_python = get_website_venv_python(project_root)
    if website_venv_root is not None:
        server_env["VIRTUAL_ENV"] = str(website_venv_root)
        path_value = server_env.get("PATH", "")
        path_parts = path_value.split(os.pathsep) if path_value else []
        preferred_parts = [
            str((website_venv_root / "Scripts").resolve()),
            str(website_venv_root),
        ]
        next_path = []
        for candidate in preferred_parts + path_parts:
            if not candidate:
                continue
            if candidate in next_path:
                continue
            next_path.append(candidate)
        server_env["PATH"] = os.pathsep.join(next_path)
    if website_python is not None:
        server_env["SCREPH_WEBSITE_VENV_PYTHON"] = str(website_python)
    return server_env


def _build_process_command(server_script: Path, launch_mode: str) -> list[str]:
    command = [
        "powershell.exe",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(server_script),
    ]
    if launch_mode == "visible_console":
        command.insert(1, "-NoExit")
    return command


def _build_popen_kwargs(server_script: Path, server_env: Mapping[str, str], launch_mode: str) -> dict:
    kwargs = {
        "cwd": str(server_script.parent),
        "env": dict(server_env),
        "creationflags": 0,
    }
    if launch_mode == "background":
        kwargs["stdout"] = subprocess.PIPE
        kwargs["stderr"] = subprocess.PIPE
        kwargs["text"] = True
        if hasattr(subprocess, "CREATE_NO_WINDOW"):
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    elif hasattr(subprocess, "CREATE_NEW_CONSOLE"):
        kwargs["creationflags"] = subprocess.CREATE_NEW_CONSOLE
    return kwargs


def _read_pid_hint(pid_file: Path) -> str:
    try:
        pid_value = pid_file.read_text(encoding="utf-8").strip()
    except Exception:
        return str(pid_file)
    if pid_value:
        return f"{pid_file} (PID {pid_value})"
    return str(pid_file)


def start_dev_server_if_needed() -> bool:
    import time

    try:
        logger.info("Checking if development server is running...")
        if _is_dev_server_running():
            logger.info("Development server already running")
            return True

        project_root = _project_root()
        server_script = get_dev_server_start_script(project_root)
        restart_script = get_dev_server_restart_script(project_root)
        pid_file = get_dev_server_pid_file(project_root)

        if not server_script.exists():
            logger.error("Server script not found: %s", server_script)
            notify_server_failed("Скрипт сервера не найден", str(server_script))
            return False

        launch_mode = get_dev_server_launch_mode()
        server_env = _build_server_env(project_root=project_root)
        logger.info("Starting HTTPS server with script: %s", server_script)
        logger.info("Development server launch mode: %s", launch_mode)
        if website_python := server_env.get("SCREPH_WEBSITE_VENV_PYTHON", "").strip():
            logger.info("Development server Python: %s", website_python)
        if launch_mode == "visible_console":
            logger.info(
                "VSCode terminal detected. Opening the local server in a visible PowerShell console."
            )

        process = subprocess.Popen(
            _build_process_command(server_script, launch_mode),
            **_build_popen_kwargs(server_script, server_env, launch_mode),
        )

        for _ in range(15):
            time.sleep(1)
            if _is_dev_server_running():
                logger.info("Development server started successfully")
                logger.info(
                    "Restart command: powershell -ExecutionPolicy Bypass -File \"%s\"",
                    restart_script,
                )
                if pid_file.exists():
                    logger.info("PID file: %s", _read_pid_hint(pid_file))
                return True

            if process.poll() is None or process.returncode in (None, 0):
                continue

            if launch_mode == "background":
                stdout, stderr = process.communicate(timeout=5)
                details = format_process_output(stdout, stderr)
                logger.error(
                    "Development server launcher exited with code %s%s",
                    process.returncode,
                    f": {details}" if details else "",
                )
                notify_server_failed(
                    "Ошибка запуска сервера",
                    (
                        f"Локальный launcher завершился с кодом {process.returncode}."
                        + (f"\n{details}" if details else "")
                    ),
                )
            else:
                logger.error(
                    "Development server console exited with code %s",
                    process.returncode,
                )
                notify_server_failed(
                    "Ошибка запуска сервера",
                    (
                        f"Окно запуска сервера закрылось с кодом {process.returncode}."
                        f"\nПерезапуск: powershell -ExecutionPolicy Bypass -File \"{restart_script}\""
                    ),
                )
            return False

        logger.error("Failed to start development server within timeout")
        notify_server_failed(
            "Ошибка запуска сервера",
            (
                "Сервер не запустился в течение 15 секунд."
                f"\nПерезапуск: powershell -ExecutionPolicy Bypass -File \"{restart_script}\""
                + (f"\nPID file: {_read_pid_hint(pid_file)}" if pid_file.exists() else "")
            ),
        )
        return False
    except Exception as exc:
        logger.exception("Unexpected error while starting development server")
        notify_server_failed("Ошибка запуска сервера", str(exc))
        return False


def _run_dev_server_start_safely() -> None:
    try:
        start_dev_server_if_needed()
    except Exception as exc:
        logger.exception("Unexpected exception in development server launcher thread")
        notify_server_failed("Ошибка запуска сервера", str(exc))


def start_dev_server_async() -> threading.Thread:
    thread = threading.Thread(
        target=_run_dev_server_start_safely,
        daemon=True,
        name="start_dev_server_if_needed",
    )
    thread.start()
    return thread
