"""Synthetic resource owners: no native worker or ML runtime is launched."""

import io
from queue import Queue
from threading import Event
from types import SimpleNamespace

import pytest

from training_experiments.run_control.worker_cleanup import (
    TrainingWorkerCleanup, WorkerReaderCompletion,
)
from training_experiments.run_control import worker_execution
from training_experiments.run_control import RunControlConflictError
from training_experiments.run_control.execution_contracts import ExecutionCleanupEvidence


def _cleanup(*, finishes=(True,), stdout=None, stdin=None):
    remaining = iter(finishes)
    calls = []

    def finish(*, timeout):
        calls.append(timeout)
        return next(remaining)

    worker = SimpleNamespace(stdin=stdin, stdout=stdout, finish=finish)
    cleanup = TrainingWorkerCleanup(worker, Queue(), Event(), WorkerReaderCompletion())
    return cleanup, calls


def test_pending_tree_and_reader_retain_same_owner_until_both_confirm():
    stdout = io.BytesIO()
    cleanup, calls = _cleanup(finishes=(False, True), stdout=stdout)
    alive = [True]
    reader = SimpleNamespace(ident=1, join=lambda **_: None, is_alive=lambda: alive[0])
    cleanup.reader = reader
    owner, output = cleanup.worker, cleanup.output

    assert cleanup.advance(timeout=0.01) is False
    assert cleanup.pending_reasons == ("reader_pending", "tree_pending")
    assert not stdout.closed
    assert cleanup.worker is owner and cleanup.output is output and cleanup.reader is reader
    alive[0] = False
    assert cleanup.advance(timeout=0.01) is True
    assert stdout.closed
    assert len(calls) == 2


@pytest.mark.parametrize("activation", [False, True])
def test_closed_stream_close_error_stays_unknown_across_later_noop_close(activation):
    class UncertainClose(io.BytesIO):
        def close(self):
            first = not self.closed
            super().close()
            if first:
                raise OSError("descriptor release is unknown")

    stream = UncertainClose()
    cleanup, calls = _cleanup(
        stdin=stream if activation else None, stdout=None if activation else stream,
    )
    if activation:
        cleanup.stdin = stream
        with pytest.raises(OSError, match="unknown"):
            cleanup.close_activation_pipe()
    else:
        completion = cleanup.reader_completion
        worker_execution.read_worker_stdout(stream, cleanup.output, cleanup.stopped, completion)
        cleanup.reader = SimpleNamespace(ident=1, join=lambda **_: None, is_alive=lambda: False)

    assert stream.closed
    assert cleanup.advance(timeout=0.01) is False
    assert cleanup.advance(timeout=0.01) is False
    assert cleanup.pending_reasons == ("stdio_close_unconfirmed",)
    assert cleanup.first_cleanup_error is not None
    assert len(calls) == 1


def test_open_stream_close_failure_can_retry_actual_release_and_keeps_error():
    class RetryClose(io.BytesIO):
        attempts = 0

        def close(self):
            self.attempts += 1
            if self.attempts == 1:
                raise OSError("open descriptor close failed")
            super().close()

    stream = RetryClose()
    cleanup, _calls = _cleanup(stdin=stream)
    assert cleanup.advance(timeout=0.01) is False
    error = cleanup.first_cleanup_error
    assert not stream.closed
    assert cleanup.advance(timeout=0.01) is True
    assert cleanup.first_cleanup_error is error
    assert stream.attempts == 2


def test_drain_retains_owner_despite_store_and_stderr_failure_and_accepts_cancel(monkeypatch):
    cleanup, calls = _cleanup(finishes=(False, False, True))
    original_owner = cleanup.worker
    accepted, pending = [], []
    heartbeats = []

    def heartbeat(**_):
        heartbeats.append(True)
        if len(heartbeats) == 1:
            raise OSError("store temporarily unavailable")

    store = SimpleNamespace(
        heartbeat=heartbeat,
        pending_commands=lambda: [SimpleNamespace(command_type="cancel", command_id="cancel:test")],
        accept_cancel=lambda command_id, **_: accepted.append(command_id),
        append_cleanup_pending=lambda reasons, **_: pending.append(reasons),
    )
    class BrokenStderr:
        def write(self, _):
            raise OSError("stderr unavailable")

    monkeypatch.setattr(worker_execution.sys, "stderr", BrokenStderr())
    monkeypatch.setattr(worker_execution, "CLEANUP_RETRY_SECONDS", 0)
    monkeypatch.setattr(worker_execution, "HEARTBEAT_INTERVAL_SECONDS", 0)
    worker_execution._drain_cleanup(cleanup, SimpleNamespace(lease_nonce="lease:test"), store)

    assert cleanup.complete and cleanup.worker is original_owner
    assert len(calls) == 3 and len(heartbeats) == 2
    assert pending == [("tree_pending",)] * 2
    assert accepted == ["cancel:test"] and cleanup.cancel_command_id == "cancel:test"
    assert "store temporarily unavailable" in str(cleanup.primary_error)


def test_primary_failure_survives_cleanup_error_and_late_cancel(monkeypatch):
    cleanup, _ = _cleanup(finishes=(False, True))
    primary = worker_execution.TrainingWorkerExecutionError(
        "original protocol failure", failure_code="training.protocol_incompatible",
    )
    cleanup.primary_error = primary
    cleanup.first_cleanup_error = OSError("later cleanup error")
    store = SimpleNamespace(
        heartbeat=lambda **_: None,
        pending_commands=lambda: [SimpleNamespace(command_type="cancel", command_id="cancel:test")],
        accept_cancel=lambda *_, **__: None,
        append_cleanup_pending=lambda *_, **__: None,
    )
    monkeypatch.setattr(worker_execution, "CLEANUP_RETRY_SECONDS", 0)
    worker_execution._drain_cleanup(cleanup, SimpleNamespace(lease_nonce="lease:test"), store)
    assert cleanup.primary_error is primary
    assert cleanup.cancel_command_id == "cancel:test"


@pytest.mark.parametrize("conflict", ["attempt", "lease", "supervisor", "receipt"])
def test_released_owner_never_overwrites_foreign_authority_or_receipt(conflict):
    cleanup, _ = _cleanup()
    assert cleanup.advance(timeout=0.01)
    original_identity = object()
    observed = SimpleNamespace(
        run_id="run:test", attempt_id="attempt:test", lease_nonce="lease:test",
        process_identity=original_identity,
        execution=SimpleNamespace(
            containment_digest=None, activation_digest=None, containment=None, activation=None,
            cleanup=None,
        ),
    )
    if conflict == "attempt":
        observed.attempt_id = "attempt:foreign"
    elif conflict == "lease":
        observed.lease_nonce = "lease:foreign"
    elif conflict == "supervisor":
        observed.process_identity = object()
    else:
        observed.execution.cleanup = ExecutionCleanupEvidence(
            None, None, None, None, True, True, True, "training.worker_failed",
        )
    writes = []
    store = SimpleNamespace(snapshot=lambda: observed,
                            record_execution_cleanup=lambda *_, **__: writes.append(True))
    spec = SimpleNamespace(publication=SimpleNamespace(run_id="run:test"),
                           attempt_id="attempt:test", lease_nonce="lease:test")
    with pytest.raises(RunControlConflictError):
        worker_execution._persist_cleanup(cleanup, spec, store, original_identity, None, None, None)
    assert not writes and cleanup.complete
