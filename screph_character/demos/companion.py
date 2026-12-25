"""Optional character beside any ordinary demonstration execution.

The runner supplies lifecycle and semantic presentation events. This sidecar
owns its animation timer, follows action regions rather than mouse movement,
and never inserts a wait into the original scenario.
"""
from __future__ import annotations

import logging
from time import monotonic
import traceback
from weakref import WeakKeyDictionary, ref

from PySide6.QtCore import QObject, QPoint, QPointF, QRectF, QTimer, Qt, Slot
from PySide6.QtWidgets import QWidget
from shiboken6 import isValid

from application_test_lab.demo_script_catalog import scene_cards
from application_test_lab.demonstrations import DEMONSTRATIONS
from ..activity_following import ActivityFollower
from .cursor_attention import forecast_rect, forecast_work_rect
from .showcase_director import CharacterDirector
from .scene_actions import SceneActions
from .speech_actions import SpeechActions


logger = logging.getLogger(__name__)


def attach_character(execution):
    """Attach exactly once; explicitly choreographed character tours keep ownership."""
    if getattr(execution, "owns_demonstration_character", False):
        return None
    companion = getattr(execution, "demonstration_character", None)
    if companion is None:
        companion = DemonstrationCharacter(execution)
        execution.demonstration_character = companion
    return companion


class DemonstrationCharacter(QObject):
    def __init__(self, execution):
        super().__init__(execution)
        self.execution = execution
        self._closed = False
        self._elapsed = 0.
        self._last_wall = monotonic()
        self._overlays = WeakKeyDictionary()
        self._scope = None
        self._cursor = None
        self._forecast = None
        self._target = ""
        self._target_since = 0.
        self._greeted = False
        self._farewell = False
        self._ending = False
        self._audio_binding = None
        self._last_scene = (scene_cards(execution.scenario_id)[-1].key
                            if any(d.scenario_id == execution.scenario_id for d in DEMONSTRATIONS) else None)
        self._next_host_attempt = 0.
        self._candidate_host = None
        self.director = CharacterDirector(execution, clock=lambda: self._elapsed,
                                          capture_phases=False, frame_seconds_limit=.1)
        self.activity = ActivityFollower(lambda: self.director.actor, lambda: self._elapsed, travel_seconds=.45,
            move=lambda anchor, *, seconds: self.director.cue("travel", destination=anchor, seconds=seconds)["accepted"])
        self.evidence = dict(enabled=True, extra_animation_waits=0, hosts=0, action_scopes=0,
                             pointings=0, greetings=0, farewells=0, audio_bindings=0)
        self.scene_actions = SceneActions(self)
        self.speech_actions = SpeechActions(self)
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.setInterval(33)
        self.timer.timeout.connect(self._tick)
        reference = ref(self)
        def execution_destroyed():
            companion = reference()
            if companion is not None and isValid(companion):
                companion.close()
        self._connections = [self.director.cursor_attention.action_planned.connect(self._on_plan),
                             execution.presentation_event.connect(self._on_event),
                             execution.finishing.connect(self.close),
                             execution.completed.connect(self._completed),
                             execution.failed.connect(self.close),
                             execution.blocked.connect(self.close),
                             execution.destroyed.connect(execution_destroyed)]
        defer = getattr(execution, "defer", None)
        if defer is not None:
            defer(self.close)
        self.timer.start()

    def _paused(self):
        clock = getattr(self.execution, "clock", None)
        cursor = self._current_cursor()
        return bool(getattr(clock, "paused", False) or
                    (isinstance(cursor, QObject) and isValid(cursor)
                     and getattr(cursor, "_paused_at", None) is not None))

    def _current_cursor(self):
        practice = getattr(self.execution, "cv_demo", None)
        if (isinstance(practice, QWidget) and isValid(practice)
                and practice is getattr(self.execution, "host", None)):
            return practice.cursor
        return getattr(self.execution, "cursor", None)

    def _presentation_children(self):
        for widget in (getattr(self.execution, "cursor", None), self._current_cursor(),
                       getattr(self.execution, "overlay", None)):
            if isinstance(widget, QWidget) and isValid(widget) and widget not in self._overlays:
                self._overlays[widget] = widget.property("robotSurfaceOverlay")
                widget.setProperty("robotSurfaceOverlay", True)

    def _sync_host(self):
        self._presentation_children()
        host = getattr(self.execution, "host", None)
        if not isinstance(host, QWidget) or not isValid(host) or not host.isVisible():
            if self.director.actor is not None:
                self.scene_actions.cancel("host_unavailable")
                self._end_scope()
                self.activity.reset()
                self.director._release_actor("host_unavailable")
            return False
        if host is not self.director.host or not self.director._live():
            if id(host) == self._candidate_host and self._elapsed < self._next_host_attempt:
                return False
            self.scene_actions.cancel("host_changed")
            self._end_scope()
            self.activity.reset()
            if not self.director.set_host(host):
                self._candidate_host = id(host)
                self._next_host_attempt = self._elapsed + 1.
                return False
            self.evidence["hosts"] += 1
        return True

    def _region(self):
        cursor, host = self._cursor, self.director.host
        if (cursor is None or not isValid(cursor) or host is None or not isValid(host)
                or (self._forecast is None and not cursor.isVisible())):
            return QRectF()
        window, owner = cursor.window(), cursor.window().parentWidget()
        if window is not host.window() and (owner is None or owner.window() is not host.window()):
            return QRectF()
        forecast = self._forecast
        rectangle = forecast_rect(cursor, forecast) if forecast is not None else cursor.target_rect
        if rectangle is None or QRectF(rectangle).isEmpty():
            return QRectF()
        point = QRectF(rectangle).center()
        if forecast is not None and forecast["kind"] == "drag" and self._elapsed >= self._target_since+forecast["lead_s"]:
            point = QPointF(cursor.position)
        elif forecast is not None and forecast["kind"] in {"click", "drag"}:
            current = cursor.action_forecast
            if current is not None and (current["id"], current["kind"]) == (forecast["id"], forecast["kind"]):
                if not cursor.frame_rect.isEmpty():
                    point = cursor.frame_rect.center()
        point = QPointF(host.mapFromGlobal(cursor.mapToGlobal(point.toPoint())))
        # Measure nearness from the authored semantic point. The independently
        # resolved full work rectangle protects the control's visible content.
        return QRectF(point.x()-1, point.y()-1, 2, 2).intersected(QRectF(host.rect()))

    def _point(self):
        rectangle = self._region()
        actor = self.director.actor
        if rectangle.isEmpty() or actor is None or not isValid(actor):
            return None
        origin = actor.viewport().mapTo(self.director.host, QPoint())
        return actor.mapToScene((rectangle.center() - QPointF(origin)).toPoint())

    def _work_region(self):
        cursor, host = self._cursor, self.director.host
        if cursor is None or not isValid(cursor) or host is None or not isValid(host):
            return QRectF()
        rect = forecast_work_rect(cursor, self._forecast) if self._forecast is not None else cursor.target_rect
        if rect is None:
            return QRectF()
        origin = QPointF(host.mapFromGlobal(cursor.mapToGlobal(QPoint())))
        return QRectF(rect).translated(origin).intersected(QRectF(host.rect()))

    @Slot(object)
    def _on_plan(self, forecast):
        if self._closed or getattr(self.execution, "done", False):
            return
        if forecast is None:
            self._end_scope()
            self.activity.clear_scopes()
            return
        self.scene_actions.cancel("semantic_action")
        if self._scope is not None and self._forecast is not None and (
                self._forecast["id"], self._forecast["kind"]) == (forecast["id"], forecast["kind"]):
            self._forecast = dict(forecast)
            self._target_since = self._elapsed
            self.activity.retarget(self._scope, kind=forecast["kind"])
        else:
            self._begin_scope(forecast["kind"], forecast=forecast)

    def _begin_scope(self, target, *, forecast=None):
        cursor = self._current_cursor()
        if not isinstance(cursor, QWidget) or not isValid(cursor):
            return
        self._end_scope(release_work=False)
        self._cursor = cursor
        self._forecast = dict(forecast) if forecast is not None else None
        self._target = str(target)
        self._target_since = self._elapsed
        if not self._region().isEmpty():
            self._scope = self.activity.begin(self.director.host, kind=str(target), region=self._region,
                                              protected=self._work_region)
            self.evidence["action_scopes"] += 1

    def _end_scope(self, *, release_work=True):
        if release_work:
            self.director.cursor_attention.release_work()
        if self._scope is not None:
            self.activity.end(self._scope)
            self._scope = None
        actor = self.director.actor
        if actor is not None and isValid(actor) and actor.mode == "point":
            actor._clear_point_target()
        self._cursor = None
        self._forecast = None

    def _bind_audio(self):
        voice = getattr(self.execution, "demo_narration", None)
        if voice is not None and voice.path is not None:
            binding = voice.audio.player, voice.path
            if binding != self._audio_binding:
                self.director.bind_audio(binding[0], (binding[1],))
                self._audio_binding = binding
                self.evidence["audio_bindings"] += 1

    def _is_last_scene(self, key):
        steps = getattr(self.execution, "steps", None)
        visible = getattr(self.execution, "visible_ids", None)
        if steps is not None and visible is not None:
            keys = [step["id"] for step in steps if step["id"] in visible]
            return bool(keys) and key == keys[-1]
        return key == self._last_scene

    def _on_event(self, payload):
        if self._closed or getattr(self.execution, "done", False):
            return
        try:
            if not self._sync_host():
                return
            event = payload["event"]
            if event in {"step_start", "scene_ready"}:
                self._end_scope()
                self.director.scene = str(payload.get("surface") or payload.get("step") or "")
                self.scene_actions.enter(self.director.scene)
                from application_test_lab.demo_character_cues import queue_scene_cue
                queue_scene_cue(self.execution, self.director.scene, "before")
                self._ending = self._is_last_scene(self.director.scene)
            elif event in {"click", "key", "typing_start", "scroll_start", "drag_start", "region_reveal_start", "practice_compute_start"}:
                if self._scope is None:
                    self._begin_scope(payload.get("target", event))
            elif event in {"action_complete", "step_end", "practice_action_end", "click_end", "key_end", "typing_end"}:
                if event == "step_end":
                    self._end_scope()
                else:
                    self.director.cursor_attention.finish_input()
                    self._end_scope(release_work=False)
                if event in {"action_complete", "step_end"}:
                    from application_test_lab.demo_character_cues import queue_scene_cue
                    queue_scene_cue(self.execution, self.director.scene, "after")
                practice = getattr(self.execution, "cv_demo", None)
                if event == "practice_action_end" and practice is not None:
                    self._ending = payload.get("action_index") == len(practice.playback.steps)
                if self._ending and not self._farewell:
                    self._wave(farewell=True)
            elif event == "audio_start":
                self._bind_audio()
            elif event == "wait_pending":
                from application_test_lab.demo_character_cues import queue_scene_cue
                queue_scene_cue(self.execution, self.director.scene, "wait")
                actor = self.director.actor
                if actor is not None:
                    actor.emotion("focused", seconds=2.)
        except Exception:
            self._fail()

    def _wave(self, *, farewell=False):
        actor = self.director.actor
        if actor is None or actor.editor_position_owned or actor.presentation.external is not None or not actor.power.powered or actor.power.busy:
            return
        if self.director.cue("wave", seconds=1.2)["accepted"]:
            if farewell:
                self._farewell = True
                self.evidence["farewells"] += 1
            else:
                self._greeted = True
                self.evidence["greetings"] += 1

    def _tick(self):
        if self._closed:
            return
        try:
            wall = monotonic()
            delta, self._last_wall = max(0., wall - self._last_wall), wall
            if getattr(self.execution, "done", False):
                self.close()
                return
            if self._paused():
                # An editor presentation has its own pose owner but uses this
                # actor's existing frame step. A saved replay's pause also
                # freezes this frame source; a manual preview does not.
                # Wall time is already rebased above, so resume cannot consume
                # the paused interval. Scenario time remains frozen throughout.
                editor = getattr(self.execution, "demo_editor", None)
                if bool(getattr(editor, "replay_paused", False)):
                    return
                actor = self.director.actor
                if actor is not None and isValid(actor):
                    actor._update_foreground()  # Live work geometry remains protected while time is frozen.
                waiting = bool(getattr(editor, "waiting_for_character", False))
                if (actor is not None and isValid(actor)
                        and ((actor.presentation.external is not None and not self.scene_actions.owns(actor)
                              and not self.director.score.owns(actor))
                             or (waiting and actor.power.busy))):
                    actor.advance_frame(min(delta, .1), presentation_seconds=delta)
                return
            self._elapsed += delta
            if not self._sync_host():
                return
            self.director.advance()
            self.scene_actions.advance()
            actor = self.director.actor
            if actor.editor_position_owned or actor.presentation.external is not None:
                # Activity scopes remain available when editor ownership ends,
                # but cannot issue a new travel/point/wave over a manual pose.
                self.activity.advance()  # Revoke only this follower's pending travel.
                del actor.records[:-self.director.MAX_RECEIPTS]
                return
            if not self._greeted:
                self._wave()
            self.activity.advance(enabled=not self.execution.parameters.get("reduced_motion", False))
            if (self._scope is not None and self._elapsed - self._target_since >= 1.2
                    and actor.power.powered and not actor.busy and self.director.active is None
                    and actor.mode != "point" and self.director.cursor_attention.policy.active is not None
                    and self.director.cursor_attention.policy.active.kind == "highlight"):
                actor.point_at(self._point, identity=("demonstration", self._target))
                self.evidence["pointings"] += 1
            del actor.records[:-self.director.MAX_RECEIPTS]
        except Exception:
            self._fail()

    def _fail(self):
        details = traceback.format_exc()
        logger.error("Demonstration character failed: %s", details)
        self.evidence["error"] = details
        self.close()
        self.execution._finish(self.tr("Не удалось показать персонажа Скреп"), details)

    @Slot(object)
    def _completed(self, evidence):
        self.close()
        if isinstance(evidence, dict):
            evidence["character"] = self.evidence

    @Slot()
    def close(self, *_):
        if self._closed:
            return
        self._closed = True
        self.timer.stop()
        self.speech_actions.stop("closed")
        self.scene_actions.cancel("closed")
        self._end_scope()
        self.activity.reset()
        self.director.close()
        self.evidence["work_area"] = self.director.work_area_report()
        self.evidence["work_area_dropped"] = self.director.work_area_dropped
        self.evidence.update(actions=self.director.report(), activity=list(self.activity.records))
        self.evidence["gaze"] = self.director.cursor_attention.policy.report()
        self.evidence["scripted_actions"] = list(self.scene_actions.records)
        self.evidence["speech_score"] = list(self.director.score.records)
        evidence = getattr(self.execution, "final_evidence", None)
        if evidence is not None:
            evidence["character"] = self.evidence
        for connection in self._connections:
            QObject.disconnect(connection)
        self._connections.clear()
        for widget, previous in self._overlays.items():
            if isValid(widget):
                widget.setProperty("robotSurfaceOverlay", previous)
        self._overlays.clear()
