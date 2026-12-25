"""One shared-memory block carrying window pixels from the worker to its parent.

The pipe keeps the bounded, validated header. Pixels are written into the block
once by the worker. The parent takes a BGRA snapshot or projects the shared
rows directly into its final BGR allocation. The window
protocol is strictly request/reply, so the single block is never written while
the parent reads it. The parent still returns owned immutable ``bytes``.

On Windows the block is a named file mapping with an unguessable name, on Linux a
System V segment known by its number (``sysv_shared_memory``), which the X server
can fill itself. Either grants nothing beyond what the same user's processes
already have, disappears with its last user and never touches a disk file.
"""
from __future__ import annotations

import re
import sys
import threading
import uuid

from .window_contracts import MAX_WINDOW_FRAME_BYTES

_NAME = re.compile(r"(?:screph-frame-[0-9a-f]{32}|screph-sysv-[0-9]{1,10})\Z")
_SYSV_PREFIX = "screph-sysv-"
_DESCRIPTOR_KEYS = {"name", "bytes"}


class SharedFrameError(ValueError):
    pass


def validate_shared_descriptor(value) -> tuple[str, int]:
    if type(value) is not dict or set(value) != _DESCRIPTOR_KEYS:
        raise SharedFrameError("Invalid shared frame descriptor")
    name, size = value["name"], value["bytes"]
    if (type(name) is not str or _NAME.fullmatch(name) is None
            or type(size) is not int or not 0 < size <= MAX_WINDOW_FRAME_BYTES):
        raise SharedFrameError("Invalid shared frame descriptor")
    return name, size


def _create_block(size: int):
    """(announced name, block) of a new block."""
    if sys.platform.startswith("linux"):
        from .sysv_shared_memory import SysVBlock
        block = SysVBlock.create(size)
        return _SYSV_PREFIX + str(block.shm_id), block
    # Imported on first use: a worker whose protocol sends pixels through the pipe never needs it.
    from multiprocessing import shared_memory
    name = "screph-frame-" + uuid.uuid4().hex
    return name, shared_memory.SharedMemory(name=name, create=True, size=size)


def _open_block(name: str):
    if name.startswith(_SYSV_PREFIX):
        from .sysv_shared_memory import SysVBlock
        return SysVBlock.open(int(name[len(_SYSV_PREFIX):]))
    from multiprocessing import shared_memory
    return shared_memory.SharedMemory(name=name, create=False)


class SharedPixels:
    """Pixels held in the writer's current block; stale after its next allocation."""

    __slots__ = ("_writer", "_serial", "_size")

    def __init__(self, writer, serial, size):
        self._writer, self._serial, self._size = writer, serial, size

    def __len__(self) -> int:
        return self._size

    @property
    def array(self):
        """Writable ``uint8`` view of exactly these pixels; do not retain it."""
        return self._writer._array(self)


class SharedFrameWriter:
    """Worker side: owns the block and hands out one frame-sized region at a time."""

    def __init__(self):
        self._block = None
        self._name = ""
        self._serial = 0
        self._retired = []

    def allocate(self, size: int) -> SharedPixels:
        if type(size) is not int or not 0 < size <= MAX_WINDOW_FRAME_BYTES:
            raise SharedFrameError("Invalid shared frame size")
        self._serial += 1  # Every earlier token is stale from here on.
        if self._block is None or self._block.size < size:
            self._release()
            self._name, self._block = _create_block(size)
        return SharedPixels(self, self._serial, size)

    def store(self, pixels: bytes) -> SharedPixels:
        """Copy already owned bytes into the block (connections without direct readback)."""
        token = self.allocate(len(pixels))
        self._block.buf[:len(pixels)] = pixels
        return token

    def block(self, token):
        """The block holding these current pixels, for a native library that fills it."""
        if token._writer is not self or token._serial != self._serial or self._block is None:
            raise SharedFrameError("Stale shared frame pixels")
        return self._block

    def _array(self, token):
        self.block(token)
        import numpy as np
        # A transient view: a retained one would keep the block from closing.
        return np.frombuffer(self._block.buf, dtype=np.uint8, count=token._size)

    def descriptor(self, token) -> dict:
        if (not isinstance(token, SharedPixels) or token._writer is not self
                or token._serial != self._serial or self._block is None):
            raise SharedFrameError("Stale shared frame pixels")
        return {"name": self._name, "bytes": token._size}

    def _release(self):
        block, self._block = self._block, None
        if block is not None:
            self._retired.append(block)
        remaining = []
        for block in self._retired:
            try:
                block.close()
            except BufferError:
                remaining.append(block)  # A transient array still views it; retry later.
        self._retired = remaining

    def close(self):
        self._serial += 1
        self._release()


class SharedFrameReader:
    """Parent side. Lock the mapping until the owned output has been filled."""

    def __init__(self):
        self._lock = threading.Lock()
        self._block = None
        self._name = None

    def read(self, descriptor, *, bgr_rows: tuple[int, int, int] | None = None) -> bytes:
        """For validated BGRA rows, pass (width, height, stride) to drop alpha while reading."""
        name, size = validate_shared_descriptor(descriptor)
        with self._lock:
            if self._name != name:
                self._close_locked()
                try:
                    self._block = _open_block(name)
                except (OSError, ValueError) as exc:
                    raise SharedFrameError("Shared frame block is unavailable") from exc
                self._name = name
            if self._block.size < size:
                raise SharedFrameError("Shared frame block is smaller than its frame")
            with self._block.buf[:size] as view:
                if bgr_rows is None:
                    return bytes(view)
                from .bgr import packed_bgr
                return packed_bgr(view, *bgr_rows, channels=4)

    def _close_locked(self):
        block, self._block, self._name = self._block, None, None
        if block is not None:
            block.close()

    def close(self):
        with self._lock:
            self._close_locked()
