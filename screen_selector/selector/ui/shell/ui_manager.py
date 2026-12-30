from __future__ import annotations

from ui_common import notifications

import logging
import time
import weakref
from typing import TYPE_CHECKING, Optional

from PySide6.QtCore import QCoreApplication, QTimer
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QLineEdit, QPlainTextEdit, QTextEdit

from screen_selector.selector.integrations.voice.voice_annotation_adapter import (
    VoiceAnnotationHandler,
)
from screen_selector.selector.integrations.voice.target_authority import (
    VoiceAnnotationSessionKind, VoiceAnnotationTarget, VoiceDelivery, VoiceEditorTarget, VoiceRequest,
)
from ui_common.voice_input import MessageDictation

# VoiceAnnotationWidget is no longer created here directly
# from voice_control.voice_annotation_widget import VoiceAnnotationWidget

if TYPE_CHECKING:
    from screen_selector.selector.main_window import MainWindow

logger = logging.getLogger(__name__)
canvas_logger = logging.getLogger("screen_selector.canvas_runtime")

HIDDEN_VOICE_RECOGNITION_STALE_MS = 10_000
HIDDEN_VOICE_RECOGNITION_LOG_INTERVAL_MS = 1_000


class UIManager:
    def tr(self, text: str) -> str:
        return QCoreApplication.translate("UIManager", text)

    def retranslate_ui(self):
        # Updating the translations of managed components.
        # Delegate the translations of the voice annotation widget to the adapter, if supported.
        try:
            if hasattr(self.voice_annotation_handler, "retranslate_ui"):
                self.voice_annotation_handler.retranslate_ui()
        except Exception:
            pass

    def __init__(
        self,
        main_window_ref: "MainWindow",
        settings_manager: object,
        translation_manager,
        *,
        voice_session_runtime=None,
    ):
        self.translation_manager = translation_manager
        self.main_window_ref = main_window_ref
        self.settings_manager = settings_manager
        self._restore_magnifier_after_voice = False
        self._magnifier_modal_suspension_depth = 0
        self._restore_magnifier_after_modal = False
        self._text_dictation_request = None
        self._agent_request: VoiceRequest | None = None  # the last one, waiting for the recording before it

        self.voice_annotation_handler = VoiceAnnotationHandler(
            main_window_ref=self.main_window_ref,
            settings_manager=self.settings_manager,
            translation_manager=self.translation_manager,
            q_object_parent=self.main_window_ref,
            voice_session_runtime=voice_session_runtime,
        )
        self.voice_annotation_handler.annotation_updated.connect(
            self._on_voice_annotation_handler_updated
        )
        if hasattr(self.voice_annotation_handler, "agent_task_ready"):
            self.voice_annotation_handler.agent_task_ready.connect(
                self._on_agent_voice_task_ready
            )
        self.voice_annotation_handler.text_input_ready.connect(
            self._on_text_dictation_ready
        )
        self.voice_annotation_handler.text_input_cancelled.connect(
            self._on_text_dictation_cancelled
        )
        self.voice_annotation_handler.editor_activity_changed.connect(
            self._on_voice_editor_activity_changed
        )

    def _reset_hidden_voice_recognition_wait_state(self) -> None:
        self._hidden_voice_recognition_wait_started_at = None
        self._hidden_voice_recognition_last_log_at = None

    def _hidden_voice_recognition_age_ms(self) -> int:
        reader = getattr(
            self.voice_annotation_handler,
            "active_session_age_ms",
            None,
        )
        if callable(reader):
            try:
                age_ms = reader()
                if age_ms is not None:
                    return max(0, int(age_ms))
            except Exception:
                logger.exception(
                    "VA-SEL-038: Failed to get the age of the active voice session"
                )

        now = time.monotonic()
        started_at = getattr(
            self,
            "_hidden_voice_recognition_wait_started_at",
            None,
        )
        if started_at is None:
            self._hidden_voice_recognition_wait_started_at = now
            return 0
        return max(0, int((now - started_at) * 1000))

    def _log_hidden_voice_recognition_wait(
        self,
        *,
        target_id: str | None,
        age_ms: int,
    ) -> None:
        now = time.monotonic()
        last_log_at = getattr(
            self,
            "_hidden_voice_recognition_last_log_at",
            None,
        )
        if (
            last_log_at is not None
            and (now - last_log_at) * 1000
            < HIDDEN_VOICE_RECOGNITION_LOG_INTERVAL_MS
        ):
            return
        self._hidden_voice_recognition_last_log_at = now
        logger.info(
            "Hidden voice annotation recognition detected for target %s. "
            "Waiting for it to finish before a new launch: elapsed_ms=%s timeout_ms=%s.",
            target_id,
            age_ms,
            HIDDEN_VOICE_RECOGNITION_STALE_MS,
        )

    def _handle_stale_hidden_voice_recognition(
        self,
        *,
        target_id: str | None,
        age_ms: int,
    ) -> None:
        reason = (
            "VA-SEL-039 stale_hidden_recognition "
            f"target_id={target_id} elapsed_ms={age_ms} "
            f"timeout_ms={HIDDEN_VOICE_RECOGNITION_STALE_MS}"
        )
        logger.error(
            "VA-SEL-039: Hidden voice annotation recognition hung; "
            "forcibly resetting the voice session. target_id=%s elapsed_ms=%s timeout_ms=%s",
            target_id,
            age_ms,
            HIDDEN_VOICE_RECOGNITION_STALE_MS,
        )
        self._text_dictation_request = None
        self.voice_annotation_handler.reset_session_state(reason=reason)
        self._reset_hidden_voice_recognition_wait_state()

        status_text = self.tr(
            "Голосовое распознавание зависло и было сброшено. Запустите аннотацию заново."
        )
        updater = getattr(getattr(self, "main_window_ref", None), "update_status_bar", None)
        if callable(updater):
            updater(status_text)
        try:
            notifications.warning(
                getattr(self, "main_window_ref", None),
                self.tr("Голосовая аннотация"),
                self.tr(
                    "Голосовое распознавание не завершилось за отведенное время и было "
                    "принудительно сброшено.\n\nКод: VA-SEL-039\nЦель: {target_id}"
                ).format(target_id=target_id or "unknown"),
            )
        except Exception:
            logger.exception(
                "VA-SEL-040: Failed to show the warning about hung recognition"
            )

    def auto_finalize_if_pending(self) -> bool:
        """
        Checks whether there is an active voice annotation session and, if so,
        finishes the visible session or waits briefly for a hidden recognition.
        Returns True if an annotation was active and an attempt to finish it was made,
        otherwise False.
        """
        if self.voice_annotation_handler.is_widget_visible():
            self._reset_hidden_voice_recognition_wait_state()
            target_id = self.voice_annotation_handler.get_target_element_id()
            logger.info(
                f"Active voice annotation detected for target {target_id}. Forcing it to finish."
            )
            return self.voice_annotation_handler.force_finalize_annotation()
        runtime = getattr(getattr(self, "main_window_ref", None), "voice_session_runtime", None)
        service = getattr(runtime, "service", None)
        # A cancelled editor may already be cleared while its microphone lease
        # is still draining. Preserve the same bounded wait before starting MAIN.
        if self.voice_annotation_handler.has_active_session() or getattr(service, "active_session_id", None):
            target_id = self.voice_annotation_handler.get_target_element_id()
            age_ms = self._hidden_voice_recognition_age_ms()
            if age_ms >= HIDDEN_VOICE_RECOGNITION_STALE_MS:
                self._handle_stale_hidden_voice_recognition(
                    target_id=target_id,
                    age_ms=age_ms,
                )
                return False
            self._log_hidden_voice_recognition_wait(
                target_id=target_id,
                age_ms=age_ms,
            )
            return True
        self._reset_hidden_voice_recognition_wait_state()
        return False

    def _is_recording_agent_task(self) -> bool:
        return self.voice_annotation_handler.current_session_kind() == VoiceAnnotationSessionKind.AGENT_TASK.value

    def _end_voice_session(self, reason: str) -> None:
        # Words for the agent go to its unsent message, not into the project: let their recognition finish.
        if self._is_recording_agent_task():
            self.voice_annotation_handler.finalize_annotation()
        else:
            self.voice_annotation_handler.reset_session_state(reason=reason)

    def reset_voice_annotation_state(self, *, reason: str = "") -> None:
        self._text_dictation_request = None
        self._end_voice_session(reason)

    def revoke_stale_voice_requests(self) -> None:
        """Revoke A after commit without cancelling an observer's new B request."""
        pending = self._text_dictation_request
        if pending is not None and not pending.is_current(self.main_window_ref):
            self._text_dictation_request = None
        current = self.voice_annotation_handler.current_request
        if current is not None and not current.is_current(self.main_window_ref):
            self._end_voice_session("project_load_accepted")

    def start_voice_annotation(self, preferred_element_id: Optional[str] = None, defer_ms=None):
        panel = self.main_window_ref.info_panel_controller
        try:
            if preferred_element_id:
                target = VoiceAnnotationTarget.from_selection(self.main_window_ref, str(preferred_element_id))
            else:
                selected = next(((kind, identifier) for kind, identifier in (
                    ("feature_match", getattr(panel, "current_selected_match_id", None)),
                    ("element", panel.current_selected_element_id),
                    ("feature", getattr(panel, "current_selected_feature_id", None)),
                ) if identifier), None)
                if selected is None:
                    notifications.information(self.main_window_ref, self.tr("Голосовая аннотация"),
                                             self.tr("Пожалуйста, сначала выберите цель аннотации."))
                    return
                target = VoiceAnnotationTarget.capture(self.main_window_ref, *selected)
        except ValueError:
            logger.warning("selector.voice_target_unavailable")
            return
        if defer_ms is not None:
            QTimer.singleShot(max(0, int(defer_ms)), lambda: self._proceed_with_new_annotation(target))
        else:
            self._proceed_with_new_annotation(target)

    def start_agent_voice_task(self, defer_ms=None):
        """Start dictating a message to the agent; asked again during the recording, end it."""
        if self._is_recording_agent_task():
            if self.voice_annotation_handler.current_request.review_message:
                self.voice_annotation_handler.stop_for_review()
            else:
                self.auto_finalize_if_pending()
            return
        from ui_common.agent_ui_hooks import agent_ui_hooks
        context = agent_ui_hooks().prepare_selector_voice_task(self.main_window_ref)
        self._agent_request = request = VoiceRequest.create(
            self.main_window_ref, VoiceAnnotationSessionKind.AGENT_TASK, consumer_context=context, review_message=True)
        if defer_ms is not None:
            QTimer.singleShot(max(0, int(defer_ms)), lambda: self._proceed_with_agent_voice_task(request))
        else:
            self._proceed_with_agent_voice_task(request)

    def can_dictate(self) -> bool:
        """Whether the chosen recognizer can begin now."""
        from voice_control.runtime_settings import VoiceRecognizerRuntimeState
        from voice_control.session import VoiceSessionMode, provider_settings_value

        runtime = getattr(self.main_window_ref, "voice_session_runtime", None)
        if runtime is None:
            return False
        try:
            selected = VoiceRecognizerRuntimeState.load(self.settings_manager)
            mode = VoiceSessionMode.LIVE if selected.is_streaming_selected() else VoiceSessionMode.BATCH
            provider = provider_settings_value(selected.recognizer_type, mode)
            return bool(runtime.get_quick_selection_availability().get(provider, {}).get("available", False))
        except (ValueError, RuntimeError):
            logger.exception("selector.voice_availability_unknown")
            return False

    def dictate_message(self, dictation: MessageDictation) -> None:
        """Record words for a message field; like words said after the agent key, they outlive the project."""
        self._agent_request = request = VoiceRequest.create(
            self.main_window_ref, VoiceAnnotationSessionKind.AGENT_TASK, consumer_context=dictation,
            review_message=dictation.send_button is not None)
        self._proceed_with_agent_voice_task(request)

    def forget_dictation(self, dictation: MessageDictation) -> None:
        """Do not begin a recording that still waits for the end of the previous one."""
        if self._agent_request is not None and self._agent_request.consumer_context is dictation:
            self._agent_request = None

    def start_text_dictation_for_editor(self, editor) -> bool:
        if isinstance(editor, QLineEdit):
            initial_text = editor.text()
        elif isinstance(editor, (QTextEdit, QPlainTextEdit)):
            initial_text = editor.toPlainText()
        else:
            return False
        if editor.isReadOnly() or not editor.isEnabled() or self._text_dictation_request is not None:
            return False
        context = VoiceEditorTarget(weakref.ref(editor), str(initial_text or ""))
        request = VoiceRequest.create(self.main_window_ref, VoiceAnnotationSessionKind.TEXT_INPUT,
                                      consumer_context=context)
        self._text_dictation_request = request
        self._proceed_with_text_dictation(request, editor.window())
        return self._text_dictation_request is request

    def owns_text_dictation_editor(self, editor) -> bool:
        request = self._text_dictation_request
        return bool(request is not None and request.consumer_context.editor_ref() is editor)

    def _proceed_with_text_dictation(self, request: VoiceRequest, host_widget=None) -> None:
        if self._text_dictation_request is not request:
            return
        if not request.is_current(self.main_window_ref):
            self._text_dictation_request = None
            return
        if self.auto_finalize_if_pending():
            QTimer.singleShot(200, lambda: self._proceed_with_text_dictation(request, host_widget))
            return
        if not self.voice_annotation_handler.start_text_input(
            QCursor.pos(), request=request, initial_text=request.consumer_context.initial_text,
            host_widget=host_widget,
        ) and self._text_dictation_request is request:
            self._text_dictation_request = None

    def _on_text_dictation_ready(self, delivery: VoiceDelivery) -> None:
        if not isinstance(delivery, VoiceDelivery) or delivery.request is not self._text_dictation_request:
            return
        request = delivery.request
        self._text_dictation_request = None
        if not delivery.is_current(self.main_window_ref):
            return
        context = request.consumer_context
        editor = context.editor_ref()
        if editor is None:
            return
        try:
            if editor.isReadOnly() or not editor.isEnabled():
                return
            current = editor.text() if isinstance(editor, QLineEdit) else editor.toPlainText()
            if current != context.initial_text:
                logger.warning("selector.voice_editor_changed")
                return
            if isinstance(editor, QLineEdit):
                editor.setText(delivery.text)
            else:
                editor.setPlainText(delivery.text)
            editor.setFocus()
        except RuntimeError:
            return

    def _on_text_dictation_cancelled(self, request: VoiceRequest) -> None:
        if request is self._text_dictation_request:
            self._text_dictation_request = None

    def _proceed_with_agent_voice_task(self, request: VoiceRequest):
        # Of several requests made while the previous recording was ending only the last one begins.
        if request is not self._agent_request or not request.is_current(self.main_window_ref):
            return
        if self.auto_finalize_if_pending():
            QTimer.singleShot(200, lambda: self._proceed_with_agent_voice_task(request))
            return
        self._agent_request = None
        field = request.consumer_context.field if isinstance(request.consumer_context, MessageDictation) else None
        started = self.voice_annotation_handler.start_agent_task(
            QCursor.pos(), request=request, host_widget=field.window() if field is not None else None)
        if started and field is None and request.is_current(self.main_window_ref):
            self.main_window_ref.update_status_bar(self.tr("Запись голосовой команды..."))

    def _proceed_with_new_annotation(self, target: VoiceAnnotationTarget):
        if not target.is_current(self.main_window_ref):
            return
        if self.auto_finalize_if_pending():
            QTimer.singleShot(200, lambda: self._proceed_with_new_annotation(target))
            return
        self.voice_annotation_handler.start_annotation(target, QCursor.pos())

    def _on_voice_annotation_handler_updated(self, delivery: VoiceDelivery):
        if (not isinstance(delivery, VoiceDelivery)
                or delivery.request.kind is not VoiceAnnotationSessionKind.ANNOTATION
                or not delivery.is_current(self.main_window_ref)):
            return
        target = delivery.request.target
        if target is None:
            return
        self.main_window_ref.canvas_controller.data_manager.require_project_mutation_allowed()
        panel = self.main_window_ref.info_panel_controller
        text = delivery.text.strip()
        if target.kind == "element":
            panel.update_element_main_annotation(target.target_id, text)
        elif target.kind == "feature":
            panel.update_feature_description(target.target_id, text)
        elif target.kind == "feature_match":
            panel.update_feature_match_description(target.target_id, text)
        elif target.kind in {"edge", "image_series_entry", "cv_run"}:
            if not panel.update_annotation_target(target.ref, text):
                return
        else:
            return
        if delivery.is_current(self.main_window_ref):
            self.main_window_ref.update_status_bar(
                self.tr("Голосовая аннотация добавлена к цели {target_id}.").format(target_id=target.target_id)
            )
        self._dispatch_semantic_voice_annotation(delivery)

    def _dispatch_semantic_voice_annotation(self, delivery: VoiceDelivery) -> None:
        if not delivery.is_current(self.main_window_ref):
            return
        target_id = delivery.request.target.ref
        semantic_text = delivery.text.strip()
        if not semantic_text:
            return
        router = getattr(self.main_window_ref, "semantic_command_router", None)
        if router is None:
            logger.warning(
                "selection_semantics.router_missing: semantic voice annotation dispatch skipped"
            )
            return
        dispatcher = getattr(router, "accept_voice_annotation", None)
        if not callable(dispatcher):
            logger.error(
                "selection_semantics.settings_apply_failed: semantic router has no accept_voice_annotation"
            )
            return
        try:
            dispatcher(str(target_id or ""), semantic_text)
        except Exception:
            logger.exception(
                "selection_semantics.apply_failed: voice annotation dispatch failed"
            )

    def _on_agent_voice_task_ready(self, delivery: VoiceDelivery) -> None:
        if (not isinstance(delivery, VoiceDelivery)
                or delivery.request.kind is not VoiceAnnotationSessionKind.AGENT_TASK or not delivery.text.strip()):
            return
        text = delivery.text.strip()
        closing = getattr(self.main_window_ref, "_selector_close_accepted", False)
        try:
            send = delivery.send and not closing and delivery.is_current(self.main_window_ref)
            if isinstance(delivery.request.consumer_context, MessageDictation):
                # The window of the message may outlive this one.
                if not delivery.request.consumer_context.insert(text, send=send) and not closing:
                    notifications.warning(self.main_window_ref, self.tr("Голосовая команда"), self.tr(
                        "Окно, в которое вы диктовали, уже закрыто.\n\nНадиктованный текст:\n{text}").format(text=text))
                return
            if closing:
                return
            if delivery.request.consumer_context is None:
                raise RuntimeError("agent.voice_session_context_missing")
            from ui_common.agent_ui_hooks import agent_ui_hooks
            agent_ui_hooks().stage_selector_voice_task(
                self.main_window_ref, text, voice_context=delivery.request.consumer_context, send=send,
            )
        except Exception as exc:
            logger.exception("agent.voice_dispatch_failed")
            self._show_agent_voice_task_dispatch_error("agent.voice_dispatch_failed", str(exc), text)

    def _show_agent_voice_task_dispatch_error(
        self,
        code: str,
        message: str,
        text: str,
    ) -> None:
        diagnostic_text = f"{code}: {message}"
        logger.error(diagnostic_text)
        updater = getattr(self.main_window_ref, "update_status_bar", None)
        if callable(updater):
            updater(diagnostic_text)
        notifications.warning(
            self.main_window_ref,
            self.tr("Голосовая команда"),
            self.tr(
                "Не удалось открыть окно агента: {error}\n\nНадиктованный текст:\n{text}"
            ).format(error=message, text=text),
        )

    # --- Methods for controlling the magnifier ---
    def _on_voice_editor_activity_changed(self, active: bool) -> None:
        """Route Selector voice activity through the magnifier toggle slot."""

        if active:
            self._restore_magnifier_after_voice = self.is_magnifier_visible()
            if self._restore_magnifier_after_voice:
                self.toggle_magnifier(False, persist=False)
            return

        restore = bool(self._restore_magnifier_after_voice)
        self._restore_magnifier_after_voice = False
        if restore:
            self.toggle_magnifier(True, persist=False)

    def suspend_magnifier_for_modal(self) -> None:
        """Hide the floating magnifier for the lifetime of a modal workflow."""

        depth = int(getattr(self, "_magnifier_modal_suspension_depth", 0) or 0)
        if depth == 0:
            should_restore = self.is_magnifier_visible()
            self._restore_magnifier_after_modal = should_restore
            if should_restore:
                self.toggle_magnifier(False, persist=False)
        self._magnifier_modal_suspension_depth = depth + 1

    def resume_magnifier_after_modal(self) -> None:
        """Restore a magnifier hidden by :meth:`suspend_magnifier_for_modal`."""

        depth = int(getattr(self, "_magnifier_modal_suspension_depth", 0) or 0)
        if depth <= 0:
            return
        depth -= 1
        self._magnifier_modal_suspension_depth = depth
        if depth:
            return
        should_restore = bool(
            getattr(self, "_restore_magnifier_after_modal", False)
        )
        self._restore_magnifier_after_modal = False
        if should_restore:
            self.toggle_magnifier(True, persist=False)

    def _on_magnifier_visibility_changed(self, visible: bool):
        """Slot for handling a change of magnifier visibility. Updates the button in ToolsPanel."""
        if (
            hasattr(self.main_window_ref, "tools_panel")
            and self.main_window_ref.tools_panel
        ):
            self.main_window_ref.tools_panel.set_magnifier_button_checked(visible)
            logger.debug(
                f"UIManager: Magnifier button in ToolsPanel updated to {'checked' if visible else 'unchecked'}"
            )

    def _persist_magnifier_enabled(self, enabled: bool) -> None:
        settings_manager = getattr(self, "settings_manager", None)
        setter = getattr(settings_manager, "set_setting", None)
        if not callable(setter):
            logger.error(
                "Cannot persist magnifier.enabled: settings_manager has no set_setting"
            )
            return
        if not setter("magnifier.enabled", bool(enabled)):
            logger.error("Failed to persist magnifier.enabled=%s", bool(enabled))

    def toggle_magnifier(self, checked: bool, *, persist: bool = True):
        if persist:
            self._persist_magnifier_enabled(bool(checked))

        panel = getattr(self.main_window_ref, "image_inspection_panel", None)
        if panel is None:
            message = self.tr(
                "Панель инспектора изображения недоступна; лупа не может быть открыта."
            )
            logger.error("Cannot open the magnifier because the image inspector panel is unavailable")
            updater = getattr(self.main_window_ref, "update_status_bar", None)
            if callable(updater):
                updater(message)
            self._on_magnifier_visibility_changed(False)
            return

        host = getattr(panel, "magnifier_host", None)
        if checked:
            # Forcibly pass the current image source to the panel.
            # source_image_changed could have been emitted before the panel was created
            # (project autoload at startup), so update explicitly.
            canvas = getattr(self.main_window_ref, "canvas_controller", None)
            current_source = getattr(canvas, "image_source", None) if canvas else None
            canvas_logger.info(
                "Canvas magnifier enabled: controller_available=%s "
                "source_available=%s size=%sx%s source_ref=%s",
                canvas is not None,
                current_source is not None,
                current_source.width if current_source is not None else 0,
                current_source.height if current_source is not None else 0,
                current_source.source_ref if current_source is not None else "",
            )
            if current_source is None:
                message = self.tr(
                    "Лупа недоступна: на холсте нет исходного изображения."
                )
                logger.info("Magnifier unavailable because the canvas has no source image")
                updater = getattr(self.main_window_ref, "update_status_bar", None)
                if callable(updater):
                    updater(message)
                panel.set_magnifier_visible(False)
                self._on_magnifier_visibility_changed(False)
                action = getattr(self.main_window_ref, "magnifier_action", None)
                if action is not None:
                    action.setChecked(False)
                return
            panel.set_source(current_source)

            inspection = getattr(
                self.main_window_ref,
                "_image_inspection_controller",
                None,
            )
            canvas_view = getattr(
                self.main_window_ref, "active_canvas_view", None
            ) or getattr(self.main_window_ref, "canvas_view", None)
            if inspection is not None and canvas_view is not None:
                cursor_widget_pos = canvas_view.mapFromGlobal(QCursor.pos())
                if canvas_view.rect().contains(cursor_widget_pos):
                    inspection.inspect_image_position(
                        canvas_view.map_widget_to_canvas(cursor_widget_pos)
                    )

            # Make magnifier_group visible so the host has a live MagnifierView
            panel.set_magnifier_visible(True)
            # Immediately activate floating follow-cursor mode
            if host is not None:
                host.activate_follow_cursor()
                # If the cursor is outside the image, hide the window until the first hover
                if hasattr(panel, "_probe") and not panel._probe.inside_image:
                    if host._floating_window:
                        logger.info("Cursor outside image on magnifier activate; hiding floating window initially")
                        host._floating_window.hide()
        else:
            canvas_logger.info("Canvas magnifier disabled")
            panel.set_magnifier_visible(False)

        self._on_magnifier_visibility_changed(bool(checked))
        action = getattr(self.main_window_ref, "magnifier_action", None)
        if action is not None and action.isChecked() != bool(checked):
            action.setChecked(bool(checked))


    def is_magnifier_visible(self) -> bool:
        """Checks whether the magnifier is visible."""
        panel = getattr(self.main_window_ref, "image_inspection_panel", None)
        return bool(panel is not None and panel.is_magnifier_enabled())

    def cleanup_resources(self):
        """Cleans up the resources used by UIManager."""
        logger.debug("UIManager: Cleaning up resources...")
        self._restore_magnifier_after_voice = False
        self._magnifier_modal_suspension_depth = 0
        self._restore_magnifier_after_modal = False
        self._text_dictation_request = self._agent_request = None
        request = self.voice_annotation_handler.current_request
        if request is not None and isinstance(request.consumer_context, MessageDictation):
            self.voice_annotation_handler.reset_session_state(reason="selector_closed")
            request.consumer_context.interrupted()
        self.voice_annotation_handler.cleanup_resources()
        try:
            panel = getattr(self.main_window_ref, "image_inspection_panel", None)
            if panel is not None and hasattr(panel, "cleanup"):
                panel.cleanup()
        except Exception:
            logger.exception("Failed to clean up image inspection panel resources")
        logger.debug("UIManager: Resources cleaned up.")
