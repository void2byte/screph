"""What the agents last did on a frame in one Selector. No second history or image cache."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
import logging
from threading import Event
from weakref import ref

from PySide6.QtCore import QObject, QThreadPool, QTimer, Signal, Slot
from PySide6.QtGui import QImage
from shiboken6 import isValid

from ai_agent.adapters.capture_frame_reads import CaptureFrameRead, frame_refusal_message
from ai_agent.chat.frame_read import AgentPlace
from ai_agent.external.activity import external_agent_activity
from ai_agent.settings_access import AIAgentSettingsAccess
from runtime.agent_hosts.general_stop import general_stop
from screen_selector.capture.application.temporal_source_service import FrameUnavailableError
from screen_selector.capture.domain.temporal_identity import TimelinePlacement
from ui_common.agents_stop import agents_stop_port

from .agent_cv_runs import AgentCVRuns
from .agent_pixels import AgentPixels
from .agent_remarks import FrameRemarks
from .agent_roster import agent_roster, dialogue_key
from .agent_turn import AgentTurn
from .history_frames import locate_frame, seek_to_frame

logger = logging.getLogger(__name__)


def observe_agent_turn(runtime, session_id: str, conversation_id: str, *, continuation: bool) -> AgentTurn | None:
    """Bind the owner at dispatch. A different Selector opened later cannot inherit this turn."""
    window = getattr(runtime, "selector_window", None)
    places = getattr(window, "agent_places", None)
    if places is None or not isValid(places):
        return None
    capture = runtime.action_router.adapters.get("capture")
    if capture is None or capture.capture_widget is not window.screen_capture_widget:
        return None
    key = dialogue_key(session_id, conversation_id)
    publish = places.begin_turn(key, continuation=continuation)
    return AgentTurn(session_id, key, places, publish) if publish is not None else None


class AgentPlaces(QObject):
    changed = Signal()
    comparison_changed = Signal()
    pixels_changed = Signal()
    remark_sent = Signal(object, object)  # the step and the exact spots attached by the person
    reset = Signal()

    def __init__(self, window):
        super().__init__(window)
        self._window = window
        self._settings = AIAgentSettingsAccess(window.settings_manager)
        self._latest: dict[str, AgentPlace] = {}
        self._last_seek: AgentPlace | None = None
        self._pixels = AgentPixels(self)
        self._remarks = FrameRemarks(self, window, self._pixels)
        self._pixels.changed.connect(self.pixels_changed)
        self._runs = AgentCVRuns(self, window)
        self._runs.finished.connect(self._finish_run)
        self._runs.editor_changed.connect(self._editor_changed)
        self._epochs: dict[str, object] = {}
        self._snapshot = None
        self._poll = QTimer(self)
        self._poll.setInterval(15)
        self._poll.timeout.connect(self._receive_snapshot)
        self._roster = agent_roster()
        self._conversation = None
        self._roster.changed.connect(self._prune)
        self._roster.display_mode_changed.connect(self.apply_settings)
        window.project_undo_service.history_replaced.connect(self._clear)
        manager = window.screen_capture_widget.controller.model.frame_manager
        manager.timeline_revision_changed.connect(self._timeline_changed)
        manager.current_frame_changed.connect(self._playhead_changed)
        agents_stop_port().changed.connect(self.apply_settings)
        external_agent_activity().access_changed.connect(self.apply_settings)
        self.apply_settings()

    @Slot()
    def _timeline_changed(self):
        self._last_seek = None
        self.changed.emit()  # a pinned frame can outlive the last turn

    @Slot()
    def _playhead_changed(self):
        # Moving away and then back is still a new choice by the person.
        if self._last_seek is not None:
            self._last_seek = None
            self.changed.emit()

    @Slot()
    def apply_settings(self):
        settings = self._settings.load()
        visible = not general_stop().active() and settings.action_display_mode != "quiet"
        allowed = {kind for kind, enabled in (("screph", settings.enabled),
                                              ("agent", settings.connected_agents_enabled)) if enabled and visible}
        revoked = self._epochs.keys() - allowed
        for kind in allowed:
            self._epochs.setdefault(kind, object())
        if revoked:
            for kind in revoked:
                del self._epochs[kind]
            self._latest = {key: p for key, p in self._latest.items() if key.partition(":")[0] in allowed}
            if self._last_seek and self._last_seek.agent_key not in self._latest:
                self._last_seek = None
            self._reset_view()

    @Slot()
    def _clear(self):
        self._epochs = {kind: object() for kind in self._epochs}
        self._runs.clear()
        self._last_seek = None
        self._latest.clear()
        self._reset_view()

    def _reset_view(self):
        self.cancel_snapshot()
        self._remarks.clear()
        self._pixels.clear()
        self.reset.emit()
        self.changed.emit()

    @Slot()
    def _prune(self):
        visible = {row.key for row in self._roster.rows}
        self._pixels.prune(visible)
        removed = self._latest.keys() - visible
        if removed:
            for key in removed:
                del self._latest[key]
            if self._last_seek and self._last_seek.agent_key in removed:
                self._last_seek = None
            self.changed.emit()

    def places(self) -> tuple[AgentPlace, ...]:
        return tuple(sorted(self._latest.values(), key=lambda place: place.sequence, reverse=True))

    def current(self, key: str) -> AgentPlace | None:
        return self._latest.get(key)

    def can_display(self, key: str) -> bool:
        return key.partition(":")[0] in self._epochs

    def present(self, key: str) -> bool:
        return self.can_display(key) and any(row.key == key for row in self._roster.rows)

    def companion_conversation(self):
        if self._conversation is None:
            from .agent_conversation import CompanionConversation

            self._conversation = CompanionConversation(self, self._roster)
        return self._conversation

    def companion_agent(self, view):
        """For the character above the Canvas: the agent it stands for."""
        from .companion_agent import CompanionAgent

        return CompanionAgent(self, view)

    @property
    def workspace(self):
        """The window «Агенты» of this Selector, None before it is opened for the first time."""
        return getattr(self._window, "ai_agent_workspace", None)

    def can_remark(self, place: AgentPlace) -> tuple[bool, str]:
        return self._remarks.available(place)

    def compose_remark(self, place: AgentPlace, spots) -> tuple[bool, str]:
        return self._remarks.compose(place, tuple(spots))

    def begin_turn(self, key: str, *, continuation: bool) -> Callable[[AgentPlace], None] | None:
        self.apply_settings()
        kind = key.partition(":")[0]
        epoch = self._epochs.get(kind)
        if epoch is None:
            return None
        if not continuation and self._latest.pop(key, None) is not None:
            if self._last_seek and self._last_seek.agent_key == key:
                self._last_seek = None
            self.changed.emit()
        owner = ref(self)

        def publish(place: AgentPlace, *, draft=None):
            projection = owner()
            if projection is not None and isValid(projection) and epoch is projection._epochs.get(kind):
                projection._record(key, place, draft=draft)

        return publish

    def _record(self, key: str, place: AgentPlace, *, draft=None):
        previous = self._latest.get(key)
        if (place.kind not in {"capture.seek_frame", "image_edit.apply_operation"}
                and place.target is not None and place.finished_at is not None):
            # The roster may have lost the dialogue, or a new turn cleared its old read.
            if previous is None or previous.operation_id != place.operation_id:
                return
        if previous is not None:
            if place.sequence < previous.sequence:
                return
            if place.operation_id == previous.operation_id and previous.phase not in {"running", "proposed"}:
                return
        place = replace(place, agent_key=key)
        if draft is not None:
            place = self._pixels.draft(place, *draft)
        self._latest[key] = place
        if place.kind == "capture.seek_frame" and place.phase == "done":
            self._last_seek = self._latest[key] if place.origin is not None else None
        self.changed.emit()

    def locate(self, target: TimelinePlacement) -> tuple[int | None, str]:
        return locate_frame(self._window.screen_capture_widget, target.to_dict())

    def visit_frame(self, target: TimelinePlacement) -> tuple[bool, str]:
        """A user-requested frame exchange, independent of the agent's own seek history."""
        index, reason = self.locate(target)
        if index is None:
            return False, reason
        return seek_to_frame(self._window.screen_capture_widget, index)

    def seek_origin(self, key: str, current: TimelinePlacement) -> TimelinePlacement:
        """Consecutive moves in this dialogue keep the frame the person was on."""
        last = self._last_seek
        if last is not None and last.agent_key == key and last.target == current:
            return last.origin
        return current

    def _return_index(self, place: AgentPlace) -> tuple[int | None, str]:
        if (place.kind != "capture.seek_frame" or place.phase != "done" or place.origin is None
                or place.target is None or self._latest.get(place.agent_key) != place):
            return None, self.tr("Этот переход уже недоступен.")
        origin, reason = self.locate(place.origin)
        if origin is None:
            return None, reason
        capture = self._window.screen_capture_widget
        current = capture.controller.model.frame_manager.get_current_frame_number()
        if current == origin:
            return None, self.tr("Вы уже на этом кадре.")
        if not self._last_seek or self._last_seek.operation_id != place.operation_id:
            return None, self.tr("После перехода агента кадр или таймлайн уже изменился.")
        index, reason = self.locate(place.target)
        if index is None or current != index:
            return None, reason or self.tr("Сейчас выбран другой кадр.")
        return origin, ""

    def can_return(self, place: AgentPlace) -> tuple[bool, str]:
        origin, reason = self._return_index(place)
        return origin is not None, reason

    def return_to_origin(self, place: AgentPlace) -> tuple[bool, str]:
        origin, reason = self._return_index(place)
        if origin is None:
            return False, reason
        return seek_to_frame(self._window.screen_capture_widget, origin)

    def open_dialogue(self, place: AgentPlace) -> tuple[bool, str]:
        if self._latest.get(place.agent_key) != place:
            return False, self.tr("Диалог агента больше недоступен.")
        return self.show_dialogue(place.agent_key, place.session_id)

    def open_agents(self):
        from .selector_integration import open_selector_agent_workspace

        return open_selector_agent_workspace(self._window)

    def show_dialogue(self, key: str, session_id: str) -> tuple[bool, str]:
        row = next((row for row in self._roster.rows if row.key == key), None)
        if (row is None or not self.can_display(key) or not session_id
                or key.startswith("screph:") and key != dialogue_key(session_id)):
            return False, self.tr("Диалог агента больше недоступен.")
        # A click on a particular frame must never open the general badge's
        # waiting review. Native dialogues and subagents already have a presenter.
        if key.startswith("screph:"):
            row.open(None)
        else:
            window = self.open_agents()
            row.open(window)
            if window.conversations.shown[0] != session_id:
                return False, self.tr("Не удалось открыть выбранный диалог агента в этом окне.")
        return True, ""

    def observe_run(self, panel, run_id: str, turn: AgentTurn) -> None:
        try:
            self._runs.start(panel, run_id, turn)
        except (AttributeError, LookupError, TypeError, ValueError, RuntimeError):
            # A presentation error cannot turn an already launched job into a refused action.
            logger.exception("agent.places.cv_launch_unavailable")

    @Slot(object)
    def _finish_run(self, place: AgentPlace):
        self._record(place.agent_key, place)

    def open_run(self, place: AgentPlace) -> tuple[bool, str]:
        return self._runs.open(place)

    def run_details(self, place: AgentPlace) -> tuple[dict | None, str]:
        return self._runs.details(place)

    def run_comparison(self, place: AgentPlace) -> tuple[dict | None, str]:
        return self._runs.comparison(place)

    def can_open_pixels(self, place: AgentPlace) -> tuple[bool, str]:
        return self._pixels.available(place)

    def open_pixels(self, place: AgentPlace, callback) -> None:
        self._pixels.open(place, callback)

    def cancel_pixels(self):
        self._pixels.cancel()

    @Slot()
    def _editor_changed(self):
        # A stale or superseded job never becomes published just by adjusting a slider.
        candidates = [p for p in self._latest.values() if p.cv_inputs and p.phase == "done"]
        editor = self._runs.editor() if candidates else None
        changed = False
        for place in candidates:
            if editor is None or editor.inputs.subject != place.cv_inputs.subject:
                continue
            stale = not all(editor.matches(place.cv_inputs))
            if place.stale == stale:
                continue
            row, _ = self.run_details(place)
            if row is None or not row["published"] or row["outcome"] not in {"success", "empty"}:
                continue
            self._latest[place.agent_key] = replace(place, stale=stale)
            changed = True
        if changed:
            self.changed.emit()
        self.comparison_changed.emit()

    def open_snapshot(self, target: TimelinePlacement, callback: Callable[[QImage | None, str], None]) -> None:
        """A local reread. No tool call, playhead movement, model delivery or retained pixels."""
        self.cancel_snapshot()
        # A click can still arrive from a strip waiting for its next repaint.
        steps = [p for p in self._latest.values() if p.target == target]
        if target is None or not steps:
            callback(None, self.tr("Сведения о действии на кадре устарели."))
            return
        index, reason = self.locate(target)
        if index is None:
            callback(None, reason)
            return
        source = self._window.screen_capture_widget.temporal_source_service
        cancelled = Event()
        try:
            frozen = source.freeze_frame(index, cancelled=cancelled.is_set)
        except FrameUnavailableError as exc:
            callback(None, frame_refusal_message(exc.reason))
            return
        except (ValueError, LookupError):
            callback(None, frame_refusal_message("frame_source_unsupported"))
            return
        read = CaptureFrameRead(frozen, cancelled)
        self._snapshot = (read, callback, steps)
        self.destroyed.connect(cancelled.set)
        QThreadPool.globalInstance().start(read)
        self._poll.start()

    @Slot()
    def cancel_snapshot(self):
        if self._snapshot is not None:
            read, _, _ = self._snapshot
            read.cancelled.set()
            self._release_snapshot(read)

    def _release_snapshot(self, read):
        self._poll.stop()
        self._snapshot = None
        self.destroyed.disconnect(read.cancelled.set)

    @Slot()
    def _receive_snapshot(self):
        read, callback, steps = self._snapshot
        outcome = read.outcome()
        if outcome is None:
            return
        self._release_snapshot(read)
        image, reason = outcome
        index, unavailable = self.locate(read.placement)
        if index is None:
            callback(None, unavailable)
        elif image is None:
            callback(None, frame_refusal_message(reason))
        else:
            self._remarks.preview(steps, (image.width, image.height))
            callback(QImage(image.rgba, image.width, image.height, image.width * 4,
                            QImage.Format.Format_RGBA8888).copy(), "")
