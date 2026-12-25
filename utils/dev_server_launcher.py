#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Development server launcher helpers for Screph."""

from __future__ import annotations

import logging
import locale
import os
import subprocess
import threading
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import requests

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class DevServerNotice:
    title: str
    message: str


class DevServerSupervisor:
    """Own dev-server startup and replay failures to late UI listeners."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._listeners: list[Callable[[str, str], None]] = []
        self._pending: list[DevServerNotice] = []
        self._thread: threading.Thread | None = None

    def subscribe(self, listener: Callable[[str, str], None]) -> None:
        if not callable(listener):
            raise TypeError("DevServerSupervisor listener must be callable.")
        with self._lock:
            self._listeners.append(listener)
            pending = tuple(self._pending)
            self._pending.clear()
        for notice in pending:
            self._deliver(listener, notice)

    def publish_failure(self, title: str, message: str) -> None:
        notice = DevServerNotice(str(title), str(message))
        with self._lock:
            listeners = tuple(self._listeners)
            if not listeners:
                self._pending.append(notice)
                return
        for listener in listeners:
            self._deliver(listener, notice)

    def start(self) -> threading.Thread:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                raise RuntimeError("Development server startup is already running.")
            thread = threading.Thread(
                target=self._run_start_safely,
                daemon=True,
                name="start_dev_server_if_needed",
            )
            self._thread = thread
            try:
                thread.start()
            except BaseException:
                self._thread = None
                raise
        return thread

    def _run_start_safely(self) -> None:
        try:
            start_dev_server_if_needed(notify_failure=self.publish_failure)
        except Exception as exc:
            logger.info(
                "Optional development server launcher stopped: %s",
                exc,
                exc_info=True,
            )

    @staticmethod
    def _deliver(listener: Callable[[str, str], None], notice: DevServerNotice) -> None:
        try:
            listener(notice.title, notice.message)
        except Exception as exc:
            logger.info(
                "Optional dev-server notice listener stopped: %s",
                exc,
                exc_info=True,
            )


_default_dev_server_supervisor = DevServerSupervisor()


def get_default_dev_server_supervisor() -> DevServerSupervisor:
    return _default_dev_server_supervisor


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
    return get_website_root(project_root) / ".tmp" / "local_dev_server" / "server.pid"


def get_dev_server_cert_path(project_root: Path | None = None) -> Path:
    return get_website_root(project_root) / "certs" / "localhost.cert.pem"


def get_website_venv_root(project_root: Path | None = None) -> Path | None:
    website_root = get_website_root(project_root)
    for candidate in (website_root / ".venv",):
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
    current_env = os.environ if env is None else env
    visible_console = (
        str(current_env.get("SCREPH_DEV_SERVER_VISIBLE_CONSOLE", "")).strip().lower()
    )
    if visible_console in {"1", "true", "yes", "on"}:
        return "visible_console"
    return "background"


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
    _default_dev_server_supervisor.publish_failure(title, message)


def _is_dev_server_running() -> bool:
    verify_target: str | bool = True
    cert_path = get_dev_server_cert_path()
    if cert_path.exists():
        verify_target = str(cert_path)

    try:
        with requests.get(
            "https://127.0.0.1:8000/api/v1/health/",
            headers={"User-Agent": "ScrephDevServerLauncher/1.0"},
            timeout=2,
            verify=verify_target,
            stream=True,
            allow_redirects=False,
        ) as response:
            return response.status_code == 200
    except requests.RequestException:
        return False


def _diagnose_dev_server_port_protocol() -> str:
    try:
        with requests.get(
            "http://127.0.0.1:8000/api/v1/health/",
            headers={"User-Agent": "ScrephDevServerLauncher/1.0"},
            timeout=2,
            stream=True,
            allow_redirects=False,
        ) as response:
            status_code = response.status_code
    except requests.RequestException as exc:
        return f"HTTP probe failed: {type(exc).__name__}: {exc}"
    return (
        "Port 8000 responds over plain HTTP "
        f"(status {status_code}) while Screph expects HTTPS."
    )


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


def _build_popen_kwargs(
    server_script: Path, server_env: Mapping[str, str], launch_mode: str
) -> dict:
    kwargs = {
        "cwd": str(server_script.parent),
        "env": dict(server_env),
        "creationflags": 0,
    }
    if launch_mode == "background":
        kwargs["stdout"] = subprocess.PIPE
        kwargs["stderr"] = subprocess.STDOUT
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


class _LauncherOutput:
    """Drain and reap the launcher even after the readiness check returns."""

    def __init__(self, process: subprocess.Popen) -> None:
        if process.stdout is None:
            raise ValueError("Background launcher requires captured stdout.")
        self._process = process
        self._chunks: deque[bytes] = deque(maxlen=16)
        self._lock = threading.Lock()
        self._thread = threading.Thread(
            target=self._drain, name="dev_server_launcher_output", daemon=True,
        )
        try:
            self._thread.start()
        except BaseException:
            process.stdout.close()
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
            raise

    def _drain(self) -> None:
        try:
            with self._process.stdout as stream:
                while chunk := stream.read1(4096):
                    with self._lock:
                        self._chunks.append(chunk)
        except OSError:
            logger.info("Could not read development server launcher output", exc_info=True)
        finally:
            self._process.wait()

    def tail(self) -> str:
        if self._process.poll() is not None:
            self._thread.join(timeout=1)
        with self._lock:
            raw = b"".join(self._chunks)
        return raw.decode(locale.getencoding(), errors="replace")


def start_dev_server_if_needed(
    *, notify_failure: Callable[[str, str], None] | None = None
) -> bool:
    import time

    del notify_failure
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
            logger.info(
                "Optional development server is not installed; launcher script is absent: %s",
                server_script,
            )
            return False

        launch_mode = get_dev_server_launch_mode()
        server_env = _build_server_env(project_root=project_root)
        logger.info("Starting HTTPS server with script: %s", server_script)
        logger.info("Development server launch mode: %s", launch_mode)
        if website_python := server_env.get("SCREPH_WEBSITE_VENV_PYTHON", "").strip():
            logger.info("Development server Python: %s", website_python)
        if launch_mode == "visible_console":
            logger.info("Opening the local server in a visible PowerShell console.")

        process = subprocess.Popen(
            _build_process_command(server_script, launch_mode),
            **_build_popen_kwargs(server_script, server_env, launch_mode),
        )
        output = _LauncherOutput(process) if launch_mode == "background" else None

        for _ in range(15):
            time.sleep(1)
            if _is_dev_server_running():
                logger.info("Development server started successfully")
                logger.info(
                    'Restart command: powershell -ExecutionPolicy Bypass -File "%s"',
                    restart_script,
                )
                if pid_file.exists():
                    logger.info("PID file: %s", _read_pid_hint(pid_file))
                return True

            if process.poll() is None or process.returncode in (None, 0):
                continue

            if launch_mode == "background":
                details = format_process_output(output.tail(), None)
                logger.info(
                    "Development server launcher exited with code %s%s",
                    process.returncode,
                    f": {details}" if details else "",
                )
            else:
                logger.info(
                    "Development server console exited with code %s",
                    process.returncode,
                )
            return False

        port_diagnostic = _diagnose_dev_server_port_protocol()
        logger.info(
            "Failed to start development server within timeout. Port diagnostic: %s%s",
            port_diagnostic,
            f"\n{format_process_output(output.tail(), None)}" if output is not None else "",
        )
        return False
    except Exception as exc:
        logger.info(
            "Optional development server could not be started: %s",
            exc,
            exc_info=True,
        )
        return False


def start_dev_server_async(
    supervisor: DevServerSupervisor | None = None,
) -> threading.Thread:
    return (supervisor or _default_dev_server_supervisor).start()
