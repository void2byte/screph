"""The window worker uses retained launch handles and propagates early stop intent."""
import sys
import threading
import time

import pytest

from screph_process.pipe_transport import BoundedProcessTransport
from screph_process import pipe_transport_windows_atomic as atomic

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="native Windows worker")


def wait_for(predicate, timeout=5):
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline
        time.sleep(.005)


def transport(command, tmp_path):
    return BoundedProcessTransport(
        command, cwd=str(tmp_path), max_command_bytes=1024, max_stdout_bytes=1024,
        process_owner_factory=atomic.WindowsAtomicPipeProcessOwner,
    )


def test_atomic_window_worker_transports_bytes_and_releases_original_resources(tmp_path):
    worker = transport([sys.executable, "-u", "-c",
                        "import sys; assert sys.stdin.buffer.read(4)==b'ping'; sys.stdout.buffer.write(b'pong'); sys.stdout.buffer.flush()"], tmp_path)
    worker.start()
    worker.send(b"ping")
    received = bytearray()
    def complete():
        received.extend(worker.drain()[0])
        return worker.snapshot()["thread_alive"] is False
    wait_for(complete)
    assert bytes(received) == b"pong"
    state = worker.snapshot()
    assert state["pid"] > 0
    assert state["cleanup"]["complete"] is True
    assert state["cleanup"]["exit_code"] == 0
    assert state["cleanup"]["streams_closed"] == ("stdin", "stdout", "stderr")


def test_kill_before_atomic_activation_prevents_worker_code(tmp_path, monkeypatch):
    gate, release = threading.Event(), threading.Event()
    native_owner = atomic.WindowsProcessTreeOwner
    class PausedOwner(native_owner):
        def start(self, command, **kwargs):
            def before_activate(_identity):
                gate.set()
                assert release.wait(3)
            return super().start(command, before_activate=before_activate, **kwargs)
    monkeypatch.setattr(atomic, "WindowsProcessTreeOwner", PausedOwner)
    marker = tmp_path / "activated.txt"
    worker = transport([sys.executable, "-c", "from pathlib import Path; Path('activated.txt').write_text('started')"], tmp_path)
    worker.start()
    assert gate.wait(3)
    before = time.monotonic()
    try:
        worker.kill()
        assert time.monotonic() - before < .1
    finally:
        release.set()
    wait_for(lambda: not worker.snapshot()["thread_alive"])
    assert not marker.exists()
    assert worker.snapshot()["cleanup"]["complete"] is True


def test_atomic_launch_failure_keeps_and_releases_partial_pipes(tmp_path):
    worker = transport([str(tmp_path / "missing.exe")], tmp_path)
    worker.start()
    wait_for(lambda: not worker.snapshot()["thread_alive"])
    assert worker.snapshot()["error"]
    assert worker.snapshot()["cleanup"]["complete"] is True


def test_unread_large_ram_command_is_interrupted_and_exact_tree_drains(tmp_path):
    marker = tmp_path / "read-prefix.txt"
    source = (
        "import sys,time; from pathlib import Path; "
        "prefix=sys.stdin.buffer.read(4); "
        f"Path({str(marker)!r}).write_bytes(prefix); time.sleep(60)"
    )
    worker = BoundedProcessTransport(
        [sys.executable, "-I", "-B", "-c", source], cwd=str(tmp_path),
        max_command_bytes=20 * 1024**2, max_stdout_bytes=1024,
        containment="process_tree", process_owner_factory=atomic.WindowsAtomicPipeProcessOwner,
    )
    worker.start()
    try:
        worker.send(b"ping" + b"x" * (17 * 1024**2))
        wait_for(marker.exists)
        assert marker.read_bytes() == b"ping"
        before = time.monotonic()
        worker.kill()
        assert time.monotonic() - before < .5
        wait_for(lambda: not worker.snapshot()["thread_alive"])
        state = worker.snapshot()
        assert state["cleanup"]["complete"] is True
        assert state["cleanup"]["streams_closed"] == ("stdin", "stdout", "stderr")
    finally:
        worker.kill()
        wait_for(lambda: not worker.snapshot()["thread_alive"])
