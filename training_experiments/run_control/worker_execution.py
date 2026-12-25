"""One live training execution, including its reader and cleanup evidence."""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
from queue import Empty, Full, Queue
import sqlite3
import sys
from threading import Event, Thread
import time

from .execution_contracts import (
    ExecutionActivation, ExecutionCleanupEvidence, TARGET_STATUS_ERROR_CODES,
)
from .worker_process import TrainingWorkerProcess, TrainingWorkerProcessError
from .worker_cleanup import TrainingWorkerCleanup, WorkerReaderCompletion
from .store import RunControlConflictError, RunControlStoreError


MAX_WORKER_EVENT_BYTES = 1024 * 1024
MAX_PENDING_WORKER_EVENTS = 16
HEARTBEAT_INTERVAL_SECONDS = 10.0
COMMAND_POLL_SECONDS = 0.25
CLEANUP_TIMEOUT_SECONDS = 3.0
CLEANUP_RETRY_SECONDS = 0.1
_LIVE_METRIC_NAMES = {
    "accuracy", "macro_f1", "map50", "map50_95", "mask_map50", "mask_map50_95",
    "mask_precision", "mask_recall", "precision", "recall", "train_loss", "validation_loss",
}


class TrainingWorkerExecutionError(RuntimeError):
    def __init__(self, message: str, *, failure_code: str):
        super().__init__(message)
        self.failure_code = failure_code


@dataclass(frozen=True, slots=True)
class WorkerExecutionResult:
    completed_event: dict | None
    cancel_command_id: str | None


def _failure(error: Exception) -> TrainingWorkerExecutionError:
    if isinstance(error, TrainingWorkerExecutionError):
        return error
    protocol = isinstance(error, TrainingWorkerProcessError) and error.code in TARGET_STATUS_ERROR_CODES
    return TrainingWorkerExecutionError(
        str(error) or type(error).__name__,
        failure_code="training.protocol_incompatible" if protocol else "training.worker_failed",
    )


def execute_training_worker(spec, store, *, worker_module: str) -> WorkerExecutionResult:
    """Admit before native activation; persist cleanup before returning a result."""
    snapshot = store.snapshot()
    worker = TrainingWorkerProcess(snapshot.process_identity)
    environment = os.environ.copy()
    environment["PYTHONUNBUFFERED"] = "1"
    output: Queue[bytes | Exception | None] = Queue(maxsize=MAX_PENDING_WORKER_EVENTS)
    stopped = Event()
    reader_completion = WorkerReaderCompletion()
    cleanup = TrainingWorkerCleanup(worker, output, stopped, reader_completion)
    reader = None
    stdin = stdout = stderr_stream = event_projection = None
    completed_event = None
    cancel_command_id = None
    primary = None
    target_error = None

    def admit(identity):
        store.record_execution_containment(
            identity, expected_snapshot=store.snapshot(), lease_nonce=spec.lease_nonce,
        )

    try:
        work_dir = Path(spec.publication.work_dir).resolve(strict=True)
        stderr_stream = (work_dir / "worker-stderr.log").open("ab")
        event_projection = (work_dir / "worker-events.jsonl").open("ab")
        worker.start(
            [sys.executable, "-m", worker_module, "--spec",
             str(Path(spec.worker_spec_path).resolve(strict=True)),
             "--activation-token", spec.launch_nonce],
            cwd=str(work_dir), env=environment, stderr=stderr_stream, before_activate=admit,
        )
        stdin, stdout = worker.stdin, worker.stdout
        admitted = store.snapshot().execution
        store.record_execution_activation(
            ExecutionActivation(admitted.containment_digest, worker.target_status.identity,
                                worker.worker_identity()),
            lease_nonce=spec.lease_nonce,
        )
        stdin.write((spec.launch_nonce + "\n").encode("utf-8"))
        stdin.flush()
        cleanup.stdin = stdin
        cleanup.close_activation_pipe()
        reader = Thread(target=read_worker_stdout, args=(stdout, output, stopped, reader_completion),
                        name="screph-training-worker-events", daemon=True)
        reader.start()
        store.mark_training_started(lease_nonce=spec.lease_nonce)
        started_at = time.monotonic()
        next_heartbeat = started_at + HEARTBEAT_INTERVAL_SECONDS
        drain_deadline = None
        stdout_closed = False
        worker_error = ""
        while True:
            now = time.monotonic()
            if now >= next_heartbeat:
                store.heartbeat(lease_nonce=spec.lease_nonce)
                next_heartbeat = now + HEARTBEAT_INTERVAL_SECONDS
            if now - started_at > spec.max_wall_seconds:
                raise TrainingWorkerExecutionError(
                    "Training exceeded the ExperimentSpec wall-time limit",
                    failure_code="training.wall_time_exceeded",
                )
            for command in store.pending_commands():
                if command.command_type == "cancel":
                    store.accept_cancel(command.command_id, lease_nonce=spec.lease_nonce)
                    cancel_command_id = command.command_id
                    break
            if cancel_command_id is not None:
                break
            try:
                line = output.get(timeout=COMMAND_POLL_SECONDS)
            except Empty:
                line = b""
            if isinstance(line, Exception):
                raise TrainingWorkerExecutionError(
                    f"Could not read ML worker events: {line}",
                    failure_code="training.protocol_incompatible",
                ) from line
            if line is None:
                stdout_closed = True
            elif line:
                if len(line) > MAX_WORKER_EVENT_BYTES:
                    raise TrainingWorkerExecutionError(
                        "ML worker emitted an oversized event", failure_code="training.protocol_incompatible",
                    )
                event_projection.write(line.rstrip(b"\r\n") + b"\n")
                event_projection.flush()
                event = decode_worker_event(line)
                event_type = event.get("event")
                if event_type == "epoch":
                    epoch, epochs = event.get("epoch"), event.get("epochs")
                    if type(epoch) is not int or type(epochs) is not int:
                        raise TrainingWorkerExecutionError(
                            "ML worker epoch event is incomplete", failure_code="training.protocol_incompatible",
                        )
                    store.append_metrics(lease_nonce=spec.lease_nonce, step=epoch, metrics={
                        key: float(value) for key, value in event.items()
                        if key in _LIVE_METRIC_NAMES and type(value) in {int, float}
                    })
                    store.append_progress(lease_nonce=spec.lease_nonce, completed_epochs=epoch, total_epochs=epochs)
                elif event_type == "completed":
                    if completed_event is not None:
                        raise TrainingWorkerExecutionError(
                            "ML worker emitted more than one completion event", failure_code="training.protocol_incompatible",
                        )
                    completed_event = event
                elif event_type == "error":
                    worker_error = str(event.get("message") or "Training worker failed")
                    raise TrainingWorkerExecutionError(worker_error, failure_code="training.worker_failed")
                elif event_type != "phase":
                    raise TrainingWorkerExecutionError(
                        f"Unknown ML worker event: {event_type!r}", failure_code="training.protocol_incompatible",
                    )
            exit_code = worker.poll()
            if exit_code is not None and drain_deadline is None:
                # Descendants can retain the output pipe after the original
                # target exits. Stop that original tree, then consume its EOF.
                worker.signal_stop()
                drain_deadline = time.monotonic() + CLEANUP_TIMEOUT_SECONDS
            if exit_code is not None and stdout_closed and output.empty():
                if exit_code != 0:
                    raise TrainingWorkerExecutionError(
                        worker_error or f"ML worker exited with code {exit_code}", failure_code="training.worker_failed",
                    )
                if completed_event is None:
                    raise TrainingWorkerExecutionError(
                        "ML worker exited without a completion event", failure_code="training.protocol_incompatible",
                    )
                break
            if drain_deadline is not None and time.monotonic() >= drain_deadline:
                raise TrainingWorkerExecutionError(
                    "ML worker output did not reach EOF after target exit", failure_code="training.protocol_incompatible",
                )
    except Exception as error:
        primary = _failure(error)
        if isinstance(error, TrainingWorkerProcessError) and error.code in TARGET_STATUS_ERROR_CODES:
            target_error = error.code
    finally:
        cleanup.stdin, cleanup.stdout = stdin, stdout
        cleanup.stderr_stream, cleanup.event_projection = stderr_stream, event_projection
        cleanup.reader = reader
        cleanup.primary_error, cleanup.cancel_command_id = primary, cancel_command_id
        _drain_cleanup(cleanup, spec, store)
        primary, cancel_command_id = cleanup.primary_error, cleanup.cancel_command_id
    status = worker.target_status
    if status is not None and status.error_code is not None:
        target_error = status.error_code if status.error_code in TARGET_STATUS_ERROR_CODES else "target_status_unknown"
    if (target_error is not None and primary is None
            and (target_error != "target_status_unknown" or cancel_command_id is None)):
        primary = TrainingWorkerExecutionError(target_error, failure_code="training.protocol_incompatible")
    _persist_cleanup(cleanup, spec, store, snapshot.process_identity, status, target_error, primary)
    if primary is not None:
        raise primary
    return WorkerExecutionResult(completed_event, cancel_command_id)


def _persist_cleanup(cleanup, spec, store, original_identity, status, target_error, primary):
    """Retain exact released-owner proof until its durable receipt is confirmed."""
    if not cleanup.complete:
        raise RuntimeError("Cannot persist cleanup before original resources are released")
    evidence = None
    reported = False
    while True:
        try:
            observed = store.snapshot()
            if (observed.run_id != spec.publication.run_id or observed.attempt_id != spec.attempt_id
                    or observed.lease_nonce != spec.lease_nonce
                    or observed.process_identity != original_identity):
                raise RunControlConflictError("Cleanup persistence lost the original execution authority")
            execution = observed.execution
            if evidence is None:
                evidence = ExecutionCleanupEvidence(
                    containment_digest=execution.containment_digest,
                    activation_digest=execution.activation_digest,
                    target_exit=(status.exit_receipt if status is not None
                                 and execution.containment is not None else None),
                    target_status_error_code=(target_error or (
                        "target_status_unknown" if execution.activation is not None
                        and (status is None or status.exit_receipt is None) else None)),
                    cleanup_complete=True, stdio_released=True, reader_stopped=True,
                    primary_failure_code=None if primary is None else primary.failure_code,
                )
            if execution.cleanup is not None:
                if execution.cleanup != evidence:
                    raise RunControlConflictError("Durable cleanup differs from the retained owner proof")
                return
            store.record_execution_cleanup(evidence, lease_nonce=spec.lease_nonce)
            return
        except RunControlConflictError:
            # Resources are already released. A foreign authority or receipt
            # must never be overwritten, nor can this owner grant finalization.
            raise
        except (OSError, sqlite3.Error, RunControlStoreError):
            if not reported:
                _cleanup_notice("Training cleanup proof retained while its durable receipt is unavailable")
                reported = True
            try:
                store.heartbeat(lease_nonce=spec.lease_nonce)
            except (OSError, sqlite3.Error, RunControlStoreError):
                pass
            time.sleep(CLEANUP_RETRY_SECONDS)


def _drain_cleanup(cleanup, spec, store):
    """Retain authority despite timeouts or store errors until resources retire."""
    next_heartbeat = time.monotonic()
    reported = None
    store_error_reported = False
    while not cleanup.advance(timeout=CLEANUP_TIMEOUT_SECONDS):
        if cleanup.first_cleanup_error is not None and cleanup.primary_error is None:
            cleanup.primary_error = _failure(cleanup.first_cleanup_error)
        reasons = cleanup.pending_reasons
        if reported != reasons:
            _cleanup_notice("Training cleanup pending: " + ", ".join(reasons))
            reported = reasons
        now = time.monotonic()
        operations = []
        if now >= next_heartbeat:
            operations.append(lambda: store.heartbeat(lease_nonce=spec.lease_nonce))
            next_heartbeat = now + HEARTBEAT_INTERVAL_SECONDS
        if cleanup.cancel_command_id is None:
            def accept_pending_cancel():
                for command in store.pending_commands():
                    if command.command_type == "cancel":
                        store.accept_cancel(command.command_id, lease_nonce=spec.lease_nonce)
                        cleanup.cancel_command_id = command.command_id
                        break
            operations.append(accept_pending_cancel)
        operations.append(lambda: store.append_cleanup_pending(
            reasons, lease_nonce=spec.lease_nonce,
        ))
        for operation in operations:
            try:
                operation()
            except Exception as error:
                if cleanup.primary_error is None:
                    cleanup.primary_error = _failure(error)
                if not store_error_reported:
                    _cleanup_notice("Training cleanup retained while run-control access is unavailable")
                    store_error_reported = True
        time.sleep(CLEANUP_RETRY_SECONDS)
    if cleanup.first_cleanup_error is not None and cleanup.primary_error is None:
        cleanup.primary_error = _failure(cleanup.first_cleanup_error)


def _cleanup_notice(message):
    try:
        print(message, file=sys.stderr, flush=True)
    except Exception:
        # Diagnostics cannot release a native owner whose cleanup is pending.
        pass


def read_worker_stdout(
    stream, output: Queue[bytes | Exception | None], stopped: Event,
    completion: WorkerReaderCompletion,
) -> None:
    def publish(value):
        while not stopped.is_set():
            try:
                output.put(value, timeout=0.1)
                return True
            except Full:
                continue
        return False

    try:
        while not stopped.is_set():
            line = stream.readline(MAX_WORKER_EVENT_BYTES + 1)
            if not line or not publish(bytes(line)) or len(line) > MAX_WORKER_EVENT_BYTES:
                break
    except Exception as error:
        publish(error)
    finally:
        try:
            stream.close()
            completion.close_complete = stream.closed is True
        except Exception as error:
            completion.close_error = error
            publish(error)
        publish(None)


def decode_worker_event(line: bytes) -> dict:
    try:
        event = json.loads(line.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise TrainingWorkerExecutionError(
            f"Invalid ML worker event: {error}", failure_code="training.protocol_incompatible",
        ) from error
    if not isinstance(event, dict):
        raise TrainingWorkerExecutionError("ML worker event is not an object", failure_code="training.protocol_incompatible")
    return event
