"""Linux byte/ownership contracts and native no-device subprocess regressions."""
from __future__ import annotations

import os
import signal
import sys
import time
from types import SimpleNamespace

import pytest

from screph_process import pipe_transport
from screph_process import pipe_transport_linux
from screen_selector.capture.application.live_process import LiveCaptureProcess, LiveDeadlines
from screph_capture.live_protocol import (
    LiveSourceRequest, MAX_COMMAND_BYTES, MAX_FRAME_BYTES, MAX_HEADER_BYTES,
)


@pytest.fixture
def linux_case(monkeypatch):
    """Exercise the real Linux owner with explicit fake kernel/pipe primitives."""
    state = SimpleNamespace(faults=set(), calls=[], writes=bytearray(), outputs={}, streams=[],
                            process=None, session=None, blocking=[], would_block=True)

    class Stream:
        def __init__(self, name, descriptor):
            self.name, self.descriptor, self.closed = name, descriptor, False
            state.streams.append(self)
            state.outputs[descriptor] = bytearray()

        def fileno(self):
            return self.descriptor

        def close(self):
            state.calls.append(self.name + "_close")
            if self.name + "_close" in state.faults:
                raise OSError("source credentials must not enter diagnostics")
            self.closed = True

    class Process:
        pid = 314

        def __init__(self):
            self.stdin, self.stdout, self.stderr = [Stream(name, descriptor)
                                                  for descriptor, name in enumerate(("stdin", "stdout", "stderr"), 10)]
            self.exited = False
            self.reaped = False

        def poll(self):
            pytest.fail("Popen.poll releases the SID leader before session cleanup")

        def kill(self):
            pytest.fail("A numeric PID is not Linux signal authority")

        def wait(self, *, timeout):
            assert state.session is not None and state.session.cleanup_result == "session_empty"
            state.calls.append("root_reap")
            if "root_reap" in state.faults:
                raise TimeoutError("injected reap timeout")
            self.reaped = True
            return 0

    class Session:
        def __init__(self, pid):
            state.calls.append("ownership")
            if "ownership" in state.faults:
                raise RuntimeError("owned PID identity could not be captured")
            assert pid == 314
            self.closed = False
            self.cleanup_result = ""
            state.session = self

        def has_exited(self):
            return state.process.exited

        def signal_leader(self, signum):
            state.calls.append("session_signal")
            assert signum == 9
            if "session_signal" in state.faults:
                raise OSError("injected signal failure")
            state.process.exited = True

        def cleanup(self, *, timeout):
            state.calls.append("session_cleanup")
            assert state.process.exited and not state.process.reaped
            self.cleanup_result = "session_cleanup_failed" if "session_cleanup" in state.faults else "session_empty"
            return self.cleanup_result, "survivor" if self.cleanup_result.endswith("failed") else ""

        def close(self):
            state.calls.append("session_close")
            assert state.process.reaped
            if "session_close" in state.faults:
                raise OSError("injected close failure")
            self.closed = True

    class Selector:
        def __init__(self):
            self.entries = {}
            self.closed = False
            state.selector = self

        def register(self, stream, events):
            self.entries[stream.fileno()] = events

        def unregister(self, stream):
            del self.entries[stream.fileno()]

        def select(self, timeout):
            time.sleep(timeout)
            return []

        def close(self):
            state.calls.append("selector_close")
            if "selector_close" in state.faults:
                raise OSError("injected selector close failure")
            self.closed = True

    def require_support():
        state.calls.append("preflight")
        if "preflight" in state.faults:
            raise RuntimeError("kernel support is unavailable")

    def popen(command, **kwargs):
        state.calls.append("popen")
        assert kwargs["start_new_session"] and not kwargs["shell"]
        assert "creationflags" not in kwargs
        assert kwargs["cwd"] == "trusted-runtime-cwd"
        state.process = Process()
        return state.process

    def set_blocking(descriptor, blocking):
        state.blocking.append((descriptor, blocking))
        if "pipe_setup" in state.faults:
            raise OSError("injected nonblocking setup failure")

    def read(descriptor, count):
        assert (descriptor, False) in state.blocking
        buffer = state.outputs[descriptor]
        if not buffer:
            raise BlockingIOError()
        result = bytes(buffer[:min(count, 3)])
        del buffer[:len(result)]
        return result

    def write(descriptor, data):
        assert descriptor == 10 and state.session is not None
        assert state.blocking == [(10, False), (11, False), (12, False)]
        if state.would_block:
            state.would_block = False
            raise BlockingIOError()
        state.would_block = True
        count = min(2, len(data))
        state.writes.extend(data[:count])
        return count

    monkeypatch.setattr(pipe_transport, "current_platform", lambda: "linux")
    monkeypatch.setattr(pipe_transport_linux, "require_linux_session_support", require_support)
    monkeypatch.setattr(pipe_transport_linux, "LinuxOwnedSession", Session)
    monkeypatch.setattr(pipe_transport_linux, "subprocess", SimpleNamespace(Popen=popen, PIPE=-1))
    monkeypatch.setattr(pipe_transport_linux, "os", SimpleNamespace(read=read, write=write, set_blocking=set_blocking))
    monkeypatch.setattr(pipe_transport_linux, "signal", SimpleNamespace(SIGKILL=9))
    monkeypatch.setattr(pipe_transport_linux, "selectors", SimpleNamespace(DefaultSelector=Selector, EVENT_READ=1, EVENT_WRITE=2))
    state.transport = pipe_transport.BoundedProcessTransport(
        ("trusted-worker",), max_command_bytes=MAX_COMMAND_BYTES,
        max_stdout_bytes=MAX_FRAME_BYTES + MAX_HEADER_BYTES + 4, cwd="trusted-runtime-cwd")
    yield state
    state.transport.kill()
    state.transport._thread.join(4) if state.transport._thread.ident is not None else None
    assert not state.transport._thread.is_alive()


def eventually(predicate, timeout=4):
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline, "condition did not settle"
        time.sleep(.005)


def start(case):
    case.transport.start()
    eventually(lambda: case.transport.snapshot()["running"])


def stop(case):
    case.transport.kill()
    case.transport._thread.join(4)
    assert not case.transport._thread.is_alive()
    return case.transport.snapshot()["cleanup"]


def test_linux_partial_pipe_io_activates_after_ownership_and_reaps_last(linux_case):
    case = linux_case
    case.transport.send(b"open\n")
    start(case)
    eventually(lambda: case.writes == b"open\n")
    case.outputs[11].extend(b"partial-binary-frame")
    case.outputs[12].extend(b"rtsp://secret-user:secret-password@not-logged")
    eventually(lambda: not case.outputs[11] and not case.outputs[12])
    data, stderr_count = case.transport.drain()
    assert data == b"partial-binary-frame"
    assert stderr_count == len(b"rtsp://secret-user:secret-password@not-logged")
    receipt = stop(case)
    assert receipt["complete"] and receipt["root_reaped"]
    assert receipt["containment_kind"] == "linux_owned_session"
    assert receipt["process_tree_cleanup"] == "session_empty" and receipt["containment_released"]
    assert case.calls.index("ownership") < case.calls.index("session_signal")
    assert case.calls.index("session_cleanup") < case.calls.index("root_reap") < case.calls.index("session_close")
    assert "job_closed" not in receipt and "job_terminated" not in receipt


@pytest.mark.parametrize("stage", ["preflight", "ownership", "pipe_setup"])
def test_linux_startup_failure_never_activates_or_signals_unowned_pid(linux_case, stage):
    case = linux_case
    case.faults.add(stage)
    case.transport.send(b"open\n")
    case.transport.start()
    case.transport._thread.join(4)
    receipt = case.transport.snapshot()["cleanup"]
    assert receipt is not None and not case.writes
    if stage == "preflight":
        assert case.process is None and receipt["complete"]
        assert receipt["process_tree_cleanup"] == "not_started"
    elif stage == "ownership":
        assert not receipt["complete"] and not receipt["root_reaped"]
        assert receipt["process_tree_cleanup"] == "session_unconfirmed"
        assert case.transport._owner.process is case.process
        assert not case.process.reaped and "session_signal" not in case.calls
        assert receipt["errors"] == ("session_cleanup:RuntimeError",)
        assert all(stream.closed for stream in case.streams)  # Owned stdin EOF only.
    else:
        assert receipt["complete"] and receipt["process_tree_cleanup"] == "session_empty"


@pytest.mark.parametrize("stage", ["session_signal", "session_cleanup", "session_close", "selector_close", "stdin_close", "root_reap"])
def test_linux_cleanup_failure_has_honest_receipt_and_blocks_replacement(linux_case, qtbot, stage):
    case = linux_case
    start(case)
    case.faults.add(stage)
    receipt = stop(case)
    assert not receipt["complete"] and any(item.startswith(stage + ":") for item in receipt["errors"])
    if stage in {"session_signal", "session_cleanup", "root_reap"}:
        assert not receipt["root_reaped"] and not case.process.reaped
        assert case.transport._owner.session is case.session and not case.session.closed
        assert not receipt["containment_released"]
    if stage == "session_cleanup":
        assert "root_reap" not in case.calls
        assert receipt["process_tree_cleanup"] == "session_cleanup_failed"
    if stage == "session_signal":
        assert "root_reap" not in case.calls
        assert receipt["process_tree_cleanup"] == "session_unconfirmed"
    host = LiveCaptureProcess()
    host._process = case.transport
    host._registry.hosts.add(host)
    try:
        host._finished(case.transport.snapshot())
        assert host.snapshot()["phase"] == "shutdown_blocked"
        assert host._process is case.transport and host in host._registry.hosts
        with pytest.raises(RuntimeError, match="shutdown is blocked"):
            host.start(LiveSourceRequest(2, "camera", 0, "auto"))
        calls = list(case.calls)
        host.close()
        host._tick()
        host._kill()
        assert case.calls == calls
    finally:
        host._timer.stop()
        host._registry.hosts.discard(host)
        host.deleteLater()


def test_live_transport_bounds_commands_and_stdout_and_discards_stderr_text(linux_case):
    case = linux_case
    case.transport = pipe_transport.BoundedProcessTransport(
        ("trusted-worker",), max_command_bytes=8, max_stdout_bytes=28, cwd="trusted-runtime-cwd")
    with pytest.raises(ValueError, match="byte bound"):
        case.transport.send(b"x" * 9)
    case.transport.send(b"open\n")
    case.transport.send(b"read\n")
    with pytest.raises(RuntimeError, match="queue is full"):
        case.transport.send(b"stop\n")
    start(case)
    case.outputs[11].extend(b"x" * 32)
    eventually(lambda: not case.transport._thread.is_alive())
    state = case.transport.snapshot()
    assert state["error"] == "process_transport_ValueError" and state["cleanup"]["complete"]
    assert "secret" not in str(state)
    assert len(case.transport.drain()[0]) <= 28


@pytest.fixture
def scope_case(linux_case, monkeypatch):
    from screph_process.linux_scope_contracts import LinuxScopeTargetExitReceipt, LinuxScopeTargetIdentity, LinuxScopeTargetStatus
    from screph_process import pipe_transport_linux_scope

    state = linux_case
    state.scope_fail = False
    state.scope_start_fail = False
    state.scope_finishes = 0
    state.scope_unknown_after_stop = False
    state.guardian_dead = False
    identity = LinuxScopeTargetIdentity(900, 456, "a" * 32)

    class Scope:
        def __init__(self):
            self.process = None
            self.released = self.leader_reaped = False
            self.cleanup_status = "not_started"
            self.target_status = LinuxScopeTargetStatus()
            state.scope = self

        def start(self, command, *, cwd, env, stderr):
            state.calls.append("scope_start")
            assert command == ["/selected/python", "-m", "selected.worker"]
            assert cwd == "trusted-runtime-cwd" and stderr == -1
            state.environment = env
            # Reuse the fixture's fake pipes; no native Popen/kernel is invoked.
            self.process = pipe_transport_linux.subprocess.Popen(command, cwd=cwd, start_new_session=True, shell=False)
            self.process.returncode = None
            state.session = object()
            self.target_status = LinuxScopeTargetStatus(identity)
            self.cleanup_status = "running"
            if state.scope_start_fail:
                raise RuntimeError("post-spawn scope startup failure")

        def poll_target_status(self):
            state.calls.append("target_poll")
            return self.target_status

        def has_exited(self):
            # The guardian is alive even after its actual target has exited.
            return state.guardian_dead

        def signal_stop(self):
            pytest.fail("finish owns stop/proof; a duplicate signal could fail on a pruned group")

        def finish(self, *, deadline):
            assert deadline > time.monotonic()
            state.scope_finishes += 1
            if self.process is None:
                self.released = True
                return True
            if state.scope_fail:
                self.cleanup_status = "scope_cleanup_failed"
                return False
            if state.scope_unknown_after_stop:
                self.target_status = LinuxScopeTargetStatus(identity, error_code="target_status_unknown")
            elif self.target_status.exit_receipt is None:
                self.target_status = LinuxScopeTargetStatus(identity, LinuxScopeTargetExitReceipt(identity, termination_signal=9))
            state.calls.append("original_scope_empty")
            self.leader_reaped = self.process.reaped = True
            self.process.returncode = -9
            self.cleanup_status = "cgroup_empty"
            self.released = True
            return True

    monkeypatch.setattr(pipe_transport_linux_scope, "LinuxScopeProcessOwner", Scope)
    state.identity = identity
    state.transport = pipe_transport.BoundedProcessTransport(
        ("/selected/python", "-m", "selected.worker"), containment="process_tree",
        env={"SELECTED": "explicit"}, max_command_bytes=16, max_stdout_bytes=64,
        max_stderr_bytes=12, cwd="trusted-runtime-cwd")
    return state


def test_process_tree_uses_original_scope_and_distinguishes_target_guardian(scope_case):
    from screph_process.linux_scope_contracts import LinuxScopeTargetExitReceipt, LinuxScopeTargetStatus

    case = scope_case
    case.transport.send(b"activate\n")
    start(case)
    eventually(lambda: case.writes == b"activate\n")
    case.scope.target_status = LinuxScopeTargetStatus(case.identity, LinuxScopeTargetExitReceipt(case.identity, exit_code=0))
    case.transport._thread.join(1)
    state = case.transport.snapshot()
    assert state["target_status"].exit_receipt.returncode == state["target_exit_code"] == 0
    assert state["guardian_exit_code"] == state["exit_code"] == -9
    assert state["cleanup"]["complete"] and state["cleanup"]["containment_kind"] == "linux_scope"
    assert case.environment == {"SELECTED": "explicit"}
    assert case.scope_finishes == 1 and "ownership" not in case.calls and "session_signal" not in case.calls


def test_process_tree_partial_start_failure_keeps_exact_guardian_and_scope(scope_case):
    case = scope_case
    case.scope_start_fail = True
    case.transport.send(b"activate\n")
    case.transport.start()
    case.transport._thread.join(1)
    state = case.transport.snapshot()
    assert not case.writes and state["error"] == "process_transport_RuntimeError"
    assert state["cleanup"]["complete"] and case.transport._owner.scope is case.scope


def test_scope_cleanup_timeout_keeps_same_owner_for_one_explicit_retry(scope_case):
    case = scope_case
    start(case)
    case.scope_fail = True
    receipt = stop(case)
    assert not receipt["complete"] and not receipt["containment_released"]
    assert case.transport._owner.scope is case.scope and case.transport._owner.process is case.process
    assert case.scope_finishes == 1
    case.scope_fail = False
    assert case.transport.retry_cleanup(timeout=.2) is True
    assert case.scope_finishes == 2 and case.transport.snapshot()["cleanup"]["complete"]
    assert case.calls.count("scope_start") == 1


def test_opted_in_stderr_is_bounded_and_never_blocks_command_cancellation(scope_case):
    case = scope_case
    start(case)
    case.outputs[12].extend(b"discard-prefix:worker diagnostic")
    eventually(lambda: not case.outputs[12])
    assert case.transport.stderr_text() == "r diagnostic"
    assert len(case.transport._stderr) == 12
    began = time.monotonic()
    case.transport.kill()
    assert time.monotonic() - began < .05
    case.transport._thread.join(1)
    assert case.transport.snapshot()["cleanup"]["complete"]


def test_scope_stdout_flood_cannot_expand_transport_buffer(scope_case):
    case = scope_case
    start(case)
    case.outputs[11].extend(b"x" * 80)
    case.transport._thread.join(1)
    state = case.transport.snapshot()
    assert state["error"] == "process_transport_ValueError" and len(case.transport._stdout) <= 64
    assert state["cleanup"]["complete"]


def test_scope_unknown_after_own_stop_has_durable_native_witness(scope_case):
    case = scope_case
    start(case)
    case.scope_unknown_after_stop = True
    receipt = stop(case)
    snapshot = case.transport.snapshot()
    assert receipt["complete"] and snapshot["stop_requested"] is True
    assert snapshot["target_status_unobservable_after_stop"] is True
    assert snapshot["target_observed_alive_before_stop"] is True
    assert snapshot["target_exit_code"] is None and snapshot["guardian_exit_code"] == -9
    assert case.transport._owner._stop_witness is case.identity


@pytest.mark.parametrize("prior", ["target_status_unknown", "target_status_protocol_error"])
def test_scope_preexisting_unknown_never_becomes_own_stop_witness(scope_case, prior):
    from screph_process.linux_scope_contracts import LinuxScopeTargetStatus

    case = scope_case
    start(case)
    case.scope_unknown_after_stop = True
    case.scope.target_status = LinuxScopeTargetStatus(case.identity, error_code=prior)
    stop(case)
    assert case.transport.snapshot()["target_status_unobservable_after_stop"] is False
    assert case.transport.snapshot()["target_observed_alive_before_stop"] is False
    assert case.transport._owner._stop_witness is None


def test_guardian_dead_before_stop_never_receives_cancellation_allowance(scope_case):
    case = scope_case
    start(case)
    case.scope_unknown_after_stop = True
    case.guardian_dead = True
    stop(case)
    assert case.transport.snapshot()["target_status_unobservable_after_stop"] is False
    assert case.transport.snapshot()["target_observed_alive_before_stop"] is False
    assert case.transport._owner._stop_witness is None


def test_target_signal_before_stop_never_receives_an_alive_witness(scope_case):
    from screph_process.linux_scope_contracts import LinuxScopeTargetExitReceipt, LinuxScopeTargetStatus

    case = scope_case
    start(case)
    case.scope.target_status = LinuxScopeTargetStatus(
        case.identity, LinuxScopeTargetExitReceipt(case.identity, termination_signal=9))
    stop(case)
    snapshot = case.transport.snapshot()
    assert snapshot["cleanup"]["complete"] and snapshot["target_exit_code"] == -9
    assert snapshot["target_observed_alive_before_stop"] is False
    assert case.transport._owner._stop_witness is None


def test_kill_before_transport_start_does_not_spawn_scope_or_require_target_receipt(scope_case):
    case = scope_case
    case.transport.kill()
    case.transport.start()
    case.transport._thread.join(1)
    snapshot = case.transport.snapshot()
    assert "scope_start" not in case.calls and case.scope.process is None
    assert snapshot["cleanup"]["complete"] and snapshot["target_exit_code"] is None
    assert snapshot["target_status_unobservable_after_stop"] is False


@pytest.mark.skipif(sys.platform != "linux", reason="requires native Linux SID/pidfd and pipes")
@pytest.mark.parametrize("forced", [False, True])
def test_native_linux_live_worker_cleanup_includes_descendant_other_group(tmp_path, qtbot, forced):
    from screph_process import linux_session
    linux_session.require_linux_session_support()
    marker = tmp_path / "descendant.pid"
    child_program = "import signal,time;signal.signal(signal.SIGHUP,signal.SIG_IGN);signal.signal(signal.SIGTERM,signal.SIG_IGN);time.sleep(120)"
    program = (
        "import pathlib,subprocess,sys,threading\n"
        "from screen_selector.capture.application.live_worker import serve\n"
        "class Device:\n"
        " def open(self,request):\n"
        f"  child=subprocess.Popen([sys.executable,'-c',{child_program!r}],process_group=0)\n"
        f"  pathlib.Path({str(marker)!r}).write_text(str(child.pid))\n"
        " def read(self):\n"
        + ("  threading.Event().wait()\n" if forced else "  return 1,1,3,b'abc'\n")
        + " def release(self): pass\n"
        "raise SystemExit(serve(Device))\n"
    )
    host = LiveCaptureProcess(command_factory=lambda: [sys.executable, "-u", "-c", program],
                              deadlines=LiveDeadlines(stop_ms=100))
    descendant_fd = None
    try:
        host.start(LiveSourceRequest(1, "camera", 0, "auto"))
        qtbot.waitUntil(lambda: marker.exists(), timeout=10000)
        pid = int(marker.read_text())
        descendant_fd = os.pidfd_open(pid, 0)
        assert linux_session._read_identity(pid).session_id == host.snapshot()["pid"]
        qtbot.waitUntil(lambda: host.snapshot()["native_phase"] == "read", timeout=10000)
        host.stop()
        qtbot.waitUntil(lambda: host.snapshot()["process_count"] == 0, timeout=6000)
        receipt = host.snapshot()["transport_cleanup"]
        assert receipt["complete"] and receipt["process_tree_cleanup"] == "session_empty"
        assert receipt["containment_kind"] == "linux_owned_session"
        assert host.snapshot()["forced_stop"] is forced
        try:
            assert not linux_session._read_identity(pid).live
        except FileNotFoundError:
            pass
    finally:
        host.close()
        qtbot.waitUntil(lambda: host.snapshot()["process_count"] == 0, timeout=6000)
        if descendant_fd is not None:
            try:
                signal.pidfd_send_signal(descendant_fd, signal.SIGKILL)
            except ProcessLookupError:
                pass
            os.close(descendant_fd)


@pytest.mark.skipif(sys.platform != "linux", reason="requires native Linux nonblocking pipes")
def test_native_linux_nonreading_worker_cannot_block_transport_shutdown(qtbot):
    transport = pipe_transport.BoundedProcessTransport(
        [sys.executable, "-u", "-c", "import threading;threading.Event().wait()"],
        max_command_bytes=MAX_COMMAND_BYTES, max_stdout_bytes=MAX_FRAME_BYTES + MAX_HEADER_BYTES + 4)
    transport.start()
    eventually(lambda: transport.snapshot()["running"])
    try:
        # Fill the actual pipe and the bounded pending-command lane.
        deadline = time.monotonic() + 3
        while True:
            try:
                transport.send(b"x" * MAX_COMMAND_BYTES)
            except RuntimeError:
                time.sleep(.02)
                if len(transport._commands) == 2:
                    break
            assert time.monotonic() < deadline
        began = time.monotonic()
        transport.kill()
        assert time.monotonic() - began < .1
        transport._thread.join(4)
        assert not transport._thread.is_alive()
        assert transport.snapshot()["cleanup"]["complete"]
    finally:
        transport.kill()
        transport._thread.join(4)
