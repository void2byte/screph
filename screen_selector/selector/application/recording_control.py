"""Public recording control contract exposed by Selector windows."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Protocol, runtime_checkable


class RecordingState(str, Enum):
    IDLE = "idle"
    STARTING = "starting"
    RECORDING = "recording"
    PAUSED = "paused"
    STOPPING = "stopping"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True)
class RecordingControlResult:
    ok: bool
    status: str
    state: RecordingState
    error: str = ""


@runtime_checkable
class RecordingControl(Protocol):
    def recording_state(self) -> RecordingState: ...

    def toggle_capture_recording(self) -> RecordingControlResult: ...

    def stop_capture_recording(self) -> RecordingControlResult: ...
