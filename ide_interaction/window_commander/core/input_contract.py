"""Immutable window-message requests; dispatch never implies application success."""

from dataclasses import dataclass
from enum import Enum


class InputStatus(str, Enum):
    DISPATCHED = "dispatched"
    CANCELLED = "cancelled"
    TIMED_OUT = "timed_out"
    TARGET_CHANGED = "target_changed"
    FOCUS_LOST = "focus_lost"
    UNSUPPORTED = "unsupported"
    FAILED = "failed"
    BUSY = "busy"


@dataclass(frozen=True)
class WindowTarget:
    hwnd: int
    pid: int
    thread_id: int
    class_name: str
    marker: str


@dataclass(frozen=True)
class InputOptions:
    char_delay_ms: int = 10
    click_duration_ms: int = 100
    message_timeout_ms: int = 250
    operation_timeout_s: int = 30

    def __post_init__(self):
        for value, low, high in (
            (self.char_delay_ms, 0, 100),
            (self.click_duration_ms, 0, 500),
            (self.message_timeout_ms, 50, 2000),
            (self.operation_timeout_s, 1, 120),
        ):
            if type(value) is not int or not low <= value <= high:
                raise ValueError("Invalid window input timing")


@dataclass(frozen=True)
class InputRequest:
    target: WindowTarget
    kind: str
    value: str | tuple[int, int]
    options: InputOptions
    with_focus: bool = False


@dataclass(frozen=True)
class InputOutcome:
    status: InputStatus
    delivered_messages: int = 0
    attempted_messages: int = 0
    error_code: int = 0
    cleanup_failed: bool = False

    @property
    def dispatched(self) -> bool:
        return self.status == InputStatus.DISPATCHED and not self.cleanup_failed


# Modifier chords are not keyboard state. Posting Ctrl down cannot implement Ctrl+V.
CHAR_COMMANDS = {"Enter": 13, "Tab": 9, "Escape": 27, "Space": 32, "Backspace": 8}
KEY_COMMANDS = {"Delete": 0x2E, **{f"F{i}": 0x6F + i for i in range(1, 13)}}
COMMANDS = (*CHAR_COMMANDS, *KEY_COMMANDS)


class InputFailure(Exception):
    def __init__(self, status: InputStatus, error_code: int = 0):
        super().__init__(status.value)
        self.status = status
        self.error_code = error_code
