"""Window metadata and pixels share one provider-owned geometry revision."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

from .window_target import WindowHint, WindowReference
from .contracts import FramePacket, PhysicalRect


MAX_WINDOW_FRAME_BYTES = 128 * 1024 * 1024
MAX_WINDOW_ROWS = 4096
MAX_WINDOW_TEXT_BYTES = 512


def validate_frame_boundary(after_ns):
    """Validate an optional exclusive boundary in the provider's native clock."""
    if type(after_ns) is not int or not 0 <= after_ns < 2**63:
        raise ValueError("Window frame boundary must be a nonnegative native-clock integer")
    return after_ns


@dataclass(frozen=True, slots=True)
class WindowInfo:
    reference: WindowReference
    process_id: int
    title: str
    class_name: str
    mapped: bool
    minimized: bool
    rect: PhysicalRect
    geometry_revision: int

    def __post_init__(self):
        if not isinstance(self.reference, WindowReference) or not isinstance(self.rect, PhysicalRect):
            raise ValueError("Window metadata requires typed reference and geometry")
        if type(self.process_id) is not int or not 0 <= self.process_id < 2**32:
            raise ValueError("Invalid window process identifier")
        for value in (self.title, self.class_name):
            if (not isinstance(value, str) or "\x00" in value
                    or len(value.encode("utf-8")) > MAX_WINDOW_TEXT_BYTES):
                raise ValueError("Invalid window label")
        if type(self.mapped) is not bool or type(self.minimized) is not bool:
            raise ValueError("Invalid window visibility")
        if type(self.geometry_revision) is not int or not 0 < self.geometry_revision < 2**63:
            raise ValueError("Invalid window geometry revision")
        if any(type(value) is not int for value in (
                self.rect.left, self.rect.top, self.rect.width, self.rect.height)):
            raise ValueError("Window geometry must use physical integer pixels")
        if (any(not -(2**31) <= value < 2**31 for value in (self.rect.left, self.rect.top))
                or self.rect.width * self.rect.height * 4 > MAX_WINDOW_FRAME_BYTES):
            raise ValueError("Window geometry exceeds capture bounds")

    @property
    def hint(self) -> WindowHint:
        return WindowHint(self.reference.provider, self.title, self.class_name)

    def to_dict(self) -> dict:
        return {
            "reference": self.reference.to_dict(), "process_id": self.process_id,
            "title": self.title, "class_name": self.class_name,
            "mapped": self.mapped, "minimized": self.minimized,
            "rect": {"left": self.rect.left, "top": self.rect.top,
                     "width": self.rect.width, "height": self.rect.height},
            "geometry_revision": self.geometry_revision,
        }

    @classmethod
    def from_dict(cls, value: Mapping) -> WindowInfo:
        fields = {"reference", "process_id", "title", "class_name", "mapped", "minimized", "rect", "geometry_revision"}
        if not isinstance(value, Mapping) or set(value) != fields:
            raise ValueError("Invalid window metadata fields")
        rect = value["rect"]
        if not isinstance(rect, Mapping) or set(rect) != {"left", "top", "width", "height"}:
            raise ValueError("Invalid window geometry fields")
        if any(type(part) is not int for part in rect.values()):
            raise ValueError("Window geometry must use physical integer pixels")
        return cls(**{**value, "reference": WindowReference.from_dict(value["reference"]),
                      "rect": PhysicalRect(**rect)})


@dataclass(frozen=True, slots=True)
class WindowFrame:
    window: WindowInfo
    packet: FramePacket

    def __post_init__(self):
        if not isinstance(self.window, WindowInfo) or not isinstance(self.packet, FramePacket):
            raise ValueError("Window frames require typed metadata and pixels")
        frame, window = self.packet, self.window
        if not window.mapped or window.minimized:
            raise ValueError("An unmapped window cannot publish a current frame")
        if frame.source_kind != "window" or frame.source_id != window.reference.source_id:
            raise ValueError("Window frame belongs to a different claim")
        if (frame.width, frame.height) != (window.rect.width, window.rect.height):
            raise ValueError("Window frame and physical geometry do not match")
        if (type(frame.sequence) is not int or not 0 < frame.sequence < 2**63
                or type(frame.captured_at_ns) is not int or not 0 < frame.captured_at_ns < 2**63
                or type(frame.width) is not int or type(frame.height) is not int
                or type(frame.stride) is not int or frame.pixel_format not in ("bgra8", "bgr8")
                or not isinstance(frame.pixels, bytes)
                or len(frame.pixels) != frame.stride * frame.height
                or len(frame.pixels) > MAX_WINDOW_FRAME_BYTES):
            raise ValueError("Invalid window frame payload")

    @classmethod
    def from_payload(cls, metadata: Mapping, pixels: bytes) -> WindowFrame:
        # The worker always sends BGRA. Only the parent may project its validated pixels.
        window = validate_frame_metadata(metadata, len(pixels))
        return cls(window, FramePacket(
            **{name: metadata[name] for name in _FRAME_FIELDS - {"window"}}, pixels=pixels,
            source_kind="window", source_id=window.reference.source_id,
        ))


_FRAME_FIELDS = frozenset({"window", "sequence", "captured_at_ns", "width", "height", "stride", "pixel_format"})


def _frame_window(metadata: Mapping) -> WindowInfo:
    if not isinstance(metadata, Mapping) or set(metadata) != _FRAME_FIELDS:
        raise ValueError("Invalid window frame fields")
    if any(type(metadata[name]) is not int for name in ("sequence", "captured_at_ns", "width", "height", "stride")):
        raise ValueError("Invalid window frame dimensions or timestamp")
    return WindowInfo.from_dict(metadata["window"])


def validate_frame_metadata(metadata: Mapping, byte_count: int) -> WindowInfo:
    """Apply the ``WindowFrame`` rules to pixels held in a transport-owned buffer.

    The worker describes a frame it wrote into shared memory without first
    building an owned ``bytes`` copy of it. The parent validates this same layout
    before copying or projecting the shared rows into owned storage.
    """
    window = _frame_window(metadata)
    width, height, stride = metadata["width"], metadata["height"], metadata["stride"]
    if not window.mapped or window.minimized:
        raise ValueError("An unmapped window cannot publish a current frame")
    if (width, height) != (window.rect.width, window.rect.height) or width <= 0 or height <= 0:
        raise ValueError("Window frame and physical geometry do not match")
    if (not 0 < metadata["sequence"] < 2**63 or not 0 < metadata["captured_at_ns"] < 2**63
            or stride < width * 4 or metadata["pixel_format"] != "bgra8"
            or type(byte_count) is not int or byte_count != stride * height
            or byte_count > MAX_WINDOW_FRAME_BYTES):
        raise ValueError("Invalid window frame payload")
    return window
