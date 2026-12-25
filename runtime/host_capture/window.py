"""An explicitly selected Windows window, owned and read only inside its interactive session."""

from __future__ import annotations

from dataclasses import replace
from hashlib import sha256
from time import monotonic, sleep
from uuid import uuid4

from runtime.inspection import FrameReference
from runtime.sources import CoordinateSpace, SourceFrame, SourceSpec
from screph_capture.window_capture_polling import window_result_current
from screph_capture.window_capture_session import DEFAULT_WINDOW_CAPTURE_TIMEOUT_S
from screph_capture.window_provider_factory import create_window_capture_session

from .protocol import CaptureError, number, require
from .publisher import FramePublisher, ReadLimit


def qpc_ns():
    """Raw node QPC, the clock of WGC SystemRelativeTime. No host arrival timestamp here."""
    import ctypes
    frequency, value = ctypes.c_longlong(), ctypes.c_longlong()
    dll = ctypes.windll.kernel32
    require(dll.QueryPerformanceFrequency(ctypes.byref(frequency)) and frequency.value > 0
            and dll.QueryPerformanceCounter(ctypes.byref(value)) and value.value > 0, "qpc")
    return value.value * 1_000_000_000 // frequency.value


def _result(owner, ticket, timeout):
    result = ticket.wait(timeout)
    require(result is not None, "window_deadline")
    return _value(owner, result)


def _value(owner, result):
    if result.error_kind == "pending" and not result.terminal:
        return None
    if not result.ok:
        raise CaptureError("capture." + (result.error_code or "window_error"))
    require(window_result_current(owner, result, selection=True), "window_replaced")
    return result.value


class WindowSource:
    """Hold the native claim locally. No focus, input or desktop acquisition on this path."""

    def __init__(self, pid, *, hwnd=None, owner=None, clock=qpc_ns, timeout=20, read_limit=None,
                 variable_title=False):
        require(number(pid, 1, 2**32 - 1) and (hwnd is None or number(hwnd, 1, 2**64 - 1)), "window_selector")
        require(type(variable_title) is bool and (not variable_title or hwnd is not None), "window_selector")
        self._variable_title = variable_title
        self._reads = ReadLimit(read_limit) if read_limit is not None else None
        self._owner = session = owner if owner is not None else create_window_capture_session(output_format="bgr8")
        self._clock = clock
        self._last = 0
        self._capture_ticket = None
        self.check_frame = None
        self.session_id = uuid4().hex
        try:
            _result(session, session.open(timeout=timeout), timeout)
            windows = _result(session, session.enumerate_windows(timeout=timeout), timeout)
            choices = [w for w in windows if w.process_id == pid and w.reference.provider == "win32"
                       and (hwnd is None or w.reference.native_id == hwnd) and w.mapped and not w.minimized]
            require(len(choices) == 1, "window_not_unique" if choices else "window_unavailable")
            self._window = win = _result(session, session.select(choices[0].reference, timeout=timeout), timeout)
            require(self._same_window(choices[0]), "window_changed")
            state = session.snapshot()
            self._epoch = state["epoch"]
            self._selection = state["selection_revision"]
            identity = sha256(f"{win.reference.source_id}/{self._epoch}/{self._selection}".encode()).hexdigest()
            r = win.rect
            self.origin = (r.left, r.top)
            self.spec = SourceSpec(
                win.reference.source_id, "window", "selected-window", identity,
                CoordinateSpace("window.local", str(win.geometry_revision), r.width, r.height),
                details={"observation_only": True})
        except BaseException:
            self.close("window open failed")
            raise

    def _same_window(self, current):
        # Reference, generation, process, class, visibility, geometry and its revision must all match.
        original = self._window
        if self._variable_title and type(current) is type(original) and current.title != original.title:
            return replace(current, title=original.title) == original
        return current == original

    @property
    def native_window(self):
        """The selected window on this node. Never serialize it in the capture binding."""
        return self._window

    def publish(self, *, node, slot, encoding):
        return FramePublisher(self, node=node, slot=slot, session_id=self.session_id, clock="windows.qpc",
                              timestamp_origin="wgc.system_relative_time", origin=self.origin, encoding=encoding)

    def read_next(self, timeout=10):
        deadline = monotonic() + timeout
        if self._reads is not None:
            self._reads.reserve()
        # A queued frame is available to the caller. Only a previous packet
        # from this stream sets a lower bound, never the start of this read.
        after = self._last
        while (left := deadline - monotonic()) > 0:
            if self._reads is not None and self.check_frame is not None:
                self.check_frame()
                left = deadline - monotonic()
                if left <= 0:
                    break
            # A caller's short read must not shorten a native request below the
            # provider's normal budget. Keep its one ticket on a late reply.
            if self._capture_ticket is None:
                request_timeout = max(DEFAULT_WINDOW_CAPTURE_TIMEOUT_S, left)
                self._capture_ticket = self._owner.capture(timeout=request_timeout, cursor_capture=False,
                    expected_epoch=self._epoch, expected_selection_revision=self._selection,
                    expected_reference=self._window.reference, after_ns=after,
                    frame_wait=min(.5, request_timeout / 2))
            result = self._capture_ticket.wait(left)
            if result is None:
                return None
            self._capture_ticket = None
            if result.error_kind == "deadline" and not result.terminal:
                continue
            frame = _value(self._owner, result)
            if frame is None:
                continue
            require(self._same_window(frame.window) and self._same_window(self._owner.snapshot()["selected_info"]),
                    "window_changed")
            if self.check_frame is not None:
                self.check_frame()
            p = frame.packet
            require(p.captured_at_ns > after, "stale")
            # WGC can deliver a presentation timestamp ahead of the VM's current QPC.
            # Discard those pixels. Never relabel them or wait for the same frame to become valid.
            self._last = p.captured_at_ns
            if self._last > self._clock():
                after = self._last
                continue
            ref = FrameReference(self.session_id, self.spec.source_id, str(p.sequence), p.sequence,
                                  self.spec.coordinate_space.revision, p.captured_at_ns)
            return SourceFrame(ref, p.width, p.height, p.stride, p.pixel_format, p.pixels)
        return None

    @property
    def cleanup_complete(self):
        state = self._owner.snapshot()
        return state["cleanup_complete"] and not state["thread_alive"]

    def request_stop(self, reason):
        self._owner.request_close()

    def close(self, reason):
        self.request_stop(reason)
        end = monotonic() + 6
        retried = False
        while not self.cleanup_complete and monotonic() < end:
            if not retried:
                retried = self._owner.retry_cleanup(timeout=2)
            sleep(.02)
