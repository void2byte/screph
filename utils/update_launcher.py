"""Verified, bounded launch of the external Qt IFW maintenance tool."""

from __future__ import annotations

import json
import logging
import os
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable
from uuid import uuid4

import psutil
from screph_process.messages import translate


logger = logging.getLogger(__name__)

STARTUP_OBSERVATION_SECONDS = 0.75
POLL_SECONDS = 0.1


class _CheckpointInterrupted(BaseException):
    def __init__(self, original: BaseException) -> None:
        self.original = original


def _check(checkpoint: Callable[[], None] | None) -> None:
    if checkpoint is not None:
        try:
            checkpoint()
        except BaseException as exc:
            raise _CheckpointInterrupted(exc) from exc


def _launch_log_dir() -> Path:
    local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
    if not local_app_data:
        local_app_data = str(Path.home() / "AppData" / "Local")
    return Path(local_app_data) / "Screph" / "Updates"


class _LaunchLog:
    def __init__(self, tool_path: Path, arguments: list[str]) -> None:
        directory = _launch_log_dir()
        directory.mkdir(parents=True, exist_ok=True)
        self.path = directory / (
            "maintenance-launch-"
            + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
            + f"-{uuid4().hex[:8]}.jsonl"
        )
        self._stream = self.path.open("x", encoding="utf-8")
        self.write("requested", tool=str(tool_path), arguments=arguments)

    def write(self, event: str, **details: object) -> None:
        payload = {
            "time": datetime.now(timezone.utc).isoformat(),
            "event": event,
            **details,
        }
        self._stream.write(json.dumps(payload, ensure_ascii=False) + "\n")
        self._stream.flush()

    def close(self) -> None:
        self._stream.close()


def _clean_external_environment() -> dict[str, str]:
    environment = os.environ.copy()
    for key in tuple(environment):
        upper = key.upper()
        if upper.startswith(("QT_", "QML", "PYTHON")) or upper in {
            "LD_LIBRARY_PATH",
            "LD_PRELOAD",
            "DYLD_LIBRARY_PATH",
            "DYLD_INSERT_LIBRARIES",
        }:
            environment.pop(key, None)
    if os.name == "nt":
        windows_environment = {key.upper(): value for key, value in environment.items()}
        windows = windows_environment.get("SYSTEMROOT") or windows_environment.get("WINDIR") or r"C:\Windows"
        for key in tuple(environment):
            if key.upper() == "PATH":
                environment.pop(key)
        system32 = Path(windows) / "System32"
        # Package operations still use the system shell, even though launching
        # the updater and writing its diagnostic log no longer require it.
        environment["PATH"] = os.pathsep.join(
            (str(system32), windows, str(system32 / "Wbem"),
             str(system32 / "WindowsPowerShell" / "v1.0"))
        )
    return environment


def _stop_pending_launch(process: subprocess.Popen) -> None:
    """Stop the owned process and any children it started during observation."""
    descendants = []
    try:
        if process.poll() is None:
            try:
                descendants = psutil.Process(process.pid).children(recursive=True)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                logger.warning("Could not inspect updater process children", exc_info=True)
            process.kill()
        for descendant in reversed(descendants):
            try:
                descendant.kill()
            except psutil.NoSuchProcess:
                pass
        if descendants:
            _, alive = psutil.wait_procs(descendants, timeout=5)
            if alive:
                logger.warning("Updater children did not exit: %s", [item.pid for item in alive])
        process.wait(timeout=5)
    except (OSError, psutil.Error, subprocess.TimeoutExpired):
        logger.warning("Could not terminate cancelled updater process %s", process.pid, exc_info=True)


def launch_maintenance_tool(
    tool_path: Path,
    arguments: list[str],
    *,
    observation_seconds: float = STARTUP_OBSERVATION_SECONDS,
    checkpoint: Callable[[], None] | None = None,
) -> tuple[bool, str]:
    """Report success only when the GUI process survives its startup window.

    Start the executable directly, without a shell or an intermediate helper.
    Cancellation during startup terminates the process tree owned by this call.
    """
    tool_path = tool_path.resolve()
    observation_seconds = min(max(float(observation_seconds), 0.1), 1.0)
    if not tool_path.is_file():
        return False, translate(
            "ApplicationMessages",
            "Maintenance Tool не найден: {tool_path}",
        ).format(tool_path=tool_path)

    try:
        launch_log = _LaunchLog(tool_path, arguments)
    except OSError as exc:
        return False, translate(
            "ApplicationMessages",
            "Не удалось создать журнал запуска обновления: {exc}",
        ).format(exc=exc)

    environment = _clean_external_environment()
    child = None
    try:
        _check(checkpoint)
        launch_options = {}
        if os.name == "nt":
            startup_info = subprocess.STARTUPINFO()
            startup_info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            startup_info.wShowWindow = 1  # SW_SHOWNORMAL: the Qt updater must be visible.
            launch_options = {
                "startupinfo": startup_info,
                "creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP,
            }
        child = subprocess.Popen(
            [str(tool_path), *arguments],
            cwd=str(tool_path.parent),
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            **launch_options,
        )
        launch_log.write("process_started", pid=child.pid)
        deadline = time.monotonic() + observation_seconds
        while True:
            _check(checkpoint)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return_code = child.poll()
                break
            try:
                return_code = child.wait(timeout=min(POLL_SECONDS, remaining))
                break
            except subprocess.TimeoutExpired:
                continue
        if return_code is not None:
            reason = f"Maintenance Tool exited during startup (code {return_code})"
            launch_log.write("failed", reason=reason)
            return False, translate(
                "ApplicationMessages",
                "{reason}. Журнал: {path}",
            ).format(reason=reason, path=launch_log.path)
        launch_log.write("verified", pid=child.pid)
        return True, translate(
            "ApplicationMessages",
            "Запущен менеджер обновлений: {tool_path}",
        ).format(tool_path=tool_path)
    except _CheckpointInterrupted as exc:
        if child is not None:
            _stop_pending_launch(child)
        launch_log.write("cancelled", reason=str(exc.original))
        raise exc.original
    except Exception as exc:
        if child is not None:
            _stop_pending_launch(child)
        logger.error("Failed to launch maintenance tool", exc_info=True)
        launch_log.write("failed", reason=str(exc))
        return False, translate(
            "ApplicationMessages",
            "Не удалось запустить Maintenance Tool: {exc}. Журнал: {path}",
        ).format(exc=exc, path=launch_log.path)
    finally:
        launch_log.close()
