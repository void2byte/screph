#!/usr/bin/env python3
"""
Widget for voice annotation of selected screen areas.
Lets you record sound, recognize it and edit the resulting text.
"""

import sys
import logging
import math
import time
import uuid

from PySide6.QtWidgets import (
    QApplication,
    QWidget,
    QVBoxLayout,
    QSizePolicy,
    QMessageBox,
)
from PySide6.QtGui import QFocusEvent, QShowEvent
from PySide6.QtCore import Qt, QTimer, Signal, QRect

from voice_control.voice_annotation_view import VoiceAnnotationView
from voice_control.voice_annotation_model import VoiceAnnotationModel

from voice_control.runtime_settings import (
    VoiceAnnotationRuntimeSettings,
    VoiceRecognizerRuntimeState,
)
from voice_control.settings_access import get_voice_settings_backend

from voice_control.utils.widget_positioning import WidgetPositioningHelper
from voice_control.utils.focus_handler import FocusHandler
from voice_control.utils.commit_policy import CommitPolicy
from voice_control.utils.visibility_manager import VisibilityManager
from voice_control.utils.ui_state_controller import UiStateController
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
        if session_runtime is None:
            raise ValueError("VoiceAnnotationWidget requires the host voice session runtime.")
        super().__init__(parent)
        self.logger = logger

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
        self.view.close_button_clicked.connect(self.close)
        self.view.text_changed_signal.connect(self._on_view_text_changed)

        # Connect signals from the Model to the View update methods
        self.model.text_changed.connect(self.view.set_current_text)
        self.model.is_recording_changed.connect(self._on_model_is_recording_changed)
        self.model.is_recognizing_changed.connect(self._on_model_is_recognizing_changed)
        self.model.error_message_changed.connect(self._on_model_error_message_changed)
        self.view.set_stream_controls_visible(False)
        self._refresh_quick_selection()

        self._voice_invoked_at: float | None = None

        # Keep the widget within the parent window and correct its position on changes
        try:
            self._placement_helper = WidgetPositioningHelper.install(self)
        except Exception:
            self._placement_helper = None

        self.ui_state = UiStateController()
        self._finalize_after_recognition = False

        # Timer that stops recording automatically when the maximum duration is reached
        self.recording_timer = QTimer(self)
        self.recording_timer.setSingleShot(True)
        self.recording_timer.timeout.connect(self.stop_recording)

        # Call retranslate_ui at the end of initialization
        self.retranslate_ui()

    def start_recording_and_show(self):
        """Shows the widget and starts recording if it is not already running."""
        self.show()
        if not self.model.is_recording:
            self._toggle_recording()

    def _on_actual_audio_recording_started(self) -> None:
        """Measure startup through delivery of the session readiness event."""
        started_at = self._voice_invoked_at
        self._voice_invoked_at = None
        if started_at is None:
            return
        delay = max(0.0, time.perf_counter() - started_at)
        logger.info("Voice session ready after: %.3f sec", delay)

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
        # Cancel without committing a partial transcript.
        self._cancel_session_runtime()
        self.open_settings_dialog()

    def retranslate_ui(self):
        """Updates the interface translations."""
        self.view.retranslate_ui()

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
            self._voice_invoked_at = time.perf_counter()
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

    def mark_annotation_consumed(self) -> None:
        """Prevent a presenter result from being emitted twice."""

        self.model.annotation_emitted_once = True

    def finish_annotation(self) -> bool:
        """Finish the current presenter flow through a public host API."""

        self._request_annotation_finalize()
        return True

    def apply_recognition_settings(self, recognizer_instance=None) -> bool:
        """Apply host settings for the next session."""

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
            self._on_actual_audio_recording_started()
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

    def _on_model_is_recording_changed(self, is_recording: bool):
        logger.debug("Model is_recording changed to %s", is_recording)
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
        logger.debug("Model is_recognizing changed to %s", is_recognizing)
        try:
            self.recognizing_state_changed.emit(bool(is_recognizing))
        except Exception:
            pass
        if is_recognizing:
            self.view.set_error_state(False)
            self.ui_state.ensure_text_visible(
                self.view, min_height=150, placeholder=self.tr("Распознавание...")
            )
        QTimer.singleShot(0, self._settle_quick_selection_if_idle)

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
        self.view.set_error_state(bool(error_message))
        if error_message:
            self.view.set_placeholder_text(
                self.tr("Ошибка распознавания. Подробности показаны в диалоге и логах.")
            )
            self.view.show_text_edit(True)
            return
        self.view.set_placeholder_text(self.tr("Здесь появится распознанный текст..."))

    def _load_voice_settings(self):
        """Loading voice annotation settings into the Model."""
        self.model.load_settings()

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

    def open_settings_dialog(self):
        logger.debug("Opening speech recognition settings.")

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

            self.settings_window.settings_tab.settings_applied.connect(
                self._on_settings_applied
            )
            self.settings_window.finished.connect(self._on_settings_closed)

            # Show the window and EXPLICITLY activate it
            self.settings_window.show()
            self.settings_window.raise_()
            self.settings_window.activateWindow()

            return self.settings_window

        except Exception as e:
            logger.error("Failed to open speech recognition settings: %s", e, exc_info=True)
            self.settings_window = None
            self._opening_settings_in_progress = False  # Reset the flag on error
            return None

    def _on_settings_closed(self):
        self._load_voice_settings()
        self._settle_quick_selection_if_idle()
        self.settings_window = None
        self._opening_settings_in_progress = False
        if getattr(self, "_was_hidden_for_settings", False):
            self.show()
            self.activateWindow()
            self._was_hidden_for_settings = False

    def _toggle_recording(self):
        """Toggles sound recording."""
        if self._has_active_session_runtime():
            self._finish_session_runtime()
            return
        # A repeated recording belongs to the previous consumer.
        previous = self._session_handle
        self._start_session_runtime(
            consumer_request_id=(
                previous.request.consumer_request_id if previous is not None else None
            ),
        )

    def start_recording(self):
        self._start_session_runtime()

    def stop_recording(self, finalize_after: bool = False):
        self._finish_session_runtime(finalize_after=finalize_after)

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

    def focusOutEvent(self, event: QFocusEvent):
        super().focusOutEvent(event)
        if self.view.message_mode or not self.has_active_voice_session():
            return
        if not self.focus_handler.should_finalize_annotation():
            return

        handle = self._session_handle

        def finish_if_current():
            # A click can close this editor or start another recording before delivery.
            if (
                self._session_handle is handle
                and not handle.state.is_terminal
                and handle.state is not VoiceSessionState.CANCELLING
                and not self._finalize_after_recognition
                and not self.view.message_mode
                and self.isVisible()
            ):
                self.finish_annotation()

        if event.reason() == Qt.FocusReason.MouseFocusReason:
            QTimer.singleShot(120, self, finish_if_current)
        else:
            finish_if_current()

    def _on_settings_applied(self, recognizer_instance):
        """Synchronizes the widget with the applied settings (including streaming mode)."""
        del recognizer_instance
        logger.info("Applied speech recognition settings from the dialog.")
        self._load_voice_settings()
        self._settle_quick_selection_if_idle()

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
        logger.debug("Finishing the annotation.")
        if self._finish_session_runtime(finalize_after=True):
            return
        # The handle may be terminal while its queued result is still in transit.
        if self.model.is_recording or self.model.is_recognizing:
            logger.debug("Waiting for recognition to finish before completing the annotation.")
            self._finalize_after_recognition = True
        else:
            logger.debug("Recording and recognition are idle. Completing the annotation now.")
            self._emit_and_hide()

    def _emit_and_hide(self):
        if self.model.annotation_emitted_once:
            logger.debug("Skipping duplicate annotation submission.")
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

        logger.debug("VoiceAnnotationWidget reset, hidden, and keyboard released.")

    def _finish_failed_recognition_without_emit(self):
        """Closes the widget after a recognition error without sending any text outside."""
        logger.debug("Recognition failed. Skipping transcript submission.")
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
            logger.debug("Escape pressed. Closing the annotation window.")
            self.close()
            event.accept()
        else:
            super().keyPressEvent(event)

    def closeEvent(self, event):
        logger.debug("VoiceAnnotationWidget closeEvent")
        try:
            self.annotation_cancelled.emit()
        except Exception:
            logger.exception("Failed to emit the voice annotation cancellation signal.")
        try:
            self.model.annotation_emitted_once = True
        except Exception:
            pass
        self._finalize_after_recognition = False
        try:
            self._cancel_session_runtime()
        except Exception:
            logger.exception("Failed to cancel portable voice session on close")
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
