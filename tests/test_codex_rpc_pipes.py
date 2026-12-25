"""Nonblocking stdio framing, bounded I/O and exact dispatch accounting."""
from __future__ import annotations

import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from runtime.agent_hosts.codex import rpc_pipes
from runtime.agent_hosts.codex.errors import CodexError


@pytest.fixture(params=[rpc_pipes.LinuxRpcPipes, rpc_pipes.WindowsRpcPipes], ids=["linux", "windows"])
def pipe_case(monkeypatch, request):
    state = SimpleNamespace(output=[], writes=bytearray(), write_count=3, full=False,
                            blocking=[], stopped=threading.Event(), cancelled=threading.Event())

    def read(fd, budget):
        assert fd == 11 and budget <= 65536
        if not state.output:
            return b""
        packet = state.output.pop(0)
        if len(packet) > budget:
            state.output.insert(0, packet[budget:])
        return packet[:budget]

    def write(fd, data):
        assert fd == 10
        if state.full:
            raise BlockingIOError()
        size = min(len(data), state.write_count)
        state.writes.extend(data[:size])
        return size

    def select(reading, writing, exceptional, timeout):
        if writing and state.full:
            time.sleep(timeout)
            return [], [], []
        return reading, writing, []

    monkeypatch.setattr(rpc_pipes, "os", SimpleNamespace(
        read=read, write=write, set_blocking=lambda fd, blocking: state.blocking.append((fd, blocking)),
    ))
    monkeypatch.setattr(rpc_pipes, "select", SimpleNamespace(select=select))
    state.pipes = request.param(SimpleNamespace(
        stdin=SimpleNamespace(fileno=lambda: 10), stdout=SimpleNamespace(fileno=lambda: 11),
    ))
    return state


def test_fragmented_frames_and_multiple_frames_keep_only_one_bounded_buffer(pipe_case):
    pipe_case.output = [b'{"id":', b'1,"result":{}}\n{"id":2,"res', b'ult":{}}\n']
    assert pipe_case.blocking == [(10, False), (11, False)]
    frames = list(pipe_case.pipes.frames(pipe_case.stopped, lambda: False))
    assert frames == [b'{"id":1,"result":{}}\n', b'{"id":2,"result":{}}\n']


@pytest.mark.parametrize("payload", [b"x" * 33, b"x" * 32 + b"\n"])
def test_oversized_frame_is_rejected_before_unbounded_read(pipe_case, monkeypatch, payload):
    monkeypatch.setattr(rpc_pipes, "MAX_FRAME_BYTES", 32)
    pipe_case.output = [payload]
    with pytest.raises(ValueError, match="oversized frame"):
        list(pipe_case.pipes.frames(pipe_case.stopped, lambda: False))


def test_truncated_frame_is_rejected_and_stop_can_interrupt_idle_reader(pipe_case):
    pipe_case.output = [b'{"id":1']
    with pytest.raises(ValueError, match="truncated frame"):
        list(pipe_case.pipes.frames(pipe_case.stopped, lambda: False))
    pipe_case.stopped.set()
    pipe_case.output = [b"unread"]
    assert list(pipe_case.pipes.frames(pipe_case.stopped, lambda: False)) == []
    assert pipe_case.output == [b"unread"]


def test_partial_writes_preserve_complete_frame_order(pipe_case):
    payload = b'{"id":1,"method":"initialize"}\n'
    pipe_case.pipes.send(payload, deadline=time.monotonic() + 1,
                         cancelled=pipe_case.cancelled.is_set, stopped=pipe_case.stopped)
    assert pipe_case.writes == payload


@pytest.mark.parametrize("partial, cancellation", [(False, False), (True, False), (False, True), (True, True)])
def test_nonreading_stdin_has_bounded_timeout_cancel_and_dispatch_truth(pipe_case, monkeypatch, partial, cancellation):
    write = rpc_pipes.os.write

    def fill(fd, data):
        if not partial or pipe_case.writes:
            pipe_case.full = True
        return write(fd, data)

    monkeypatch.setattr(rpc_pipes.os, "write", fill)
    timer = threading.Timer(.03, pipe_case.cancelled.set)
    if cancellation:
        timer.start()
    started = time.monotonic()
    try:
        with pytest.raises(CodexError) as failure:
            pipe_case.pipes.send(b"more-than-three-bytes\n", deadline=started + .08,
                                cancelled=pipe_case.cancelled.is_set, stopped=pipe_case.stopped)
        assert time.monotonic() - started < .5
        assert failure.value.code == ("cancelled" if cancellation else "timeout")
        assert failure.value.dispatched is partial
        assert bool(pipe_case.writes) is partial
    finally:
        if cancellation:
            timer.join()


def test_idle_pipe_reader_observes_retained_leader_exit(pipe_case, monkeypatch):
    monkeypatch.setattr(rpc_pipes.select, "select", lambda *args: ([], [], []))
    def idle_read(*args):
        raise BlockingIOError()
    monkeypatch.setattr(rpc_pipes.os, "read", idle_read)
    observed = []

    def has_exited():
        observed.append("waitid_WNOWAIT")
        return True

    assert list(pipe_case.pipes.frames(pipe_case.stopped, has_exited)) == []
    assert observed == ["waitid_WNOWAIT"]


def test_leader_exit_during_wait_does_not_drop_final_buffered_response(pipe_case, monkeypatch):
    read = rpc_pipes.os.read
    waiting = True

    def initially_idle(fd, budget):
        if waiting:
            raise BlockingIOError()
        return read(fd, budget)

    def final_response_during_wait(*args, **kwargs):
        nonlocal waiting
        waiting = False
        pipe_case.output = [b'{"id":1,"result":{}}\n']
        return False

    monkeypatch.setattr(rpc_pipes.os, "read", initially_idle)
    monkeypatch.setattr(pipe_case.pipes, "_wait", final_response_during_wait)
    assert list(pipe_case.pipes.frames(pipe_case.stopped, lambda: True)) == [b'{"id":1,"result":{}}\n']


@pytest.mark.parametrize("partial, readiness_failure", [(False, False), (True, False), (False, True), (True, True)])
def test_pipe_failure_preserves_partial_dispatch_truth(pipe_case, monkeypatch, partial, readiness_failure):
    write = rpc_pipes.os.write

    def fail(fd, data):
        if partial and not pipe_case.writes:
            return write(fd, data)
        if readiness_failure:
            raise BlockingIOError()
        raise BrokenPipeError("private provider details")

    def failed_readiness(*args, **kwargs):
        raise OSError("private descriptor details")

    monkeypatch.setattr(rpc_pipes.os, "write", fail)
    monkeypatch.setattr(pipe_case.pipes, "_wait", failed_readiness)
    with pytest.raises(CodexError) as failure:
        pipe_case.pipes.send(b"several bytes\n", deadline=time.monotonic() + 1,
                            cancelled=None, stopped=pipe_case.stopped)
    assert failure.value.code == "runtime_disconnected" and failure.value.dispatched is partial
    assert str(failure.value) == "Codex disconnected."


def test_cancellation_callback_failure_after_partial_write_preserves_unknown_dispatch(pipe_case):
    def cancelled():
        if pipe_case.writes:
            raise RuntimeError("destroyed view with private input")
        return False

    with pytest.raises(CodexError) as failure:
        pipe_case.pipes.send(b"several bytes\n", deadline=time.monotonic() + 1,
                            cancelled=cancelled, stopped=pipe_case.stopped)
    assert failure.value.code == "cancelled" and failure.value.dispatched
    assert str(failure.value) == "Codex cancellation check failed."


@pytest.mark.parametrize("partial", [False, True])
def test_zero_byte_write_is_bounded_and_does_not_invent_dispatch(pipe_case, monkeypatch, partial):
    write = rpc_pipes.os.write

    def full(fd, data):
        return write(fd, data) if partial and not pipe_case.writes else 0

    monkeypatch.setattr(rpc_pipes.os, "write", full)
    started = time.monotonic()
    with pytest.raises(CodexError) as failure:
        pipe_case.pipes.send(b"several bytes\n", deadline=started + .08,
                            cancelled=None, stopped=pipe_case.stopped)
    assert failure.value.code == "timeout" and failure.value.dispatched is partial
    assert time.monotonic() - started < .5


@pytest.mark.skipif(sys.platform != "linux", reason="requires native Linux nonblocking pipes")
def test_native_nonreading_stdin_cannot_block_cancellation_or_shutdown():
    process = subprocess.Popen([sys.executable, "-c", "import time;time.sleep(60)"],
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                               bufsize=0, start_new_session=True)
    stopped, cancelled = threading.Event(), threading.Event()
    timer = threading.Timer(.1, cancelled.set)
    try:
        pipes = rpc_pipes.LinuxRpcPipes(process)
        timer.start()
        started = time.monotonic()
        with pytest.raises(CodexError) as failure:
            pipes.send(b"x" * rpc_pipes.MAX_FRAME_BYTES, deadline=started + 2,
                       cancelled=cancelled.is_set, stopped=stopped)
        assert failure.value.code == "cancelled" and failure.value.dispatched
        assert time.monotonic() - started < 1
    finally:
        timer.cancel()
        if timer.ident is not None:
            timer.join()
        process.kill()
        process.wait(timeout=2)
        process.stdin.close()
        process.stdout.close()
