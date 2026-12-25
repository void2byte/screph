"""Qt-free training facade over the original platform process-tree owner.

This facade projects the selected executable's status; Linux guardian exit
is never a worker result. Store admission and final reader/stdio evidence are
the supervisor's responsibility, outside the platform owner.
"""
from __future__ import annotations

import math
import sys
import threading
import time

from screph_process.linux_process_identity import LinuxProcessBirth
from screph_process.linux_scope_contracts import LinuxScopeTargetIdentity
from screph_process.windows_process_tree_contracts import WindowsProcessTreeIdentity

from .contracts import ProcessIdentity, WindowsProcessBirth


class TrainingWorkerProcessError(RuntimeError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class TrainingWorkerProcess:
    """Retain one original owner from before start until confirmed release."""

    def __init__(self, supervisor_identity: ProcessIdentity, *, owner_factory=None):
        if type(supervisor_identity) is not ProcessIdentity:
            raise ValueError("An exact supervisor identity is required")
        self.supervisor_identity = supervisor_identity
        self._factory = owner_factory
        self._owner = None
        self._started = False
        self._starting = False
        self._finishing = False
        self._state_lock = threading.Lock()
        self._stop_requested = threading.Event()
        self.containment_identity = None
        self.cleanup_error_code = None
        self._cleanup_complete = False
        self._target_identity = None

    def _new_owner(self):
        platform = self.supervisor_identity.platform
        if (platform == "linux" and sys.platform != "linux"
                or platform == "windows" and sys.platform != "win32"):
            raise TrainingWorkerProcessError("training.platform_unsupported")
        if self._factory is not None:
            return self._factory()
        if platform == "linux":
            from screph_process.linux_scope import LinuxScopeProcessOwner
            return LinuxScopeProcessOwner()
        from screph_process.windows_process_tree import WindowsProcessTreeOwner
        return WindowsProcessTreeOwner()

    def start(self, command, *, cwd, env, stderr, before_activate):
        if not callable(before_activate):
            raise ValueError("Durable containment admission callback is required")
        with self._state_lock:
            if self._started:
                raise TrainingWorkerProcessError("training.worker_already_started")
            if self._stop_requested.is_set():
                raise TrainingWorkerProcessError("training.worker_activation_cancelled")
            self._started = self._starting = True
        try:
            self._start_once(command, cwd=cwd, env=env, stderr=stderr, before_activate=before_activate)
        finally:
            with self._state_lock:
                self._starting = False

    def _start_once(self, command, *, cwd, env, stderr, before_activate):
        # Both platform constructors are inert. Publish before any native work.
        self._owner = self._new_owner()
        if self._stop_requested.is_set():
            self._owner.request_stop()
            raise TrainingWorkerProcessError("training.worker_activation_cancelled")

        def admit(identity):
            self.containment_identity = identity
            if self._stop_requested.is_set():
                self._owner.request_stop()
                raise TrainingWorkerProcessError("training.worker_activation_cancelled")
            result = before_activate(identity)
            # The platform owner validates synchronous None acknowledgement.
            if self._stop_requested.is_set():
                self._owner.request_stop()
            return result

        self._owner.start(
            list(command), cwd=cwd, env=env, stderr=stderr, before_activate=admit,
        )
        if self.stdin is None or self.stdout is None:
            raise TrainingWorkerProcessError("training.worker_stdio_unavailable")
        # Require the owner's acknowledgement before the ML activation token.
        self.worker_identity()
        self._target_identity = self.target_status.identity

    def _stream(self, name):
        if self._owner is None:
            return None
        if self.supervisor_identity.platform == "linux":
            process = self._owner.process
            return getattr(process, name, None) if process is not None else None
        return getattr(self._owner, name)

    @property
    def stdin(self):
        return self._stream("stdin")

    @property
    def stdout(self):
        return self._stream("stdout")

    @property
    def target_status(self):
        return self._owner.target_status if self._owner is not None else None

    def worker_identity(self) -> ProcessIdentity:
        status = self.target_status
        if status is None or status.error_code is not None or status.identity is None:
            raise TrainingWorkerProcessError("training.worker_identity_unconfirmed")
        parent = self.supervisor_identity
        native = status.identity
        if parent.platform == "linux":
            if type(native) is not LinuxScopeTargetIdentity:
                raise TrainingWorkerProcessError("training.worker_identity_unconfirmed")
            birth = LinuxProcessBirth(
                native.pid, native.start_ticks, parent.birth.machine_id,
                parent.birth.boot_id, parent.birth.pid_namespace_inode,
            )
        else:
            if type(native) is not WindowsProcessTreeIdentity:
                raise TrainingWorkerProcessError("training.worker_identity_unconfirmed")
            # The durable native receipt retains raw FILETIME. This seconds
            # value is only the existing domain/UI observation of that root.
            birth = WindowsProcessBirth(
                native.birth.pid,
                (native.birth.creation_time_ticks - 116444736000000000) / 10_000_000,
            )
        return ProcessIdentity(birth, parent.launch_nonce, parent.attempt_id)

    def poll(self) -> int | None:
        if self._owner is None:
            return None
        status = self._owner.poll_target_status()
        if status.error_code is not None:
            raise TrainingWorkerProcessError(status.error_code)
        if (self._target_identity is None or status.identity != self._target_identity
                or (status.exit_receipt is not None
                    and status.exit_receipt.identity != self._target_identity)):
            raise TrainingWorkerProcessError("target_status_protocol_error")
        return status.exit_receipt.returncode if status.exit_receipt is not None else None

    def request_stop(self) -> None:
        self._stop_requested.set()
        owner = self._owner
        if owner is not None:
            owner.request_stop()

    def signal_stop(self) -> None:
        self.request_stop()
        if self._owner is not None:
            self._owner.signal_stop()

    def finish(self, *, timeout: float) -> bool:
        """Stop/release the original tree. The caller must still join readers."""
        if type(timeout) not in {int, float} or not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("A finite positive cleanup timeout is required")
        self.request_stop()
        with self._state_lock:
            if self._cleanup_complete:
                return True
            if self._starting or self._finishing:
                self.cleanup_error_code = "training.worker_cleanup_pending"
                return False
            self._finishing = True
        try:
            return self._finish_once(timeout=timeout)
        finally:
            with self._state_lock:
                self._finishing = False

    def _finish_once(self, *, timeout):
        self.request_stop()
        if self._owner is None:
            self._cleanup_complete = True
            return True
        deadline = time.monotonic() + timeout
        try:
            self._owner.signal_stop()
        except Exception as exc:
            self.cleanup_error_code = getattr(exc, "code", "training.worker_stop_failed")
        try:
            if self.supervisor_identity.platform == "linux":
                complete = self._owner.finish(deadline=deadline)
            else:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self.cleanup_error_code = "training.worker_cleanup_timeout"
                    return False
                complete = self._owner.finish(timeout=remaining)
            if complete is True and self._owner.released is True:
                self._cleanup_complete = True
                self.cleanup_error_code = None
                return True
        except Exception as exc:
            self.cleanup_error_code = getattr(exc, "code", "training.worker_cleanup_failed")
        if self.cleanup_error_code is None:
            self.cleanup_error_code = "training.worker_cleanup_unconfirmed"
        return False

    @property
    def cleanup_complete(self) -> bool:
        return self._cleanup_complete


__all__ = ["TrainingWorkerProcess", "TrainingWorkerProcessError"]
