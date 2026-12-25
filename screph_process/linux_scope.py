"""Own a Linux native process tree through one referenced cgroup-v2 scope.

The trusted supervisor cannot execute the selected command until it receives
the original cgroup.kill capability over a private socket. Numeric PIDs, new
sessions and process-group snapshots never replace that authority after the
activation packet might have been sent. This manages lifetime, not sandboxing.
"""
from __future__ import annotations

import array
import ctypes
import errno
import inspect
import io
import math
import os
import posixpath
import signal
import socket
import stat
import struct
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from screph_process import linux_scope_contracts as target_contracts
from .linux_scope_bus import LinuxScopeError, SystemdUserScopeBus
from .linux_scope_recovery import (
    LinuxScopeRecoveryError, LinuxScopeRecoveryIdentity, capture_recovery_identity,
)
from .linux_session import LinuxOwnedSession, require_linux_session_support


CGROUP_MOUNT = "/sys/fs/cgroup"
CGROUP2_SUPER_MAGIC = 0x63677270
UNIT_INTERFACE = "org.freedesktop.systemd1.Unit"
STARTUP_TIMEOUT = 8.0
POLL_INTERVAL = .02
# Network byte order, no native alignment: tag[4], nonce[16], PID uint32,
# start_ticks uint64, then (only for exit) kind uint8 and status uint32.
ACTIVATE = b"ACT2"
ACTIVATED = b"ACK2"
TARGET_EXIT = b"EXT2"
ACTIVATION_PACKET = struct.Struct("!4s16s")
IDENTITY_PACKET = struct.Struct("!4s16sIQ")
EXIT_PACKET = struct.Struct("!4s16sIQBI")
MAX_CONTROL_PACKET_BYTES = 64
MAX_CONTROL_RECVS = 5


@dataclass(frozen=True)
class _FileIdentity:
    device: int
    inode: int
    mount_id: int


def _filesystem_magic(descriptor: int) -> int:
    # Only the first native long (f_type) is inspected. A deliberately oversized
    # buffer avoids depending on the other architecture-specific statfs fields.
    native = ctypes.CDLL(None, use_errno=True)
    native.fstatfs.argtypes = [ctypes.c_int, ctypes.c_void_p]
    native.fstatfs.restype = ctypes.c_int
    result = ctypes.create_string_buffer(256)
    if native.fstatfs(descriptor, ctypes.byref(result)) != 0:
        raise LinuxScopeError("cgroup_filesystem_unconfirmed")
    return ctypes.c_long.from_buffer(result).value


def _fd_mount_id(descriptor: int) -> int:
    raw = Path(f"/proc/self/fdinfo/{descriptor}").read_text(encoding="ascii")
    matches = [line.split(":", 1)[1].strip() for line in raw.splitlines()
               if line.startswith("mnt_id:")]
    if len(matches) != 1 or not matches[0].isdecimal() or int(matches[0]) <= 0:
        raise LinuxScopeError("cgroup_mount_unconfirmed")
    return int(matches[0])


def _mount_info() -> tuple[int, str, str]:
    """Require the full unified hierarchy at the fixed, non-symlink mount."""
    matches = []
    raw = Path("/proc/self/mountinfo").read_text(encoding="utf-8", errors="strict")
    for line in raw.splitlines():
        fields = line.split()
        if len(fields) < 10 or fields[4] != CGROUP_MOUNT:
            continue
        try:
            separator = fields.index("-", 6)
            matches.append((int(fields[0]), fields[3], fields[separator + 1]))
        except (ValueError, IndexError):
            raise LinuxScopeError("cgroup_mount_unconfirmed") from None
    if len(matches) != 1 or matches[0][1:] != ("/", "cgroup2"):
        # Subtree mounts and a foreign cgroup namespace cannot be correlated
        # safely with the user manager's ControlGroup contract here.
        raise LinuxScopeError("cgroup_mount_unavailable")
    return matches[0]


def _read_process_cgroup(pid: int) -> str:
    raw = Path(f"/proc/{pid}/cgroup").read_text(encoding="utf-8", errors="strict")
    paths = [line[3:] for line in raw.splitlines() if line.startswith("0::")]
    if len(paths) != 1:
        raise LinuxScopeError("supervisor_cgroup_unconfirmed")
    return paths[0]


def _supervisor_command(owner_fd: int, control_fd: int, command: list[str]) -> list[str]:
    arguments = [str(owner_fd), str(control_fd), "--", *command]
    if getattr(sys, "frozen", False) or "__compiled__" in globals():
        return [sys.executable, "--internal-linux-process-supervisor", *arguments]
    entry = Path(__file__).resolve().with_name("linux_scope_worker.py")
    if not entry.is_file():
        raise LinuxScopeError("supervisor_entry_unavailable")
    return [sys.executable, "-I", "-u", str(entry), *arguments]


class LinuxScopeProcessOwner:
    """One process owner; construction has no OS effects and never spawns.

    ``process`` remains available after a post-spawn startup failure. Callers
    must retain this object until ``finish`` has proved cleanup and released
    every capability. Callers must not poll, reap or signal Popen directly;
    final reap uses the original supervisor pidfd and updates its returncode.
    """

    def __init__(self):
        self.process: subprocess.Popen | None = None
        self._lock = threading.RLock()
        self._activation_lock = threading.Lock()
        self._stop_requested = threading.Event()
        self._started = False
        self._bus: SystemdUserScopeBus | None = None
        self._bus_close_attempted = False
        self._session: LinuxOwnedSession | None = None
        self._session_close_attempted = False
        self._control: socket.socket | None = None
        self._child_control: socket.socket | None = None
        self._fds: dict[str, int] = {}
        self._identities: dict[str, _FileIdentity] = {}
        self._directory_names: list[str] = []
        self._parent_name = ""
        self._group_basename = ""
        self._control_group = ""
        self._unit_name = ""
        self._unit_path = ""
        self._invocation: bytes | None = None
        self._kill_authority_verified = False
        self._activation_possible = False
        self._tree_empty = False
        self._leader_reaped = False
        self._released = False
        self._cleanup_status = "not_started"
        self._issues: set[str] = set()
        self._sticky_issues: set[str] = set()
        self._target_nonce: bytes | None = None
        self._target_status = target_contracts.LinuxScopeTargetStatus()
        self._target_reset_retried = False
        self._target_eof_retried = False
        self._target_channel_closed = False
        self._target_nonblocking = False

    @property
    def target_status(self) -> target_contracts.LinuxScopeTargetStatus:
        # Replacement is atomic; readers never assemble fields across updates.
        # No lock/native wait, including while another thread starts or closes.
        return self._target_status

    def poll_target_status(self) -> target_contracts.LinuxScopeTargetStatus:
        """Bounded nonblocking private-channel observation, never a reap."""
        if not self._lock.acquire(blocking=False):
            return self._target_status
        try:
            self._drain_target_status()
            return self._target_status
        finally:
            self._lock.release()

    def _target_error(self, code: str) -> None:
        status = self._target_status
        if status.error_code is None:
            self._target_status = target_contracts.LinuxScopeTargetStatus(status.identity, status.exit_receipt, code)

    def _accept_target_packet(self, packet: bytes) -> None:
        status = self._target_status
        if status.error_code is not None:
            return  # A corrupt stream cannot regain target-status authority.
        try:
            if len(packet) == IDENTITY_PACKET.size:
                kind, nonce, pid, ticks = IDENTITY_PACKET.unpack(packet)
                if kind != ACTIVATED or nonce != self._target_nonce or status.identity is not None:
                    raise ValueError
                identity = target_contracts.LinuxScopeTargetIdentity(pid, ticks, nonce.hex())
                if self.process is None or pid == self.process.pid:
                    raise ValueError
                self._target_status = target_contracts.LinuxScopeTargetStatus(identity)
            elif len(packet) == EXIT_PACKET.size:
                kind, nonce, pid, ticks, indication, value = EXIT_PACKET.unpack(packet)
                identity = target_contracts.LinuxScopeTargetIdentity(pid, ticks, nonce.hex())
                if (kind != TARGET_EXIT or nonce != self._target_nonce or identity != status.identity
                        or status.exit_receipt is not None or indication not in {0, 1, 2}):
                    raise ValueError
                identity = status.identity
                receipt = target_contracts.LinuxScopeTargetExitReceipt(
                    identity, exit_code=value if indication == 0 else None,
                    termination_signal=value if indication else None, core_dumped=indication == 2)
                self._target_status = target_contracts.LinuxScopeTargetStatus(identity, receipt)
            else:
                raise ValueError
        except (ValueError, struct.error):
            self._target_error("target_status_protocol_error")

    def _recv_target_packet(self, *, flags: int) -> bytes:
        assert self._control is not None
        packet, ancillary, message_flags, _ = self._control.recvmsg(
            MAX_CONTROL_PACKET_BYTES + 1, socket.CMSG_SPACE(4 * array.array("i").itemsize),
            flags | socket.MSG_CMSG_CLOEXEC)
        # The guardian never sends descriptors. Retire any unexpected received
        # rights once; their numeric values must never be retried after close.
        for level, kind, raw in ancillary:
            if level == socket.SOL_SOCKET and kind == socket.SCM_RIGHTS:
                descriptors = array.array("i")
                descriptors.frombytes(raw[:len(raw) - len(raw) % descriptors.itemsize])
                for descriptor in descriptors:
                    try:
                        os.close(descriptor)
                    except OSError:
                        self._issue("scope_descriptor_close_failed", sticky=True)
        if (ancillary or message_flags & (socket.MSG_TRUNC | socket.MSG_CTRUNC)
                or len(packet) > MAX_CONTROL_PACKET_BYTES):
            self._target_error("target_status_protocol_error")
            return b"invalid"
        return packet

    def _observe_target_channel_end(self, *, reset: bool) -> bool:
        # A queued packet can survive peer death. In particular the first
        # ECONNRESET can precede dequeue on Linux; retry once before declaring
        # this private channel lost. EOF receives one bounded retry as well.
        attribute = "_target_reset_retried" if reset else "_target_eof_retried"
        if not getattr(self, attribute):
            setattr(self, attribute, True)
            return False
        self._target_channel_closed = True
        return True

    def _drain_target_status(self, *, final: bool = False) -> None:
        if self._control is not None and not self._target_channel_closed:
            if not self._target_nonblocking:
                # A startup failure can leave a positive Python socket timeout;
                # MSG_DONTWAIT alone does not bypass Python's timeout poll.
                try:
                    self._control.settimeout(0.0)
                    self._target_nonblocking = True
                except OSError:
                    self._target_error("target_status_transport_failed")
                    return
            for _ in range(MAX_CONTROL_RECVS):
                try:
                    packet = self._recv_target_packet(flags=socket.MSG_DONTWAIT)
                except InterruptedError:
                    continue
                except BlockingIOError:
                    break
                except OSError as error:
                    if error.errno == errno.ECONNRESET:
                        if self._observe_target_channel_end(reset=True):
                            break
                        continue
                    self._target_error("target_status_transport_failed")
                    break
                if not packet:
                    if self._observe_target_channel_end(reset=False):
                        break
                    continue
                self._accept_target_packet(packet)
            else:
                if final:
                    # Without EAGAIN or confirmed peer end this budget cannot
                    # exclude an extra/duplicate packet. Cleanup can release
                    # independently, but this snapshot cannot claim success.
                    self._target_error("target_status_drain_incomplete")
        if (final or self._target_channel_closed) and self._activation_possible:
            if self._target_status.exit_receipt is None:
                self._target_error("target_status_unknown")

    def _receive_target_start(self, deadline: float) -> None:
        assert self._control is not None
        for _ in range(MAX_CONTROL_RECVS):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self._target_error("target_status_transport_failed")
                raise LinuxScopeError("supervisor_activation_timeout")
            self._control.settimeout(remaining)
            try:
                packet = self._recv_target_packet(flags=0)
            except InterruptedError:
                continue
            except OSError as error:
                if error.errno == errno.ECONNRESET:
                    if not self._observe_target_channel_end(reset=True):
                        continue
                    self._target_error("target_status_unknown")
                else:
                    # A timeout does not prove that the guardian/channel died.
                    self._target_error("target_status_transport_failed")
                raise LinuxScopeError("supervisor_activation_failed") from None
            if not packet:
                if not self._observe_target_channel_end(reset=False):
                    continue
                self._target_error("target_status_unknown")
                raise LinuxScopeError("supervisor_activation_failed")
            self._accept_target_packet(packet)
            if self._target_status.error_code is not None or self._target_status.identity is None:
                raise LinuxScopeError("supervisor_activation_failed")
            return
        self._target_error("target_status_transport_failed")
        raise LinuxScopeError("supervisor_activation_failed")

    @property
    def leader_reaped(self) -> bool:
        with self._lock:
            return self._leader_reaped

    @property
    def cleanup_status(self) -> str:
        with self._lock:
            return self._cleanup_status

    @property
    def released(self) -> bool:
        with self._lock:
            return self._released

    @property
    def issue_codes(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(sorted(self._issues | self._sticky_issues))

    def _issue(self, code: str, *, sticky: bool = False) -> None:
        (self._sticky_issues if sticky else self._issues).add(code)

    @staticmethod
    def _safe_code(exc: BaseException, default: str) -> str:
        # Only our typed control port can supply a diagnostic code. Never
        # include commands, environment, paths or native exception text.
        code = getattr(exc, "code", None) if isinstance(
            exc, (LinuxScopeError, LinuxScopeRecoveryError)) else None
        if (isinstance(code, str) and len(code) <= 80
                and code and all(char in "abcdefghijklmnopqrstuvwxyz0123456789_" for char in code)):
            return code
        return default

    def _close_fd(self, name: str) -> None:
        descriptor = self._fds.pop(name, None)
        if descriptor is None:
            return
        try:
            os.close(descriptor)
        except OSError:
            # Linux can release the descriptor before reporting close failure.
            # Retrying the number could close an unrelated reused descriptor.
            self._issue("scope_descriptor_close_failed", sticky=True)

    def _close_socket(self, attribute: str) -> None:
        control = getattr(self, attribute)
        setattr(self, attribute, None)
        if control is not None:
            try:
                control.close()
            except OSError:
                self._issue("scope_control_close_failed", sticky=True)

    def _open_fd(self, name: str, path: str, flags: int, *, directory: str | None = None) -> int:
        descriptor = os.open(path, flags, dir_fd=self._fds[directory] if directory else None)
        self._fds[name] = descriptor
        return descriptor

    def _identify(self, name: str, *, directory: bool = False) -> _FileIdentity:
        descriptor = self._fds[name]
        native = os.fstat(descriptor)
        if directory and not stat.S_ISDIR(native.st_mode):
            raise LinuxScopeError("cgroup_directory_unconfirmed")
        if _filesystem_magic(descriptor) != CGROUP2_SUPER_MAGIC:
            raise LinuxScopeError("cgroup_filesystem_unconfirmed")
        return _FileIdentity(native.st_dev, native.st_ino, _fd_mount_id(descriptor))

    def _capture(self, name: str, *, directory: bool = False) -> None:
        identity = self._identify(name, directory=directory)
        mount = self._identities.get("mount")
        if mount is not None and (identity.device, identity.mount_id) != (mount.device, mount.mount_id):
            raise LinuxScopeError("cgroup_mount_identity_changed")
        self._identities[name] = identity

    def _verify_fd(self, name: str, *, directory: bool = False) -> None:
        if self._identify(name, directory=directory) != self._identities.get(name):
            raise LinuxScopeError("cgroup_descriptor_identity_changed")

    def _verify_mount(self) -> None:
        self._verify_fd("mount", directory=True)
        expected = self._identities["mount"]
        current = os.stat(CGROUP_MOUNT, follow_symlinks=False)
        if (current.st_dev, current.st_ino) != (expected.device, expected.inode):
            raise LinuxScopeError("cgroup_mount_identity_changed")
        if _mount_info()[0] != expected.mount_id:
            raise LinuxScopeError("cgroup_mount_identity_changed")

    def _verify_group_directory(self) -> bool:
        """Return False only for anchored absence of the original directory."""
        self._verify_mount()
        for name in self._directory_names:
            self._verify_fd(name, directory=True)
        expected = self._identities["group"]
        try:
            current = os.stat(self._group_basename, dir_fd=self._fds[self._parent_name],
                              follow_symlinks=False)
        except FileNotFoundError:
            # cgroup-v2 forbids rename and rejects rmdir for populated groups.
            # The held parent and original directory identify that exact old
            # group. A missing cgroup.events entry alone proves nothing.
            return False
        if not stat.S_ISDIR(current.st_mode) or (current.st_dev, current.st_ino) != (
                expected.device, expected.inode):
            raise LinuxScopeError("cgroup_directory_identity_changed")
        return True

    def _read_fd(self, name: str, *, limit: int = 8192) -> bytes:
        self._verify_fd(name)
        descriptor = self._fds[name]
        os.lseek(descriptor, 0, os.SEEK_SET)
        value = os.read(descriptor, limit + 1)
        if len(value) > limit:
            raise LinuxScopeError("cgroup_control_invalid")
        return value

    def _property(self, name: str, deadline: float):
        if self._bus is None or not self._unit_path:
            raise LinuxScopeError("systemd_scope_identity_unconfirmed")
        return self._bus.property(self._unit_path, UNIT_INTERFACE, name, deadline=deadline)

    def _verify_unit(self, deadline: float, *, active: bool) -> str:
        invocation = self._property("InvocationID", deadline)
        if (not isinstance(invocation, bytes) or len(invocation) != 16
                or not any(invocation) or invocation != self._invocation):
            raise LinuxScopeError("systemd_scope_identity_changed")
        state = self._property("ActiveState", deadline)
        if not isinstance(state, str):
            raise LinuxScopeError("systemd_scope_invalid_reply")
        if active and state != "active":
            raise LinuxScopeError("systemd_scope_not_active")
        control_group = self._property("ControlGroup", deadline)
        if (control_group != self._control_group
                and not (state in {"inactive", "failed"} and control_group == "")):
            raise LinuxScopeError("systemd_scope_cgroup_changed")
        if self._property("InvocationID", deadline) != self._invocation:
            raise LinuxScopeError("systemd_scope_identity_changed")
        return state

    def _prepare_mount(self) -> None:
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
        self._open_fd("mount", CGROUP_MOUNT, flags)
        self._capture("mount", directory=True)
        if _mount_info()[0] != self._identities["mount"].mount_id:
            raise LinuxScopeError("cgroup_mount_identity_changed")
        self._verify_mount()

    def _prepare_group(self, deadline: float) -> None:
        assert self.process is not None and self._bus is not None
        self._bus.create(self._unit_name, self.process.pid, deadline=deadline)
        self._unit_path = self._bus.unit_path(self._unit_name, deadline=deadline)
        while True:
            state = self._property("ActiveState", deadline)
            if state == "active":
                break
            # StartTransientUnit returns the queued job before it necessarily
            # runs. A newly loaded scope can still be inactive at this point.
            if state not in {"inactive", "activating", "reloading"}:
                raise LinuxScopeError("systemd_scope_not_active")
            self._pause(deadline, "systemd_scope_timeout")
        self._invocation = self._property("InvocationID", deadline)
        if (not isinstance(self._invocation, bytes) or len(self._invocation) != 16
                or not any(self._invocation)):
            raise LinuxScopeError("systemd_scope_identity_unconfirmed")
        self._control_group = self._property("ControlGroup", deadline)
        group = self._control_group
        if (not isinstance(group, str) or not group.startswith("/")
                or len(group) > 4096 or "\x00" in group):
            raise LinuxScopeError("systemd_scope_cgroup_unconfirmed")
        components = group[1:].split("/")
        if (any(component in {"", ".", ".."} for component in components)
                or components[-1] != self._unit_name):
            raise LinuxScopeError("systemd_scope_cgroup_unconfirmed")
        if _read_process_cgroup(self.process.pid) != group:
            raise LinuxScopeError("supervisor_cgroup_unconfirmed")
        self._verify_owner_outside()
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
        previous = "mount"
        for index, component in enumerate(components):
            name = "group" if index == len(components) - 1 else f"ancestor_{index}"
            self._open_fd(name, component, flags, directory=previous)
            self._capture(name, directory=True)
            self._directory_names.append(name)
            if name == "group":
                self._parent_name, self._group_basename = previous, component
            previous = name
        for name, flags in (("type", os.O_RDONLY), ("kill", os.O_WRONLY), ("events", os.O_RDONLY)):
            self._open_fd(name, f"cgroup.{name}", flags | os.O_NOFOLLOW | os.O_CLOEXEC, directory="group")
            self._capture(name)
        if self._read_fd("type").strip() != b"domain":
            raise LinuxScopeError("cgroup_domain_required")
        self._read_populated()
        if not self._verify_group_directory():
            raise LinuxScopeError("cgroup_directory_removed_before_activation")
        self._verify_unit(deadline, active=True)
        if _read_process_cgroup(self.process.pid) != group or self.has_exited():
            raise LinuxScopeError("supervisor_cgroup_unconfirmed")
        self._verify_owner_outside()
        self._kill_authority_verified = True

    def _verify_owner_outside(self) -> None:
        owner_group = _read_process_cgroup(os.getpid())
        if (owner_group == self._control_group
                or owner_group.startswith(self._control_group + "/")):
            raise LinuxScopeError("scope_owner_inside_cgroup")

    def _recovery_unit_snapshot(self, unit_name: str, *, deadline: float) -> tuple[str, str]:
        if unit_name != self._unit_name:
            raise LinuxScopeError("systemd_scope_identity_changed")
        self._verify_unit(deadline, active=True)
        return self._invocation.hex(), self._control_group

    def _capture_recovery_identity(self, deadline: float) -> LinuxScopeRecoveryIdentity:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise LinuxScopeError("supervisor_activation_timeout")
        return capture_recovery_identity(
            self._fds["mount"], self._fds["group"],
            unit_name=self._unit_name, invocation_id=self._invocation.hex(),
            control_group=self._control_group, launch_nonce=self._target_nonce.hex(),
            unit_query=self._recovery_unit_snapshot, timeout=remaining,
        )

    def start(self, command: list[str], *, cwd: str, env: dict[str, str],
              stderr=subprocess.DEVNULL,
              before_activate: Callable[[LinuxScopeRecoveryIdentity], None] | None = None) -> None:
        """Start with stderr discarded, piped or sent to a borrowed binary file.

        The optional synchronous callback must durably commit the supplied
        recovery identity and return None before the target may execute. Its
        failure leaves the original gated guardian owned for explicit cleanup.
        Only this opt-in path requires the durable recovery capability profile.
        It runs under the owner lock and must not wait for another thread that
        calls this owner. Stop intent is latched before that lock is acquired
        and fences activation even when no durable callback is requested.
        A borrowed stderr file remains owned by the caller through cleanup.
        """
        with self._lock:
            if self._started:
                raise LinuxScopeError("scope_owner_already_started")
            self._started = True
            stage = "linux_scope_support_unavailable"
            try:
                if (not isinstance(command, (list, tuple)) or not command
                        or any(not isinstance(value, str) or "\x00" in value for value in command)
                        or not posixpath.isabs(command[0])):
                    raise LinuxScopeError("scope_command_invalid")
                if type(stderr) is int:
                    if stderr not in {subprocess.DEVNULL, subprocess.PIPE}:
                        raise LinuxScopeError("scope_stderr_invalid")
                else:
                    try:
                        valid_stderr = (
                            isinstance(stderr, (io.BufferedIOBase, io.RawIOBase))
                            and not stderr.closed and stderr.writable()
                            and stat.S_ISREG(os.fstat(stderr.fileno()).st_mode)
                        )
                    except (OSError, ValueError):
                        valid_stderr = False
                    if not valid_stderr:
                        raise LinuxScopeError("scope_stderr_invalid")
                if before_activate is not None and (
                        not callable(before_activate) or inspect.iscoroutinefunction(before_activate)):
                    raise LinuxScopeError("scope_activation_callback_invalid")
                if self._stop_requested.is_set():
                    raise LinuxScopeError("scope_activation_cancelled")
                require_linux_session_support()
                if any(not hasattr(os, name) for name in (
                        "P_PIDFD", "CLD_EXITED", "CLD_KILLED", "CLD_DUMPED")):
                    raise LinuxScopeError("linux_pidfd_wait_unavailable")
                self._prepare_mount()
                self._bus = SystemdUserScopeBus()
                self._target_nonce = uuid.uuid4().bytes
                self._unit_name = "screph-codex-" + uuid.uuid4().hex + ".scope"
                self._fds["child_owner"] = os.pidfd_open(os.getpid(), 0)
                try:
                    os.waitid(os.P_PIDFD, self._fds["child_owner"], os.WEXITED | os.WNOHANG | os.WNOWAIT)
                except ChildProcessError:
                    pass  # Our own process is not a child; P_PIDFD was accepted.
                except OSError:
                    raise LinuxScopeError("linux_pidfd_wait_unavailable") from None
                self._control, self._child_control = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
                child_fd = self._child_control.fileno()
                helper = _supervisor_command(self._fds["child_owner"], child_fd, list(command))
                stage = "supervisor_spawn_failed"
                try:
                    self.process = subprocess.Popen(
                        helper, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                        stderr=stderr, close_fds=True, bufsize=0, start_new_session=True,
                        pass_fds=(self._fds["child_owner"], child_fd),
                    )
                finally:
                    self._close_socket("_child_control")
                    self._close_fd("child_owner")
                if self._sticky_issues:
                    raise LinuxScopeError("scope_child_descriptor_close_failed")
                self._cleanup_status = "ownership_unconfirmed"
                stage = "supervisor_identity_unconfirmed"
                self._session = LinuxOwnedSession(self.process.pid)
                deadline = time.monotonic() + STARTUP_TIMEOUT
                stage = "systemd_scope_setup_failed"
                self._prepare_group(deadline)
                if before_activate is not None:
                    stage = "scope_recovery_identity_unconfirmed"
                    recovery_identity = self._capture_recovery_identity(deadline)
                    if time.monotonic() >= deadline:
                        raise LinuxScopeError("supervisor_activation_timeout")
                    if self._stop_requested.is_set():
                        raise LinuxScopeError("scope_activation_cancelled")
                    stage = "scope_recovery_persistence_failed"
                    commit_result = before_activate(recovery_identity)
                    if commit_result is not None:
                        if inspect.iscoroutine(commit_result):
                            commit_result.close()
                        raise LinuxScopeError("scope_recovery_persistence_unconfirmed")
                    if self._stop_requested.is_set():
                        raise LinuxScopeError("scope_activation_cancelled")
                    stage = "scope_recovery_identity_unconfirmed"
                    if self._capture_recovery_identity(deadline) != recovery_identity:
                        raise LinuxScopeError("scope_recovery_identity_changed")
                    if _read_process_cgroup(self.process.pid) != self._control_group or self.has_exited():
                        raise LinuxScopeError("supervisor_cgroup_unconfirmed")
                    self._verify_owner_outside()
                stage = "supervisor_activation_failed"
                assert self._control is not None
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise LinuxScopeError("supervisor_activation_timeout")
                self._control.settimeout(remaining)
                rights = array.array("i", [self._fds["kill"]])
                activation = ACTIVATION_PACKET.pack(ACTIVATE, self._target_nonce)
                # Even an exception from sendmsg can follow delivery. The
                # target might already exist before the acknowledgement.
                with self._activation_lock:
                    # Stop intent and activation admission have one ordering.
                    # No I/O or callback executes under this small lock.
                    if self._stop_requested.is_set():
                        raise LinuxScopeError("scope_activation_cancelled")
                    self._activation_possible = True
                sent = self._control.sendmsg([activation], [(socket.SOL_SOCKET, socket.SCM_RIGHTS, rights)])
                if sent != len(activation):
                    raise LinuxScopeError("supervisor_activation_failed")
                self._receive_target_start(deadline)
                self._control.settimeout(None)
                self._drain_target_status()
                if self._target_status.error_code is not None:
                    raise LinuxScopeError("supervisor_activation_failed")
                self._cleanup_status = "running"
            except BaseException as exc:
                code = self._safe_code(exc, stage)
                self._issue(code)
                if self.process is None:
                    self._release_resources()
                raise LinuxScopeError(code) from None

    def has_exited(self) -> bool:
        with self._lock:
            if self._leader_reaped or self.process is None:
                return True
            if self._session is None:
                raise LinuxScopeError("supervisor_identity_unconfirmed")
            exited = self._session.has_exited()
            if self._session._observation_error:
                raise LinuxScopeError("supervisor_observation_failed")
            return exited

    def _signal_group(self) -> None:
        if not self._kill_authority_verified or "kill" not in self._fds:
            raise LinuxScopeError("cgroup_kill_authority_unconfirmed")
        self._verify_mount()
        self._verify_fd("kill")
        # This descriptor is never reopened by path, including after errors.
        if os.write(self._fds["kill"], b"1") != 1:
            raise LinuxScopeError("cgroup_kill_failed")

    def request_stop(self) -> None:
        """Publish intent without waiting for the owner or calling the OS."""
        with self._activation_lock:
            self._stop_requested.set()

    def signal_stop(self) -> None:
        # Failed native stop cannot revive a pending activation.
        self.request_stop()
        with self._lock:
            if self._tree_empty or self._released or self.process is None:
                return
            self._drain_target_status()
            failure = None
            # The supervisor also owns the original kill capability. EOF gives
            # it a stop request even if our view of the mount became invalid;
            # that still does not give this owner cleanup-proof authority.
            if self._control is not None:
                try:
                    self._control.shutdown(socket.SHUT_WR)
                except OSError:
                    failure = "scope_control_shutdown_failed"
                    self._issue(failure)
            try:
                if self._kill_authority_verified:
                    self._signal_group()
                elif self._activation_possible:
                    raise LinuxScopeError("cgroup_kill_authority_unconfirmed")
                else:
                    if self._session is not None:
                        self._session.signal_leader(signal.SIGKILL)
            except BaseException as exc:
                code = self._safe_code(exc, "scope_signal_failed")
                self._issue(code)
                raise LinuxScopeError(code) from None
            if failure:
                raise LinuxScopeError(failure)

    def _read_populated(self) -> bool:
        fields = {}
        for line in self._read_fd("events").splitlines():
            pair = line.split()
            if len(pair) != 2 or pair[0] in fields:
                raise LinuxScopeError("cgroup_events_invalid")
            fields[pair[0]] = pair[1]
        if fields.get(b"populated") not in {b"0", b"1"}:
            raise LinuxScopeError("cgroup_events_invalid")
        return fields[b"populated"] == b"1"

    @staticmethod
    def _pause(deadline: float, code: str) -> None:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise LinuxScopeError(code)
        time.sleep(min(POLL_INTERVAL, remaining))

    def _prove_group_empty(self, deadline: float) -> None:
        while True:
            present = self._verify_group_directory()
            state = self._verify_unit(deadline, active=False)
            if not present:
                if state in {"inactive", "failed"}:
                    return
                raise LinuxScopeError("cgroup_prune_unconfirmed")
            try:
                populated = self._read_populated()
            except OSError:
                # kernfs can prune between the directory lookup and the read.
                # Recheck both original directory absence and pinned Unit.
                if not self._verify_group_directory() and self._verify_unit(deadline, active=False) in {
                        "inactive", "failed"}:
                    return
                raise LinuxScopeError("cgroup_population_unconfirmed") from None
            if not populated:
                self._verify_unit(deadline, active=False)
                return
            self._pause(deadline, "cgroup_population_timeout")

    def _finish_gate(self, deadline: float) -> None:
        # No executable target has been allowed. The existing owned session
        # is sufficient for this trusted gate, but never for an activated CLI.
        if self._session is None:
            raise LinuxScopeError("supervisor_identity_unconfirmed")
        while not self.has_exited():
            self._pause(deadline, "supervisor_exit_timeout")
        status, _ = self._session.cleanup(timeout=max(0.0, deadline - time.monotonic()))
        if status != "session_empty":
            raise LinuxScopeError("supervisor_gate_cleanup_unconfirmed")

    def _release_resources(self) -> None:
        if self._session is not None and not self._session_close_attempted:
            self._session_close_attempted = True
            try:
                self._session.close()
            except OSError:
                self._issue("scope_pidfd_close_failed", sticky=True)
        self._close_socket("_child_control")
        self._close_socket("_control")
        for name in reversed(tuple(self._fds)):
            self._close_fd(name)
        if self._bus is not None and not self._bus_close_attempted:
            self._bus_close_attempted = True
            try:
                self._bus.close()
            except (OSError, RuntimeError):
                self._issue("scope_bus_close_failed", sticky=True)
        self._released = not self._sticky_issues

    def _reap_supervisor(self) -> None:
        if self.process is None or self._session is None or self._session._descriptor is None:
            raise LinuxScopeError("supervisor_identity_unconfirmed")
        try:
            status = os.waitid(os.P_PIDFD, self._session._descriptor, os.WEXITED | os.WNOHANG)
        except OSError:
            raise LinuxScopeError("supervisor_reap_unconfirmed") from None
        if status is None:
            raise LinuxScopeError("supervisor_reap_pending")
        # The pidfd reserves the original process identity even if another
        # reaper acts between observation and this call. ECHILD fails closed;
        # no recycled numeric PID is ever passed to waitpid/Popen.wait.
        if status.si_pid != self.process.pid:
            raise LinuxScopeError("supervisor_reap_identity_changed")
        if status.si_code == os.CLD_EXITED:
            returncode = int(status.si_status)
        elif status.si_code in {os.CLD_KILLED, os.CLD_DUMPED}:
            returncode = -int(status.si_status)
        else:
            raise LinuxScopeError("supervisor_reap_status_invalid")
        self.process.returncode = returncode
        self._leader_reaped = True

    def finish(self, *, deadline: float) -> bool:
        """Kill, prove no survivors, reap the supervisor, then close handles.

        Timeouts retain still-owned resources for a later attempt. Ambiguous
        close errors are permanent; the numeric descriptor is never retried.
        """
        if type(deadline) not in {int, float} or not math.isfinite(deadline):
            raise ValueError("scope deadline must be finite")
        with self._lock:
            if self._released:
                return True
            self._issues.clear()
            if self.process is None:
                self._release_resources()
                return self._released
            try:
                self._drain_target_status()
                if not self._tree_empty:
                    try:
                        self.signal_stop()
                    except LinuxScopeError:
                        if not self._activation_possible and not self._kill_authority_verified:
                            raise
                        # A pruned group can make its old kill FD unwritable.
                        # Only actual emptiness proof may overcome that error.
                    if self._activation_possible or self._kill_authority_verified:
                        self._prove_group_empty(deadline)
                        self._cleanup_status = "cgroup_empty"
                    else:
                        self._finish_gate(deadline)
                        self._cleanup_status = "gate_stopped"
                    self._tree_empty = True
                if not self._leader_reaped:
                    while not self.has_exited():
                        self._pause(deadline, "supervisor_exit_timeout")
                    self._reap_supervisor()
                # Dequeue after guardian death/reap, before releasing control.
                # A missing/invalid target receipt does not veto tree cleanup.
                self._drain_target_status(final=True)
                self._release_resources()
                if not self._released:
                    self._cleanup_status = "scope_release_failed"
                return self._released
            except BaseException as exc:
                self._issue(self._safe_code(exc, "scope_cleanup_unconfirmed"))
                self._cleanup_status = "scope_cleanup_failed"
                return False


__all__ = ["LinuxScopeError", "LinuxScopeProcessOwner"]
