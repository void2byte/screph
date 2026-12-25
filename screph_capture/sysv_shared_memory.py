"""One System V shared-memory segment, the kind the X server's MIT-SHM extension attaches.

The segment is marked for removal as soon as its creator has attached it. Linux
still lets other processes attach it by number while anyone uses it and frees it
with the last one, so a killed process never leaves memory behind.
"""
from __future__ import annotations

import ctypes as C
import os

_IPC_CREAT, _IPC_RMID, _IPC_STAT, _SHM_RDONLY = 0o1000, 0, 2, 0o10000
_VIEW_READ, _VIEW_WRITE = 0x100, 0x200  # PyBUF_READ, PyBUF_WRITE
_LIBRARY = None
_memory_view = C.PYFUNCTYPE(C.py_object, C.c_void_p, C.c_ssize_t, C.c_int)(("PyMemoryView_FromMemory", C.pythonapi))


def _libc():
    global _LIBRARY
    if _LIBRARY is None:
        library = C.CDLL(None, use_errno=True)
        library.shmget.argtypes, library.shmget.restype = [C.c_int, C.c_size_t, C.c_int], C.c_int
        library.shmat.argtypes, library.shmat.restype = [C.c_int, C.c_void_p, C.c_int], C.c_void_p
        library.shmdt.argtypes, library.shmdt.restype = [C.c_void_p], C.c_int
        library.shmctl.argtypes, library.shmctl.restype = [C.c_int, C.c_int, C.c_void_p], C.c_int
        _LIBRARY = library
    return _LIBRARY


def _failed(action: str) -> OSError:
    code = C.get_errno()
    return OSError(code, f"{action}: {os.strerror(code)}")


class _Status(C.Structure):
    """The fields of Linux ``struct shmid_ds`` read here; 64-bit layout."""
    _fields_ = [("key", C.c_int), ("uid", C.c_uint), ("gid", C.c_uint), ("creator_uid", C.c_uint),
                ("permissions", C.c_ubyte * 32), ("size", C.c_size_t), ("rest", C.c_ubyte * 128)]


class SysVBlock:
    """``size``, ``buf`` and ``close`` as ``multiprocessing.shared_memory.SharedMemory`` has them."""

    def __init__(self, shm_id: int, size: int, *, read_only: bool):
        self.shm_id, self.size = shm_id, size
        address = _libc().shmat(shm_id, None, _SHM_RDONLY if read_only else 0)
        if address in (None, C.c_void_p(-1).value):
            raise _failed("Cannot attach the shared frame segment")
        self.address = address
        self.buf = _memory_view(address, size, _VIEW_READ if read_only else _VIEW_WRITE)

    @classmethod
    def create(cls, size: int) -> SysVBlock:
        shm_id = _libc().shmget(0, size, _IPC_CREAT | 0o600)
        if shm_id < 0:
            raise _failed("Cannot create a shared frame segment")
        try:
            return cls(shm_id, size, read_only=False)
        finally:
            _libc().shmctl(shm_id, _IPC_RMID, None)

    @classmethod
    def open(cls, shm_id: int) -> SysVBlock:
        status = _Status()
        if _libc().shmctl(shm_id, _IPC_STAT, C.byref(status)) < 0:
            raise _failed("The shared frame segment is gone")
        if status.creator_uid != os.geteuid():
            raise PermissionError("The shared frame segment belongs to another user")
        return cls(shm_id, status.size, read_only=True)

    def close(self) -> None:
        """Detach; raises ``BufferError`` while an array still views the memory."""
        if self.buf is None:
            return
        self.buf.release()
        self.buf = None
        _libc().shmdt(self.address)
