#!/usr/bin/env python3
"""
Widget for voice annotation of selected screen areas.
Lets you record sound, recognize it and edit the resulting text.
"""

import sys
import json
import logging
import hashlib
import math
import time
import uuid
from typing import Any

from PySide6.QtWidgets import (
    QApplication,
    QWidget,
    QVBoxLayout,
    QSizePolicy,
    QMessageBox,
)
from PySide6.QtGui import QFocusEvent, QShowEvent
from PySide6.QtCore import Qt, QTimer, Signal, QRect

# Import RecognitionWorker from the new file
# Removed: RecognitionWorker is no longer used directly in the widget
from voice_control.voice_annotation_view import VoiceAnnotationView
from voice_control.voice_annotation_model import VoiceAnnotationModel

from voice_control.runtime_settings import (
    VoiceAnnotationRuntimeSettings,
    VoiceRecognizerRuntimeState,
    VoiceStreamingRuntimeSettings,
)
from voice_control.settings_access import get_voice_settings_backend

from voice_control.utils.widget_positioning import WidgetPositioningHelper
from voice_control.utils.focus_handler import FocusHandler
from voice_control.utils.commit_policy import CommitPolicy
from voice_control.utils.visibility_manager import VisibilityManager
from voice_control.utils.streaming_transcript import StreamingTranscriptAccumulator
from voice_control.utils.ui_state_controller import UiStateController
from voice_control.runtime_paths import get_voice_runtime_file
from voice_control.session import (
    AudioLevel,
    PartialTranscript,
    RecognitionFinal,
    SegmentFinal,
    SessionReady,
    SessionStateChanged,
    SessionTerminal,
    StableTranscript,
    VoiceQuickSelectionError,
    VoiceSessionState,
    VoiceTerminalStatus,
    build_provider_quick_selection_state,
    provider_selection_settings_payload,
)
from voice_control.ui.session_event_bridge import VoiceSessionEventBridge

# Logging setup
logger = logging.getLogger(__name__)
_MAX_ERROR_MESSAGE_CHARS = 8192


def _bounded_error_text(value: object) -> str:
    return str(value or "")[:_MAX_ERROR_MESSAGE_CHARS]


def _join_voice_text(*parts: object) -> str:
    return " ".join(
        text
        for part in parts
        if (text := str(part or "").strip())
    )


def _disabled_cloud_recognizer(*_args, **_kwargs):
    raise RuntimeError(
        "Cloud voice providers are disabled until their portable lifecycle "
        "is fully qualified."
    )


# SpeechRecognizer INITIALIZATION NEEDS TO BE FIXED
class VoiceAnnotationWidget(QWidget):
    """
    Widget for voice annotation of selected areas.
    In essence it is now a Controller (or ViewModel) managing VoiceAnnotationView and VoiceAnnotationModel.
    """

    # Signal for sending the finished annotation text
    annotation_ready = Signal(str)
    annotation_cancelled = Signal()
    annotation_finalize_requested = Signal()
    recognition_finished = Signal(str)
    recognition_error = Signal(str)
    recording_state_changed = Signal(bool)
    recognizing_state_changed = Signal(bool)
    error_message_changed = Signal(str)
    voice_session_started = Signal(object)
    voice_session_terminal = Signal(object)

    @staticmethod
    def _resolve_settings_backend(session_runtime, explicit_backend):
        runtime_backend = getattr(session_runtime, "settings_adapter", None)
        if runtime_backend is not None:
            return runtime_backend
        if explicit_backend is not None:
            return explicit_backend
        return get_voice_settings_backend()

    def __init__(
        self,
        parent=None,
        *,
        settings_manager=None,
        session_runtime=None,
    ):
        logger.info("VoiceAnnotationWidget.__init__: Initializing...")
        """
        Initialization of the voice annotation widget.

        Args:
            parent: Parent widget
            settings_manager: Explicit settings backend of the host application. If not
                passed, the registered host backend is used.
        """
        if session_runtime is None:
            raise ValueError(
                "VoiceAnnotationWidget requires the host voice session runtime; "
                "the legacy provider lifecycle is no longer a production entry."
            )
        super().__init__(parent)
        # Instance logger for compatibility with controllers that expect self.logger
        self.logger = logger

        # Flag to avoid showing the credentials notification repeatedly
        self._credentials_notified = False

        self.settings_manager = self._resolve_settings_backend(
            session_runtime,
            settings_manager,
        )
        self._session_runtime = session_runtime
        self._session_handle = None
        self._session_final_text = ""
        self._session_text_prefix = ""
        self._session_rotation_pending = False
        self._session_external_owner = False
        self._session_paused = False
        self._paused_recording_remaining_ms: int | None = None
        self._session_event_bridge = VoiceSessionEventBridge(
            self,
            self._on_session_runtime_event,
        )
        if self.settings_manager is None:
            message = (
                "VoiceAnnotationWidget cannot start without a voice settings backend"
            )
            logger.error(message)
            raise RuntimeError(message)
        # Delegate focus-loss policy management to a separate handler.
        # Settings are read from the same backend as for recognition.
        self.focus_handler = FocusHandler(self, self.settings_manager)
        self.focus_handler.load_settings()
        self.settings_dialog = None  # Initialize the settings dialog
        self.settings_window = None
        self._opening_settings_in_progress = (
            False  # Flag preventing the settings from being opened twice
        )
        self._recognizer_warning_shown = (
            False  # Flag: the missing-recognizer dialog has already been shown
        )
        self._recognizer_load_attempted = False
        self._recognizer_settings_fingerprint: str | None = None

        # Allow the widget to resize vertically
        self.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.MinimumExpanding
        )

        # Create the Model
        self.model = VoiceAnnotationModel(self, settings_manager=self.settings_manager)
        self._load_voice_settings()  # Explicit call to load settings
        self._quick_effective_setting = self._read_quick_mode_setting()
        self._quick_pending_setting: str | None = None

        # Create the View
        self.view = VoiceAnnotationView(self)
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.addWidget(self.view)
        self.setLayout(main_layout)

        self.view.record_button_pressed.connect(self._toggle_recording)
        self.view.pause_button_pressed.connect(self._toggle_recording_pause)
        self.view.quick_mode_changed.connect(self._on_quick_mode_changed)
        self.view.settings_button_clicked.connect(self._on_settings_button_clicked)
        self.recognition_error.connect(self._show_runtime_recognition_error_dialog)

        # Emit recognition_finished only for final non-empty texts
        self.view.text_set.connect(self._on_view_text_set_emit_if_final)
        self.view.done_button_clicked.connect(self._accept_text)
        self.view.close_button_clicked.connect(self._on_close_clicked)
        self.view.text_changed_signal.connect(self._on_view_text_changed)

        # Connect signals from the Model to the View update methods
        self.model.text_changed.connect(self.view.set_current_text)
        self.model.is_recording_changed.connect(self._on_model_is_recording_changed)
        self.model.is_recognizing_changed.connect(self._on_model_is_recognizing_changed)
        self.model.error_message_changed.connect(self._on_model_error_message_changed)
        self.view.set_stream_controls_visible(False)
        self._refresh_quick_selection()

        # Portable session runtime exclusively owns capture/provider lifecycle.
        self.audio_capture = None
        self.streaming_controller = None
        self.recognition_controller = None
        self.recognizer = None
        self._voice_invoked_at: float | None = None

        # Keep the widget within the parent window and correct its position on changes
        try:
            self._placement_helper = WidgetPositioningHelper.install(self)
        except Exception:
            self._placement_helper = None

        # UI state controller and streaming text accumulation
        self.ui_state = UiStateController()
        self._stream_acc = StreamingTranscriptAccumulator()

        # Recording flag
        self.is_recording = False

        # Flag for deferred widget closing
        self._finalize_after_recognition = False
        self._discard_recording_on_stop = False

        # Sound level smoothing is now handled in SoundLevelController

        # Timer that stops recording automatically when the maximum duration is reached
        self.recording_timer = QTimer()
        self.recording_timer.setSingleShot(True)
        self.recording_timer.timeout.connect(self.stop_recording)

        self.temp_wav_file = ""
        if self.audio_capture is not None:
            temp_wav_path = get_voice_runtime_file("temp_recording.wav")
            temp_wav_path.parent.mkdir(parents=True, exist_ok=True)
            self.temp_wav_file = str(temp_wav_path)

        # Call retranslate_ui at the end of initialization
        self.retranslate_ui()

    def _initialize_legacy_runtime_resources(self) -> None:
        """Construct resources only for the explicit compatibility entry."""

        from voice_control.core.recognition_controller import RecognitionController
        from voice_control.microphone.qt_audio_capture import QtAudioCapture
        from voice_control.streaming.voice_streaming_controller import (
            VoiceStreamingController,
        )

        self.audio_capture = QtAudioCapture()
        self.audio_capture.recording_started.connect(
            self._on_actual_audio_recording_started
        )
        self.streaming_controller = VoiceStreamingController(
            audio_capture=self.audio_capture,
            get_recognizer=lambda: self.recognizer,
            view=self.view,
            model=self.model,
        )
        try:
            target_ms = VoiceStreamingRuntimeSettings.load(
                self.settings_manager
            ).target_chunk_ms
            self.streaming_controller.set_target_chunk_ms(target_ms)
        except Exception:
            pass
        events = getattr(self.streaming_controller, "_events", None)
        if events is not None:
            try:
                events.final.connect(self._on_streaming_final_update)
            except Exception:
                pass
        self.recognition_controller = RecognitionController(
            owner_widget=self,
            get_recognizer=lambda: self.recognizer,
            view=self.view,
            model=self.model,
        )
        self.view.stream_start_clicked.connect(
            self.streaming_controller.start_streaming
        )
        self.view.stream_stop_clicked.connect(
            self.streaming_controller.stop_streaming
        )
        self.audio_capture.recording_stopped.connect(self._on_recording_stopped)

    def start_recording_and_show(self):
        """Shows the widget and starts recording if it is not already running."""
        self.show()
        if not self.model.is_recording:
            self._toggle_recording()

    def mark_voice_widget_invoked(self, started_at: float | None = None) -> None:
        """Remembers the moment the user invoked the voice widget."""
        self._voice_invoked_at = (
            float(started_at) if started_at is not None else time.perf_counter()
        )

    def _on_actual_audio_recording_started(self) -> None:
        """Records the delay until the audio stream is actually opened and started."""
        started_at = self._voice_invoked_at
        self._voice_invoked_at = None
        if started_at is None:
            return
        delay = max(0.0, time.perf_counter() - started_at)
        logger.info("Voice recording startup latency: %.3f sec", delay)

    def open_as_window(self, stay_on_top: bool = False):
        self.setParent(None)
        flags = Qt.Window | Qt.WindowTitleHint | Qt.WindowCloseButtonHint
        if stay_on_top:
            flags |= Qt.WindowStaysOnTopHint
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setWindowTitle(self.tr("Голосовая аннотация"))
        self.show()
        try:
            geo = QApplication.primaryScreen().availableGeometry()
            w = max(self.width(), 380)
            h = max(self.height(), 160)
            x = geo.center().x() - w // 2
            y = geo.center().y() - h // 3
            self.setGeometry(QRect(x, y, w, h))
        except Exception:
            pass

    def _on_settings_button_clicked(self):
        # Opening settings must never acquire the microphone. An active session
        # is cancelled instead of being finalized with a partial transcript.
        if self._has_active_session_runtime():
            self._cancel_session_runtime()
            self.open_settings_dialog()
            return
        if self.model.is_recording:
            self.discard_current_recording_result()
            try:
                if (
                    hasattr(self, "streaming_controller")
                    and self.streaming_controller.is_streaming_active()
                ):
                    self.streaming_controller.stop_streaming()
                else:
                    self.stop_recording()
            except Exception:
                logger.exception(
                    "Failed to cancel active voice recording before settings"
                )
        elif self.model.is_recognizing:
            try:
                self.recognition_controller.cancel_recognition(
                    wait_ms=3000,
                    force=False,
                )
            except Exception:
                logger.exception(
                    "Failed to cancel active recognition before settings"
                )
        self.open_settings_dialog()

    def retranslate_ui(self):
        """Updates the interface translations."""
        # Update translations in the view
        if hasattr(self.view, "retranslate_ui"):
            self.view.retranslate_ui()

        # Update translations in the model if needed
        if hasattr(self.model, "retranslate_ui"):
            self.model.retranslate_ui()

    def _is_streaming_mode_selected(self) -> bool:
        """Determines whether streaming mode is selected in the active voice settings."""
        try:
            runtime_state = VoiceRecognizerRuntimeState.load(self.settings_manager)
            logger.debug(
                "_is_streaming_mode_selected: recognizer=%s, yandex_mode=%s, google_mode=%s, vosk_mode=%s",
                runtime_state.recognizer_type,
                runtime_state.yandex_mode,
                runtime_state.google_mode,
                runtime_state.vosk_mode,
            )
            return runtime_state.is_streaming_selected()
        except Exception as e:
            logger.warning(f"_is_streaming_mode_selected: error reading the config: {e}")
            return False

    def _uses_session_runtime(self) -> bool:
        return self._session_runtime is not None

    def _has_active_session_runtime(self) -> bool:
        handle = self._session_handle
        return bool(handle is not None and not handle.state.is_terminal)

    def _has_any_active_voice_session(self) -> bool:
        return bool(
            self._has_active_session_runtime()
            or self.model.is_recording
            or self.model.is_recognizing
        )

    def _read_quick_mode_setting(self) -> str:
        try:
            selection = VoiceRecognizerRuntimeState.load(self.settings_manager)
        except Exception:
            logger.exception("Failed to read voice quick-selection mode")
            return "streaming"
        return {
            "vosk": selection.vosk_mode,
            "yandex": selection.yandex_mode,
            "google": selection.google_mode,
            "openai": selection.openai_mode,
            "chatgpt": "streaming",
        }.get(selection.recognizer_type, "streaming")

    def _quick_selection_availability(self) -> dict[str, dict[str, object]]:
        resolver = getattr(
            self._session_runtime,
            "get_quick_selection_availability",
            None,
        )
        if not callable(resolver):
            reason = self.tr(
                "Portable voice runtime readiness is unavailable in this surface."
            )
            return {
                "batch": {"available": False, "reason": reason},
                "streaming": {"available": False, "reason": reason},
            }
        try:
            return dict(resolver())
        except Exception as exc:
            logger.exception("Failed to resolve voice quick-selection readiness")
            reason = self.tr(
                "Не удалось определить готовность распознавателя: {}"
            ).format(exc)
            return {
                "batch": {"available": False, "reason": reason},
                "streaming": {"available": False, "reason": reason},
            }

    def _build_quick_selection_state(self):
        availability = self._quick_selection_availability()
        selection = VoiceRecognizerRuntimeState.load(self.settings_manager)
        descriptors = tuple(
            getattr(self._session_runtime, "capability_descriptors", ())
        )
        return build_provider_quick_selection_state(
            provider_id=selection.recognizer_type,
            descriptors=descriptors,
            effective_setting=self._quick_effective_setting,
            pending_setting=self._quick_pending_setting,
            availability=availability,
        )

    def _refresh_quick_selection(self) -> None:
        self.view.set_quick_selection_state(
            self._build_quick_selection_state()
        )

    def _on_quick_mode_changed(self, settings_value: str) -> None:
        state = self._build_quick_selection_state()
        active = self._has_any_active_voice_session()
        try:
            selected = state.select(
                settings_value,
                session_active=active,
            )
            updater = getattr(self.settings_manager, "update_settings", None)
            if not callable(updater) or not updater(
                provider_selection_settings_payload(
                    selected.requested_option.provider_id,
                    selected.requested_option.mode
                )
            ):
                raise RuntimeError(
                    "Voice settings backend declined quick selection."
                )
        except (VoiceQuickSelectionError, RuntimeError) as exc:
            logger.warning("Voice quick selection was rejected: %s", exc)
            self._refresh_quick_selection()
            self.view.quick_mode_button.setToolTip(str(exc))
            return

        if active:
            pending = selected.pending_option
            self._quick_pending_setting = (
                pending.settings_value if pending is not None else None
            )
            if self._quick_pending_setting is not None:
                self._finish_session_runtime(
                    rotate_after_mode_change=True,
                )
        else:
            self._quick_effective_setting = (
                selected.effective_option.settings_value
            )
            self._quick_pending_setting = None
            self._load_voice_settings()
        self._refresh_quick_selection()

    def _settle_quick_selection_if_idle(self) -> None:
        if self._has_any_active_voice_session():
            return
        self._quick_effective_setting = self._read_quick_mode_setting()
        self._quick_pending_setting = None
        self._refresh_quick_selection()

    def _start_session_runtime(
        self,
        *,
        consumer_request_id: str | None = None,
        text_prefix: str | None = None,
    ) -> bool:
        if not self._uses_session_runtime():
            return False
        if self._has_active_session_runtime():
            if (consumer_request_id is not None
                    and self._session_handle.request.consumer_request_id != consumer_request_id):
                logger.warning("Voice widget rejected another consumer while its session is active")
                return False
            return True
        runtime = self._session_runtime
        starter = getattr(runtime, "start_session", None)
        if not callable(starter):
            self.model.error_message = self.tr(
                "Новый голосовой runtime не предоставляет start_session()."
            )
            return True
        self._discard_recording_on_stop = False
        self._finalize_after_recognition = False
        self._session_final_text = ""
        self._reset_recording_pause_state()
        if text_prefix is None:
            self._session_text_prefix = str(
                self.model.current_text or ""
            ).strip()
            self._session_rotation_pending = False
        else:
            self._session_text_prefix = str(text_prefix or "").strip()
        self._session_external_owner = bool(
            getattr(runtime, "owns_terminal_result", False)
        )
        self._quick_effective_setting = self._read_quick_mode_setting()
        self._quick_pending_setting = None
        self._refresh_quick_selection()
        self._session_handle = None
        self.model.annotation_emitted_once = False
        self.model.error_message = ""
        try:
            expected_consumer = consumer_request_id or f"voice-widget:{uuid.uuid4().hex}"
            handle = starter(
                consumer_request_id=expected_consumer,
            )
            if handle.request.consumer_request_id != expected_consumer:
                logger.warning("Voice runtime returned a handle owned by another consumer")
                return False
            self._session_handle = handle
            self.voice_session_started.emit(handle)
            self._session_event_bridge.bind(handle)
            return True
        except Exception as exc:
            message = self.tr("Не удалось создать сеанс распознавания: {}").format(exc)
            self.model.error_message = message
            self.recognition_error.emit(message)
            logger.error(
                "Voice session runtime start failed: error_type=%s",
                type(exc).__name__,
            )
            return True

    def _finish_session_runtime(
        self,
        *,
        finalize_after: bool = False,
        rotate_after_mode_change: bool = False,
    ) -> bool:
        if not self._has_active_session_runtime():
            return False
        if finalize_after:
            self._finalize_after_recognition = True
        self._session_rotation_pending = bool(rotate_after_mode_change)
        handle = self._session_handle
        if handle is not None:
            if handle.finish_input():
                self._reset_recording_pause_state()
                if self.recording_timer.isActive():
                    self.recording_timer.stop()
        return True

    def _cancel_session_runtime(self) -> bool:
        if not self._has_active_session_runtime():
            return False
        self._finalize_after_recognition = False
        self._session_rotation_pending = False
        handle = self._session_handle
        if handle is not None:
            if handle.cancel():
                self._reset_recording_pause_state()
                if self.recording_timer.isActive():
                    self.recording_timer.stop()
        return True

    def start_voice_session(
        self,
        *,
        consumer_request_id: str | None = None,
    ):
        """Start the injected session runtime through the public widget API."""

        if not self._uses_session_runtime():
            return None
        if not self._start_session_runtime(
            consumer_request_id=consumer_request_id,
        ):
            return None
        return self._session_handle

    def finish_voice_session(self, *, commit_result: bool = False) -> bool:
        """Finish input without relying on widget-private callbacks."""

        return self._finish_session_runtime(
            finalize_after=commit_result,
        )

    def has_active_voice_session(self) -> bool:
        """Return whether the injected runtime currently owns a live session."""

        return self._has_active_session_runtime()

    def is_voice_session_runtime_enabled(self) -> bool:
        """Expose runtime selection without leaking widget internals."""

        return self._uses_session_runtime()

    def set_message_mode(self, enabled: bool) -> None:
        self.view.set_message_mode(enabled)

    def set_voice_session_text(self, text: str) -> None:
        """Update editable text through the public consumer-facing API."""

        self._set_annotation_text(str(text or ""))

    def keep_voice_session_editor_open(self, text: str) -> bool:
        """Leave a completed voice result visible and editable for its host."""

        self.set_voice_session_text(text)
        self.model.is_recording = False
        self.model.is_recognizing = False
        self._reset_recording_pause_state()
        self.ui_state.ensure_text_visible(self.view, min_height=150)
        self.show()
        self.raise_()
        self.activateWindow()
        editor = self.view.get_text_edit_widget()
        if editor is not None:
            editor.setFocus(Qt.FocusReason.OtherFocusReason)
        return True

    def is_recording_active(self) -> bool:
        """Return presenter recording state without exposing the model."""

        return bool(self.model.is_recording)

    def is_recognizing_active(self) -> bool:
        """Return presenter recognition state without exposing the model."""

        return bool(self.model.is_recognizing)

    def has_recognition_error(self) -> bool:
        """Return whether the presenter currently holds a recognition error."""

        return bool(str(self.model.error_message or "").strip())

    def can_retry_recording_start(self) -> bool:
        """Return whether legacy host retry may attempt another recording start."""

        return not (
            self._opening_settings_in_progress
            or self._recognizer_warning_shown
        )

    def mark_annotation_consumed(self) -> None:
        """Prevent a legacy presenter result from being emitted twice."""

        self.model.annotation_emitted_once = True

    def finish_annotation(self) -> bool:
        """Finish the current presenter flow through a public host API."""

        self._request_annotation_finalize()
        return True

    def apply_recognition_settings(self, recognizer_instance=None) -> bool:
        """Apply host settings without exposing the legacy private callback."""

        self._on_settings_applied(recognizer_instance)
        return True

    def cancel_voice_session(self) -> bool:
        """Cancel the active injected session, if any."""

        return self._cancel_session_runtime()

    def _set_presenter_sound_level(
        self,
        level: int,
        *,
        waveform=None,
    ) -> None:
        setter = getattr(self.view, "set_sound_level", None)
        if callable(setter):
            setter(level)
        if waveform is not None:
            waveform_setter = getattr(self.view, "set_audio_waveform", None)
            if callable(waveform_setter):
                waveform_setter(waveform)

    def _attach_runtime_waveform_buffer(self) -> bool:
        if not self._uses_session_runtime():
            return False
        handle = self._session_handle
        getter = getattr(self._session_runtime, "get_waveform_buffer", None)
        setter = getattr(self.view, "set_audio_ring_buffer", None)
        if handle is None or not callable(getter) or not callable(setter):
            return False
        waveform_buffer = getter(handle.session_id)
        if waveform_buffer is None:
            return False
        setter(waveform_buffer)
        return True

    def _detach_runtime_waveform_buffer(self) -> None:
        if not self._uses_session_runtime():
            return
        setter = getattr(self.view, "set_audio_ring_buffer", None)
        if callable(setter):
            setter(None)

    def _reset_recording_pause_state(self) -> None:
        self._session_paused = False
        self._paused_recording_remaining_ms = None
        setter = getattr(self.view, "set_pause_state", None)
        if callable(setter):
            setter(available=False, paused=False)

    def _set_recording_paused(self, paused: bool) -> None:
        paused = bool(paused)
        if paused:
            self._detach_runtime_waveform_buffer()
            remaining_ms = self.recording_timer.remainingTime()
            self._paused_recording_remaining_ms = (
                remaining_ms if remaining_ms >= 0 else None
            )
            if self.recording_timer.isActive():
                self.recording_timer.stop()
            self._set_presenter_sound_level(0, waveform=())
        else:
            self._attach_runtime_waveform_buffer()
            remaining_ms = self._paused_recording_remaining_ms
            self._paused_recording_remaining_ms = None
            if remaining_ms is None:
                duration_seconds = self.model.max_duration_sec or 300
                remaining_ms = int(duration_seconds) * 1000
            if remaining_ms > 0:
                self.recording_timer.start(remaining_ms)
            else:
                QTimer.singleShot(0, self.stop_recording)
        self._session_paused = paused
        self.view.set_pause_state(available=True, paused=paused)

    def _toggle_recording_pause(self) -> None:
        handle = self._session_handle
        if (
            not self.model.is_recording
            or handle is None
            or handle.state.is_terminal
        ):
            self._reset_recording_pause_state()
            return
        target_paused = not self._session_paused
        action = "pause_input" if target_paused else "resume_input"
        callback = getattr(handle, action, None)
        if not callable(callback):
            self.view.set_pause_state(
                available=True,
                paused=self._session_paused,
            )
            self.view.pause_button.setToolTip(
                self.tr("Текущий голосовой runtime не поддерживает паузу.")
            )
            return
        try:
            changed = bool(callback())
        except Exception:
            logger.exception(
                "Voice recording pause toggle failed: session_id=%s action=%s",
                getattr(handle, "session_id", None),
                action,
            )
            changed = False
        if changed:
            self._set_recording_paused(target_paused)
            return
        self.view.set_pause_state(
            available=True,
            paused=self._session_paused,
        )
        self.view.pause_button.setToolTip(
            self.tr("Не удалось изменить состояние паузы записи.")
        )

    def reset_annotation_state(self, *, hide_widget: bool = True) -> None:
        """Clear public presentation state after a terminal or consumed result."""

        self.model.is_recording = False
        self.model.is_recognizing = False
        self.model.annotation_emitted_once = False
        self.model.current_text = ""
        self.model.error_message = ""
        self._session_final_text = ""
        self._session_text_prefix = ""
        self._session_rotation_pending = False
        self._reset_recording_pause_state()
        self._detach_runtime_waveform_buffer()
        sound_level_setter = getattr(self.view, "set_sound_level", None)
        if callable(sound_level_setter):
            sound_level_setter(0)
        try:
            self.view.clear_text_edit()
            self.view.show_text_edit(False)
        except Exception:
            logger.exception("Failed to reset voice session presentation")
        if hide_widget:
            self.hide()

    def reset_voice_session_ui(self, *, hide_widget: bool = True) -> None:
        """Compatibility alias for session-runtime consumers."""

        self.reset_annotation_state(hide_widget=hide_widget)

    def _on_session_runtime_event(self, event) -> None:
        handle = self._session_handle
        event_session_id = str(
            getattr(getattr(event, "metadata", None), "session_id", "")
            or ""
        )
        expected_session_id = str(
            getattr(handle, "session_id", "")
            or ""
        )
        if (
            not event_session_id
            or not expected_session_id
            or event_session_id != expected_session_id
            or event.metadata.consumer_request_id != handle.request.consumer_request_id
        ):
            logger.warning(
                (
                    "Ignoring stale presenter voice event: "
                    "expected=%s actual=%s"
                ),
                expected_session_id or None,
                event_session_id or None,
            )
            return
        if isinstance(event, SessionStateChanged):
            if event.state is VoiceSessionState.STARTING:
                self.model.error_message = ""
                self._set_presenter_sound_level(0)
            elif event.state is VoiceSessionState.LISTENING:
                self.model.is_recognizing = False
                self.model.is_recording = True
            elif event.state in {
                VoiceSessionState.FINISHING,
                VoiceSessionState.DRAINING,
            }:
                self.model.is_recording = False
                self.model.is_recognizing = True
                self._detach_runtime_waveform_buffer()
                self._set_presenter_sound_level(0)
            elif event.state is VoiceSessionState.CANCELLING:
                self.model.is_recording = False
                self.model.is_recognizing = False
                self._detach_runtime_waveform_buffer()
                self._set_presenter_sound_level(0)
            return

        if isinstance(event, SessionReady):
            self.model.is_recognizing = False
            self.model.is_recording = True
            self._attach_runtime_waveform_buffer()
            self.ui_state.show_input_mode(self.view)
            return

        if isinstance(event, AudioLevel):
            if self._session_paused:
                return
            perceived_level = max(
                math.sqrt(event.rms),
                event.peak * 0.55,
            )
            self._set_presenter_sound_level(
                round(min(1.0, perceived_level) * 100),
                waveform=event.waveform,
            )
            return

        if isinstance(event, (PartialTranscript, StableTranscript, SegmentFinal)):
            self.model.current_text = _join_voice_text(
                self._session_text_prefix,
                event.snapshot.text,
            )
            self.ui_state.ensure_text_visible(self.view, min_height=150)
            return

        if isinstance(event, RecognitionFinal):
            self._session_final_text = event.snapshot.text
            logical_text = _join_voice_text(
                self._session_text_prefix,
                event.snapshot.text,
            )
            self.model.current_text = logical_text
            self.model.error_message = ""
            self.ui_state.ensure_text_visible(self.view, min_height=150)
            if not self._session_rotation_pending:
                self.recognition_finished.emit(logical_text)
            return

        if not isinstance(event, SessionTerminal):
            return

        self.model.is_recording = False
        self.model.is_recognizing = False
        self._detach_runtime_waveform_buffer()
        self._set_presenter_sound_level(0)
        self._session_event_bridge.unbind()
        physical_final_text = str(
            event.final_text or self._session_final_text or ""
        ).strip()
        logical_final_text = _join_voice_text(
            self._session_text_prefix,
            physical_final_text,
        )

        if (
            self._session_rotation_pending
            and event.status
            in {
                VoiceTerminalStatus.COMPLETED,
                VoiceTerminalStatus.COMPLETED_EMPTY,
            }
        ):
            consumer_request_id = str(
                event.metadata.consumer_request_id or ""
            ).strip()
            self._session_rotation_pending = False
            self._session_handle = None
            self._session_final_text = ""
            if logical_final_text:
                self.model.current_text = logical_final_text
                self.ui_state.ensure_text_visible(
                    self.view,
                    min_height=150,
                )
            self._start_session_runtime(
                consumer_request_id=consumer_request_id,
                text_prefix=logical_final_text,
            )
            if self._session_handle is not None:
                return

            fallback_event = SessionTerminal(
                metadata=event.metadata,
                status=(
                    VoiceTerminalStatus.COMPLETED
                    if logical_final_text
                    else VoiceTerminalStatus.COMPLETED_EMPTY
                ),
                final_text=logical_final_text,
                audio_seconds=event.audio_seconds,
            )
            self.voice_session_terminal.emit(fallback_event)
            return

        self._session_rotation_pending = False
        self._quick_effective_setting = self._read_quick_mode_setting()
        self._quick_pending_setting = None
        self._refresh_quick_selection()
        if event.status is VoiceTerminalStatus.FAILED:
            failure_message = (
                event.failure.message
                if event.failure is not None
                else self.tr("Неизвестная ошибка сеанса распознавания")
            )
            self.model.error_message = failure_message
            self.recognition_error.emit(failure_message)
            if self._finalize_after_recognition:
                self._finalize_after_recognition = False
                if not self._session_external_owner:
                    self._finish_failed_recognition_without_emit()
            self.voice_session_terminal.emit(event)
            return
        if event.status is VoiceTerminalStatus.CANCELLED:
            self._finalize_after_recognition = False
            self.voice_session_terminal.emit(event)
            return

        final_text = logical_final_text
        if final_text:
            self.model.current_text = final_text
        if self._finalize_after_recognition:
            self._finalize_after_recognition = False
            if not self._session_external_owner:
                if final_text:
                    self._emit_and_hide()
                else:
                    self._finish_failed_recognition_without_emit()
        logical_event = SessionTerminal(
            metadata=event.metadata,
            status=(
                VoiceTerminalStatus.COMPLETED
                if final_text
                else VoiceTerminalStatus.COMPLETED_EMPTY
            ),
            final_text=final_text,
            audio_seconds=event.audio_seconds,
        )
        self.voice_session_terminal.emit(logical_event)

    def _on_view_text_changed(self, text: str):
        """Handles a text change in the view. Updates the model."""
        logger.debug("Voice annotation text changed: chars=%d", len(text))
        self.model.current_text = text

    def _on_view_text_set_emit_if_final(self, text: str):
        """Passes recognition_finished on only for non-empty final text.
        Avoids emission when the field is cleared (mode=2: copy, clear and hide) and for placeholders.
        """
        try:
            if not text or not text.strip():
                return
            # Emit during active recognition (SDK) or in streaming mode
            if self.model.is_recognizing or self._is_streaming_mode_selected():
                self.recognition_finished.emit(text.strip())
        except Exception:
            pass

    def _on_streaming_final_update(self, texts):
        """Updates the full text of the streaming session and passes it on to the document/info panel."""
        try:
            if not texts:
                return
            full_text = self._stream_acc.update_and_get(texts)
            if not full_text:
                return
            # Display the full text in VA
            self.model.current_text = full_text
            self.ui_state.ensure_text_visible(self.view, min_height=150)
            self.view.set_current_text(full_text)
            # Do not send intermediate results to the document/info panel.
            # They are sent only on explicit completion ("Done" button or forced finalization).
        except Exception:
            pass

    # NEW SLOTS FOR MODEL SIGNALS
    def _on_model_is_recording_changed(self, is_recording: bool):
        logger.debug(
            self.tr("Модель: is_recording изменился на {}").format(is_recording)
        )
        try:
            self.recording_state_changed.emit(bool(is_recording))
        except Exception:
            pass
        self.view._update_record_button_style(is_recording)
        if not is_recording:
            self._reset_recording_pause_state()
            if self.recording_timer.isActive():
                self.recording_timer.stop()
        else:
            self._session_paused = False
            self._paused_recording_remaining_ms = None
            self.view.set_pause_state(available=True, paused=False)
            if self.model.max_duration_sec is None:
                logger.warning(
                    "max_duration_sec is None, attempting to reload settings."
                )
                self._load_voice_settings()

            # Check once more after the loading attempt
            if self.model.max_duration_sec is not None:
                self.recording_timer.start(self.model.max_duration_sec * 1000)
            else:
                logger.error("Failed to load max_duration_sec, using default 300s.")
                self.recording_timer.start(300 * 1000)  # Fallback
        QTimer.singleShot(
            0, self.adjustSize
        )  # Adjust the size after the recording state changes
        QTimer.singleShot(0, self._settle_quick_selection_if_idle)

    def _on_model_is_recognizing_changed(self, is_recognizing: bool):
        logger.debug(
            self.tr("Модель: is_recognizing изменился на {}").format(is_recognizing)
        )
        try:
            self.recognizing_state_changed.emit(bool(is_recognizing))
        except Exception:
            pass
        if is_recognizing:
            if hasattr(self.view, "set_error_state"):
                self.view.set_error_state(False)
            self.ui_state.ensure_text_visible(
                self.view, min_height=150, placeholder=self.tr("Распознавание...")
            )
        QTimer.singleShot(0, self._settle_quick_selection_if_idle)
        # The UI update may be more complex, for example disabling the record button

    def _on_model_error_message_changed(self, error_message: str):
        logger.debug(
            "Voice model error state changed: present=%s chars=%d",
            bool(error_message),
            len(str(error_message or "")),
        )
        try:
            self.error_message_changed.emit(str(error_message or ""))
        except Exception:
            pass
        if error_message:  # If there is an error message
            if hasattr(self.view, "set_error_state"):
                self.view.set_error_state(True)
            if hasattr(self.view, "set_placeholder_text"):
                self.view.set_placeholder_text(
                    self.tr("Ошибка распознавания. Подробности показаны в диалоге и логах.")
                )
            self.view.show_text_edit(True)
            return
        if hasattr(self.view, "set_error_state"):
            self.view.set_error_state(False)
        if hasattr(self.view, "set_placeholder_text"):
            self.view.set_placeholder_text(
                self.tr("Здесь появится распознанный текст...")
            )

    def _load_voice_settings(self):
        """Loading voice annotation settings into the Model."""
        self.model.load_settings()

    def _load_ui_behavior_settings(self) -> None:
        """Loads UI behaviour settings from the common settings backend."""
        try:
            if hasattr(self, "focus_handler") and self.focus_handler:
                self.focus_handler.load_settings()
                return
        except Exception:
            pass
        try:
            value = self.settings_manager.get_setting(
                "ui_behavior.auto_hide_on_focus_loss", True
            )
            self._auto_hide_on_focus_loss = bool(value)
            logger.debug(
                self.tr("Настройка auto_hide_on_focus_loss={}.").format(
                    self._auto_hide_on_focus_loss
                )
            )
            scope_value = self.settings_manager.get_setting(
                "ui_behavior.focus_loss_scope", "screen_selector_only"
            )
            self._focus_loss_scope = str(scope_value)
            logger.debug(
                self.tr("Настройка focus_loss_scope='{}'.").format(
                    self._focus_loss_scope
                )
            )
        except Exception as e:
            logger.warning(
                self.tr(
                    "Не удалось загрузить настройку auto_hide_on_focus_loss: {}"
                ).format(e)
            )
            self._auto_hide_on_focus_loss = True
            self._focus_loss_scope = "screen_selector_only"

    def reload_recognizer(self):
        """Reloads the current recognizer based on the saved settings."""
        logger.info(self.tr("Перезагрузка распознавателя из-за изменения настроек..."))
        self.load_recognizer()

    def _current_recognizer_settings_fingerprint(self) -> str | None:
        try:
            payload = self.settings_manager.get_setting(
                "voice_recognition",
                {},
                expected_type=dict,
            )
            fingerprint_payload = {
                "settings": payload,
                "secret": self._current_recognizer_secret_fingerprint(payload),
            }
            return json.dumps(
                fingerprint_payload,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
                default=str,
            )
        except Exception:
            logger.exception(
                "voice_recognition.live_reload_fingerprint_failed: "
                "cannot read active recognizer settings"
            )
            return None

    @staticmethod
    def _secret_hash(value: str) -> str:
        normalized = str(value or "").strip()
        if not normalized:
            return ""
        return hashlib.sha256(normalized.encode("utf-8")).hexdigest()

    def _current_recognizer_secret_fingerprint(self, payload: Any) -> dict[str, str]:
        try:
            from voice_control.utils.openai_speech import (
                is_openai_transcription_model,
                resolve_litellm_provider_api_key,
                resolve_openai_voice_api_key,
            )

            if not isinstance(payload, dict):
                return {}
            recognizer_type = str(payload.get("recognizer_type") or "").strip().lower()
            if recognizer_type != "openai":
                return {}

            openai_settings = payload.get("openai")
            if not isinstance(openai_settings, dict):
                openai_settings = {}

            model = str(openai_settings.get("model", "") or "").strip()
            custom_llm_provider = str(
                openai_settings.get("custom_llm_provider", "") or ""
            ).strip()
            if is_openai_transcription_model(model):
                resolution = resolve_openai_voice_api_key(
                    use_separate_key=bool(
                        openai_settings.get("use_separate_key", False)
                    ),
                    override_key=str(
                        openai_settings.get("voice_api_key_override", "") or ""
                    ),
                )
                return {
                    "provider": "openai",
                    "source": resolution.source,
                    "key_hash": self._secret_hash(resolution.api_key),
                }

            resolution = resolve_litellm_provider_api_key(
                model_id=model,
                custom_llm_provider=custom_llm_provider,
                override_key=str(openai_settings.get("provider_api_key", "") or ""),
            )
            return {
                "provider": resolution.provider_id,
                "source": resolution.source,
                "key_hash": self._secret_hash(resolution.api_key),
            }
        except Exception:
            logger.exception(
                "voice_recognition.live_reload_secret_fingerprint_failed"
            )
            return {"source": "error", "key_hash": ""}

    def _reload_recognizer_if_settings_changed(self) -> None:
        current = self._current_recognizer_settings_fingerprint()
        if current is None:
            return
        previous = self._recognizer_settings_fingerprint
        if previous is None:
            self._recognizer_settings_fingerprint = current
            return
        if previous == current:
            return
        logger.info(
            "voice_recognition.live_reload: settings changed since recognizer load"
        )
        self.load_recognizer()

    def load_recognizer(self):
        """Loads the recognizer through RecognizerLoader and registers the streaming callbacks."""
        if self._uses_session_runtime():
            raise RuntimeError(
                "Legacy recognizer construction is disabled for the host "
                "voice session runtime."
            )
        from voice_control.recognizer_loader.vosk_loader import (
            load_vosk_recognizer,
        )
        from voice_control.utils.recognizer_loader import RecognizerLoader

        logger.debug(self.tr("Начинаем загрузку распознавателя речи..."))
        self.recognizer = RecognizerLoader.load(
            settings_manager=self.settings_manager,
            model=self.model,
            streaming_controller=self.streaming_controller,
            load_yandex_recognizer_fn=_disabled_cloud_recognizer,
            load_yandex_backend_fn=_disabled_cloud_recognizer,
            load_vosk_fn=load_vosk_recognizer,
            load_openai_fn=_disabled_cloud_recognizer,
            load_google_fn=_disabled_cloud_recognizer,
            yandex_notify_cb=lambda: QTimer.singleShot(
                0, self._yandex_notify_if_needed
            ),
            load_error_cb=lambda message: QTimer.singleShot(
                0, lambda: self._show_recognizer_load_error_dialog(message)
            ),
        )
        self._recognizer_load_attempted = True
        self._recognizer_settings_fingerprint = (
            self._current_recognizer_settings_fingerprint()
        )
        if self.recognizer is not None:
            self._recognizer_warning_shown = False
        try:
            supports_streaming = bool(
                getattr(self.recognizer, "supports_streaming", False)
            )
        except Exception:
            supports_streaming = False
        try:
            if hasattr(self.view, "set_stream_controls_visible"):
                self.view.set_stream_controls_visible(supports_streaming)
        except Exception:
            pass

    def _show_recognizer_settings_prompt(
        self,
        *,
        icon,
        title: str,
        text: str,
        informative_text: str = "",
    ) -> None:
        """Shows a single prompt offering to open the recognition settings."""
        if self._opening_settings_in_progress or self._recognizer_warning_shown:
            return

        self._recognizer_warning_shown = True

        msg_box = QMessageBox(self)
        msg_box.setIcon(icon)
        msg_box.setTextFormat(Qt.TextFormat.PlainText)
        msg_box.setWindowTitle(title)
        msg_box.setText(text)
        if informative_text:
            msg_box.setInformativeText(_bounded_error_text(informative_text))

        open_settings_btn = msg_box.addButton(
            self.tr("Открыть настройки"), QMessageBox.AcceptRole
        )
        msg_box.addButton(QMessageBox.Close)
        msg_box.setDefaultButton(open_settings_btn)

        if self.windowFlags() & Qt.WindowStaysOnTopHint:
            msg_box.setWindowFlags(msg_box.windowFlags() | Qt.WindowStaysOnTopHint)

        from ui_common.non_blocking_dialogs import show_non_blocking_action_message

        show_non_blocking_action_message(
            msg_box, {open_settings_btn: self.open_settings_dialog}
        )

    def _show_recognizer_load_error_dialog(self, error_message: str):
        """Shows the user a detailed recognizer loading error."""
        self._show_recognizer_settings_prompt(
            icon=QMessageBox.Critical,
            title=self.tr("Ошибка загрузки распознавателя"),
            text=self.tr("Не удалось загрузить распознаватель речи."),
            informative_text=error_message,
        )

    def _build_runtime_recognition_error_summary(
        self, error_message: str
    ) -> tuple[str, str]:
        normalized = str(error_message or "").strip().lower()
        if any(
            token in normalized
            for token in ("quota", "billing", "credit", "credits", "balance", "429")
        ):
            return (
                self.tr("OpenAI Speech: исчерпан лимит"),
                self.tr(
                    "OpenAI отклонил запрос распознавания. Проверьте баланс, кредиты и лимиты проекта."
                ),
            )

        return (
            self.tr("Ошибка распознавания речи"),
            self.tr("Во время распознавания речи произошла ошибка."),
        )

    def _show_runtime_recognition_error_dialog(self, error_message: str):
        if self._opening_settings_in_progress:
            return

        normalized_message = str(error_message or "").strip()
        if not normalized_message:
            return

        title, summary = self._build_runtime_recognition_error_summary(
            normalized_message
        )
        msg_box = QMessageBox(self)
        msg_box.setIcon(QMessageBox.Critical)
        msg_box.setTextFormat(Qt.TextFormat.PlainText)
        msg_box.setWindowTitle(title)
        msg_box.setText(summary)
        msg_box.setInformativeText(_bounded_error_text(normalized_message))

        open_settings_btn = msg_box.addButton(
            self.tr("Открыть настройки"), QMessageBox.AcceptRole
        )
        msg_box.addButton(QMessageBox.Close)
        msg_box.setDefaultButton(open_settings_btn)

        if self.windowFlags() & Qt.WindowStaysOnTopHint:
            msg_box.setWindowFlags(msg_box.windowFlags() | Qt.WindowStaysOnTopHint)

        from ui_common.non_blocking_dialogs import show_non_blocking_action_message

        show_non_blocking_action_message(
            msg_box, {open_settings_btn: self.open_settings_dialog}
        )

    def _yandex_notify_if_needed(self, force: bool = False):
        """Bridge for checking Yandex credentials and showing a notification (moved to a separate module)."""
        if self._credentials_notified and not force:
            return
        try:
            from voice_control.ui.yandex_credentials_notifier import (
                check_and_notify as notify_yandex_credentials,
            )

            shown = notify_yandex_credentials(
                self, self.settings_manager, self.open_settings_dialog
            )
            if shown:
                self._credentials_notified = True
        except Exception as e:
            logger.debug(
                self.tr("Проверка Yandex креденшелов не выполнена: {}").format(e)
            )

    def _on_streaming_error(self, message: str):
        try:
            logger.error(self.tr("Ошибка стриминга: {}").format(message))
            self.model.error_message = self.tr("Ошибка стриминга: {}").format(message)
            self.view.show_text_edit(True)
        except Exception:
            pass

    def open_settings_dialog(self):
        logger.debug(self.tr("Открытие окна настроек распознавания речи..."))

        # Prevent a repeated call while the window is opening
        if self._opening_settings_in_progress:
            logger.debug("open_settings_dialog: already in progress, skipping")
            return None

        self._opening_settings_in_progress = True
        # 1. Try to find the main window in case we are embedded in it
        try:
            top = self.window()
            if top is not None:
                # Check the structure of the main window (SpeechRecognitionWindow)
                rec_widget = getattr(top, "recognition_widget", None)
                if rec_widget is not None and hasattr(rec_widget, "tab_widget"):
                    settings_tab = getattr(rec_widget, "settings_tab", None)
                    if settings_tab is not None:
                        # We are in the main window -> just switch the tab
                        idx = rec_widget.tab_widget.indexOf(settings_tab)
                        if idx != -1:
                            rec_widget.tab_widget.setCurrentIndex(idx)

                        top.show()
                        top.activateWindow()
                        top.raise_()
                        self._opening_settings_in_progress = False
                        return top
        except Exception as e:
            logger.debug(f"Failed to switch to the main window settings: {e}")

        # 2. Manage the separate settings window
        # Check whether the window already exists and is valid
        if self.settings_window is not None:
            try:
                # Check whether the C++ object has been deleted
                if not self.settings_window.isVisible():
                    # If hidden, show it
                    self.settings_window.show()

                self.settings_window.activateWindow()
                self.settings_window.raise_()
                self._opening_settings_in_progress = False
                return self.settings_window
            except RuntimeError:
                # The object has been deleted, clear the reference
                self.settings_window = None

        # 3. Create a new window if no existing one was found
        from voice_control.ui.speech_recognition_gui import run_speech_recognition_app

        try:
            # First hide the annotation widget so that it does not interfere with focus
            if self.isVisible():
                self._was_hidden_for_settings = True
                self.hide()

            self.settings_window = run_speech_recognition_app(
                settings_manager=self.settings_manager,
                session_runtime=self._session_runtime,
            )

            # Connect signals to update state when settings change
            if hasattr(self.settings_window, "settings_tab"):
                st = self.settings_window.settings_tab
                # Yandex specific handlers
                if hasattr(st, "yandex_settings_tab"):
                    st.yandex_settings_tab.use_backend_changed.connect(
                        self.reload_recognizer
                    )

                # General settings applied handler
                if hasattr(st, "settings_applied"):
                    self.settings_window.settings_tab.settings_applied.connect(
                        self._on_settings_applied
                    )

            # Important: track the window closing to clear the reference and reload the recognizer
            # SpeechRecognitionWindow inherits from QDialog, use the finished signal
            self.settings_window.finished.connect(self._on_settings_closed)

            # Show the window and EXPLICITLY activate it
            self.settings_window.show()
            self.settings_window.raise_()
            self.settings_window.activateWindow()

            return self.settings_window

        except Exception as e:
            logger.error(
                self.tr("Не удалось открыть окно настроек: {}").format(e), exc_info=True
            )
            self.settings_window = None
            self._opening_settings_in_progress = False  # Reset the flag on error
            return None

    def _on_settings_closed(self):
        """Handler for closing the settings window."""
        logger.info(self.tr("Окно настроек закрыто, перезагружаем распознаватель..."))
        uses_runtime = getattr(self, "_uses_session_runtime", None)
        if callable(uses_runtime) and uses_runtime():
            self._load_voice_settings()
            self._settle_quick_selection_if_idle()
            self.settings_window = None
            self._opening_settings_in_progress = False
            if getattr(self, "_was_hidden_for_settings", False):
                self.show()
                self.activateWindow()
                self._was_hidden_for_settings = False
            return
        warning_was_shown = self._recognizer_warning_shown
        self.load_recognizer()
        self.settings_window = None  # Clear the reference
        self._opening_settings_in_progress = False  # Reset the flag
        self._recognizer_warning_shown = bool(
            warning_was_shown and self.recognizer is None
        )

        if getattr(self, "_was_hidden_for_settings", False):
            self.show()
            self.activateWindow()
            self._was_hidden_for_settings = False

    def _toggle_recording(self):
        """Toggles sound recording."""
        if self._uses_session_runtime():
            if self._has_active_session_runtime():
                self._finish_session_runtime()
            else:
                # A repeated recording belongs to the consumer of the previous
                # session; a new id would detach it from that consumer.
                previous = self._session_handle
                self._start_session_runtime(
                    consumer_request_id=(
                        previous.request.consumer_request_id
                        if previous is not None
                        else None
                    ),
                )
            return
        if not self.model.is_recording:
            self._reload_recognizer_if_settings_changed()
        streaming_selected = self._is_streaming_mode_selected()
        if not self.model.is_recording:
            if streaming_selected:
                # Start a streaming session instead of ordinary recording
                # Reset the accumulated transcript for the new session
                try:
                    self._stream_acc.clear()
                except Exception:
                    pass
                # Make sure a recognizer with streaming support is loaded
                try:
                    if not (
                        self.recognizer
                        and getattr(self.recognizer, "supports_streaming", False)
                    ):
                        self.load_recognizer()
                except Exception:
                    pass
                self.streaming_controller.start_streaming()
            else:
                self.start_recording()
        else:
            if streaming_selected:
                self.streaming_controller.stop_streaming()
            else:
                self.stop_recording()

    def start_recording(self):
        """Start of sound recording."""
        logger.info(
            "VoiceAnnotationWidget.start_recording: Attempting to start recording."
        )
        if self._voice_invoked_at is None:
            self.mark_voice_widget_invoked()
        if self._uses_session_runtime():
            self._start_session_runtime()
            return
        logger.debug(self.tr("Вызван метод start_recording()"))
        self._discard_recording_on_stop = False
        self._reload_recognizer_if_settings_changed()

        # If streaming mode is selected in settings, delegate the stream start and return
        if self._is_streaming_mode_selected():
            try:
                self._stream_acc.clear()
            except Exception:
                pass
            self.streaming_controller.start_streaming()
            return

        # Check credentials again before starting recording, to guarantee that the dialog is shown
        try:
            runtime_state = VoiceRecognizerRuntimeState.load(self.settings_manager)
            if runtime_state.recognizer_type == "yandex":
                prev_flag = self._credentials_notified
                self._yandex_notify_if_needed(force=True)
                if not prev_flag and self._credentials_notified:
                    logger.info(
                        self.tr(
                            "Показано уведомление о недостающих креденшелах Yandex."
                        )
                    )
        except Exception:
            pass

        if self.model.is_recording:  # CHECK ADDED
            logger.warning(
                self.tr(
                    "VoiceAnnotationWidget.start_recording: Попытка начать запись, когда она уже идет. Игнорируется."
                )
            )
            return

        if self.recognizer is None:
            try:
                self.load_recognizer()
            except Exception as e:
                logger.error(
                    self.tr(
                        "Ошибка при загрузке распознавателя перед стартом записи: {}"
                    ).format(e)
                )
            if self.recognizer is None:
                self._check_recognizer_status()
            return

        try:
            self.model.annotation_emitted_once = False

            # Only clear text if no external text was set (e.g., from adapter)
            # This preserves element descriptions while still allowing normal recording flow
            if not self.model.current_text:
                self.view.clear_text_edit()
            self.ui_state.show_input_mode(self.view)

            self.view.setMinimumHeight(40)
            self.view.resize(self.view.width(), 40)

            devices = self.audio_capture.get_available_devices()
            if not devices:
                logger.error(self.tr("Не найдены микрофоны"))
                return

            if self.audio_capture.start_recording():
                self.model.is_recording = True
                try:
                    runnable = getattr(
                        self.audio_capture, "audio_capture_runnable", None
                    )
                    if (
                        runnable
                        and hasattr(runnable, "audio_buffer")
                        and hasattr(self.view, "audio_vis")
                        and hasattr(self.view.audio_vis, "set_ring_buffer")
                    ):
                        self.view.audio_vis.set_ring_buffer(runnable.audio_buffer)
                except Exception:
                    pass

                logger.info(
                    self.tr("Начата запись звука (макс. длительность: {} сек)").format(
                        self.model.max_duration_sec
                    )
                )
            else:
                logger.error(self.tr("Не удалось начать запись"))
        except Exception as e:
            logger.error(self.tr("Ошибка при запуске записи: {}").format(e))

    def discard_current_recording_result(self):
        """Marks the current recording as cancelled so that stopping does not start recognition."""
        self._discard_recording_on_stop = True
        self._finalize_after_recognition = False

    @staticmethod
    def _recorded_audio_payload_size(audio_data: Any) -> int:
        if isinstance(audio_data, tuple):
            payload = audio_data[0] if audio_data else None
        else:
            payload = audio_data
        if payload is None:
            return 0
        try:
            return len(payload)
        except TypeError:
            return 0

    def stop_recording(self, finalize_after: bool = False):
        """Stops sound recording."""
        if self._finish_session_runtime(finalize_after=finalize_after):
            return
        logger.info(
            "VoiceAnnotationWidget.stop_recording: Attempting to stop recording."
        )
        logger.debug(self.tr("Попытка остановить запись..."))
        try:
            if finalize_after:
                self._finalize_after_recognition = True
            if self.recording_timer.isActive():
                self.recording_timer.stop()

            if self.model.is_recording:
                if not self.audio_capture.stop_recording():
                    logger.error(self.tr("audio_capture.stop_recording() не удалось."))
                    self.model.is_recording = False
                    # Force-stop the runnable in case of desynchronization
                try:
                    runnable = getattr(
                        self.audio_capture, "audio_capture_runnable", None
                    )
                    if runnable:
                        try:
                            if hasattr(self.view, "audio_vis") and hasattr(
                                self.view.audio_vis, "set_ring_buffer"
                            ):
                                self.view.audio_vis.set_ring_buffer(None)
                        except Exception:
                            pass
                        runnable.stop()
                        logger.warning(
                            self.tr(
                                "Принудительная остановка runnable из stop_recording."
                            )
                        )
                except Exception:
                    pass
            else:
                logger.debug(
                    self.tr(
                        "Запись не была активна, вызов stop_recording проигнорирован для audio_capture."
                    )
                )
                if not self.view.record_button.isChecked():
                    self.model.is_recording = False
                # Extra safety: if the runnable exists, stop it
                try:
                    runnable = getattr(
                        self.audio_capture, "audio_capture_runnable", None
                    )
                    if runnable:
                        try:
                            if hasattr(self.view, "audio_vis") and hasattr(
                                self.view.audio_vis, "set_ring_buffer"
                            ):
                                self.view.audio_vis.set_ring_buffer(None)
                        except Exception:
                            pass
                        runnable.stop()
                        logger.warning(
                            self.tr(
                                "Принудительная остановка runnable при неактивном флаге записи."
                            )
                        )
                except Exception:
                    pass

        except Exception as e:
            logger.error(
                self.tr("Ошибка при вызове audio_capture.stop_recording: {}").format(e),
                exc_info=True,
            )
            self.model.is_recording = False

        if self.view.record_button.isChecked():
            self.view.record_button.setChecked(False)
            self.model.is_recording = False

    def _update_button_and_animation_on_stop(self):
        """Helper method that updates the button UI and animation on stop."""
        self.view._update_record_button_style(False)
        logger.debug(self.tr("UI кнопки и анимация обновлены после остановки записи."))

    def _on_recording_stopped(self):
        """Handler for the recording-finished signal."""
        logger.info(self.tr("Получен сигнал о завершении записи от audio_capture"))
        self.model.is_recording = False

        try:
            if not self.audio_capture:
                logger.warning(
                    self.tr(
                        "audio_capture отсутствует при обработке завершения записи."
                    )
                )
                return
            audio_data = self.audio_capture.get_recorded_data()
            audio_payload_size = VoiceAnnotationWidget._recorded_audio_payload_size(
                audio_data
            )
            discard_recording = bool(
                getattr(self, "_discard_recording_on_stop", False)
            )
            self._discard_recording_on_stop = False

            if discard_recording:
                logger.info(
                    "Recording stopped as cancelled, recognition is not started."
                )
                self._finalize_after_recognition = False
                return

            if audio_payload_size > 0:
                logger.info(
                    self.tr("Аудиоданные успешно получены из буфера.")
                )
                # If streaming mode is selected, do not start the recognition worker
                is_streaming_mode = self._is_streaming_mode_selected()

                if is_streaming_mode:
                    logger.info(
                        self.tr("Режим Streaming: воркер распознавания не запускается.")
                    )
                    # Show the text field for final stream results
                    self.ui_state.ensure_text_visible(self.view, min_height=150)
                    QApplication.processEvents()
                else:
                    if self.model.auto_recognition_enabled:
                        logger.debug(
                            self.tr(
                                "Автоматическое распознавание включено, запускаем контроллер распознавания."
                            )
                        )
                        self.recognition_controller.recognize_audio_data(audio_data)
                    else:
                        logger.info(self.tr("Автоматическое распознавание выключено."))
                        self.ui_state.ensure_text_visible(self.view, min_height=150)
                        self.model.current_text = self.tr(
                            "Запись завершена. Отредактируйте текст или нажмите 'Готово'."
                        )
                        QApplication.processEvents()
            else:
                logger.info(
                    "Recording stopped without audio data, recognition is not started."
                )
                self._finalize_after_recognition = False

        except Exception as e:
            logger.error(
                self.tr(
                    "Ошибка при обработке аудиоданных в _on_recording_stopped: {}"
                ).format(e),
                exc_info=True,
            )
            self.model.error_message = self.tr("Ошибка обработки аудио: {}").format(e)

    # Sound level smoothing moved to SoundLevelController

    # Removed: recognition through a local thread/worker moved to RecognitionController

    # Removed: recognition result handling moved to RecognitionController

    # Removed: recognition error handling moved to RecognitionController

    def get_annotation_text(self) -> str:
        """
        Returns the annotation text.

        Returns:
            Annotation text
        """
        return self.model.current_text

    def _set_annotation_text(self, text: str):
        """
        Sets the annotation text.

        Args:
            text: Annotation text
        """
        self.model.current_text = text

    def showEvent(self, event: QShowEvent):
        super().showEvent(event)  # Call super() at the beginning
        # Do not reset the state if the text was already set externally (for example, by an adapter)
        if not self.model.current_text:
            self.model.reset_state()

        self.view.text_edit.setPlaceholderText(self.tr("Говорите..."))

        if not self.model.is_recognizing:
            self.view.show_text_edit(False)
            # self.view.setMinimumHeight(40) # managed from view.show_text_edit
            # self.view.resize(self.view.width(), 40) # managed from view.show_text_edit
        else:
            self.view.show_text_edit(True)

        # Reset the annotation-sent flag on every show of the widget,
        # so that a new annotation can be sent if the widget was hidden and shown again.
        self.model.annotation_emitted_once = False
        self.setFocus()  # Set focus on the widget when it is shown
        QTimer.singleShot(0, self.adjustSize)  # Adjust the size after showing
        QTimer.singleShot(
            200, self._check_recognizer_status
        )  # Check the recognizer status after a short delay

    def _check_recognizer_status(self):
        """Checks for a loaded recognizer and notifies the user if there is none."""
        if self._uses_session_runtime():
            return
        # If the dialog has already been shown or settings are opening, skip
        if self._recognizer_warning_shown or self._opening_settings_in_progress:
            logger.debug(
                "_check_recognizer_status: dialog already shown or settings are opening, skipping"
            )
            return

        # If streaming mode is selected, credentials are checked separately
        if self._is_streaming_mode_selected():
            return

        # If the recognizer is loaded, everything is fine
        if self.recognizer is not None:
            return

        if not getattr(self, "_recognizer_load_attempted", False):
            return

        logger.warning(
            "_check_recognizer_status: Recognizer is not loaded. Showing the dialog."
        )

        self._show_recognizer_settings_prompt(
            icon=QMessageBox.Warning,
            title=self.tr("Модель не найдена"),
            text=self.tr(
                "Не удалось инициализировать распознаватель речи. Возможно, модель не выбрана или не загружена или API ключ не указан."
            ),
        )

    def focusOutEvent(self, event: QFocusEvent):
        if self.view.message_mode:
            # Focus can move to the transcript or its checkmark. Neither is permission to send.
            super().focusOutEvent(event)
            return
        try:
            if hasattr(self, "focus_handler") and self.focus_handler:
                self.focus_handler.handle_focus_out(event)
            else:
                super().focusOutEvent(event)
        except Exception:
            super().focusOutEvent(event)

    def _on_settings_applied(self, recognizer_instance):
        """Synchronizes the widget with the applied settings (including streaming mode)."""
        del recognizer_instance
        logger.info(self.tr("Настройки распознавания применены из диалога."))
        self._load_voice_settings()
        uses_runtime = getattr(self, "_uses_session_runtime", None)
        if callable(uses_runtime) and uses_runtime():
            self._settle_quick_selection_if_idle()
            return
        self.load_recognizer()
        if self.recognizer is None:
            raise RuntimeError(
                "Applied recognition settings did not produce a recognizer"
            )
        try:
            target_ms = VoiceStreamingRuntimeSettings.load(
                self.settings_manager
            ).target_chunk_ms
            self.streaming_controller.set_target_chunk_ms(target_ms)
        except Exception:
            logger.exception(
                "Failed to apply streaming chunk size after recognizer reload"
            )

    def set_voice_input_mode_enabled(self, enabled: bool):
        # Enables/disables voice input (for example, to block it while drawing)
        pass

    def reconfigure_voice_session(self) -> bool:
        """Acknowledge idle settings reload for the injected runtime."""

        if self._has_active_session_runtime():
            return False
        self._load_voice_settings()
        self._settle_quick_selection_if_idle()
        return True

    def _accept_text(self) -> None:
        if self.view.message_mode:
            # The host owns delivery and can finish an active session or accept edited text.
            self.annotation_finalize_requested.emit()
        else:
            self._request_annotation_finalize()

    def _request_annotation_finalize(self) -> None:
        """Publish explicit commit intent before finishing voice input."""

        if self.view.message_mode:
            self.finish_voice_session()
            return
        self.annotation_finalize_requested.emit()
        self._finalize_annotation()

    def _finalize_annotation(self):
        logger.debug(self.tr("Завершение аннотации..."))
        if self._finish_session_runtime(finalize_after=True):
            return
        if self.model.is_recording:
            logger.debug(
                self.tr(
                    "Запись активна. Устанавливаем флаг для завершения после распознавания."
                )
            )
            self.stop_recording(finalize_after=True)
        elif self.model.is_recognizing:
            logger.debug(
                self.tr("Распознавание активно. Устанавливаем флаг для завершения.")
            )
            self._finalize_after_recognition = True
        else:
            logger.debug(
                self.tr("Запись и распознавание неактивны. Немедленное завершение.")
            )
            self._emit_and_hide()

    def _emit_and_hide(self):
        if self.model.annotation_emitted_once:
            logger.debug(
                self.tr(
                    "Аннотация уже была отправлена один раз, повторная отправка отменена."
                )
            )
            VisibilityManager.hide_and_release(self)
            return

        text = self.model.current_text.strip()
        mode = VoiceAnnotationRuntimeSettings.load(
            self.settings_manager
        ).recognition_commit_mode

        logger.info(
            "Voice annotation ready: chars=%d commit_mode=%s",
            len(text),
            mode,
        )
        # Delegate the commit policy to a specialized helper
        handled, emit_text = CommitPolicy.apply(self, text, mode)
        if handled:
            return

        # Standard mode: send the text and hide the widget
        if emit_text is not None and emit_text.strip():
            self.annotation_ready.emit(emit_text)
            self.model.annotation_emitted_once = True
        VisibilityManager.hide_and_release(self)
        VisibilityManager.return_focus(self)

        logger.debug(
            self.tr("VoiceAnnotationWidget reset, hidden, and keyboard released.")
        )

    def _finish_failed_recognition_without_emit(self):
        """Closes the widget after a recognition error without sending any text outside."""
        logger.debug(
            self.tr(
                "Распознавание завершилось ошибкой, распознанный текст не отправляется."
            )
        )
        try:
            self.model.annotation_emitted_once = True
        except Exception:
            pass
        VisibilityManager.hide_and_release(self)
        VisibilityManager.return_focus(self)

    def keyPressEvent(self, event):
        if not self.isVisible():  # If the widget is not visible, do not handle key presses
            super().keyPressEvent(event)  # Pass the event on if needed
            return

        if event.key() == Qt.Key.Key_Return or event.key() == Qt.Key.Key_Enter:
            if self.view.message_mode and event.modifiers() & Qt.KeyboardModifier.ControlModifier:
                self._accept_text()
            else:
                self._request_annotation_finalize()
        elif event.key() == Qt.Key.Key_Escape:
            logger.debug(
                self.tr(
                    "Нажата клавиша Escape, закрываем окно аналогично нажатию на крестик."
                )
            )
            self.close()
            event.accept()
        else:
            super().keyPressEvent(event)

    def _on_close_clicked(self):
        try:
            self.model.annotation_emitted_once = True
        except Exception:
            pass
        try:
            self.discard_current_recording_result()
        except Exception:
            pass
        self.close()

    def closeEvent(self, event):
        logger.debug(self.tr("VoiceAnnotationWidget closeEvent"))
        try:
            self.annotation_cancelled.emit()
        except Exception:
            logger.exception(
                self.tr("Не удалось отправить сигнал отмены голосовой аннотации.")
            )
        try:
            self.model.annotation_emitted_once = True
        except Exception:
            pass
        try:
            self.discard_current_recording_result()
        except Exception:
            pass
        try:
            self._cancel_session_runtime()
        except Exception:
            logger.exception("Failed to cancel portable voice session on close")
        if not self._uses_session_runtime():
            try:
                if (
                    hasattr(self, "recognition_controller")
                    and self.recognition_controller is not None
                ):
                    self.recognition_controller.cancel_recognition(
                        wait_ms=3000,
                        force=True,
                    )
            except Exception:
                pass
            # Forcibly stop legacy recording workers.
            try:
                if self._is_streaming_mode_selected() and hasattr(
                    self, "streaming_controller"
                ):
                    self.streaming_controller.stop_streaming()
            except Exception:
                pass
            if self.model.is_recording:
                self.stop_recording()

        super().closeEvent(event)


def run_voice_annotation_window(*, settings_manager, session_runtime):
    app = QApplication.instance()
    created = False
    if app is None:
        app = QApplication(sys.argv)
        created = True
    w = VoiceAnnotationWidget(
        settings_manager=settings_manager,
        session_runtime=session_runtime,
    )
    w.open_as_window()
    if created:
        app.exec()
    return w


if __name__ == "__main__":
    raise SystemExit(
        "Run the host speech-recognition entry point so it can inject the "
        "production voice session runtime."
    )
