"""Portable Linux process observations without any signalling authority.

MATCHED means the same host/boot PID and start tick were observed with a held
pidfd. Clock-tick collisions can retain MATCHED for a replacement, so this is
not a unique historical incarnation capability. ABSENT requires a compatible
PID namespace and affirmative read-only evidence; uncertainty never grants it.
Native work is lazy and limited to an attested procfs view and zero boottime
time-namespace offset. The codec remains usable on other platforms.
"""
from __future__ import annotations

import errno
import math
import re
import sys
import time
from dataclasses import asdict, dataclass
from enum import Enum


MAX_LINUX_PID = (1 << 31) - 1
MAX_LINUX_BIRTH_COUNTER = (1 << 63) - 1
MAX_PROCESS_BIRTH_TIMEOUT = 10.0
_UUID = re.compile(r"[0-9a-f]{32}\Z")
_MATCHED_CODES = frozenset({"process_birth_matched"})
_ABSENT_CODES = frozenset({
    "process_birth_absent", "process_birth_replaced", "process_birth_exited",
})
_UNKNOWN_CODES = frozenset({
    "process_birth_identity_invalid", "process_birth_timeout_invalid", "process_birth_timeout",
    "process_birth_platform_unsupported", "process_birth_arch_unsupported",
    "process_birth_native_unavailable", "process_birth_openat2_unavailable",
    "process_birth_pidfd_unavailable", "process_birth_context_unknown",
    "process_birth_machine_changed", "process_birth_boot_changed",
    "process_birth_procfs_unconfirmed", "process_birth_namespace_unknown",
    "process_birth_namespace_changed", "process_birth_time_namespace_unsupported",
    "process_birth_pidfd_unconfirmed", "process_birth_stat_invalid",
    "process_birth_observation_changed", "process_birth_io_failed",
    "process_birth_fd_close_failed", "process_birth_native_failed",
})
PROCESS_BIRTH_CODES = _MATCHED_CODES | _ABSENT_CODES | _UNKNOWN_CODES


class LinuxProcessBirthError(RuntimeError):
    """Finite admission failure. Capture never returns an uncertain identity."""

    def __init__(self, code: str):
        if type(code) is not str or code not in _UNKNOWN_CODES:
            raise ValueError("invalid process birth error code")
        super().__init__(code)
        self.code = code


def _positive(value, maximum):
    return type(value) is int and 1 <= value <= maximum


def _uuid(value):
    return type(value) is str and _UUID.fullmatch(value) is not None and value != "0" * 32


@dataclass(frozen=True)
class LinuxProcessBirth:
    """Bounded portable observation, never a PID signal/recovery capability."""

    pid: int
    start_ticks: int
    machine_id: str
    boot_id: str
    pid_namespace_inode: int

    def __post_init__(self):
        if (not _positive(self.pid, MAX_LINUX_PID)
                or not _positive(self.start_ticks, MAX_LINUX_BIRTH_COUNTER)
                or not _uuid(self.machine_id) or not _uuid(self.boot_id)
                or not _positive(self.pid_namespace_inode, MAX_LINUX_BIRTH_COUNTER)):
            raise LinuxProcessBirthError("process_birth_identity_invalid")

    def to_document(self) -> dict:
        return asdict(self)

    @classmethod
    def from_document(cls, document):
        if (type(document) is not dict or any(type(key) is not str for key in document)
                or set(document) != set(cls.__dataclass_fields__)):
            raise LinuxProcessBirthError("process_birth_identity_invalid")
        return cls(**document)


class LinuxProcessBirthState(str, Enum):
    MATCHED = "matched"
    ABSENT = "absent"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class LinuxProcessBirthResult:
    state: LinuxProcessBirthState
    code: str

    def __post_init__(self):
        codes = {
            LinuxProcessBirthState.MATCHED: _MATCHED_CODES,
            LinuxProcessBirthState.ABSENT: _ABSENT_CODES,
            LinuxProcessBirthState.UNKNOWN: _UNKNOWN_CODES,
        }
        if (type(self.state) is not LinuxProcessBirthState or type(self.code) is not str
                or self.code not in codes[self.state]):
            raise ValueError("invalid process birth result")

    def to_document(self) -> dict:
        return {"state": self.state.value, "code": self.code}

    @classmethod
    def from_document(cls, document):
        if (type(document) is not dict or set(document) != {"state", "code"}
                or type(document["state"]) is not str):
            raise ValueError("invalid process birth result document")
        return cls(LinuxProcessBirthState(document["state"]), document["code"])

    def __bool__(self):
        raise TypeError("inspect process birth state explicitly")


def _check_time(deadline):
    if time.monotonic() >= deadline:
        raise LinuxProcessBirthError("process_birth_timeout")


def _deadline(timeout):
    if (type(timeout) not in {int, float} or not math.isfinite(timeout)
            or not 0 < timeout <= MAX_PROCESS_BIRTH_TIMEOUT):
        raise LinuxProcessBirthError("process_birth_timeout_invalid")
    return time.monotonic() + timeout


def _call(expires, operation, *args, **kwargs):
    _check_time(expires)
    value = operation(*args, **kwargs)
    _check_time(expires)
    return value


class _Descriptors:
    def __init__(self, native, deadline):
        self.native = native
        self.deadline = deadline
        self.owned = []

    def open(self, operation, *args):
        _check_time(self.deadline)
        fd = operation(*args)
        if type(fd) is not int or fd < 0 or fd in self.owned:
            raise LinuxProcessBirthError("process_birth_native_failed")
        # Ownership precedes the post-call budget check, including slow opens.
        self.owned.append(fd)
        _check_time(self.deadline)
        return fd

    def close(self):
        failed = False
        while self.owned:
            fd = self.owned.pop()
            try:
                self.native.close(fd)
            except Exception:
                failed = True
        if failed:
            raise LinuxProcessBirthError("process_birth_fd_close_failed")


def _adapter(native):
    if native is not None:
        return native
    if sys.platform != "linux":
        raise LinuxProcessBirthError("process_birth_platform_unsupported")
    try:
        from .linux_process_identity_native import LinuxProcessIdentityNative
        return LinuxProcessIdentityNative()
    except LinuxProcessBirthError:
        raise
    except Exception as exc:
        raise LinuxProcessBirthError("process_birth_native_unavailable") from exc


def _context(native, deadline, expected=None):
    value = _call(deadline, native.read_context, deadline)
    if type(value) is not tuple or len(value) != 2 or not all(_uuid(item) for item in value):
        raise LinuxProcessBirthError("process_birth_context_unknown")
    if expected is not None:
        if value[0] != expected[0]:
            raise LinuxProcessBirthError("process_birth_machine_changed")
        if value[1] != expected[1]:
            raise LinuxProcessBirthError("process_birth_boot_changed")
    return value


def _fd_stat(native, fd, deadline):
    value = _call(deadline, native.fd_stat, fd)
    if (type(value) is not tuple or len(value) != 3
            or any(type(item) is not int for item in value)
            or not 0 <= value[0] <= 0xffff or value[1] < 0
            or not _positive(value[2], MAX_LINUX_BIRTH_COUNTER)):
        raise LinuxProcessBirthError("process_birth_native_failed")
    return value


def _directory(native, fd, deadline, root=None):
    snapshot = _fd_stat(native, fd, deadline)
    if (snapshot[0] & 0xf000 != 0x4000 or _call(deadline, native.fs_type, fd) != 0x9fa0
            or (root is not None and snapshot[1] != root[1])):
        raise LinuxProcessBirthError("process_birth_procfs_unconfirmed")
    return snapshot


def _namespace(native, fd, kind, deadline):
    snapshot = _fd_stat(native, fd, deadline)
    if (snapshot[0] & 0xf000 != 0x8000 or _call(deadline, native.fs_type, fd) != 0x6e736673
            or _call(deadline, native.namespace_type, fd) != kind):
        raise LinuxProcessBirthError("process_birth_namespace_unknown")
    return snapshot[1], snapshot[2], kind


def _data(native, directory, path, limit, deadline):
    value = _call(deadline, native.read_proc_file, directory, path, limit, deadline)
    if type(value) is not bytes or not 0 < len(value) <= limit or b"\x00" in value:
        raise LinuxProcessBirthError("process_birth_stat_invalid")
    return value


def _fields(data, required):
    found = {}
    for line in data.splitlines():
        key, separator, value = line.partition(b":")
        if separator and key in required:
            if key in found:
                raise LinuxProcessBirthError("process_birth_stat_invalid")
            found[key] = value.split()
    if set(found) != set(required):
        raise LinuxProcessBirthError("process_birth_stat_invalid")
    return found


def _pid_values(values):
    if (not values or any(not 1 <= len(item) <= 10 or not item.isdigit() or item.startswith(b"0")
                          for item in values)):
        raise LinuxProcessBirthError("process_birth_stat_invalid")
    result = tuple(int(item) for item in values)
    if any(not _positive(item, MAX_LINUX_PID) for item in result):
        raise LinuxProcessBirthError("process_birth_stat_invalid")
    return result


def _status(native, directory, pid, tid, deadline):
    fields = _fields(_data(native, directory, "status", 65536, deadline), {b"Tgid", b"Pid", b"NSpid"})
    if (_pid_values(fields[b"Tgid"]) != (pid,) or _pid_values(fields[b"Pid"]) != (tid,)
            or _pid_values(fields[b"NSpid"]) != (tid,)):
        raise LinuxProcessBirthError("process_birth_namespace_unknown")


def _pidfd_metadata(native, self_directory, fd, pid, deadline):
    fields = _fields(_data(native, self_directory, f"fdinfo/{fd}", 4096, deadline), {b"Pid", b"NSpid"})
    # Kernel Pid=-1 means reaped; Pid=0 means outside this procfs PID view.
    # Neither can associate a numeric proc directory with this held pidfd.
    try:
        matched = (_pid_values(fields[b"Pid"]) == (pid,) and _pid_values(fields[b"NSpid"]) == (pid,))
    except LinuxProcessBirthError as exc:
        raise LinuxProcessBirthError("process_birth_pidfd_unconfirmed") from exc
    if not matched:
        raise LinuxProcessBirthError("process_birth_pidfd_unconfirmed")


def _stat(native, directory, pid, deadline):
    data = _data(native, directory, "stat", 8192, deadline)
    prefix, separator, rest = data.partition(b" (")
    end = rest.rfind(b") ")
    if not separator or prefix != str(pid).encode("ascii") or end < 0:
        raise LinuxProcessBirthError("process_birth_stat_invalid")
    fields = rest[end + 2:].split()
    # Field 3 is state; field 22 is starttime. comm can contain ')' and newlines.
    if (not 50 <= len(fields) <= 64
            or fields[0] not in {b"R", b"S", b"D", b"Z", b"T", b"t", b"X", b"x", b"K", b"W", b"P", b"I"}
            or any(re.fullmatch(rb"-?[0-9]{1,20}", item) is None for item in fields[1:])
            or not 1 <= len(fields[19]) <= 19 or not fields[19].isdigit() or fields[19].startswith(b"0")):
        raise LinuxProcessBirthError("process_birth_stat_invalid")
    ticks = int(fields[19])
    if not _positive(ticks, MAX_LINUX_BIRTH_COUNTER):
        raise LinuxProcessBirthError("process_birth_stat_invalid")
    return ticks


def _time_offsets(native, directory, deadline):
    data = _data(native, directory, "timens_offsets", 1024, deadline)
    offsets = {}
    for line in data.splitlines():
        fields = line.split()
        if (len(fields) != 3 or fields[0] not in {b"monotonic", b"boottime"} or fields[0] in offsets
                or re.fullmatch(rb"-?[0-9]{1,19}", fields[1]) is None
                or re.fullmatch(rb"[0-9]{1,9}", fields[2]) is None):
            raise LinuxProcessBirthError("process_birth_time_namespace_unsupported")
        seconds, nanos = int(fields[1]), int(fields[2])
        if not -(1 << 63) <= seconds <= MAX_LINUX_BIRTH_COUNTER or not 0 <= nanos < 1_000_000_000:
            raise LinuxProcessBirthError("process_birth_time_namespace_unsupported")
        offsets[fields[0]] = seconds, nanos
    if set(offsets) != {b"monotonic", b"boottime"} or offsets[b"boottime"] != (0, 0):
        raise LinuxProcessBirthError("process_birth_time_namespace_unsupported")


@dataclass(frozen=True)
class _Environment:
    context: tuple
    pid: int
    tid: int
    root_fd: int
    root: tuple
    self_fd: int
    self_stat: tuple
    thread_fd: int
    thread_stat: tuple
    pidfd: int
    pid_namespace: tuple
    time_namespace: tuple


def _current_links(native, root_fd, pid, tid, deadline):
    if (_call(deadline, native.read_self_link, root_fd) != str(pid)
            or _call(deadline, native.read_thread_link, root_fd) != f"{pid}/task/{tid}"):
        raise LinuxProcessBirthError("process_birth_namespace_unknown")


def _current_namespaces(native, descriptors, thread_fd, deadline):
    pid_fd = descriptors.open(native.open_namespace, thread_fd, "pid", deadline)
    pid_namespace = _namespace(native, pid_fd, 0x20000000, deadline)
    time_fd = descriptors.open(native.open_namespace, thread_fd, "time", deadline)
    children_fd = descriptors.open(native.open_namespace, thread_fd, "time_for_children", deadline)
    current = _namespace(native, time_fd, 0x80, deadline)
    children = _namespace(native, children_fd, 0x80, deadline)
    # /proc/timens_offsets reports time_ns_for_children, not time_ns. Compare
    # held nsfs identities before interpreting the current caller's boottime.
    # Linux v6.12 kernel/time/namespace.c::proc_timens_show_offsets/timens_get.
    if current != children:
        raise LinuxProcessBirthError("process_birth_time_namespace_unsupported")
    _time_offsets(native, thread_fd, deadline)
    return pid_namespace, current


def _environment(native, descriptors, deadline, identity):
    expected = None if identity is None else (identity.machine_id, identity.boot_id)
    context = _context(native, deadline, expected)
    ids = _call(deadline, native.current_ids)
    if type(ids) is not tuple or len(ids) != 2 or any(not _positive(item, MAX_LINUX_PID) for item in ids):
        raise LinuxProcessBirthError("process_birth_native_failed")
    pid, tid = ids
    root_fd = descriptors.open(native.open_proc_root, deadline)
    root = _directory(native, root_fd, deadline)
    if root[2] != 1:  # include/linux/proc_ns.h::PROC_ROOT_INO.
        raise LinuxProcessBirthError("process_birth_procfs_unconfirmed")
    _current_links(native, root_fd, pid, tid, deadline)
    self_fd = descriptors.open(native.open_proc_directory, root_fd, str(pid), deadline)
    self_stat = _directory(native, self_fd, deadline, root)
    thread_fd = descriptors.open(native.open_proc_directory, root_fd, f"{pid}/task/{tid}", deadline)
    thread_stat = _directory(native, thread_fd, deadline, root)
    _status(native, self_fd, pid, pid, deadline)
    _status(native, thread_fd, pid, tid, deadline)
    pidfd = descriptors.open(native.pidfd_open, pid)
    _pidfd_metadata(native, self_fd, pidfd, pid, deadline)
    namespaces = _current_namespaces(native, descriptors, thread_fd, deadline)
    if identity is not None and namespaces[0][1] != identity.pid_namespace_inode:
        raise LinuxProcessBirthError("process_birth_namespace_changed")
    return _Environment(context, pid, tid, root_fd, root, self_fd, self_stat,
                        thread_fd, thread_stat, pidfd, *namespaces)


def _revalidate_environment(native, descriptors, environment, deadline):
    env = environment
    _context(native, deadline, env.context)
    if _call(deadline, native.current_ids) != (env.pid, env.tid):
        raise LinuxProcessBirthError("process_birth_observation_changed")
    _current_links(native, env.root_fd, env.pid, env.tid, deadline)
    if (_directory(native, env.root_fd, deadline) != env.root
            or _directory(native, env.self_fd, deadline, env.root) != env.self_stat
            or _directory(native, env.thread_fd, deadline, env.root) != env.thread_stat):
        raise LinuxProcessBirthError("process_birth_procfs_unconfirmed")
    _status(native, env.self_fd, env.pid, env.pid, deadline)
    _status(native, env.thread_fd, env.pid, env.tid, deadline)
    _pidfd_metadata(native, env.self_fd, env.pidfd, env.pid, deadline)
    namespaces = _current_namespaces(native, descriptors, env.thread_fd, deadline)
    if namespaces != (env.pid_namespace, env.time_namespace):
        raise LinuxProcessBirthError("process_birth_namespace_changed")
    _context(native, deadline, env.context)


def _exited(native, pidfd, deadline):
    result = _call(deadline, native.pidfd_exited, pidfd)
    if type(result) is not bool:
        raise LinuxProcessBirthError("process_birth_pidfd_unconfirmed")
    return result


def _capture(native, descriptors, env, deadline):
    _pidfd_metadata(native, env.self_fd, env.pidfd, env.pid, deadline)
    ticks = _stat(native, env.self_fd, env.pid, deadline)
    again = _stat(native, env.self_fd, env.pid, deadline)
    _pidfd_metadata(native, env.self_fd, env.pidfd, env.pid, deadline)
    if ticks != again or _exited(native, env.pidfd, deadline):
        raise LinuxProcessBirthError("process_birth_observation_changed")
    _revalidate_environment(native, descriptors, env, deadline)
    return LinuxProcessBirth(env.pid, ticks, *env.context, env.pid_namespace[1])


def _probe(native, descriptors, env, identity, deadline):
    try:
        pidfd = descriptors.open(native.pidfd_open, identity.pid)
    except OSError as exc:
        if exc.errno != errno.ESRCH:
            raise
        # Only pidfd ESRCH in the recorded, attested namespace proves absence.
        # hidepid/proc ENOENT, other hosts/boots and namespace mismatch do not.
        _revalidate_environment(native, descriptors, env, deadline)
        return LinuxProcessBirthResult(LinuxProcessBirthState.ABSENT, "process_birth_absent")
    _pidfd_metadata(native, env.self_fd, pidfd, identity.pid, deadline)
    directory = descriptors.open(native.open_proc_directory, env.root_fd, str(identity.pid), deadline)
    snapshot = _directory(native, directory, deadline, env.root)
    _status(native, directory, identity.pid, identity.pid, deadline)
    namespace_fd = descriptors.open(native.open_namespace, directory, "pid", deadline)
    if _namespace(native, namespace_fd, 0x20000000, deadline) != env.pid_namespace:
        raise LinuxProcessBirthError("process_birth_namespace_changed")
    ticks = _stat(native, directory, identity.pid, deadline)
    _pidfd_metadata(native, env.self_fd, pidfd, identity.pid, deadline)
    again = _stat(native, directory, identity.pid, deadline)
    exited = _exited(native, pidfd, deadline)
    _pidfd_metadata(native, env.self_fd, pidfd, identity.pid, deadline)
    if ticks != again or _directory(native, directory, deadline, env.root) != snapshot:
        raise LinuxProcessBirthError("process_birth_observation_changed")
    _status(native, directory, identity.pid, identity.pid, deadline)
    _revalidate_environment(native, descriptors, env, deadline)
    if ticks != identity.start_ticks:
        return LinuxProcessBirthResult(LinuxProcessBirthState.ABSENT, "process_birth_replaced")
    if exited:
        # pidfd poll readiness is whole-thread-group exit, unlike leader Z.
        # Positive final fdinfo associates the still present proc directory;
        # a reaped/unassociated pidfd remains UNKNOWN even if a PID was reused.
        return LinuxProcessBirthResult(LinuxProcessBirthState.ABSENT, "process_birth_exited")
    return LinuxProcessBirthResult(LinuxProcessBirthState.MATCHED, "process_birth_matched")


def _run(identity, timeout, native, capture):
    descriptors = None
    try:
        deadline = _deadline(timeout)
        if not capture:
            if type(identity) is not LinuxProcessBirth:
                raise LinuxProcessBirthError("process_birth_identity_invalid")
            LinuxProcessBirth.from_document(identity.to_document())
        native = _adapter(native)
        descriptors = _Descriptors(native, deadline)
        try:
            env = _environment(native, descriptors, deadline, identity)
            result = (_capture(native, descriptors, env, deadline) if capture
                      else _probe(native, descriptors, env, identity, deadline))
        finally:
            descriptors.close()
        _check_time(deadline)
        return result
    except LinuxProcessBirthError as exc:
        if capture:
            raise
        return LinuxProcessBirthResult(LinuxProcessBirthState.UNKNOWN, exc.code)
    except Exception as exc:
        code = "process_birth_io_failed" if isinstance(exc, OSError) else "process_birth_native_failed"
        if capture:
            raise LinuxProcessBirthError(code) from exc
        return LinuxProcessBirthResult(LinuxProcessBirthState.UNKNOWN, code)


def capture_current_process_birth(*, timeout=2.0, native=None) -> LinuxProcessBirth:
    """Observe this process on an admitted Linux proc/PID/time namespace view.

    Descriptors are closed before return; native calls can exceed the deadline
    if the kernel blocks. A timeout/close failure never yields an identity.
    """
    return _run(None, timeout, native, True)


def probe_process_birth(identity, timeout=2.0, *, native=None) -> LinuxProcessBirthResult:
    """Read-only MATCHED/ABSENT/UNKNOWN; never a signalling capability.

    Different host/boot/namespace, unsupported APIs, inaccessible or ambiguous
    data and cleanup errors return UNKNOWN, including absence on another boot.
    """
    return _run(identity, timeout, native, False)
