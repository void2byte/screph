"""Budgeted visual travel. Actor owns its clock; MotionEngine owns position."""
import math

from PySide6.QtGui import QTransform
from shiboken6 import isValid

from .crt_effect import DestinationFlare
from .robot_power import ScreenPower
from .robot_interactions.geometry import inside


class RelocationController:
    def __init__(self, actor):
        self.actor = actor
        self.active = False
        self.phase = "idle"
        self.owner = None
        self.elapsed = 0.
        self.duration = .5
        self.goal = None
        self.method = None
        self.frame_consumed = 0.
        self.destination_flare = None
        self.destination_power = None
        self.accepted_auto_moves = 0
        self.accepted_auto_long_moves = 0
        self.accepted_auto_teleports = 0

    def _record(self, event, **data):
        self.actor.records.append({"relocation": {"event": event, "method": self.method,
            "phase": self.phase, "elapsed": round(self.elapsed, 4),
            "duration": self.duration, **data}})

    def begin(self, goal, world, *, duration=.5, style="auto", owner=None):
        if style not in {"auto", "boost", "teleport"}:
            raise ValueError("Unknown relocation style")
        if not math.isfinite(duration) or not .2 <= duration <= 2.:
            raise ValueError("Relocation duration must be between .2 and 2 seconds")
        if not all(math.isfinite(value) for value in (goal.x, goal.y)):
            raise ValueError("Relocation goal must be finite")
        self.cancel()
        self.goal, self.duration, self.elapsed, self.owner = goal, duration, 0., owner
        self.phase, self.method = "requested", None
        actor = self.actor
        if not actor.power.powered:
            return False
        if not inside(goal, actor.body, world.bounds):
            self.phase = "rejected"
            self._record("rejected", reason="destination_outside_view")
            return False
        outside_origin = not inside(actor.motion.position, actor.body, world.bounds)
        origin = actor.motion.position
        distance_fraction = actor.movement_settings.distance_fraction(origin, goal, world.bounds)
        minimum_flight_fraction = actor.movement_settings.minimum_flight_fraction
        long_move = distance_fraction >= minimum_flight_fraction
        # Local corrections never use afterburners or accumulate a CRT debt.
        teleport_due = long_move and (self.accepted_auto_long_moves+1)//5 > self.accepted_auto_teleports
        # A view resize/zoom can strand the existing position outside the scene.
        # This explicit recovery spends a future CRT slot.
        recovery = style == "auto" and outside_origin
        self.method = ("teleport" if teleport_due or recovery else "boost") if style == "auto" else style
        local_move = not long_move and not outside_origin
        if local_move:
            horizontal, vertical = goal.x != origin.x, goal.y != origin.y
            self.method = ("walk_hover" if horizontal and vertical else
                           "hover" if vertical else "walk" if horizontal else "idle")
        if self.method == "boost" and outside_origin:
            self.phase = "rejected"
            self._record("rejected", reason="origin_outside_view", requested_style=style)
            return False
        self.active = True
        actor.support.detach()
        if style == "auto":
            self.accepted_auto_moves += 1
            self.accepted_auto_long_moves += long_move or recovery
            self.accepted_auto_teleports += self.method == "teleport"
        self._record("request", goal=[goal.x, goal.y], requested_style=style,
                     origin=[origin.x, origin.y], distance_px=math.hypot(goal.x-origin.x, goal.y-origin.y),
                     distance_fraction=distance_fraction,
                     minimum_flight_fraction=minimum_flight_fraction,
            auto_teleport_eligible=(long_move or recovery) if style == "auto" else None,
                     auto_sequence=self.accepted_auto_moves if style == "auto" else None,
                     auto_long_sequence=self.accepted_auto_long_moves if style == "auto" else None,
                     auto_teleports=self.accepted_auto_teleports if style == "auto" else None,
                     reason="origin_outside_view" if recovery else None,
                     route_legs=(int(goal.x != origin.x)+int(goal.y != origin.y) or 1)
                         if local_move else 1 if self.method == "boost" else 0)
        if local_move:
            self.phase = "local"
            actor.motion.request_local_travel(goal, world, duration=duration)
        elif self.method == "boost":
            self.phase = "boost"
            actor.motion.request_boost(goal, world, duration=duration)
        else:
            self._start_teleport(duration)
        return True

    def _start_teleport(self, remaining):
        actor = self.actor
        actor.motion.stop()
        actor.motion_frame = actor.motion.frame
        actor.robot.set_boost_level(0.)
        actor.robot.thrust = 0.
        actor.robot.setTransform(QTransform())
        self.method, self.phase = "teleport", "disappearing"
        self._dispose_destination()
        self._teleport_start = self.elapsed
        self._teleport_duration = remaining
        self._off_end = self.elapsed + remaining * .44
        actor.power.set_power(False, duration=remaining * .44)
        self.destination_power = ScreenPower(initially_on=False)
        self.destination_power.set_power(True, duration=remaining)
        self.destination_flare = DestinationFlare()
        self.destination_flare.setScale(actor.character_scale)
        self.destination_flare.setPos(
            self.goal.x, self.goal.y - (actor.FOOT_Y + 78) * actor.character_scale)
        self.destination_flare.setZValue(actor.robot.zValue() + 1)
        self.destination_flare.set_frame(self.destination_power.frame)
        actor.stage.addItem(self.destination_flare)

    def _dispose_destination(self):
        flare, self.destination_flare = self.destination_flare, None
        self.destination_power = None
        if flare is not None and isValid(flare):
            flare.hide()
            scene = flare.scene()
            if scene is not None:
                scene.removeItem(flare)
            flare.deleteLater()

    def advance(self, seconds, world, *, nearby_world=None):
        if not math.isfinite(seconds) or seconds < 0:
            raise ValueError("Relocation time must be finite and nonnegative")
        if not self.active:
            return
        actor = self.actor
        end = min(self.duration, self.elapsed + max(0., seconds))
        self.frame_consumed = end-self.elapsed
        # UI solids never invalidate free travel; visible view bounds still do.
        if not inside(self.goal, actor.body, world.bounds):
            self._record("interrupted", reason="destination_outside_view")
            self.cancel()
            return
        if self.phase in {"boost", "local"}:
            actor.motion_frame = actor.motion.advance(end-self.elapsed, world,
                                                      nearby_world=nearby_world)
            self.elapsed = end
            if actor.motion.blocked or (not actor.motion.busy and not actor.motion.reached):
                self.cancel()
                return
            if self.elapsed >= self.duration-1e-9:
                if not actor.motion.reached:
                    self._record("interrupted", reason="travel_budget_exhausted")
                    self.cancel()
                    return
                actor.motion.stop()
                actor.motion_frame = actor.motion.frame
                self._finish()
            return
        if self.destination_power is not None:
            self.destination_power.advance(end - self.elapsed)
            if self.destination_flare is not None and isValid(self.destination_flare):
                self.destination_flare.set_frame(self.destination_power.frame)
        # Consume a delayed GUI frame across both CRT phases; never extend the
        # caller's budget by discarding time, and move only at the invisible seam.
        if self.phase == "disappearing":
            boundary = min(end, self._off_end)
            actor.power.advance(max(0., boundary-self.elapsed))
            self.elapsed = boundary
            if boundary >= self._off_end-1e-9:
                actor.motion.place(self.goal, world, allow_overlap=True)
                actor.motion_frame = actor.motion.frame
                actor.robot.setPos(self.goal.x, self.goal.y-actor.FOOT_Y*actor.character_scale)
                if self.owner is actor.approach:
                    actor.facing.body_yaw = actor.facing.head_yaw = 0.
                    actor.robot.body_yaw = actor.robot.head_yaw = 0.
                self.phase = "appearing"
                # Continue the destination light's existing startup at the
                # same phase. Its shell remains invisible until .458R > .44R.
                actor.power.set_power(True, duration=self._teleport_duration)
                actor.power.advance(self.elapsed - self._teleport_start)
                self._dispose_destination()
                self._record("invisible_relocation")
        if self.phase == "appearing":
            actor.power.advance(max(0., end-self.elapsed))
            self.elapsed = end
            if end >= self.duration-1e-9:
                self._finish()

    def _finish(self):
        self._dispose_destination()
        self.active, self.phase = False, "reached"
        self._record("terminal", reached=True)
        self.actor.robot.set_boost_level(0.)

    def cancel(self):
        self._dispose_destination()
        if not self.active:
            return False
        self.active, self.phase = False, "cancelled"
        self.actor.motion.stop()
        self.actor.motion_frame = self.actor.motion.frame
        # A superseding command must not inherit a half-dark CRT or tilted body.
        self.actor.power.set_power(True, duration=.001)
        self.actor.power.advance(2.)
        self.actor.robot.power_frame = self.actor.power.frame
        self.actor.robot.set_boost_level(0.)
        self.actor.robot.thrust = 0.
        self.actor.robot.setTransform(QTransform())
        self._record("terminal", reached=False)
        return True
