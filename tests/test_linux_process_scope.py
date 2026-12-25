"""Strong process-scope failure tests plus guarded native Linux qualification."""
from __future__ import annotations

import errno
import array
import json
import os
import signal
import socket
import stat
import subprocess
import sys
import time
import threading
from dataclasses import FrozenInstanceError, replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from screph_process import linux_scope_contracts as scope_contracts

from screph_process import linux_scope


class _Kernel:
    """Model held kernfs inodes independently of their visible directory names."""

    def __init__(self):
        self.nodes = {}
        self.descriptors = {}
        self.position = {}
        self.next_fd = 30
        self.next_inode = 100
        self.closed = []
        self.opened = []
        self.writes = []
        self.close_failure = set()
        self.write_failure = False
        self.events_failure = False
        self.ignore_kill = False
        self.visible_mount_id = 80
        self.helper_exited = False
        self.populated = True
        self.domain = b"domain\n"
        self.bus = None
        self.group = ""
        self.session_calls = []
        self.pidfd_wait_calls = []
        self.foreign_reaped = False
        self.reap_code = 2
        self.reap_status = 9
        self.add(linux_scope.CGROUP_MOUNT, directory=True)

    def add(self, path, *, directory=False, kind=""):
        self.next_inode += 1
        result = SimpleNamespace(path=path, directory=directory, kind=kind, inode=self.next_inode,
                                 mount_id=80, removed=False)
        self.nodes[path] = result
        return result

    def allocate(self, node):
        self.next_fd += 1
        self.descriptors[self.next_fd] = node
        self.position[self.next_fd] = 0
        return self.next_fd

    def create_group(self, name):
        self.group = "/user.slice/app.slice/" + name
        current = linux_scope.CGROUP_MOUNT
        for component in self.group[1:].split("/"):
            current += "/" + component
            if current not in self.nodes:
                self.add(current, directory=True)
        for kind in ("type", "kill", "events"):
            self.add(current + "/cgroup." + kind, kind=kind)

    def open(self, path, flags, *, dir_fd=None):
        absolute = path if dir_fd is None else self.descriptors[dir_fd].path + "/" + path
        node = self.nodes.get(absolute)
        if node is None:
            raise FileNotFoundError(errno.ENOENT, "missing")
        self.opened.append((absolute, flags))
        return self.allocate(node)

    def fstat(self, fd):
        node = self.descriptors[fd]
        return SimpleNamespace(st_dev=17, st_ino=node.inode,
                               st_mode=stat.S_IFDIR if node.directory else stat.S_IFREG)

    def stat(self, path, *, dir_fd=None, follow_symlinks=True):
        absolute = path if dir_fd is None else self.descriptors[dir_fd].path + "/" + path
        node = self.nodes.get(absolute)
        if node is None:
            raise FileNotFoundError(errno.ENOENT, "missing")
        return SimpleNamespace(st_dev=17, st_ino=node.inode,
                               st_mode=stat.S_IFDIR if node.directory else stat.S_IFREG)

    def close(self, fd):
        self.closed.append(fd)
        self.descriptors.pop(fd)
        if fd in self.close_failure:
            raise OSError(errno.EIO, "descriptor may already be free")

    def lseek(self, fd, offset, whence):
        self.position[fd] = offset
        return offset

    def read(self, fd, count):
        node = self.descriptors[fd]
        if node.removed or node.kind == "events" and self.events_failure:
            raise OSError(errno.ENODEV, "kernfs control removed")
        value = self.domain if node.kind == "type" else (
            b"populated " + (b"1" if self.populated else b"0") + b"\nfrozen 0\n")
        position = self.position[fd]
        self.position[fd] += min(count, max(0, len(value) - position))
        return value[position:position + count]

    def write(self, fd, value):
        self.writes.append((fd, value))
        node = self.descriptors[fd]
        assert node.kind == "kill"
        if self.write_failure or node.removed:
            raise OSError(errno.ENODEV, "kill unavailable")
        if not self.ignore_kill:
            self.populated = False
            self.helper_exited = True
            self.bus.state = "inactive"
        return len(value)

    def pidfd_open(self, pid, flags):
        return self.allocate(SimpleNamespace(path="pidfd", kind="pidfd", pid=pid))

    def waitid(self, kind, fd, flags):
        assert kind == 3  # P_PIDFD; numeric P_PID is never permitted here.
        pid = self.descriptors[fd].pid
        self.pidfd_wait_calls.append((kind, fd, flags))
        if pid == 999 or self.foreign_reaped:
            raise ChildProcessError(errno.ECHILD, "not an owned child")
        if not self.helper_exited:
            return None
        assert not self.populated
        return SimpleNamespace(si_pid=314, si_code=self.reap_code, si_status=self.reap_status)

    def prune(self):
        prefix = linux_scope.CGROUP_MOUNT + self.group
        for path in tuple(self.nodes):
            if path == prefix or path.startswith(prefix + "/"):
                self.nodes.pop(path).removed = True
        self.populated = False
        self.helper_exited = True
        self.bus.state = "inactive"


class _Control:
    def __init__(self, kernel):
        self.kernel = kernel
        self.descriptor = kernel.allocate(SimpleNamespace(path="socket", kind="socket"))
        self.sent = []
        self.closed = False
        self.timeouts = []
        self.close_failed = False
        self.fail_send = False
        self.ack = None
        self.received = []
        self.recv_calls = []
        self.target_pid, self.target_ticks = 733, 4242
        self.on_activation = None
        self.shutdown_called = False

    def fileno(self):
        return self.descriptor

    def settimeout(self, value):
        self.timeouts.append(value)

    def sendmsg(self, parts, ancillary):
        self.sent.append((parts, ancillary))
        if self.fail_send:
            raise OSError("send may have delivered the activation packet")
        kind, nonce = linux_scope.ACTIVATION_PACKET.unpack(parts[0])
        assert kind == linux_scope.ACTIVATE
        packet = self.ack if self.ack is not None else linux_scope.IDENTITY_PACKET.pack(
            linux_scope.ACTIVATED, nonce, self.target_pid, self.target_ticks)
        self.received.append((packet, [], 0, None))
        if self.on_activation:
            self.on_activation(nonce)
        return len(parts[0])

    def recvmsg(self, count, ancillary, flags):
        assert not self.closed, "private socket read after release"
        self.recv_calls.append((count, ancillary, flags))
        if self.received:
            value = self.received.pop(0)
            if isinstance(value, BaseException):
                raise value
            return value
        if self.kernel.helper_exited:
            return b"", [], 0, None
        raise BlockingIOError(errno.EAGAIN, "private channel is idle")

    def shutdown(self, how):
        self.shutdown_called = True
        self.kernel.helper_exited = True

    def close(self):
        assert not self.closed
        self.closed = True
        self.kernel.close(self.descriptor)
        if self.close_failed:
            raise OSError("socket close ambiguous")


class _Bus:
    def __init__(self, kernel):
        self.kernel = kernel
        self.kernel.bus = self
        self.unit = ""
        self.state = "active"
        self.invocation = bytes(range(16))
        self.fail = False
        self.closed = False
        self.close_calls = 0
        self.close_failed = False
        self.scope_fail = False
        self.force_group = None
        self.calls = []

    def create(self, unit, pid, *, deadline):
        self.unit = unit
        if self.scope_fail:
            raise linux_scope.LinuxScopeError("systemd_scope_call_failed")
        self.kernel.create_group(unit)
        self.calls.append(("create", unit, pid))

    def unit_path(self, unit, *, deadline):
        assert unit == self.unit
        return "/org/freedesktop/systemd1/unit/owned"

    def property(self, unit_path, interface, name, *, deadline):
        assert unit_path == "/org/freedesktop/systemd1/unit/owned"
        self.calls.append(("property", name))
        if self.fail:
            raise linux_scope.LinuxScopeError("systemd_scope_call_failed")
        return {"InvocationID": self.invocation, "ActiveState": self.state,
                "ControlGroup": self.force_group if self.force_group is not None else (
                    "" if self.state in {"inactive", "failed"} else self.kernel.group)}[name]

    def close(self):
        self.close_calls += 1
        self.closed = True
        if self.close_failed:
            raise OSError("bus close ambiguous")


@pytest.fixture
def scope_kernel(monkeypatch):
    kernel = _Kernel()
    controls = [_Control(kernel), _Control(kernel)]
    bus = _Bus(kernel)
    popen_calls = []
    process = SimpleNamespace(pid=314, stdin=object(), stdout=object(), wait_calls=[], returncode=None)

    def wait(*, timeout):
        assert kernel.helper_exited and not kernel.populated
        process.wait_calls.append(timeout)
        return 137

    process.wait = wait

    def popen(command, **kwargs):
        popen_calls.append((command, kwargs))
        return process

    class Session:
        _observation_error = ""

        def __init__(self, pid):
            assert pid == process.pid
            self.closed = False
            self._descriptor = kernel.pidfd_open(pid, 0)

        def has_exited(self):
            kernel.session_calls.append("observe")
            return kernel.helper_exited

        def _assert_leader(self):
            kernel.session_calls.append("assert_identity")

        def signal_leader(self, signum):
            kernel.session_calls.append(("signal", signum))
            kernel.helper_exited = True
            kernel.populated = False

        def cleanup(self, *, timeout):
            kernel.session_calls.append("cleanup")
            assert kernel.helper_exited
            kernel.populated = False
            return "session_empty", ""

        def close(self):
            kernel.session_calls.append("close")
            assert not self.closed
            self.closed = True
            descriptor, self._descriptor = self._descriptor, None
            kernel.close(descriptor)

    fake_os = SimpleNamespace(
        open=kernel.open, close=kernel.close, fstat=kernel.fstat, stat=kernel.stat,
        read=kernel.read, write=kernel.write, lseek=kernel.lseek,
        pidfd_open=kernel.pidfd_open, getpid=lambda: 999,
        waitid=kernel.waitid, P_PIDFD=3, WEXITED=2, WNOHANG=4, WNOWAIT=8,
        CLD_EXITED=1, CLD_KILLED=2, CLD_DUMPED=3,
        O_RDONLY=0, O_WRONLY=1, O_DIRECTORY=0x10000, O_NOFOLLOW=0x20000,
        O_CLOEXEC=0x80000, SEEK_SET=0,
    )
    monkeypatch.setattr(linux_scope, "os", fake_os)
    monkeypatch.setattr(linux_scope, "signal", SimpleNamespace(SIGKILL=9))
    monkeypatch.setattr(linux_scope, "subprocess", SimpleNamespace(Popen=popen, PIPE=-1, DEVNULL=-3))
    monkeypatch.setattr(linux_scope, "socket", SimpleNamespace(
        socketpair=lambda *args: tuple(controls), AF_UNIX=1, SOCK_SEQPACKET=5,
        SOL_SOCKET=1, SCM_RIGHTS=1, SHUT_WR=1,
        MSG_DONTWAIT=0x40, MSG_CMSG_CLOEXEC=0x40000000, MSG_TRUNC=0x20, MSG_CTRUNC=0x08,
        CMSG_SPACE=lambda size: size + 16,
    ))
    monkeypatch.setattr(linux_scope, "LinuxOwnedSession", Session)
    monkeypatch.setattr(linux_scope, "require_linux_session_support", lambda: None)
    monkeypatch.setattr(linux_scope, "SystemdUserScopeBus", lambda: bus)
    monkeypatch.setattr(linux_scope, "_filesystem_magic", lambda fd: linux_scope.CGROUP2_SUPER_MAGIC)
    monkeypatch.setattr(linux_scope, "_fd_mount_id", lambda fd: kernel.descriptors[fd].mount_id)
    monkeypatch.setattr(linux_scope, "_mount_info", lambda: (kernel.visible_mount_id, "/", "cgroup2"))
    monkeypatch.setattr(linux_scope, "_read_process_cgroup",
                        lambda pid: kernel.group if pid == 314 else "/user.slice/owner.scope")
    monkeypatch.setattr(linux_scope, "_supervisor_command",
                        lambda owner, control, command: ["/trusted/python", "--internal", str(owner),
                                                         str(control), "--", *command])
    monkeypatch.setattr(linux_scope, "POLL_INTERVAL", .001)
    return SimpleNamespace(kernel=kernel, bus=bus, controls=controls, process=process,
                           popen_calls=popen_calls, Session=Session)


def _started(fixture):
    owner = linux_scope.LinuxScopeProcessOwner()
    owner.start(["/selected/codex", "app-server"], cwd="/workspace", env={"SECRET": "private-value"})
    return owner


def test_constructor_has_no_operating_system_effects(scope_kernel):
    owner = linux_scope.LinuxScopeProcessOwner()
    assert owner.process is None and not owner.released
    assert not scope_kernel.popen_calls and not scope_kernel.kernel.opened
    assert not scope_kernel.bus.calls


def test_private_activation_follows_complete_scope_preflight(scope_kernel):
    owner = _started(scope_kernel)
    command, kwargs = scope_kernel.popen_calls[0]
    assert command[-3:] == ["--", "/selected/codex", "app-server"]
    assert kwargs["start_new_session"] is True and kwargs["bufsize"] == 0
    assert kwargs["close_fds"] is True and kwargs["stderr"] == -3
    assert kwargs["stdin"] == -1 and kwargs["stdout"] == -1
    assert kwargs["env"] == {"SECRET": "private-value"}
    assert kwargs["pass_fds"][1] == scope_kernel.controls[1].fileno()
    assert scope_kernel.controls[1].closed and not scope_kernel.controls[0].closed
    assert scope_kernel.kernel.closed.count(kwargs["pass_fds"][0]) == 1
    assert scope_kernel.kernel.closed.count(kwargs["pass_fds"][1]) == 1
    packet, ancillary = scope_kernel.controls[0].sent[0]
    kind, nonce = linux_scope.ACTIVATION_PACKET.unpack(packet[0])
    assert kind == linux_scope.ACTIVATE
    assert owner.target_status.identity == scope_contracts.LinuxScopeTargetIdentity(733, 4242, nonce.hex())
    assert len(ancillary) == 1 and list(ancillary[0][2]) == [owner._fds["kill"]]
    assert owner.cleanup_status == "running" and owner.process is scope_kernel.process
    assert not owner.has_exited() and not scope_kernel.process.wait_calls


def test_explicit_stderr_pipe_preserves_private_activation_and_cleanup(scope_kernel):
    owner = linux_scope.LinuxScopeProcessOwner()
    owner.start(["/selected/worker"], cwd="/workspace", env={}, stderr=subprocess.PIPE)
    _, options = scope_kernel.popen_calls[0]
    assert options["stderr"] == subprocess.PIPE
    assert options["stdin"] == subprocess.PIPE and options["stdout"] == subprocess.PIPE
    assert options["close_fds"] is True
    assert owner.target_status.identity is not None and owner.cleanup_status == "running"
    assert owner.finish(deadline=time.monotonic() + 1) is True


@pytest.mark.parametrize("stderr", [None, False, subprocess.STDOUT, 0, 17, "/log/file", object()])
def test_invalid_stderr_choice_is_rejected_before_scope_or_spawn(scope_kernel, stderr):
    owner = linux_scope.LinuxScopeProcessOwner()
    with pytest.raises(linux_scope.LinuxScopeError) as failure:
        owner.start(["/selected/worker"], cwd="/workspace", env={}, stderr=stderr)
    assert failure.value.code == "scope_stderr_invalid"
    assert owner.process is None and owner.released
    assert not scope_kernel.popen_calls and not scope_kernel.kernel.opened
    assert not scope_kernel.bus.calls and not scope_kernel.kernel.writes


def _recovery_capture_fixture(scope_kernel, monkeypatch):
    captures = []

    def capture(root_fd, group_fd, **kwargs):
        kernel = scope_kernel.kernel
        assert kernel.descriptors[root_fd].path == linux_scope.CGROUP_MOUNT
        assert kernel.descriptors[group_fd].path == linux_scope.CGROUP_MOUNT + kernel.group
        assert kwargs["timeout"] > 0
        assert kwargs["unit_query"](kwargs["unit_name"], deadline=time.monotonic() + 1) == (
            kwargs["invocation_id"], kwargs["control_group"])
        identity = linux_scope.LinuxScopeRecoveryIdentity.from_document({
            "version": 1, "machine_id": "a" * 32, "boot_id": "b" * 32,
            "unit_name": kwargs["unit_name"], "invocation_id": kwargs["invocation_id"],
            "launch_nonce": kwargs["launch_nonce"], "root_mount_id_unique": 10000,
            "control_group": kwargs["control_group"],
            "group_inode": kernel.descriptors[group_fd].inode,
            "root_device_major": 0, "root_device_minor": 17,
        })
        captures.append(identity)
        return identity

    monkeypatch.setattr(linux_scope, "capture_recovery_identity", capture)
    return captures, capture


def test_default_scope_does_not_require_durable_recovery_profile(scope_kernel, monkeypatch):
    monkeypatch.setattr(linux_scope, "capture_recovery_identity",
                        lambda *_a, **_k: pytest.fail("default scope required durable recovery"))
    owner = _started(scope_kernel)
    assert owner.finish(deadline=time.monotonic() + 1) is True


def test_recovery_identity_is_committed_and_rechecked_before_target_activation(scope_kernel, monkeypatch):
    captures, _ = _recovery_capture_fixture(scope_kernel, monkeypatch)
    committed = []
    owner = linux_scope.LinuxScopeProcessOwner()

    def commit(identity):
        assert len(captures) == 1 and not scope_kernel.controls[0].sent
        assert not owner._activation_possible and not owner.released
        committed.append(identity)

    def activated(nonce):
        assert len(captures) == 2 and captures == committed * 2
        assert committed[0].launch_nonce == nonce.hex()

    scope_kernel.controls[0].on_activation = activated
    owner.start(["/selected/worker"], cwd="/workspace", env={}, before_activate=commit)
    assert owner.target_status.identity.launch_nonce == committed[0].launch_nonce
    assert owner.finish(deadline=time.monotonic() + 1) is True


@pytest.mark.parametrize("callback", [False, 7, "persist"])
def test_noncallable_activation_commit_is_rejected_before_any_resource(scope_kernel, callback):
    owner = linux_scope.LinuxScopeProcessOwner()
    with pytest.raises(linux_scope.LinuxScopeError, match="scope_activation_callback_invalid"):
        owner.start(["/selected/worker"], cwd="/workspace", env={}, before_activate=callback)
    assert owner.process is None and owner.released
    assert not scope_kernel.kernel.opened and not scope_kernel.popen_calls


def test_async_commit_callback_cannot_acknowledge_durable_persistence(scope_kernel):
    async def commit(_identity):
        pytest.fail("async persistence must not be scheduled implicitly")

    owner = linux_scope.LinuxScopeProcessOwner()
    with pytest.raises(linux_scope.LinuxScopeError, match="scope_activation_callback_invalid"):
        owner.start(["/selected/worker"], cwd="/workspace", env={}, before_activate=commit)
    assert owner.process is None and owner.released
    assert not scope_kernel.kernel.opened and not scope_kernel.popen_calls


@pytest.mark.parametrize("durable", [False, True])
def test_stop_before_start_never_acquires_resources(scope_kernel, durable):
    owner = linux_scope.LinuxScopeProcessOwner()
    owner.request_stop()
    with pytest.raises(linux_scope.LinuxScopeError, match="scope_activation_cancelled"):
        owner.start(["/selected/worker"], cwd="/workspace", env={},
                    before_activate=(lambda _identity: pytest.fail("cancelled commit")) if durable else None)
    assert owner.process is None and owner.released
    assert not scope_kernel.kernel.opened and not scope_kernel.popen_calls


def test_stop_during_plain_scope_start_never_activates_target(scope_kernel, monkeypatch):
    owner = linux_scope.LinuxScopeProcessOwner()
    prepare_group = owner._prepare_group
    requester = threading.Thread(target=owner.request_stop, name="test-scope-stop-intent")

    def prepare_and_stop(deadline):
        prepare_group(deadline)
        requester.start()
        requester.join(timeout=1)
        assert not requester.is_alive(), "pure stop intent waited for the native owner lock"

    monkeypatch.setattr(owner, "_prepare_group", prepare_and_stop)
    monkeypatch.setattr(linux_scope, "capture_recovery_identity",
                        lambda *_a, **_k: pytest.fail("plain scope required durable recovery"))
    try:
        with pytest.raises(linux_scope.LinuxScopeError, match="scope_activation_cancelled"):
            owner.start(["/selected/worker"], cwd="/workspace", env={})
        assert owner.process is scope_kernel.process and not owner.released
        assert not owner._activation_possible and not scope_kernel.controls[0].sent
    finally:
        if requester.ident is not None:
            requester.join(timeout=1)
        assert owner.finish(deadline=time.monotonic() + 1) is True


def test_caught_reentrant_stop_failure_cannot_revive_durable_activation(scope_kernel, monkeypatch):
    captures, _ = _recovery_capture_fixture(scope_kernel, monkeypatch)
    owner = linux_scope.LinuxScopeProcessOwner()
    control = scope_kernel.controls[0]
    original_shutdown = control.shutdown

    def fail_shutdown(_how):
        raise OSError("injected shutdown failure")

    monkeypatch.setattr(control, "shutdown", fail_shutdown)
    scope_kernel.kernel.write_failure = True

    def commit(_identity):
        with pytest.raises(linux_scope.LinuxScopeError):
            owner.signal_stop()
        assert not scope_kernel.kernel.helper_exited

    try:
        with pytest.raises(linux_scope.LinuxScopeError, match="scope_activation_cancelled"):
            owner.start(["/selected/worker"], cwd="/workspace", env={}, before_activate=commit)
        assert len(captures) == 1 and owner._stop_requested.is_set()
        assert not owner._activation_possible and not control.sent
        assert not owner.released and owner._fds["kill"] in scope_kernel.kernel.descriptors
    finally:
        monkeypatch.setattr(control, "shutdown", original_shutdown)
        scope_kernel.kernel.write_failure = False
        assert owner.finish(deadline=time.monotonic() + 1) is True


def test_other_thread_stop_intent_is_seen_while_commit_holds_owner_lock(scope_kernel, monkeypatch):
    captures, _ = _recovery_capture_fixture(scope_kernel, monkeypatch)
    owner = linux_scope.LinuxScopeProcessOwner()
    errors = []
    returned = threading.Event()

    def stop():
        try:
            owner.signal_stop()
        except Exception as error:
            errors.append(error)
        finally:
            returned.set()

    requester = threading.Thread(target=stop, name="test-scope-stop-request")

    def commit(_identity):
        requester.start()
        assert owner._stop_requested.wait(1), "stop intent waited for the start lock"
        assert not returned.is_set()  # Native work is still serialized after commit.

    try:
        with pytest.raises(linux_scope.LinuxScopeError, match="scope_activation_cancelled"):
            owner.start(["/selected/worker"], cwd="/workspace", env={}, before_activate=commit)
        requester.join(timeout=2)
        assert not requester.is_alive() and not errors
        assert len(captures) == 1 and not owner._activation_possible
        assert not scope_kernel.controls[0].sent
    finally:
        if requester.ident is not None:
            requester.join(timeout=2)
        assert owner.finish(deadline=time.monotonic() + 1) is True


@pytest.mark.parametrize("failure", [
    "capture", "commit", "return", "identity_changed", "capture_deadline", "deadline", "membership",
])
def test_failed_durable_commit_never_activates_and_retains_original_guardian(
    scope_kernel, monkeypatch, failure,
):
    captures, capture = _recovery_capture_fixture(scope_kernel, monkeypatch)
    committed = []
    now = [10.0]
    monkeypatch.setattr(linux_scope, "time", SimpleNamespace(monotonic=lambda: now[0], sleep=lambda _: None))

    def guarded_capture(*args, **kwargs):
        if failure == "capture":
            raise linux_scope.LinuxScopeRecoveryError("recovery_root_unconfirmed")
        identity = capture(*args, **kwargs)
        if failure == "capture_deadline":
            now[0] += linux_scope.STARTUP_TIMEOUT + 1
        if failure == "identity_changed" and committed:
            return replace(identity, root_mount_id_unique=identity.root_mount_id_unique + 1)
        return identity

    def commit(identity):
        committed.append(identity)
        if failure == "commit":
            raise OSError("private path and credential must not enter diagnostics")
        if failure == "return":
            return False
        if failure == "deadline":
            now[0] += linux_scope.STARTUP_TIMEOUT + 1
        if failure == "membership":
            monkeypatch.setattr(linux_scope, "_read_process_cgroup", lambda _pid: "/other.scope")

    monkeypatch.setattr(linux_scope, "capture_recovery_identity", guarded_capture)
    owner = linux_scope.LinuxScopeProcessOwner()
    expected = {
        "capture": "recovery_root_unconfirmed", "commit": "scope_recovery_persistence_failed",
        "return": "scope_recovery_persistence_unconfirmed",
        "identity_changed": "scope_recovery_identity_changed", "deadline": "supervisor_activation_timeout",
        "capture_deadline": "supervisor_activation_timeout", "membership": "supervisor_cgroup_unconfirmed",
    }[failure]
    with pytest.raises(linux_scope.LinuxScopeError, match=f"^{expected}$"):
        owner.start(["/selected/worker"], cwd="/workspace", env={}, before_activate=commit)
    assert owner.process is scope_kernel.process and not owner.released
    assert not owner._activation_possible and not scope_kernel.controls[0].sent
    assert owner.target_status.identity is None
    assert not scope_kernel.bus.closed and owner._fds["kill"] in scope_kernel.kernel.descriptors
    assert len(committed) == (0 if failure in {"capture", "capture_deadline"} else 1)
    assert len(captures) == (0 if failure == "capture" else
                             2 if failure in {"identity_changed", "membership"} else 1)
    assert owner.finish(deadline=now[0] + 1) is True
    assert scope_kernel.kernel.writes and "cleanup" not in scope_kernel.kernel.session_calls


def test_stop_uses_original_kill_fd_and_reaps_only_after_emptiness(scope_kernel):
    owner = _started(scope_kernel)
    original = owner._fds["kill"]
    opened = list(scope_kernel.kernel.opened)
    owner.signal_stop()
    assert scope_kernel.kernel.writes == [(original, b"1")]
    assert scope_kernel.kernel.opened == opened
    assert not scope_kernel.process.wait_calls
    assert owner.finish(deadline=time.monotonic() + 1) is True
    assert owner.leader_reaped and owner.released and owner.cleanup_status == "cgroup_empty"
    assert not scope_kernel.process.wait_calls and scope_kernel.bus.closed
    assert scope_kernel.process.returncode == -9
    assert scope_kernel.kernel.pidfd_wait_calls[-1][2] == 2 | 4
    assert "cleanup" not in scope_kernel.kernel.session_calls
    closed = list(scope_kernel.kernel.closed)
    assert owner.finish(deadline=time.monotonic() + 1) is True
    assert scope_kernel.kernel.closed == closed


def test_preflight_failure_never_spawns_and_redacts_error(scope_kernel, monkeypatch):
    def unsupported():
        raise OSError("secret-and-arbitrary-path")

    monkeypatch.setattr(linux_scope, "require_linux_session_support", unsupported)
    owner = linux_scope.LinuxScopeProcessOwner()
    with pytest.raises(linux_scope.LinuxScopeError, match="linux_scope_support_unavailable") as error:
        owner.start(["/selected/codex"], cwd="/workspace", env={})
    assert "secret" not in str(error.value)
    assert owner.process is None and not scope_kernel.popen_calls
    assert owner.released


@pytest.mark.parametrize("failure", ["constant", "kernel"])
def test_original_pidfd_reap_support_is_verified_before_spawn(scope_kernel, monkeypatch, failure):
    if failure == "constant":
        monkeypatch.delattr(linux_scope.os, "P_PIDFD")
    else:
        def unsupported(*args):
            raise OSError(errno.EINVAL, "P_PIDFD unsupported by kernel")

        monkeypatch.setattr(linux_scope.os, "waitid", unsupported)
    owner = linux_scope.LinuxScopeProcessOwner()
    with pytest.raises(linux_scope.LinuxScopeError, match="linux_pidfd_wait_unavailable"):
        owner.start(["/selected/codex"], cwd="/workspace", env={})
    assert owner.process is None and not scope_kernel.popen_calls and owner.released


def test_spawn_failure_releases_preflight_resources(scope_kernel, monkeypatch):
    def failed(*args, **kwargs):
        raise OSError("private executable path")

    monkeypatch.setattr(linux_scope.subprocess, "Popen", failed)
    owner = linux_scope.LinuxScopeProcessOwner()
    with pytest.raises(linux_scope.LinuxScopeError, match="supervisor_spawn_failed"):
        owner.start(["/selected/codex"], cwd="/workspace", env={})
    assert owner.process is None and owner.released and scope_kernel.bus.closed
    assert all(control.closed for control in scope_kernel.controls)
    assert not scope_kernel.kernel.descriptors


def test_scope_creation_failure_retains_unactivated_helper_until_gate_proof(scope_kernel):
    scope_kernel.bus.scope_fail = True
    owner = linux_scope.LinuxScopeProcessOwner()
    with pytest.raises(linux_scope.LinuxScopeError, match="systemd_scope_call_failed"):
        owner.start(["/selected/codex"], cwd="/workspace", env={})
    assert owner.process is scope_kernel.process and not owner.released
    assert not scope_kernel.controls[0].sent and not scope_kernel.bus.closed
    assert owner.finish(deadline=time.monotonic() + 1) is True
    assert owner.cleanup_status == "gate_stopped" and owner.leader_reaped
    assert "cleanup" in scope_kernel.kernel.session_calls


def test_domain_and_membership_are_checked_before_activation(scope_kernel, monkeypatch):
    scope_kernel.kernel.domain = b"domain threaded\n"
    owner = linux_scope.LinuxScopeProcessOwner()
    with pytest.raises(linux_scope.LinuxScopeError, match="cgroup_domain_required"):
        owner.start(["/selected/codex"], cwd="/workspace", env={})
    assert not owner._activation_possible and not scope_kernel.controls[0].sent
    assert owner.process is scope_kernel.process
    assert owner.finish(deadline=time.monotonic() + 1) is True
    assert owner.cleanup_status == "gate_stopped"


def test_owner_inside_scope_is_rejected_before_kill_or_activation(scope_kernel, monkeypatch):
    monkeypatch.setattr(linux_scope, "_read_process_cgroup", lambda pid: scope_kernel.kernel.group)
    owner = linux_scope.LinuxScopeProcessOwner()
    with pytest.raises(linux_scope.LinuxScopeError, match="scope_owner_inside_cgroup"):
        owner.start(["/selected/codex"], cwd="/workspace", env={})
    assert not scope_kernel.controls[0].sent and not scope_kernel.kernel.writes
    assert owner.finish(deadline=time.monotonic() + 1) is True


@pytest.mark.parametrize("failure", ["send", "ack"])
def test_ambiguous_activation_never_uses_session_cleanup(scope_kernel, failure):
    scope_kernel.controls[0].fail_send = failure == "send"
    scope_kernel.controls[0].ack = b"failed-v1" if failure == "ack" else None
    owner = linux_scope.LinuxScopeProcessOwner()
    with pytest.raises(linux_scope.LinuxScopeError, match="supervisor_activation_failed"):
        owner.start(["/selected/codex"], cwd="/workspace", env={})
    assert owner._activation_possible and owner.process is scope_kernel.process
    assert owner.finish(deadline=time.monotonic() + 1) is True
    assert owner.cleanup_status == "cgroup_empty"
    assert "cleanup" not in scope_kernel.kernel.session_calls


def test_population_timeout_retains_all_cleanup_authority_and_can_retry(scope_kernel):
    owner = _started(scope_kernel)
    original_fds = dict(owner._fds)
    scope_kernel.kernel.ignore_kill = True
    assert owner.finish(deadline=time.monotonic() + .01) is False
    assert "cgroup_population_timeout" in owner.issue_codes
    assert not owner.leader_reaped and not owner.released
    assert not scope_kernel.process.wait_calls and not scope_kernel.bus.closed
    assert owner._fds == original_fds and not scope_kernel.controls[0].closed
    scope_kernel.kernel.ignore_kill = False
    assert owner.finish(deadline=time.monotonic() + 1) is True
    assert "cgroup_population_timeout" not in owner.issue_codes


def test_missing_events_alone_does_not_prove_empty(scope_kernel):
    owner = _started(scope_kernel)
    scope_kernel.kernel.events_failure = True
    assert owner.finish(deadline=time.monotonic() + 1) is False
    assert "cgroup_population_unconfirmed" in owner.issue_codes
    assert not owner.released and not owner.leader_reaped and not scope_kernel.process.wait_calls
    assert "cleanup" not in scope_kernel.kernel.session_calls
    scope_kernel.kernel.events_failure = False
    assert owner.finish(deadline=time.monotonic() + 1) is True


def test_normal_prune_requires_original_anchored_directory_and_same_terminal_unit(scope_kernel):
    owner = _started(scope_kernel)
    original = owner._fds["kill"]
    scope_kernel.kernel.prune()
    assert owner.finish(deadline=time.monotonic() + 1) is True
    assert scope_kernel.kernel.writes == [(original, b"1")]
    assert owner.cleanup_status == "cgroup_empty" and owner.released
    assert "cleanup" not in scope_kernel.kernel.session_calls


@pytest.mark.parametrize("failure", ["invocation", "active", "bus", "replacement", "mount"])
def test_prune_identity_or_bus_ambiguity_retains_owner(scope_kernel, failure):
    owner = _started(scope_kernel)
    scope_kernel.kernel.prune()
    if failure == "invocation":
        scope_kernel.bus.invocation = bytes(reversed(range(16)))
    elif failure == "active":
        scope_kernel.bus.state = "active"
    elif failure == "bus":
        scope_kernel.bus.fail = True
    elif failure == "replacement":
        scope_kernel.kernel.add(linux_scope.CGROUP_MOUNT + scope_kernel.kernel.group, directory=True)
    elif failure == "mount":
        scope_kernel.kernel.visible_mount_id += 1
    assert owner.finish(deadline=time.monotonic() + 1) is False
    assert not owner.leader_reaped and not owner.released and not scope_kernel.bus.closed
    assert not scope_kernel.process.wait_calls and "cleanup" not in scope_kernel.kernel.session_calls


@pytest.mark.parametrize("resource", ["kill", "control", "bus"])
def test_close_error_is_sticky_and_descriptor_is_never_retried(scope_kernel, resource):
    owner = _started(scope_kernel)
    if resource == "kill":
        descriptor = owner._fds["kill"]
        scope_kernel.kernel.close_failure.add(descriptor)
    elif resource == "control":
        descriptor = scope_kernel.controls[0].fileno()
        scope_kernel.controls[0].close_failed = True
    else:
        descriptor = None
        scope_kernel.bus.close_failed = True
    assert owner.finish(deadline=time.monotonic() + 1) is False
    assert owner.leader_reaped and not owner.released
    assert owner.cleanup_status == "scope_release_failed"
    closed = list(scope_kernel.kernel.closed)
    assert owner.finish(deadline=time.monotonic() + 1) is False
    assert scope_kernel.kernel.closed == closed
    if descriptor is not None:
        assert scope_kernel.kernel.closed.count(descriptor) == 1
    assert scope_kernel.bus.close_calls == 1


def test_unconfirmed_helper_identity_never_reaps_by_numeric_pid(scope_kernel, monkeypatch):
    def unavailable(pid):
        raise OSError("private proc detail")

    monkeypatch.setattr(linux_scope, "LinuxOwnedSession", unavailable)
    owner = linux_scope.LinuxScopeProcessOwner()
    with pytest.raises(linux_scope.LinuxScopeError, match="supervisor_identity_unconfirmed"):
        owner.start(["/selected/codex"], cwd="/workspace", env={})
    assert owner.process is scope_kernel.process
    assert owner.finish(deadline=time.monotonic() + .01) is False
    assert scope_kernel.controls[0].shutdown_called
    assert not scope_kernel.process.wait_calls and not owner.released
    assert not scope_kernel.bus.closed


def test_foreign_reap_after_exit_observation_prevents_numeric_wait(scope_kernel, monkeypatch):
    owner = _started(scope_kernel)
    owner.signal_stop()
    assert owner.has_exited()

    scope_kernel.kernel.foreign_reaped = True
    assert owner.finish(deadline=time.monotonic() + 1) is False
    assert not scope_kernel.process.wait_calls and not owner.leader_reaped and not owner.released
    assert not scope_kernel.bus.closed


def test_queued_scope_can_be_inactive_until_start_job_runs(scope_kernel, monkeypatch):
    original = scope_kernel.bus.property
    inactive_left = 2

    def property_value(path, interface, name, *, deadline):
        nonlocal inactive_left
        if name == "ActiveState" and inactive_left:
            inactive_left -= 1
            return "inactive"
        return original(path, interface, name, deadline=deadline)

    monkeypatch.setattr(scope_kernel.bus, "property", property_value)
    owner = _started(scope_kernel)
    assert scope_kernel.controls[0].sent and not inactive_left
    assert owner.finish(deadline=time.monotonic() + 1) is True


@pytest.mark.parametrize("code,status,expected", [(1, 47, 47), (2, 9, -9), (3, 11, -11)])
def test_original_pidfd_exit_status_sets_popen_returncode(scope_kernel, code, status, expected):
    owner = _started(scope_kernel)
    scope_kernel.kernel.reap_code = code
    scope_kernel.kernel.reap_status = status
    assert owner.finish(deadline=time.monotonic() + 1) is True
    assert owner.process.returncode == expected and not scope_kernel.process.wait_calls


def test_expired_startup_budget_never_sends_activation(scope_kernel, monkeypatch):
    now = [1.0]
    monkeypatch.setattr(linux_scope, "time", SimpleNamespace(monotonic=lambda: now[0], sleep=lambda _: None))
    owner = linux_scope.LinuxScopeProcessOwner()
    original = owner._prepare_group

    def prepare(deadline):
        original(deadline)
        now[0] = deadline + .1

    monkeypatch.setattr(owner, "_prepare_group", prepare)
    with pytest.raises(linux_scope.LinuxScopeError, match="supervisor_activation_timeout"):
        owner.start(["/selected/codex"], cwd="/workspace", env={})
    assert not scope_kernel.controls[0].sent and not owner._activation_possible
    assert owner.finish(deadline=now[0] + 1) is True


@pytest.mark.parametrize("elapsed", [3.0, 9.0])
def test_acknowledgement_uses_remaining_startup_budget(scope_kernel, monkeypatch, elapsed):
    now = [1.0]
    monkeypatch.setattr(linux_scope, "time", SimpleNamespace(monotonic=lambda: now[0], sleep=lambda _: None))
    original = scope_kernel.controls[0].sendmsg

    def delayed(parts, ancillary):
        result = original(parts, ancillary)
        now[0] += elapsed
        return result

    monkeypatch.setattr(scope_kernel.controls[0], "sendmsg", delayed)
    owner = linux_scope.LinuxScopeProcessOwner()
    if elapsed > linux_scope.STARTUP_TIMEOUT:
        with pytest.raises(linux_scope.LinuxScopeError, match="supervisor_activation_timeout"):
            owner.start(["/selected/codex"], cwd="/workspace", env={})
        assert owner._activation_possible
    else:
        owner.start(["/selected/codex"], cwd="/workspace", env={})
        assert scope_kernel.controls[0].timeouts[:2] == [8.0, 5.0]
    assert owner.finish(deadline=now[0] + 1) is True
    assert "cleanup" not in scope_kernel.kernel.session_calls


def _exit_packet(owner, *, indication=0, value=0, nonce=None, pid=None, ticks=None):
    identity = owner.target_status.identity
    return linux_scope.EXIT_PACKET.pack(
        linux_scope.TARGET_EXIT, nonce if nonce is not None else bytes.fromhex(identity.launch_nonce),
        identity.pid if pid is None else pid, identity.start_ticks if ticks is None else ticks,
        indication, value)


def _queue_packet(scope_kernel, packet, *, flags=0, ancillary=None):
    scope_kernel.controls[0].received.append((packet, ancillary or [], flags, None))


@pytest.mark.parametrize("indication,value,returncode,core_dumped", [
    (0, 0, 0, False), (0, 37, 37, False), (1, 15, -15, False), (2, 11, -11, True),
])
def test_target_receipt_is_separate_from_guardian_status(scope_kernel, indication, value, returncode, core_dumped):
    owner = _started(scope_kernel)
    previous = owner.target_status
    _queue_packet(scope_kernel, _exit_packet(owner, indication=indication, value=value))
    status = owner.poll_target_status()
    assert previous.exit_receipt is None and previous.error_code is None
    assert status.identity is previous.identity and status.error_code is None
    assert status.exit_receipt.returncode == returncode
    assert status.exit_receipt.core_dumped is core_dumped
    assert not owner.leader_reaped and not owner.released
    assert not scope_kernel.process.wait_calls and not scope_kernel.kernel.writes
    with pytest.raises(FrozenInstanceError):
        status.identity.pid = 999
    with pytest.raises(FrozenInstanceError):
        status.exit_receipt.exit_code = 1
    with pytest.raises(FrozenInstanceError):
        status.error_code = "fake"
    assert owner.finish(deadline=time.monotonic() + 1) is True
    assert owner.process.returncode == -9
    assert owner.target_status == status


def test_target_can_exit_before_parent_start_returns(scope_kernel):
    control = scope_kernel.controls[0]

    def exited(nonce):
        packet = linux_scope.EXIT_PACKET.pack(linux_scope.TARGET_EXIT, nonce, 733, 4242, 0, 19)
        control.received.append((packet, [], 0, None))
        scope_kernel.kernel.prune()

    control.on_activation = exited
    owner = _started(scope_kernel)
    assert owner.target_status.exit_receipt.returncode == 19
    assert owner.target_status.error_code is None
    assert owner.has_exited() and not owner.leader_reaped
    assert owner.finish(deadline=time.monotonic() + 1) is True
    assert owner.target_status.exit_receipt.returncode == 19 and owner.process.returncode == -9


@pytest.mark.parametrize("kind", ["nonce", "guardian_pid", "zero_pid", "ticks", "future_exit"])
def test_start_rejects_untrusted_target_identity_but_retains_cleanup(scope_kernel, kind):
    control = scope_kernel.controls[0]

    def corrupt(nonce):
        if kind == "future_exit":
            packet = linux_scope.EXIT_PACKET.pack(linux_scope.TARGET_EXIT, nonce, 733, 4242, 0, 0)
        else:
            if kind == "nonce":
                nonce = bytes([nonce[0] ^ 1]) + nonce[1:]
            pid = 314 if kind == "guardian_pid" else 0 if kind == "zero_pid" else 733
            ticks = 0 if kind == "ticks" else 4242
            packet = linux_scope.IDENTITY_PACKET.pack(linux_scope.ACTIVATED, nonce, pid, ticks)
        control.received[0] = (packet, [], 0, None)

    control.on_activation = corrupt
    owner = linux_scope.LinuxScopeProcessOwner()
    with pytest.raises(linux_scope.LinuxScopeError, match="supervisor_activation_failed"):
        owner.start(["/selected/codex"], cwd="/workspace", env={})
    assert owner.target_status.error_code == "target_status_protocol_error"
    assert owner.target_status.exit_receipt is None and owner.target_status.identity is None
    assert owner.finish(deadline=time.monotonic() + 1) is True
    assert owner.released and "target_status_protocol_error" not in owner.issue_codes


def test_activation_timeout_does_not_claim_live_target_status_unknown(scope_kernel):
    control = scope_kernel.controls[0]
    control.on_activation = lambda nonce: control.received.__setitem__(
        0, TimeoutError("activation read timed out"))
    owner = linux_scope.LinuxScopeProcessOwner()
    with pytest.raises(linux_scope.LinuxScopeError, match="supervisor_activation_failed"):
        owner.start(["/selected/codex"], cwd="/workspace", env={})
    assert not owner.has_exited() and not owner._target_channel_closed
    assert owner.target_status.error_code == "target_status_transport_failed"
    assert control.timeouts[-1] > 0
    before = len(control.recv_calls)
    snapshot = owner.poll_target_status()
    assert snapshot.error_code == "target_status_transport_failed"
    assert len(control.recv_calls) == before + 1 and control.timeouts[-1] == 0.0
    assert owner.finish(deadline=time.monotonic() + 1) is True
    assert owner.released and owner.target_status.exit_receipt is None


@pytest.mark.parametrize("kind", [
    "nonce", "pid", "ticks", "zero_signal", "large_signal", "large_exit", "indication", "oversize", "short",
])
def test_bad_target_receipt_never_becomes_success(scope_kernel, kind):
    owner = _started(scope_kernel)
    changes = {}
    if kind == "nonce":
        nonce = bytes.fromhex(owner.target_status.identity.launch_nonce)
        changes["nonce"] = bytes([nonce[0] ^ 1]) + nonce[1:]
    elif kind == "pid":
        changes["pid"] = owner.target_status.identity.pid + 1
    elif kind == "ticks":
        changes["ticks"] = owner.target_status.identity.start_ticks + 1
    elif kind == "zero_signal":
        changes.update(indication=1, value=0)
    elif kind == "large_signal":
        changes.update(indication=1, value=65)
    elif kind == "large_exit":
        changes["value"] = 256
    elif kind == "indication":
        changes["indication"] = 3
    packet = _exit_packet(owner, **changes)
    if kind == "oversize":
        packet += b"x" * linux_scope.MAX_CONTROL_PACKET_BYTES
    elif kind == "short":
        packet = packet[:-1]
    _queue_packet(scope_kernel, packet)
    status = owner.poll_target_status()
    assert status.error_code == "target_status_protocol_error" and status.exit_receipt is None
    assert not owner.released
    _queue_packet(scope_kernel, _exit_packet(owner))
    assert owner.poll_target_status().exit_receipt is None  # No resurrection.
    assert owner.finish(deadline=time.monotonic() + 1) is True


@pytest.mark.parametrize("duplicate", ["start", "exit"])
def test_extra_packet_rejects_status_without_erasing_received_fact(scope_kernel, duplicate):
    owner = _started(scope_kernel)
    receipt_packet = _exit_packet(owner, value=0)
    _queue_packet(scope_kernel, receipt_packet)
    accepted = owner.poll_target_status()
    if duplicate == "exit":
        packet = receipt_packet
    else:
        identity = accepted.identity
        packet = linux_scope.IDENTITY_PACKET.pack(
            linux_scope.ACTIVATED, bytes.fromhex(identity.launch_nonce), identity.pid, identity.start_ticks)
    _queue_packet(scope_kernel, packet)
    failed = owner.poll_target_status()
    assert failed.error_code == "target_status_protocol_error"
    assert failed.exit_receipt is accepted.exit_receipt
    assert accepted.error_code is None  # Earlier immutable snapshots stay intact.
    assert owner.finish(deadline=time.monotonic() + 1) is True


@pytest.mark.parametrize("first", ["reset", "eof"])
def test_queued_receipt_survives_one_peer_end_before_dequeue(scope_kernel, first):
    owner = _started(scope_kernel)
    control = scope_kernel.controls[0]
    control.received.append(ConnectionResetError(errno.ECONNRESET, "peer gone") if first == "reset"
                            else (b"", [], 0, None))
    _queue_packet(scope_kernel, _exit_packet(owner, value=7))
    _queue_packet(scope_kernel, b"")
    _queue_packet(scope_kernel, b"")
    status = owner.poll_target_status()
    assert status.exit_receipt.returncode == 7 and status.error_code is None
    assert owner.finish(deadline=time.monotonic() + 1) is True
    reads = len(control.recv_calls)
    assert owner.poll_target_status() is status
    assert len(control.recv_calls) == reads


def test_live_idle_status_is_pending_not_unknown(scope_kernel):
    owner = _started(scope_kernel)
    for _ in range(3):
        status = owner.poll_target_status()
        assert status.identity is not None and status.exit_receipt is None and status.error_code is None
    assert not owner.has_exited() and not scope_kernel.kernel.writes


def test_cancel_has_unknown_target_status_and_independent_cleanup(scope_kernel):
    owner = _started(scope_kernel)
    scope_kernel.kernel.reap_code, scope_kernel.kernel.reap_status = 1, 0
    owner.signal_stop()
    assert owner.finish(deadline=time.monotonic() + 1) is True
    assert owner.released and owner.process.returncode == 0
    assert owner.target_status.exit_receipt is None
    assert owner.target_status.error_code == "target_status_unknown"
    assert not owner.issue_codes


def test_finish_drains_receipt_before_closing_private_channel(scope_kernel, monkeypatch):
    owner = _started(scope_kernel)
    control = scope_kernel.controls[0]
    close = control.close

    def assert_dequeued():
        assert owner.target_status.exit_receipt.returncode == 23
        close()

    monkeypatch.setattr(control, "close", assert_dequeued)
    shutdown = control.shutdown

    def queued_on_shutdown(how):
        _queue_packet(scope_kernel, _exit_packet(owner, value=23))
        shutdown(how)

    monkeypatch.setattr(control, "shutdown", queued_on_shutdown)
    assert owner.finish(deadline=time.monotonic() + 1) is True
    assert owner.target_status.error_code is None and control.closed


@pytest.mark.parametrize("flags", [0x20, 0x08])
def test_truncated_control_frame_is_status_error_only(scope_kernel, flags):
    owner = _started(scope_kernel)
    _queue_packet(scope_kernel, _exit_packet(owner), flags=flags)
    assert owner.poll_target_status().error_code == "target_status_protocol_error"
    assert owner.finish(deadline=time.monotonic() + 1) is True


def test_unexpected_returned_descriptor_is_closed_once(scope_kernel):
    owner = _started(scope_kernel)
    descriptor = scope_kernel.kernel.allocate(SimpleNamespace(path="unexpected", kind="pidfd", pid=900))
    ancillary = [(1, 1, array.array("i", [descriptor]).tobytes())]
    _queue_packet(scope_kernel, _exit_packet(owner), ancillary=ancillary)
    assert owner.poll_target_status().error_code == "target_status_protocol_error"
    assert scope_kernel.kernel.closed.count(descriptor) == 1
    assert owner.finish(deadline=time.monotonic() + 1) is True
    assert scope_kernel.kernel.closed.count(descriptor) == 1


def test_poll_budget_cannot_drain_an_unbounded_bad_stream(scope_kernel):
    owner = _started(scope_kernel)
    control = scope_kernel.controls[0]
    for _ in range(linux_scope.MAX_CONTROL_RECVS * 3):
        _queue_packet(scope_kernel, b"bad")
    before = len(control.recv_calls)
    assert owner.poll_target_status().error_code == "target_status_protocol_error"
    assert len(control.recv_calls) - before == linux_scope.MAX_CONTROL_RECVS
    assert len(control.received) == linux_scope.MAX_CONTROL_RECVS * 2
    assert owner.finish(deadline=time.monotonic() + 1) is True


def test_live_drain_budget_can_continue_and_reject_queued_duplicate(scope_kernel):
    owner = _started(scope_kernel)
    control = scope_kernel.controls[0]
    packet = _exit_packet(owner, value=12)
    _queue_packet(scope_kernel, packet)
    control.received.extend(InterruptedError() for _ in range(linux_scope.MAX_CONTROL_RECVS - 1))
    _queue_packet(scope_kernel, packet)
    accepted = owner.poll_target_status()
    assert accepted.exit_receipt.returncode == 12 and accepted.error_code is None
    assert len(control.received) == 1
    failed = owner.poll_target_status()
    assert failed.exit_receipt is accepted.exit_receipt
    assert failed.error_code == "target_status_protocol_error"
    assert owner.finish(deadline=time.monotonic() + 1) is True


@pytest.mark.parametrize("prefix", ["interrupted", "reset"])
def test_final_drain_budget_cannot_claim_success_with_unchecked_tail(scope_kernel, monkeypatch, prefix):
    owner = _started(scope_kernel)
    control = scope_kernel.controls[0]
    reap = owner._reap_supervisor

    def reap_with_queued_tail():
        reap()
        control.received.append(InterruptedError() if prefix == "interrupted" else
                                ConnectionResetError(errno.ECONNRESET, "peer gone"))
        packet = _exit_packet(owner, value=18)
        _queue_packet(scope_kernel, packet)
        control.received.extend(InterruptedError() for _ in range(linux_scope.MAX_CONTROL_RECVS - 2))
        _queue_packet(scope_kernel, packet)  # The final budget must not hide this extra frame.

    monkeypatch.setattr(owner, "_reap_supervisor", reap_with_queued_tail)
    assert owner.finish(deadline=time.monotonic() + 1) is True
    status = owner.target_status
    assert status.exit_receipt.returncode == 18
    assert status.error_code == "target_status_drain_incomplete"
    assert owner.released and owner.leader_reaped and not owner.issue_codes
    assert len(control.received) == 1 and control.closed
    reads = len(control.recv_calls)
    assert owner.poll_target_status() is status and len(control.recv_calls) == reads


def test_poll_returns_atomic_snapshot_without_waiting_for_owner_lock(scope_kernel):
    owner = _started(scope_kernel)
    holding, release = threading.Event(), threading.Event()

    def hold():
        with owner._lock:
            holding.set()
            release.wait(2)

    thread = threading.Thread(target=hold)
    thread.start()
    try:
        assert holding.wait(2)
        before = len(scope_kernel.controls[0].recv_calls)
        snapshot = owner.target_status
        assert owner.poll_target_status() is snapshot
        assert len(scope_kernel.controls[0].recv_calls) == before
    finally:
        release.set()
        thread.join(2)
    assert not thread.is_alive()


_native_scope_enabled = sys.platform == "linux" and os.environ.get("SCREPH_TEST_LINUX_CGROUP") == "1"


@pytest.mark.skipif(not _native_scope_enabled,
                   reason="requires Linux and SCREPH_TEST_LINUX_CGROUP=1 with an existing user manager")
def test_native_scope_kills_new_session_and_concurrent_forks(tmp_path):
    """No real CLI, account, network or host configuration is involved."""
    marker = tmp_path / "descendant.json"
    writes = tmp_path / "writes"
    descendant = (
        "import os,sys,time,json;from pathlib import Path;"
        "Path(sys.argv[1]).write_text(json.dumps({'pid':os.getpid(),'sid':os.getsid(0)}));"
        "\nwhile True:\n"
        " with open(sys.argv[2],'ab',buffering=0) as output: output.write(b'x')\n"
        " child=os.fork()\n"
        " if child==0: os.setsid();time.sleep(60);os._exit(0)\n"
        " time.sleep(.02)\n"
    )
    target = (
        "import subprocess,sys,time;subprocess.Popen([sys.executable,'-c',sys.argv[1],sys.argv[2],sys.argv[3]],"
        "start_new_session=True);time.sleep(60)"
    )
    owner = linux_scope.LinuxScopeProcessOwner()
    try:
        owner.start([sys.executable, "-c", target, descendant, str(marker), str(writes)],
                    cwd=str(tmp_path), env=dict(os.environ))
        deadline = time.monotonic() + 3
        while not marker.exists() and time.monotonic() < deadline:
            time.sleep(.01)
        assert marker.exists(), "selected target failed to create the escape fixture"
        identity = json.loads(marker.read_text())
        assert identity["sid"] == identity["pid"] and identity["sid"] != owner.process.pid
        owner.signal_stop()
        assert owner.finish(deadline=time.monotonic() + 3), owner.issue_codes
        assert owner.leader_reaped and owner.released and owner.cleanup_status == "cgroup_empty"
        before = writes.stat().st_size
        time.sleep(.1)
        assert writes.stat().st_size == before
        proc = Path("/proc") / str(identity["pid"]) / "stat"
        if proc.exists():
            assert proc.read_text().rsplit(")", 1)[1].split()[0] in {"Z", "X", "x"}
    finally:
        if owner.process is not None and not owner.released:
            assert owner.finish(deadline=time.monotonic() + 3), owner.issue_codes


@pytest.mark.skipif(not _native_scope_enabled,
                   reason="requires Linux and SCREPH_TEST_LINUX_CGROUP=1 with an existing user manager")
def test_native_supervisor_kills_scope_when_owner_dies(tmp_path):
    result = tmp_path / "owner.json"
    marker = tmp_path / "target.json"
    writes = tmp_path / "writes"
    repo = Path(__file__).resolve().parents[1]
    target = (
        "import os,sys,time,json;from pathlib import Path;os.setsid();"
        "Path(sys.argv[1]).write_text(json.dumps({'pid':os.getpid()}));"
        "\nwhile True:\n"
        " with open(sys.argv[2],'ab',buffering=0) as stream: stream.write(b'x')\n"
        " time.sleep(.01)\n"
    )
    harness = (
        "import os,sys,time,json;from pathlib import Path;"
        "from screph_process.linux_scope import LinuxScopeProcessOwner,LinuxScopeError;"
        "owner=LinuxScopeProcessOwner();result=Path(sys.argv[1]);"
        "\ntry:\n"
        " owner.start([sys.executable,'-c',sys.argv[2],sys.argv[3],sys.argv[4]],cwd=sys.argv[5],env=dict(os.environ))\n"
        "except LinuxScopeError as error:\n"
        " complete=owner.finish(deadline=time.monotonic()+3) if owner.process else owner.released\n"
        " result.write_text(json.dumps({'unavailable':error.code,'complete':complete,'activated':owner._activation_possible}))\n"
        " sys.exit(0)\n"
        "result.write_text(json.dumps({'supervisor':owner.process.pid}))\n"
        "sys.stdin.read(1)\n"
    )
    parent = subprocess.Popen([sys.executable, "-c", harness, str(result), target, str(marker),
                               str(writes), str(tmp_path)], cwd=str(repo), stdin=subprocess.PIPE,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        deadline = time.monotonic() + 12
        while not result.exists() and time.monotonic() < deadline:
            time.sleep(.02)
        assert result.exists(), "owner harness did not report startup"
        receipt = json.loads(result.read_text())
        if "unavailable" in receipt:
            assert receipt["complete"], receipt
            pytest.fail("opt-in native scope startup failed: " + receipt["unavailable"])
        while not marker.exists() and time.monotonic() < deadline:
            time.sleep(.01)
        assert marker.exists()
        identity = json.loads(marker.read_text())
        os.kill(parent.pid, signal.SIGKILL)
        parent.wait(timeout=3)
        proc = Path("/proc") / str(identity["pid"]) / "stat"
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            if not proc.exists() or proc.read_text().rsplit(")", 1)[1].split()[0] in {"Z", "X", "x"}:
                break
            time.sleep(.02)
        else:
            pytest.fail("live target survived owner death")
        before = writes.stat().st_size
        time.sleep(.1)
        assert writes.stat().st_size == before
    finally:
        if parent.poll() is None:
            # Graceful harness EOF first lets the worker kill its own group.
            parent.stdin.close()
            parent.wait(timeout=3)
        elif parent.stdin is not None:
            parent.stdin.close()
