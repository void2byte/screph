"""The private activation boundary must precede every native target spawn."""
import array
import errno
import io
import os
from pathlib import Path
import shutil
import subprocess
import sys
import textwrap
from types import SimpleNamespace

import pytest

from screph_process import linux_scope_contracts as scope_contracts

from screph_process import linux_scope, linux_scope_worker as worker


@pytest.mark.parametrize("entry", ["main.py", "pro_agent_main.py"])
def test_entry_dispatches_supervisor_before_application_imports(entry):
    root = Path(__file__).resolve().parents[1]
    code = textwrap.dedent('''
        import importlib.abc
        import runpy
        import sys
        import types

        entry = sys.argv[1]
        class NoApplicationBootstrap(importlib.abc.MetaPathFinder):
            def find_spec(self, fullname, path=None, target=None):
                if fullname.split('.')[0] in {'PySide6', 'gui', 'auth', 'auth_core', 'llm'}:
                    raise AssertionError('Supervisor entered application bootstrap: ' + fullname)
        sys.meta_path.insert(0, NoApplicationBootstrap())
        helper = types.ModuleType('screph_process.linux_scope_worker')
        def main(arguments):
            assert arguments == ['3', '4', '--', '/selected/codex', 'app-server']
            return 19
        helper.main = main
        sys.modules[helper.__name__] = helper
        sys.platform = 'linux'
        sys.argv = [entry, '--internal-linux-process-supervisor', '3', '4', '--', '/selected/codex', 'app-server']
        runpy.run_path(entry, run_name='__main__')
    ''')
    result = subprocess.run([sys.executable, "-c", code, str(root / entry)], cwd=root,
                            capture_output=True, text=True, timeout=20)
    assert result.returncode == 19, result.stdout + result.stderr


def test_installed_helper_uses_isolated_sibling_without_desktop_or_runtime(tmp_path):
    root = Path(__file__).resolve().parents[1]
    installed = tmp_path / "managed" / "lib" / "python3.12" / "site-packages"
    package = installed / "screph_process"
    package.mkdir(parents=True)
    for name in ("__init__.py", "linux_session.py", "linux_scope.py",
                 "linux_scope_contracts.py", "linux_scope_recovery.py",
                 "linux_scope_bus.py", "linux_scope_worker.py"):
        shutil.copyfile(root / "screph_process" / name, package / name)
    elsewhere = tmp_path / "unrelated-cwd"
    elsewhere.mkdir()
    poison = tmp_path / "ambient-pythonpath"
    poison.mkdir()
    marker = tmp_path / "ambient-loaded"
    (poison / "sitecustomize.py").write_text(
        f"from pathlib import Path\nPath({str(marker)!r}).write_text('loaded')\n",
        encoding="utf-8",
    )
    code = textwrap.dedent('''
        import importlib.abc
        import os
        from pathlib import Path
        import runpy
        import subprocess
        import sys

        assert sys.flags.isolated and sys.flags.ignore_environment
        installed, elsewhere = map(Path, sys.argv[1:3])
        assert not (installed / "main.py").exists()
        forbidden = {"runtime", "PySide6", "PySide2", "PyQt6", "PyQt5",
                     "gui", "auth", "auth_core", "llm"}
        class NoDesktopOrRuntime(importlib.abc.MetaPathFinder):
            def find_spec(self, fullname, path=None, target=None):
                if fullname.split('.')[0] in forbidden:
                    raise AssertionError("Neutral ownership imported " + fullname)
        sys.meta_path.insert(0, NoDesktopOrRuntime())
        sys.path.insert(0, str(installed))
        import screph_process
        assert not any(name.startswith("screph_process.") for name in sys.modules)
        from screph_process import linux_scope, linux_scope_worker
        assert linux_scope.LinuxScopeProcessOwner().process is None
        assert not any(name.split('.')[0] in forbidden for name in sys.modules)
        helper = installed / "screph_process" / "linux_scope_worker.py"
        command = linux_scope._supervisor_command(
            0, 0, [sys.executable, "-c", "raise AssertionError('target must remain gated')"])
        assert command[:4] == [sys.executable, "-I", "-u", str(helper)]
        assert command[4:7] == ["0", "0", "--"]
        # Invalid inherited descriptors end before any native scope or target.
        result = subprocess.run(command, cwd=elsewhere, input=b"",
                                capture_output=True, timeout=10)
        assert result.returncode == 125, result.stdout + result.stderr
        # Exercise the same installed helper with project/Qt imports forbidden.
        sys.argv = command[3:]
        runpy.run_path(str(helper), run_name="__main__")
    ''')
    result = subprocess.run(
        [sys.executable, "-I", "-u", "-c", code, str(installed), str(elsewhere)],
        cwd=elsewhere, text=True, capture_output=True, timeout=20,
        env={**os.environ, "PYTHONPATH": str(poison)},
    )
    assert result.returncode == 125, result.stdout + result.stderr
    assert not marker.exists()


@pytest.mark.parametrize("mode", ["frozen", "compiled"])
def test_packaged_helper_keeps_early_executable_dispatch(monkeypatch, tmp_path, mode):
    monkeypatch.setattr(linux_scope, "sys", SimpleNamespace(
        executable="/packaged/Screph", frozen=mode == "frozen"))
    monkeypatch.setattr(linux_scope, "__file__", str(tmp_path / "absent" / "linux_scope.py"))
    if mode == "compiled":
        monkeypatch.setattr(linux_scope, "__compiled__", True, raising=False)
    assert linux_scope._supervisor_command(17, 23, ["/selected/codex", "app-server"]) == [
        "/packaged/Screph", "--internal-linux-process-supervisor", "17", "23", "--",
        "/selected/codex", "app-server",
    ]


def test_missing_sibling_helper_has_no_desktop_fallback(monkeypatch, tmp_path):
    monkeypatch.setattr(linux_scope, "__file__", str(tmp_path / "linux_scope.py"))
    (tmp_path / "main.py").write_text("raise AssertionError('desktop fallback')", encoding="utf-8")
    with pytest.raises(linux_scope.LinuxScopeError) as error:
        linux_scope._supervisor_command(17, 23, ["/selected/codex"])
    assert error.value.code == "supervisor_entry_unavailable"


class Selector:
    ready = []
    batches = []

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def register(self, *_):
        pass

    def select(self, timeout=None):
        if self.batches:
            ready = self.batches.pop(0)
        elif self.ready:
            ready, Selector.ready = self.ready, []
        else:
            ready = [31] if timeout is None else []
        return [(SimpleNamespace(fileobj=value[0]), value[1]) if isinstance(value, tuple)
                else (SimpleNamespace(fileobj=value), 1) for value in ready]


class Control:
    def __init__(self, packet=None, fds=(23,), flags=0):
        self.nonce = b"\x11" * 16
        self.packet = worker.ACTIVATION_PACKET.pack(worker.ACTIVATE, self.nonce) if packet is None else packet
        self.fds, self.flags = fds, flags
        self.sent = []

    def recvmsg(self, *_):
        return self.packet, [(1, 2, array.array("i", self.fds).tobytes())], self.flags, None

    def send(self, packet, *_):
        self.sent.append(packet)
        return len(packet)


@pytest.fixture
def fake_native(monkeypatch):
    closed, inheritable, killed = [], [], []
    state = SimpleNamespace(waits=[], ticks=4242,
                            status=SimpleNamespace(si_pid=101, si_code=1, si_status=0))
    monkeypatch.setattr(worker, "socket", SimpleNamespace(
        SOL_SOCKET=1, SCM_RIGHTS=2, MSG_CMSG_CLOEXEC=4,
        MSG_TRUNC=8, MSG_CTRUNC=16, MSG_DONTWAIT=32, CMSG_SPACE=lambda count: count + 16))
    monkeypatch.setattr(worker.selectors, "DefaultSelector", Selector)
    monkeypatch.setattr(worker, "os", SimpleNamespace(
        set_inheritable=lambda descriptor, value: inheritable.append((descriptor, value)),
        close=closed.append, pidfd_open=lambda pid, flags: 31,
        waitid=lambda kind, descriptor, flags: (state.waits.append((kind, descriptor, flags)) or state.status),
        P_PIDFD=3, WEXITED=2, WNOHANG=4,
        CLD_EXITED=1, CLD_KILLED=2, CLD_DUMPED=3))
    monkeypatch.setattr(worker, "_read_target_start_ticks", lambda pid: state.ticks)
    monkeypatch.setattr(worker, "_terminate_group", lambda descriptor, control: killed.append(descriptor))
    Selector.ready, Selector.batches = [], []
    return closed, inheritable, killed, state


def test_owner_death_wins_over_queued_activation(monkeypatch, fake_native):
    control = Control()
    Selector.ready = [control, 17]
    starts = []
    monkeypatch.setattr(worker.subprocess, "Popen", lambda *args, **kwargs: starts.append(args))
    with pytest.raises(ValueError, match="owner_unavailable"):
        worker.supervise(17, control, ["/selected/codex", "app-server"])
    assert starts == []
    assert control.sent == []


@pytest.mark.parametrize("packet,fds,flags", [
    (b"wrong", (23,), 0), (None, (23, 24), 0),
    (None, (), 0), (None, (23,), 16),
])
def test_invalid_activation_closes_received_capabilities(fake_native, packet, fds, flags):
    control = Control(packet, fds, flags)
    Selector.ready = [control]
    with pytest.raises(ValueError, match="invalid_activation"):
        worker._receive_activation(control, 17)
    assert fake_native[0] == list(fds)


def test_descriptor_flag_failure_closes_received_capability(monkeypatch, fake_native):
    control = Control()
    Selector.ready = [control]
    monkeypatch.setattr(worker.os, "set_inheritable", lambda *_: (_ for _ in ()).throw(OSError()))
    with pytest.raises(OSError):
        worker._receive_activation(control, 17)
    assert fake_native[0] == [23]


def test_only_activated_target_inherits_rpc_streams_not_control_fds(monkeypatch, fake_native):
    control = Control()
    Selector.ready = [control]
    starts = []

    def spawn(command, **options):
        starts.append((tuple(command), options))
        assert fake_native[1] == [(23, False)]
        assert control.sent == []
        return SimpleNamespace(pid=101)

    monkeypatch.setattr(worker.subprocess, "Popen", spawn)
    worker.supervise(17, control, ["/selected/codex", "app-server", "--listen", "stdio://"])
    assert starts == [(("/selected/codex", "app-server", "--listen", "stdio://"), {"close_fds": True})]
    assert control.sent == [worker.IDENTITY_PACKET.pack(worker.ACTIVATED, control.nonce, 101, 4242),
                            worker.EXIT_PACKET.pack(worker.TARGET_EXIT, control.nonce, 101, 4242, 0, 0)]
    assert fake_native[3].waits == [(3, 31, 2 | 4)]
    assert fake_native[2] == [23]
    assert fake_native[0] == [31, 23]


def test_post_spawn_pidfd_failure_still_kills_whole_owned_group(monkeypatch, fake_native):
    control = Control()
    Selector.ready = [control]
    monkeypatch.setattr(worker.subprocess, "Popen", lambda *args, **kwargs: SimpleNamespace(pid=101))
    monkeypatch.setattr(worker.os, "pidfd_open", lambda *_: (_ for _ in ()).throw(OSError()))
    with pytest.raises(OSError):
        worker.supervise(17, control, ["/selected/codex"])
    assert fake_native[2] == [23]
    assert control.sent == []
    assert fake_native[0] == [23]


@pytest.mark.parametrize("code,value,expected,core_dumped", [
    (1, 0, 0, False), (1, 29, 29, False), (2, 15, -15, False), (3, 11, -11, True),
])
def test_native_target_proof_is_accepted_by_parent_binary_contract(monkeypatch, fake_native, code, value, expected, core_dumped):
    control = Control()
    Selector.ready = [control]
    fake_native[3].status = SimpleNamespace(si_pid=101, si_code=code, si_status=value)
    target = SimpleNamespace(pid=101, returncode=None)
    monkeypatch.setattr(worker.subprocess, "Popen", lambda *args, **kwargs: target)
    worker.supervise(17, control, ["/selected/codex"])
    assert len(control.sent) == 2 and fake_native[3].waits == [(3, 31, 2 | 4)]
    assert target.returncode == expected  # Popen cannot repeat a numeric-PID wait.
    assert len(control.sent[0]) == 32 and len(control.sent[1]) == 37
    parent = linux_scope.LinuxScopeProcessOwner()
    parent.process = SimpleNamespace(pid=314)
    parent._target_nonce = control.nonce
    for packet in control.sent:
        parent._accept_target_packet(packet)
    status = parent.target_status
    assert status.identity == scope_contracts.LinuxScopeTargetIdentity(101, 4242, control.nonce.hex())
    assert status.error_code is None and status.exit_receipt.returncode == expected
    assert status.exit_receipt.core_dumped is core_dumped
    assert not parent.leader_reaped and not parent.released
    assert fake_native[2] == [23]


@pytest.mark.parametrize("winner", ["parent", "stop"])
def test_observed_stop_wins_over_target_exit_without_fake_receipt(monkeypatch, fake_native, winner):
    control = Control()
    Selector.batches = [[control], [], [31, 17 if winner == "parent" else control]]
    monkeypatch.setattr(worker.subprocess, "Popen", lambda *args, **kwargs: SimpleNamespace(pid=101))
    worker.supervise(17, control, ["/selected/codex"])
    assert control.sent == [worker.IDENTITY_PACKET.pack(worker.ACTIVATED, control.nonce, 101, 4242)]
    assert not fake_native[3].waits and fake_native[2] == [23]


def test_parent_death_after_spawn_prevents_even_start_ack(monkeypatch, fake_native):
    control = Control()
    Selector.batches = [[control], [17]]
    monkeypatch.setattr(worker.subprocess, "Popen", lambda *args, **kwargs: SimpleNamespace(pid=101))
    with pytest.raises(ValueError, match="owner_unavailable"):
        worker.supervise(17, control, ["/selected/codex"])
    assert not control.sent and not fake_native[3].waits
    assert fake_native[2] == [23] and fake_native[0] == [31, 23]


@pytest.mark.parametrize("failure", ["echild", "empty", "zero_pid", "wrong_pid", "bad_code", "bad_exit", "bad_signal", "reused"])
def test_unproved_native_exit_has_no_terminal_receipt(monkeypatch, fake_native, failure):
    control = Control()
    Selector.ready = [control]
    monkeypatch.setattr(worker.subprocess, "Popen", lambda *args, **kwargs: SimpleNamespace(pid=101))
    if failure == "echild":
        monkeypatch.setattr(worker.os, "waitid", lambda *args: (_ for _ in ()).throw(ChildProcessError(errno.ECHILD, "reaped")))
    elif failure == "empty":
        fake_native[3].status = None
    elif failure == "reused":
        ticks = iter([4242, 4243])
        monkeypatch.setattr(worker, "_read_target_start_ticks", lambda pid: next(ticks))
    else:
        fake_native[3].status = SimpleNamespace(
            si_pid=0 if failure == "zero_pid" else 102 if failure == "wrong_pid" else 101,
            si_code=99 if failure == "bad_code" else 2 if failure == "bad_signal" else 1,
            si_status=256 if failure == "bad_exit" else 0,
        )
    with pytest.raises(ValueError, match="target_exit_unconfirmed"):
        worker.supervise(17, control, ["/selected/codex"])
    assert len(control.sent) == 1 and control.sent[0][:4] == worker.ACTIVATED
    assert fake_native[2] == [23]
    if failure == "reused":
        assert not fake_native[3].waits  # Identity check happens before consuming status.


def test_backpressure_retries_whole_packet_with_finite_budget(monkeypatch, fake_native):
    control = Control()
    packet = worker.IDENTITY_PACKET.pack(worker.ACTIVATED, control.nonce, 101, 4242)
    attempts = []

    def send(value, flags):
        attempts.append(value)
        if len(attempts) < 3:
            raise BlockingIOError(errno.EAGAIN, "full")
        control.sent.append(value)
        return len(value)

    monkeypatch.setattr(control, "send", send)
    Selector.batches = [[], [(control, 2)], [], [(control, 2)], []]
    worker._send_packet(control, 17, packet, deadline=worker.time.monotonic() + 1)
    assert attempts == [packet, packet, packet] and control.sent == [packet]


@pytest.mark.parametrize("budget", ["attempts", "deadline"])
def test_permanent_backpressure_stops_at_bounded_limit(monkeypatch, fake_native, budget):
    control = Control()
    packet = worker.IDENTITY_PACKET.pack(worker.ACTIVATED, control.nonce, 101, 4242)
    attempts = []

    def send(value, flags):
        attempts.append(value)
        raise BlockingIOError(errno.EAGAIN, "full")

    monkeypatch.setattr(control, "send", send)
    if budget == "attempts":
        monkeypatch.setattr(worker, "time", SimpleNamespace(monotonic=lambda: 0.0))
        Selector.batches = [value for _ in range(worker.MAX_SEND_ATTEMPTS)
                            for value in ([], [(control, 2)])]
    else:
        now = iter([0.0, 1.1])
        monkeypatch.setattr(worker, "time", SimpleNamespace(monotonic=lambda: next(now)))
    with pytest.raises(TimeoutError, match="target_status_send_"):
        worker._send_packet(control, 17, packet, deadline=1.0)
    assert len(attempts) == (worker.MAX_SEND_ATTEMPTS if budget == "attempts" else 1)
    assert not control.sent and all(value == packet for value in attempts)


def test_short_seqpacket_is_failure_without_suffix_retry(monkeypatch, fake_native):
    control = Control()
    packet = worker.IDENTITY_PACKET.pack(worker.ACTIVATED, control.nonce, 101, 4242)
    attempts = []

    def send(value, flags):
        attempts.append(value)
        return len(value) - 1

    monkeypatch.setattr(control, "send", send)
    with pytest.raises(ValueError, match="target_status_short_send"):
        worker._send_packet(control, 17, packet, deadline=worker.time.monotonic() + 1)
    assert attempts == [packet]


def test_stop_during_terminal_backpressure_drops_proved_exit_packet(monkeypatch, fake_native):
    control = Control()
    target = SimpleNamespace(pid=101, returncode=None)
    monkeypatch.setattr(worker.subprocess, "Popen", lambda *args, **kwargs: target)
    send = control.send

    def full_terminal(packet, *args):
        if packet[:4] == worker.TARGET_EXIT:
            raise BlockingIOError(errno.EAGAIN, "full")
        return send(packet, *args)

    monkeypatch.setattr(control, "send", full_terminal)
    Selector.batches = [[control], [], [31], [], [control]]
    with pytest.raises(ValueError, match="owner_unavailable"):
        worker.supervise(17, control, ["/selected/codex"])
    assert fake_native[3].waits == [(3, 31, 2 | 4)]
    assert target.returncode == 0  # It was reaped even though no receipt was delivered.
    assert len(control.sent) == 1 and control.sent[0][:4] == worker.ACTIVATED
    assert fake_native[2] == [23]


def _proc_stat(pid, ticks, *, comm=b"target (nested ) command)"):
    fields = [b"0"] * 50
    fields[0], fields[19] = b"Z", str(ticks).encode("ascii")
    return str(pid).encode("ascii") + b" (" + comm + b") " + b" ".join(fields)


def test_target_start_ticks_parse_kernel_comm_parentheses(monkeypatch):
    paths = []

    def proc(path):
        paths.append(path)
        return SimpleNamespace(open=lambda mode: io.BytesIO(_proc_stat(101, 123456)))

    monkeypatch.setattr(worker, "Path", proc)
    assert worker._read_target_start_ticks(101) == 123456
    assert paths == ["/proc/101/stat"]


@pytest.mark.parametrize("raw", [
    _proc_stat(102, 42), _proc_stat(101, 0), _proc_stat(101, (1 << 63)), b"invalid", b"x" * 4097,
])
def test_unproved_proc_identity_fails_closed(monkeypatch, raw):
    monkeypatch.setattr(worker, "Path", lambda path: SimpleNamespace(open=lambda mode: io.BytesIO(raw)))
    with pytest.raises(ValueError, match="target_identity_unconfirmed"):
        worker._read_target_start_ticks(101)


@pytest.mark.parametrize("packet", [
    worker.ACTIVATION_PACKET.pack(b"BAD2", b"\x11" * 16),
    worker.ACTIVATION_PACKET.pack(worker.ACTIVATE, b"\0" * 16),
    worker.ACTIVATION_PACKET.pack(worker.ACTIVATE, b"\x11" * 16) + b"trailing",
])
def test_activation_nonce_and_exact_frame_are_required(fake_native, packet):
    control = Control(packet)
    Selector.ready = [control]
    with pytest.raises(ValueError, match="invalid_activation"):
        worker._receive_activation(control, 17)
    assert fake_native[0] == [23] and not control.sent
