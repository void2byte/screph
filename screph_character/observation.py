"""Read-only gaze ownership, advanced by the actor's existing frame clock."""
from __future__ import annotations

from dataclasses import dataclass, field, replace

from PySide6.QtCore import QPointF, QRectF
from PySide6.QtWidgets import QWidget
from shiboken6 import isValid

from .attention import TargetSnapshot
from .presentation.targets import WidgetTarget
from .robot_interactions.geometry import colliding, inside


@dataclass(frozen=True)
class ObservationId:
    """A gaze token cannot authorize a physical approach command."""

    serial: int


@dataclass(frozen=True)
class ObservationState:
    command_id: ObservationId
    phase: str
    outcome: str | None = None
    reason: str | None = None
    target_identity: object = None
    contact: bool = field(default=False, init=False)


class ObservationController:
    """Own only bindings and gaze state, never position, timers or UI content."""

    MAX_AVOID = 8

    def __init__(self, actor):
        self.actor = actor
        self.state = ObservationState(ObservationId(0), "cancelled", "cancelled", "idle")
        self.active = False
        self.motion_paused = False
        self._bindings = []
        self._rectangles = ()
        self._view_geometry = None
        self._serial = 0
        self._pose_handoff = None

    @property
    def target(self):
        return self._bindings[0] if self._bindings else None

    @property
    def busy(self):
        return self.active and self.state.phase == "acquiring"

    def _publish(self, state):
        self.state = state
        # WidgetTarget filters can observe Hide before the actor's own filter.
        # Guard every terminal notification, including those lifecycle paths.
        actor = self.actor
        previous = actor._observation_command_transition
        if state.phase in {"cancelled", "target_unavailable"}:
            actor._observation_command_transition = True
        try:
            actor.observationChanged.emit(state)
        finally:
            actor._observation_command_transition = previous

    def _owns(self, token, target):
        return self.active and self.state.command_id == token and self.target is target

    def _receipt(self, requested):
        if self.state.command_id == requested.command_id:
            return self.state
        return replace(requested, phase="cancelled", outcome="cancelled", reason="superseded")

    def _new_token(self):
        self._serial += 1
        return ObservationId(self._serial)

    def start(self, widget, *, region=None, avoid=()):
        if not isinstance(widget, QWidget):
            raise TypeError("Observation target must be a QWidget")
        if region is not None and not callable(region):
            raise TypeError("Observation region must be a local rectangle resolver")
        if not isinstance(avoid, (tuple, list)) or len(avoid) > self.MAX_AVOID:
            raise ValueError("Observation avoid must contain at most eight QWidgets")
        if any(not isinstance(value, QWidget) for value in avoid):
            raise TypeError("Observation avoid entries must be QWidgets")
        if len({id(value) for value in avoid}) != len(avoid) or widget in avoid:
            raise ValueError("Observation protection widgets must be distinct from the target")
        actor = self.actor
        if actor._observation_command_transition:
            # A command already owns this synchronous handoff. Return a unique
            # rejected receipt without publishing state or installing observers.
            return ObservationState(self._new_token(), "cancelled", "cancelled",
                                    "command_transition", ("widget", id(widget)))
        if actor.presentation.busy and (self._pose_handoff is None
                or actor.presentation.recovery is not self._pose_handoff):
            state = ObservationState(self._new_token(), "cancelled", "cancelled",
                                     "presentation_busy", ("widget", id(widget)))
            self._publish(state)
            return state
        # Capture before strict/expression cleanup, including a pointing arm
        # left visible after place() has already revoked strict authority.
        start_pose = actor.presentation._visible()
        actor._cancel_observation_for_command()
        actor.approach.cancel("superseded")
        actor._clear_point_target(immediate=True)
        token = self._new_token()
        state = ObservationState(token, "acquiring", target_identity=("widget", id(widget)))
        if actor.presentation.busy or not actor.power.powered or actor.power.busy:
            reason = "presentation_busy" if actor.presentation.busy else "powered_off"
            self._publish(replace(state, phase="cancelled", outcome="cancelled", reason=reason))
            return self.state
        self._bindings = [WidgetTarget(widget, actor, region=region, capture_required=False)]
        target = self.target
        try:
            self._bindings.extend(WidgetTarget(value, actor, capture_required=False) for value in avoid)
            for binding in self._bindings:
                binding.invalidated.connect(self._unavailable)
                binding.geometryChanged.connect(self._geometry_changed)
            self.active = self.motion_paused = True
            actor.motion.stop()
            actor.motion_frame = actor.motion.frame
            actor.robot.thrust = 0.
            actor.mode = "idle"
            actor._clear_expression()
            self._pose_handoff = actor.presentation.begin_pose_handoff(start_pose)
            self._publish(state)
            if not self._owns(token, target):
                return self._receipt(state)
            actor.presentation.notify_pose_handoff(self._pose_handoff)
            if not self._owns(token, target):
                return self._receipt(state)
            snapshot = target.snapshot()
            # A legal region resolver can synchronously replace this command.
            # Its stale result has no authority over the replacement binding.
            if not self._owns(token, target):
                return self._receipt(state)
            self.observe(snapshot)
            if self._owns(token, target):
                actor.target_snapshot = snapshot
                actor.attention.sync(actor.robot.look, actor.robot.head_yaw, actor.robot.face_tilt,
                                     actor.robot.head_pitch)
                actor.attention.observe(snapshot)
        except Exception:
            if self._owns(token, target):
                self.cancel("target_unavailable", unavailable=True)
            raise
        return self._receipt(state)

    def _safe(self, rectangles):
        actor = self.actor
        bounds = actor.robot.sceneBoundingRect()
        if (not actor.sceneRect().contains(bounds)
                or not QRectF(actor.viewport().rect()).contains(actor.viewportTransform().mapRect(bounds))):
            return "view_bounds"
        for rect in rectangles:
            if bounds.intersects(rect):
                return "protected_overlap"
        world = actor.nearby_world()
        if not inside(actor.motion.position, actor.body, world.bounds):
            return "body_bounds"
        if colliding(actor.motion.position, actor.body, world):
            return "body_obstacle_overlap"
        return None

    def _view_key(self):
        actor = self.actor
        return actor.sceneRect(), actor.viewportTransform(), actor.character_scale

    def _protected_rectangles(self, snapshot, *, visibility=None):
        target = self.target
        if not snapshot.available:
            return None
        # A region changes the focus point, never the full protected source.
        rect = target.scene_rect(visibility=visibility) if target.region is not None else snapshot.rect
        avoids = tuple(binding.snapshot(visibility=visibility) for binding in self._bindings[1:])
        if rect is None or any(not value.available for value in avoids):
            return None
        return (QRectF(rect), *(QRectF(value.rect) for value in avoids))

    def _geometry_changed(self):
        if not self.active:
            return
        try:
            rectangles = tuple(binding.scene_rect() for binding in self._bindings)
            reason = self._safe(rectangles)
            self._rectangles = rectangles
        except ValueError:
            reason = "target_unavailable"
        if reason is not None:
            self.cancel(reason, unavailable=reason == "target_unavailable")

    def _unavailable(self, reason=None):
        self.cancel("host_hidden" if reason == "host_hidden" else "target_unavailable", unavailable=True)

    def observe(self, snapshot, *, visibility=None):
        """Validate the actor's single resolved snapshot before pose/rendering."""
        if not self.active:
            return
        try:
            rectangles = self._protected_rectangles(snapshot, visibility=visibility)
            reason = "target_unavailable" if rectangles is None else self._safe(rectangles)
            if rectangles is not None:
                self._rectangles = rectangles
                self._view_geometry = self._view_key()
        except ValueError:
            reason = "target_unavailable"
        if reason is not None:
            self.cancel(reason, unavailable=reason == "target_unavailable")

    def after_pose(self):
        if not self.active:
            return
        reason = ("geometry_changed" if self._view_key() != self._view_geometry
                  else self._safe(self._rectangles))
        if reason is not None:
            self.cancel(reason, unavailable=reason == "target_unavailable")
        elif (self.state.phase == "acquiring" and self.actor.attention.age >= .45
                and (self._pose_handoff is None or self._pose_handoff.finished)):
            self._pose_handoff = None
            self._publish(replace(self.state, phase="observed", outcome="observed"))

    def _close_bindings(self):
        bindings, self._bindings = self._bindings, []
        self._rectangles = ()
        for binding in bindings:
            if not isValid(binding):
                continue
            binding.invalidated.disconnect(self._unavailable)
            binding.geometryChanged.disconnect(self._geometry_changed)
            binding.close()
            binding.deleteLater()

    def destroyed(self, *_):
        # The actor's QObject has already gone: detach without emitting through it.
        self.active = False
        self._release_pose_handoff(destroyed=True)
        self._close_bindings()

    def _release_pose_handoff(self, *, destroyed=False):
        recovery, self._pose_handoff = self._pose_handoff, None
        actor = self.actor
        if recovery is None or not isValid(actor.presentation):
            return
        previous = actor._observation_command_transition
        actor._observation_command_transition = True
        try:
            actor.presentation.cancel_pose_handoff(recovery, destroyed=destroyed)
        finally:
            actor._observation_command_transition = previous

    def cancel(self, reason="cancelled", *, unavailable=False):
        if not self.active:
            if reason == "superseded":
                self.motion_paused = False
            return False
        self.active = False
        self.motion_paused = reason != "superseded"
        self._release_pose_handoff()
        self._close_bindings()
        actor = self.actor
        actor.motion.stop()
        actor.motion_frame = actor.motion.frame
        actor.robot.thrust = 0.
        actor.target_snapshot = TargetSnapshot(None, None)
        actor.attention.release(immediate=True)
        actor.robot.look = QPointF()
        actor.robot.head_yaw = actor.robot.face_tilt = 0.
        actor.robot.head_pitch = 0.
        outcome = "target_unavailable" if unavailable else "cancelled"
        self._publish(replace(self.state, phase=outcome, outcome=outcome, reason=reason))
        actor.robot.update()
        actor.viewport().update()
        return True
