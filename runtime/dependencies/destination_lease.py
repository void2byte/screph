"""One retained mutation lease for a canonical runtime root.

Coordination files are persistent siblings of the runtime root, outside replaced
venvs. Windows pins the directory chain against deletion/rename. POSIX validates
the chain and coordinates participating writers; it cannot prevent an unrelated
process from renaming directories. No PID files, stale-file deletion or queues.
"""
from __future__ import annotations

import errno
import hashlib
import os
from pathlib import Path
import stat

from .install_process import InstallProcessError


if os.name == "nt":
    import ctypes
    from ctypes import wintypes

    class _FileInformation(ctypes.Structure):
        _fields_ = (
            ("attributes", wintypes.DWORD), ("created", wintypes.FILETIME),
            ("accessed", wintypes.FILETIME), ("written", wintypes.FILETIME),
            ("volume", wintypes.DWORD), ("size_high", wintypes.DWORD),
            ("size_low", wintypes.DWORD), ("links", wintypes.DWORD),
            ("index_high", wintypes.DWORD), ("index_low", wintypes.DWORD),
        )

    _kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    _create_file = _kernel.CreateFileW
    _create_file.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                            wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    _create_file.restype = wintypes.HANDLE
    _file_information = _kernel.GetFileInformationByHandle
    _file_information.argtypes = (wintypes.HANDLE, ctypes.POINTER(_FileInformation))
    _file_information.restype = wintypes.BOOL
    _close_handle = _kernel.CloseHandle
    _close_handle.argtypes = (wintypes.HANDLE,)
    _close_handle.restype = wintypes.BOOL
    _INVALID_HANDLE = ctypes.c_void_p(-1).value


def _windows_path(path):
    value = str(path)
    if value.startswith("\\\\?\\"):
        return value
    return "\\\\?\\UNC\\" + value[2:] if value.startswith("\\\\") else "\\\\?\\" + value


def _identity(native):
    if os.name == "nt":
        info = _FileInformation()
        if not _file_information(native, ctypes.byref(info)):
            raise ctypes.WinError(ctypes.get_last_error())
        return (int(info.volume), (int(info.index_high) << 32) | int(info.index_low)), info
    info = os.fstat(native)
    return (info.st_dev, info.st_ino), info


class DestinationMutationLease:
    def __init__(self, runtime_root):
        declared = Path(runtime_root).expanduser()
        if not declared.is_absolute():
            raise InstallProcessError("install_destination_invalid")
        self.declared_root = declared.absolute()
        self.root = declared.resolve(strict=False)
        key = str(self.root).casefold() if os.name == "nt" else str(self.root)
        self.directory = self.root.parent / ".screph-runtime-locks"
        self.path = self.directory / (hashlib.sha256(key.encode("utf-8")).hexdigest() + ".lock")
        self._directories = []
        self._file = None
        self._file_identity = None
        self._held = False
        self._attempted = False
        self._close_uncertain = False

    @property
    def is_held(self):
        return self._held

    def _pin_directory(self, path):
        if os.name == "nt":
            # FILE_LIST_DIRECTORY is the minimum directory data access that
            # participates in sharing. Access=0 metadata handles allow rename
            # despite missing share-delete; no contents are enumerated here.
            native = _create_file(_windows_path(path), 1, 3, None, 3,
                                  0x02000000 | 0x00200000, None)
            if native == _INVALID_HANDLE:
                raise ctypes.WinError(ctypes.get_last_error())
        else:
            native = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        # Retain the handle before inspecting it: even failed admission has an
        # original cleanup owner, including a failed close of a partial chain.
        self._directories.append((path, native, None))
        identity, info = _identity(native)
        valid = ((info.attributes & 0x10 and not info.attributes & 0x400)
                 if os.name == "nt" else stat.S_ISDIR(info.st_mode))
        if not valid:
            raise InstallProcessError("install_destination_changed")
        self._directories[-1] = (path, native, identity)

    def _validate_file(self):
        identity, info = _identity(self._file)
        if os.name == "nt":
            valid = not info.attributes & (0x10 | 0x400) and info.links == 1
        else:
            lexical = self.path.lstat()
            valid = (stat.S_ISREG(info.st_mode) and info.st_nlink == 1
                     and stat.S_ISREG(lexical.st_mode)
                     and (lexical.st_dev, lexical.st_ino) == identity)
        if not valid or (self._file_identity is not None and identity != self._file_identity):
            raise InstallProcessError("install_destination_lease_changed")
        self._file_identity = identity

    def acquire(self):
        if self._attempted:
            raise InstallProcessError("install_destination_lease_already_started")
        self._attempted = True
        if self.declared_root.resolve(strict=False) != self.root:
            raise InstallProcessError("install_destination_changed")
        # Pin every existing ancestor. Creation of the finite coordination
        # namespace is the only effect permitted before owning the gate.
        chain = list(reversed(self.root.parent.parents)) + [self.root.parent]
        for path in chain:
            path.mkdir(exist_ok=True)
            self._pin_directory(path)
        self.directory.mkdir(exist_ok=True)
        self._pin_directory(self.directory)
        if self.root.exists():
            self._pin_directory(self.root)
        if os.name == "nt":
            native = _create_file(_windows_path(self.path), 0x80000000 | 0x40000000,
                                  0, None, 4, 0x00200000, None)
            if native == _INVALID_HANDLE:
                error = ctypes.get_last_error()
                if error in {32, 33}:
                    raise InstallProcessError("install_destination_busy")
                raise ctypes.WinError(error)
            self._file = native
            self._held = True
        else:
            import fcntl
            self._file = os.open(self.path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
            self._validate_file()
            try:
                fcntl.flock(self._file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                if exc.errno in {errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK}:
                    raise InstallProcessError("install_destination_busy") from exc
                raise
            self._held = True
        self._validate_file()
        self.revalidate()
        return self

    def revalidate(self):
        if not self._held or self._close_uncertain:
            raise InstallProcessError("install_destination_lease_not_held")
        if self.declared_root.resolve(strict=False) != self.root:
            raise InstallProcessError("install_destination_changed")
        for path, native, expected in self._directories:
            actual, _ = _identity(native)
            if actual != expected:
                raise InstallProcessError("install_destination_changed")
            if os.name != "nt":
                lexical = path.lstat()
                if not stat.S_ISDIR(lexical.st_mode) or (lexical.st_dev, lexical.st_ino) != expected:
                    raise InstallProcessError("install_destination_changed")
        self._validate_file()
        # A previously absent root can first be created by venv. Pin it as soon
        # as it exists, before any later command or mutation is admitted.
        if self.root.exists() and not any(path == self.root for path, _, _ in self._directories):
            self._pin_directory(self.root)

    def _close(self, native):
        if os.name == "nt":
            try:
                return bool(_close_handle(native))
            except Exception:
                # Unlike a native BOOL failure, an adapter exception may have
                # followed successful close. Do not retry a possibly reused
                # HANDLE value or release the remaining supporting authority.
                self._close_uncertain = True
                return False
        try:
            os.close(native)
        except OSError:
            # POSIX may have consumed the fd already. Never retry that number,
            # treat EBADF as proof, or accidentally close a reused descriptor.
            self._close_uncertain = True
            return False
        return True

    def release(self):
        if self._close_uncertain:
            return False
        # Keep the actual gate until all supporting directory handles close.
        # A failed Windows close keeps exactly that original handle for retry.
        while self._directories:
            _, native, _ = self._directories[-1]
            if not self._close(native):
                return False
            self._directories.pop()
        if self._file is not None:
            if not self._close(self._file):
                return False
            self._file = None
        self._held = False
        return True
