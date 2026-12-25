"""Open the standard ROI chat after primary annotation, without a second prompt UI."""
from collections import OrderedDict
from dataclasses import dataclass
import logging
import time
from uuid import uuid4

from PySide6.QtCore import QObject, QTimer
from ui_common.agent_ui_hooks import agent_ui_hooks
from .roi_chat import ROIChatTarget

logger = logging.getLogger(__name__)
ENABLED = "cv.autotune.new_regions.enabled"
ASK_PROMPT = "cv.autotune.new_regions.ask_prompt"


@dataclass
class RepeatedMessage:
    """Sent with every new region while enabled; the pinned request of CV tuning is another text."""
    enabled: bool = False
    text: str = ""


def repeated_message(panel) -> RepeatedMessage:
    message = getattr(panel, "new_region_message", None)
    if message is None:
        message = panel.new_region_message = RepeatedMessage()
    return message


def remember_sent_message(panel, text):
    """The text last sent from an ROI chat is the one to repeat; an image alone carries none."""
    from .ui import _normalize_auto_tune_prompt_text
    message, text = repeated_message(panel), _normalize_auto_tune_prompt_text(text)
    if not message.enabled or not text:
        return
    message.text = text
    controls = getattr(panel, "processing_agent_controls", None)
    if controls is not None:
        controls.refresh()


@dataclass
class PendingChat:
    target: object
    element_id: str
    primary_pending: bool
    deadline: float
    message: str
    repeat: bool
    ask: bool


class NewRegionAutoTuneWorkflow(QObject):
    def __init__(self, panel, *, target_factory=ROIChatTarget, open_chat=None,
                 clock=time.monotonic):
        super().__init__(panel)
        self.panel = panel
        self.owner = panel.background_auto_tune
        self.ui_manager = panel.mw.ui_manager
        self.voice_handler = self.ui_manager.voice_annotation_handler
        self.target_factory = target_factory
        self.open_chat = open_chat or self._open_chat
        self.clock = clock
        self.pending = OrderedDict()
        self.closed = False
        self.timer = QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self.pump)
        self.voice_handler.annotation_updated.connect(self.primary_committed)
        self.voice_handler.annotation_cancelled.connect(self.primary_cancelled)
        self.voice_handler.editor_activity_changed.connect(self._schedule)

    @staticmethod
    def _open_chat(panel, **kwargs):
        return agent_ui_hooks().open_cv_workspace(panel, **kwargs)

    @property
    def settings(self):
        from .ui import _settings_manager_for_panel
        return _settings_manager_for_panel(self.panel)

    def capture(self, element_id, name, *, wait_primary):
        del name  # The standard chat resolves the authoritative ROI label.
        if self.closed or not self.settings.get_setting(ENABLED, False):
            return False
        if len(self.pending) >= 12:
            self._report_error(element_id, ValueError(self.tr("Очередь чатов обработки заполнена. Завершите ожидающие аннотации.")))
            return False
        from .ui import _auto_tune_prompt_text, _auto_tune_prompt_mode
        target = None
        try:
            target = self.target_factory(self.panel)
            if target.identity["element_id"] != str(element_id):
                raise ValueError("Created ROI does not match captured chat target")
            ask = bool(self.settings.get_setting(ASK_PROMPT, True))
            repeated = repeated_message(self.panel)
            message = repeated.text if repeated.enabled else ""
            if len(message) > 4000:
                raise ValueError(self.tr("Сократите сообщение для повторения до 4000 символов."))
            if ask and not repeated.enabled and _auto_tune_prompt_mode(self.panel) == "pinned":
                message = _auto_tune_prompt_text(self.panel)  # Only a draft: the person sends it.
        except Exception as exc:
            if target is not None:
                target.close()
            self._report_error(element_id, exc)
            return False
        for key, pending in list(self.pending.items()):
            if pending.element_id == str(element_id):
                self._discard(key)
        self.pending[uuid4().hex] = PendingChat(
            target, str(element_id), bool(wait_primary), self.clock() + 180,
            message, repeated.enabled, ask)
        self.timer.start()
        self._schedule()
        return True

    def primary_committed(self, delivery):
        from screen_selector.selector.integrations.voice.target_authority import VoiceDelivery
        if isinstance(delivery, VoiceDelivery):
            self.primary_cancelled(delivery.request)

    def primary_cancelled(self, request):
        from screen_selector.selector.integrations.voice.target_authority import VoiceRequest
        if (not isinstance(request, VoiceRequest) or not request.is_current(self.panel.mw)
                or request.target is None or request.target.kind != "element"):
            return
        self._primary_finished(request.target.target_id)

    def _primary_finished(self, element_id):
        for pending in self.pending.values():
            if pending.element_id == str(element_id):
                pending.primary_pending = False
        self._schedule()

    def _schedule(self, *_unused):
        if not self.closed:
            QTimer.singleShot(0, self.pump)

    def _voice_busy(self):
        runtime = getattr(self.panel.mw, "voice_session_runtime", None)
        service = getattr(runtime, "service", None)
        return bool(self.voice_handler.has_active_session() or
                    getattr(service, "active_session_id", None))

    def pump(self):
        if self.closed:
            return
        for key, pending in list(self.pending.items()):
            try:
                pending.target.validate()
                if not self.settings.get_setting(ENABLED, False):
                    raise ValueError("Automatic ROI delegation disabled")
                if self.clock() >= pending.deadline:
                    raise ValueError("CV chat admission timed out")
            except Exception as exc:
                self._report_error(pending.element_id, exc)
                self._discard(key)
                continue
            if (pending.primary_pending and self.clock() >= pending.deadline - 179
                    and not self._voice_busy() and not self._voice_ready()):
                pending.primary_pending = False
        if not self.pending:
            self.timer.stop()
            return
        if self._voice_busy() or any(p.primary_pending for p in self.pending.values()):
            return
        key, pending = next(iter(self.pending.items()))
        # Remove before entry: a standard chat may process nested Qt events.
        self.pending.pop(key)
        try:
            pending.target.validate()
            window = self.open_chat(self.panel, roi_target=pending.target,
                                    initial_task=pending.message,
                                    submit_initial_task=pending.repeat or not pending.ask)
            if window is None:
                raise ValueError(self.tr("Чат обработки недоступен. Проверьте настройки агента."))
            # Ownership transfers to the standard chat; closing this queue must
            # not cancel the user's already opened chat or its provider turn.
        except Exception as exc:
            pending.target.close()
            self._report_error(pending.element_id, exc)
        else:
            if pending.ask and not pending.repeat and self._voice_ready():
                try:
                    window.start_roi_dictation()
                except Exception:
                    # The chat and its target remain valid with a text composer.
                    logger.exception("Could not start common ROI chat dictation")
        if not self.pending:
            self.timer.stop()

    def _voice_ready(self):
        runtime = getattr(self.panel.mw, "voice_session_runtime", None)
        if runtime is None:
            return False
        try:
            from voice_control.runtime_settings import VoiceRecognizerRuntimeState
            from voice_control.session import VoiceSessionMode, provider_settings_value
            selected = VoiceRecognizerRuntimeState.load(self.panel.mw.settings_manager)
            mode = VoiceSessionMode.LIVE if selected.is_streaming_selected() else VoiceSessionMode.BATCH
            key = provider_settings_value(selected.recognizer_type, mode)
            return bool(runtime.get_quick_selection_availability().get(key, {}).get("available", False))
        except Exception:
            logger.debug("CV description voice readiness unavailable", exc_info=True)
            return False

    def _report_error(self, element_id, error):
        try:
            self.owner.report_admission_error(element_id, error)
        except Exception:
            logger.exception("Failed to present CV chat admission error")

    def _discard(self, key):
        pending = self.pending.pop(key, None)
        if pending is not None:
            pending.target.close()

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.timer.stop()
        for key in list(self.pending):
            self._discard(key)


def capture_new_region(panel, element_id, name):
    from .ui import _settings_manager_for_panel
    settings = _settings_manager_for_panel(panel)
    if settings is None or not settings.get_setting(ENABLED, False):
        return False
    from ui_common.interaction_policy import is_simplified_mode
    from screen_selector.voice_annotation_settings import voice_annotation_autostart_enabled
    workflow = getattr(panel, "new_region_auto_tune", None)
    if workflow is None:
        workflow = NewRegionAutoTuneWorkflow(panel)
        panel.new_region_auto_tune = workflow
    wait_primary = (not is_simplified_mode(panel.mw.settings_manager) and
                    voice_annotation_autostart_enabled(panel.mw.settings_manager))
    return workflow.capture(element_id, name, wait_primary=wait_primary)
