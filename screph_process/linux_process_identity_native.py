"""Lazy bounded Linux I/O for read-only process birth observations.

Supported ABI: little-endian LP64 x86_64/aarch64. openat2 (Linux 5.6), pidfd,
nsfs type metadata, proc NSpid/fdinfo and time-namespace offsets are mandatory.
No signals, wait/reap, setns, desktop work or fallback PID authority exists.
"""
from __future__ import annotations

import ctypes
import errno
import os
import platform
import re
import stat
import sys
import threading
import time
from contextlib import contextmanager

from .linux_process_identity import LinuxProcessBirthError


_PROC_MAGIC = 0x9fa0
_NSFS_MAGIC = 0x6e736673
_BENEATH = 0x08
_NO_SYMLINKS = 0x04
_NO_XDEV = 0x01
_NS_GET_NSTYPE = 0xb703  # include/uapi/linux/nsfs.h: _IO(0xb7, 3).
_HEX = re.compile(rb"[0-9a-f]{32}\Z")
_BOOT = re.compile(rb"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\Z")


class _OpenHow(ctypes.Structure):
    # include/uapi/linux/openat2.h: three __u64, 24 bytes, alignment 8.
    _fields_ = [("flags", ctypes.c_uint64), ("mode", ctypes.c_uint64), ("resolve", ctypes.c_uint64)]


class _StatFs(ctypes.Structure):
    # Linux asm-generic/statfs.h and x86_64 statfs.h, LP64: 120 bytes.
    _fields_ = [
        ("type", ctypes.c_int64), ("bsize", ctypes.c_int64),
        ("blocks", ctypes.c_int64), ("bfree", ctypes.c_int64), ("bavail", ctypes.c_int64),
        ("files", ctypes.c_int64), ("ffree", ctypes.c_int64),
        ("fsid", ctypes.c_int32 * 2), ("namelen", ctypes.c_int64),
        ("frsize", ctypes.c_int64), ("flags", ctypes.c_int64), ("spare", ctypes.c_int64 * 4),
    ]


def _check(deadline):
    if time.monotonic() >= deadline:
        raise LinuxProcessBirthError("process_birth_timeout")


def _close(fd):
    try:
        os.close(fd)
    except Exception as exc:
        # On Linux an EINTR close has already released the descriptor. Never
        # retry a numeric fd that could have been reused in another thread.
        raise LinuxProcessBirthError("process_birth_fd_close_failed") from exc


def _new_fd(operation, deadline):
    _check(deadline)
    fd = operation()
    try:
        _check(deadline)
    except Exception:
        _close(fd)
        raise
    return fd


@contextmanager
def _owned_fd(fd, deadline):
    try:
        _check(deadline)
        yield fd
    finally:
        _close(fd)
    _check(deadline)


class LinuxProcessIdentityNative:
    """Inert constructor; every returned descriptor transfers to its caller."""

    def __init__(self):
        self._libc = None

    def _ensure(self):
        if self._libc is not None:
            return
        if sys.platform != "linux":
            raise LinuxProcessBirthError("process_birth_platform_unsupported")
        if (platform.machine().lower() not in {"x86_64", "aarch64"} or sys.byteorder != "little"
                or ctypes.sizeof(ctypes.c_void_p) != 8 or ctypes.sizeof(ctypes.c_long) != 8
                or ctypes.sizeof(_OpenHow) != 24 or ctypes.alignment(_OpenHow) != 8
                or ctypes.sizeof(_StatFs) != 120 or _StatFs.fsid.offset != 56
                or _StatFs.spare.offset != 88):
            raise LinuxProcessBirthError("process_birth_arch_unsupported")
        if not callable(getattr(os, "pidfd_open", None)):
            raise LinuxProcessBirthError("process_birth_pidfd_unavailable")
        try:
            libc = ctypes.CDLL(None, use_errno=True)
            libc.syscall.argtypes = [ctypes.c_long]  # Remaining variadic arguments explicitly typed.
            libc.syscall.restype = ctypes.c_long
            libc.fstatfs.argtypes = [ctypes.c_int, ctypes.POINTER(_StatFs)]
            libc.fstatfs.restype = ctypes.c_int
        except Exception as exc:
            raise LinuxProcessBirthError("process_birth_native_unavailable") from exc
        self._libc = libc

    def _openat2(self, directory, path, flags, resolve):
        self._ensure()
        how = _OpenHow(flags, 0, resolve)
        # openat2=437 on both whitelisted architectures (UAPI syscall tables).
        result = self._libc.syscall(ctypes.c_long(437), ctypes.c_int(directory),
                                    ctypes.c_char_p(os.fsencode(path)), ctypes.byref(how),
                                    ctypes.c_size_t(ctypes.sizeof(how)))
        if result < 0:
            error = ctypes.get_errno()
            if error == errno.ENOSYS:
                raise LinuxProcessBirthError("process_birth_openat2_unavailable")
            raise OSError(error, os.strerror(error))
        return int(result)

    def current_ids(self):
        self._ensure()
        return os.getpid(), threading.get_native_id()

    def open_proc_root(self, deadline):
        self._ensure()
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | os.O_NONBLOCK
        parent = _new_fd(lambda: os.open("/", os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC), deadline)
        result = None
        try:
            with _owned_fd(parent, deadline):
                # Constrain every root path component, but permit /proc's mount.
                result = _new_fd(lambda: self._openat2(parent, "proc", flags, _NO_SYMLINKS), deadline)
        except Exception:
            # No transfer before the parent's close and post-close budget check.
            if result is not None:
                _close(result)
            raise
        return result

    def open_proc_directory(self, directory, path, deadline):
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | os.O_NONBLOCK
        return _new_fd(lambda: self._openat2(directory, path, flags, _BENEATH | _NO_SYMLINKS | _NO_XDEV), deadline)

    def fd_stat(self, fd):
        snapshot = os.fstat(fd)
        return snapshot.st_mode, snapshot.st_dev, snapshot.st_ino

    def fs_type(self, fd):
        self._ensure()
        snapshot = _StatFs()
        if self._libc.fstatfs(fd, ctypes.byref(snapshot)) != 0:
            error = ctypes.get_errno()
            raise OSError(error, os.strerror(error))
        return int(snapshot.type)

    def read_self_link(self, root):
        return os.readlink("self", dir_fd=root)

    def read_thread_link(self, root):
        return os.readlink("thread-self", dir_fd=root)

    def _read(self, fd, limit, deadline, filesystem=None):
        _check(deadline)
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise LinuxProcessBirthError("process_birth_stat_invalid")
        if filesystem is not None and self.fs_type(fd) != filesystem:
            raise LinuxProcessBirthError("process_birth_procfs_unconfirmed")
        result = bytearray()
        for _ in range(limit // 4096 + 2):
            _check(deadline)
            chunk = os.read(fd, min(4096, limit + 1 - len(result)))
            _check(deadline)
            if not chunk:
                return bytes(result)
            result.extend(chunk)
            if len(result) > limit:
                raise LinuxProcessBirthError("process_birth_stat_invalid")
        raise LinuxProcessBirthError("process_birth_stat_invalid")

    def read_proc_file(self, directory, path, limit, deadline):
        if type(limit) is not int or not 1 <= limit <= 65536:
            raise LinuxProcessBirthError("process_birth_native_failed")
        flags = os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC | os.O_NOFOLLOW
        fd = _new_fd(lambda: self._openat2(directory, path, flags, _BENEATH | _NO_SYMLINKS | _NO_XDEV), deadline)
        with _owned_fd(fd, deadline):
            data = self._read(fd, limit, deadline, _PROC_MAGIC)
        return data

    def _context_file(self, path, deadline):
        flags = os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC | os.O_NOFOLLOW
        fd = _new_fd(lambda: os.open(path, flags), deadline)
        with _owned_fd(fd, deadline):
            data = self._read(fd, 128, deadline)
        return data

    def read_context(self, deadline):
        self._ensure()
        try:
            machine = self._context_file("/etc/machine-id", deadline).strip()
            boot = self._context_file("/proc/sys/kernel/random/boot_id", deadline).strip()
            if (_HEX.fullmatch(machine) is None or _BOOT.fullmatch(boot) is None
                    or machine == b"0" * 32 or boot.replace(b"-", b"") == b"0" * 32):
                raise LinuxProcessBirthError("process_birth_context_unknown")
            return machine.decode("ascii"), boot.replace(b"-", b"").decode("ascii")
        except LinuxProcessBirthError:
            raise
        except Exception as exc:
            raise LinuxProcessBirthError("process_birth_context_unknown") from exc

    def open_namespace(self, directory, name, deadline):
        if name not in {"pid", "time", "time_for_children"}:
            raise LinuxProcessBirthError("process_birth_namespace_unknown")
        ns_directory = self.open_proc_directory(directory, "ns", deadline)
        result = None
        try:
            with _owned_fd(ns_directory, deadline):
                # O_PATH|NOFOLLOW permits the final kernel proc symlink while
                # openat2 refuses intermediate symlinks and overmounts. Hold
                # that exact link, then compare its kernel namespace identity
                # with the followed namespace fd; never trust a leaf overmount.
                flags = os.O_PATH | os.O_CLOEXEC | os.O_NOFOLLOW
                link = _new_fd(lambda: self._openat2(ns_directory, name, flags,
                                                    _BENEATH | _NO_SYMLINKS | _NO_XDEV), deadline)
                with _owned_fd(link, deadline):
                    if not stat.S_ISLNK(os.fstat(link).st_mode) or self.fs_type(link) != _PROC_MAGIC:
                        raise LinuxProcessBirthError("process_birth_namespace_unknown")
                    result = _new_fd(lambda: os.open(name, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC,
                                                    dir_fd=ns_directory), deadline)
                    _check(deadline)
                    snapshot = os.fstat(result)
                    expected = "pid" if name == "pid" else "time"
                    if (self.fs_type(result) != _NSFS_MAGIC
                            or os.readlink("", dir_fd=link) != f"{expected}:[{snapshot.st_ino}]"):
                        raise LinuxProcessBirthError("process_birth_namespace_unknown")
                    _check(deadline)
        except Exception:
            if result is not None:
                _close(result)
            raise
        return result

    def namespace_type(self, fd):
        self._ensure()
        import fcntl
        return fcntl.ioctl(fd, _NS_GET_NSTYPE)

    def pidfd_open(self, pid):
        self._ensure()
        try:
            # flags=0 requests the whole process, not the thread-only profile.
            return os.pidfd_open(pid, 0)
        except OSError as exc:
            if exc.errno == errno.ENOSYS:
                raise LinuxProcessBirthError("process_birth_pidfd_unavailable") from exc
            raise

    def pidfd_exited(self, fd):
        self._ensure()
        import select
        poll = select.poll()
        poll.register(fd, select.POLLIN)
        events = poll.poll(0)
        if not events:
            return False
        if (len(events) != 1 or events[0][0] != fd
                or events[0][1] & ~(select.POLLIN | select.POLLHUP)
                or not events[0][1] & select.POLLIN):
            raise LinuxProcessBirthError("process_birth_pidfd_unconfirmed")
        return True

    def close(self, fd):
        _close(fd)
