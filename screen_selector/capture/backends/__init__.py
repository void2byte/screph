"""Native screen-capture backends."""

from screph_capture.contracts import (
    CaptureBackendError,
    CaptureBackendUnavailableError,
    CaptureCapabilities,
    CaptureTarget,
    CaptureTargetUnavailableError,
    FramePacket,
    PhysicalRect,
)

__all__ = [
    "CaptureBackendError",
    "CaptureBackendUnavailableError",
    "CaptureCapabilities",
    "CaptureTarget",
    "CaptureTargetUnavailableError",
    "FramePacket",
    "PhysicalRect",
]
