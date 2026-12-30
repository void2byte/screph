"""Body of a recognition request or reply: a JSON head followed by raw arrays.

``pack`` writes a 4-byte big-endian length, the JSON head and the payload.
HTTP signs the entire body. The Runtime adapter negotiates the frame mode
when opening a mutually authenticated Zenoh session. Each uint8 array has a
descriptor ``{"shape", "encoding", "length"}`` in the head and its bytes in
the payload, in order.

Encodings: ``raw`` and ``zstd`` (when the ``zstandard`` module is installed on
both computers). Measured on 1920x1032 screen frames: zstd level 1 keeps 27 %
of the bytes for 29 ms of encoding and 15 ms of decoding; zlib level 1 needs
101 ms and is therefore not offered.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from functools import singledispatch
import hashlib
from io import BytesIO
import json
import math
import struct
import threading
import weakref

import numpy as np

from .contracts import MAX_PIXELS, RecognitionError

FRAMED = "application/x-screph-framed"
MAX_HEAD = 8_000_000
MAX_ARRAYS = 16
_LENGTH = struct.Struct(">I")
_ZSTD_LEVEL = 1


def encodings() -> tuple[str, ...]:
    """Encodings this computer can read and write."""
    try:
        import zstandard  # noqa: F401
    except ImportError:
        return ("raw",)
    return ("raw", "zstd")


def pack(head: dict, payload=b"") -> bytes:
    raw = json.dumps(head, ensure_ascii=True, allow_nan=False, separators=(",", ":")).encode()
    if len(raw) > MAX_HEAD:
        raise RecognitionError("Request head exceeds its bound")
    return b"".join((_LENGTH.pack(len(raw)), raw, payload))


@singledispatch
def native_payload_valid(owner) -> bool | None:
    """True for a live transport buffer, False for an expired one, None for ordinary storage."""
    return None


def frame_valid(pixels: np.ndarray) -> bool:
    """A read-only view may outlive the transport's lease on its backing allocation."""
    owner = pixels
    while isinstance(owner, np.ndarray):
        owner = owner.base
    return not isinstance(owner, memoryview) or native_payload_valid(owner.obj) is not False


def require_frame_valid(pixels):
    if not frame_valid(pixels):
        raise RecognitionError("frame_expired", payload={"error": "frame_expired"})


def immutable_view(data) -> bool:
    # toreadonly() alone does not freeze a bytearray or a writable NumPy allocation.
    return (isinstance(data, memoryview) and data.readonly and data.c_contiguous
            and data.ndim == 1 and data.format == "B"
            and (isinstance(data.obj, bytes) or native_payload_valid(data.obj) is True))


_DIGESTS: dict[int, tuple] = {}
_DIGEST_LOCK = threading.Lock()


def frozen_array(pixels: np.ndarray) -> bool:
    """Accept frozen NumPy owners and views pinned to immutable transport storage."""
    owner = pixels
    while isinstance(owner, np.ndarray):
        if owner.flags.writeable:
            return False
        if owner.base is None:
            return True
        owner = owner.base
    return isinstance(owner, bytes) or immutable_view(owner)


def freeze_frame(pixels: np.ndarray) -> np.ndarray:
    """Declare a captured frame immutable so it can be passed on by reference.

    A program that will not modify a frame freezes it once. Every later
    ``evaluate`` on that same array can reuse a service ID in fast mode or
    a memoized SHA-256 in verified mode. The array
    itself is returned for dense owned or pinned immutable storage. Otherwise a
    read-only C-contiguous copy is returned and the argument is left untouched.
    """
    if not isinstance(pixels, np.ndarray):
        raise ValueError("frame_type_unsupported")
    if pixels.flags.c_contiguous and frozen_array(pixels):
        return pixels
    if pixels.flags.c_contiguous and pixels.flags.owndata and pixels.base is None:
        pixels.flags.writeable = False
        return pixels
    frozen = np.array(pixels, order="C", copy=True)
    frozen.flags.writeable = False
    return frozen


def frame_digest(pixels, *, raw: Parts | None = None) -> str:
    """SHA-256 of the array's C-order bytes; computed once per frozen (read-only) frame object."""
    if not isinstance(pixels, np.ndarray):
        raise ValueError("A frame is a numpy array")
    if not (pixels.flags.c_contiguous and frozen_array(pixels)):
        return hashlib.sha256(memoryview(np.ascontiguousarray(pixels)).cast("B")).hexdigest()
    key = id(pixels)
    with _DIGEST_LOCK:
        cached = _DIGESTS.get(key)
        if cached is not None and cached[0]() is pixels:
            return cached[1]
    # Only the complete immutable raw payload can reuse this process's authentication digest.
    digest = (raw.payload_digest() if raw is not None and raw.contains_exactly(pixels)
              else hashlib.sha256(memoryview(pixels).cast("B")).hexdigest())

    def forget(reference, key=key):
        with _DIGEST_LOCK:
            if _DIGESTS.get(key, (None,))[0] is reference:
                del _DIGESTS[key]

    with _DIGEST_LOCK:
        _DIGESTS[key] = (weakref.ref(pixels, forget), digest)
    return digest


@dataclass(frozen=True, slots=True)
class Parts:
    """One message whose immutable payload can outlive its transport and its small header."""

    attachment: bytes
    payload: bytes | memoryview
    _local_sha256: str | None = field(default=None, init=False, repr=False, compare=False)

    def contains_exactly(self, frame: np.ndarray) -> bool:
        return (frame.dtype == np.uint8 and frame.flags.c_contiguous and frame.nbytes == len(self.payload)
                and frozen_array(frame) and (type(self.payload) is bytes or immutable_view(self.payload))
                and frame.ctypes.data == np.frombuffer(self.payload, np.uint8).ctypes.data)

    def reuse_frame_digest(self, frame: np.ndarray):
        """Share a locally computed digest only for the exact same immutable allocation."""
        if self.contains_exactly(frame):
            object.__setattr__(self, "_local_sha256", frame_digest(frame))

    def payload_digest(self) -> str:
        # This memo belongs to a single local envelope. It is never serialized.
        if type(self.payload) is not bytes and not immutable_view(self.payload):
            raise RecognitionError("Invalid detached array message")
        if self._local_sha256 is None:
            object.__setattr__(self, "_local_sha256", hashlib.sha256(self.payload).hexdigest())
        return self._local_sha256

    def __len__(self):
        return len(self.attachment) + len(self.payload)


def pack_parts(head: dict, payload: bytes | memoryview) -> bytes | Parts:
    """Keep immutable array storage separate from its small framed header."""
    attachment = pack(head)
    if not payload:
        return attachment
    if type(payload) is not bytes and not immutable_view(payload):
        raise RecognitionError("Invalid detached array message")
    return Parts(attachment, payload)


def unpack(body) -> tuple[dict, memoryview | bytes]:
    if isinstance(body, Parts):
        header, extra = unpack(body.attachment)
        if extra or not (type(body.payload) is bytes or immutable_view(body.payload)):
            raise RecognitionError("Invalid detached array message")
        return header, body.payload
    view = memoryview(body)
    if len(view) < _LENGTH.size:
        raise RecognitionError("Framed body is shorter than its length field")
    (length,) = _LENGTH.unpack_from(view)
    if length > MAX_HEAD or _LENGTH.size + length > len(view):
        raise RecognitionError("Framed head length exceeds the body")
    try:
        head = json.loads(bytes(view[_LENGTH.size:_LENGTH.size + length]))
    except ValueError:
        raise RecognitionError("Framed head is not JSON") from None
    if type(head) is not dict:
        raise RecognitionError("Framed head is not an object")
    return head, view[_LENGTH.size + length:]


def _raw_payload(arrays, total: int) -> bytes | memoryview:
    """Pack only requested pixels. A complete immutable allocation can pass through unchanged."""
    if len(arrays) == 1 and arrays[0].flags.c_contiguous:
        data = arrays[0]
        owner = data
        while isinstance(owner, np.ndarray):
            owner = owner.base
        if type(owner) is bytes and len(owner) == total:
            return owner
        if immutable_view(owner) and len(owner) == len(owner.obj) == total:
            return owner
        return data.tobytes()

    if all(array.flags.c_contiguous for array in arrays):
        return b"".join(memoryview(array).cast("B") for array in arrays)

    # Copy each strided crop straight into its own range. Do not materialize
    # contiguous crops, then bytes per crop, then a second joined payload.
    storage = BytesIO(bytes(total))
    target = np.frombuffer(storage.getbuffer(), np.uint8)
    offset = 0
    for array in arrays:
        end = offset + array.size
        target[offset:end].reshape(array.shape)[:] = array
        offset = end
    del target
    return storage.getvalue()


def encode_arrays(arrays, *, encoding="raw") -> tuple[list[dict], bytes | memoryview]:
    """Descriptors and the joined payload of uint8 arrays with 1 to 3 dimensions."""
    if encoding not in encodings():
        raise RecognitionError(f"Encoding {encoding!r} is not available on this computer")
    if len(arrays) > MAX_ARRAYS:
        raise RecognitionError(f"At most {MAX_ARRAYS} arrays per request")
    total = 0
    for array in arrays:
        if (not isinstance(array, np.ndarray) or array.dtype != np.uint8 or not 1 <= array.ndim <= 3
                or array.size == 0):
            raise ValueError("Recognition arrays are nonempty uint8 arrays of 1 to 3 dimensions")
        require_frame_valid(array)
        total += array.size
        if total > MAX_PIXELS:
            raise ValueError("Recognition arrays exceed the request bound")

    descriptors = [{"shape": list(a.shape), "encoding": encoding, "length": a.size} for a in arrays]
    if encoding == "raw":
        return descriptors, _raw_payload(arrays, total)

    import zstandard
    compressor = zstandard.ZstdCompressor(level=_ZSTD_LEVEL)
    parts = []
    for array, descriptor in zip(arrays, descriptors):
        data = np.ascontiguousarray(array)
        blob = compressor.compress(memoryview(data).cast("B"))
        descriptor["length"] = len(blob)
        parts.append(blob)
    return descriptors, parts[0] if len(parts) == 1 else b"".join(parts)


def decode_buffers(descriptors, payload) -> list[tuple[list[int], bytes | memoryview]]:
    """Validate each array before exposing its owned bytes. The entire payload must be consumed."""
    if type(descriptors) is not list or len(descriptors) > MAX_ARRAYS:
        raise RecognitionError("Array descriptors are invalid")
    view = memoryview(payload)
    arrays, offset, total = [], 0, 0
    decompressor = None
    for descriptor in descriptors:
        if type(descriptor) is not dict:
            raise RecognitionError("Array descriptor is not an object")
        shape, encoding, length = descriptor.get("shape"), descriptor.get("encoding"), descriptor.get("length")
        if (type(shape) is not list or not 1 <= len(shape) <= 3
                or any(type(n) is not int or n <= 0 for n in shape)
                or type(length) is not int or length <= 0 or offset + length > len(view)):
            raise RecognitionError("Array descriptor does not match the payload")
        size = math.prod(shape)
        total += size
        if total > MAX_PIXELS:
            raise RecognitionError("Recognition arrays exceed the request bound")
        blob = view[offset:offset + length]
        offset += length
        if encoding == "raw":
            if length != size:
                raise RecognitionError("Pixel length does not match its shape")
            if type(payload) is bytes or immutable_view(payload):
                data = payload if len(payload) == size else blob
            else:
                data = bytes(blob)
        elif encoding == "zstd" and "zstd" in encodings():
            if decompressor is None:
                import zstandard
                decompressor = zstandard.ZstdDecompressor()
            try:
                # The encoder writes one frame of known size. Check its declared size before
                # allocation, since max_output_size only bounds a frame with no declared size.
                if zstandard.frame_content_size(blob) != size:
                    raise ValueError("Unexpected frame size")
                data = decompressor.decompress(blob, max_output_size=size, allow_extra_data=False)
            except Exception:  # noqa: BLE001 - any decoder error is one refusal
                raise RecognitionError("Compressed pixels cannot be decoded") from None
            if len(data) != size:
                raise RecognitionError("Pixel length does not match its shape")
        else:
            raise RecognitionError(f"Encoding {encoding!r} is not available on this computer")
        arrays.append((shape, data))
    if offset != len(view):
        raise RecognitionError("Payload is longer than its descriptors")
    return arrays


def decode_arrays(descriptors, payload) -> list[np.ndarray]:
    """Views share the individually verified, immutable raw or decompressed buffers."""
    return [np.frombuffer(data, dtype=np.uint8).reshape(shape) for shape, data in decode_buffers(descriptors, payload)]
