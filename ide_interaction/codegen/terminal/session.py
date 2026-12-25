"""Qt-free terminal ownership; hiding a view never ends its shell process."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import threading
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from runtime.process_host import ControlledProcessHost, ProcessLaunchSpec, ProcessProtocolMode, ProcessSubjectRef
from utils.runtime_detection import is_packaged_runtime

from ..program_search import user_environment_names


@dataclass(frozen=True)
class ShellProfile:
    id: str
    title: str
    executable: str
    args: tuple[str, ...] = ()


def shell_profiles() -> tuple[ShellProfile, ...]:
    """Concrete installed profiles; selection never falls back to another shell."""
    profiles = []
    if os.name == "nt":
        for name, title, args in (("pwsh.exe", "PowerShell", ("-NoLogo",)),
                                   ("powershell.exe", "Windows PowerShell", ("-NoLogo",)),
                                   ("cmd.exe", "Command Prompt", ("/Q",))):
            path = shutil.which(name)
            if path:
                profiles.append(ShellProfile(name, title, str(Path(path).resolve()), args))
    elif sys.platform == "linux":
        for name, title in (("bash", "Bash"), ("zsh", "Zsh"), ("fish", "Fish"), ("sh", "POSIX sh")):
            path = shutil.which(name)
            if path:
                profiles.append(ShellProfile(name, title, str(Path(path).resolve()), ("-i",)))
    return tuple(profiles)


def readiness_error() -> str:
    if os.name == "nt":
        if importlib.util.find_spec("winpty") is None:
            return "Screph Code terminal runtime is incomplete: pywinpty 3.0.5 is required."
    elif sys.platform == "linux":
        if any(importlib.util.find_spec(name) is None for name in ("fcntl", "termios")) or not hasattr(os, "openpty"):
            return "Screph Code terminal runtime is incomplete: Linux stdlib PTY support is required."
        from screph_process.linux_session import require_linux_session_support

        try:
            require_linux_session_support()
        except RuntimeError as exc:
            return str(exc)
    else:
        return "Interactive terminals require Windows or Linux."
    if not shell_profiles():
        return "No supported terminal shell is installed."
    return ""


@dataclass(frozen=True)
class TerminalEvent:
    session_id: str
    kind: str
    text: str = ""
    state: str = ""
    pid: int | None = None
    exit_code: int | None = None


class TerminalSession:
    """One explicitly launched, asynchronously stopped process tree.

    Events arrive on worker threads. UI consumers must forward them through a
    queued Qt signal and detach that receiver when their view is disposed.
    """

    def __init__(self, cwd: Path, profile: ShellProfile, *,
                 on_event: Callable[[TerminalEvent], None], cols: int = 80, rows: int = 24):
        self.id = uuid.uuid4().hex
        self.cwd = Path(cwd).resolve(strict=True)
        if not self.cwd.is_dir():
            raise ValueError("Terminal working directory must exist")
        self.profile = profile
        self.state = "starting"
        self.receipt = None
        self._on_event = on_event
        self._process = None
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._done = threading.Event()
        self._pending: list[dict] = []
        self._started = False
        self._cols, self._rows = cols, rows
        self._thread = threading.Thread(target=self._run, name=f"terminal-{self.id}", daemon=True)

    def start(self) -> None:
        with self._lock:
            if self._stop.is_set():
                return
            if self._started:
                raise RuntimeError("terminal session already started")
            self._started = True
            self._thread.start()

    def _emit(self, kind: str, **kwargs) -> None:
        self._on_event(TerminalEvent(self.id, kind, **kwargs))

    def _control(self, payload: dict) -> bool:
        with self._lock:
            if self._stop.is_set() or self._done.is_set():
                return False
            if self._process is None:
                if len(self._pending) >= 128:
                    raise BufferError("terminal startup input queue is full")
                self._pending.append(payload)
                return True
            return self._process.send_control(payload)

    def write(self, text: str) -> bool:
        if not isinstance(text, str) or len(text.encode("utf-8")) > 16384:
            raise ValueError("terminal input exceeds 16 KiB")
        return self._control({"kind": "input", "text": text})

    def resize(self, cols: int, rows: int) -> bool:
        if type(cols) is not int or type(rows) is not int or not (2 <= cols <= 1000 and 1 <= rows <= 500):
            return False
        self._cols, self._rows = cols, rows
        return self._control({"kind": "resize", "cols": cols, "rows": rows})

    def acknowledge(self, count: int) -> bool:
        return self._control({"kind": "ack", "count": count})

    def close(self) -> None:
        """Revoke input immediately and request process-tree shutdown, without waiting."""
        self._stop.set()
        with self._lock:
            process = self._process
            self._pending.clear()
            if not self._done.is_set():
                self.state = "closing" if self._started else "exited"
            if not self._started:
                self._done.set()
        if process is not None:
            process.request_stop("terminal closed by owner")

    def wait(self, timeout: float = 10):
        if not self._done.wait(timeout):
            raise TimeoutError("terminal shutdown is still pending")
        return self.receipt

    @property
    def cleanup_complete(self) -> bool:
        """Native process cleanup and the session thread must both have ended."""
        return (self._done.is_set() and not self._thread.is_alive()
                and not (self.receipt and self.receipt.process_tree_cleanup_error))

    def _on_protocol(self, message) -> None:
        if message.message_type != "event":
            return
        payload = message.payload
        if payload.get("kind") == "started":
            if not self._stop.is_set():
                self.state = "running"
                self._emit("state", state="running", pid=int(payload["pid"]))
        elif payload.get("kind") == "output":
            self._emit("output", text=str(payload["text"]))

    def _run(self) -> None:
        try:
            error = readiness_error()
            if error:
                raise RuntimeError(error)
            if self._stop.is_set():
                return
            with tempfile.TemporaryDirectory(prefix="screph-terminal-") as directory:
                config = Path(directory) / "terminal.json"
                config.write_text(json.dumps({"executable": self.profile.executable,
                                             "args": self.profile.args, "cwd": str(self.cwd),
                                             "cols": self._cols, "rows": self._rows}), encoding="utf-8")
                digest = "sha256:" + hashlib.sha256(config.read_bytes()).hexdigest()
                if is_packaged_runtime(module_globals=globals()):
                    argv = ("--codegen-terminal-worker", str(config))
                else:
                    argv = ("-I", "-u", str(Path(__file__).with_name("worker.py")), str(config))
                environment = {"TERM": "xterm-256color", "COLORTERM": "truecolor",
                               "TERM_PROGRAM": "Screph", "PYTHONIOENCODING": "utf-8"}
                # A user terminal inherits the user's environment, like VS Code.
                # It is never exposed as an Assistant tool or logged to history.
                spec = ProcessLaunchSpec(
                    launch_id=f"terminal:{self.id}", executable=str(Path(sys.executable).resolve()),
                    argv=argv, cwd=str(self.cwd),
                    subject=ProcessSubjectRef("terminal-config", digest, str(config), digest, "application/json"),
                    inherited_environment=user_environment_names(),
                    environment=environment, protocol_mode=ProcessProtocolMode.NDJSON_V1,
                    stop_grace_seconds=1.0, stdout_limit_bytes=4096, stderr_limit_bytes=4096,
                    linux_session_containment=sys.platform == "linux",
                )
                process = ControlledProcessHost().start(spec, on_protocol_event=self._on_protocol)
                with self._lock:
                    self._process = process
                    pending, self._pending = self._pending, []
                    if self._stop.is_set():
                        process.request_stop("terminal closed during launch")
                    else:
                        if sys.platform == "linux":
                            process.send_control({"kind": "activate"})
                        for control in pending:
                            process.send_control(control)
                self.receipt = process.wait()
                failed = self.receipt.state.value in {"failed", "protocol_error"}
                self.state = "failed" if failed else "exited"
                self._emit("state", state=self.state,
                           exit_code=self.receipt.protocol_result.get("exit_code"),
                           text=(self.receipt.process_tree_cleanup_error or self.receipt.protocol_error or
                                 self.receipt.protocol_terminal_summary or
                                 self.receipt.stderr_tail) if failed else "")
        except Exception as exc:
            if self._process is not None:
                self._process.stop("terminal session failed")
            self.state = "failed"
            self._emit("state", state="failed", text=str(exc))
        finally:
            if self.state == "closing":
                self.state = "exited"
                self._emit("state", state="exited")
            self._done.set()
