"""Portable durable identity and conservative read-only Linux scope recovery.

The codec has no native effects. Capture borrows the live owner's original
root/group fds under that owner's lock; constrained lookups only attest them.
Recovery never acquires kill authority. A same-boot removal/empty observation
does not cover processes deliberately migrated outside the original subtree.
"""
from __future__ import annotations

import errno
import math
import re
import sys
import time
from dataclasses import asdict, dataclass


RECOVERY_VERSION = 1
MAX_RECOVERY_TIMEOUT = 10.0
_UINT64_MAX = (1 << 64) - 1
_UINT32_MAX = (1 << 32) - 1
_STATX_REQUIRED_MASK = 0x4101  # TYPE | INO | MNT_ID_UNIQUE; ordinary MNT_ID is insufficient.
_CGROUP2_MAGIC = 0x63677270
_MAX_EVENTS_BYTES = 4096
_LOOKUP_ATTEMPTS = 3
_HEX_UUID = re.compile(r"[0-9a-f]{32}\Z")
_SCOPE_UNIT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:@-]*\.scope\Z")
_SUCCESS_CODES = frozenset({"recovery_removed", "recovery_empty"})
RECOVERY_CODES = _SUCCESS_CODES | frozenset({
    "recovery_populated", "recovery_identity_invalid", "recovery_capture_invalid",
    "recovery_timeout", "recovery_context_unknown", "recovery_host_changed", "recovery_boot_changed",
    "recovery_platform_unsupported", "recovery_arch_unsupported", "recovery_kernel_unsupported",
    "recovery_native_unavailable", "recovery_statx_unavailable", "recovery_openat2_unavailable",
    "recovery_statx_incomplete", "recovery_filesystem_unconfirmed", "recovery_root_unconfirmed",
    "recovery_mount_changed", "recovery_device_changed", "recovery_group_changed",
    "recovery_unit_unconfirmed", "recovery_unit_changed", "recovery_events_unconfirmed",
    "recovery_events_invalid", "recovery_lookup_failed", "recovery_lookup_retry_exhausted",
    "recovery_fd_close_failed", "recovery_native_failed",
})


class LinuxScopeRecoveryError(RuntimeError):
    """Stable admission failure; no identity is returned after uncertainty."""

    def __init__(self, code: str):
        if type(code) is not str or code not in RECOVERY_CODES or code in _SUCCESS_CODES:
            raise ValueError("invalid recovery error code")
        super().__init__(code)
        self.code = code


def _uuid_hex(value):
    return type(value) is str and _HEX_UUID.fullmatch(value) is not None and value != "0" * 32


def _bounded_int(value, minimum, maximum):
    return type(value) is int and minimum <= value <= maximum


def _valid_binding(unit_name, invocation_id, control_group, launch_nonce):
    if (type(unit_name) is not str or len(unit_name) > 255 or _SCOPE_UNIT.fullmatch(unit_name) is None
            or not _uuid_hex(invocation_id) or not _uuid_hex(launch_nonce)
            or type(control_group) is not str or not 1 < len(control_group) < 4096
            or not control_group.startswith("/")):
        return False
    components = control_group[1:].split("/")
    return (components[-1] == unit_name
            and all(component not in {"", ".", ".."} and len(component) <= 255
                    and all(0x21 <= ord(char) <= 0x7e and char != "\\" for char in component)
                    for component in components))


@dataclass(frozen=True)
class LinuxScopeRecoveryIdentity:
    """Attempt-bound original full cgroup mount/group identity, never a PID."""

    version: int
    machine_id: str
    boot_id: str
    unit_name: str
    invocation_id: str
    launch_nonce: str
    root_mount_id_unique: int
    control_group: str
    group_inode: int
    root_device_major: int
    root_device_minor: int

    def __post_init__(self):
        if (type(self.version) is not int or self.version != RECOVERY_VERSION
                or not _uuid_hex(self.machine_id) or not _uuid_hex(self.boot_id)
                or not _valid_binding(self.unit_name, self.invocation_id, self.control_group, self.launch_nonce)
                or not _bounded_int(self.root_mount_id_unique, 1, _UINT64_MAX)
                or not _bounded_int(self.group_inode, 2, _UINT64_MAX)
                or not _bounded_int(self.root_device_major, 0, _UINT32_MAX)
                or not _bounded_int(self.root_device_minor, 0, _UINT32_MAX)):
            raise LinuxScopeRecoveryError("recovery_identity_invalid")

    def to_document(self) -> dict:
        return asdict(self)

    @classmethod
    def from_document(cls, document):
        if type(document) is not dict or set(document) != set(cls.__dataclass_fields__):
            raise LinuxScopeRecoveryError("recovery_identity_invalid")
        return cls(**document)


@dataclass(frozen=True)
class LinuxScopeRecoveryResult:
    """Exact cleanup observation; every unknown/error has cleanup_complete=False."""

    cleanup_complete: bool
    code: str

    def __post_init__(self):
        if (type(self.cleanup_complete) is not bool or type(self.code) is not str
                or self.code not in RECOVERY_CODES
                or self.cleanup_complete != (self.code in _SUCCESS_CODES)):
            raise ValueError("invalid recovery result")

    def to_document(self) -> dict:
        return asdict(self)

    @classmethod
    def from_document(cls, document):
        if type(document) is not dict or set(document) != {"cleanup_complete", "code"}:
            raise ValueError("invalid recovery result document")
        return cls(**document)

    def __bool__(self):
        raise TypeError("inspect cleanup_complete explicitly")


def _deadline(timeout):
    if type(timeout) not in {int, float} or not math.isfinite(timeout) or not 0 < timeout <= MAX_RECOVERY_TIMEOUT:
        raise LinuxScopeRecoveryError("recovery_capture_invalid")
    return time.monotonic() + timeout


def _check_time(deadline):
    if time.monotonic() >= deadline:
        raise LinuxScopeRecoveryError("recovery_timeout")


def _call(expires, operation, *args, **kwargs):
    _check_time(expires)
    result = operation(*args, **kwargs)
    _check_time(expires)
    return result


def _adapter(native):
    if native is not None:
        return native
    if sys.platform != "linux":
        raise LinuxScopeRecoveryError("recovery_platform_unsupported")
    # Windows can decode saved identities without importing an excluded adapter.
    try:
        from .linux_scope_recovery_native import LinuxScopeRecoveryNative
        return LinuxScopeRecoveryNative()
    except LinuxScopeRecoveryError:
        raise
    except Exception as exc:
        raise LinuxScopeRecoveryError("recovery_native_unavailable") from exc


def _context(native, deadline, expected=None):
    try:
        context = _call(deadline, native.read_context)
    except LinuxScopeRecoveryError:
        raise
    except Exception as exc:
        raise LinuxScopeRecoveryError("recovery_context_unknown") from exc
    if type(context) is not tuple or len(context) != 2 or not all(_uuid_hex(value) for value in context):
        raise LinuxScopeRecoveryError("recovery_context_unknown")
    if expected is not None:
        if context[0] != expected[0]:
            raise LinuxScopeRecoveryError("recovery_host_changed")
        if context[1] != expected[1]:
            raise LinuxScopeRecoveryError("recovery_boot_changed")
    return context


def _stat(native, fd, deadline):
    value = _call(deadline, native.stat_fd, fd)
    # Adapter shape: mask, mode, inode, unique mount ID, device major/minor.
    if (type(value) is not tuple or len(value) != 6
            or any(type(item) is not int for item in value)
            or not 0 <= value[0] <= _UINT32_MAX or not 0 <= value[1] <= 0xffff
            or not 0 < value[2] <= _UINT64_MAX or not 0 < value[3] <= _UINT64_MAX
            or any(not 0 <= item <= _UINT32_MAX for item in value[4:])):
        raise LinuxScopeRecoveryError("recovery_native_failed")
    if value[0] & _STATX_REQUIRED_MASK != _STATX_REQUIRED_MASK:
        raise LinuxScopeRecoveryError("recovery_statx_incomplete")
    if value[1] & 0xf000 != 0x4000:
        raise LinuxScopeRecoveryError("recovery_root_unconfirmed")
    return value[1] & 0xf000, *value[2:]


def _root(native, fd, deadline, expected=None):
    if _call(deadline, native.filesystem_magic, fd) != _CGROUP2_MAGIC:
        raise LinuxScopeRecoveryError("recovery_filesystem_unconfirmed")
    value = _stat(native, fd, deadline)
    if value[1] != 1:
        raise LinuxScopeRecoveryError("recovery_root_unconfirmed")
    if expected is not None and value != expected:
        raise LinuxScopeRecoveryError("recovery_mount_changed")
    return value


def _group(native, fd, root, deadline, expected=None):
    value = _stat(native, fd, deadline)
    if value[2] != root[2]:
        raise LinuxScopeRecoveryError("recovery_mount_changed")
    if value[3:] != root[3:]:
        raise LinuxScopeRecoveryError("recovery_device_changed")
    if value[1] <= 1 or expected is not None and value != expected:
        raise LinuxScopeRecoveryError("recovery_group_changed")
    return value


def _open(descriptors, deadline, operation, *args):
    for attempt in range(_LOOKUP_ATTEMPTS):
        try:
            _check_time(deadline)
            descriptor = operation(*args)
            if not _bounded_int(descriptor, 0, (1 << 31) - 1):
                raise LinuxScopeRecoveryError("recovery_native_failed")
            descriptors.append(descriptor)  # Own it even if the call exceeded its deadline.
            _check_time(deadline)
            return descriptor
        except OSError as exc:
            if exc.errno != errno.EAGAIN:
                raise
            if attempt == _LOOKUP_ATTEMPTS - 1:
                raise LinuxScopeRecoveryError("recovery_lookup_retry_exhausted") from exc
    raise AssertionError("bounded lookup exhausted")


def _unit(unit_query, native, unit_name, expected, deadline):
    query = native.query_unit if unit_query is None else unit_query
    if not callable(query):
        raise LinuxScopeRecoveryError("recovery_unit_unconfirmed")
    try:
        value = _call(deadline, query, unit_name, deadline=deadline)
    except LinuxScopeRecoveryError:
        raise
    except Exception as exc:
        raise LinuxScopeRecoveryError("recovery_unit_unconfirmed") from exc
    if (type(value) is not tuple or len(value) != 2 or not _uuid_hex(value[0])
            or type(value[1]) is not str):
        raise LinuxScopeRecoveryError("recovery_unit_unconfirmed")
    if value != expected:
        raise LinuxScopeRecoveryError("recovery_unit_changed")


def _populated(native, fd, deadline):
    try:
        raw = _call(deadline, native.read_events, fd)
    except LinuxScopeRecoveryError:
        raise
    except Exception as exc:
        raise LinuxScopeRecoveryError("recovery_events_unconfirmed") from exc
    if type(raw) is not bytes or not 0 < len(raw) <= _MAX_EVENTS_BYTES or not raw.endswith(b"\n"):
        raise LinuxScopeRecoveryError("recovery_events_invalid")
    fields = {}
    for line in raw[:-1].split(b"\n"):
        parts = line.split(b" ")
        if (len(parts) != 2 or parts[0] not in {b"populated", b"frozen"}
                or parts[0] in fields or parts[1] not in {b"0", b"1"}):
            raise LinuxScopeRecoveryError("recovery_events_invalid")
        fields[parts[0]] = parts[1]
    if b"populated" not in fields:
        raise LinuxScopeRecoveryError("recovery_events_invalid")
    return fields[b"populated"] == b"1"


def _close(native, descriptors, deadline):
    failed = False
    for descriptor in reversed(descriptors):
        try:
            native.close_fd(descriptor)
        except Exception:
            failed = True
    if failed:
        raise LinuxScopeRecoveryError("recovery_fd_close_failed")
    _check_time(deadline)


def capture_recovery_identity(root_fd, group_fd, *, unit_name, invocation_id, control_group,
                              launch_nonce, unit_query=None, native=None, timeout=2.0):
    """Attest borrowed original owner fds before a separately owned durable commit.

    The caller keeps its owner lock and fds until this call returns. No supplied
    fd is closed or replaced. External calls must obey their deadline; a native
    syscall itself cannot be forcibly interrupted by this read-only primitive.
    """
    if (not _bounded_int(root_fd, 0, (1 << 31) - 1)
            or not _bounded_int(group_fd, 0, (1 << 31) - 1) or root_fd == group_fd
            or not _valid_binding(unit_name, invocation_id, control_group, launch_nonce)):
        raise LinuxScopeRecoveryError("recovery_capture_invalid")
    deadline = _deadline(timeout)
    native, descriptors = _adapter(native), []
    try:
        context = _context(native, deadline)
        root = _root(native, root_fd, deadline)
        group = _group(native, group_fd, root, deadline)
        checked_root_fd = _open(descriptors, deadline, native.open_root)
        _root(native, checked_root_fd, deadline, root)
        checked_group_fd = _open(descriptors, deadline, native.open_group, checked_root_fd, control_group[1:])
        _group(native, checked_group_fd, root, deadline, group)
        expected_unit = invocation_id, control_group
        _unit(unit_query, native, unit_name, expected_unit, deadline)
        _populated(native, group_fd, deadline)  # Admission proves the required events lane is readable.
        _unit(unit_query, native, unit_name, expected_unit, deadline)
        _root(native, root_fd, deadline, root)
        _root(native, checked_root_fd, deadline, root)
        _group(native, group_fd, root, deadline, group)
        _group(native, checked_group_fd, root, deadline, group)
        _context(native, deadline, context)
        # Re-resolve after external calls; the opened path cannot substitute a
        # different cgroup for an original fd merely because the name matches.
        last_group_fd = _open(descriptors, deadline, native.open_group, checked_root_fd, control_group[1:])
        _group(native, last_group_fd, root, deadline, group)
        _unit(unit_query, native, unit_name, expected_unit, deadline)
        _root(native, root_fd, deadline, root)
        _group(native, group_fd, root, deadline, group)
        _context(native, deadline, context)
        identity = LinuxScopeRecoveryIdentity(
            RECOVERY_VERSION, *context, unit_name, invocation_id, launch_nonce,
            root[2], control_group, group[1], *root[3:])
        _check_time(deadline)
    except LinuxScopeRecoveryError:
        raise
    except OSError as exc:
        raise LinuxScopeRecoveryError("recovery_lookup_failed") from exc
    except Exception as exc:
        raise LinuxScopeRecoveryError("recovery_native_failed") from exc
    finally:
        _close(native, descriptors, deadline)
    return identity


def probe_recovery_identity(identity, *, unit_query=None, native=None, timeout=2.0):
    """Return same-boot original-subtree proof or explicit false/code, never kill.

    Only ENOENT from the constrained directory lookup is removal evidence.
    Missing unit/events, new mount/group identities and callback/native errors
    cannot grant success. The result is an observation, not a future admission
    lock against an external actor joining/migrating processes.
    """
    descriptors, adapter = [], None
    try:
        if type(identity) is not LinuxScopeRecoveryIdentity:
            raise LinuxScopeRecoveryError("recovery_identity_invalid")
        deadline = _deadline(timeout)
        adapter = _adapter(native)
        expected_context = identity.machine_id, identity.boot_id
        _context(adapter, deadline, expected_context)
        root_fd = _open(descriptors, deadline, adapter.open_root)
        root = _root(adapter, root_fd, deadline)
        if root[2] != identity.root_mount_id_unique:
            raise LinuxScopeRecoveryError("recovery_mount_changed")
        if root[3:] != (identity.root_device_major, identity.root_device_minor):
            raise LinuxScopeRecoveryError("recovery_device_changed")
        try:
            group_fd = _open(descriptors, deadline, adapter.open_group, root_fd, identity.control_group[1:])
        except OSError as exc:
            if exc.errno != errno.ENOENT:
                raise
            _root(adapter, root_fd, deadline, root)
            _context(adapter, deadline, expected_context)
            return_code = "recovery_removed"
        else:
            expected_group = (0x4000, identity.group_inode, root[2], *root[3:])
            _group(adapter, group_fd, root, deadline, expected_group)
            expected_unit = identity.invocation_id, identity.control_group
            _unit(unit_query, adapter, identity.unit_name, expected_unit, deadline)
            if _populated(adapter, group_fd, deadline):
                return_code = "recovery_populated"
            else:
                _unit(unit_query, adapter, identity.unit_name, expected_unit, deadline)
                try:
                    last_group_fd = _open(descriptors, deadline, adapter.open_group, root_fd, identity.control_group[1:])
                except OSError as exc:
                    if exc.errno != errno.ENOENT:
                        raise
                    return_code = "recovery_removed"
                else:
                    _group(adapter, last_group_fd, root, deadline, expected_group)
                    _group(adapter, group_fd, root, deadline, expected_group)
                    return_code = "recovery_populated" if _populated(adapter, last_group_fd, deadline) else "recovery_empty"
                    _unit(unit_query, adapter, identity.unit_name, expected_unit, deadline)
                    _group(adapter, group_fd, root, deadline, expected_group)
            _root(adapter, root_fd, deadline, root)
            _context(adapter, deadline, expected_context)
        _check_time(deadline)
        result = LinuxScopeRecoveryResult(return_code in _SUCCESS_CODES, return_code)
    except LinuxScopeRecoveryError as exc:
        result = LinuxScopeRecoveryResult(False, exc.code)
    except OSError:
        result = LinuxScopeRecoveryResult(False, "recovery_lookup_failed")
    except Exception:
        result = LinuxScopeRecoveryResult(False, "recovery_native_failed")
    finally:
        if adapter is not None:
            try:
                _close(adapter, descriptors, deadline)
            except LinuxScopeRecoveryError as exc:
                result = LinuxScopeRecoveryResult(False, exc.code)
    return result


__all__ = ["RECOVERY_VERSION", "MAX_RECOVERY_TIMEOUT", "RECOVERY_CODES", "LinuxScopeRecoveryError",
           "LinuxScopeRecoveryIdentity", "LinuxScopeRecoveryResult", "capture_recovery_identity",
           "probe_recovery_identity"]
