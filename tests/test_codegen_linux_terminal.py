"""Linux terminal contracts plus conditional, real PTY integration."""
from __future__ import annotations

import builtins
import errno
import importlib
import json
import os
import shutil
import signal
import struct
import sys
import threading
import time
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

from ide_interaction.codegen.terminal import linux_pty, session as session_module, worker
from ide_interaction.codegen.terminal.session import ShellProfile, TerminalSession
from screph_process import linux_session


@pytest.fixture
def pty_kernel(monkeypatch):
    writes, sizes, closed, spawned, signals, foreground = [], [], [], [], [], []
    fcntl = ModuleType("fcntl")
    fcntl.ioctl = lambda fd, operation, value: sizes.append((fd, operation, value))
    termios = ModuleType("termios")
    termios.TIOCSCTTY, termios.TIOCSWINSZ = 1, 2
    monkeypatch.setitem(sys.modules, "fcntl", fcntl)
    monkeypatch.setitem(sys.modules, "termios", termios)

    def write(fd, data):
        writes.append(bytes(data))
        return len(data)

    kernel = SimpleNamespace(
        getpid=lambda: 314, getsid=lambda pid: 314, getpgrp=lambda: 314,
        openpty=lambda: (11, 12), set_blocking=lambda fd, enabled: None,
        tcsetpgrp=lambda fd, group: foreground.append((fd, group)),
        close=closed.append, write=write,
        read=lambda fd, maximum: b"",
    )
    monkeypatch.setattr(linux_pty, "os", kernel)
    monkeypatch.setattr(linux_pty, "threading", SimpleNamespace(active_count=lambda: 1))
    monkeypatch.setattr(linux_pty, "signal", SimpleNamespace(
        SIGHUP=1, SIGTTOU=22, SIG_IGN=1, SIG_DFL=0,
        signal=lambda signum, handler: signals.append((signum, handler)),
    ))

    def popen(argv, **kwargs):
        spawned.append((argv, kwargs))
        kernel.getpgrp = lambda: 271
        kwargs["preexec_fn"]()
        kernel.getpgrp = lambda: 314
        return SimpleNamespace(pid=271, poll=lambda: None)

    monkeypatch.setattr(linux_pty, "subprocess", SimpleNamespace(Popen=popen))
    return SimpleNamespace(kernel=kernel, writes=writes, sizes=sizes, closed=closed,
                           spawned=spawned, signals=signals, foreground=foreground)


def test_linux_backend_keeps_shell_in_owned_session_and_sets_foreground(pty_kernel):
    backend = linux_pty.LinuxPty(80, 24)
    try:
        assert backend.spawn("/bin/bash", args=("--noprofile", "--norc", "-i"), cwd="/workspace")
        argv, kwargs = pty_kernel.spawned[0]
        assert argv == ["/bin/bash", "--noprofile", "--norc", "-i"]
        assert kwargs["process_group"] == 0
        assert not kwargs.get("start_new_session", False)
        assert (kwargs["stdin"], kwargs["stdout"], kwargs["stderr"]) == (12, 12, 12)
        assert pty_kernel.foreground == [(12, 271)]
        assert (12, 1, 0) in pty_kernel.sizes
        assert pty_kernel.signals[-1] == (1, 0)  # Shell does not inherit ignored SIGHUP.
        backend.set_size(100, 30)
        assert struct.unpack("HHHH", pty_kernel.sizes[-1][2]) == (30, 100, 0, 0)
    finally:
        backend.close()
    assert pty_kernel.closed == [12, 11]


def test_linux_backend_rejects_detached_or_threaded_worker(pty_kernel):
    backend = linux_pty.LinuxPty(80, 24)
    pty_kernel.kernel.getsid = lambda pid: 10
    with pytest.raises(RuntimeError, match="host-owned session leader"):
        backend.spawn("/bin/bash", args=("-i",), cwd="/workspace")
    pty_kernel.kernel.getsid = lambda pid: 314
    linux_pty.threading.active_count = lambda: 2
    with pytest.raises(RuntimeError, match="before the worker control thread"):
        backend.spawn("/bin/bash", args=("-i",), cwd="/workspace")
    assert not pty_kernel.spawned


def test_linux_backend_decodes_split_utf8_and_pty_eof(pty_kernel):
    backend = linux_pty.LinuxPty(80, 24)
    backend._master = 11
    chunks = iter([b"\xe4\xb8", b"\xad\xd0", OSError(errno.EIO, "slave closed")])

    def read(fd, maximum):
        value = next(chunks)
        if isinstance(value, Exception):
            raise value
        return value

    pty_kernel.kernel.read = read
    try:
        assert backend.read() == ""
        assert backend.read() == "中"
        assert backend.read() == "\ufffd"
        assert backend.read() == ""
    finally:
        backend.close()


def test_linux_backend_preserves_partial_utf8_input_without_blocking(pty_kernel):
    backend = linux_pty.LinuxPty(80, 24)
    backend._master = 11
    results = iter([2, BlockingIOError(), 100])
    accepted = bytearray()

    def write(fd, data):
        result = next(results)
        if isinstance(result, Exception):
            raise result
        count = min(result, len(data))
        accepted.extend(data[:count])
        return count

    pty_kernel.kernel.write = write
    try:
        backend.write("Привет-中")
        assert backend._input
        backend.flush_input()
        assert bytes(accepted) == "Привет-中".encode("utf-8")
        assert not backend._input
    finally:
        backend.close()


def test_linux_backend_pending_input_is_bounded_and_atomic(pty_kernel, monkeypatch):
    backend = linux_pty.LinuxPty(80, 24)
    backend._master = 11
    monkeypatch.setattr(linux_pty, "MAX_PENDING_INPUT_BYTES", 4)

    def blocked(fd, data):
        raise BlockingIOError()

    pty_kernel.kernel.write = blocked
    try:
        backend.write("abcd")
        with pytest.raises(BufferError):
            backend.write("中")
        assert backend._input == b"abcd"
    finally:
        backend.close()


def test_windows_imports_do_not_load_posix_only_modules(monkeypatch):
    original = builtins.__import__

    def guarded(name, *args, **kwargs):
        if name in {"fcntl", "termios"}:
            raise AssertionError("Windows terminal import loaded a POSIX-only module")
        return original(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", guarded)
    importlib.reload(linux_pty)
    importlib.reload(worker)


def test_linux_readiness_and_profiles_never_probe_winpty(monkeypatch, tmp_path):
    bash = tmp_path / "bash"
    bash.write_text("shell", encoding="utf-8")
    monkeypatch.setattr(session_module, "os", SimpleNamespace(name="posix", openpty=lambda: None))
    monkeypatch.setattr(session_module, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(session_module.shutil, "which", lambda name: str(bash) if name == "bash" else None)
    probes = []
    monkeypatch.setattr(session_module.importlib.util, "find_spec", lambda name: probes.append(name) or object())
    monkeypatch.setattr(linux_session, "require_linux_session_support", lambda: None)
    assert session_module.readiness_error() == ""
    assert probes == ["fcntl", "termios"]
    assert session_module.shell_profiles() == (ShellProfile("bash", "Bash", str(bash.resolve()), ("-i",)),)
    monkeypatch.setattr(session_module.shutil, "which", lambda name: None)
    assert "No supported terminal shell" in session_module.readiness_error()


def test_linux_readiness_exposes_unavailable_containment(monkeypatch):
    monkeypatch.setattr(session_module, "os", SimpleNamespace(name="posix", openpty=lambda: None))
    monkeypatch.setattr(session_module, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(session_module.importlib.util, "find_spec", lambda name: object())

    def unavailable():
        raise linux_session.LinuxSessionError("pidfd is unavailable")

    monkeypatch.setattr(linux_session, "require_linux_session_support", unavailable)
    assert session_module.readiness_error() == "pidfd is unavailable"


def test_linux_session_activation_precedes_input_and_cleanup_failure_reaches_owner(monkeypatch, tmp_path):
    emitted, controls, specs = [], [], []
    executable = sys.executable
    monkeypatch.setattr(session_module, "sys", SimpleNamespace(platform="linux", executable=executable))
    monkeypatch.setattr(session_module, "readiness_error", lambda: "")
    monkeypatch.setattr(session_module, "is_packaged_runtime", lambda **kwargs: False)
    receipt = SimpleNamespace(
        state=SimpleNamespace(value="failed"), protocol_result={},
        process_tree_cleanup_error="live Linux session members remain: 271",
        protocol_terminal_summary="shell exited", protocol_error="", stderr_tail="",
    )
    process = SimpleNamespace(send_control=lambda payload: controls.append(payload) or True, wait=lambda: receipt)

    def start(spec, **kwargs):
        specs.append(spec)
        return process

    monkeypatch.setattr(session_module, "ControlledProcessHost", lambda: SimpleNamespace(start=start))
    session = TerminalSession(tmp_path, ShellProfile("bash", "Bash", executable, ("-i",)), on_event=emitted.append)
    assert session.write("queued-Привет\r")
    session.start()
    assert session.wait(5) is receipt
    assert specs[0].linux_session_containment
    assert controls == [{"kind": "activate"}, {"kind": "input", "text": "queued-Привет\r"}]
    assert emitted[-1].state == "failed"
    assert emitted[-1].text == "live Linux session members remain: 271"


def test_worker_activation_requires_owner_control_and_accepts_early_stop(monkeypatch):
    def activation(raw):
        chunks = iter(raw.encode("utf-8"))
        monkeypatch.setattr(worker, "os", SimpleNamespace(read=lambda fd, count: bytes([next(chunks)])))
        monkeypatch.setattr(worker, "sys", SimpleNamespace(stdin=SimpleNamespace(fileno=lambda: 0)))
        return worker.wait_for_linux_activation()

    assert activation('{"protocol":"screph.process.v1","type":"control","payload":{"kind":"activate"}}\n')
    assert not activation('{"protocol":"screph.process.v1","type":"stop"}\n')
    with pytest.raises(ValueError, match="requires host activation"):
        activation('{"protocol":"screph.process.v1","type":"control","payload":{"kind":"input","text":"bad"}}\n')


@pytest.mark.parametrize("control", [b'{"protocol":"screph.process.v1","type":"stop"}\n', b""])
def test_worker_stop_before_activation_never_creates_a_shell(monkeypatch, tmp_path, control):
    config = tmp_path / "terminal.json"
    config.write_text(json.dumps({
        "cols": 80, "rows": 24, "executable": sys.executable,
        "args": ["-i"], "cwd": str(tmp_path),
    }), encoding="utf-8")
    chunks = iter(bytes([byte]) for byte in control)
    monkeypatch.setattr(worker, "os", SimpleNamespace(name="posix", access=lambda *args: True,
                                                      X_OK=1, read=lambda fd, count: next(chunks, b"")))
    stream = SimpleNamespace(reconfigure=lambda **kwargs: None, fileno=lambda: 0)
    monkeypatch.setattr(worker, "sys", SimpleNamespace(platform="linux", stdout=stream, stderr=stream, stdin=stream))
    emitted = []
    monkeypatch.setattr(worker, "emit", lambda kind, payload: emitted.append((kind, payload)))
    monkeypatch.setattr(linux_pty, "LinuxPty", lambda *args: pytest.fail("shell created before owner activation"))
    assert worker.main(str(config)) == 0
    assert [kind for kind, _payload in emitted] == ["ready", "terminal"]
    assert emitted[-1][1]["status"] == "cancelled"


def _until(predicate, timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(.02)
    raise AssertionError("Linux terminal condition did not become true")


def _native_session(tmp_path, name="bash"):
    executable = shutil.which(name)
    if not executable:
        pytest.skip(f"explicit {name} shell is not installed")
    started, events, output, holder = threading.Event(), [], [], {}

    def receive(event):
        events.append(event)
        if event.kind == "output":
            output.append(event.text)
            if "\x1b[6n" in event.text:
                holder["session"].write("\x1b[1;1R")
            holder["session"].acknowledge(len(event.text.encode("utf-8")))
        if event.state == "running":
            started.set()

    args = ("--noprofile", "--norc", "-i") if name == "bash" else ("-i",)
    session = TerminalSession(tmp_path, ShellProfile(name, name, executable, args), on_event=receive)
    holder["session"] = session
    session.start()
    return session, started, events, output


@pytest.mark.skipif(sys.platform != "linux", reason="requires a native Linux PTY")
@pytest.mark.parametrize("shell", ["bash", "sh"])
def test_native_linux_input_resize_unicode_final_output_and_exit(tmp_path, shell):
    session, started, events, output = _native_session(tmp_path, shell)
    try:
        assert started.wait(10), events
        assert session.resize(100, 30)
        assert session.write("stty size\r")
        _until(lambda: "30 100" in "".join(output))
        assert session.write("printf '\\125\\116\\111\\103\\117\\104\\105-Привет-终端\\n'\r")
        _until(lambda: "UNICODE-Привет-终端" in "".join(output))
        assert session.write("printf '\\114\\101\\123\\124-\\117\\125\\124\\120\\125\\124\\n'; exit 7\r")
        receipt = session.wait(10)
        assert "LAST-OUTPUT" in "".join(output)
        assert receipt.protocol_result["exit_code"] == 7
        assert receipt.containment == "linux_owned_session"
        assert receipt.process_tree_cleanup == "session_empty"
        assert events[-1].state == "exited"
        assert events[-1].exit_code == 7
        assert not session.write("late\r")
    finally:
        session.close()
        session.wait(10)


@pytest.mark.skipif(sys.platform != "linux", reason="requires a native Linux PTY")
@pytest.mark.parametrize("orderly", [False, True])
def test_native_linux_ctrl_c_and_background_job_cleanup(tmp_path, orderly):
    child_script = tmp_path / "background.py"
    marker = tmp_path / "child.pid"
    child_script.write_text(
        "import os,pathlib,signal,time\n"
        "signal.signal(signal.SIGHUP,signal.SIG_IGN)\n"
        "signal.signal(signal.SIGTERM,signal.SIG_IGN)\n"
        f"pathlib.Path({str(marker)!r}).write_text(str(os.getpid()))\n"
        "time.sleep(120)\n", encoding="utf-8",
    )
    session, started, events, output = _native_session(tmp_path)
    child_fd = None
    try:
        import shlex

        assert started.wait(10), events
        session.write("sleep 120\r")
        # Let the shell hand its foreground group to the job before Ctrl+C.
        time.sleep(.1)
        session.write("\x03")
        session.write("printf '\\101\\106\\124\\105\\122-CTRL-C\\n'\r")
        _until(lambda: "AFTER-CTRL-C" in "".join(output))
        session.write(shlex.join([sys.executable, str(child_script)]) + " &\r")
        _until(lambda: marker.exists() and bool(marker.read_text()))
        pid = int(marker.read_text())
        child_fd = os.pidfd_open(pid, 0)
        identity = linux_session._read_identity(pid)
        assert identity.live
        if orderly:
            session.write("exit 0\r")
        else:
            before = time.monotonic()
            session.close()
            assert time.monotonic() - before < .5
        receipt = session.wait(10)
        assert receipt.process_tree_cleanup == "session_empty"
        try:
            assert not linux_session._read_identity(pid).live
        except FileNotFoundError:
            pass
    finally:
        session.close()
        session.wait(10)
        if child_fd is not None:
            try:
                signal.pidfd_send_signal(child_fd, signal.SIGKILL)
            except ProcessLookupError:
                pass
            os.close(child_fd)
