"""Bounded, typed live-source messages. No Qt or device imports."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import struct

MAX_FRAME_BYTES = 32 * 1024 * 1024
MAX_HEADER_BYTES = 4096
MAX_COMMAND_BYTES = 8192


@dataclass(frozen=True)
class LiveSourceRequest:
    generation: int
    source_type: str
    target: int | str
    backend: str

    @classmethod
    def from_settings(cls, generation, settings):
        kind = settings.source_type
        if kind not in {"camera", "stream"}:
            raise ValueError("Live source must be camera or stream")
        target = int(settings.camera_index) if kind == "camera" else str(settings.stream_url).strip()
        if (kind == "stream" and not target) or (kind == "camera" and target < 0):
            raise ValueError("Live source target is empty or invalid")
        backend = str(settings.backend)
        if backend not in {"auto", "msmf", "dshow", "ffmpeg", "gstreamer"}:
            raise ValueError("Unsupported video backend: " + backend)
        result = cls(int(generation), kind, target, backend)
        if len(json.dumps(result.to_dict()).encode("utf-8")) > MAX_COMMAND_BYTES - 128:
            raise ValueError("Live source request exceeds byte limit")
        return result

    @property
    def identity(self):
        raw = json.dumps([self.source_type, self.target, self.backend], ensure_ascii=False).encode("utf-8")
        return "live:" + hashlib.sha256(raw).hexdigest()

    def to_dict(self):
        return {"generation": self.generation, "source_type": self.source_type,
                "target": self.target, "backend": self.backend, "source_identity": self.identity}


@dataclass(frozen=True)
class LiveFrame:
    generation: int
    source_identity: str
    sequence: int
    width: int
    height: int
    channels: int
    acquired_unix_ns: int
    acquired_monotonic_ns: int
    pixels: bytes

    @classmethod
    def from_message(cls, header, pixels):
        width, height, channels = (int(header[key]) for key in ("width", "height", "channels"))
        if width <= 0 or height <= 0 or channels not in {1, 3, 4}:
            raise ValueError("Invalid live frame dimensions")
        if width * height * channels != len(pixels) or len(pixels) > MAX_FRAME_BYTES:
            raise ValueError("Invalid live frame byte count")
        return cls(int(header["generation"]), str(header["source_identity"]),
                   int(header["sequence"]), width, height, channels,
                   int(header["acquired_unix_ns"]), int(header["acquired_monotonic_ns"]), bytes(pixels))

    def provenance(self):
        return {"generation": self.generation, "source_identity": self.source_identity,
                "sequence": self.sequence, "acquired_unix_ns": self.acquired_unix_ns,
                "acquired_monotonic_ns": self.acquired_monotonic_ns,
                "timestamp_quality": "host_read_completion_not_device_pts"}


def encode_message(header, pixels=b"", *, max_frame_bytes=MAX_FRAME_BYTES, max_header_bytes=MAX_HEADER_BYTES):
    if len(pixels) > max_frame_bytes:
        raise ValueError("Live frame exceeds byte limit")
    data = json.dumps({**header, "pixel_bytes": len(pixels)}, separators=(",", ":")).encode("utf-8")
    if len(data) > max_header_bytes:
        raise ValueError("Live header exceeds byte limit")
    return struct.pack("!I", len(data)) + data + pixels


def decode_message(buffer, *, max_frame_bytes=MAX_FRAME_BYTES, max_header_bytes=MAX_HEADER_BYTES):
    if len(buffer) < 4:
        return None
    size, = struct.unpack("!I", buffer[:4])
    if not 0 < size <= max_header_bytes:
        raise ValueError("Invalid live header size")
    if len(buffer) < 4 + size:
        return None
    header = json.loads(buffer[4:4+size])
    if not isinstance(header, dict):
        raise ValueError("Invalid live header object")
    count = header.get("pixel_bytes")
    if type(count) is not int or not 0 <= count <= max_frame_bytes:
        raise ValueError("Invalid live payload size")
    end = 4 + size + count
    if len(buffer) < end:
        return None
    pixels = bytes(buffer[4+size:end])
    del buffer[:end]
    return header, pixels
