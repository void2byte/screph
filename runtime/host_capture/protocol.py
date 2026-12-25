"""Bounded request/reply records over an owner-selected binary channel."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from hashlib import sha256
import json
import re
import struct

from runtime.sources import CoordinateSpace, SourceKind, SourceReadError, SourceSpec
from screph_client.contracts import MAX_PIXELS, RecognitionError
from screph_client.framing import Parts, encodings, pack, unpack

VERSION = "screph.capture.pull.3"
MAX_HEADER = 8192
MAX_BODY = MAX_PIXELS + 512 * 1024
_LENGTH = struct.Struct(">I")


class CaptureError(SourceReadError):
    """Stable reason. Never forward diagnostics, titles or paths from another process."""


def require(condition, reason="invalid_message"):
    if not condition:
        raise CaptureError("capture." + reason)


def token(value):
    return isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9._:-]{1,160}", value) is not None


def number(value, lower=0, upper=2**63 - 1):
    return type(value) is int and lower <= value <= upper


@dataclass(frozen=True, slots=True)
class Binding:
    node: str
    slot: str
    session_id: str
    generation: str
    kind: str
    source_revision: str
    geometry: str
    left: int
    top: int
    width: int
    height: int
    clock: str
    timestamp_origin: str
    encoding: str

    def __post_init__(self):
        require(all(token(value) for value in (self.node, self.slot, self.session_id, self.source_revision,
                                               self.geometry, self.clock, self.timestamp_origin)), "invalid_binding")
        require(isinstance(self.generation, str) and re.fullmatch("[a-f0-9]{32}", self.generation),
                "invalid_generation")
        require(self.kind in (SourceKind.WINDOW.value, SourceKind.IMAGE_SERIES.value),
                "source_kind")
        require(self.encoding in encodings(), "encoding_unavailable")
        require(all(number(n, -(2**31), 2**31 - 1) for n in (self.left, self.top))
                and number(self.width, 1) and number(self.height, 1)
                and self.width * self.height * 3 <= MAX_PIXELS, "invalid_geometry")

    @property
    def digest(self):
        return sha256(json.dumps(asdict(self), sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    def spec(self):
        source_id = "capture." + self.digest
        return SourceSpec(
            source_id, self.kind, self.slot, self.source_revision,
            CoordinateSpace(source_id + ".pixels", self.geometry, self.width, self.height),
            color_space="BGR", queue_capacity=1,
            details={"observation_only": True, "capture": asdict(self)})

    def physical_point(self, x, y):
        """Map one window-local integer pixel to physical coordinates on its node."""
        require(number(x, 0, self.width - 1) and number(y, 0, self.height - 1), "outside_source")
        return self.left + x, self.top + y


def message(header, payload=b""):
    head = pack(header)
    require(len(head) <= MAX_HEADER + 4 and len(head) + len(payload) <= MAX_BODY, "message_size")
    return Parts(head, payload) if payload else head


def parse(body):
    head = body.attachment if isinstance(body, Parts) else body
    require(4 <= len(head) <= MAX_HEADER + 4 and len(body) <= MAX_BODY
            and _LENGTH.unpack_from(head)[0] == len(head) - 4, "message_size")
    try:
        row, data = unpack(body)
        require((row.get("result") == "frame") == isinstance(body, Parts), "frame_parts")
        return row, data
    except (RecognitionError, ValueError, RecursionError):
        raise CaptureError("capture.invalid_message") from None
