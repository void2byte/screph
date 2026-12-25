"""Coordinate finite ML invocations within one retained QtJob operation.

The process worker owns native processes, pipes and readers. This adapter only
keeps sequential invocations and their temporary leases on the original worker.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
import tempfile
import threading
from uuid import uuid4

from project_core import canonical_json_bytes
from runtime.qt_jobs import JobCancelled

from .training_process_worker import TrainingProcessRequest, TrainingProcessWorker
from .worker_environment import worker_process_environment


class MlProcessJobError(RuntimeError):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


class _TemporaryLease:
    def __init__(self, prefix: str):
        self.prefix = prefix
        self.directory = None
        self.path = None
        self.closed = False

    def open(self) -> Path:
        self.directory = tempfile.TemporaryDirectory(prefix=self.prefix)
        self.path = Path(self.directory.name)
        return self.path

    def close(self) -> bool:
        if not self.closed:
            if self.directory is not None:
                self.directory.cleanup()
            self.closed = True
        return True


class MlProcessOperation:
    """Inert resource port with at most one current process worker.

    Stop/retry and cached proof reads never wait for the execution thread. A
    stopped operation cannot launch the next child in a multi-chunk workflow.
    """
    def __init__(self, *, worker_factory=TrainingProcessWorker):
        self._worker_factory = worker_factory
        self._stop = threading.Event()
        self._child = None
        self._generation = None
        self._worker_id = None
        self._finished = False

    @property
    def cleanup_complete(self) -> bool:
        child = self._child
        return self._finished and (child is None or child.cleanup_complete is True)

    @property
    def cleanup_error_code(self):
        child = self._child
        return None if child is None else child.cleanup_error_code

    def request_stop(self) -> None:
        self._stop.set()
        child = self._child
        if child is not None:
            child.request_stop()

    def retry_cleanup(self) -> None:
        child = self._child
        if child is not None:
            child.retry_cleanup()

    def execute(self, request, token, work: Callable[[], object]):
        if self._generation is not None:
            raise RuntimeError("An ML operation cannot be restarted")
        self._generation = request.generation
        self._worker_id = threading.get_ident()
        try:
            self._checkpoint(token)
            return work()
        finally:
            child = self._child
            self._finished = child is None or child.cleanup_complete is True

    def _checkpoint(self, token) -> None:
        token.checkpoint()
        if self._stop.is_set():
            raise JobCancelled(token.reason or "ML process job was cancelled.")

    def run_json(
        self,
        command: Sequence[str],
        stage: str,
        module: str,
        token,
        *,
        build_spec: Callable[[Path], Mapping[str, object]],
        temp_prefix: str,
        timeout_seconds: float,
        activate: bool = False,
        max_result_bytes: int = 1024 * 1024,
        post_cleanup: Callable[[dict, Path], object] | None = None,
    ):
        if self._worker_id != threading.get_ident() or self._finished:
            raise RuntimeError("ML invocation requires its original operation worker")
        self._checkpoint(token)
        previous = self._child
        if previous is not None and previous.cleanup_complete is not True:
            raise RuntimeError("The preceding ML invocation is still owned")
        application_root, environment = worker_process_environment()
        activation_token = uuid4().hex if activate else ""
        request = TrainingProcessRequest(
            self._generation, stage, tuple(command), str(application_root),
            tuple(sorted(environment.items())), activation_token=activation_token,
            timeout_seconds=timeout_seconds, output_mode="json_result",
            max_result_bytes=max_result_bytes,
        )
        lease = _TemporaryLease(temp_prefix)

        def prepare(original):
            root = lease.open()
            spec_path = root / "spec.json"
            spec_path.write_bytes(canonical_json_bytes(build_spec(root)))
            arguments = (*original.command, "-m", module, "--spec", str(spec_path))
            if activation_token:
                arguments += ("--activation-token", activation_token)
            return replace(original, command=arguments)

        def publish(payload):
            try:
                self._checkpoint(token)
                return payload if post_cleanup is None else post_cleanup(payload, lease.path)
            except JobCancelled:
                # Expected cancellation during a publisher is distinct from a
                # primary validation/publication error, which must escape.
                self.request_stop()
                return None

        child = self._worker_factory(
            request, prepare=prepare, post_cleanup=publish, lease_cleanup=lease.close,
        )
        self._child = child  # Before run/open can block or fail.
        if self._stop.is_set() or token.is_cancelled:
            child.request_stop()
        child.run()
        result = child.result
        if child.cleanup_complete is not True or result is None:
            raise MlProcessJobError("training_cleanup_incomplete", "ML process cleanup is unconfirmed")
        if result.error_code is not None:
            message = (result.stderr_text[-4000:].strip() if result.error_code == "training_worker_failed" else "")
            message = message or result.message or result.error_code
            raise MlProcessJobError(result.error_code, message[:4000])
        if result.cancelled is True:
            raise JobCancelled(token.reason or "ML process job was cancelled.")
        if type(result.exit_code) is not int or result.exit_code != 0:
            raise MlProcessJobError("training_target_status_failed", "ML process success is unconfirmed")
        self._checkpoint(token)
        return result.value


__all__ = ["MlProcessJobError", "MlProcessOperation"]
