"""Frames of one chosen window, found again after it moves, is minimized or is opened anew."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import asdict, dataclass, fields, replace
import logging
import os
from pathlib import Path
import time

from screph_capture import create_window_capture_session
from screph_capture.window_capture_polling import window_frame_context
from screph_capture.window_contracts import WindowInfo

from .clock import RecordingClock
from .sequence import TakenFrame

logger = logging.getLogger(__name__)

_SEARCH_INTERVAL_S = 1.0


class WindowUnavailable(RuntimeError):
    """The chosen window cannot be recorded now. ``code`` is stable, the text is for people."""

    def __init__(self, code: str, text: str):
        super().__init__(text)
        self.code = code


@dataclass(frozen=True)
class WindowChoice:
    """Which window to record. All given conditions must hold; the largest match is taken.

    ``process`` is an executable name with or without ``.exe``, ``title`` a part of the window
    title. ``foreground`` takes the window in front at the start. A window chosen by its process or
    title is found again when the program is restarted.
    """

    process: str | None = None
    title: str | None = None
    pid: int | None = None
    handle: int | None = None
    foreground: bool = False

    def __post_init__(self):
        if not any((self.process, self.title, self.pid, self.handle, self.foreground)):
            raise ValueError("Choose a window by process, title, pid, handle or foreground")

    @classmethod
    def from_dict(cls, values: dict) -> "WindowChoice":
        return cls(**{field.name: values[field.name] for field in fields(cls) if field.name in values})

    def to_dict(self) -> dict:
        return {name: value for name, value in asdict(self).items() if value}

    def matches(self, window: WindowInfo) -> bool:
        return (
            (not self.pid or window.process_id == self.pid)
            and (not self.handle or window.reference.native_id == self.handle)
            and (not self.title or self.title.casefold() in window.title.casefold())
            and (not self.process or _stem(process_name(window.process_id)) == _stem(self.process))
        )


def _stem(name: str) -> str:
    name = Path(name).name.casefold()
    return name[:-4] if name.endswith(".exe") else name


def process_name(pid: int) -> str:
    """The executable name of a process, empty when the system refuses to tell it."""
    if os.name != "nt":
        try:
            return Path(f"/proc/{int(pid)}/comm").read_text(encoding="utf-8").strip()
        except OSError:
            return ""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel32.QueryFullProcessImageNameW.argtypes = (
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD))
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    process = kernel32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
    if not process:
        return ""
    try:
        size = wintypes.DWORD(32768)
        path = ctypes.create_unicode_buffer(size.value)
        found = kernel32.QueryFullProcessImageNameW(process, 0, path, ctypes.byref(size))
        return Path(path.value).name if found else ""
    finally:
        kernel32.CloseHandle(process)


def describe_window(window: WindowInfo) -> dict:
    return {
        "process": process_name(window.process_id),
        "pid": window.process_id,
        "title": window.title,
        "class_name": window.class_name,
        "handle": window.reference.native_id,
        "minimized": window.minimized,
        "rect": {"x": window.rect.left, "y": window.rect.top,
                 "width": window.rect.width, "height": window.rect.height},
    }


class WindowFrames:
    """Reads the chosen window through one capture session. All methods run on one thread."""

    def __init__(self, choice: WindowChoice, clock: RecordingClock, *, session_factory=None):
        self.choice = choice
        self._clock = clock
        self._factory = session_factory or (lambda: create_window_capture_session(output_format="bgr8"))
        self._session = None
        self.window: WindowInfo | None = None
        self.last_window: WindowInfo | None = None
        self.unavailable: str = "not_open"
        self._next_search = 0.0
        self.frames_read = 0
        self.read_ms = 0.0

    def open(self, timeout: float = 20.0) -> None:
        self._session = self._factory()
        self._value(self._session.open(timeout=timeout), timeout)

    def windows(self, timeout: float = 5.0) -> list[WindowInfo]:
        """The visible top-level windows without the desktop itself, the largest first."""
        rows = self._value(self._session.enumerate_windows(timeout=timeout), timeout) or ()
        shown = [row for row in rows if row.mapped and row.title and row.process_id != os.getpid()
                 and row.class_name not in ("Progman", "WorkerW")]
        return sorted(shown, key=lambda row: -row.rect.width * row.rect.height)

    def find(self, timeout: float = 5.0) -> WindowInfo:
        """Choose the window now. Raises ``WindowUnavailable``."""
        self.window = None
        if self.choice.foreground:
            found = self._value(self._session.foreground_window(timeout=timeout), timeout)
            matching = [found] if found is not None and self.choice.matches(found) else []
        else:
            matching = [row for row in self.windows(timeout) if self.choice.matches(row)]
        ready = [row for row in matching if not row.minimized]
        if not ready:
            code = "window_minimized" if matching else "window_not_found"
            self.unavailable = code
            raise WindowUnavailable(code, "The chosen window is minimized" if matching
                                    else "The chosen window is not open")
        self.window = self.last_window = self._value(
            self._session.select(ready[0].reference, timeout=timeout), timeout)
        self.unavailable = ""
        if self.choice.foreground:
            # From now on this very window, not whichever one comes to the front.
            self.choice = replace(self.choice, foreground=False, pid=self.window.process_id,
                                  handle=self.window.reference.native_id)
        return self.window

    def grab(self, timeout: float = 2.5) -> TakenFrame | None:
        """The current picture of the window, or None while it cannot be read."""
        if self.window is None and not self._search_again():
            return None
        started = time.perf_counter()
        ticket = self._session.capture(timeout=timeout, frame_wait=0.0)
        # The request ends by its own deadline; the wait only covers the way back.
        result = ticket.wait(timeout + 1.0)
        if result is None or result.error_kind == "pending" or result.error_code == "window_capture_busy":
            return None
        if not result.ok:
            self._lose(result.error_code or "capture_failed")
            return None
        frame = result.value
        self.window = self.last_window = frame.window
        self.frames_read += 1
        self.read_ms += (time.perf_counter() - started) * 1000
        packet = frame.packet
        return TakenFrame(
            image=packet,
            metadata=window_frame_context(
                frame, scope_mode="selected_window", provenance="window_capture"),
            content_ms=self._clock.elapsed_ms(packet.captured_at_ns),
            # An unchanged window keeps its picture and the moment the picture was composed.
            key=(packet.source_id, packet.captured_at_ns),
        )

    def wait_for_picture(self, timeout: float = 30.0) -> None:
        """A new capture gives its first picture after a moment, on a busy computer after many seconds.
        Raises ``WindowUnavailable``."""
        deadline = time.monotonic() + timeout
        while self.grab(min(timeout, 8.0)) is None:
            if self.window is None:
                raise WindowUnavailable(self.unavailable, f"The chosen window gives no picture: {self.unavailable}")
            if time.monotonic() > deadline:
                raise WindowUnavailable("capture_timeout", "The chosen window gives no picture")
            time.sleep(0.03)
        self.frames_read, self.read_ms = 0, 0.0

    def close(self, timeout: float = 5.0) -> None:
        session, self._session, self.window = self._session, None, None
        if session is None:
            return
        session.request_close()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            state = session.snapshot()
            if state["cleanup_complete"] and not state["thread_alive"]:
                return
            time.sleep(0.02)
        logger.warning("The window capture helper is still closing")

    def _lose(self, code: str) -> None:
        self.window, self.unavailable = None, code
        self._next_search = 0.0

    def _search_again(self) -> bool:
        if time.monotonic() < self._next_search:
            return False
        self._next_search = time.monotonic() + _SEARCH_INTERVAL_S
        try:
            if self._session.snapshot()["state"] == "failed":
                self._session.retry_cleanup()
                self._value(self._session.reopen(timeout=10.0), 10.0)
            self.find()
            return True
        except WindowUnavailable as exc:
            self.unavailable = exc.code
            return False

    def _value(self, ticket, timeout: float):
        result = ticket.wait(timeout)
        if result is None:
            raise WindowUnavailable("capture_timeout", "The window capture helper did not answer")
        if not result.ok:
            raise WindowUnavailable(result.error_code, f"Window capture failed: {result.error_code}")
        return result.value
