"""Finite approach intent; MotionEngine remains the only position owner."""
from __future__ import annotations

from dataclasses import dataclass, replace
import math

from PySide6.QtCore import QPointF
from PySide6.QtWidgets import QWidget

from .attention import TargetSnapshot
from .presentation.targets import WidgetTarget
from .robot_interactions.approach_geometry import approach_candidates, final_clearance
from .robot_interactions.geometry import Rect


@dataclass(frozen=True)
class ApproachState:
    command_id: int
    accepted: bool
    phase: str
    outcome: str | None = None
    side: str | None = None

    @property
    def point_ready(self):
        return self.phase == "ready" and self.outcome == "ready"


def scene_rect(rect):
    return Rect(rect.left(), rect.top(), rect.right(), rect.bottom())


class ApproachController:
    """Own target protection until cancellation, including after point-ready.

    No timer, alternate path planner, widget mutation or position assignment.
    Accepted requests have a finite approach/settle deadline. Geometry remains
    observed during the resulting pointing pose; it is never chased.
    """
    MAX_AVOID = 8

    def __init__(self, actor):
        self.actor = actor
        self.state = ApproachState(0, False, "idle")
        self.active = False
        self.motion_paused = False
        self.candidate = None
        self._bindings = []
        self._rectangles = ()
        self._view_geometry = None
        self.elapsed = self.deadline = 0.
        self.fast_settle = False
        self.settle_elapsed = 0.

    @property
    def busy(self):
        return self.active and self.state.phase != "ready"

    def _view_key(self):
        actor = self.actor
        return (actor.sceneRect(), actor.viewportTransform(), actor.character_scale)

    def start(self, widget, *, region=None, avoid=(), speed=100., travel_seconds=None):
        if not isinstance(widget, QWidget):
            raise TypeError("Approach target must be a QWidget")
        if region is not None and not callable(region):
            raise TypeError("Approach region must be a local rectangle resolver")
        # A bounded concrete collection avoids running arbitrary iterators here.
        if not isinstance(avoid, (tuple, list)) or len(avoid) > self.MAX_AVOID:
            raise ValueError("Approach avoid must contain at most eight QWidgets")
        if any(not isinstance(value, QWidget) for value in avoid):
            raise TypeError("Approach avoid entries must be QWidgets")
        if len({id(value) for value in avoid}) != len(avoid) or widget in avoid:
            raise ValueError("Approach protection widgets must be distinct from the target")
        if not math.isfinite(speed) or speed <= 0:
            raise ValueError("Approach speed must be positive and finite")
        if travel_seconds is not None and (not math.isfinite(travel_seconds) or not .2 <= travel_seconds <= 2.):
            raise ValueError("Approach travel budget must be between .2 and 2 seconds")
        self.cancel("superseded")
        self.fast_settle = travel_seconds is not None
        self.settle_elapsed = 0.
        actor = self.actor
        request_id = self.state.command_id + 1
        self.state = ApproachState(request_id, False, "rejected")
        if actor.presentation.busy:
            self.state = replace(self.state, outcome="presentation_busy")
            return self.state
        if not actor.power.powered or actor.power.busy:
            self.state = replace(self.state, outcome="powered_off")
            return self.state
        transform = actor.viewportTransform()
        if (not transform.isAffine() or transform.m11() <= 0 or transform.m22() <= 0
                or transform.m12() != 0 or transform.m21() != 0):
            self.state = replace(self.state, outcome="unsupported_view")
            return self.state
        bindings = [WidgetTarget(widget, actor, region=region, capture_required=False)]
        try:
            bindings.extend(WidgetTarget(value, actor, capture_required=False) for value in avoid)
            snapshots = tuple(binding.snapshot() for binding in bindings)
            if any(not snapshot.available for snapshot in snapshots):
                self.state = replace(self.state, outcome="target_unavailable")
                return self.state
            rectangles = tuple(scene_rect(snapshot.rect) for snapshot in snapshots)
            # Both jets and CRT need only final-pose neighbours. Fetch a full
            # route snapshot lazily, only for an actual ground candidate.
            world = actor.world.snapshot_near(rectangles[0].expanded(180*actor.character_scale))
            route_world = None

            def ground_world():
                nonlocal route_world
                if route_world is None:
                    route_world = actor.world.snapshot()
                return route_world

            candidates = approach_candidates(rectangles[0], rectangles[1:],
                scale=actor.character_scale, body=actor.body, world=world,
                start=actor.motion.position, speed=speed, require_route=travel_seconds is None,
                uses_jetpack=actor.motion.uses_jetpack, ground_world=ground_world)
            if not candidates:
                self.state = replace(self.state, outcome="blocked")
                return self.state
            candidate = candidates[0]
            actor._clear_point_target()
            self.candidate = candidate
            self._rectangles = rectangles
            self._view_geometry = self._view_key()
            self._bindings = bindings
            target = bindings[0]
            def anchor(rect):
                return QPointF(rect.left() if candidate.side == "left" else rect.right(), rect.center().y())
            target.anchor = anchor
            actor.point_target, actor._point_identity = target, target.identity
            target.invalidated.connect(actor._point_unavailable)
            actor.target_snapshot = TargetSnapshot(target.identity,
                QPointF(candidate.point.x, candidate.point.y), snapshots[0].rect)
            for binding in bindings:
                binding.geometryChanged.connect(self._geometry_changed)
            for binding in bindings[1:]:
                binding.invalidated.connect(self._unavailable)
            actor.mode = "idle"
            if travel_seconds is None:
                motion_world = world if actor.motion.uses_jetpack(candidate.feet) else ground_world()
                actor.motion.request_move(candidate.feet, motion_world, speed=speed)
            else:
                actor.relocation.begin(candidate.feet, world, duration=travel_seconds, owner=self)
            actor.motion_frame = actor.motion.frame
            self.active = True
            self.elapsed = 0.
            # The existing engine adds jetpack ramps to planned segments.
            self.deadline = (travel_seconds if travel_seconds is not None
                             else sum(part.duration for part in actor.motion.segments)) + 5.
            self.state = ApproachState(request_id, True, "moving", side=candidate.side)
            if (actor.motion.blocked or (not actor.relocation.active and actor.motion.goal != candidate.feet)):
                self.cancel("blocked")
            return self.state
        finally:
            if self._bindings is not bindings:
                for binding in bindings:
                    binding.close()
                    binding.deleteLater()

    def _geometry_changed(self):
        self.cancel("geometry_changed")

    def _unavailable(self, reason=None):
        self.cancel("host_hidden" if reason == "host_hidden" else "target_unavailable")

    def cancel(self, reason="cancelled", *, clear_target=True):
        if not self.active:
            if reason == "superseded" and clear_target:
                self.motion_paused = False
            return False
        self.active = False  # Release ownership before any actor cleanup callback.
        # A changed world must not auto-start a contact recovery immediately
        # after cancellation. An explicit replacement command releases this
        # pause; no position is changed or owned here.
        self.motion_paused = reason != "superseded"
        self.state = replace(self.state, phase="cancelled", outcome=reason)
        bindings, self._bindings = self._bindings, []
        for binding in bindings:
            binding.geometryChanged.disconnect(self._geometry_changed)
        for binding in bindings[1:]:
            binding.invalidated.disconnect(self._unavailable)
            binding.close()
            binding.deleteLater()
        actor = self.actor
        if actor.relocation.owner is self:
            actor.relocation.cancel()
        actor.motion.stop()
        actor.motion_frame = actor.motion.frame
        actor.robot.thrust = 0.
        if clear_target:
            actor._clear_point_target(immediate=True)
        return True

    def observe(self, snapshot, *, visibility=None):
        """Called once per actor frame, using its already-resolved target."""
        if not self.active:
            return
        try:
            avoids = tuple(binding.snapshot(visibility=visibility) for binding in self._bindings[1:])
            if not snapshot.available or any(not value.available for value in avoids):
                self.cancel("geometry_changed")
                return
            rectangles = tuple(scene_rect(value.rect) for value in (snapshot, *avoids))
            if rectangles != self._rectangles or self._view_key() != self._view_geometry:
                self.cancel("geometry_changed")
                return
            # A new solid can cover a settled Body without moving the target.
            # Cancel before MotionEngine's idle contact/depenetration handling
            # changes the owned pointing position. Never search for another pose.
            if self.state.phase in {"settling", "ready"} and not final_clearance(
                    self.candidate, rectangles[0], rectangles[1:],
                    body=self.actor.body, world=self.actor.nearby_world(self.candidate.feet)):
                self.cancel("blocked")
        except Exception:
            self.cancel("target_unavailable")
            raise

    def after_motion(self, seconds):
        if not self.active:
            return
        actor = self.actor
        self.elapsed += max(0., seconds)
        if actor.relocation.active:
            return
        if actor.motion.blocked:
            self.cancel("blocked")
            return
        if self.state.phase != "ready" and self.elapsed > self.deadline:
            self.cancel("blocked")
            return
        if self.state.phase == "moving" and not actor.motion.busy:
            if not actor.motion.reached or actor.motion.position != self.candidate.feet:
                self.cancel("blocked")
                return
            # The travel's ignition, acceleration, braking and settle have all
            # completed. Use the same stationary rig as a normal point command.
            actor.motion.stop()
            actor.motion_frame = actor.motion.frame
            actor.mode = "point"
            actor.action_elapsed = 0.
            actor._point_entry = (dict(actor.robot.angles), dict(actor.robot.hands))
            actor.attention.age = 0.
            self.settle_elapsed = max(0., seconds)
            self.state = replace(self.state, phase="settling")
        elif self.state.phase in {"settling", "ready"} and (
                actor.motion.busy or actor.motion.position != self.candidate.feet):
            self.cancel("blocked")
        elif self.state.phase == "settling":
            self.settle_elapsed += max(0., seconds)

    def after_pose(self):
        if not self.active or self.state.phase not in {"settling", "ready"}:
            return
        actor = self.actor
        if not final_clearance(self.candidate, self._rectangles[0], self._rectangles[1:],
                               body=actor.body, world=actor.nearby_world(self.candidate.feet)):
            self.cancel("blocked")
            return
        if (self.state.phase == "settling"
                and actor._point_rendered and actor.facing.body_yaw == 0.):
            tip = actor.robot.finger_tip(actor.point_side)
            if math.hypot(tip.x()-self.candidate.point.x, tip.y()-self.candidate.point.y) > .05:
                self.cancel("blocked")
                return
            self.state = replace(self.state, phase="ready", outcome="ready")
