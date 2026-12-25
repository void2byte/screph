"""Workbench pixel lease bound to an original Capture window selection."""
from __future__ import annotations

from collections.abc import Mapping
import hashlib
import json
import math
import threading
import time

from runtime.sources import (
    BackpressurePolicy, CoordinateSpace, SourceFrame,
    SourceGap, SourceKind, SourceResolutionError,
    SourceSpec, SourceUnavailableError, SourceTimingMode,
)

from screph_capture.window_contracts import WindowFrame, WindowInfo
from .source_provider import _BaseSourceSession


_CAPTURE_TIMEOUT = 2.5
_CLEANUP_TIMEOUT = 2.5
_POLL_INTERVAL = .01
_RECT_KEYS = ("left", "top", "width", "height")


def _selected_window(session, error_type):
    state = session.snapshot() if session is not None else {}
    info = state.get("selected_info")
    if (state.get("state") != "active" or not isinstance(info, WindowInfo)
            or state.get("selected_reference") != info.reference):
        from PySide6.QtCore import QCoreApplication
        raise error_type(QCoreApplication.translate("CaptureSource",
            "Select a window in Capture before taking the current source snapshot."
        ))
    return state, info


def _document(state, info, *, target_fps, cursor_capture):
    if type(target_fps) is not int or not 1 <= target_fps <= 60:
        raise ValueError("Window target FPS must be between 1 and 60")
    if type(cursor_capture) is not bool:
        raise ValueError("Window cursor capture must be boolean")
    return {
        "kind": "window", "source_ref": info.reference.source_id,
        "epoch": state["epoch"], "selection_revision": state["selection_revision"],
        "geometry_revision": info.geometry_revision,
        "physical_rect": {key: getattr(info.rect, key) for key in _RECT_KEYS},
        "target_fps": target_fps, "cursor_capture": cursor_capture,
    }


def _identity(document):
    digest = hashlib.sha256(json.dumps(
        document, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")).hexdigest()
    return f"capture-window:{digest[:24]}", f"capture-config-sha256:{digest}"


def window_source_snapshot(
    session, *, target_fps: int, cursor_capture: bool,
) -> SourceSpec:
    """Freeze cached acknowledged metadata; never resolve or capture on the GUI."""
    state, info = _selected_window(session, SourceResolutionError)
    try:
        document = _document(state, info, target_fps=target_fps, cursor_capture=cursor_capture)
    except ValueError as exc:
        from PySide6.QtCore import QCoreApplication
        raise SourceResolutionError(QCoreApplication.translate("CaptureSource",
            "Configure a window capture rate from 1 to 60 FPS and a cursor policy in Capture."
        )) from exc
    source_id, revision = _identity(document)
    return SourceSpec(
        source_id=source_id, kind=SourceKind.WINDOW,
        source_ref=info.reference.source_id, source_revision=revision,
        coordinate_space=CoordinateSpace(
            coordinate_space_id=f"{source_id}.local_physical_px", revision=revision,
            width=info.rect.width, height=info.rect.height,
        ),
        color_space="BGRA", timing=SourceTimingMode.NATIVE,
        backpressure=BackpressurePolicy.REJECT, details=document,
    )


class _WindowSourceSession(_BaseSourceSession):
    """One consumer lease; selection and native cleanup stay with Capture.

    A caller's short read timeout only limits polling. It does not replace the
    single outstanding native ticket or change its independent deadline.
    The final usage release retains its exact suspension ticket until native
    acknowledgement or the original owner's final cleanup proof.
    """

    def __init__(self, spec, session_id, *, window_session, window_usage):
        super().__init__(spec, session_id)
        self._window_session = window_session
        self._window_usage = window_usage
        self._usage_token = None
        self._capture_ticket = None
        self._suspension_ticket = None
        self._lease_released = False
        self._publication_sequence = 0
        self._next_capture_at = 0.0
        self._validate_spec()
        state, info = _selected_window(window_session, SourceUnavailableError)
        self._reference = info.reference  # Original owner-issued object, never deserialized.
        self._epoch = spec.details["epoch"]
        self._selection_revision = spec.details["selection_revision"]
        self._validate_current(state, info)

    def _validate_spec(self):
        from PySide6.QtCore import QCoreApplication
        details = self._spec.details
        rect = details.get("physical_rect")
        if (self._spec.kind is not SourceKind.WINDOW
                or self._window_usage is None
                or self._window_usage.session is not self._window_session
                or any(type(details.get(key)) is not int or details[key] <= 0
                       for key in ("epoch", "selection_revision", "geometry_revision"))
                or not isinstance(rect, Mapping) or set(rect) != set(_RECT_KEYS)
                or any(type(rect[key]) is not int for key in _RECT_KEYS)
                or type(details.get("target_fps")) is not int
                or not 1 <= details["target_fps"] <= 60
                or type(details.get("cursor_capture")) is not bool):
            raise SourceUnavailableError(QCoreApplication.translate("CaptureSource",
                "The window source has no exact Capture selection. Take a new source snapshot."
            ))
        if self._spec.timing is SourceTimingMode.FIXED_FPS:
            if not 0 < self._spec.fixed_fps <= 60:
                raise SourceUnavailableError(QCoreApplication.translate(
                    "CaptureSource", "Window capture rate must be at most 60 FPS."
                ))
        self._interval = 1.0 / (
            self._spec.fixed_fps if self._spec.timing is SourceTimingMode.FIXED_FPS
            else details["target_fps"]
        )

    def _validate_current(self, state=None, info=None):
        from PySide6.QtCore import QCoreApplication
        if state is None:
            state, info = _selected_window(self._window_session, SourceUnavailableError)
        if (state["epoch"] != self._epoch
                or state["selection_revision"] != self._selection_revision
                or info.reference != self._reference
                or self._spec.source_ref != self._reference.source_id):
            raise SourceUnavailableError(QCoreApplication.translate("CaptureSource",
                "The selected Capture window changed. Take the current source snapshot again."
            ))
        details = self._spec.details
        if (info.geometry_revision != details["geometry_revision"]
                or any(getattr(info.rect, key) != details["physical_rect"][key] for key in _RECT_KEYS)):
            raise SourceUnavailableError(QCoreApplication.translate("CaptureSource",
                "The Capture window geometry changed. Take the current source snapshot again."
            ))
        document = _document(state, info, target_fps=details["target_fps"],
                             cursor_capture=details["cursor_capture"])
        source_id, revision = _identity(document)
        space = self._spec.coordinate_space
        if (any(details.get(key) != value for key, value in document.items())
                or self._spec.source_id != source_id or self._spec.source_revision != revision
                or space.coordinate_space_id != f"{source_id}.local_physical_px"
                or space.revision != revision or space.origin != "top_left"
                or space.unit != "physical_pixel"
                or (space.width, space.height) != (info.rect.width, info.rect.height)):
            raise SourceUnavailableError(QCoreApplication.translate("CaptureSource",
                "The window source differs from its Capture snapshot. Take a new source snapshot."
            ))

    @staticmethod
    def _deadline(timeout):
        if timeout is None:
            timeout = _CAPTURE_TIMEOUT
        if (type(timeout) not in {int, float} or not math.isfinite(timeout)
                or not 0 <= timeout <= 30):
            raise ValueError("Window source read timeout must be finite and between 0 and 30 seconds")
        return time.monotonic() + float(timeout)

    def _gap(self, reason):
        from PySide6.QtCore import QCoreApplication
        sequence = self._publication_sequence
        self._publication_sequence += 1
        return SourceGap(
            session_id=self._session_id, source_id=self._spec.source_id,
            sequence=sequence, reason=reason,
            detail=QCoreApplication.translate(
                "CaptureSource", "The selected Capture window has no new frame yet."
            ),
        )

    def _poll_capture(self, deadline):
        while not self._close_requested.is_set():
            result = self._capture_ticket.poll()
            if result is not None:
                return result
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            self._close_requested.wait(min(_POLL_INTERVAL, remaining))
        return None

    def _read_next(self, timeout):
        from PySide6.QtCore import QCoreApplication
        deadline = self._deadline(timeout)
        self._validate_current()
        if self._usage_token is None:
            self._usage_token = self._window_usage.acquire()
        if self._capture_ticket is None:
            while not self._close_requested.is_set():
                remaining = self._next_capture_at - time.monotonic()
                if remaining <= 0:
                    break
                poll_remaining = deadline - time.monotonic()
                if poll_remaining <= 0:
                    return self._gap("window_frame_pending")
                self._close_requested.wait(min(remaining, poll_remaining))
            if self._close_requested.is_set():
                return None
            self._capture_ticket = self._window_session.capture(
                cursor_capture=self._spec.details["cursor_capture"], timeout=_CAPTURE_TIMEOUT,
                expected_epoch=self._epoch,
                expected_selection_revision=self._selection_revision,
                expected_reference=self._reference,
            )
        result = self._poll_capture(deadline)
        if self._close_requested.is_set():
            return None
        if result is None:
            return self._gap("window_frame_pending")
        self._capture_ticket = None
        self._next_capture_at = time.monotonic() + self._interval
        self._validate_current()
        if not result.ok:
            if result.error_kind == "pending" or result.error_code == "window_capture_busy":
                return self._gap(result.error_code)
            raise SourceUnavailableError(QCoreApplication.translate("CaptureSource",
                "The selected Capture window could not provide a frame ({error}). Take a new source snapshot."
            ).format(error=result.error_code))
        frame = result.value
        if (not isinstance(frame, WindowFrame) or frame.window.reference != self._reference
                or result.epoch != self._epoch
                or result.selection_revision != self._selection_revision):
            raise SourceUnavailableError(QCoreApplication.translate(
                "CaptureSource", "Capture returned a frame for a different window selection."
            ))
        # Check these exact pixels as well as the latest cached acknowledgement.
        self._validate_current({
            "epoch": result.epoch, "selection_revision": result.selection_revision,
        }, frame.window)
        packet = frame.packet
        sequence = self._publication_sequence
        self._publication_sequence += 1
        return SourceFrame(
            frame_ref=self._frame_ref(sequence, captured_at_ns=packet.captured_at_ns,
                                      media_timestamp_ns=None),
            width=packet.width, height=packet.height, stride=packet.stride,
            pixel_format=packet.pixel_format, pixels=packet.pixels,
            metadata={
                "source_kind": "window", "window": frame.window.to_dict(),
                "native_sequence": packet.sequence,
                "epoch": self._epoch, "selection_revision": self._selection_revision,
            },
        )

    def _close_resources(self):
        from PySide6.QtCore import QCoreApplication
        if not self._lease_released:
            if self._usage_token is not None:
                self._suspension_ticket = self._window_usage.release(self._usage_token)
                self._usage_token = None
            self._lease_released = True
        ticket = self._suspension_ticket
        if ticket is None:
            self._capture_ticket = None
            return
        deadline = time.monotonic() + _CLEANUP_TIMEOUT
        while True:
            result = ticket.poll()
            if result is not None and result.ok:
                self._suspension_ticket = self._capture_ticket = None
                return
            state = self._window_session.snapshot()
            if state["cleanup_complete"] is True and state["thread_alive"] is False:
                self._suspension_ticket = self._capture_ticket = None
                return
            if result is not None:
                raise SourceUnavailableError(QCoreApplication.translate("CaptureSource",
                    "Capture window acquisition release failed ({error}); its original owner still retains resources."
                ).format(error=result.error_code))
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise SourceUnavailableError(QCoreApplication.translate("CaptureSource",
                    "Capture window acquisition release is still pending. Retry cleanup after it finishes."
                ))
            # Only the original reading thread waits here. request_stop and
            # cleanup_complete remain cheap while the acknowledgement is pending.
            time.sleep(min(_POLL_INTERVAL, remaining))

    def close(self, reason):
        self.request_stop(reason)
        reader = self._reader_thread
        if reader is not None and reader is not threading.current_thread():
            # Do not wait for the reader's cleanup lock from a GUI/control caller.
            return
        super().close(reason)
