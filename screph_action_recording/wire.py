"""Messages between the machine that is recorded and the machine that keeps the recording.

One message is a JSON header and an optional block of bytes. The same messages travel through any
byte stream: a pipe to a child process, SSH, or whatever command connects the two machines.
"""

from __future__ import annotations

import json
import struct
import threading

VERSION = 1
MAX_HEADER = 1024 * 1024
MAX_PAYLOAD = 256 * 1024 * 1024
_LENGTHS = struct.Struct(">4sII")
_MAGIC = b"SAR1"


class WireError(RuntimeError):
    """The peer does not speak this protocol or the stream is damaged."""


def _header(row: dict, payload) -> bytes:
    head = json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(head) > MAX_HEADER or len(payload) > MAX_PAYLOAD:
        raise WireError("message is too large")
    return head


class StreamWire:
    """Messages over a pair of binary files.

    The files should be unbuffered: a buffered one keeps its lock while a thread waits for data, and
    then neither closing it nor the end of the process can proceed.
    """

    def __init__(self, reader, writer):
        self._reader, self._writer = reader, writer
        self._lock = threading.Lock()

    def send(self, row: dict, payload=b"") -> None:
        head = _header(row, payload)
        with self._lock:
            self._write(_LENGTHS.pack(_MAGIC, len(head), len(payload)) + head)
            self._write(payload)

    def receive(self) -> tuple[dict, bytes] | None:
        """The next message, or None at the end of the stream."""
        start = self._read(_LENGTHS.size, end_allowed=True)
        if not start:
            return None
        magic, head, payload = _LENGTHS.unpack(start)
        if magic != _MAGIC or head > MAX_HEADER or payload > MAX_PAYLOAD:
            raise WireError("unexpected output of the connection command: "
                            + start.decode("utf-8", "replace").strip()[:80])
        return json.loads(self._read(head)), self._read(payload) if payload else b""

    def _write(self, data) -> None:
        left = memoryview(data)
        while left:
            left = left[self._writer.write(left) or 0:]

    def _read(self, size: int, *, end_allowed: bool = False) -> bytes:
        parts, left = [], size
        while left:
            part = self._reader.read(left)
            if not part:
                if end_allowed and left == size:
                    return b""
                raise WireError("the connection ended inside a message")
            parts.append(part)
            left -= len(part)
        return b"".join(parts)


class ConnectionWire:
    """Messages over a ``multiprocessing`` connection to a worker of the same machine."""

    def __init__(self, connection):
        self._connection = connection
        self._lock = threading.Lock()

    def send(self, row: dict, payload=b"") -> None:
        head = _header(row, payload)
        with self._lock:
            self._connection.send_bytes(_LENGTHS.pack(_MAGIC, len(head), len(payload)) + head)
            if payload:
                self._connection.send_bytes(payload)

    def receive(self) -> tuple[dict, bytes] | None:
        try:
            start = self._connection.recv_bytes(MAX_HEADER + _LENGTHS.size)
            _magic, head, payload = _LENGTHS.unpack_from(start)
            row = json.loads(start[_LENGTHS.size:_LENGTHS.size + head])
            return row, self._connection.recv_bytes(MAX_PAYLOAD) if payload else b""
        except (EOFError, BrokenPipeError, ConnectionResetError):
            return None


def pack_picture(picture) -> tuple[dict, bytes]:
    """Compress a frame just enough for the network: the recorded machine is often the slower one."""
    head = {"width": picture.width, "height": picture.height, "stride": picture.stride,
            "pixel_format": picture.pixel_format, "size": len(picture.pixels)}
    try:
        import zstandard
    except ImportError:
        import zlib
        return {**head, "encoding": "zlib"}, zlib.compress(picture.pixels, 1)
    return {**head, "encoding": "zstd"}, zstandard.ZstdCompressor(level=1).compress(picture.pixels)


class Picture:
    """Pixels received from another process."""

    __slots__ = ("width", "height", "stride", "pixel_format", "pixels")

    def __init__(self, head: dict, payload: bytes):
        self.width, self.height, self.stride = int(head["width"]), int(head["height"]), int(head["stride"])
        self.pixel_format = head["pixel_format"]
        size = int(head["size"])
        if not (0 < self.width <= 32768 and 0 < self.height <= 32768 and size == self.stride * self.height
                and size <= MAX_PAYLOAD and self.pixel_format in ("bgr8", "bgra8", "rgb8")):
            raise WireError("invalid picture")
        if head["encoding"] == "zstd":
            import zstandard
            self.pixels = zstandard.ZstdDecompressor().decompress(payload, max_output_size=size)
        elif head["encoding"] == "zlib":
            import zlib
            self.pixels = zlib.decompressobj().decompress(payload, size)
        else:
            raise WireError("unknown picture encoding")
        if len(self.pixels) != size:
            raise WireError("incomplete picture")
