"""Deterministic CRT power choreography, independent of Qt and the actor."""
from __future__ import annotations

from dataclasses import dataclass, fields
import math


@dataclass(frozen=True)
class PowerFrame:
    shell_opacity: float = 1.0
    face_opacity: float = 1.0
    flare_width: float = 0.0
    flare_height: float = 0.0
    flare_opacity: float = 0.0
    flare_spike: float = 0.0


ON = PowerFrame()
OFF = PowerFrame(0.0, 0.0)


class ScreenPower:
    """Only fully on accepts ordinary commands; repeated requests are idempotent.

    Reversal captures the exact current frame as the new sequence's origin.
    No painter, timer, item visibility or cached pixels belong to this owner.
    """

    def __init__(self, initially_on: bool = True):
        self.state = "on" if initially_on else "off"
        self.frame = ON if initially_on else OFF
        self._target = bool(initially_on)
        self._elapsed = 0.0
        self._keys = ()

    @property
    def busy(self) -> bool:
        return self.state in {"starting", "stopping"}

    @property
    def powered(self) -> bool:
        return self.state == "on"

    def set_power(self, on: bool, *, duration: float | None = None) -> PowerFrame:
        if duration is not None and (not math.isfinite(duration) or duration <= 0):
            raise ValueError("Power duration must be positive and finite")
        on = bool(on)
        if on == self._target:
            return self.frame
        self._target = on
        self.state = "starting" if on else "stopping"
        self._elapsed = 0.0
        origin = self.frame
        if on:
            self._keys = (
                (0.0, origin),
                (.13, PowerFrame(0, 0, 4, 4, .95, 1)),
                (.30, PowerFrame(0, 0, 92, 3, 1, .9)),
                (.54, PowerFrame(0, 0, 100, 70, 1, 0)),
                (.64, PowerFrame(.08, 0, 100, 70, 1, 0)),
                (.91, PowerFrame(.78, .83, 100, 70, 0, 0)),
                (1.18, ON),
            )
        else:
            self._keys = (
                (0.0, origin),
                (.22, PowerFrame(min(origin.shell_opacity, .40), min(origin.face_opacity, .20))),
                (.34, PowerFrame(min(origin.shell_opacity, .19), 0, 18, 8, 1, 1)),
                (.51, PowerFrame(min(origin.shell_opacity, .04), 0, 100, 4, 1, 1)),
                (.72, PowerFrame(0, 0, 4, 4, .95, .7)),
                (.94, OFF),
            )
        if duration is not None:
            scale = duration / self._keys[-1][0]
            self._keys = tuple((time * scale, frame) for time, frame in self._keys)
        return self.frame

    def advance(self, seconds: float) -> PowerFrame:
        seconds = float(seconds)
        if not math.isfinite(seconds) or seconds < 0:
            raise ValueError("Power time must be finite and nonnegative")
        if not self.busy:
            return self.frame
        self._elapsed += seconds
        if self._elapsed >= self._keys[-1][0]:
            self.state = "on" if self._target else "off"
            self.frame = ON if self._target else OFF
            self._keys = ()
            return self.frame
        for (start, a), (end, b) in zip(self._keys, self._keys[1:]):
            if start <= self._elapsed <= end:
                t = (self._elapsed-start)/(end-start)
                t = t*t*(3-2*t)
                self.frame = PowerFrame(**{
                    field.name: getattr(a, field.name)*(1-t)+getattr(b, field.name)*t
                    for field in fields(PowerFrame)
                })
                break
        return self.frame
