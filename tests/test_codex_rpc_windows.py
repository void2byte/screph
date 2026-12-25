"""Native Windows pipe backpressure must not strand writers or process owners."""
from __future__ import annotations

import os
import sys
import threading
import time

import pytest

from runtime.agent_hosts.codex import rpc, rpc_pipes
from runtime.agent_hosts.codex.errors import CodexError


pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="requires native Windows nonblocking pipes")


@pytest.fixture
def client_factory(tmp_path):
    clients = []

    def create(program="import time; time.sleep(60)"):
        client = rpc.CodexRpcClient([sys.executable, "-u", "-c", program],
                                    cwd=str(tmp_path), env=dict(os.environ), server_requests=True)
        clients.append(client)
        assert client.running
        assert isinstance(client._pipes, rpc_pipes.WindowsRpcPipes)
        return client

    yield create
    for client in clients:
        # Test failures still stop and reap the exact owned child. Never leave a
        # sleeping fixture or background writer behind a failed timing assertion.
        if not client.close(timeout=2):
            if client._process.poll() is None:
                client._process.kill()
            client._process.wait(timeout=2)
            client.close(timeout=2)
        assert client.cleanup_complete
        assert client._process.poll() is not None
        assert client._reader is None or not client._reader.is_alive()


@pytest.mark.parametrize("cancellation", [False, True], ids=["deadline", "cancel"])
def test_nonreading_child_has_bounded_partial_dispatch_and_confirmed_cleanup(client_factory, cancellation):
    client = client_factory()
    cancelled = threading.Event()
    timer = threading.Timer(.12, cancelled.set)
    responses = []
    if cancellation:
        timer.start()
    started = time.monotonic()
    try:
        with pytest.raises(CodexError) as failure:
            client.request("blocked", {"text": "x" * (2 * 1024 * 1024)},
                           timeout=2 if cancellation else .2,
                           cancelled=cancelled.is_set, on_response=responses.append)
        assert time.monotonic() - started < 1.5
        assert failure.value.code == ("cancelled" if cancellation else "timeout")
        assert failure.value.dispatched and responses == []
        assert not client.running
        assert client.close(timeout=2)
        receipt = client.cleanup_receipt
        assert receipt.leader_reaped and receipt.reader_stopped and receipt.pipes_closed
    finally:
        timer.cancel()
        if timer.ident is not None:
            timer.join()


def test_full_pipe_before_request_proves_no_dispatch_without_poisoning_host(client_factory):
    client = client_factory()
    fd = client._process.stdin.fileno()
    while True:
        try:
            if os.write(fd, b"x" * 65536) == 0:
                break
        except BlockingIOError:
            break
    responses = []
    started = time.monotonic()
    with pytest.raises(CodexError) as failure:
        client.request("undispatched", timeout=.1, on_response=responses.append)
    assert time.monotonic() - started < 1
    assert failure.value.code == "timeout" and not failure.value.dispatched
    assert responses == [None] and client.running
    assert client.close(timeout=2)


def test_close_interrupts_real_full_pipe_before_releasing_descriptors(client_factory, monkeypatch):
    client = client_factory()
    blocked = threading.Event()
    write = rpc_pipes.os.write
    fd = client._process.stdin.fileno()
    failures = []

    def observed_write(descriptor, data):
        try:
            count = write(descriptor, data)
        except BlockingIOError:
            if descriptor == fd:
                blocked.set()
            raise
        if descriptor == fd and count == 0:
            blocked.set()
        return count

    def send():
        try:
            client.request("blocked", {"text": "x" * (2 * 1024 * 1024)}, timeout=10)
        except BaseException as exc:
            failures.append(exc)

    monkeypatch.setattr(rpc_pipes.os, "write", observed_write)
    writer = threading.Thread(target=send, name="test-owned-codex-writer")
    try:
        writer.start()
        assert blocked.wait(2)
        started = time.monotonic()
        assert client.close(timeout=2)
        writer.join(2)
        assert time.monotonic() - started < 3
        assert not writer.is_alive() and not client._reader.is_alive()
        assert len(failures) == 1 and isinstance(failures[0], CodexError)
        assert failures[0].code == "runtime_disconnected" and failures[0].dispatched
        assert client._process.stdin.closed and client._process.stdout.closed
    finally:
        client.close(timeout=2)
        writer.join(2)
        assert not writer.is_alive()


def test_native_reader_reassembles_fragmented_response(client_factory):
    client = client_factory(
        "import json,sys,time\n"
        "for line in sys.stdin.buffer:\n"
        " request=json.loads(line)\n"
        " reply=(json.dumps({'id':request['id'],'result':{'ok':True}})+'\\n').encode()\n"
        " sys.stdout.buffer.write(reply[:7]); sys.stdout.buffer.flush(); time.sleep(.02)\n"
        " sys.stdout.buffer.write(reply[7:]); sys.stdout.buffer.flush()\n"
    )
    assert client.request("echo", timeout=3) == {"ok": True}
    assert client.close(timeout=2)
