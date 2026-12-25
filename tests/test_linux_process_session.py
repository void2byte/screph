"""Owned-session regressions; real kernel checks run only on Linux."""
from __future__ import annotations

import hashlib
import io
import json
import os
import signal
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from runtime.process_host import (
    ControlledProcessHost, ProcessLaunchError, ProcessLaunchSpec, ProcessProtocolMode,
    ProcessSubjectRef, ProcessTerminalState,
)
from runtime.process_host import host
from screph_process import linux_session


def _stat(proc, pid, sid, *, start=100, state="S", comm="shell (job) ) name", pgrp=None):
    folder = proc / str(pid)
    folder.mkdir(exist_ok=True)
    fields = ["0"] * 50
    fields[0], fields[2], fields[3], fields[19] = state, str(pgrp or pid), str(sid), str(start)
    (folder / "stat").write_text(f"{pid} ({comm}) " + " ".join(fields), encoding="utf-8")


@pytest.fixture
def proc_kernel(monkeypatch, tmp_path):
    proc = tmp_path / "proc"
    proc.mkdir()
    _stat(proc, 314, 314, state="Z")
    _stat(proc, 999, 999)
    signals, closed, waits = [], [], []
    real_path = Path
    monkeypatch.setattr(linux_session, "Path", lambda value: proc if value == "/proc" else real_path(value))

    def waitid(kind, pid, flags):
        waits.append((kind, pid, flags))
        if pid == 999:
            raise ChildProcessError("current process is not a child")
        return SimpleNamespace(si_pid=pid)

    kernel = SimpleNamespace(
        pidfd_open=lambda pid, flags: pid + 10000,
        waitid=waitid, P_PID=1, WEXITED=2, WNOHANG=4, WNOWAIT=8,
        close=closed.append, getpid=lambda: 999,
    )
    monkeypatch.setattr(linux_session, "os", kernel)
    monkeypatch.setattr(linux_session, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(linux_session, "signal", SimpleNamespace(
        SIGKILL=9, pidfd_send_signal=lambda fd, signum: signals.append((fd - 10000, signum)),
        SIGCHLD=17, SIG_IGN=1, getsignal=lambda signum: 0,
    ))
    return SimpleNamespace(proc=proc, kernel=kernel, signals=signals, closed=closed, waits=waits)


def _spec(script, *, protocol=ProcessProtocolMode.RAW, grace=.1):
    digest = "sha256:" + hashlib.sha256(script.read_bytes()).hexdigest()
    return ProcessLaunchSpec(
        launch_id="linux-session-regression", executable=str(Path(sys.executable).resolve()),
        argv=("-I", "-u", str(script.resolve())), cwd=str(script.parent.resolve()),
        subject=ProcessSubjectRef("test-script", digest, str(script.resolve()), digest),
        protocol_mode=protocol, stop_grace_seconds=grace, linux_session_containment=True,
    )


def test_proc_identity_handles_nested_closing_parentheses(proc_kernel):
    identity = linux_session._read_identity(314)
    assert (identity.pid, identity.session_id, identity.start_ticks, identity.live) == (314, 314, 100, False)


def test_readiness_checks_kernel_pidfd_and_wnowait(proc_kernel):
    linux_session.require_linux_session_support()
    assert proc_kernel.signals == [(999, 0)]
    assert proc_kernel.waits == [(1, 999, 2 | 4 | 8)]
    assert proc_kernel.closed == [10999]


@pytest.mark.parametrize("failure", ["platform", "api", "kernel", "sigchld"])
def test_unavailable_containment_rejected_before_process_spawn(monkeypatch, tmp_path, proc_kernel, failure):
    script = tmp_path / "never.py"
    script.write_text("raise AssertionError('must not run')", encoding="utf-8")
    if failure == "platform":
        monkeypatch.setattr(linux_session, "sys", SimpleNamespace(platform="darwin"))
    elif failure == "api":
        del proc_kernel.kernel.pidfd_open
    elif failure == "sigchld":
        monkeypatch.setattr(linux_session.signal, "getsignal", lambda signum: linux_session.signal.SIG_IGN)
    else:
        def unavailable(pid, flags):
            raise OSError("pidfd blocked by kernel policy")
        proc_kernel.kernel.pidfd_open = unavailable
    monkeypatch.setattr(host.subprocess, "Popen", lambda *args, **kwargs: pytest.fail("spawn preceded capability gate"))
    with pytest.raises(ProcessLaunchError, match="Linux|pidfd"):
        ControlledProcessHost().start(_spec(script))


def test_session_cleans_other_job_groups_and_excludes_foreign_sessions(proc_kernel):
    _stat(proc_kernel.proc, 271, 314, pgrp=271)
    _stat(proc_kernel.proc, 272, 314, pgrp=270, state="Z")
    _stat(proc_kernel.proc, 400, 400)
    owner = linux_session.LinuxOwnedSession(314)
    original_signal = linux_session.signal.pidfd_send_signal

    def terminate(fd, signum):
        original_signal(fd, signum)
        _stat(proc_kernel.proc, fd - 10000, 314, state="Z")

    linux_session.signal.pidfd_send_signal = terminate
    try:
        assert owner.cleanup() == ("session_empty", "")
        assert proc_kernel.signals == [(271, 9)]
        assert all(flags & proc_kernel.kernel.WNOWAIT for _kind, _pid, flags in proc_kernel.waits)
    finally:
        owner.close()


def test_reused_leader_identity_blocks_every_signal(proc_kernel):
    _stat(proc_kernel.proc, 271, 314)
    owner = linux_session.LinuxOwnedSession(314)
    _stat(proc_kernel.proc, 314, 314, start=200, state="Z")
    try:
        outcome, error = owner.cleanup()
        assert outcome == "session_cleanup_failed"
        assert "identity changed" in error
        assert proc_kernel.signals == []
    finally:
        owner.close()


@pytest.mark.parametrize("hidden_sid", [400, 314, "denied", "gone"])
def test_hidepid_skips_only_proven_foreign_or_gone_processes(proc_kernel, monkeypatch, hidden_sid):
    _stat(proc_kernel.proc, 271, 314, pgrp=271)
    _stat(proc_kernel.proc, 400, 400)
    owner = linux_session.LinuxOwnedSession(314)
    read = linux_session._read_identity
    send_signal = linux_session.signal.pidfd_send_signal

    def read_visible(pid):
        if pid == 400:
            raise PermissionError("procfs hidepid denied stat")
        return read(pid)

    def getsid(pid):
        assert pid == 400
        if hidden_sid == "denied":
            raise PermissionError("session cannot be determined")
        if hidden_sid == "gone":
            raise ProcessLookupError("process disappeared")
        return hidden_sid

    def terminate(fd, signum):
        send_signal(fd, signum)
        _stat(proc_kernel.proc, fd - 10000, 314, state="Z")

    monkeypatch.setattr(linux_session, "_read_identity", read_visible)
    monkeypatch.setattr(proc_kernel.kernel, "getsid", getsid, raising=False)
    monkeypatch.setattr(linux_session.signal, "pidfd_send_signal", terminate)
    try:
        outcome, error = owner.cleanup(timeout=0)
        if hidden_sid in (400, "gone"):
            assert (outcome, error) == ("session_empty", "")
            assert proc_kernel.signals == [(271, 9)]
        else:
            assert outcome == "session_cleanup_failed"
            assert "PermissionError" in error
            assert proc_kernel.signals == []
    finally:
        owner.close()


def test_recycled_member_pid_never_grants_signal_authority(proc_kernel):
    _stat(proc_kernel.proc, 271, 314)
    owner = linux_session.LinuxOwnedSession(314)
    original = linux_session._read_identity(271)
    _stat(proc_kernel.proc, 271, 400, start=200)
    try:
        owner._kill_member(original)
        assert proc_kernel.signals == []
        assert 10271 in proc_kernel.closed
    finally:
        owner.close()


def test_unexpected_foreign_reap_reports_cleanup_failure(proc_kernel):
    owner = linux_session.LinuxOwnedSession(314)

    def reaped(kind, pid, flags):
        raise ChildProcessError("foreign wait consumed the child")

    proc_kernel.kernel.waitid = reaped
    try:
        assert owner.has_exited()
        outcome, error = owner.cleanup()
        assert outcome == "session_cleanup_failed"
        assert "reaped outside containment" in error
        assert not proc_kernel.signals
    finally:
        owner.close()


def test_live_survivor_is_cleanup_failure(proc_kernel):
    _stat(proc_kernel.proc, 271, 314)
    owner = linux_session.LinuxOwnedSession(314)
    try:
        outcome, error = owner.cleanup(timeout=0)
        assert outcome == "session_cleanup_failed"
        assert "live Linux session members remain: 271" in error
    finally:
        owner.close()


@pytest.mark.parametrize("cleanup_failed", [False, True])
def test_host_cleans_before_the_only_reap_and_never_polls(monkeypatch, tmp_path, cleanup_failed):
    script = tmp_path / "fake.py"
    script.write_text("# controlled fake", encoding="utf-8")
    order = []
    frames = [
        {"protocol": "screph.process.v1", "type": "ready", "payload": {}},
        {"protocol": "screph.process.v1", "type": "terminal", "payload": {"status": "succeeded", "summary": "done", "result": {}}},
    ]

    class Process:
        pid = 314
        stdin = None
        stdout = io.BytesIO(("\n".join(json.dumps(frame) for frame in frames) + "\n").encode())
        stderr = io.BytesIO()

        def poll(self):
            pytest.fail("Popen.poll would release the owned PID before cleanup")

        def wait(self):
            assert order == ["cleanup"]
            order.append("reap")
            return 0

    class Owner:
        def has_exited(self):
            return True

        def cleanup(self):
            order.append("cleanup")
            return ("session_cleanup_failed", "survivor") if cleanup_failed else ("session_empty", "")

        def close(self):
            order.append("close")

    monkeypatch.setattr(host, "sys", SimpleNamespace(platform="linux"))
    session = host.ControlledProcessSession(
        _spec(script, protocol=ProcessProtocolMode.NDJSON_V1), Process(), windows_job=None,
        linux_session=Owner(), on_output=None, on_protocol_event=None, on_terminal=None,
    )
    receipt = session.wait(5)
    assert order == ["cleanup", "reap", "close"]
    assert receipt.state is (ProcessTerminalState.FAILED if cleanup_failed else ProcessTerminalState.COMPLETED)
    assert receipt.containment == "linux_owned_session"
    assert not session.is_running
    assert not session.request_stop()
    assert not session.send_control({"kind": "input", "text": "late"})
    session._force_terminate()


@pytest.mark.skipif(sys.platform != "linux", reason="requires a native Linux kernel")
@pytest.mark.parametrize("forced", [False, True])
def test_native_linux_cleanup_owns_other_groups_after_worker_exit(tmp_path, forced):
    import time

    linux_session.require_linux_session_support()
    marker = tmp_path / "child.pid"
    script = tmp_path / "leader.py"
    child_program = "import signal,time;signal.signal(signal.SIGHUP,signal.SIG_IGN);signal.signal(signal.SIGTERM,signal.SIG_IGN);time.sleep(120)"
    script.write_text(
        "import os,pathlib,signal,subprocess,sys,time\n"
        "signal.signal(signal.SIGTERM,signal.SIG_IGN)\n"
        f"child=subprocess.Popen([sys.executable,'-c',{child_program!r}],process_group=0)\n"
        f"pathlib.Path({str(marker)!r}).write_text(str(child.pid))\n"
        + ("time.sleep(120)\n" if forced else "time.sleep(.1)\n"), encoding="utf-8",
    )
    session = ControlledProcessHost().start(_spec(script))
    child_fd = None
    try:
        deadline = time.monotonic() + 5
        while not marker.exists() and time.monotonic() < deadline:
            time.sleep(.01)
        assert marker.exists()
        pid = int(marker.read_text())
        child_fd = os.pidfd_open(pid, 0)
        if forced:
            assert linux_session._read_identity(pid).session_id == session.pid
            session.request_stop("force containment regression")
        receipt = session.wait(10)
        assert receipt.containment == "linux_owned_session"
        assert receipt.process_tree_cleanup == "session_empty"
        assert receipt.process_tree_cleanup_error == ""
        assert receipt.state is (ProcessTerminalState.CANCELLED if forced else ProcessTerminalState.COMPLETED)
        assert receipt.forced_termination is forced
        try:
            assert not linux_session._read_identity(pid).live
        except FileNotFoundError:
            pass
    finally:
        session.stop("test cleanup")
        if child_fd is not None:
            try:
                signal.pidfd_send_signal(child_fd, signal.SIGKILL)
            except ProcessLookupError:
                pass
            os.close(child_fd)
