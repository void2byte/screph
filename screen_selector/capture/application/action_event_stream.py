"""Qt streams of user input for a capture session.

The native input threads, the event type and the clock belong to ``screph_action_recording``. The
classes here bring the events to the GUI thread and word the errors.
"""

from __future__ import annotations

import logging
import os

from PySide6.QtCore import QCoreApplication, QObject, QTimer, Signal

from screph_action_recording.clock import RecordingClock
from screph_action_recording.events import UserActionEvent
from screph_action_recording.guard import InputObserver
from screph_action_recording.input_events import InputEvents
from screph_action_recording.win32_input import InputSourceError, Win32HookInput, Win32RawInput

from .user_action_recorder import (
    UserInputSnapshot,
    UserInputStateProvider,
    Win32InputStateProvider,
)

logger = logging.getLogger(__name__)


class PollingUserActionEventStream(QObject):
    """Emit normalized action events from global input snapshots."""

    action_event = Signal(object)
    error_occurred = Signal(str)

    def __init__(
        self,
        parent=None,
        *,
        input_provider: UserInputStateProvider | None = None,
        poll_interval_ms: int = 20,
        include_mouse_moves: bool = False,
        clock: RecordingClock | None = None,
    ):
        super().__init__(parent)
        self.input_provider = input_provider
        self.poll_interval_ms = max(5, int(poll_interval_ms))
        self.include_mouse_moves = bool(include_mouse_moves)
        self._timer = QTimer(self)
        self._timer.setInterval(self.poll_interval_ms)
        self._timer.timeout.connect(self._poll)
        self._active = False
        self._paused = False
        self._clock = clock or RecordingClock()
        self._owns_clock = clock is None
        self._last_snapshot: UserInputSnapshot | None = None
        self._event_index = 0
        self._action_index = 0
        self._events_emitted = 0
        self._emitted_event_counts: dict[str, int] = {}

    @property
    def is_active(self) -> bool:
        return self._active and not self._paused

    def start(self) -> None:
        if self._active:
            return
        self._active = True
        self._paused = False
        if self._owns_clock:
            self._clock.start()
        self._event_index = 0
        self._action_index = 0
        self._events_emitted = 0
        self._emitted_event_counts = {}
        try:
            self._ensure_input_provider()
            self._last_snapshot = self.input_provider.snapshot()
        except Exception as exc:
            logger.exception("Failed to sample initial input state")
            self._active = False
            self.error_occurred.emit(
                QCoreApplication.translate(
                    "CaptureMessages",
                    "Не удалось начать поток действий пользователя: {exc}",
                ).format(exc=exc)
            )
            return
        self._timer.start()

    def pause(self) -> None:
        if not self._active or self._paused:
            return
        self._timer.stop()
        if self._owns_clock:
            self._clock.pause()
        self._paused = True

    def resume(self) -> None:
        if not self._active or not self._paused:
            return
        try:
            self._ensure_input_provider()
            self._last_snapshot = self.input_provider.snapshot()
        except Exception as exc:
            logger.exception("Failed to resample input state on resume")
            self.error_occurred.emit(
                QCoreApplication.translate(
                    "CaptureMessages",
                    "Не удалось продолжить поток действий пользователя: {exc}",
                ).format(exc=exc)
            )
            return
        self._paused = False
        if self._owns_clock:
            self._clock.resume()
        self._timer.start()

    def stop(self) -> None:
        self._timer.stop()
        self._active = False
        self._paused = False
        self._last_snapshot = None

    def cleanup(self) -> None:
        self.stop()

    def diagnostics(self) -> dict:
        return {
            "provider": "polling",
            "active": self._active,
            "paused": self._paused,
            "poll_interval_ms": self.poll_interval_ms,
            "events_emitted": self._events_emitted,
            "emitted_event_counts": dict(self._emitted_event_counts),
            "health": "ok" if self._active or self._last_snapshot is not None else "idle",
        }

    def _poll(self) -> None:
        if not self._active or self._paused:
            return
        try:
            self._ensure_input_provider()
            snapshot = self.input_provider.snapshot()
        except Exception as exc:
            logger.exception("Failed to sample input state")
            self.error_occurred.emit(QCoreApplication.translate(
                "CaptureMessages",
                "Ошибка потока действий пользователя: {exc}",
            ).format(exc=exc))
            self.pause()
            return

        previous = self._last_snapshot
        if previous is None:
            self._last_snapshot = snapshot
            return

        if self.include_mouse_moves and (snapshot.x, snapshot.y) != (
            previous.x,
            previous.y,
        ):
            self._emit_event(
                {
                    "type": "mouse_move",
                    "x": snapshot.x,
                    "y": snapshot.y,
                }
            )

        for button in sorted(snapshot.mouse_buttons - previous.mouse_buttons):
            self._emit_event(
                {
                    "type": "mouse_button_down",
                    "button": button,
                    "x": snapshot.x,
                    "y": snapshot.y,
                }
            )
        for button in sorted(previous.mouse_buttons - snapshot.mouse_buttons):
            self._emit_event(
                {
                    "type": "mouse_button_up",
                    "button": button,
                    "x": snapshot.x,
                    "y": snapshot.y,
                }
            )
        for key in sorted(snapshot.keys - previous.keys):
            self._emit_event({"type": "key_down", "key": key})
        for key in sorted(previous.keys - snapshot.keys):
            self._emit_event({"type": "key_up", "key": key})

        self._last_snapshot = snapshot

    def _ensure_input_provider(self) -> None:
        if self.input_provider is None:
            self.input_provider = Win32InputStateProvider()

    def _emit_event(self, payload: dict) -> None:
        self._event_index += 1
        if payload.get("type") != "mouse_move":
            self._action_index += 1
        event_type = str(payload.get("type") or "unknown")
        self._events_emitted += 1
        self._emitted_event_counts[event_type] = (
            self._emitted_event_counts.get(event_type, 0) + 1
        )
        elapsed_ms = self._clock.elapsed_ms()
        event = UserActionEvent(
            event_id=f"evt_{self._event_index:06d}",
            action_id=f"act_{max(1, self._action_index):06d}",
            type=event_type,
            button=payload.get("button"),
            key=payload.get("key"),
            x=payload.get("x"),
            y=payload.get("y"),
            time_ms=elapsed_ms,
            time_seconds=round(elapsed_ms / 1000.0, 3),
            source="polling",
        )
        self.action_event.emit(event)


class _Win32UserActionEventStream(QObject):
    """Events of a native input thread, delivered on the thread of this object."""

    action_event = Signal(object)
    error_occurred = Signal(str)
    _events_waiting = Signal()
    source_class: type

    def __init__(
        self,
        parent=None,
        *,
        poll_interval_ms: int = 20,
        include_mouse_moves: bool = False,
        clock: RecordingClock | None = None,
    ):
        super().__init__(parent)
        self.poll_interval_ms = max(5, int(poll_interval_ms))
        self.input = InputEvents(
            self.source_class, clock=clock, wake=self._events_waiting.emit, include_wheel=True,
            include_mouse_moves=include_mouse_moves,
            # Password fields and held modifiers are known only at the moment of the event.
            observe=InputObserver() if os.name == "nt" else None)
        # The signal crosses to this thread; the timer only makes up for a lost one.
        self._events_waiting.connect(self._drain)
        self._drain_timer = QTimer(self)
        self._drain_timer.setInterval(self.poll_interval_ms)
        self._drain_timer.timeout.connect(self._drain)

    @classmethod
    def is_supported(cls) -> bool:
        return cls.source_class.is_supported()

    @property
    def is_active(self) -> bool:
        return self.input.active

    @property
    def include_mouse_moves(self) -> bool:
        return self.input.source.include_mouse_moves

    @include_mouse_moves.setter
    def include_mouse_moves(self, value: bool) -> None:
        self.input.source.include_mouse_moves = bool(value)

    def start(self) -> None:
        if self.is_active:
            return
        try:
            self.input.start()
        except InputSourceError as error:
            self.error_occurred.emit(self._start_error_text(error))
            return
        self._drain_timer.start()

    def _start_error_text(self, error: InputSourceError) -> str:
        if error.code == "unsupported":
            return self._unsupported_error_text()
        if error.code == "timeout":
            return self._start_timeout_error_text()
        return self._start_failure_error_text(error.detail)

    def pause(self) -> None:
        self._drain_timer.stop()
        self.input.pause()

    def resume(self) -> None:
        self.input.resume()
        if self.is_active:
            self._drain_timer.start()

    def stop(self) -> None:
        self._drain_timer.stop()
        self.input.stop()

    def cleanup(self) -> None:
        self.stop()

    def diagnostics(self) -> dict:
        return {**self.input.diagnostics(), "poll_interval_ms": self.poll_interval_ms}

    def _drain(self) -> None:
        for event in self.input.drain():
            self.action_event.emit(event)


class Win32LowLevelHookUserActionEventStream(_Win32UserActionEventStream):
    """Emit normalized action events from Win32 low-level input hooks."""

    source_class = Win32HookInput

    def _unsupported_error_text(self) -> str:
        return self.tr("Win32 low-level hooks доступны только на Windows")

    def _start_timeout_error_text(self) -> str:
        return self.tr(
            "Не удалось запустить Win32 поток действий пользователя: timeout"
        )

    def _start_failure_error_text(self, error: str) -> str:
        return self.tr(
            "Не удалось установить Win32 hooks действий пользователя: {error}"
        ).format(error=error)


class Win32RawInputUserActionEventStream(_Win32UserActionEventStream):
    """Emit normalized action events from a hidden Raw Input window."""

    source_class = Win32RawInput

    def _unsupported_error_text(self) -> str:
        return self.tr("Win32 Raw Input доступен только на Windows")

    def _start_timeout_error_text(self) -> str:
        return self.tr(
            "Не удалось запустить Win32 Raw Input поток действий пользователя: timeout"
        )

    def _start_failure_error_text(self, error: str) -> str:
        return self.tr(
            "Не удалось запустить Win32 Raw Input действий пользователя: {error}"
        ).format(error=error)
