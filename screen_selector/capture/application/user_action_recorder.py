"""Record user mouse and keyboard actions during capture sessions."""

from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol

from PySide6.QtCore import QCoreApplication, QObject, QTimer, Signal
from screph_action_recording.events import MOUSE_BUTTON_VKS, key_name
from screph_process.platform_support import supports_action_recording

from utils.app_paths import get_runtime_file
from utils.file_publication import write_json_atomic

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class UserInputSnapshot:
    """Current global input state sampled by an input provider."""

    x: int
    y: int
    mouse_buttons: frozenset[str]
    keys: frozenset[str]


class UserInputStateProvider(Protocol):
    """Input source used by UserActionRecorder."""

    def snapshot(self) -> UserInputSnapshot:
        """Return the current pointer, mouse button, and keyboard state."""


_KEY_VKS = tuple(code for code in range(1, 256) if code not in set(MOUSE_BUTTON_VKS.values()))


class Win32InputStateProvider:
    """Poll global input state through pywin32 on Windows."""

    def __init__(self):
        import win32api

        self._win32api = win32api

    def snapshot(self) -> UserInputSnapshot:
        x, y = self._win32api.GetCursorPos()
        mouse_buttons = frozenset(
            name for name, vk in MOUSE_BUTTON_VKS.items() if self._is_down(vk)
        )
        keys = frozenset(
            key_name(vk) for vk in _KEY_VKS if self._is_down(vk)
        )
        return UserInputSnapshot(
            x=int(x),
            y=int(y),
            mouse_buttons=mouse_buttons,
            keys=keys,
        )

    def _is_down(self, vk: int) -> bool:
        return bool(self._win32api.GetAsyncKeyState(vk) & 0x8000)


class UserActionRecorder(QObject):
    """Collect and save user actions for a capture recording session."""

    error_occurred = Signal(str)
    output_paths_ready = Signal(object)

    def __init__(
        self,
        capture_settings,
        parent=None,
        *,
        input_provider: UserInputStateProvider | None = None,
        poll_interval_ms: int = 20,
    ):
        super().__init__(parent)
        self.capture_settings = capture_settings
        self.input_provider = input_provider
        self.poll_interval_ms = max(5, int(poll_interval_ms))
        self._timer = QTimer(self)
        self._timer.setInterval(self.poll_interval_ms)
        self._timer.timeout.connect(self._poll)

        self._active = False
        self._paused = False
        self._write_summary = False
        self._write_full = False
        self._session_started_at: datetime | None = None
        self._session_ended_at: datetime | None = None
        self._session_slug = ""
        self._active_started_mono = 0.0
        self._elapsed_before_pause = 0.0
        self._last_snapshot: UserInputSnapshot | None = None
        self._summary_events: list[dict] = []
        self._full_events: list[dict] = []
        self._last_output_paths: tuple[str, ...] = ()
        self._output_dir: str | Path | None = None
        self._save_pending = False

    @property
    def is_recording(self) -> bool:
        return self._active and not self._paused

    @property
    def last_output_paths(self) -> tuple[str, ...]:
        return self._last_output_paths

    def start(self, output_dir: str | Path | None = None) -> None:
        if self._active:
            if self._paused:
                self.resume()
            return
        if self._save_pending and not self.stop():
            return
        settings = getattr(self.capture_settings, "user_action_logging_settings", None)
        enabled = bool(getattr(settings, "enabled", False))
        self._write_summary = bool(getattr(settings, "summary_document", False))
        self._write_full = bool(getattr(settings, "full_document", False))
        self.poll_interval_ms = max(
            5,
            int(getattr(settings, "poll_interval_ms", self.poll_interval_ms)),
        )
        self._timer.setInterval(self.poll_interval_ms)

        if not enabled or not (self._write_summary or self._write_full):
            self._timer.stop()
            self._active = False
            self._last_output_paths = ()
            return

        if not supports_action_recording():
            self._timer.stop()
            self._active = False
            self._last_output_paths = ()
            self.error_occurred.emit(
                self.tr("Запись действий пользователя доступна только в Windows.")
            )
            return

        self._active = True
        self._paused = False
        self._session_started_at = datetime.now(timezone.utc)
        self._session_ended_at = None
        self._session_slug = (
            self._session_started_at.strftime("%Y%m%d_%H%M%S_%f")
            + "_" + uuid.uuid4().hex
        )
        self._active_started_mono = time.monotonic()
        self._elapsed_before_pause = 0.0
        self._summary_events = []
        self._full_events = []
        self._last_output_paths = ()
        self._output_dir = output_dir

        try:
            self._ensure_input_provider()
            self._last_snapshot = self.input_provider.snapshot()
        except Exception as exc:
            logger.exception("Failed to sample initial input state")
            self._active = False
            self.error_occurred.emit(
                QCoreApplication.translate(
                    "CaptureMessages",
                    "Не удалось начать запись действий пользователя: {exc}",
                ).format(exc=exc)
            )
            return

        self._timer.start()

    def pause(self) -> None:
        if not self._active or self._paused:
            return
        self._timer.stop()
        self._elapsed_before_pause += time.monotonic() - self._active_started_mono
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
                    "Не удалось продолжить запись действий пользователя: {exc}",
                ).format(exc=exc)
            )
            return
        self._paused = False
        self._active_started_mono = time.monotonic()
        self._timer.start()

    def stop(self, output_dir: str | Path | None = None) -> tuple[str, ...]:
        if not self._active and not self._save_pending:
            return self._last_output_paths
        self._timer.stop()
        if self._active:
            if not self._paused:
                self._elapsed_before_pause += time.monotonic() - self._active_started_mono
            self._paused = False
            self._active = False
            self._session_ended_at = datetime.now(timezone.utc)
            self._save_pending = True
        paths = self._save(output_dir or self._output_dir)
        if paths is None:
            return ()
        self._save_pending = False
        self._last_output_paths = paths
        self._summary_events.clear()
        self._full_events.clear()
        self._last_snapshot = None
        if paths:
            self.output_paths_ready.emit(paths)
        return paths

    def cleanup(self) -> None:
        self._timer.stop()
        if self._active or self._save_pending:
            self.stop()

    def _poll(self) -> None:
        if not self._active or self._paused:
            return
        try:
            self._ensure_input_provider()
            snapshot = self.input_provider.snapshot()
        except Exception as exc:
            logger.exception("Failed to sample input state")
            self.error_occurred.emit(
                QCoreApplication.translate(
                    "CaptureMessages",
                    "Ошибка записи действий пользователя: {exc}",
                ).format(exc=exc)
            )
            self.pause()
            return

        previous = self._last_snapshot
        if previous is None:
            self._last_snapshot = snapshot
            return

        include_mouse_moves = bool(
            getattr(
                getattr(self.capture_settings, "user_action_logging_settings", None),
                "mouse_moves_in_full_document",
                True,
            )
        )
        if (
            self._write_full
            and include_mouse_moves
            and (snapshot.x, snapshot.y) != (previous.x, previous.y)
        ):
            self._full_events.append(
                {
                    "type": "mouse_move",
                    "x": snapshot.x,
                    "y": snapshot.y,
                }
            )

        for button in sorted(snapshot.mouse_buttons - previous.mouse_buttons):
            self._append_action_event(
                {
                    "type": "mouse_button_down",
                    "button": button,
                    "x": snapshot.x,
                    "y": snapshot.y,
                }
            )
        for button in sorted(previous.mouse_buttons - snapshot.mouse_buttons):
            self._append_action_event(
                {
                    "type": "mouse_button_up",
                    "button": button,
                    "x": snapshot.x,
                    "y": snapshot.y,
                }
            )
        for key in sorted(snapshot.keys - previous.keys):
            self._append_action_event({"type": "key_down", "key": key})
        for key in sorted(previous.keys - snapshot.keys):
            self._append_action_event({"type": "key_up", "key": key})

        self._last_snapshot = snapshot

    def _ensure_input_provider(self) -> None:
        if self.input_provider is None:
            self.input_provider = Win32InputStateProvider()

    def _append_action_event(self, event: dict) -> None:
        timed_event = dict(event)
        elapsed_ms = self._elapsed_ms()
        timed_event["time_ms"] = elapsed_ms
        timed_event["time_seconds"] = round(elapsed_ms / 1000.0, 3)
        if self._write_summary:
            self._summary_events.append(timed_event)
        if self._write_full:
            self._full_events.append(timed_event)

    def _elapsed_ms(self) -> int:
        elapsed = self._elapsed_before_pause
        if self._active and not self._paused:
            elapsed += time.monotonic() - self._active_started_mono
        return max(0, int(round(elapsed * 1000)))

    def _save(self, output_dir: str | Path | None) -> tuple[str, ...] | None:
        paths: list[str] = []
        try:
            target_dir = self._resolve_output_dir(output_dir)
            target_dir.mkdir(parents=True, exist_ok=True)
            if self._write_summary:
                summary_path = target_dir / (
                    f"user_actions_{self._session_slug}_summary.json"
                )
                self._write_json(
                    summary_path,
                    self._build_payload(
                        role="capture_user_actions_summary",
                        events=self._summary_events,
                        includes_mouse_moves=False,
                    ),
                )
                paths.append(str(summary_path))
            if self._write_full:
                full_path = target_dir / f"user_actions_{self._session_slug}_full.json"
                includes_mouse_moves = bool(
                    getattr(
                        getattr(
                            self.capture_settings,
                            "user_action_logging_settings",
                            None,
                        ),
                        "mouse_moves_in_full_document",
                        True,
                    )
                )
                self._write_json(
                    full_path,
                    self._build_payload(
                        role="capture_user_actions_full",
                        events=self._full_events,
                        includes_mouse_moves=includes_mouse_moves,
                    ),
                )
                paths.append(str(full_path))
            return tuple(paths)
        except Exception as exc:
            logger.exception("Failed to save user action logs")
            for published in paths:
                try:
                    Path(published).unlink()
                except OSError:
                    logger.exception("Could not roll back partial action log: %s", published)
            self.error_occurred.emit(
                QCoreApplication.translate(
                    "CaptureMessages",
                    "Не удалось сохранить действия пользователя: {exc}",
                ).format(exc=exc)
            )
            return None

    def _resolve_output_dir(self, output_dir: str | Path | None) -> Path:
        if output_dir:
            return Path(output_dir)
        return get_runtime_file("screen_selector", "capture", "user_actions")

    def _build_payload(
        self,
        *,
        role: str,
        events: list[dict],
        includes_mouse_moves: bool,
    ) -> dict:
        ended_at = self._session_ended_at or datetime.now(timezone.utc)
        started_at = self._session_started_at or ended_at
        return {
            "json_role": role,
            "schema_version": 1,
            "session_started_at": started_at.isoformat(),
            "session_ended_at": ended_at.isoformat(),
            "duration_ms": self._elapsed_ms(),
            "time_reference": "active_capture_elapsed_ms",
            "includes_mouse_moves": includes_mouse_moves,
            "mouse_move_time_policy": "mouse_move events omit time fields",
            "events": events,
        }

    @staticmethod
    def _write_json(path: Path, payload: dict) -> None:
        write_json_atomic(path, payload)
