"""Idle support tracking and short platform-start poses, without a motion owner."""
from __future__ import annotations

from dataclasses import dataclass
import math

from .robot_interactions.geometry import Point, body_rect


@dataclass(frozen=True)
class SupportFrame:
    desired_feet: Point | None = None
    thrust: float = 0.0
    squash: float = 1.0
    knee: float = 0.0
    owns_position: bool = False
    airborne: bool = False
    phase: str = "standing"


class SupportController:
    """Return idle placement proposals; the actor alone applies motion.place.

    Geometry belongs to activity_surfaces. Resolver injection lets the temporal
    response be checked without Qt. Upward platform starts compress the legs;
    downward starts briefly lift the feet and return to the moving edge.
    """

    COMPRESS_SECONDS = .28
    BOUNCE_SECONDS = .36
    BOUNCE_HEIGHT = 6.0
    MOTION_EPSILON = .01
    HOVER_THRUST = .35

    def __init__(self, actor, *, resolver=None, under_feet=None):
        if resolver is None or under_feet is None:
            from .activity_surfaces import resolve_landing, landing_under_feet
            resolver = resolver or resolve_landing
            under_feet = under_feet or landing_under_feet
        self.actor = actor
        self._resolve = resolver
        self._under_feet = under_feet
        self.landing = None
        self._direction = 0
        self._response = ""
        self._elapsed = 0.0
        self._frame = SupportFrame()
        self._probe_age = .25
        self._probe_key = None
        self._forced_hover = False

    @property
    def frame(self):
        return self._frame

    def attach(self, landing):
        self.detach()
        self.landing = landing
        self._frame = SupportFrame(phase="standing")

    def detach(self):
        self._forced_hover = False
        self.landing = None
        self._direction = 0
        self._response = ""
        self._elapsed = 0.0
        self._frame = SupportFrame()
        self._probe_age = .25
        self._probe_key = None

    def force_hover(self):
        """Keep one authored semantic hover stop from attaching to an incidental edge."""
        self.detach()
        self._forced_hover = True
        self._frame = SupportFrame(airborne=True, thrust=self.HOVER_THRUST, phase="hover")

    def update(self, seconds, *, enabled=True):
        """Advance only when the actor permits idle placement.

        dt=0 freezes geometry and pose. Disabled or travelling owners release
        attachment and receive a neutral frame, never competing hover thrust.
        No engine commands, widget mutations, callbacks or timers are issued.
        """
        if not math.isfinite(seconds) or seconds < 0:
            raise ValueError("Support timestep must be finite and nonnegative")
        motion = self.actor.motion
        if not enabled:
            # A gesture/presentation temporarily owns the pose, but does not
            # choose a different semantic stop when it returns the same feet.
            forced_hover = self._forced_hover
            self.detach()
            self._forced_hover = forced_hover
            return self._frame
        if motion.busy or motion.frame.action != "idle":
            self.detach()
            return self._frame
        if seconds == 0:
            return self._frame

        previous = self.landing
        if previous is not None:
            landing = self._resolve(self.actor, previous)
            if landing is None:
                self.detach()
                previous = None
            else:
                self.landing = landing
        self._probe_age += seconds
        if self.landing is None and not self._forced_hover:
            world = getattr(self.actor, "world", None)
            local_stamp = (world.geometry_stamp(body_rect(motion.position, self.actor.body).expanded(1))
                           if world is not None else None)
            probe_key = (motion.position, getattr(self.actor, "body", None), local_stamp)
            if self._probe_age >= .25 or probe_key != self._probe_key:
                self._probe_age, self._probe_key = 0., probe_key
                landing = self._under_feet(self.actor, motion.position, tolerance=1.0)
                if landing is not None:
                    self.attach(landing)

        if self.landing is None:
            self._frame = SupportFrame(airborne=True, thrust=self.HOVER_THRUST,
                                       phase="hover")
            return self._frame

        direction = 0
        if previous is not None:
            delta = self.landing.feet.y - previous.feet.y
            direction = (-1 if delta < -self.MOTION_EPSILON else
                         1 if delta > self.MOTION_EPSILON else 0)
        if direction and direction != self._direction:
            self._response = "compress" if direction < 0 else "bounce"
            self._elapsed = 0.0
        self._direction = direction
        self._elapsed += seconds
        feet = self.landing.feet
        phase, squash, knee, airborne, thrust = "standing", 1.0, 0.0, False, 0.0
        if self._response == "compress" and self._elapsed < self.COMPRESS_SECONDS:
            amount = (1 - self._elapsed / self.COMPRESS_SECONDS) ** 2
            phase, squash, knee = "compress", 1 - .10 * amount, 16 * amount
        elif self._response == "bounce" and self._elapsed < self.BOUNCE_SECONDS:
            progress = self._elapsed / self.BOUNCE_SECONDS
            amount = math.sin(math.pi * progress) ** 2
            feet = Point(feet.x, feet.y - self.BOUNCE_HEIGHT * amount)
            phase, knee, airborne, thrust = "bounce", 8 * amount, True, .18 * amount
        else:
            self._response = ""
        self._frame = SupportFrame(feet, thrust, squash, knee, True, airborne, phase)
        return self._frame
