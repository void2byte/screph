"""Finite pose handoff, evaluated only by the actor's existing frame clock."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
import math

from PySide6.QtCore import QPointF
from PySide6.QtGui import QTransform


class PresentationReason(StrEnum):
    CANCELLED = "cancelled"
    COMPLETED = "completed"
    REPLACED = "replaced"
    COMMAND = "command"
    WALK = "walk"
    JUMP = "jump"
    PLACE = "place"
    STOP = "stop"
    POWER = "power"
    HIDDEN = "hidden"
    HOST_HIDDEN = "host-hidden"
    TARGET_DESTROYED = "target-destroyed"
    TARGET_UNAVAILABLE = "target-unavailable"
    TARGET_BUSY = "target-busy"


PALM_CHANNELS = frozenset({"palm_l", "palm_r"})
ANGLE_CHANNELS = frozenset({"la", "lf", "ra", "rf", "ll", "lk", "rl", "rk", "lean", "face_tilt", "head_pitch"}) | PALM_CHANNELS
ARM_CHANNELS = frozenset({"la", "lf", "ra", "rf"})
NEUTRAL_ANGLES = dict(la=112., lf=-18., ra=68., rf=18., ll=96., lk=-6., rl=84., rk=6.)


def natural_palm_angle(robot, side):
    """Match the effective forearm direction used by BrandRobot's hand paint."""
    if robot.body_yaw or robot.holding:
        _, elbow, wrist = robot._arm_points(side)
        delta = wrist-elbow
        return math.degrees(math.atan2(delta.y(), delta.x()))
    return robot.angles.get(side+"a", 110 if side == "l" else 70)+robot.angles.get(side+"f", -20 if side == "l" else 20)


@dataclass
class PoseSample:
    values: dict[str, float]
    velocities: dict[str, float] = field(default_factory=dict)
    hands: dict[str, str] = field(default_factory=dict)

    @classmethod
    def capture(cls, actor):
        robot = actor.robot
        transform = robot.transform()
        values = dict(NEUTRAL_ANGLES)
        values.update(robot.angles)
        values.update(x=robot.x(), y=robot.y(), log_zoom=math.log(max(1e-6, robot.scale()/actor.character_scale)),
                      body_yaw=robot.body_yaw, head_yaw=robot.head_yaw, face_tilt=robot.face_tilt,
                      head_pitch=robot.head_pitch,
                      look_x=robot.look.x(), look_y=robot.look.y(),
                      thrust=robot.thrust, jet_x=robot.jet_vector.x(), jet_y=robot.jet_vector.y(),
                      lean=math.degrees(math.atan2(transform.m12(), transform.m11())),
                      squash=math.hypot(transform.m21(), transform.m22()))
        values.update({"palm_"+side: robot.hand_angles.get(side, natural_palm_angle(robot, side))
                       for side in ("l", "r")})
        return cls(values, hands=dict(robot.hands))

    def measure_velocity(self, previous, seconds):
        if previous is not None and seconds > 0:
            self.velocities = {}
            for key, value in self.values.items():
                delta = value-previous.values.get(key, value)
                if key in ANGLE_CHANNELS:
                    delta = (delta+180)%360-180
                self.velocities[key] = delta/seconds
        return self

    def apply(self, actor, *, pose_only=False):
        robot, v = actor.robot, self.values
        if not pose_only:
            robot.setPos(QPointF(v["x"], v["y"]))
            robot.setScale(actor.character_scale*math.exp(v["log_zoom"]))
        pivot = actor.FOOT_Y*actor.character_scale
        robot.setTransform(QTransform().translate(0, pivot).rotate(v["lean"])
                           .scale(1, max(.1, v["squash"])).translate(0, -pivot))
        robot.body_yaw, robot.head_yaw = v["body_yaw"], v["head_yaw"]
        robot.face_tilt = v["face_tilt"]
        robot.head_pitch = v["head_pitch"]
        robot.look = QPointF(v["look_x"], v["look_y"])
        if not pose_only:
            robot.thrust = max(0., min(1., v["thrust"]))
            robot.jet_vector = QPointF(v["jet_x"], v["jet_y"])
        robot.pose({key: v[key] for key in NEUTRAL_ANGLES}, self.hands)
        # Keep the rendered palm continuous while free arms settle. Once it
        # matches the current rig, its natural direction takes ownership again.
        robot.hand_angles = {side: v["palm_"+side] for side in ("l", "r")
                             if abs((v["palm_"+side]-natural_palm_angle(robot, side)+180)%360-180) > 1e-7}


@dataclass
class Recovery:
    """Hermite to an evolving base, with exact initial value and velocity.

    The moving goal's velocity is included in the derivative. The base keeps
    advancing its own phase; this transition never owns speech or widget motion.
    """
    start: PoseSample
    duration: float
    plane_home: QPointF
    follows_base: bool = False
    elapsed: float = 0.
    release_time: float = 0.
    contact: bool = False
    pose_only: bool = False

    @property
    def finished(self):
        return self.elapsed >= self.duration

    def sample(self, goal: PoseSample) -> PoseSample:
        values, velocities = {}, {}
        for key, target in goal.values.items():
            initial = self.start.values.get(key, target)
            # The revoked free gesture's measured last-frame velocity can be
            # large at its first ready frame. A cosmetic settle uses a bounded
            # shortest arc from the visible pose, not continued gesture motion.
            speed = 0. if self.pose_only else self.start.velocities.get(key, 0.)
            duration, elapsed = self.duration, self.elapsed
            if self.contact and key in ARM_CHANNELS | PALM_CHANNELS | {"body_yaw", "head_yaw"}:
                if elapsed <= self.release_time:
                    values[key], velocities[key] = initial, 0.
                    continue
                duration -= self.release_time
                elapsed -= self.release_time
                speed = 0.
            if key in ANGLE_CHANNELS:
                target = initial+(target-initial+180)%360-180
            u = min(1., max(0., elapsed/duration))
            h00 = 2*u**3-3*u**2+1
            h10 = u**3-2*u**2+u
            d00 = (6*u*u-6*u)/duration
            d10 = 3*u*u-4*u+1
            values[key] = h00*initial+h10*duration*speed+(1-h00)*target
            velocities[key] = d00*(initial-target)+d10*speed+(1-h00)*goal.velocities.get(key, 0.)
        # A free visual handoff retains its discrete hand shape while the arm
        # lowers, then gives the idle rig its relaxed hand at completion.
        held = ((self.contact and self.elapsed < self.release_time)
                or (self.pose_only and not self.finished))
        return PoseSample(values, velocities, dict(self.start.hands if held else goal.hands))
