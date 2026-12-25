"""Opaque Windows window claims owned by an isolated, Qt-free native worker.

Enumeration creates retained GraphicsCaptureItems, not capture sessions. A
listed/resolveable candidate has not yet proven capturability: only a valid
native frame does that. Closed notifications and native destruction events
revoke claims independently of the one active frame pipeline. No property is
written into another application's window and no input is sent to it.

DWM visible bounds are sampled before and after acquisition in physical
desktop pixels. Size/visibility changes reject that frame. These samples do
not make DWM origin and GPU rendering atomic, nor are PID/class/size matches
proof of native window lifetime. Frame/session authority is the retained item.
Static content may reuse that pipeline's last owned pixels with the original
native timestamp; current geometry/lifetime is still sampled on each delivery.
"""

from __future__ import annotations

import re
import threading
import uuid
from dataclasses import dataclass
from functools import wraps

from .contracts import (CaptureBackendError, CaptureBackendUnavailableError,
                        CaptureFramePendingError, CaptureTargetUnavailableError)
from .win32_capture_abi import WIN32_ERROR_CODES, failure
from .win32_capture_native import MAX_FRAME_WAIT_MS, MAX_WINDOWS, NativeFrame, NativeWin32, NativeWindow
from .window_contracts import (MAX_WINDOW_FRAME_BYTES, MAX_WINDOW_TEXT_BYTES, WindowFrame, WindowInfo,
                               validate_frame_boundary, validate_frame_metadata)


def _bounded_errors(operation):
    @wraps(operation)
    def bounded(*args, **kwargs):
        try:
            return operation(*args, **kwargs)
        except CaptureBackendError as error:
            if getattr(error, "code", None) in WIN32_ERROR_CODES:
                raise
            raise failure(CaptureBackendError, "win32_native_failed") from None
        except Exception:
            raise failure(CaptureBackendError, "win32_native_failed") from None
    return bounded


def _label(value: str) -> str:
    return value.replace("\x00", "").encode("utf-8", errors="replace")[:MAX_WINDOW_TEXT_BYTES].decode("utf-8", errors="ignore")


@dataclass(slots=True)
class _Claim:
    hwnd: int
    token: str
    item: object
    snapshot: NativeWindow
    geometry_revision: int = 1


class Win32WindowConnection:
    """One worker thread owns every issued reference and all native resources."""

    @_bounded_errors
    def __init__(self, *, worker_process: bool = False, frame_store=None, _native=None):
        if worker_process is not True:
            raise failure(CaptureBackendUnavailableError, "win32_worker_required")
        self._thread = threading.get_ident()
        self._authority = uuid.uuid4().hex
        self._closed = False
        self._claims: dict[int, _Claim] = {}
        self._sequence = 0
        # With a frame store the returned pixels are that store's shared-memory
        # token (length only); otherwise they are owned bytes.
        self._frame_store = frame_store
        self._native = _native if _native is not None else NativeWin32(frame_store=frame_store)

    @property
    def authority(self) -> str:
        return self._authority

    def _check_open(self):
        if threading.get_ident() != self._thread:
            raise failure(CaptureBackendUnavailableError, "win32_worker_thread_required")
        if self._closed:
            raise failure(CaptureTargetUnavailableError, "win32_connection_closed")

    @staticmethod
    def _exclude(value: int | None) -> int | None:
        if value is not None and (type(value) is not int or not 0 <= value < 2**32):
            raise failure(CaptureTargetUnavailableError, "win32_reference_invalid")
        return value

    def _retire(self, claim: _Claim):
        if self._claims.get(claim.hwnd) is claim:
            del self._claims[claim.hwnd]
            try:
                self._native.release_item(claim.item)
            except Exception:
                raise failure(CaptureBackendError, "win32_native_cleanup_failed") from None

    def _drain(self):
        self._native.pump_events()
        for claim in tuple(self._claims.values()):
            if self._native.item_closed(claim.item):
                self._retire(claim)

    def _assert_claim(self, claim: _Claim):
        self._drain()
        if self._claims.get(claim.hwnd) is not claim:
            raise failure(CaptureTargetUnavailableError, "win32_reference_stale")

    def _snapshot(self, claim: _Claim) -> NativeWindow:
        self._assert_claim(claim)
        try:
            snapshot = self._native.window_info(claim.hwnd)
            self._native.assert_item(claim.item)
        except CaptureTargetUnavailableError:
            self._retire(claim)
            raise failure(CaptureTargetUnavailableError, "win32_reference_stale") from None
        self._assert_claim(claim)
        if snapshot.identity_hint != claim.snapshot.identity_hint:
            self._retire(claim)
            raise failure(CaptureTargetUnavailableError, "win32_reference_stale")
        if snapshot.geometry != claim.snapshot.geometry:
            claim.geometry_revision += 1
        claim.snapshot = snapshot
        # Typed validation rejects invalid native metadata before it is put on
        # the worker wire, including an over-budget geometry or hostile labels.
        WindowInfo.from_dict(self._public(claim))
        return snapshot

    def _adopt(self, hwnd: int, snapshot: NativeWindow | None = None) -> _Claim:
        self._drain()
        claim = self._claims.get(hwnd)
        if claim is not None:
            self._snapshot(claim)
            return claim
        if len(self._claims) >= MAX_WINDOWS:
            raise failure(CaptureBackendError, "win32_claim_limit_exceeded")
        snapshot = snapshot or self._native.window_info(hwnd)
        item = self._native.create_item(hwnd, snapshot)
        claim = _Claim(hwnd, uuid.uuid4().hex, item, snapshot)
        self._claims[hwnd] = claim
        try:
            self._snapshot(claim)
            return claim
        except BaseException:
            self._retire(claim)
            raise

    def _reference(self, claim: _Claim) -> dict:
        return {"provider": "win32", "authority": self.authority,
                "token": claim.token, "native_id": claim.hwnd}

    def _public(self, claim: _Claim, snapshot: NativeWindow | None = None) -> dict:
        snapshot = snapshot or claim.snapshot
        return {"reference": self._reference(claim), "process_id": snapshot.process_id,
                "title": _label(snapshot.title), "class_name": _label(snapshot.class_name),
                "mapped": snapshot.mapped, "minimized": snapshot.minimized,
                "rect": {"left": snapshot.left, "top": snapshot.top,
                         "width": snapshot.width, "height": snapshot.height},
                "geometry_revision": claim.geometry_revision}

    @_bounded_errors
    def enumerate_windows(self, exclude_process_id: int | None = None) -> list[dict]:
        self._check_open()
        excluded = self._exclude(exclude_process_id)
        self._drain()
        windows = self._native.client_windows()
        if len(windows) > MAX_WINDOWS:
            raise failure(CaptureBackendError, "win32_window_list_unavailable")
        result = []
        for hwnd in dict.fromkeys(windows):
            if type(hwnd) is not int or not 0 < hwnd < 2**64:
                raise failure(CaptureBackendError, "win32_window_list_unavailable")
            try:
                snapshot = self._native.window_info(hwnd)
                if excluded is not None and snapshot.process_id in (0, excluded):
                    continue
                claim = self._adopt(hwnd, snapshot)
                if excluded is None or claim.snapshot.process_id not in (0, excluded):
                    result.append(self._public(claim))
            except (CaptureTargetUnavailableError, CaptureFramePendingError):
                continue  # A candidate list normally races window destruction.
        return result

    @_bounded_errors
    def foreground_window(self, exclude_process_id: int | None = None) -> dict | None:
        self._check_open()
        excluded = self._exclude(exclude_process_id)
        self._drain()
        hwnd = self._native.active_window()
        if not hwnd:
            return None
        if type(hwnd) is not int or not 0 < hwnd < 2**64:
            raise failure(CaptureBackendError, "win32_window_list_unavailable")
        try:
            snapshot = self._native.window_info(hwnd)
            if excluded is not None and snapshot.process_id in (0, excluded):
                return None
            claim = self._adopt(hwnd, snapshot)
            return None if excluded is not None and claim.snapshot.process_id in (0, excluded) else self._public(claim)
        except (CaptureTargetUnavailableError, CaptureFramePendingError):
            return None

    def _claim_for_reference(self, reference: dict) -> _Claim:
        if (type(reference) is not dict
                or set(reference) != {"provider", "authority", "token", "native_id"}
                or reference["provider"] != "win32"
                or not isinstance(reference["authority"], str)
                or re.fullmatch(r"[0-9a-f]{32}", reference["authority"]) is None
                or not isinstance(reference["token"], str)
                or re.fullmatch(r"[0-9a-f]{32}", reference["token"]) is None
                or type(reference["native_id"]) is not int
                or not 0 < reference["native_id"] < 2**64):
            raise failure(CaptureTargetUnavailableError, "win32_reference_invalid")
        self._drain()
        claim = self._claims.get(reference["native_id"])
        if reference["authority"] != self.authority or claim is None or reference["token"] != claim.token:
            raise failure(CaptureTargetUnavailableError, "win32_reference_stale")
        return claim

    @_bounded_errors
    def resolve(self, reference: dict) -> dict:
        self._check_open()
        claim = self._claim_for_reference(reference)
        self._snapshot(claim)
        return self._public(claim)

    @_bounded_errors
    def capture(self, reference: dict, *, cursor_capture: bool, after_ns=0, wait_ms=0) -> tuple[dict, bytes]:
        self._check_open()
        validate_frame_boundary(after_ns)
        if (type(cursor_capture) is not bool or type(wait_ms) is not int
                or not 0 <= wait_ms <= MAX_FRAME_WAIT_MS):
            raise failure(CaptureTargetUnavailableError, "win32_reference_invalid")
        claim = self._claim_for_reference(reference)
        try:
            result = self._capture_claim(claim, cursor_capture, after_ns, wait_ms)
        except BaseException as error:
            # Also discard native owned-frame reuse after a metadata/validation
            # error occurring outside capture_item's own error boundary.
            if (self._claims.get(claim.hwnd) is claim
                    and getattr(error, "code", None) not in {"win32_frame_not_newer", "win32_frame_incomplete"}):
                self._native.suspend_item(claim.item)
            raise
        if result is None:
            # WGC starts asynchronously. Keep its first live pipeline running
            # until a real frame arrives; there are no cached pixels to publish.
            raise failure(CaptureFramePendingError, "win32_frame_pending")
        return result

    def _capture_claim(self, claim: _Claim, cursor_capture: bool, after_ns: int,
                       wait_ms: int = 0) -> tuple[dict, bytes] | None:
        before = self._snapshot(claim)
        if not before.mapped or before.minimized:
            self._native.suspend_item(claim.item)
            raise failure(CaptureFramePendingError, "win32_frame_pending")
        if before.width * before.height * 4 > MAX_WINDOW_FRAME_BYTES:
            raise failure(CaptureBackendError, "win32_frame_budget_exceeded")
        try:
            frame = self._native.capture_item(claim.item, width=before.width,
                                               height=before.height, cursor_capture=cursor_capture,
                                               geometry=before.geometry, after_ns=after_ns,
                                               wait_ms=wait_ms)
        except CaptureTargetUnavailableError:
            self._retire(claim)
            raise failure(CaptureTargetUnavailableError, "win32_reference_stale") from None
        after = self._snapshot(claim)
        if after.geometry != before.geometry:
            self._native.suspend_item(claim.item)
            raise failure(CaptureFramePendingError, "win32_frame_generation_changed")
        if frame is None:
            return None
        if (not isinstance(frame, NativeFrame)
                or type(frame.width) is not int or type(frame.height) is not int
                or (frame.width, frame.height) != (before.width, before.height)):
            raise failure(CaptureFramePendingError, "win32_frame_generation_changed")
        if (type(frame.captured_at_ns) is not int or not 0 < frame.captured_at_ns < 2**63
                or type(frame.generation) is not int or not 0 < frame.generation < 2**63):
            raise failure(CaptureBackendError, "win32_timestamp_invalid")
        if frame.pixel_format != "bgra8":
            raise failure(CaptureBackendError, "win32_pixel_format_unsupported")
        shared = self._frame_store is not None and not isinstance(frame.pixels, bytes)
        if shared:
            try:
                self._frame_store.descriptor(frame.pixels)  # current token of this store
            except ValueError:
                raise failure(CaptureBackendError, "win32_pixel_buffer_invalid") from None
        if ((not shared and not isinstance(frame.pixels, bytes))
                or len(frame.pixels) != before.width * before.height * 4
                or len(frame.pixels) > MAX_WINDOW_FRAME_BYTES):
            raise failure(CaptureBackendError, "win32_pixel_buffer_invalid")
        # Pipeline restarts (suspension, cursor policy, switching items) do not
        # change the selected window's geometry. _snapshot owns that revision;
        # native acquisition validates its independent frame generation.
        self._assert_claim(claim)
        self._sequence += 1
        metadata = {"window": self._public(claim, before), "sequence": self._sequence,
                    "captured_at_ns": frame.captured_at_ns, "width": frame.width,
                    "height": frame.height, "stride": frame.width * 4, "pixel_format": "bgra8"}
        if shared:
            validate_frame_metadata(metadata, len(frame.pixels))
        else:
            WindowFrame.from_payload(metadata, frame.pixels)
        return metadata, frame.pixels

    @_bounded_errors
    def suspend_capture(self) -> None:
        """Release the active native session/pixels, retaining this authority."""
        self._check_open()
        self._drain()
        self._native.suspend_capture()

    def close(self):
        if threading.get_ident() != self._thread:
            raise failure(CaptureBackendUnavailableError, "win32_worker_thread_required")
        if self._closed:
            return
        self._closed = True
        failed = False
        for claim in tuple(self._claims.values()):
            try:
                self._retire(claim)
            except Exception:
                failed = True
        try:
            self._native.close()
        except Exception:
            failed = True
        if failed:
            raise failure(CaptureBackendError, "win32_native_cleanup_failed")
