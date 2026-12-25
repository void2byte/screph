"""Nonblocking application helpers for provider-owned window results."""
from __future__ import annotations

from .contracts import (
    CaptureBackendUnavailableError, CaptureCancelledError, CaptureFramePendingError,
    CaptureFrameTimeoutError, CaptureTargetUnavailableError,
)
from .window_contracts import WindowFrame


def request_window_open(session, *, retry=False):
    state = session.snapshot()["state"]
    if state == "new":
        return session.open()
    if state == "failed" and retry:
        return session.reopen()
    return None


def window_result_error(result):
    kind = result.error_kind
    error_type = {
        "pending": CaptureFramePendingError,
        "deadline": CaptureFrameTimeoutError,
        "cancelled": CaptureCancelledError,
        "backend": CaptureBackendUnavailableError,
        "terminal": CaptureBackendUnavailableError,
    }.get(kind, CaptureTargetUnavailableError)
    return error_type(result.error_code)


def window_result_current(session, result, *, selection=False) -> bool:
    snapshot = session.snapshot()
    return (
        snapshot["epoch"] == result.epoch
        and snapshot["state"] == "active"
        and (not selection or snapshot["selection_revision"] == result.selection_revision)
    )


def window_frame_context(frame: WindowFrame, *, scope_mode: str, provenance: str) -> dict:
    """Publish geometry and provenance belonging to these exact owned pixels."""
    window, packet = frame.window, frame.packet
    rect = window.rect
    return {
        "capture_provenance": provenance,
        "capture_scope_mode": scope_mode,
        "capture_origin": {"x": rect.left, "y": rect.top},
        "device_pixel_ratio": 1.0,
        "raw_size_px": {"w": packet.width, "h": packet.height},
        "capture_target": {
            "kind": "window", "coordinate_space": "screen_physical_px",
            "rect": {"x": rect.left, "y": rect.top, "w": rect.width, "h": rect.height},
            "window_hint": window.hint.to_dict(),
            "provider": window.reference.provider,
            "source_id": packet.source_id,
            "geometry_revision": window.geometry_revision,
            "sequence": packet.sequence,
            "captured_at_ns": packet.captured_at_ns,
        },
        "captured_at_ns": packet.captured_at_ns,
    }
