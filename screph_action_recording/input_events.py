"""The bounded path from a native input thread to a recording: order, numbers, time and health."""

from __future__ import annotations

import queue
import threading

from .clock import RecordingClock
from .events import UserActionEvent
from .win32_input import InputSourceError

QUEUE_SIZE = 4096
_SLOW_CONSUMER_MS = 1000


class InputEvents:
    """Numbers native events and puts them on the recording clock.

    The native thread only queues an event and calls ``wake`` once; ``wake`` must pass the signal on
    to the owner's thread. The owner then calls ``drain``. A paused stream drops what it receives.
    """

    def __init__(self, source_class, *, clock: RecordingClock | None = None, wake=None,
                 queue_size: int = QUEUE_SIZE, **source_options):
        self.source = source_class(self.push, **source_options)
        self.clock = clock or RecordingClock()
        self._owns_clock = clock is None
        self._wake = wake or (lambda: None)
        self._queue: queue.Queue[dict] = queue.Queue(maxsize=max(1, int(queue_size)))
        self._wake_lock = threading.Lock()
        self._active = self._paused = False
        self._reset()

    def _reset(self) -> None:
        self._event_index = self._action_index = 0
        self._after_protected = False
        self._seen = self._queued = self._dropped = self._emitted = 0
        self._peak = self._wakes = 0
        self._wake_pending = False
        self._native_counts: dict[str, int] = {}
        self._emitted_counts: dict[str, int] = {}
        self._drained_ns = 0
        self._lag_last = self._lag_max = self._lag_total = self._lag_samples = 0

    @property
    def active(self) -> bool:
        return self._active and not self._paused

    def start(self) -> None:
        """Start the native thread. Raises ``InputSourceError``."""
        if self._active:
            return
        self._reset()
        self._clear()
        if self._owns_clock:
            self.clock.start()
        self._active, self._paused = True, False
        try:
            self.source.start()
        except InputSourceError:
            self._active = False
            raise

    def pause(self) -> None:
        if not self.active:
            return
        self._paused = True
        self.source.enabled = False
        if self._owns_clock:
            self.clock.pause()
        self._clear()

    def resume(self) -> None:
        if not self._active or not self._paused:
            return
        self._clear()
        if self._owns_clock:
            self.clock.resume()
        self._paused = False
        self.source.enabled = True

    def stop(self) -> None:
        self._active = self._paused = False
        self.source.stop()
        self._clear()

    def push(self, event: dict) -> None:
        """Called on the native thread."""
        if not self.active:
            return
        kind = str(event.get("type") or "unknown")
        event.setdefault("event_ns", self.clock.now_ns())
        self._seen += 1
        self._native_counts[kind] = self._native_counts.get(kind, 0) + 1
        try:
            self._queue.put_nowait(event)
        except queue.Full:
            self._dropped += 1
            return
        self._queued += 1
        self._peak = max(self._peak, self._queue.qsize())
        with self._wake_lock:
            if self._wake_pending:
                return
            self._wake_pending = True
            self._wakes += 1
        self._wake()

    def drain(self, accept=None):
        """Yield the queued events. ``accept(event)`` may change an event or refuse it with None."""
        with self._wake_lock:
            self._wake_pending = False
        while self.active:
            try:
                event = self._queue.get_nowait()
            except queue.Empty:
                self._drained_ns = self.clock.now_ns()
                return
            self._measure_lag(event)
            if accept is not None:
                event = accept(event)
                if event is None:
                    continue
            yield self._number(event)

    def _number(self, event: dict) -> UserActionEvent:
        kind = str(event.get("type") or "unknown")
        protected = bool(event.get("protected"))
        # Numbers must not count the keys of a password.
        if not (protected and self._after_protected):
            self._event_index += 1
            if kind != "mouse_move":
                self._action_index += 1
        self._after_protected = protected
        self._emitted += 1
        self._emitted_counts[kind] = self._emitted_counts.get(kind, 0) + 1
        elapsed_ms = self.clock.elapsed_ms(event.get("event_ns"))
        return UserActionEvent(
            event_id=f"evt_{self._event_index:06d}",
            action_id=f"act_{max(1, self._action_index):06d}",
            type=kind, time_ms=elapsed_ms, time_seconds=round(elapsed_ms / 1000, 3),
            source=self.source.provider,
            **{name: event.get(name) for name in
               ("button", "key", "x", "y", "delta", "axis", "origin", "modifiers")},
            protected=protected,
        )

    def _measure_lag(self, event: dict) -> None:
        lag_ms = max(0, round((self.clock.now_ns() - int(event["event_ns"])) / 1_000_000))
        self._lag_last, self._lag_max = lag_ms, max(self._lag_max, lag_ms)
        self._lag_total += lag_ms
        self._lag_samples += 1

    def _clear(self) -> None:
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                return

    def health(self) -> str:
        if self.source.error or (self._active and not self.source.alive):
            return "error"
        if self._dropped or self.source.unread_events or self._lag_max >= _SLOW_CONSUMER_MS:
            return "warning"
        return "ok" if self._active else "idle"

    def diagnostics(self) -> dict:
        now, source = self.clock.now_ns(), self.source
        return {
            "provider": source.provider,
            "active": self._active,
            "paused": self._paused,
            "health": self.health(),
            "events_seen": self._seen,
            "events_enqueued": self._queued,
            "events_dropped": self._dropped + source.unread_events,
            "events_emitted": self._emitted,
            "queue_size": self._queue.qsize(),
            "queue_peak_size": self._peak,
            "native_event_counts": dict(self._native_counts),
            "emitted_event_counts": dict(self._emitted_counts),
            "consumer_lag_ms": {
                "last": self._lag_last,
                "max": self._lag_max,
                "avg": round(self._lag_total / self._lag_samples, 3) if self._lag_samples else 0,
                "samples": self._lag_samples,
            },
            "producer": {
                "thread_id": source.thread_id,
                "thread_alive": source.alive,
                "thread_started_age_ms": _age_ms(now, source.started_ns),
                "thread_ready_age_ms": _age_ms(now, source.ready_ns),
                "last_activity_age_ms": _age_ms(now, source.last_event_ns),
                "last_message_age_ms": _age_ms(now, source.last_message_ns),
            },
            "consumer_heartbeat_ms": _age_ms(now, self._drained_ns),
            "wake_requests": self._wakes,
            "last_error": source.error,
        }


def _age_ms(now_ns: int, moment_ns: int) -> int | None:
    return max(0, round((now_ns - moment_ns) / 1_000_000)) if moment_ns else None
