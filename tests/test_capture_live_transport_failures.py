"""Real contained child processes plus exact launch/cleanup failure injection."""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import threading
from types import SimpleNamespace

import psutil
import pytest
from shiboken6 import isValid

from screph_process import windows_job
from screph_process import pipe_transport
from screph_process import pipe_transport_windows
from screen_selector.capture.application.live_process import LiveCaptureProcess, LiveDeadlines
from screph_capture.live_protocol import LiveSourceRequest

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows contained transport")


@pytest.fixture
def owned_case(qtbot, monkeypatch):
    """Native Popen/Job/pipes stay real. Dispose only this test's retained handles."""
    state = SimpleNamespace(faults=set(), calls=[], roots=[], jobs=[], streams=[], settled=[])
    real_job, real_popen = windows_job.WindowsJob, subprocess.Popen
    gui_thread = threading.get_ident()

    def note(stage):
        state.calls.append((stage, threading.get_ident()))

    class Job(real_job):
        def __init__(self):
            super().__init__()
            state.jobs.append(self)

        def assign_and_resume(self, handle, pid):
            note("assignment")
            if "before_assignment" in state.faults:
                raise RuntimeError("injected before assignment")
            super().assign_and_resume(handle, pid)
            if "after_resume" in state.faults:
                raise RuntimeError("injected after resume")

        def _open_primary_thread(self, pid):
            # The real superclass has already assigned our suspended child here.
            note("assigned_before_resume")
            if "after_assignment" in state.faults:
                raise RuntimeError("injected after assignment, before resume")
            return super()._open_primary_thread(pid)

        def terminate(self, exit_code=1):
            note("job_terminate")
            if "job_terminate" in state.faults:
                raise OSError("injected job terminate failure")
            return super().terminate(exit_code)

        def close(self):
            note("job_close")
            if "job_close" in state.faults:
                raise OSError("injected job close failure")
            super().close()
            if "job_close_after" in state.faults:
                raise OSError("injected post-close failure")

    class Stream:
        def __init__(self, raw, name):
            self.raw, self.name = raw, name
            state.streams.append(self)

        def __getattr__(self, name):
            return getattr(self.raw, name)

        def close(self):
            note(self.name + "_close")
            if self.name + "_close" in state.faults:
                raise OSError("injected pipe close failure")
            self.raw.close()
            if self.name + "_close_after" in state.faults:
                raise OSError("injected post-close pipe failure")

    def popen(*args, **kwargs):
        assert kwargs["creationflags"] & windows_job.WINDOWS_CREATE_SUSPENDED
        assert kwargs["cwd"] == str(Path(__file__).resolve().parents[1])
        note("popen")
        process = real_popen(*args, **kwargs)
        original_kill, original_wait = process.kill, process.wait
        state.roots.append((process, original_kill, original_wait))
        for name in ("stdin", "stdout", "stderr"):
            setattr(process, name, Stream(getattr(process, name), name))

        def kill():
            note("root_kill")
            if "root_kill" in state.faults:
                raise OSError("injected owned root kill failure")
            return original_kill()

        def wait(timeout=None):
            note("root_reap")
            if "root_reap" in state.faults:
                raise subprocess.TimeoutExpired(process.args, timeout)
            return original_wait(timeout=timeout)

        process.kill, process.wait = kill, wait
        return process

    monkeypatch.setattr(windows_job, "WindowsJob", Job)
    monkeypatch.setattr(pipe_transport_windows.subprocess, "Popen", popen)
    host = LiveCaptureProcess(
        command_factory=lambda: [sys.executable, "-u", "-m", "application_test_lab.fixtures.live_capture_worker"],
        # The worker answers "stop" at once; the long deadline keeps a busy computer from
        # turning its own exit into a forced one.
        deadlines=LiveDeadlines(stop_ms=5000, reap_ms=3000))
    host.settled.connect(lambda: state.settled.append(host.snapshot()))
    state.host, state.gui_thread = host, gui_thread
    try:
        yield state
    finally:
        # Assertions above distinguish blocked production cleanup from success.
        # This explicit fixture disposal does NOT manufacture a settled receipt.
        if isValid(host):
            host._timer.stop()
        state.faults.clear()
        for job in state.jobs:
            real_job.terminate(job, 1)
        for process, kill, wait in state.roots:
            if process.poll() is None:
                kill()
            wait(timeout=3)
        transport = host._process
        if transport is not None:
            transport._thread.join(timeout=4)
            assert not transport._thread.is_alive()
        for stream in state.streams:
            stream.raw.close()
        for job in state.jobs:
            real_job.close(job)
        assert all(process.poll() is not None for process, _, _ in state.roots)
        assert all(stream.raw.closed for stream in state.streams)
        assert all(job._handle is None for job in state.jobs)
        host._registry.hosts.discard(host)
        if isValid(host):
            host.deleteLater()


def begin(case, qtbot):
    case.host.start(LiveSourceRequest(1, "camera", 0, "auto"))
    qtbot.waitUntil(lambda: case.host.snapshot()["latest_count"] == 1, timeout=15000)


@pytest.mark.parametrize("stage", ["before_assignment", "after_assignment", "after_resume"])
def test_assignment_failure_reaps_owned_root_without_uncontained_resume(owned_case, qtbot, stage):
    case = owned_case
    case.faults.add(stage)
    case.host.start(LiveSourceRequest(1, "camera", 0, "auto"))
    qtbot.waitUntil(lambda: bool(case.settled), timeout=10000)
    assert len(case.roots) == len(case.jobs) == 1
    process, _, _ = case.roots[0]
    qtbot.waitUntil(lambda: not psutil.pid_exists(process.pid), timeout=3000)
    receipt = case.host.snapshot()["transport_cleanup"]
    assert receipt["complete"] and receipt["root_reaped"]
    assert receipt["containment_kind"] == "windows_job"
    assert receipt["process_tree_cleanup"] == "job_terminated_and_closed"
    assert receipt["containment_released"]
    assert receipt["streams_closed"] == ("stdin", "stdout", "stderr")
    assert receipt["exit_code"] == process.returncode and not receipt["errors"]
    assert case.host.snapshot()["error"] == "process_transport_RuntimeError"
    assert case.host.snapshot()["process_count"] == 0
    stages = [name for name, _ in case.calls]
    assert stages.count("root_kill") == 1 and stages.count("root_reap") == 1
    assert stages.count("assigned_before_resume") == int(stage != "before_assignment")
    assert all(thread != case.gui_thread for _, thread in case.calls)
    case.host.close()


@pytest.mark.parametrize("stage", [
    "stdin_close", "stdout_close", "stderr_close", "stdout_close_after",
    "job_terminate", "job_close", "job_close_after", "root_reap",
])
def test_cleanup_failures_preserve_owner_and_independent_resource_outcomes(owned_case, qtbot, stage):
    case = owned_case
    begin(case, qtbot)
    transport = case.host._process
    case.faults.add(stage)
    case.host.stop()
    qtbot.waitUntil(lambda: case.host.snapshot()["phase"] == "shutdown_blocked", timeout=15000)
    state = case.host.snapshot()
    receipt = state["transport_cleanup"]
    assert not transport.snapshot()["thread_alive"]
    assert receipt is not None and not receipt["complete"]
    expected_stage = stage.removesuffix("_after")
    assert any(item.startswith(expected_stage + ":") for item in receipt["errors"])
    assert expected_stage in state["cleanup_error"]
    assert not case.settled and case.host in case.host._registry.hosts
    assert case.host._process is transport and state["process_count"] == 1
    assert receipt["root_reaped"] is (stage != "root_reap")
    if stage != "root_reap":
        assert receipt["exit_code"] == state["last_exit_code"] == 0
    for name in ("stdin", "stdout", "stderr"):
        assert (name in receipt["streams_closed"]) is (expected_stage != name + "_close")
    assert receipt["containment_kind"] == "windows_job"
    assert receipt["containment_released"] is (not stage.startswith("job_close"))
    expected_cleanup = ("job_terminate_failed" if stage == "job_terminate" else
                        "job_close_failed" if stage.startswith("job_close") else
                        "job_terminated_and_closed")
    assert receipt["process_tree_cleanup"] == expected_cleanup
    assert (transport._owner.job is not None) is stage.startswith("job_close")
    with pytest.raises(RuntimeError, match="closed or shutdown is blocked"):
        case.host.start(LiveSourceRequest(2, "camera", 0, "auto"))
    calls = list(case.calls)
    for _ in range(5):
        case.host.close()
        case.host._tick()
        case.host._kill()
    assert case.calls == calls  # No hidden cleanup retries after terminal failure.
    assert not case.settled and case.host.snapshot()["phase"] == "shutdown_blocked"


def test_multiple_cleanup_failures_do_not_skip_other_resources(owned_case, qtbot):
    case = owned_case
    begin(case, qtbot)
    case.faults.update({"stdin_close", "job_terminate", "job_close"})
    case.host.stop()
    qtbot.waitUntil(lambda: case.host.snapshot()["phase"] == "shutdown_blocked", timeout=15000)
    receipt = case.host.snapshot()["transport_cleanup"]
    assert receipt["root_reaped"] and receipt["exit_code"] == 0
    assert receipt["streams_closed"] == ("stdout", "stderr")
    assert {item.split(":")[0] for item in receipt["errors"]} == {"stdin_close", "job_terminate", "job_close"}
    assert not case.settled and case.host._process._owner.job is case.jobs[0]


def test_failed_unassigned_root_kill_is_bounded_and_retains_ownership(owned_case, qtbot):
    case = owned_case
    case.faults.update({"before_assignment", "root_kill"})
    case.host.start(LiveSourceRequest(1, "camera", 0, "auto"))
    # The host may give up on the exit before the transport ends its own bounded wait, and the
    # receipt of the transport thread is visible before the host has handled it.
    qtbot.waitUntil(lambda: case.host.snapshot()["phase"] == "shutdown_blocked"
                    and case.host.snapshot()["transport_cleanup"] is not None, timeout=15000)
    receipt = case.host.snapshot()["transport_cleanup"]
    process, _, _ = case.roots[0]
    assert process.poll() is None  # Test finalizer kills exactly this still-suspended root.
    assert not receipt["root_reaped"] and receipt["exit_code"] is None
    assert {item.split(":")[0] for item in receipt["errors"]} == {"root_kill", "root_reap"}
    assert [stage for stage, _ in case.calls].count("root_kill") == 1
    assert not case.settled and case.host._process._owner.process is process


def test_thread_return_without_cleanup_receipt_never_settles(owned_case, qtbot, monkeypatch):
    monkeypatch.setattr(pipe_transport.BoundedProcessTransport, "_run", lambda self: None)
    case = owned_case
    case.host.start(LiveSourceRequest(1, "camera", 0, "auto"))
    qtbot.waitUntil(lambda: case.host.snapshot()["phase"] == "shutdown_blocked")
    assert case.host.snapshot()["transport_cleanup"] is None
    assert case.host.snapshot()["cleanup_error"] == "live_transport_cleanup_unconfirmed"
    assert not case.settled and not case.roots and not case.jobs


def test_thread_start_failure_acknowledges_no_os_resources(owned_case, qtbot, monkeypatch):
    original = threading.Thread.start

    def fail_start(thread):
        if thread.name == "process-pipe-transport":
            raise RuntimeError("injected thread start failure")
        return original(thread)

    monkeypatch.setattr(threading.Thread, "start", fail_start)
    case = owned_case
    case.host.start(LiveSourceRequest(1, "camera", 0, "auto"))
    qtbot.waitUntil(lambda: bool(case.settled))
    assert not case.roots and not case.jobs
    assert case.host.snapshot()["transport_cleanup"]["complete"]
    assert case.host.snapshot()["process_count"] == 0
