"""The clock of one recording: active time only, on the machine that receives the input."""

from __future__ import annotations

import time


class RecordingClock:
    """Milliseconds of active recording.

    ``perf_counter_ns`` is the performance counter on Windows, the same clock that dates the frames
    of Windows Graphics Capture. ``monotonic_ns`` ticks every 15.6 ms there and would misorder a
    press and the frame taken just before it.
    """

    now_ns = staticmethod(time.perf_counter_ns)

    def __init__(self):
        self._elapsed_ns = 0
        self._running_since_ns: int | None = None

    @property
    def running(self) -> bool:
        return self._running_since_ns is not None

    def start(self) -> None:
        self._elapsed_ns = 0
        self._running_since_ns = self.now_ns()

    def pause(self) -> None:
        if self._running_since_ns is not None:
            self._elapsed_ns += self.now_ns() - self._running_since_ns
            self._running_since_ns = None

    def resume(self) -> None:
        if self._running_since_ns is None:
            self._running_since_ns = self.now_ns()

    def elapsed_ms(self, at_ns: int | None = None) -> int:
        """Active time at a counter value, or now. A value before the current run counts as its start."""
        elapsed = self._elapsed_ns
        if self._running_since_ns is not None:
            elapsed += max(0, (self.now_ns() if at_ns is None else at_ns) - self._running_since_ns)
        return max(0, round(elapsed / 1_000_000))
