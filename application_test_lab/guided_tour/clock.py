"""Presentation time, separate from the real time of the worker and watchdog."""
from __future__ import annotations
from time import monotonic
from typing import Callable


class ActiveClock:
    def __init__(self, now: Callable[[], float] = monotonic):
        self._now = now
        self._origin = now()
        self._excluded = 0.0
        self._pause: float | None = None

    @property
    def paused(self) -> bool:
        return self._pause is not None

    def elapsed(self) -> float:
        return (self._pause if self._pause is not None else self._now()) - self._origin - self._excluded

    def pause(self) -> None:
        if self._pause is None:
            self._pause = self._now()

    def resume(self) -> float:
        if self._pause is None:
            return 0.0
        duration = self._now() - self._pause
        self._excluded += duration
        self._pause = None
        return duration

    def paused_seconds(self) -> float:
        return 0.0 if self._pause is None else self._now() - self._pause


class CursorClock:
    """QElapsedTimer interface on the tour clock: pause never skips movement."""
    def __init__(self, active_clock):
        self.active_clock = active_clock
        self.started = active_clock.elapsed()

    def start(self):
        self.started = self.active_clock.elapsed()

    def elapsed(self):
        return round((self.active_clock.elapsed() - self.started) * 1000)
