"""One retained installation operation, with at most one native child owner."""
from __future__ import annotations

from dataclasses import dataclass, replace
import copy
from pathlib import Path
import threading
from typing import TYPE_CHECKING

from .install_process import InstallProcess, InstallProcessError
from .destination_lease import DestinationMutationLease
from .pack_interpreter import SelectedInterpreterProbe

if TYPE_CHECKING:
    from .installer import RuntimeDependencyInstallResult


@dataclass(frozen=True)
class InstallOperationOutcome:
    result: RuntimeDependencyInstallResult | None
    cleanup_complete: bool
    cleanup_error_code: str | None


class RuntimeDependencyInstallOperation:
    def __init__(self, installer, targets, component_states, *, process_factory=None, probe_factory=None,
                 action="install", snapshot=None):
        self.installer = installer
        self.targets = tuple(replace(copy.deepcopy(target), enabled_package_ids=tuple(target.enabled_package_ids))
                             for target in targets)
        self.component_states = copy.deepcopy(dict(component_states))
        self.python_destinations = {}
        self._action = action
        self._snapshot = copy.deepcopy(snapshot)
        self._destination_lease = None
        self._runtime_root_provider = None
        self._admitted = False
        self._start_lock = threading.Lock()
        self._process_factory = process_factory or InstallProcess
        self._probe_factory = probe_factory or SelectedInterpreterProbe
        self._stop = threading.Event()
        self._retry = threading.Event()
        self._child = None
        self._leases = {}
        self._cleanup_complete = False
        self._cleanup_error_code = None
        self._result = None
        self._entered = False
        self._worker_id = None

    @property
    def cleanup_complete(self):
        return self._cleanup_complete

    @property
    def cleanup_error_code(self):
        child = self._child
        return self._cleanup_error_code or (None if child is None else child.cleanup_error_code)

    def request_stop(self):
        self._stop.set()
        child = self._child
        if child is not None:
            child.request_stop()

    def retry_cleanup(self):
        self._retry.set()  # The original worker performs the next attempt.

    def checkpoint(self):
        if self._stop.is_set():
            raise InstallProcessError("install_cancelled")

    def acquire_destination(self, runtime_root, *, current_root=None):
        self.checkpoint()
        self._runtime_root_provider = current_root
        self._destination_lease = DestinationMutationLease(runtime_root)
        self._destination_lease.acquire()
        self.checkpoint()
        self.revalidate_destination()

    def revalidate_destination(self, *, check_stop=True):
        if check_stop:
            self.checkpoint()
        if self._worker_id is not None and self._worker_id != threading.get_ident():
            raise InstallProcessError("install_operation_wrong_thread")
        if self._admitted and self.installer._operation is not self:
            raise InstallProcessError("install_operation_owner_changed")
        if self._destination_lease is not None:
            if (self._runtime_root_provider is not None
                    and Path(self._runtime_root_provider()).resolve(strict=False) != self._destination_lease.root):
                raise InstallProcessError("install_destination_changed")
            self._destination_lease.revalidate()

    def _publish_child(self, child):
        self.checkpoint()
        if self._child is not None:
            raise InstallProcessError("install_cleanup_pending")
        self._child = child
        # Close the None -> owner race with a GUI stop intent.
        if self._stop.is_set():
            child.request_stop()

    def observe(self, command, *, cwd):
        self.revalidate_destination()
        child = self._probe_factory(tuple(command), cwd=cwd)
        self._publish_child(child)
        try:
            observation = child.run()
        finally:
            if child.cleanup_complete is True:
                self._child = None
        self.checkpoint()
        return observation

    def command(self, command, *, cwd, env=None, timeout=900.0, max_stdout_bytes=8 * 1024 * 1024,
                before_dispatch=None):
        self.checkpoint()
        if before_dispatch is not None:
            before_dispatch()
        self.revalidate_destination()
        child = self._process_factory(tuple(command), cwd=cwd, env=env, timeout=timeout,
                                      max_stdout_bytes=max_stdout_bytes)
        self._publish_child(child)
        result = child.run()
        if child.cleanup_complete is not True:
            error = InstallProcessError("install_cleanup_pending")
            error.primary_error_code = result.error_code
            raise error
        self._child = None
        if result.error_code is not None:
            raise InstallProcessError(result.error_code)
        if result.cancelled:
            raise InstallProcessError("install_cancelled")
        if result.returncode != 0:
            raise InstallProcessError("install_command_failed")
        self.checkpoint()
        return result

    def retain_path(self, path: Path, *, cleanup=None):
        if cleanup is None:
            def cleanup(candidate):
                if candidate.exists():
                    self.installer._remove_path(candidate)
        self._leases[path] = cleanup

    def release_path(self, path: Path):
        child = self._child
        if child is not None and child.cleanup_complete is not True:
            return False
        cleanup = self._leases.get(path)
        if cleanup is not None:
            cleanup(path)
            self._leases.pop(path, None)
        return True

    def finish_cleanup(self):
        """One bounded same-owner retry. CLI calls this before its lifetime ends."""
        if self._worker_id is not None and self._worker_id != threading.get_ident():
            raise InstallProcessError("install_cleanup_wrong_thread")
        self._cleanup_error_code = None
        child = self._child
        if child is not None:
            try:
                complete = child.finish_cleanup()
            except Exception:
                self._cleanup_error_code = "install_child_cleanup_incomplete"
                return False
            if complete is not True:
                self._cleanup_error_code = child.cleanup_error_code or "install_cleanup_pending"
                return False
            self._child = None
        for path in tuple(self._leases):
            try:
                self.release_path(path)
            except Exception:
                self._cleanup_error_code = "install_lease_cleanup_incomplete"
                return False
        if self._admitted and self.installer._operation is not self:
            self._cleanup_error_code = "install_operation_owner_changed"
            return False
        if self._destination_lease is not None:
            try:
                released = self._destination_lease.release()
            except Exception:
                released = False
            if released is not True:
                self._cleanup_error_code = "install_destination_lease_cleanup_incomplete"
                return False
            self._destination_lease = None
        if self._admitted:
            # The original owner keeps the pointer and admission mutex through
            # cleanup. A busy second invocation cannot overwrite or clear it.
            self.installer._operation = None
            self._admitted = False
            self.installer._operation_admission.release()
        self._cleanup_complete = True
        return True

    def run(self, *, wait_for_cleanup=False):
        with self._start_lock:
            if self._entered:
                raise InstallProcessError("install_operation_already_started")
            self._entered = True
        self._worker_id = threading.get_ident()
        try:
            self.checkpoint()
            if not self.installer._operation_admission.acquire(blocking=False):
                raise InstallProcessError("install_destination_busy")
            self._admitted = True
            self.installer._operation = self
            if self._action == "remove":
                self._result = self.installer._remove_targets_owned(self.targets, snapshot=self._snapshot)
            else:
                self._result = self.installer._install_targets_owned(
                    self.targets, component_states=self.component_states)
        except Exception as error:
            self._result = self.installer._operation_failure(self.targets, error)
        # A failed child attempt is already bounded. Do not blindly retry it;
        # GUI waits for pure explicit retry intent, CLI returns pending evidence.
        if self._child is None:
            self.finish_cleanup()
        if wait_for_cleanup:
            while self.cleanup_complete is not True:
                self._retry.wait()
                self._retry.clear()
                self.finish_cleanup()
        return self.outcome()

    def outcome(self):
        return InstallOperationOutcome(self._result if self.cleanup_complete is True else None,
                                       self.cleanup_complete, self.cleanup_error_code)


__all__ = ["RuntimeDependencyInstallOperation", "InstallOperationOutcome"]
