"""RPC ownership receipts, bounded admission and ambiguous-close regressions."""
from __future__ import annotations

from dataclasses import FrozenInstanceError
import json
import threading
import time
from types import SimpleNamespace

import pytest

from runtime.agent_hosts.codex import rpc
from runtime.agent_hosts.codex.errors import CodexError


@pytest.fixture
def process_case(monkeypatch, tmp_path):
    state = SimpleNamespace(calls=[], faults=set(), process=None, reader=None, job=None)

    class Pipe:
        def __init__(self, name):
            self.name, self.closed = name, False

        def write(self, encoded):
            state.calls.append((self.name, "write", json.loads(encoded)))
            return len(encoded)

        def flush(self):
            state.calls.append((self.name, "flush"))

        def close(self):
            state.calls.append((self.name, "close"))
            if self.name + "_close" in state.faults:
                raise OSError("private provider text must not enter the receipt")
            self.closed = True

    class Process:
        pid, _handle = 314, 271

        def __init__(self):
            self.stdin, self.stdout = Pipe("stdin"), Pipe("stdout")
            self.exited = False

        def poll(self):
            state.calls.append("poll")
            return 0 if self.exited else None

        def terminate(self):
            state.calls.append("terminate")
            self.exited = True

        def kill(self):
            state.calls.append("kill")
            self.exited = True

        def wait(self, *, timeout):
            state.calls.append("reap")
            if "reap" in state.faults:
                raise rpc.subprocess.TimeoutExpired("fixture", timeout)
            self.exited = True
            return 0

    class Job:
        def __init__(self):
            state.calls.append("job_create")
            state.job = self

        def assign_and_resume(self, handle, pid):
            state.calls.append("assign_resume")
            assert (handle, pid) == (271, 314)
            if "assignment" in state.faults:
                raise OSError("injected assignment failure")

        def close(self):
            state.calls.append("job_close")
            if "job_close" in state.faults:
                raise OSError("injected ambiguous job close")
            if state.process is not None:
                state.process.exited = True

    class Reader:
        def __init__(self, **kwargs):
            self.alive = False
            state.reader = self

        def start(self):
            state.calls.append("reader_start")
            if "reader_start" in state.faults:
                raise RuntimeError("cannot start thread")
            self.alive = True

        def is_alive(self):
            return self.alive

        def join(self, *, timeout):
            state.calls.append("reader_join")
            if "reader_join" not in state.faults:
                self.alive = False

    class Pipes:
        def __init__(self, process):
            state.calls.append("nonblocking_pipes")
            if "pipe_setup" in state.faults:
                raise OSError("nonblocking pipe setup failed")
            self.process = process

        def send(self, encoded, **kwargs):
            self.process.stdin.write(encoded)

    def spawn(command, **kwargs):
        state.calls.append("spawn")
        assert kwargs["creationflags"] & 4
        assert kwargs["stderr"] == rpc.subprocess.DEVNULL
        if "spawn" in state.faults:
            raise OSError("cannot create process")
        state.process = Process()
        return state.process

    from screph_process import windows_job
    monkeypatch.setattr(windows_job, "WindowsJob", Job)
    monkeypatch.setattr(rpc, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(rpc, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(rpc, "threading", SimpleNamespace(
        Lock=threading.Lock, RLock=threading.RLock, Event=threading.Event,
        Thread=Reader, current_thread=threading.current_thread,
    ))
    monkeypatch.setattr(rpc.subprocess, "Popen", spawn)
    monkeypatch.setattr(rpc, "WindowsRpcPipes", Pipes)

    def create():
        return rpc.CodexRpcClient(["fixture"], cwd=str(tmp_path), env={}, server_requests=True)

    state.create = create
    return state


def test_windows_assigns_suspended_process_before_reader_or_rpc(process_case):
    client = process_case.create()
    assert process_case.calls.index("assign_resume") < process_case.calls.index("reader_start")
    client.notify("initialized")
    assert client.close()
    receipt = client.cleanup_receipt
    assert receipt.complete and client.cleanup_complete
    assert receipt.containment == "windows_job" and receipt.process_tree_cleanup == "job_closed"
    assert receipt.leader_reaped and receipt.reader_stopped and receipt.pipes_closed
    with pytest.raises(FrozenInstanceError):
        receipt.complete = False
    calls = list(process_case.calls)
    assert client.close()
    assert process_case.calls == calls


def test_prespawn_failure_raises_without_initializing_reader(process_case):
    process_case.faults.add("spawn")
    with pytest.raises(CodexError) as failure:
        process_case.create()
    assert failure.value.code == "runtime_unavailable" and not failure.value.dispatched
    assert "reader_start" not in process_case.calls and "job_close" in process_case.calls


@pytest.mark.parametrize("fault", ["assignment", "pipe_setup", "reader_start"])
def test_postspawn_failure_retains_client_and_denies_initialize_before_dispatch(process_case, fault):
    process_case.faults.add(fault)
    client = process_case.create()
    responses = []
    with pytest.raises(CodexError) as failure:
        client.request("initialize", on_response=responses.append)
    assert failure.value.code == "runtime_unavailable" and not failure.value.dispatched
    assert responses == [None]
    assert not any(isinstance(call, tuple) and call[1] == "write" for call in process_case.calls)
    assert client.close()


@pytest.mark.parametrize("fault, issue", [("job_close", "job_close_failed"),
                                         ("stdin_close", "stdin_close_failed"),
                                         ("stdout_close", "stdout_close_failed")])
def test_ambiguous_native_close_never_retries_or_erases_failure(process_case, fault, issue):
    client = process_case.create()
    process_case.faults.add(fault)
    assert client.close() is False
    assert issue in client.cleanup_receipt.issue_codes
    process_case.faults.clear()
    before = list(process_case.calls)
    assert client.close() is False
    if fault == "job_close":
        assert process_case.calls.count("job_close") == 1
    else:
        name = fault.removesuffix("_close")
        assert process_case.calls.count((name, "close")) == 1
    assert issue in client.cleanup_receipt.issue_codes
    assert not client.cleanup_complete and len(process_case.calls) == len(before)


def test_stalled_reader_keeps_pipes_until_a_later_verified_join(process_case):
    client = process_case.create()
    process_case.faults.add("reader_join")
    assert client.close(timeout=.02) is False
    receipt = client.cleanup_receipt
    assert receipt.leader_reaped and not receipt.reader_stopped and not receipt.pipes_closed
    assert ("stdout", "close") not in process_case.calls
    process_case.faults.clear()
    assert client.close()
    assert "reader_not_stopped" in client.cleanup_receipt.issue_codes


def test_reap_timeout_retains_receipt_and_can_be_rechecked(process_case):
    client = process_case.create()
    process_case.faults.add("reap")
    assert client.close(timeout=.02) is False
    assert not client.cleanup_receipt.leader_reaped
    process_case.faults.clear()
    assert client.close()
    assert "leader_exit_unconfirmed" in client.cleanup_receipt.issue_codes


@pytest.mark.parametrize("cancellation", [False, True])
def test_contended_writer_has_bounded_deadline_and_proves_request_not_dispatched(process_case, cancellation):
    client = process_case.create()
    client._write_lock.acquire()
    cancelled = threading.Event()
    timer = threading.Timer(.03, cancelled.set)
    if cancellation:
        timer.start()
    responses = []
    started = time.monotonic()
    try:
        with pytest.raises(CodexError) as failure:
            client.request("initialize", timeout=.08, cancelled=cancelled.is_set, on_response=responses.append)
        assert time.monotonic() - started < .5
        assert failure.value.code == ("cancelled" if cancellation else "timeout")
        assert not failure.value.dispatched and responses == [None]
        assert not any(isinstance(call, tuple) and call[1] == "write" for call in process_case.calls)
        assert client.running
    finally:
        client._write_lock.release()
        if cancellation:
            timer.join()
        assert client.close()


def test_concurrent_close_does_not_permit_pipe_release_by_another_owner(process_case):
    client = process_case.create()
    client._close_lock.acquire()
    started = time.monotonic()
    try:
        assert client.close(timeout=.03) is False
        assert time.monotonic() - started < .5
        assert "reap" not in process_case.calls and not client.cleanup_complete
    finally:
        client._close_lock.release()
    assert client.close()
    assert "cleanup_in_progress" in client.cleanup_receipt.issue_codes


def test_precancelled_request_proves_rejection_before_dispatch(process_case):
    client = process_case.create()
    responses = []
    try:
        with pytest.raises(CodexError) as failure:
            client.request("initialize", cancelled=lambda: True, on_response=responses.append)
        assert failure.value.code == "cancelled" and not failure.value.dispatched
        assert responses == [None]
        assert not any(isinstance(call, tuple) and call[1] == "write" for call in process_case.calls)
    finally:
        assert client.close()


def test_failing_cancellation_check_while_waiting_for_writer_rejects_before_dispatch(process_case):
    client = process_case.create()
    responses = []
    calls = 0

    def cancelled():
        nonlocal calls
        calls += 1
        if calls > 2:
            raise RuntimeError("destroyed consumer with private details")
        return False

    client._write_lock.acquire()
    try:
        with pytest.raises(CodexError) as failure:
            client.request("initialize", timeout=1, cancelled=cancelled, on_response=responses.append)
        assert failure.value.code == "cancelled" and not failure.value.dispatched
        assert responses == [None] and client.running
    finally:
        client._write_lock.release()
        assert client.close()


def test_partial_frame_closes_admission_before_another_writer_or_observer(process_case, monkeypatch):
    client = process_case.create()
    first_started, fail_first, second_done = threading.Event(), threading.Event(), threading.Event()
    errors = []
    writes = []

    def partial_send(encoded, **kwargs):
        writes.append(encoded)
        first_started.set()
        assert fail_first.wait(2)
        raise rpc.CodexTimeoutError("injected partial frame")

    fail = client._fail

    def delayed_failure(error):
        # Force the waiting writer to run before failure observers. Its only
        # admission protection at this point is the poisoned stop event.
        if threading.current_thread() is first:
            assert client._write_lock.acquire(timeout=.5)
            client._write_lock.release()
            assert second_done.wait(2)
        fail(error)

    monkeypatch.setattr(client._pipes, "send", partial_send)
    monkeypatch.setattr(client, "_fail", delayed_failure)

    def send(method, done=None):
        try:
            client.request(method, timeout=1)
        except CodexError as exc:
            errors.append((method, exc.code, exc.dispatched))
        finally:
            if done:
                done.set()

    first = threading.Thread(target=send, args=("first",))
    second = threading.Thread(target=send, args=("second", second_done))
    try:
        first.start()
        assert first_started.wait(2)
        second.start()
        fail_first.set()
        first.join(3)
        second.join(3)
        assert not first.is_alive() and not second.is_alive()
        assert len(writes) == 1
        assert sorted(errors) == [("first", "timeout", True), ("second", "runtime_disconnected", False)]
    finally:
        fail_first.set()
        first.join(3)
        if second.ident is not None:
            second.join(3)
        monkeypatch.setattr(client, "_fail", fail)
        assert client.close()
