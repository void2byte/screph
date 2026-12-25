"""Read-only Linux >=6.8 LP64 statx/openat2 adapter for scope recovery.

Only x86_64/aarch64 little-endian LP64 are admitted. Import and construction
load no library and open nothing. This file is excluded from Windows delivery;
the portable recovery codec does not import it when reading saved identities.
"""
from __future__ import annotations

import ctypes
import errno
import os
import platform
import re
import stat
import sys
import uuid

from .linux_scope_recovery import (
    LinuxScopeRecoveryError, _CGROUP2_MAGIC, _MAX_EVENTS_BYTES,
    _STATX_REQUIRED_MASK, _uuid_hex,
)


# Exact Linux v6.8 UAPI, rather than a libc statx declaration that may be older:
# https://raw.githubusercontent.com/torvalds/linux/v6.8/include/uapi/linux/stat.h
# https://raw.githubusercontent.com/torvalds/linux/v6.8/include/uapi/linux/openat2.h
# https://raw.githubusercontent.com/torvalds/linux/v6.8/include/uapi/asm-generic/statfs.h
class _StatxTimestamp(ctypes.Structure):
    _fields_ = [("sec", ctypes.c_int64), ("nsec", ctypes.c_uint32), ("reserved", ctypes.c_int32)]


class _Statx(ctypes.Structure):
    _fields_ = [
        ("mask", ctypes.c_uint32), ("blksize", ctypes.c_uint32), ("attributes", ctypes.c_uint64),
        ("nlink", ctypes.c_uint32), ("uid", ctypes.c_uint32), ("gid", ctypes.c_uint32),
        ("mode", ctypes.c_uint16), ("spare0", ctypes.c_uint16),
        ("ino", ctypes.c_uint64), ("size", ctypes.c_uint64), ("blocks", ctypes.c_uint64),
        ("attributes_mask", ctypes.c_uint64),
        ("atime", _StatxTimestamp), ("btime", _StatxTimestamp),
        ("ctime", _StatxTimestamp), ("mtime", _StatxTimestamp),
        ("rdev_major", ctypes.c_uint32), ("rdev_minor", ctypes.c_uint32),
        ("dev_major", ctypes.c_uint32), ("dev_minor", ctypes.c_uint32),
        ("mnt_id", ctypes.c_uint64), ("dio_mem_align", ctypes.c_uint32),
        ("dio_offset_align", ctypes.c_uint32), ("spare3", ctypes.c_uint64 * 12),
    ]


class _OpenHow(ctypes.Structure):
    _fields_ = [("flags", ctypes.c_uint64), ("mode", ctypes.c_uint64), ("resolve", ctypes.c_uint64)]


class _Statfs(ctypes.Structure):
    # __statfs_word is signed kernel long on the two admitted LP64 ABIs.
    _fields_ = [
        ("type", ctypes.c_int64), ("bsize", ctypes.c_int64), ("blocks", ctypes.c_int64),
        ("bfree", ctypes.c_int64), ("bavail", ctypes.c_int64), ("files", ctypes.c_int64),
        ("ffree", ctypes.c_int64), ("fsid", ctypes.c_int32 * 2),
        ("namelen", ctypes.c_int64), ("frsize", ctypes.c_int64), ("flags", ctypes.c_int64),
        ("spare", ctypes.c_int64 * 4),
    ]


# x86 syscall_64.tbl and arm64's asm-generic/unistd.h, Linux v6.8:
# https://github.com/torvalds/linux/blob/v6.8/arch/x86/entry/syscalls/syscall_64.tbl
# https://raw.githubusercontent.com/torvalds/linux/v6.8/include/uapi/asm-generic/unistd.h
_SYSCALLS = {"x86_64": (332, 437), "aarch64": (291, 437)}
_AT_EMPTY_PATH = 0x1000
_AT_SYMLINK_NOFOLLOW = 0x100
_AT_NO_AUTOMOUNT = 0x800
_RESOLVE_NO_SYMLINKS = 0x04
_GROUP_RESOLVE = 0x01 | 0x04 | 0x08  # NO_XDEV | NO_SYMLINKS | BENEATH.
_ROOT_PATH = "sys/fs/cgroup"
_READ_ATTEMPTS = 8
_LOOKUP_ATTEMPTS = 3


def _profile_syscalls(architecture, release, pointer_size, long_size, byte_order):
    if architecture not in _SYSCALLS or pointer_size != 8 or long_size != 8 or byte_order != "little":
        raise LinuxScopeRecoveryError("recovery_arch_unsupported")
    match = re.match(r"([0-9]+)\.([0-9]+)(?:[.\-+]|$)", release) if type(release) is str and len(release) <= 256 else None
    if match is None or tuple(map(int, match.groups())) < (6, 8):
        raise LinuxScopeRecoveryError("recovery_kernel_unsupported")
    return _SYSCALLS[architecture]


class LinuxScopeRecoveryNative:
    """Short-lived read-only fd operations; caller owns the returned directory fds."""

    def __init__(self):
        self._lib = None
        self._syscalls = None

    def _library(self):
        if self._lib is not None:
            return self._lib
        if sys.platform != "linux":
            raise LinuxScopeRecoveryError("recovery_platform_unsupported")
        architecture = platform.machine().lower()
        syscalls = _profile_syscalls(architecture, os.uname().release, ctypes.sizeof(ctypes.c_void_p),
                                    ctypes.sizeof(ctypes.c_long), sys.byteorder)
        if (ctypes.sizeof(_Statx) != 256 or ctypes.sizeof(_OpenHow) != 24
                or ctypes.sizeof(_Statfs) != 120):
            raise LinuxScopeRecoveryError("recovery_arch_unsupported")
        try:
            library = ctypes.CDLL(None, use_errno=True)
            library.syscall.argtypes = [ctypes.c_long]  # Variadic arguments below are explicitly typed.
            library.syscall.restype = ctypes.c_long
            library.fstatfs.argtypes = [ctypes.c_int, ctypes.POINTER(_Statfs)]
            library.fstatfs.restype = ctypes.c_int
        except (OSError, AttributeError) as exc:
            raise LinuxScopeRecoveryError("recovery_native_unavailable") from exc
        self._lib, self._syscalls = library, syscalls
        return library

    def stat_fd(self, descriptor):
        library = self._library()
        value = _Statx()
        result = library.syscall(
            ctypes.c_long(self._syscalls[0]), ctypes.c_int(descriptor), ctypes.c_char_p(b""),
            ctypes.c_int(_AT_EMPTY_PATH | _AT_SYMLINK_NOFOLLOW | _AT_NO_AUTOMOUNT),
            ctypes.c_uint(_STATX_REQUIRED_MASK), ctypes.byref(value))
        if result != 0:
            error = ctypes.get_errno()
            if error in {errno.ENOSYS, errno.EINVAL}:
                raise LinuxScopeRecoveryError("recovery_statx_unavailable")
            raise OSError(error, "statx original fd failed")
        return value.mask, value.mode, value.ino, value.mnt_id, value.dev_major, value.dev_minor

    def filesystem_magic(self, descriptor):
        library = self._library()
        value = _Statfs()
        if library.fstatfs(ctypes.c_int(descriptor), ctypes.byref(value)) != 0:
            raise LinuxScopeRecoveryError("recovery_filesystem_unconfirmed")
        return value.type

    def _openat2(self, directory, path, flags, resolve):
        library = self._library()
        how = _OpenHow(flags, 0, resolve)
        result = library.syscall(
            ctypes.c_long(self._syscalls[1]), ctypes.c_int(directory),
            ctypes.c_char_p(path.encode("ascii")), ctypes.byref(how), ctypes.c_size_t(ctypes.sizeof(how)))
        if result < 0:
            error = ctypes.get_errno()
            if error in {errno.ENOSYS, errno.EINVAL, errno.E2BIG}:
                raise LinuxScopeRecoveryError("recovery_openat2_unavailable")
            raise OSError(error, "constrained cgroup lookup failed")
        return int(result)

    def open_root(self):
        self._library()
        # '/' has no intermediate components. openat2 rejects symlinks anywhere
        # in sys/fs/cgroup while deliberately allowing its legitimate mount.
        parent = os.open("/", os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        result = None
        try:
            result = self._openat2(parent, _ROOT_PATH, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC,
                                   _RESOLVE_NO_SYMLINKS)
        finally:
            try:
                os.close(parent)
            except OSError as exc:
                if result is not None:
                    try:
                        os.close(result)
                    except OSError:
                        pass
                raise LinuxScopeRecoveryError("recovery_fd_close_failed") from exc
        return result

    def open_group(self, root_descriptor, relative_path):
        return self._openat2(root_descriptor, relative_path,
                             os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC, _GROUP_RESOLVE)

    def _open_events(self, group_descriptor):
        for attempt in range(_LOOKUP_ATTEMPTS):
            try:
                return self._openat2(group_descriptor, "cgroup.events", os.O_RDONLY | os.O_CLOEXEC,
                                     _GROUP_RESOLVE)
            except OSError as exc:
                if exc.errno != errno.EAGAIN:
                    raise
                if attempt == _LOOKUP_ATTEMPTS - 1:
                    raise LinuxScopeRecoveryError("recovery_lookup_retry_exhausted") from exc
        raise AssertionError("bounded events lookup exhausted")

    @staticmethod
    def _read_all(descriptor, limit):
        value = bytearray()
        for _ in range(_READ_ATTEMPTS):
            data = os.read(descriptor, limit + 1 - len(value))
            if not data:
                return bytes(value)
            value.extend(data)
            if len(value) > limit:
                break
        raise LinuxScopeRecoveryError("recovery_events_invalid")

    def read_events(self, group_descriptor):
        group = self.stat_fd(group_descriptor)
        descriptor = self._open_events(group_descriptor)
        try:
            value = self.stat_fd(descriptor)
            if (value[0] & _STATX_REQUIRED_MASK != _STATX_REQUIRED_MASK
                    or value[1] & 0xf000 != 0x8000 or value[3:] != group[3:]
                    or self.filesystem_magic(descriptor) != _CGROUP2_MAGIC):
                raise LinuxScopeRecoveryError("recovery_events_unconfirmed")
            raw = self._read_all(descriptor, _MAX_EVENTS_BYTES)
            if self.stat_fd(descriptor) != value:
                raise LinuxScopeRecoveryError("recovery_events_unconfirmed")
            return raw
        finally:
            try:
                os.close(descriptor)
            except OSError as exc:
                raise LinuxScopeRecoveryError("recovery_fd_close_failed") from exc

    def _context_file(self, path, limit):
        descriptor = os.open(path, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                raise LinuxScopeRecoveryError("recovery_context_unknown")
            return self._read_all(descriptor, limit)
        finally:
            try:
                os.close(descriptor)
            except OSError as exc:
                raise LinuxScopeRecoveryError("recovery_fd_close_failed") from exc

    def read_context(self):
        self._library()
        machine = self._context_file("/etc/machine-id", 33).removesuffix(b"\n").decode("ascii")
        boot = self._context_file("/proc/sys/kernel/random/boot_id", 37).removesuffix(b"\n").decode("ascii")
        if not _uuid_hex(machine):
            raise LinuxScopeRecoveryError("recovery_context_unknown")
        try:
            boot_uuid = uuid.UUID(boot)
        except ValueError as exc:
            raise LinuxScopeRecoveryError("recovery_context_unknown") from exc
        if str(boot_uuid) != boot or not _uuid_hex(boot_uuid.hex):
            raise LinuxScopeRecoveryError("recovery_context_unknown")
        return machine, boot_uuid.hex

    @staticmethod
    def query_unit(unit_name, *, deadline):
        from .linux_scope_bus import SystemdUserScopeBus
        bus = None
        try:
            bus = SystemdUserScopeBus()
            path = bus.unit_path(unit_name, deadline=deadline)
            invocation = bus.property(path, "org.freedesktop.systemd1.Unit", "InvocationID", deadline=deadline)
            group = bus.property(path, "org.freedesktop.systemd1.Unit", "ControlGroup", deadline=deadline)
            repeated = bus.property(path, "org.freedesktop.systemd1.Unit", "InvocationID", deadline=deadline)
            if (type(invocation) is not bytes or len(invocation) != 16 or not any(invocation)
                    or repeated != invocation or type(group) is not str):
                raise LinuxScopeRecoveryError("recovery_unit_unconfirmed")
            return invocation.hex(), group
        except LinuxScopeRecoveryError:
            raise
        except Exception as exc:
            raise LinuxScopeRecoveryError("recovery_unit_unconfirmed") from exc
        finally:
            if bus is not None:
                try:
                    bus.close()
                except Exception as exc:
                    raise LinuxScopeRecoveryError("recovery_unit_unconfirmed") from exc

    @staticmethod
    def close_fd(descriptor):
        # Linux close errors have ambiguous ownership; never retry by numeric fd.
        os.close(descriptor)


__all__ = ["LinuxScopeRecoveryNative"]
