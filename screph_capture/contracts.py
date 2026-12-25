"""Shared contracts for native screen-capture backends."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from .window_target import WindowReference

PixelFormat = Literal["bgra8", "bgr8"]
CaptureTargetKind = Literal["region", "monitor", "window"]


class CaptureBackendError(RuntimeError):
    """Base error raised by a capture backend."""


class CaptureBackendUnavailableError(CaptureBackendError):
    """Raised when a requested backend cannot be loaded."""


class CaptureTargetUnavailableError(CaptureBackendError):
    """Raised when a requested monitor, region, or window cannot be captured."""


class CaptureFramePendingError(CaptureBackendError):
    """The same source is recovering; no current frame is available yet."""


class CaptureFrameTimeoutError(CaptureTargetUnavailableError):
    """A running source failed to supply a frame within its recovery budget."""


class CaptureCancelledError(CaptureBackendError):
    """The owner cancelled capture preparation."""


@dataclass(frozen=True, slots=True)
class PhysicalRect:
    """Rectangle in physical virtual-desktop pixels."""

    left: int
    top: int
    width: int
    height: int

    def __post_init__(self) -> None:
        if self.width <= 0 or self.height <= 0:
            raise ValueError(
                f"Capture rectangle must have a positive size: "
                f"{self.width}x{self.height}"
            )


@dataclass(frozen=True, slots=True)
class CaptureTarget:
    """A concrete source requested from a backend."""

    kind: CaptureTargetKind
    rect: PhysicalRect | None = None
    window_reference: WindowReference | None = None
    source_id: str = ""


@dataclass(frozen=True, slots=True)
class CaptureCapabilities:
    """Capabilities advertised by a capture backend."""

    backend_name: str
    supports_regions: bool = False
    supports_monitors: bool = False
    supports_windows: bool = False
    supports_occluded_windows: bool = False
    supports_cursor_toggle: bool = False


@dataclass(frozen=True, slots=True)
class FramePacket:
    """Owned BGRA frame, or an explicitly requested dense BGR window projection."""

    sequence: int
    captured_at_ns: int
    width: int
    height: int
    stride: int
    pixels: bytes
    source_kind: CaptureTargetKind
    source_id: str
    pixel_format: PixelFormat = "bgra8"

    def __post_init__(self) -> None:
        if self.width <= 0 or self.height <= 0:
            raise ValueError(f"Invalid frame size: {self.width}x{self.height}")
        if self.pixel_format == "bgr8":
            if self.source_kind != "window" or self.stride != self.width * 3:
                raise ValueError("A BGR window frame must be packed")
        elif self.pixel_format != "bgra8" or self.stride < self.width * 4:
            raise ValueError(f"Invalid frame format or stride {self.stride} for width {self.width}")
        required_size = self.stride * self.height
        if len(self.pixels) < required_size:
            raise ValueError(
                f"Frame buffer is too small: {len(self.pixels)} < {required_size}"
            )
