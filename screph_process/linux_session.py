"""Linux session cleanup while the owned leader remains an unreaped child.

An interactive shell creates process groups for jobs. Killing only the
worker's group misses them. This opt-in owner keeps the leader's PID reserved
until every live member of its session is gone; each signal targets a pidfd.
This is lifetime management, not a sandbox against an explicit setsid escape.
"""
from __future__ import annotations

import os
import signal
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path


class LinuxSessionError(RuntimeError):
    """The host cannot prove ownership or complete session cleanup."""


@dataclass(frozen=True)
class _ProcessIdentity:
    pid: int
    session_id: int
    start_ticks: int
    state: str

    @property
    def live(self) -> bool:
        return self.state not in {"Z", "X", "x"}


def _read_identity(pid: int) -> _ProcessIdentity:
    raw = (Path("/proc") / str(pid) / "stat").read_text(encoding="utf-8", errors="replace")
    # comm can contain whitespace and closing parentheses. Only the final
    # closing parenthesis precedes the fixed, numeric stat fields.
    closing = raw.rfind(")")
    fields = raw[closing + 1:].split()
    try:
        actual_pid = int(raw[:raw.index("(")].strip())
        identity = _ProcessIdentity(actual_pid, int(fields[3]), int(fields[19]), fields[0])
    except (ValueError, IndexError) as exc:
        raise LinuxSessionError(f"invalid /proc/{pid}/stat") from exc
    if closing < 0 or actual_pid != pid or identity.start_ticks <= 0:
        raise LinuxSessionError(f"invalid /proc/{pid}/stat identity")
    return identity


def require_linux_session_support() -> None:
    """Fail before spawning when the kernel cannot support this guarantee."""
    if sys.platform != "linux":
        raise LinuxSessionError("owned session containment requires Linux")
    required = ("pidfd_open", "waitid", "P_PID", "WEXITED", "WNOHANG", "WNOWAIT")
    if any(not hasattr(os, name) for name in required) or not hasattr(signal, "pidfd_send_signal"):
        raise LinuxSessionError("Linux terminals require pidfd and waitid(WNOWAIT) support")
    if signal.getsignal(signal.SIGCHLD) == signal.SIG_IGN:
        raise LinuxSessionError("Linux session containment requires retained child exit status; SIGCHLD is ignored")
    descriptor = None
    try:
        _read_identity(os.getpid())
        descriptor = os.pidfd_open(os.getpid(), 0)
        signal.pidfd_send_signal(descriptor, 0)
        try:
            os.waitid(os.P_PID, os.getpid(), os.WEXITED | os.WNOHANG | os.WNOWAIT)
        except ChildProcessError:
            # The current process is not our child. ECHILD still proves that
            # the kernel accepted WNOWAIT; EINVAL/EPERM must fail readiness.
            pass
    except OSError as exc:
        raise LinuxSessionError(f"Linux pidfd or /proc session support is unavailable: {exc}") from exc
    finally:
        if descriptor is not None:
            os.close(descriptor)


class LinuxOwnedSession:
    """Own one start_new_session leader; no caller may poll/reap it early."""

    def __init__(self, pid: int):
        self.pid = int(pid)
        self._leader = _read_identity(self.pid)
        if self._leader.session_id != self.pid:
            raise LinuxSessionError("controlled Linux child is not its session leader")
        self._descriptor = os.pidfd_open(self.pid, 0)
        self._lock = threading.RLock()
        self._exit_seen = False
        self._observation_error = ""
        try:
            self._assert_leader()
        except Exception:
            self.close()
            raise

    def _assert_leader(self) -> None:
        try:
            current = _read_identity(self.pid)
        except FileNotFoundError as exc:
            raise LinuxSessionError("owned Linux leader was reaped before session cleanup") from exc
        if (current.session_id, current.start_ticks) != (self.pid, self._leader.start_ticks):
            raise LinuxSessionError("owned Linux session leader identity changed")

    def has_exited(self) -> bool:
        with self._lock:
            if not self._exit_seen:
                # WNOWAIT preserves the zombie and therefore reserves the PID
                # until the host has finished cleanup. Popen.poll() reaps it.
                try:
                    status = os.waitid(os.P_PID, self.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
                    self._exit_seen = status is not None
                except ChildProcessError:
                    # A foreign reaper or SIGCHLD policy violation has already
                    # released the child. Do not claim ownership or let the
                    # monitor die without delivering a failure receipt.
                    self._observation_error = "owned Linux leader was reaped outside containment"
                    self._exit_seen = True
            return self._exit_seen

    def signal_leader(self, signum: int) -> None:
        with self._lock:
            self._assert_leader()
            try:
                signal.pidfd_send_signal(self._descriptor, signum)
            except ProcessLookupError:
                pass

    def _members(self) -> list[_ProcessIdentity]:
        self._assert_leader()
        members = []
        for entry in Path("/proc").iterdir():
            if not entry.name.isdecimal():
                continue
            try:
                identity = _read_identity(int(entry.name))
            except (FileNotFoundError, ProcessLookupError):
                continue
            except PermissionError:
                # With procfs hidepid=1, foreign PIDs remain visible but their
                # stat is unreadable. getsid only excludes a proven foreign
                # session; it never supplies identity or signal authority.
                try:
                    session_id = os.getsid(int(entry.name))
                except ProcessLookupError:
                    continue
                if session_id != self.pid:
                    continue
                raise  # An unreadable owned member cannot be declared clean.
            if identity.session_id == self.pid and identity.live:
                members.append(identity)
        self._assert_leader()
        return members

    def _kill_member(self, expected: _ProcessIdentity) -> None:
        descriptor = None
        try:
            descriptor = os.pidfd_open(expected.pid, 0)
            current = _read_identity(expected.pid)
            if (current.session_id, current.start_ticks) != (expected.session_id, expected.start_ticks):
                # The original child has gone. A recycled PID grants no
                # authority; a new owned member is found in the next snapshot.
                return
            signal.pidfd_send_signal(descriptor, signal.SIGKILL)
        except (FileNotFoundError, ProcessLookupError):
            pass
        finally:
            if descriptor is not None:
                os.close(descriptor)

    def cleanup(self, *, timeout: float = 2.0) -> tuple[str, str]:
        try:
            if not self.has_exited():
                raise LinuxSessionError("session cleanup requires an exited, unreaped leader")
            if self._observation_error:
                raise LinuxSessionError(self._observation_error)
            deadline = time.monotonic() + timeout
            while True:
                members = self._members()
                if not members:
                    return "session_empty", ""
                for member in members:
                    self._kill_member(member)
                if time.monotonic() >= deadline:
                    remaining = self._members()
                    if remaining:
                        raise LinuxSessionError(
                            "live Linux session members remain: " + ", ".join(str(item.pid) for item in remaining)
                        )
                    return "session_empty", ""
                time.sleep(.02)
        except Exception as exc:
            return "session_cleanup_failed", f"{type(exc).__name__}: {exc}"[:4096]

    def close(self) -> None:
        descriptor = getattr(self, "_descriptor", None)
        if descriptor is not None:
            self._descriptor = None
            os.close(descriptor)
