"""Session-owned frame progression for GUI automation."""

from __future__ import annotations

import logging
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Callable, Optional, Tuple

import numpy as np

from .protocols import ScreenCaptureProtocol

BBox = Tuple[int, int, int, int]
logger = logging.getLogger("gui_automation.session")


class GuiAutomationSessionError(RuntimeError):
    """Base lifecycle error for a GUI automation session."""


class GuiAutomationCancelled(GuiAutomationSessionError):
    """The current GUI automation session was explicitly cancelled."""


class GuiAutomationCleanupError(GuiAutomationSessionError):
    """Cleanup has not completed; the same owner remains available for retry."""

    def __init__(self, owner, errors):
        self.owner = owner
        self.errors = tuple(errors)
        super().__init__("GUI automation cleanup is incomplete")


def close_gui_resource(owner, primary: BaseException | None) -> None:
    """Keep the primary failure and every unfinished GUI owner in unwind order."""
    try:
        owner.close()
    except Exception as error:
        if primary is None:
            raise
        failure = (error if isinstance(error, GuiAutomationCleanupError) and error.owner is owner
                   else GuiAutomationCleanupError(owner, (error,)))
        pending = getattr(primary, "gui_cleanup_errors", ())
        if not pending:
            primary.add_note("GUI cleanup incomplete. Retry owner.close() for each gui_cleanup_errors entry.")
        primary.gui_cleanup_errors = (*pending, failure)
        # A nested controller or input backend may already own this failure.
        if getattr(primary, "cleanup_owner", None) is None:
            primary.cleanup_owner = owner
            primary.cleanup_error = failure


@dataclass(frozen=True, slots=True)
class GuiFramePacket:
    """One immutable observation acquired by a GUI automation session."""

    frame_id: str
    session_id: str
    sequence: int
    captured_at_ns: int
    image: np.ndarray
    region: Optional[BBox]
    source_position: Optional[int]

    def __post_init__(self) -> None:
        if not self.frame_id or not self.session_id:
            raise ValueError("frame_id and session_id must not be empty")
        if self.sequence < 1:
            raise ValueError("frame sequence must be positive")
        if self.captured_at_ns < 1:
            raise ValueError("captured_at_ns must be positive")
        if not isinstance(self.image, np.ndarray) or self.image.size == 0:
            raise ValueError("frame image must be a non-empty numpy array")


class GuiAutomationSession:
    """Owns one frame source, its progression and cancellation boundary."""

    def __init__(
        self,
        frame_source: ScreenCaptureProtocol,
        *,
        session_id: Optional[str] = None,
        owns_source: bool = True,
        cancellation_probe: Optional[Callable[[], bool]] = None,
        on_cancel: Optional[Callable[[], None]] = None,
        cancellation_poll_interval: float = 0.05,
    ):
        self._frame_source = frame_source
        self._session_id = (session_id or uuid.uuid4().hex).strip()
        if not self._session_id:
            raise ValueError("session_id must not be empty")
        self._owns_source = bool(owns_source)
        if cancellation_probe is not None and not callable(cancellation_probe):
            raise TypeError("cancellation_probe must be callable")
        if on_cancel is not None and not callable(on_cancel):
            raise TypeError("on_cancel must be callable")
        poll_interval = float(cancellation_poll_interval)
        if poll_interval <= 0:
            raise ValueError("cancellation_poll_interval must be positive")
        self._cancellation_probe = cancellation_probe
        self._on_cancel = on_cancel
        self._cancellation_poll_interval = poll_interval
        self._cancel_callback_called = False
        self._sequence = 0
        self._cancelled = threading.Event()
        self._monitor_stop = threading.Event()
        self._monitor_thread: Optional[threading.Thread] = None
        self._state_lock = threading.RLock()
        self._capture_lock = threading.Lock()
        self._closed = False
        self._source_closed = not self._owns_source
        self._cleanup_in_progress = False

    @property
    def session_id(self) -> str:
        return self._session_id

    @property
    def frame_source(self) -> ScreenCaptureProtocol:
        return self._frame_source

    @property
    def is_cancelled(self) -> bool:
        return self._cancelled.is_set()

    @property
    def is_closed(self) -> bool:
        with self._state_lock:
            return self._closed

    def start_cancellation_monitor(self) -> None:
        """Start the owner-local stop watcher when an external probe exists."""

        if self._cancellation_probe is None:
            return
        with self._state_lock:
            if self._closed:
                raise GuiAutomationSessionError(
                    f"GUI automation session {self._session_id} is closed"
                )
            current = self._monitor_thread
            if current is not None and current.is_alive():
                return
            monitor = threading.Thread(
                target=self._monitor_cancellation,
                name=f"gui-automation-stop-{self._session_id}",
                daemon=True,
            )
            self._monitor_thread = monitor
            monitor.start()

    def _monitor_cancellation(self) -> None:
        while not self._monitor_stop.is_set() and not self._cancelled.is_set():
            self._poll_cancellation_probe()
            if self._cancelled.is_set():
                return
            self._monitor_stop.wait(self._cancellation_poll_interval)

    def cancel(self) -> None:
        """Interrupt polling and notify the composition cleanup hook once."""

        callback = None
        with self._state_lock:
            self._cancelled.set()
            self._monitor_stop.set()
            if not self._cancel_callback_called:
                self._cancel_callback_called = True
                callback = self._on_cancel
        if callback is not None:
            try:
                callback()
            except Exception:
                logger.exception("GUI automation cancellation cleanup failed")

    def _poll_cancellation_probe(self) -> None:
        probe = self._cancellation_probe
        if probe is None or self._cancelled.is_set():
            return
        try:
            requested = bool(probe())
        except Exception:
            logger.exception("GUI automation cancellation probe failed")
            return
        if requested:
            self.cancel()

    def raise_if_cancelled(self) -> None:
        self._poll_cancellation_probe()
        if self._cancelled.is_set():
            raise GuiAutomationCancelled(
                f"GUI automation session {self._session_id} was cancelled"
            )

    def wait(self, seconds: float) -> None:
        """Wait in a cancellation-aware way."""
        delay = float(seconds)
        if delay < 0:
            raise ValueError("wait duration must not be negative")
        self.raise_if_cancelled()
        if delay == 0:
            return
        if self._cancellation_probe is None:
            if self._cancelled.wait(delay):
                self.raise_if_cancelled()
            return
        deadline = time.monotonic() + delay
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            if self._cancelled.wait(min(remaining, self._cancellation_poll_interval)):
                self.raise_if_cancelled()
            self.raise_if_cancelled()

    def capture_frame(self, region: Optional[BBox] = None) -> Optional[GuiFramePacket]:
        """Advance the source exactly once and return an immutable packet."""
        self.raise_if_cancelled()
        normalized_region = (
            None if region is None else tuple(int(value) for value in region)
        )
        if normalized_region is not None and len(normalized_region) != 4:
            raise ValueError("region must contain left, top, right and bottom")

        # Capture calls remain serialized, but the lifecycle lock is deliberately
        # not held while a source blocks.  The cancellation monitor can therefore
        # call source.close() from the control path and interrupt sources that
        # support cooperative close (notably recorded-video pacing).
        with self._capture_lock:
            with self._state_lock:
                if self._closed:
                    raise GuiAutomationSessionError(
                        f"GUI automation session {self._session_id} is closed"
                    )
            self.raise_if_cancelled()
            capture_desktop = getattr(self._frame_source, "capture_desktop_numpy", None)
            if normalized_region is None and callable(capture_desktop):
                # A frame of all monitors need not start at screen point (0, 0).
                frame, normalized_region = capture_desktop()
            else:
                frame = self._frame_source.capture_screen_numpy(normalized_region)
            self.raise_if_cancelled()
            if frame is None or getattr(frame, "size", 0) == 0:
                return None

            immutable_image = np.array(frame, copy=True, order="C")
            immutable_image.setflags(write=False)
            with self._state_lock:
                self._sequence += 1
                sequence = self._sequence
            source_position = getattr(self._frame_source, "current_frame_index", None)
            if not isinstance(source_position, int):
                source_position = None
            return GuiFramePacket(
                frame_id=f"{self._session_id}:{sequence}",
                session_id=self._session_id,
                sequence=sequence,
                captured_at_ns=time.monotonic_ns(),
                image=immutable_image,
                region=normalized_region,
                source_position=source_position,
            )

    def close(self) -> None:
        """Cancel the session and idempotently release its owned source."""
        self._cancelled.set()
        self._monitor_stop.set()
        with self._state_lock:
            self._closed = True
            if self._cleanup_in_progress:
                raise GuiAutomationCleanupError(self, ())
            self._cleanup_in_progress = True
            monitor = self._monitor_thread
        errors = []
        try:
            if not self._source_closed:
                close = getattr(self._frame_source, "close", None)
                try:
                    if callable(close):
                        close()
                except Exception as exc:
                    errors.append(exc)
                else:
                    self._source_closed = True
            if monitor is not None and monitor is not threading.current_thread() and monitor.is_alive():
                monitor.join(timeout=max(0.2, self._cancellation_poll_interval * 4))
            if monitor is not None and monitor.is_alive():
                errors.append(GuiAutomationSessionError("Cancellation monitor has not stopped"))
            if errors:
                raise GuiAutomationCleanupError(self, errors) from errors[0]
        finally:
            with self._state_lock:
                self._cleanup_in_progress = False

    def __enter__(self):
        if self.is_closed:
            raise GuiAutomationSessionError(
                f"GUI automation session {self._session_id} is closed"
            )
        self.raise_if_cancelled()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        close_gui_resource(self, exc_val)
        return False
