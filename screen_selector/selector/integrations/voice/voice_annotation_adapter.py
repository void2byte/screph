"""Typed voice-session integration for Selector annotations and commands."""

from __future__ import annotations

import logging
import time

from PySide6.QtCore import QEvent, QObject, QPoint, Qt, Signal
from PySide6.QtWidgets import QDialog

from voice_control.session import (
    SessionTerminal,
    VoiceFailureCode,
    VoiceTerminalStatus,
)
from voice_control.utils.widget_positioning import WidgetPositioningHelper
from voice_control.voice_annotation_widget import (
    VoiceAnnotationWidget as FullVoiceAnnotationWidget,
)


from .target_authority import (
    VoiceAnnotationSessionKind, VoiceAnnotationTarget, VoiceDelivery, VoiceRequest,
)


VoiceAnnotationWidget = FullVoiceAnnotationWidget
logger = logging.getLogger(__name__)

_EXPECTED_PROVIDER_FAILURE_CODES = {
    VoiceFailureCode.PROVIDER_UNAVAILABLE,
    VoiceFailureCode.UNSUPPORTED_PROVIDER,
    VoiceFailureCode.UNSUPPORTED_MODE,
}


def _log_voice_terminal_failure(failure, message: str) -> None:
    failure_code = getattr(failure, "code", None)
    log = (
        logger.warning
        if failure_code in _EXPECTED_PROVIDER_FAILURE_CODES
        else logger.error
    )
    log("VA-SEL-037: %s", message)


class VoiceAnnotationHandler(QObject):
    """Route one correlated voice session to one Selector consumer."""

    annotation_updated = Signal(object)
    annotation_cancelled = Signal(object)
    error_occurred = Signal(str, str)
    recognition_error = Signal(str)
    agent_task_ready = Signal(object)
    text_input_ready = Signal(object)
    text_input_cancelled = Signal(object)
    editor_activity_changed = Signal(bool)

    def __init__(
        self,
        main_window_ref,
        settings_manager,
        translation_manager=None,
        q_object_parent=None,
        voice_session_runtime=None,
    ) -> None:
        super().__init__(q_object_parent)
        if voice_session_runtime is None:
            raise ValueError(
                "VoiceAnnotationHandler requires an injected voice session runtime"
            )
        checker = getattr(voice_session_runtime, "is_enabled", None)
        if callable(checker) and not checker():
            raise RuntimeError("Injected voice session runtime is closed")

        self.main_window_ref = main_window_ref
        self.settings_manager = settings_manager
        self.translation_manager = translation_manager
        self.voice_session_runtime = voice_session_runtime
        self.widget = None
        self._request: VoiceRequest | None = None
        self._send_after_terminal = False
        self._starting_request: VoiceRequest | None = None
        self._resetting = False
        self.annotation_update_callback = None
        self._active_voice_session_handle = None
        self._active_voice_session_id: str | None = None
        self._active_session_started_monotonic: float | None = None
        self._commit_after_terminal = False
        self._editor_active = False
        self._recognition_error_reported = False

    def apply_microphone_prewarm_mode(self, _mode: object = None) -> str:
        """Pre-warm is disabled after service cutover; the service owns the mic."""

        return "disabled"

    def prewarm_for_selection(self, *_args) -> bool:
        return False

    def finish_selection_prewarm(self, *_args) -> None:
        return None

    def set_annotation_update_callback(self, callback) -> None:
        self.annotation_update_callback = callback

    def retranslate_ui(self) -> None:
        widget = self.widget
        if widget is None:
            return
        try:
            widget.retranslate_ui()
        except Exception:
            logger.exception("VA-SEL-010: Failed to retranslate voice widget")

    def open_recognition_settings(self):
        """Open the speech-recognition settings owned by the voice widget."""

        return self._ensure_widget().open_settings_dialog()

    def _ensure_widget(self):
        if self.widget is not None:
            return self.widget
        self.widget = FullVoiceAnnotationWidget(
            parent=self.main_window_ref,
            settings_manager=self.settings_manager,
            session_runtime=self.voice_session_runtime,
        )
        # VoiceAnnotationWidget keeps its own dialog for standalone use.  The
        # Selector host owns the canvas-level presentation, so take ownership
        # of this instance's signal without changing the reusable widget.
        self.widget.recognition_error.disconnect(
            self.widget._show_runtime_recognition_error_dialog
        )
        self.widget.recognition_error.connect(self._on_widget_recognition_error)
        started_signal = getattr(self.widget, "voice_session_started", None)
        if callable(getattr(started_signal, "connect", None)):
            started_signal.connect(self._on_voice_session_started)
        self.widget.voice_session_terminal.connect(self._on_voice_session_terminal)
        finalize_signal = getattr(
            self.widget,
            "annotation_finalize_requested",
            None,
        )
        if callable(getattr(finalize_signal, "connect", None)):
            finalize_signal.connect(self._on_annotation_finalize_requested)
        self.widget.annotation_cancelled.connect(self.stop_annotation)
        self.widget.installEventFilter(self)
        return self.widget

    def eventFilter(self, watched, event) -> bool:
        """End dictation to the agent by its own key or Esc: the recording window takes the keyboard from the Canvas."""
        if (watched is self.widget
                and event.type() in (QEvent.Type.ShortcutOverride, QEvent.Type.KeyPress)
                and self._is_agent_task(self._request)
                and (event.key() == Qt.Key.Key_Escape
                     or self.main_window_ref.tools_panel.shortcut_service.matches("canvas.agent.voice_task", event))):
            event.accept()
            if event.type() == QEvent.Type.KeyPress and not event.isAutoRepeat():
                if self._request.review_message and event.key() != Qt.Key.Key_Escape:
                    self.stop_for_review()
                else:
                    self.finalize_annotation()
            return True
        return super().eventFilter(watched, event)

    def _publish_recognition_error(self, message: str) -> None:
        """Publish one Selector-owned recognition error per voice session."""

        normalized = str(message or "").strip()
        if not normalized or self._recognition_error_reported:
            return
        self._recognition_error_reported = True
        self.recognition_error.emit(normalized)

    def _on_widget_recognition_error(self, message: str) -> None:
        self._publish_recognition_error(message)

    def _set_editor_active(self, active: bool) -> None:
        active = bool(active)
        if self._editor_active == active:
            return
        self._editor_active = active
        self.editor_activity_changed.emit(active)

    def _emit_error(
        self,
        code: str,
        detail: str,
        exc: Exception | None = None,
    ) -> None:
        if exc is None:
            logger.error("%s: %s", code, detail)
        else:
            logger.exception("%s: %s", code, detail)
        self.error_occurred.emit(code, detail)

    def _has_correlated_handle(self) -> bool:
        handle = self._active_voice_session_handle
        return bool(
            handle is not None
            and self._active_voice_session_id is not None
            and str(getattr(handle, "session_id", ""))
            == self._active_voice_session_id
        )

    def _on_voice_session_started(self, handle) -> None:
        request = self._request
        if request is None or not self._handle_matches_request(handle, request):
            return
        session_id = str(getattr(handle, "session_id", "") or "")
        if not session_id:
            return
        self._active_voice_session_handle = handle
        self._active_voice_session_id = session_id
        self._commit_after_terminal = False
        if self._active_session_started_monotonic is None:
            self._active_session_started_monotonic = time.monotonic()

    def _reject_if_active(self, requested_kind: str) -> bool:
        if self._active_voice_session_id is None and self._starting_request is None and not self._resetting:
            return False
        logger.warning(
            "VA-SEL-051: %s request rejected while session %s is active",
            requested_kind,
            self._active_voice_session_id,
        )
        return True

    @property
    def current_request(self) -> VoiceRequest | None:
        return self._request

    def _clear_stale_requests(self) -> bool:
        if self._active_voice_session_id is None and self._request is not None:
            dropped = self._discard_current_request()
            self._emit_annotation_cancelled_for_dropped(dropped)
        # Cancellation/activity observers may have acquired a new request.
        return self._request is None and self._active_voice_session_id is None

    @staticmethod
    def _is_agent_task(request: VoiceRequest | None) -> bool:
        return request is not None and request.kind is VoiceAnnotationSessionKind.AGENT_TASK

    def _request_is_current(self) -> bool:
        request = self._request
        if request is not None and request.is_current(self.main_window_ref):
            return True
        self.reset_session_state(reason="voice_target_stale")
        return False

    def _request_can_finish(self) -> bool:
        """Keep recognized words across project changes. Only the original project may receive a send."""
        return self._is_agent_task(self._request) or self._request_is_current()

    def _disconnect_widget_host(self) -> None:
        host = self.widget.parentWidget() if self.widget is not None else None
        if isinstance(host, QDialog):
            try:
                host.finished.disconnect(self._on_widget_host_finished)
            except RuntimeError:
                pass

    @staticmethod
    def _retarget_widget_positioning(widget, target) -> None:
        helper = getattr(widget, "_placement_helper", None)
        if helper is not None:
            helper.set_parent(target)

    def _set_widget_host(self, host_widget=None) -> object:
        widget = self._ensure_widget()
        target = host_widget or self.main_window_ref
        if widget.parentWidget() is target:
            return target
        self._disconnect_widget_host()
        widget.hide()
        widget.setParent(target)
        self._retarget_widget_positioning(widget, target)
        if isinstance(target, QDialog):
            target.finished.connect(self._on_widget_host_finished)
        return target

    def _restore_widget_host(self) -> None:
        self._disconnect_widget_host()
        widget = self.widget
        if widget is not None:
            try:
                widget.hide()
                if widget.parentWidget() is not self.main_window_ref:
                    widget.setParent(self.main_window_ref)
                self._retarget_widget_positioning(widget, self.main_window_ref)
            except RuntimeError:
                self.widget = None

    def _on_widget_host_finished(self, *_args) -> None:
        self.reset_session_state(reason="voice_text_host_closed")

    def _position_and_show_widget(
        self,
        pos: QPoint,
        *,
        host_widget=None,
    ) -> bool:
        widget = self._ensure_widget()
        host = self._set_widget_host(host_widget)
        try:
            local_pos = WidgetPositioningHelper.compute_safe_local_pos(
                pos,
                widget,
                host,
            )
            widget.move(local_pos)
        except Exception:
            logger.exception("VA-SEL-011: Failed to position voice widget")
        try:
            widget.show()
            widget.raise_()
            widget.activateWindow()
            return True
        except Exception as exc:
            self._emit_error("VA-SEL-012", "Failed to show voice widget", exc)
            return False

    def _start_correlated_session(self) -> bool:
        widget = self._ensure_widget()
        self._recognition_error_reported = False
        request = self._request
        if request is None or not request.is_current(self.main_window_ref):
            return False
        try:
            handle = widget.start_voice_session(
                consumer_request_id=self._consumer_request_id(request),
            )
        except Exception as exc:
            self._emit_error("VA-SEL-013", "Failed to start voice session", exc)
            handle = None
        if self._request is not request:
            if handle is not None and self._handle_matches_request(handle, request):
                handle.cancel()
            return False
        if handle is not None and not self._handle_matches_request(handle, request):
            logger.warning("VA-SEL-052: refusing a voice handle owned by another request")
            handle = None
        if handle is None:
            dropped = self._discard_current_request()
            self._emit_annotation_cancelled_for_dropped(dropped)
            if self._request is None:
                widget.reset_voice_session_ui(hide_widget=True)
            return False
        self._active_voice_session_handle = handle
        self._active_voice_session_id = str(handle.session_id)
        self._active_session_started_monotonic = time.monotonic()
        return True

    @staticmethod
    def _consumer_request_id(request: VoiceRequest) -> str:
        return f"selector:{request.kind.value}:{request.request_id}"

    @classmethod
    def _handle_matches_request(cls, handle, request: VoiceRequest) -> bool:
        try:
            return handle.request.consumer_request_id == cls._consumer_request_id(request)
        except AttributeError:
            return False

    def _prepare_request(
        self,
        *,
        request: VoiceRequest,
        pos: QPoint,
        initial_text: str,
        host_widget=None,
    ) -> bool:
        if self._request is not None or self._active_voice_session_id is not None or self._starting_request is not None or self._resetting:
            return False
        self._commit_after_terminal = False
        if not request.is_current(self.main_window_ref):
            return False
        self._request = request
        self._send_after_terminal = False
        self._starting_request = request
        try:
            self._set_editor_active(True)
            if self._request is not request or not request.is_current(self.main_window_ref):
                return False
            widget = self._ensure_widget()
            if self._request is not request:
                return False
            if request.review_message:
                widget.set_message_mode(True)
            try:
                widget.set_voice_session_text(str(initial_text or ""))
            except Exception:
                logger.exception("VA-SEL-010: Failed to initialize voice session text")
            if self._request is not request:
                return False
            if not self._position_and_show_widget(pos, host_widget=host_widget):
                if self._request is request:
                    dropped = self._discard_current_request()
                    self._emit_annotation_cancelled_for_dropped(dropped)
                return False
            if self._request is not request or not self._request_is_current():
                return False
            return self._start_correlated_session()
        finally:
            if self._starting_request is request:
                self._starting_request = None

    def start_annotation(self, target: VoiceAnnotationTarget, pos: QPoint) -> None:
        if not isinstance(target, VoiceAnnotationTarget):
            raise TypeError("Selector annotation requires a frozen target")
        if self._reject_if_active("annotation") or not target.is_current(self.main_window_ref):
            return
        if not self._clear_stale_requests():
            return
        self._prepare_request(
            request=VoiceRequest.create(self.main_window_ref, VoiceAnnotationSessionKind.ANNOTATION, target=target),
            pos=pos, initial_text=target.description,
        )

    def start_agent_task(self, pos: QPoint, *, request: VoiceRequest, host_widget=None) -> bool:
        if request.kind is not VoiceAnnotationSessionKind.AGENT_TASK:
            raise ValueError("agent voice request kind mismatch")
        if self._reject_if_active("command"):
            return False
        if not self._clear_stale_requests():
            return False
        return self._prepare_request(request=request, pos=pos, initial_text="", host_widget=host_widget)

    def start_text_input(self, pos: QPoint, *, request: VoiceRequest,
                         initial_text: str = "", host_widget=None) -> bool:
        if request.kind is not VoiceAnnotationSessionKind.TEXT_INPUT:
            raise ValueError("text voice request kind mismatch")
        if self._reject_if_active("text input"):
            return False
        if not self._clear_stale_requests():
            return False
        return self._prepare_request(request=request, pos=pos, initial_text=initial_text, host_widget=host_widget)

    def _discard_current_request(self) -> VoiceRequest | None:
        request = self._request
        self._request = None
        if request is not None and request.review_message and self.widget is not None:
            self.widget.set_message_mode(False)
        self._set_editor_active(False)
        return request

    def _emit_annotation_cancelled_for_dropped(self, request: VoiceRequest | None) -> None:
        if request is None:
            return
        if request.kind is not VoiceAnnotationSessionKind.ANNOTATION and self._request is None:
            self._restore_widget_host()
        if request.kind is VoiceAnnotationSessionKind.TEXT_INPUT:
            self.text_input_cancelled.emit(request)
        elif request.kind is VoiceAnnotationSessionKind.ANNOTATION:
            self.annotation_cancelled.emit(request)

    def _consume_completed_text(self, text: str, *, send: bool = False) -> None:
        if not self._request_can_finish():
            return
        request = self._request
        delivery = VoiceDelivery(request, text, send=send)
        self._discard_current_request()
        if self._request is None and self.widget is not None:
            self.widget.reset_voice_session_ui(hide_widget=True)
        if self._is_agent_task(request):
            if self._request is None:
                self._restore_widget_host()
            self.agent_task_ready.emit(delivery)
            return
        # Activity/host callbacks can replace the project or target reentrantly.
        if not delivery.is_current(self.main_window_ref):
            self._emit_annotation_cancelled_for_dropped(request)
            return
        if request.kind is VoiceAnnotationSessionKind.TEXT_INPUT:
            if self._request is None:
                self._restore_widget_host()
            if delivery.is_current(self.main_window_ref):
                self.text_input_ready.emit(delivery)
        else:
            self.annotation_updated.emit(delivery)

    def _current_widget_text(self, fallback: str = "") -> str:
        widget = self.widget
        getter = getattr(widget, "get_annotation_text", None)
        if callable(getter):
            try:
                current = str(getter() or "").strip()
            except Exception:
                current = ""
            if current:
                return current
        return str(fallback or "").strip()

    def _consume_or_cancel_text(self, text: str, *, send: bool = False) -> None:
        normalized = str(text or "").strip()
        if normalized:
            self._consume_completed_text(normalized, send=send)
            return
        dropped = self._discard_current_request()
        widget = self.widget
        if self._request is None and widget is not None:
            widget.reset_voice_session_ui(hide_widget=True)
        self._emit_annotation_cancelled_for_dropped(dropped)

    def _on_annotation_finalize_requested(self) -> None:
        if not self._request_can_finish():
            return
        if self._request is None:
            return
        if self._request.review_message:
            # Only the checkmark (or Ctrl+Enter in the editor) asks to send a message.
            if self._has_correlated_handle():
                self._send_after_terminal = True
                self.widget.finish_voice_session()
            else:
                self._consume_or_cancel_text(self._current_widget_text(), send=True)
        elif self._has_correlated_handle():
            self._commit_after_terminal = True
        else:
            self._consume_or_cancel_text(self._current_widget_text())

    def _keep_completed_editor_open(self, text: str) -> None:
        widget = self.widget
        if widget is None:
            return
        keeper = getattr(widget, "keep_voice_session_editor_open", None)
        if callable(keeper):
            keeper(text)
            return
        setter = getattr(widget, "set_voice_session_text", None)
        if callable(setter):
            setter(text)
        widget.show()
        widget.raise_()
        widget.activateWindow()

    def _on_voice_session_terminal(self, event) -> None:
        if not isinstance(event, SessionTerminal):
            return
        actual_session_id = str(event.metadata.session_id)
        if (
            self._active_voice_session_id is None
            or actual_session_id != self._active_voice_session_id
            or self._request is None
            or event.metadata.consumer_request_id != self._consumer_request_id(self._request)
        ):
            logger.warning(
                "VA-SEL-049: Ignoring stale voice terminal: expected=%s actual=%s",
                self._active_voice_session_id,
                actual_session_id,
            )
            return

        if not self._request_can_finish():
            return

        self._active_voice_session_handle = None
        self._active_voice_session_id = None
        self._active_session_started_monotonic = None
        agent_task = self._is_agent_task(self._request)
        review = self._request.review_message
        send = self._send_after_terminal and not self._recognition_error_reported
        self._send_after_terminal = False
        commit_result = self._commit_after_terminal or (agent_task and not review)
        self._commit_after_terminal = False
        final_text = str(event.final_text or "").strip()
        completed = event.status in {
            VoiceTerminalStatus.COMPLETED,
            VoiceTerminalStatus.COMPLETED_EMPTY,
        }
        if completed:
            editor_text = final_text or self._current_widget_text()
            if send and final_text:
                self._consume_or_cancel_text(final_text, send=True)
            elif commit_result or (review and not editor_text):
                self._consume_or_cancel_text(editor_text)
            else:
                self._keep_completed_editor_open(editor_text)
            return
        if agent_task:
            self._consume_or_cancel_text(self._current_widget_text(final_text))
        else:
            dropped = self._discard_current_request()
            if self._request is None and self.widget is not None:
                self.widget.reset_voice_session_ui(hide_widget=True)
            self._emit_annotation_cancelled_for_dropped(dropped)
        if event.status is VoiceTerminalStatus.FAILED:
            failure = getattr(event, "failure", None)
            message = str(
                getattr(failure, "message", "") or "Voice recognition failed"
            )
            self._publish_recognition_error(message)
            _log_voice_terminal_failure(failure, message)

    def _cancel_active_session(self) -> bool:
        if not self._has_correlated_handle():
            return False
        try:
            return bool(self._active_voice_session_handle.cancel())
        except Exception:
            logger.exception("VA-SEL-034: Failed to cancel voice session")
            return False

    def reset_session_state(self, *, reason: str = "", discard: bool = False) -> None:
        """Drop the session; words already recognized for the agent survive unless the user discards them."""
        if self._resetting:
            return
        self._resetting = True
        try:
            self._reset_session_state(reason=reason, discard=discard)
        finally:
            self._resetting = False

    def _reset_session_state(self, *, reason: str, discard: bool) -> None:
        # Admission stays closed through activity observers and cancel dispatch.
        handle = self._active_voice_session_handle
        self._active_voice_session_handle = None
        self._active_voice_session_id = None
        self._active_session_started_monotonic = None
        self._commit_after_terminal = False
        self._recognition_error_reported = False
        self._starting_request = None
        agent_words = self._current_widget_text() if self._is_agent_task(self._request) and not discard else ""
        dropped = self._discard_current_request()
        if handle is not None:
            try:
                handle.cancel()
            except Exception:
                logger.exception("VA-SEL-034: Failed to cancel original voice session")
        if self._request is None:
            if self.widget is not None:
                self.widget.reset_voice_session_ui(hide_widget=True)
            self._restore_widget_host()
        self._emit_annotation_cancelled_for_dropped(dropped)
        if agent_words:
            self.agent_task_ready.emit(VoiceDelivery(dropped, agent_words))
        if reason:
            logger.info("VA-SEL-028: Voice session state reset reason=%s", reason)

    def stop_annotation(self) -> None:
        self.reset_session_state(reason="voice_editor_cancelled", discard=True)

    def is_widget_visible(self) -> bool:
        return self.widget is not None and self.widget.isVisible()

    def has_active_session(self) -> bool:
        return bool(
            self._active_voice_session_id is not None
            or self.is_widget_visible()
        )

    def active_session_age_ms(self) -> int | None:
        if not self.has_active_session():
            return None
        if self._active_session_started_monotonic is None:
            return 0
        return max(
            0,
            int(
                (time.monotonic() - self._active_session_started_monotonic)
                * 1000
            ),
        )

    def get_target_element_id(self) -> str | None:
        request = self._request
        return request.target.ref if request is not None and request.target is not None else None

    def current_session_kind(self) -> str:
        return self._request.kind.value if self._request is not None else ""

    def stop_for_review(self) -> None:
        """End audio only. The same compact editor stays with this request until the person is done."""
        if self._has_correlated_handle():
            self.widget.finish_voice_session()
        elif self._request is not None:
            self._keep_completed_editor_open(self._current_widget_text())

    def finalize_annotation(self) -> bool:
        self._send_after_terminal = False
        if not self._request_can_finish():
            return False
        if self._has_correlated_handle():
            self._commit_after_terminal = True
            try:
                accepted = bool(self._active_voice_session_handle.finish_input())
            except Exception:
                logger.exception("VA-SEL-020: Failed to finish voice input")
                accepted = False
            if not accepted:
                self._commit_after_terminal = False
            return accepted
        if self.widget is None or self._request is None:
            return False
        self._consume_or_cancel_text(self._current_widget_text())
        return True

    def force_finalize_annotation(self) -> bool:
        return self.finalize_annotation()

    def finish_out_of_sight(self) -> None:
        """The window of this recording goes away, possibly for good: its words still have to arrive."""
        if self.finalize_annotation():
            self._restore_widget_host()
        else:
            self.reset_session_state(reason="voice_text_host_closed")

    def set_current_text_in_widget(self, text: str) -> None:
        if self.widget is not None:
            self.widget.set_voice_session_text(text)

    def hide_widget(self) -> None:
        if self.widget is None:
            return
        self.stop_annotation()

    def stop_recording(self) -> None:
        if not self._has_correlated_handle():
            return
        try:
            self._active_voice_session_handle.finish_input()
        except Exception:
            logger.exception("VA-SEL-020: Failed to stop voice input")

    def cleanup_resources(self) -> None:
        self._disconnect_widget_host()
        self.reset_session_state(reason="voice_handler_closed", discard=True)
        if self.widget is not None:
            self.widget.deleteLater()
            self.widget = None
