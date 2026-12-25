"""Nonblocking character choreography on a demonstration's active clock.

The execution owns scheduling and narration. This adapter owns one overlay,
never clicks a control, and never schedules a later command of its own.
"""
from __future__ import annotations

from copy import deepcopy
import math
from pathlib import Path
from weakref import ref, WeakKeyDictionary

from PySide6.QtCore import QObject, QPointF
from PySide6.QtWidgets import QWidget
from shiboken6 import isValid

from ..presentation.recovery import PoseSample, PresentationReason
from ..presentation.host import PresentationHost
from ..robot_actor import RobotActor
from ..robot_interactions.geometry import Point, colliding, inside
from .cursor_attention import CursorAttention
from ..score_playback import ScorePlayback


class CharacterDirector(QObject):
    MAX_RECEIPTS = 256
    MAX_WORK_AREA_RECEIPTS = 1024
    MAX_PHASES = 48
    MAX_SCREENSHOTS = 24
    KINDS = frozenset({"present", "depth", "point", "observe", "wave", "thumbs_up",
                       "peace", "celebrate", "emotion", "reaction", "boost",
                       "teleport", "travel", "walk", "jump", "power_off", "power_on", "push"})

    def __init__(self, execution, *, clock=None, capture_phases=True, frame_seconds_limit=None):
        super().__init__(execution if isinstance(execution, QObject) else None)
        self.execution = execution
        self._clock = clock or (lambda: self.execution.clock.elapsed())
        self._capture_phases = capture_phases
        self._frame_seconds_limit = frame_seconds_limit
        self.scene = ""
        self.host = None
        self.actor = None
        self.receipts = []
        self.active = None
        self._serial = 0
        self._last_time = self._now()
        self._closed = False
        self._audio = None
        self._bound_audio = None
        self._screenshots = 0
        self._push_host = None
        self._host_anchors = WeakKeyDictionary()
        self._host_ids = WeakKeyDictionary()
        self._host_serial = self._actor_serial = 0
        self._actor_context = None
        self._work_area_receipts = []
        self.work_area_dropped = 0
        self._accepted_auto_moves = 0
        self._accepted_auto_long_moves = 0
        self._accepted_auto_teleports = 0
        self.cursor_attention = CursorAttention(self)
        self.score = ScorePlayback(self)

    def _now(self):
        return float(self._clock())

    def _live(self):
        return (self.actor is not None and isValid(self.actor)
                and self.host is not None and isValid(self.host))

    def _receipt(self, kind, target=None):
        self._serial += 1
        receipt = dict(id=self._serial, kind=kind, scene=str(self.scene), elapsed=self._now(),
                       requested=True, accepted=False, phase="requested", completed=False,
                       interrupted=False, phases=[], max_zoom=1.0,
                       max_boost_level=0.0, max_abs_lean=0.0, max_thrust=0.0,
                       max_push_offset=0.0)
        if isinstance(target, QWidget) and isValid(target):
            receipt["target"] = dict(object_name=target.objectName(), widget_type=type(target).__name__)
        self.receipts.append(receipt)
        del self.receipts[:-self.MAX_RECEIPTS]
        return receipt

    def _phase(self, receipt, phase):
        if receipt["phases"] and receipt["phase"] == phase:
            return
        receipt["phase"] = phase
        event = dict(phase=phase, elapsed=self._now())
        if self._live():
            actor = self.actor
            pose = PoseSample.capture(actor)
            event["pose"] = dict(values=pose.values, hands=pose.hands)
            event["power"] = actor.power.state
            event["motion"] = actor.motion_frame.action
            event["snapshot_visible"] = bool(actor.presentation.item is not None
                                              and actor.presentation.item.isVisible())
            event["holding"] = actor.robot.holding
            event["boost_level"] = actor.robot.boost_level
            if receipt["kind"] == "push" and "push_offset" in receipt:
                event["push_offset"] = receipt["push_offset"]
            if phase in {"hold", "boost_cruise", "push", "push_displaced", "appearing", "stopping", "starting"}:
                screenshot = self._capture(receipt, phase)
                if screenshot:
                    event["screenshot"] = screenshot
        receipt["phases"].append(event)
        del receipt["phases"][:-self.MAX_PHASES]

    def _capture(self, receipt, phase):
        output = getattr(self.execution, "output", None)
        if not self._capture_phases or output is None or self._screenshots >= self.MAX_SCREENSHOTS or not self.host.isVisible():
            return None
        folder = Path(output) / "character"
        if not folder.is_dir():
            return None
        filename = folder / f"{receipt['id']:04d}-{phase}.png"
        if self.host.grab().save(str(filename)):
            self._screenshots += 1
            return str(filename)
        return None

    def _terminal(self, receipt, *, completed=False, reason=None):
        receipt["completed"] = completed
        receipt["interrupted"] = receipt["accepted"] and not completed
        if reason:
            receipt["reason"] = str(reason)
        self._phase(receipt, "completed" if completed else "interrupted" if receipt["accepted"] else "rejected")
        receipt["finished_elapsed"] = self._now()
        if self.active is receipt:
            self.active = None

    def _cancel_visuals(self):
        if not self._live():
            return
        actor = self.actor
        actor.relocation.cancel()
        actor.cancel_observation()
        actor.cancel_approach()
        actor.presentation.dispose(PresentationReason.STOP)
        actor._clear_point_target(immediate=True)
        actor._clear_expression()
        actor.motion.stop()
        actor.motion_frame = actor.motion.frame
        actor.mode = "idle"
        actor.action_elapsed = 0.0
        actor.robot.set_boost_level(0.0)
        actor.robot.thrust = 0.0

    def _interrupt(self, reason):
        self._inspect()
        previous = self.active
        if self.active is not None:
            self._terminal(self.active, reason=reason)
        self._cancel_visuals()
        if previous is not None:
            self._sample_push(previous)
        self._push_host = None

    def _sample_push(self, receipt):
        if receipt["kind"] != "push" or self._push_host is None:
            return
        host = self._push_host()
        if host is None or not isValid(host):
            return
        offset = host.offset
        distance = math.hypot(offset.x(), offset.y())
        receipt["push_offset"] = distance
        receipt["max_push_offset"] = max(receipt["max_push_offset"], distance)
        receipt["push_restored"] = distance <= 1e-6 and not host.busy

    def _free_anchor(self, *, away=False, preferred=None):
        actor = self.actor
        world = actor.nearby_world()
        bounds = world.bounds
        # Finite scene-relative candidates, chosen only from observed free space.
        points = [(x, y) for y in (.76, .53, .31, .89) for x in (.18, .82, .36, .64, .5)]
        if preferred is not None:
            points.sort(key=lambda xy: (bounds.left + bounds.width*xy[0]-preferred.x())**2
                        + (bounds.top + bounds.height*xy[1]-preferred.y())**2)
        for x, y in points:
            anchor = QPointF(bounds.left + bounds.width*x, bounds.top + bounds.height*y)
            feet = actor._feet(anchor)
            if (inside(feet, actor.body, bounds) and not colliding(feet, actor.body, actor.nearby_world(feet))
                    and (not away or (anchor-actor.robot.pos()).manhattanLength() > 80)):
                return anchor
        return None

    def _boost_anchor(self):
        """Choose a horizontal flight inside the viewport, above UI controls."""
        actor = self.actor
        world = actor.nearby_world()
        start = actor.motion.position
        for fraction in (.25, -.25, .4, -.4):
            goal = Point(start.x+world.bounds.width*fraction, start.y)
            if inside(goal, actor.body, world.bounds):
                return QPointF(goal.x, goal.y-actor.FOOT_Y*actor.character_scale)
        return None

    def set_host(self, host):
        if self._closed:
            return False
        if not isinstance(host, QWidget) or not isValid(host):
            return False
        if host is self.host and self._live():
            return True
        self._release_actor("host_switch")
        self.host = host
        if host not in self._host_ids:
            self._host_serial += 1
            self._host_ids[host] = self._host_serial
        self._actor_serial += 1
        self._actor_context = dict(host_id=self._host_ids[host], actor_id=self._actor_serial,
            host_type=type(host).__name__, host_object_name=host.objectName())
        self.actor = RobotActor(host, powered=False)
        self.actor.relocation.accepted_auto_moves = self._accepted_auto_moves
        self.actor.relocation.accepted_auto_long_moves = self._accepted_auto_long_moves
        self.actor.relocation.accepted_auto_teleports = self._accepted_auto_teleports
        self.actor.timer.stop()
        self.actor.show()
        self.actor.raise_()
        anchor = preferred = self._host_anchors.get(host)
        if anchor is not None:
            feet = self.actor._feet(anchor)
            world = self.actor.nearby_world(feet)
            if not inside(feet, self.actor.body, world.bounds) or colliding(feet, self.actor.body, world):
                anchor = None
        if anchor is None:
            anchor = self._free_anchor(preferred=preferred)
        if anchor is None:
            receipt = self._receipt("power_on")
            self._terminal(receipt, reason="no_free_anchor")
            self._release_actor("no_free_anchor")
            return False
        self.actor.place(anchor)
        self._last_time = self._now()
        self._bind_audio()
        self.cue("power_on")
        self.cursor_attention.sync()
        return True

    def bind_audio(self, player, paths):
        """Bind only the narration player and prepared paths supplied by the owner."""
        paths = tuple(paths)
        binding = (player, paths)
        if self._closed or not paths or player is None:
            return False
        if self._audio != binding:
            self._audio = binding
            self._bound_audio = None
        return self._bind_audio()

    def _bind_audio(self):
        if not self._live() or self._audio is None or self._bound_audio == self._audio:
            return False
        self.actor.bind_audio(*self._audio)
        self._bound_audio = self._audio
        return True

    def cue(self, kind, target=None, **options):
        """Issue immediately and return a mutable JSON receipt; there is no queue."""
        receipt = self._receipt(kind, target)
        if kind not in self.KINDS or self._closed or not self._live():
            self._terminal(receipt, reason="unknown_cue" if kind not in self.KINDS else "no_actor")
            return receipt
        actor = self.actor
        if kind in {"present", "push", "point", "observe"} and (
                not isinstance(target, QWidget) or not isValid(target)
                or target is actor or actor.isAncestorOf(target)
                or not self.host.isAncestorOf(target) or not target.isVisibleTo(self.host)):
            self._terminal(receipt, reason="target_unavailable")
            return receipt
        if kind not in {"power_on", "power_off"} and not actor.power.powered:
            self._terminal(receipt, reason="powered_off")
            return receipt
        self._interrupt("superseded")
        self._last_time = self._now()
        seconds = options.get("seconds", options.get("duration", .5 if kind in {"boost", "teleport", "travel"} else 2.4))
        try:
            seconds = float(seconds)
            if not math.isfinite(seconds) or seconds <= 0:
                raise ValueError("duration must be positive and finite")
            accepted = True
            if kind == "present":
                accepted = actor.present_widget(target, hold=options.get("hold", 1.5), scale=options.get("scale", 2.4))
            elif kind == "depth":
                accepted = actor.approach_viewer(hold=options.get("hold", 1.2), scale=options.get("scale", 2.4))
            elif kind == "push":
                accepted = actor.push_widget(target)
                if accepted and isinstance(target.parentWidget(), PresentationHost):
                    self._push_host = ref(target.parentWidget())
            elif kind == "point":
                actor.point_at(target, region=options.get("region"))
                accepted = actor.point_target is not None
            elif kind == "observe":
                state = actor.observe_widget(target, region=options.get("region"), avoid=options.get("avoid", ()))
                accepted = state.phase in {"acquiring", "observed"}
            elif kind in {"wave", "thumbs_up", "peace", "celebrate"}:
                actor.command(kind, seconds=seconds)
                accepted = actor.mode == kind
            elif kind == "emotion":
                actor.emotion(options.get("name", "happy"), seconds=seconds)
            elif kind == "reaction":
                accepted = actor.react(options.get("name", "success")) is not None
            elif kind in {"boost", "teleport", "travel", "walk", "jump"}:
                destination = options.get("destination", target if isinstance(target, QPointF) else None)
                if destination is None:
                    if kind == "boost":
                        destination = self._boost_anchor()
                        if destination is None:
                            receipt["fallback_reason"] = "no_horizontal_destination_in_view"
                if destination is None:
                    destination = self._free_anchor(away=True)
                if not isinstance(destination, QPointF):
                    raise ValueError("no valid destination")
                receipt["destination"] = [destination.x(), destination.y()]
                if kind in {"boost", "teleport", "travel"}:
                    accepted = actor.relocate_to(destination, seconds=seconds,
                                                 style="auto" if kind == "travel" else kind)
                    receipt["method"] = actor.relocation.method
                elif kind == "walk":
                    actor.walk_to(destination, speed=options.get("speed", 180.))
                    accepted = not actor.motion.blocked
                else:
                    actor.jump_to(destination, seconds=seconds)
                    accepted = not actor.motion.blocked
            else:
                actor.set_power(kind == "power_on")
        except (TypeError, ValueError) as error:
            self._cancel_visuals()
            self._terminal(receipt, reason=str(error))
            return receipt
        receipt["accepted"] = bool(accepted)
        if not accepted:
            self._terminal(receipt, reason="actor_rejected")
            return receipt
        self.active = receipt
        self._phase(receipt, "accepted")
        self._inspect()
        return receipt

    def _inspect(self):
        receipt = self.active
        if receipt is None:
            return
        if not self._live():
            self._terminal(receipt, reason="host_destroyed")
            return
        actor, kind = self.actor, receipt["kind"]
        self._sample_push(receipt)
        receipt["max_zoom"] = max(receipt["max_zoom"], actor.robot.scale()/actor.character_scale)
        receipt["max_boost_level"] = max(receipt["max_boost_level"], actor.robot.boost_level)
        receipt["max_thrust"] = max(receipt["max_thrust"], actor.robot.thrust)
        transform = actor.robot.transform()
        lean = abs(math.degrees(math.atan2(transform.m12(), transform.m11())))
        receipt["max_abs_lean"] = max(receipt["max_abs_lean"], lean)
        complete, reason = False, None
        if not actor.isVisible() or not self.host.isVisible():
            self._terminal(receipt, reason="host_hidden")
            return
        if kind in {"present", "depth", "push"}:
            phase = actor.presentation.state
            if (kind == "push" and receipt.get("push_offset", 0.0) > 0.0
                    and not receipt.get("push_displaced_recorded")):
                receipt["push_displaced_recorded"] = True
                self._phase(receipt, "push_displaced")
            if not actor.presentation.busy:
                complete = actor.presentation.last_reason == PresentationReason.COMPLETED
                reason = None if complete else actor.presentation.last_reason or "presentation_cancelled"
        elif kind in {"power_on", "power_off"}:
            phase = actor.power.state
            complete = phase == ("on" if kind == "power_on" else "off")
        elif kind in {"boost", "teleport", "travel"}:
            phase = actor.relocation.phase
            receipt["method"] = actor.relocation.method
            if not actor.relocation.active:
                complete = phase == "reached"
                reason = None if complete else "relocation_cancelled"
            elif (actor.relocation.method == "boost" and actor.motion_frame.progress >= .3
                  and actor.robot.boost_level > 0 and not receipt.get("boost_cruise_recorded")):
                receipt["boost_cruise_recorded"] = True
                self._phase(receipt, "boost_cruise")
        elif kind in {"walk", "jump"}:
            phase = actor.motion_frame.action
            if not actor.motion.busy:
                complete = actor.motion.reached
                reason = None if complete else "motion_blocked"
        elif kind == "point":
            phase = "pointing" if actor._point_rendered else "acquiring"
            complete = actor.mode == "point" and actor._point_rendered
            reason = "target_unavailable" if actor.point_target is None else None
        elif kind == "observe":
            phase = actor.observation.state.phase
            complete = phase == "observed"
            reason = actor.observation.state.reason if not actor.observation.active else None
        elif kind == "emotion":
            phase = "emotion"
            complete = actor.expression.manual_emotion is None
        elif kind == "reaction":
            phase = actor.expression.active_kind or "settling"
            complete = actor.expression.active_kind is None and not actor.expression.busy
        else:
            phase = actor.mode
            complete = actor.mode == "idle" and actor.action_elapsed >= actor.duration
            reason = "gesture_replaced" if actor.mode not in {kind, "idle"} else None
        self._phase(receipt, phase)
        if complete or reason:
            self._terminal(receipt, completed=complete, reason=reason)

    def advance(self):
        if self._closed:
            return
        now = self._now()
        delta = max(0.0, now-self._last_time)
        self._last_time = now
        if self._live() and delta > 0:
            presentation_delta = delta
            if self._frame_seconds_limit is not None:
                delta = min(delta, self._frame_seconds_limit)
            self.cursor_attention.advance()
            self.actor.advance_frame(delta, presentation_seconds=presentation_delta)
            del self.actor.records[:-self.MAX_RECEIPTS]
        self._inspect()
        # Start newly due marks after consuming the previous frame interval.
        # Otherwise a cue also consumes time from before its authored start.
        self.score.advance()

    def clear_scene(self):
        """Revoke scene commands while retaining the character's current place."""
        self._interrupt("scene_changed")
        self.score.close("scene_changed")
        self.cursor_attention.reset()
        if self._live():
            actor = self.actor
            actor.power.set_power(True, duration=.001)
            actor.power.advance(.001)
            actor.robot.power_frame = actor.power.frame
            actor.show()
            actor.raise_()
            actor.advance_frame(0.0)
        self._last_time = self._now()

    def _release_actor(self, reason):
        self.score.release_actor(reason)
        self.cursor_attention.reset()
        self._interrupt(reason)
        if self._live():
            position = self.actor.motion.position
            self._host_anchors[self.host] = QPointF(
                position.x, position.y-self.actor.FOOT_Y*self.actor.character_scale)
            self._accepted_auto_moves = self.actor.relocation.accepted_auto_moves
            self._accepted_auto_long_moves = self.actor.relocation.accepted_auto_long_moves
            self._accepted_auto_teleports = self.actor.relocation.accepted_auto_teleports
        actor, self.actor = self.actor, None
        self.host = None
        self._bound_audio = None
        if actor is not None and isValid(actor):
            actor.stop()
        if actor is not None:
            self.work_area_dropped += actor.work_area.dropped_receipts
            self._work_area_receipts.extend(self._work_records(actor, reason))
            dropped = max(0, len(self._work_area_receipts)-self.MAX_WORK_AREA_RECEIPTS)
            self.work_area_dropped += dropped
            del self._work_area_receipts[:-self.MAX_WORK_AREA_RECEIPTS]
        self._actor_context = None
        if actor is not None and isValid(actor):
            actor.deleteLater()

    def _work_records(self, actor, release_reason=None):
        return [dict(record, **(self._actor_context or {}), release_reason=release_reason)
                for record in actor.work_area.records]

    def work_area_report(self):
        """Bounded evidence survives actor replacement without retaining Qt owners."""
        current = self._work_records(self.actor) if self.actor is not None else []
        return deepcopy((self._work_area_receipts+current)[-self.MAX_WORK_AREA_RECEIPTS:])

    def close(self):
        if self._closed:
            return
        self.score.close()
        self._release_actor("closed")
        self._audio = None
        self.cursor_attention.close()
        self._closed = True

    def report(self):
        self._inspect()
        return deepcopy(self.receipts)
