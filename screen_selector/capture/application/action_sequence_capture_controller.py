"""Recording of user actions into the timeline of this window.

``ActionSequence`` of ``screph_action_recording`` decides which frames belong to an action. This
controller gives it the frames of the chosen source, stores them in the timeline and owns the states
of the recording, its input stream, its sidecar files and its overlay.
"""

from __future__ import annotations

import json
import logging
import os
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Optional

from PySide6.QtCore import QCoreApplication, QObject, QRect, QTimer, Signal
from PySide6.QtGui import QGuiApplication
from screph_action_recording.clock import RecordingClock
from screph_action_recording.events import recording_command
from screph_action_recording.sequence import ActionSequence, TakenFrame
from screph_process.platform_support import supports_action_recording

from screph_capture.contracts import CaptureBackendError
from ..backends.qt_coordinates import qt_logical_rect_to_physical
from utils.app_paths import get_runtime_file
from .action_event_stream import (
    PollingUserActionEventStream,
    UserActionEvent,
    Win32LowLevelHookUserActionEventStream,
    Win32RawInputUserActionEventStream,
)
from .capture_start_gate import CaptureStartGate
from .automation_context_exporter import AutomationContextExporter
from screen_selector.selector.application.mode_feature_profiles import (
    selector_capability_allowed_for_owner,
)
from screen_selector.selector.application.selector_mode import SelectorCapability
from automation_runtime.windows_ui.qt_observer import WindowsUiObserver

if TYPE_CHECKING:
    from PySide6.QtGui import QPixmap

    from ..domain.action_frame_index import ActionFrameIndex
    from ..domain.capture_settings import CaptureSettings
    from ..domain.frame_manager import FrameManager
    from ..domain.statistics_manager import StatisticsManager

logger = logging.getLogger(__name__)

_OVERLAY_INTERVAL_MS = 500


class ActionSequenceCaptureController(QObject):
    """Capture frames around user actions instead of using an FPS timer."""

    recording_started = Signal()
    recording_starting = Signal()
    recording_start_aborted = Signal()
    recording_paused = Signal()
    recording_resumed = Signal()
    recording_stopped = Signal()
    frame_captured = Signal(object)
    error_occurred = Signal(str)
    capture_failed = Signal(str)
    output_path_ready = Signal(str)

    def __init__(
        self,
        frame_manager: "FrameManager",
        statistics_manager: "StatisticsManager",
        capture_settings: "CaptureSettings",
        parent=None,
        *,
        window_session=None,
        window_usage=None,
        desktop_usage=None,
        event_stream: (
            PollingUserActionEventStream
            | Win32LowLevelHookUserActionEventStream
            | Win32RawInputUserActionEventStream
            | None
        ) = None,
        action_frame_index: "ActionFrameIndex | None" = None,
        windows_ui_observer: WindowsUiObserver | None = None,
    ):
        super().__init__(parent)
        self.frame_manager = frame_manager
        self.statistics_manager = statistics_manager
        self.capture_settings = capture_settings
        self.window_capture_session = window_session
        self.window_capture_usage = window_usage
        self.desktop_capture_usage = desktop_usage
        self.action_frame_index = action_frame_index
        self._recording_state = "stopped"
        self._closed = False
        self._cleanup_deferred = False
        self._start_gate = CaptureStartGate(self)
        self._capture_failure = ""
        self._failure_timer = QTimer(self)
        self._failure_timer.setSingleShot(True)
        self._failure_timer.timeout.connect(self._stop_failed_capture)
        self._capture_region = None
        self._image_sequence_processor = None
        self._current_processor = None
        self._clock = RecordingClock()
        self._sequence = ActionSequence(
            lambda: self.capture_settings.action_sequence_settings,
            grab=self._grab_frame, store=self._store_frame, elapsed_ms=lambda: self._elapsed_ms(),
            later=QTimer.singleShot, on_event=self._append_event_payload, on_record=self._append_frame_record,
            on_error=self._report_frame_error, region=self._region_payload)
        self._input_held = False
        self._overlay = None
        self._overlay_press = False
        self._overlay_timer = QTimer(self)
        self._overlay_timer.setInterval(_OVERLAY_INTERVAL_MS)
        self._overlay_timer.timeout.connect(self._point_overlay)
        self._owns_event_stream = event_stream is None
        self._event_stream = event_stream or self._create_event_stream()
        self._event_stream_provider = self._resolve_event_stream_provider()
        self._connect_event_stream_signals()
        self._ring_buffer_timer = QTimer(self)
        self._ring_buffer_timer.timeout.connect(self._capture_ring_buffer_frame)
        self._session_started_at: datetime | None = None
        self._session_output_dir: Path | None = None
        self._aborting_storage = False
        self._events: list[dict] = []
        self._frame_records: list[dict] = []
        self._event_stream_diagnostics: dict = {}
        self.frame_manager.storage_failed.connect(self._on_storage_failed)
        self.frame_manager.storage_settled.connect(self._on_storage_settled)
        self._ring_buffer_interval_ms = 100
        self._windows_ui = windows_ui_observer or WindowsUiObserver(self)
        self._windows_ui.observation_ready.connect(self._on_windows_ui_observation)
        self._capture_windows_ui = False
        self._windows_ui_evidence: dict[str, dict] = {}
        self._windows_ui_mode_guard_timer = QTimer(self)
        self._windows_ui_mode_guard_timer.setInterval(250)
        self._windows_ui_mode_guard_timer.timeout.connect(
            self._refresh_windows_ui_mode_guard
        )

    @property
    def recording_state(self) -> str:
        return self._recording_state

    @property
    def is_recording(self) -> bool:
        return self._recording_state == "recording"

    @property
    def is_paused(self) -> bool:
        return self._recording_state == "paused"

    def set_capture_region(self, region) -> None:
        self._capture_region = region
        self._apply_capture_region_to_current_processor()
        logger.info("Action-sequence capture region set: %s", region)

    def start_recording(self, *, replace_external=False) -> None:
        if self.frame_manager.has_external_source() and not replace_external:
            self.error_occurred.emit(self.tr("Подтвердите замену файлового таймлайна перед записью"))
            return
        if self._closed:
            return
        if not supports_action_recording():
            self.error_occurred.emit(
                self.tr("Запись по действиям не поддерживается на этой платформе")
            )
            return
        if self._recording_state in {"starting", "recording", "stopping"}:
            logger.warning("Action-sequence recording already started")
            return
        if self._recording_state == "paused":
            self.resume_recording()
            return

        self._start_timeline_identity = (self.frame_manager.timeline_id, self.frame_manager.timeline_revision)

        try:
            if self._capture_region is None:
                self.error_occurred.emit(QCoreApplication.translate(
                    "CaptureMessages",
                    "Не выбрана область захвата",
                ))
                return

            action_settings = self.capture_settings.action_sequence_settings
            if not action_settings.enabled:
                self.error_occurred.emit(QCoreApplication.translate(
                    "CaptureMessages",
                    "Запись по действиям отключена в настройках",
                ))
                return
            requested_provider = str(
                self.capture_settings.user_action_logging_settings.provider or ""
            ).strip()
            if requested_provider == "disabled" and self._owns_event_stream:
                message = self.tr(
                    "Запись по действиям заблокирована: выберите provider ввода в настройках захвата"
                )
                logger.error(message)
                self.error_occurred.emit(message)
                return

            self._setup_processor()
            if self._current_processor is None:
                self.error_occurred.emit(QCoreApplication.translate(
                    "CaptureMessages",
                    "Не удалось инициализировать процессор захвата",
                ))
                return

            self._recording_state = "starting"
            self._session_output_dir = None
            self._capture_failure = ""
            self.recording_starting.emit()
            if self._recording_state != "starting":
                return
            self._start_gate.start(
                lambda: self._current_processor.prepare_capture(self._capture_region),
                self._complete_start,
                self._fail_start,
            )
        except Exception as exc:
            self._fail_start(exc)

    def capture_region_snapshot(self):
        return QRect(self._capture_region) if self._capture_region is not None else None

    @property
    def capture_backend_id(self) -> str | None:
        return self._current_processor.desktop_backend_id if self._current_processor is not None else None

    def retry_capture(self, backend_id: str | None) -> None:
        if self._closed or self._recording_state != "stopped":
            return
        self._current_processor.select_retry_backend(backend_id)
        self.start_recording()

    def _complete_start(self) -> None:
        if (self.frame_manager.timeline_id, self.frame_manager.timeline_revision) != self._start_timeline_identity:
            self._fail_start(RuntimeError("Timeline changed during recording start"))
            return
        action_settings = self.capture_settings.action_sequence_settings
        self._ensure_event_stream_provider()
        self._configure_storage()
        root = self._get_project_base_dir() or get_runtime_file(
            "screen_selector", "capture", "action_sequence"
        )
        self._session_output_dir = self.frame_manager.begin_storage_series(
            output_dir=root, replace_frames=True,
        )
        if self._recording_state != "starting":
            self._recording_state = "stopping"
            self._aborting_storage = True
            self.frame_manager.finish_storage()
            return
        self._aborting_storage = False

        self._sync_event_stream_settings()
        self._session_started_at = datetime.now(timezone.utc)
        self._clock.start()
        self._sequence.reset()
        self._input_held = False
        self._events = []
        self._frame_records = []
        self._windows_ui.close()
        self._windows_ui_evidence.clear()
        automation_settings = self.capture_settings.automation_context_settings
        self._capture_windows_ui = bool(
            automation_settings.enabled
            and automation_settings.capture_windows_ui
            and self._windows_ui_automation_allowed()
        )
        if self._capture_windows_ui:
            self._windows_ui.start()
            self._windows_ui_mode_guard_timer.start()
        self._event_stream_diagnostics = {}
        if self.action_frame_index is not None:
            self.action_frame_index.clear()

        self.statistics_manager.start_recording_session(self.capture_settings.fps)
        self._recording_state = "recording"

        if action_settings.capture_session_start_frame:
            self._sequence.phase_frame("session_start")
        self._start_ring_buffer_if_needed()

        output_dir = self.get_recording_output_dir()
        if output_dir:
            self.output_path_ready.emit(output_dir)

        if not self._start_event_stream_with_fallback():
            self._windows_ui.close()
            self._windows_ui_mode_guard_timer.stop()
            self._recording_state = "stopping"
            self._aborting_storage = True
            self._stop_ring_buffer(clear=True)
            self.frame_manager.finish_storage()
            if hasattr(self._current_processor, "stop_capture"):
                try:
                    self._current_processor.stop_capture()
                except Exception as exc:
                    logger.exception(
                        "Failed to release capture backend after stream failure"
                    )
                    self.error_occurred.emit(
                        QCoreApplication.translate(
                            "CaptureMessages",
                            "Ошибка при освобождении backend захвата: {exc}",
                        ).format(exc=exc)
                    )
            self.statistics_manager.stop_recording()
            self.recording_start_aborted.emit()
            self.error_occurred.emit(
                self.tr("Не удалось запустить поток действий пользователя")
            )
            return
        self._event_stream_diagnostics = self._collect_event_stream_diagnostics()
        self._open_overlay()
        self.recording_started.emit()
        logger.info("Action-sequence recording started")

    def _fail_start(self, exc) -> None:
        self._windows_ui.close()
        self._windows_ui_mode_guard_timer.stop()
        logger.error("Failed to start action-sequence recording: %s", exc)
        self._start_gate.cancel()
        if self._session_output_dir is not None:
            self._recording_state = "stopping"
            self._aborting_storage = True
            self.frame_manager.finish_storage()
        else:
            self._recording_state = "stopped"
        self._stop_ring_buffer(clear=True)
        if hasattr(self._current_processor, "stop_capture"):
            try:
                self._current_processor.stop_capture()
            except Exception:
                logger.exception(
                    "Failed to release action capture backend after start failure"
                )
        self.recording_start_aborted.emit()
        signal = self.capture_failed if isinstance(exc, CaptureBackendError) else self.error_occurred
        signal.emit(QCoreApplication.translate(
            "CaptureMessages",
            "Ошибка при начале записи по действиям: {exc}",
        ).format(exc=exc))

    def pause_recording(self) -> None:
        if self._recording_state != "recording":
            logger.warning("Action-sequence recording is not active")
            return
        try:
            self._sequence.cancel_delayed()
            self._sequence.flush("pause")
            self._sequence.release_keys()
            self._event_stream.pause()
            self._windows_ui.close()
            self._windows_ui_mode_guard_timer.stop()
            self._stop_ring_buffer(clear=True)
            self._clock.pause()
            self.statistics_manager.pause_recording()
            self._recording_state = "paused"
            if self._overlay is not None:
                self._overlay.set_state("paused")
            self.recording_paused.emit()
            logger.info("Action-sequence recording paused")
        except Exception as exc:
            logger.exception("Failed to pause action-sequence recording")
            self.error_occurred.emit(QCoreApplication.translate(
                "CaptureMessages",
                "Ошибка при приостановке записи: {exc}",
            ).format(exc=exc))

    def resume_recording(self) -> None:
        if self._recording_state != "paused":
            logger.warning("Action-sequence recording is not paused")
            return
        try:
            self._clock.resume()
            automation_settings = self.capture_settings.automation_context_settings
            self._capture_windows_ui = bool(
                automation_settings.enabled
                and automation_settings.capture_windows_ui
                and self._windows_ui_automation_allowed()
            )
            if self._capture_windows_ui:
                self._windows_ui.start()
                self._windows_ui_mode_guard_timer.start()
            else:
                self._windows_ui.close()
                self._windows_ui_mode_guard_timer.stop()
            self._event_stream.resume()
            self._start_ring_buffer_if_needed()
            self.statistics_manager.resume_recording()
            self._recording_state = "recording"
            if self._overlay is not None:
                self._overlay.set_state("recording")
            self.recording_resumed.emit()
            logger.info("Action-sequence recording resumed")
        except Exception as exc:
            logger.exception("Failed to resume action-sequence recording")
            self.error_occurred.emit(QCoreApplication.translate(
                "CaptureMessages",
                "Ошибка при возобновлении записи: {exc}",
            ).format(exc=exc))

    def stop_recording(self) -> None:
        self._failure_timer.stop()
        if self._recording_state in {"stopped", "stopping"}:
            logger.warning("Action-sequence recording already stopped")
            return
        self._sequence.cancel_delayed()
        self._start_gate.cancel()
        self._close_overlay()
        if self._recording_state == "starting":
            self._recording_state = "stopped"
            try:
                self._current_processor.stop_capture()
            except Exception as exc:
                self.error_occurred.emit(str(exc))
            self.recording_start_aborted.emit()
            return
        try:
            self._event_stream_diagnostics = self._collect_event_stream_diagnostics()
            # Finish every UI observation before serializing the recording.
            self._windows_ui.close()
            self._windows_ui_mode_guard_timer.stop()
            self._event_stream.stop()
            self._stop_ring_buffer(clear=False)
            self._clock.pause()

            action_settings = self.capture_settings.action_sequence_settings
            self._recording_state = "stopped"
            self._sequence.flush("recording_stop")
            if action_settings.capture_session_stop_frame and not self._capture_failure:
                self._sequence.phase_frame("session_stop")
            self._recording_state = "stopping"
            if hasattr(self._current_processor, "stop_capture"):
                try:
                    self._current_processor.stop_capture()
                except Exception as exc:
                    logger.exception("Failed to release action capture backend")
                    self.error_occurred.emit(
                        QCoreApplication.translate(
                            "CaptureMessages",
                            "Ошибка при освобождении backend захвата: {exc}",
                        ).format(exc=exc)
                    )
            self._sequence.reset()
            self.statistics_manager.stop_recording()
            self.frame_manager.finish_storage()
            logger.info("Action-sequence capture stopped; storage finalizing")
        except Exception as exc:
            logger.exception("Failed to stop action-sequence recording")
            self.error_occurred.emit(QCoreApplication.translate(
                "CaptureMessages",
                "Ошибка при остановке записи: {exc}",
            ).format(exc=exc))

    def get_recording_output_dir(self) -> Optional[str]:
        if self._session_output_dir is not None:
            return str(self._session_output_dir)
        project_dir = self._get_project_base_dir()
        if project_dir:
            return project_dir
        return str(get_runtime_file("screen_selector", "capture", "action_sequence"))

    def get_action_sequence_stats(self) -> dict:
        show_stream_warnings = bool(
            self.capture_settings.input_diagnostics_settings.show_stream_warnings
        )
        if show_stream_warnings:
            self._event_stream_diagnostics = self._collect_event_stream_diagnostics()
        action_ids = {
            event.get("action_id")
            for event in self._events
            if event.get("action_id") and event.get("type") != "mouse_move"
        }
        action_frame_indexes = {
            int(record.get("frame_index"))
            for record in self._frame_records
            if record.get("action_id")
            and bool(record.get("physical_capture", True))
            and record.get("frame_index") is not None
        }
        stats = {
            "action_count": len(action_ids),
            "action_frame_count": len(action_frame_indexes),
            "event_stream_visible": show_stream_warnings,
            "storage": self.frame_manager.storage_diagnostics(),
            "before_ring_buffer": self._collect_ring_buffer_diagnostics(),
        }
        if show_stream_warnings:
            stats["event_stream"] = self._event_stream_diagnostics
        return stats

    def cleanup(self) -> None:
        self._closed = True
        self._sequence.cancel_delayed()
        self._close_overlay()
        self._windows_ui.close()
        self._windows_ui_mode_guard_timer.stop()
        self._start_gate.cancel()
        self._failure_timer.stop()
        try:
            if self._recording_state != "stopped":
                self.stop_recording()
            self._stop_ring_buffer(clear=True)
            self._event_stream.cleanup()
            if self._recording_state == "stopping":
                self._cleanup_deferred = True
            else:
                self._cleanup_processor()
            logger.info("ActionSequenceCaptureController cleaned up")
        except Exception as exc:
            logger.error("Error cleaning ActionSequenceCaptureController: %s", exc)

    def _windows_ui_automation_allowed(self) -> bool:
        parent = self.parent()
        window_getter = getattr(parent, "window", None)
        window = window_getter() if callable(window_getter) else None
        owner = window or SimpleNamespace(
            settings_manager=getattr(self.capture_settings, "_settings_manager", None)
        )
        return selector_capability_allowed_for_owner(
            owner,
            SelectorCapability.WINDOWS_UI_AUTOMATION,
            context="ActionSequenceCaptureController.windows_ui",
        )

    def _refresh_windows_ui_mode_guard(self) -> None:
        if not self._capture_windows_ui:
            self._windows_ui_mode_guard_timer.stop()
            return
        if self._windows_ui_automation_allowed():
            return
        self._capture_windows_ui = False
        self._windows_ui.close()
        self._windows_ui_mode_guard_timer.stop()
        logger.info(
            "Windows UI observation stopped because selector mode no longer allows it"
        )

    def _capture_native_frame(self):
        if self._capture_failure:
            return None
        try:
            return self._current_processor.capture_frame(self._capture_region)
        except CaptureBackendError as exc:
            self._capture_failure = str(exc)
            self._ring_buffer_timer.stop()
            # Unwind the current event before flushing sidecars and stopping
            # hooks. Stop-frame capture must not recursively read a failed source.
            self._failure_timer.start(0)
            return None

    def _stop_failed_capture(self):
        self.stop_recording()
        self.capture_failed.emit(self._capture_failure)

    def _create_event_stream(
        self,
    ) -> (
        PollingUserActionEventStream
        | Win32LowLevelHookUserActionEventStream
        | Win32RawInputUserActionEventStream
    ):
        user_settings = self.capture_settings.user_action_logging_settings
        provider = self._resolve_event_stream_provider()
        if user_settings.provider in {"ll_hooks", "raw_input"} and (
            provider != user_settings.provider
        ):
            logger.info(
                "User-action provider %s is unavailable, falling back to polling",
                user_settings.provider,
            )
        return self._create_event_stream_for_provider(provider)

    def _create_polling_event_stream(self) -> PollingUserActionEventStream:
        user_settings = self.capture_settings.user_action_logging_settings
        return PollingUserActionEventStream(
            self,
            poll_interval_ms=user_settings.poll_interval_ms,
            include_mouse_moves=(
                self.capture_settings.action_sequence_settings.include_mouse_move_frames
            ),
            clock=self._clock,
        )

    def _resolve_event_stream_provider(self) -> str:
        if not supports_action_recording():
            return "polling"
        provider = self.capture_settings.user_action_logging_settings.provider
        if provider == "disabled":
            return "polling"
        if not self._input_provider_fallback_enabled() and provider in {
            "raw_input",
            "ll_hooks",
        }:
            return provider
        if provider == "raw_input":
            if Win32RawInputUserActionEventStream.is_supported():
                return "raw_input"
            if Win32LowLevelHookUserActionEventStream.is_supported():
                return "ll_hooks"
            return "polling"
        if (
            provider == "ll_hooks"
            and Win32LowLevelHookUserActionEventStream.is_supported()
        ):
            return "ll_hooks"
        return "polling"

    def _ensure_event_stream_provider(self) -> None:
        # The start gate keeps "starting" until the source is ready; no hook
        # runs before then, so the stream for the selected provider is built here.
        if not self._owns_event_stream or self._recording_state not in {"stopped", "starting"}:
            return
        provider = self._resolve_event_stream_provider()
        if provider == self._event_stream_provider:
            return
        self._disconnect_event_stream_signals()
        self._event_stream.cleanup()
        self._event_stream = self._create_event_stream()
        self._event_stream_provider = provider
        self._connect_event_stream_signals()

    def _start_event_stream_with_fallback(self) -> bool:
        while True:
            self._event_stream.start()
            if self._event_stream_is_active():
                return True
            if (
                not self._owns_event_stream
                or self._event_stream_provider == "polling"
                or not self._input_provider_fallback_enabled()
            ):
                return False

            fallback_provider = self._fallback_event_stream_provider(
                self._event_stream_provider
            )
            logger.info(
                "User-action provider %s failed to start, retrying with %s",
                self._event_stream_provider,
                fallback_provider,
            )
            self._disconnect_event_stream_signals()
            self._event_stream.cleanup()
            self._event_stream = self._create_event_stream_for_provider(
                fallback_provider
            )
            self._event_stream_provider = fallback_provider
            self._connect_event_stream_signals()
            self._sync_event_stream_settings()

    def _input_provider_fallback_enabled(self) -> bool:
        settings = self.capture_settings.input_diagnostics_settings
        return str(getattr(settings, "provider_fallback", "disabled")) != "disabled"

    def _fallback_event_stream_provider(self, provider: str) -> str:
        if (
            provider == "raw_input"
            and Win32LowLevelHookUserActionEventStream.is_supported()
        ):
            return "ll_hooks"
        return "polling"

    def _create_event_stream_for_provider(
        self,
        provider: str,
    ) -> (
        PollingUserActionEventStream
        | Win32LowLevelHookUserActionEventStream
        | Win32RawInputUserActionEventStream
    ):
        user_settings = self.capture_settings.user_action_logging_settings
        include_mouse_moves = (
            self.capture_settings.action_sequence_settings.include_mouse_move_frames
        )
        if provider == "raw_input":
            return Win32RawInputUserActionEventStream(
                self,
                poll_interval_ms=user_settings.poll_interval_ms,
                include_mouse_moves=include_mouse_moves,
                clock=self._clock,
            )
        if provider == "ll_hooks":
            return Win32LowLevelHookUserActionEventStream(
                self,
                poll_interval_ms=user_settings.poll_interval_ms,
                include_mouse_moves=include_mouse_moves,
                clock=self._clock,
            )
        return self._create_polling_event_stream()

    def _event_stream_is_active(self) -> bool:
        return bool(getattr(self._event_stream, "is_active", False))

    def _collect_event_stream_diagnostics(self) -> dict:
        diagnostics_getter = getattr(self._event_stream, "diagnostics", None)
        if callable(diagnostics_getter):
            diagnostics = dict(diagnostics_getter())
        else:
            diagnostics = {}
        diagnostics.setdefault("provider", self._event_stream_provider)
        diagnostics["requested_provider"] = (
            self.capture_settings.user_action_logging_settings.provider
        )
        diagnostics["resolved_provider"] = self._event_stream_provider
        diagnostics["recording_state"] = self._recording_state
        diagnostics["provider_fallback"] = (
            self.capture_settings.input_diagnostics_settings.provider_fallback
        )
        return diagnostics

    def _collect_capture_backend_diagnostics(self) -> dict:
        getter = getattr(self._current_processor, "get_capture_diagnostics", None)
        if not callable(getter):
            return {}
        try:
            return dict(getter())
        except Exception as exc:
            logger.exception("Failed to collect capture backend diagnostics")
            return {"error": str(exc)}

    def _collect_ring_buffer_diagnostics(self) -> dict:
        ring = self._sequence.ring
        return {
            "enabled": self._ring_buffer_timer.isActive(),
            "interval_ms": self._ring_buffer_interval_ms,
            "max_age_ms": self._resolved_ring_buffer_max_age_ms(),
            "capacity": ring.maxlen,
            "frame_count": len(ring),
            "last_frame_age_ms": max(0, self._elapsed_ms() - ring[-1].elapsed_ms) if ring else None,
        }

    def _connect_event_stream_signals(self) -> None:
        self._event_stream.action_event.connect(self._on_action_event)
        self._event_stream.error_occurred.connect(self.error_occurred.emit)

    def _disconnect_event_stream_signals(self) -> None:
        try:
            self._event_stream.action_event.disconnect(self._on_action_event)
        except (RuntimeError, TypeError):
            pass
        try:
            self._event_stream.error_occurred.disconnect(self.error_occurred.emit)
        except (RuntimeError, TypeError):
            pass

    def _sync_event_stream_settings(self) -> None:
        user_settings = self.capture_settings.user_action_logging_settings
        action_settings = self.capture_settings.action_sequence_settings
        if hasattr(self._event_stream, "poll_interval_ms"):
            self._event_stream.poll_interval_ms = max(
                5,
                int(getattr(user_settings, "poll_interval_ms", 20)),
            )
        if hasattr(self._event_stream, "include_mouse_moves"):
            self._event_stream.include_mouse_moves = bool(
                action_settings.include_mouse_move_frames
            )
        timer = getattr(self._event_stream, "_timer", None)
        if timer is None:
            timer = getattr(self._event_stream, "_drain_timer", None)
        if timer is not None and hasattr(timer, "setInterval"):
            timer.setInterval(getattr(self._event_stream, "poll_interval_ms", 20))
        self._ring_buffer_interval_ms = self._resolved_ring_buffer_interval_ms()

    def _resolved_ring_buffer_interval_ms(self) -> int:
        action_settings = self.capture_settings.action_sequence_settings
        interval_ms = int(getattr(action_settings, "ring_buffer_interval_ms", 100))
        return max(20, min(5_000, interval_ms))

    def _resolved_ring_buffer_max_age_ms(self) -> int:
        action_settings = self.capture_settings.action_sequence_settings
        max_age_ms = int(getattr(action_settings, "ring_buffer_max_age_ms", 1000))
        return max(0, max_age_ms)

    def _setup_processor(self) -> None:
        self._current_processor = self._get_image_sequence_processor()
        self._apply_capture_region_to_current_processor()

    def _get_image_sequence_processor(self):
        if self._image_sequence_processor is None:
            from ..modes.native_capture_processor import NativeCaptureProcessor

            settings = self._create_image_sequence_capture_settings()
            self._image_sequence_processor = NativeCaptureProcessor(
                settings,
                capture_settings=self.capture_settings,
                desktop_session=(self.desktop_capture_usage.lease(fps=settings.fps)
                                 if self.desktop_capture_usage is not None else None),
                window_session=self.window_capture_session,
                window_usage=self.window_capture_usage,
                reuse_latest_window_frame=True,
            )
            self._image_sequence_processor.error_occurred.connect(
                self.error_occurred.emit
            )
            logger.info("Action-sequence image processor created")
        return self._image_sequence_processor

    def _create_image_sequence_capture_settings(self):
        from ..modes.simple.simple_capture_processor import (
            CaptureSettings as SimpleCaptureSettings,
        )

        settings = SimpleCaptureSettings()
        image_series = self.capture_settings.image_series_settings
        settings.fps = self.capture_settings.fps
        settings.quality = image_series.jpg_quality
        settings.format = image_series.format.upper()
        settings.max_frames = image_series.max_frames
        settings.auto_cleanup = image_series.auto_cleanup
        settings.compression_level = image_series.png_compression_level
        settings.grayscale = image_series.grayscale
        settings.channel = image_series.channel
        settings.strip_alpha = image_series.strip_alpha
        settings.filename_template = image_series.filename_template
        return settings

    def _configure_storage(self) -> None:
        buffer = self.capture_settings.buffer_settings
        image_series = self.capture_settings.image_series_settings
        self.frame_manager.configure_storage(
            memory_limit_mb=min(1024, max(1, int(buffer.size_mb))),
            fmt=image_series.format.upper(),
            quality=image_series.jpg_quality,
            compression_level=image_series.png_compression_level,
            strip_alpha=image_series.strip_alpha,
            grayscale=image_series.grayscale,
            channel=image_series.channel,
            filename_template=image_series.filename_template,
        )

    def _start_ring_buffer_if_needed(self) -> None:
        strategy = self.capture_settings.action_sequence_settings.capture_before_strategy
        if strategy != "ring_buffer":
            self._stop_ring_buffer(clear=True)
            return
        self._sequence.ring.clear()
        self._ring_buffer_interval_ms = self._resolved_ring_buffer_interval_ms()
        self._capture_ring_buffer_frame()
        self._ring_buffer_timer.start(self._ring_buffer_interval_ms)

    def _stop_ring_buffer(self, *, clear: bool) -> None:
        self._ring_buffer_timer.stop()
        if clear:
            self._sequence.ring.clear()

    def _capture_ring_buffer_frame(self) -> None:
        if self._recording_state == "recording" and not self._input_held:
            self._sequence.ring_tick()

    # Events

    def _on_action_event(self, event: UserActionEvent) -> None:
        if self._recording_state != "recording" or self._capture_failure or self._input_held:
            return
        self._refresh_windows_ui_mode_guard()
        if self._is_for_screph(event):
            return
        if (
            self._capture_windows_ui
            and event.type in {"mouse_button_down", "key_down"}
            and not (event.type == "key_down" and self._sequence.typing)
        ):
            region, expected_window = self._windows_ui_capture_scope()
            self._windows_ui_evidence[event.event_id] = self._windows_ui.observe(
                event.to_dict(), region, expected_window=expected_window,
            )
        self._sequence.handle(event)

    def _is_for_screph(self, event: UserActionEvent) -> bool:
        """Its own combinations and the cross of the notice are not actions in the recorded program."""
        if event.type == "key_down" and recording_command(event.key, self._sequence.held_keys()):
            self._sequence.leave_out(event)
            return True
        if event.type == "mouse_button_down":
            self._overlay_press = self._overlay is not None and self._overlay.takes_click(event.x, event.y)
            return self._overlay_press
        if event.type == "mouse_button_up" and self._overlay_press:
            self._overlay_press = False
            return True
        return False

    def hold_input(self, held: bool) -> None:
        """While the user picks an area for a snip, clicks on that screen are not actions."""
        if held == self._input_held:
            return
        if held and self._recording_state == "recording":
            self._sequence.flush("interrupted")
        self._sequence.release_keys()
        self._sequence.ring.clear()
        self._input_held = held

    def add_snapshot(self, pixmap: "QPixmap | None" = None, *, metadata: dict | None = None,
                     age_ms: int = 0, **details) -> dict | None:
        """Add a picture the user took, or a new frame of the source, between the recorded actions."""
        if self._recording_state not in {"recording", "paused"}:
            return None
        frame = TakenFrame(pixmap, dict(metadata or {})) if pixmap is not None else None
        moment = self._clock.elapsed_ms(self._clock.now_ns() - max(0, int(age_ms)) * 1_000_000)
        record = self._sequence.snapshot(frame, time_ms=moment, **details)
        if record is not None and self._overlay is not None:
            self._overlay.saved()
        return record

    # Frames

    def _grab_frame(self) -> TakenFrame | None:
        """The picture of the source now, with what the source tells about it."""
        pixmap = self._capture_native_frame()
        if pixmap is None or pixmap.isNull():
            return None
        context = deepcopy(self._current_capture_frame_metadata())
        shown_ns = (context.get("capture_target") or {}).get("captured_at_ns")
        return TakenFrame(pixmap, context, self._clock.elapsed_ms(shown_ns) if shown_ns else None)

    def _store_frame(self, frame: TakenFrame) -> tuple[int, dict]:
        index = self.frame_manager.add_frame(frame.image, metadata=deepcopy(frame.metadata))
        self.statistics_manager.add_frame(frame.image)
        state = dict(self.frame_manager.get_frame_storage_state(index))
        state["path"] = self.frame_manager.get_frame_path(index)
        state["status"] = state.get("state", "pending")
        if self._overlay is not None:
            self._overlay.blink()
        self.frame_captured.emit(frame.image)
        return index, state

    def _report_frame_error(self, stage: str, error: Exception) -> None:
        if stage == "press":
            text = QCoreApplication.translate("CaptureMessages", "Ошибка при сохранении кадра нажатия: {exc}")
        elif stage == "text":
            text = QCoreApplication.translate("CaptureMessages", "Ошибка при сохранении кадров ввода: {exc}")
        else:
            text = QCoreApplication.translate("CaptureMessages", "Ошибка при захвате action-кадра: {exc}")
        self.error_occurred.emit(text.format(exc=error))

    # The overlay on the screen

    def _open_overlay(self) -> None:
        overlay = self._create_overlay()
        if overlay is None or not overlay.start():
            return
        self._overlay = overlay
        self._overlay.set_state("recording")
        self._point_overlay()
        self._overlay_timer.start()

    def _create_overlay(self):
        """The frame around the source with the notice; none where the desktop is not a real one."""
        settings = self.capture_settings.action_sequence_settings
        if not settings.show_overlay or os.name != "nt" or QGuiApplication.platformName() != "windows":
            return None
        from screph_action_recording.notice import notice_texts
        from screph_action_recording.overlay import RecordingOverlay

        return RecordingOverlay(notice_texts(place=self.get_recording_output_dir() or ""),
                                notice_seconds=settings.overlay_notice_seconds)

    def _point_overlay(self) -> None:
        """Keep the frame around the recorded window, area or monitor."""
        if self._overlay is None:
            return
        if self.capture_settings.capture_scope_settings.mode in {"selected_window", "follow_active_window"}:
            session = self.window_capture_session
            reference = session.snapshot()["selected_reference"] if session is not None else None
            self._overlay.follow(reference.native_id if reference is not None else None)
            return
        region, _window = self._windows_ui_capture_scope()
        if region is not None:
            self._overlay.surround(region)

    def _close_overlay(self) -> None:
        self._overlay_timer.stop()
        self._overlay_press = False
        overlay, self._overlay = self._overlay, None
        if overlay is not None:
            overlay.close()

    # Rows of the sidecar files

    def _append_frame_record(self, record: dict) -> None:
        # A reused before-frame belongs to the new event, not the old UI target.
        record.pop("uia", None)
        evidence = self._windows_ui_evidence.get(record.get("event_id", ""))
        if evidence is not None:
            record["uia"] = deepcopy(evidence)
        self._frame_records.append(dict(record))
        if self.action_frame_index is not None:
            self.action_frame_index.append(record)

    def _reconcile_disk_frame_write_outcomes(self) -> None:
        outcomes_by_path = {}
        for record in self._frame_records:
            if not record.get("path") or record.get("frame_index") is None:
                continue
            state = self.frame_manager.get_frame_storage_state(record["frame_index"])
            status = str(state.get("state") or "failed")
            error = str(state.get("error") or "")
            outcomes_by_path[record["path"]] = (status, error)
            record["disk_save_status"] = status
            if error:
                record["disk_save_error"] = error
            else:
                record.pop("disk_save_error", None)
        if self.action_frame_index is not None:
            self.action_frame_index.reconcile_disk_save_outcomes(outcomes_by_path)

    def _on_storage_settled(self) -> None:
        if self._recording_state != "stopping":
            return
        if self._aborting_storage:
            self._aborting_storage = False
            self._recording_state = "stopped"
            if self._cleanup_deferred:
                self._cleanup_deferred = False
                self._cleanup_processor()
            return
        try:
            self._reconcile_disk_frame_write_outcomes()
            self._write_sidecars()
        except Exception as exc:
            logger.exception("Failed to finalize action-sequence sidecars")
            self.error_occurred.emit(self.tr("Ошибка сохранения индекса кадров: {error}").format(error=exc))
        finally:
            self._recording_state = "stopped"
            self.recording_stopped.emit()
            if self._cleanup_deferred:
                self._cleanup_deferred = False
                self._cleanup_processor()
            logger.info("Action-sequence recording finalized")

    def _cleanup_processor(self) -> None:
        if self._image_sequence_processor is not None:
            self._image_sequence_processor.cleanup()
        self._image_sequence_processor = None
        self._current_processor = None

    def _on_storage_failed(self, message: str) -> None:
        if self._recording_state in {"recording", "paused"}:
            self.stop_recording()
            self.error_occurred.emit(self.tr("Ошибка сохранения кадра: {error}").format(error=message))
        elif self._recording_state == "stopping":
            self.error_occurred.emit(self.tr("Ошибка сохранения кадра: {error}").format(error=message))

    def _append_event_payload(self, payload: dict) -> None:
        evidence = self._windows_ui_evidence.get(payload.get("event_id", ""))
        if evidence is not None:
            payload["uia"] = evidence
        self._events.append(payload)

    def _windows_ui_capture_scope(self) -> tuple[tuple | None, dict | None]:
        mode = self.capture_settings.capture_scope_settings.mode
        try:
            if mode == "selected_region":
                rect = qt_logical_rect_to_physical(self._capture_region)
                return (rect.left, rect.top, rect.width, rect.height), None
            context = self._current_capture_frame_metadata()
            target = context.get("capture_target", {})
            if context.get("capture_scope_mode") != mode or target.get("coordinate_space") != "screen_physical_px":
                return None, None
            rect = target["rect"]
            region = tuple(int(rect[key]) for key in ("x", "y", "w", "h"))
            if region[2] <= 0 or region[3] <= 0:
                return None, None
            if mode in {"selected_window", "follow_active_window"}:
                getter = getattr(self._current_processor, "get_last_window_info", None)
                info = getter() if callable(getter) else None
                if (info is None or info.reference.provider != "win32"
                        or info.reference.source_id != target.get("source_id") or not info.process_id):
                    return None, None
                # This is transient input to the Windows UIA leaf, never persisted
                # capture authority or a way to select/recreate a window claim.
                return region, {"hwnd": info.reference.native_id, "process_id": info.process_id}
            if mode in {"selected_monitor", "active_monitor"}:
                return region, None
        except (CaptureBackendError, KeyError, TypeError, ValueError, AttributeError):
            pass
        return None, None

    def _on_windows_ui_observation(self, event_id: str, evidence: dict) -> None:
        # Same-thread updates; the observer rejects late results after close/start.
        for record in self._frame_records:
            if record.get("event_id") == event_id:
                record["uia"] = deepcopy(evidence)
        if self.action_frame_index is not None:
            self.action_frame_index.update_windows_ui(event_id, evidence)

    def _write_sidecars(self) -> None:
        output_dir = Path(self.get_recording_output_dir() or "")
        output_dir.mkdir(parents=True, exist_ok=True)
        events_path = output_dir / "action_events.jsonl"
        frame_index_path = output_dir / "action_frame_index.jsonl"
        manifest_path = output_dir / "manifest.json"

        frame_records = (
            self.action_frame_index.to_dicts()
            if self.action_frame_index is not None
            else list(self._frame_records)
        )
        self._write_jsonl(events_path, self._events)
        self._write_jsonl(frame_index_path, frame_records)
        diagnostics_settings = self.capture_settings.input_diagnostics_settings
        save_stream_diagnostics = bool(
            diagnostics_settings.save_diagnostics_in_manifest
        )
        event_stream_diagnostics = (
            self._event_stream_diagnostics
            or self._collect_event_stream_diagnostics()
        )
        manifest = {
            "schema_version": 1,
            "mode": "action_sequence",
            "recording_strategy": "action_sequence",
            "storage_mode": "automatic",
            "frame_timeline": "action_index",
            "timed_frame_capture": False,
            "action_count": len(
                {event.get("action_id") for event in self._events if event.get("action_id")}
            ),
            "frame_count": self.frame_manager.get_frame_count(),
            "time_reference": "active_capture_elapsed_ms",
            "session_started_at": (
                self._session_started_at or datetime.now(timezone.utc)
            ).isoformat(),
            "session_ended_at": datetime.now(timezone.utc).isoformat(),
            "storage": self.frame_manager.storage_diagnostics(),
            "before_ring_buffer": self._collect_ring_buffer_diagnostics(),
            "capture_scope": self.capture_settings.capture_scope_settings.to_dict(),
            "capture_backend": self._collect_capture_backend_diagnostics(),
            "diagnostics": {
                "event_stream_saved": save_stream_diagnostics,
                "provider_fallback": diagnostics_settings.provider_fallback,
            },
            "artifacts": {
                "action_events": events_path.name,
                "action_frame_index": frame_index_path.name,
            },
        }
        if save_stream_diagnostics:
            manifest["event_stream"] = event_stream_diagnostics

        automation_settings = self.capture_settings.automation_context_settings
        if automation_settings.enabled:
            agent_export_mode = automation_settings.agent_export_mode
            if self.capture_settings.privacy_settings.redaction_enabled:
                agent_export_mode = "redacted"
            automation_context = AutomationContextExporter().export(
                output_dir,
                events=self._events,
                frame_records=frame_records,
                session_manifest=manifest,
                event_stream_diagnostics=(
                    event_stream_diagnostics if save_stream_diagnostics else {}
                ),
                redaction_enabled=(agent_export_mode == "redacted"),
                write_raw_events=automation_settings.write_raw_events,
                write_agent_context=(
                    automation_settings.write_agent_context
                    and agent_export_mode != "disabled"
                ),
                agent_export_mode=agent_export_mode,
            )
            manifest["artifacts"]["automation_context"] = (
                automation_context.to_manifest_ref(output_dir)
            )
        else:
            manifest["automation_context"] = {"enabled": False}
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    @staticmethod
    def _write_jsonl(path: Path, rows: list[dict]) -> None:
        payload = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)
        path.write_text(payload, encoding="utf-8")

    def _region_payload(self, metadata: dict | None = None) -> dict:
        context = self._current_capture_frame_metadata() if metadata is None else metadata
        target = context.get("capture_target", {})
        rect = target.get("rect", {})
        if target.get("coordinate_space") == "screen_physical_px" and rect:
            return {"x": int(rect["x"]), "y": int(rect["y"]),
                    "width": int(rect["w"]), "height": int(rect["h"])}
        region = self._capture_region
        if region is None:
            return {}
        return {
            "x": int(region.x()),
            "y": int(region.y()),
            "width": int(region.width()),
            "height": int(region.height()),
        }

    def _apply_capture_region_to_current_processor(self) -> None:
        if not self._capture_region or not self._current_processor:
            return
        try:
            if hasattr(self._current_processor, "set_capture_region"):
                self._current_processor.set_capture_region(self._capture_region)
        except Exception as exc:
            logger.error("Failed to apply action-sequence capture region: %s", exc)

    def _current_capture_frame_metadata(self) -> dict:
        getter = getattr(self._current_processor, "get_last_frame_context", None)
        if not callable(getter):
            return {}
        payload = getter()
        return dict(payload or {}) if isinstance(payload, dict) else {}

    def _get_project_base_dir(self) -> Optional[str]:
        widget = self.parent()
        while widget:
            canvas_controller = getattr(widget, "canvas_controller", None)
            if canvas_controller:
                path = getattr(canvas_controller, "current_project_file_path", None)
                if path and os.path.exists(path):
                    return os.path.dirname(path)
            widget = widget.parent()
        return None

    def _elapsed_ms(self) -> int:
        return self._clock.elapsed_ms()
