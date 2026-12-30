"""Target values and bounded gaze, advanced by the actor's single frame clock."""
from __future__ import annotations

from dataclasses import dataclass
import math

from PySide6.QtCore import QPointF, QRectF


@dataclass(frozen=True)
class TargetSnapshot:
    """One resolved source per frame; no QWidget or callback is read by paint."""

    identity: object
    point: QPointF | None
    rect: QRectF | None = None

    def __post_init__(self):
        if self.point is not None:
            point = QPointF(self.point)
            if not math.isfinite(point.x()) or not math.isfinite(point.y()):
                raise ValueError("Target coordinates must be finite")
            object.__setattr__(self, "point", point)
        if self.rect is not None:
            object.__setattr__(self, "rect", QRectF(self.rect))

    @property
    def available(self):
        return self.point is not None


def _spring(value, speed, goal, seconds, frequency):
    """Exact critically damped step for a constant goal, preserving velocity."""
    distance = value-goal
    c = speed+frequency*distance
    decay = math.exp(-frequency*seconds)
    return goal+(distance+c*seconds)*decay, (speed-frequency*c*seconds)*decay


MAX_HEAD_PITCH = 22.0


def gaze_pose(dx, dy, head_weight=1.):
    """Pupils, head yaw, tilt and pitch for a point relative to the eyes, in rig units."""
    # Keep pupils inside both the animated square and diamond outlines.
    return (2.6*math.tanh(dx/100.), 2.*math.tanh(dy/100.), .38*head_weight*math.tanh(dx/140.),
            3.*head_weight*math.tanh(dx/140.), MAX_HEAD_PITCH*head_weight*math.tanh(dy/180.))


class AttentionController:
    HEAD_LEAD = .10
    HAND_LEAD = .20
    HAND_BLEND = .25
    JUMP_DISTANCE = 100.0

    def __init__(self):
        self.identity = None
        self.age = 0.0
        self.look = QPointF()
        self.head_yaw = self.face_tilt = 0.0
        self.head_pitch = 0.0
        self._point = None
        self._velocity = dict(x=0., y=0., head=0., tilt=0., pitch=0.)
        self._settling = False

    @property
    def settled(self):
        """The eyes and head have arrived: a still target needs no further frames."""
        if self.identity is None:
            return not self._settling
        return self.age > self.HAND_LEAD+self.HAND_BLEND and max(map(abs, self._velocity.values())) < .05

    def sync(self, look, head_yaw, face_tilt, head_pitch):
        """Rebase on the rendered pose after a presentation/recovery handoff."""
        self.look = QPointF(look)
        self.head_yaw, self.face_tilt = head_yaw, face_tilt
        self.head_pitch = head_pitch

    def observe(self, snapshot, *, jump_distance=JUMP_DISTANCE):
        """Keep acquisition for a stable identity; retarget jumps from current pose."""
        if not snapshot.available:
            self.release()
            return False
        changed = self.identity != snapshot.identity or self._point is None
        jumped = self._point is not None and math.hypot(
            snapshot.point.x()-self._point.x(), snapshot.point.y()-self._point.y()) > jump_distance
        if changed or jumped:
            self.age = 0.
        self.identity, self._point = snapshot.identity, QPointF(snapshot.point)
        self._settling = True
        return changed or jumped

    def release(self, *, immediate=False):
        self.identity, self._point, self.age = None, None, 0.
        if immediate:
            self.look = QPointF()
            self.head_yaw = self.face_tilt = 0.
            self.head_pitch = 0.
            self._velocity = dict(x=0., y=0., head=0., tilt=0., pitch=0.)
            self._settling = False

    def advance(self, seconds, *, local_point=None, viewer=False, base_head=0., base_tilt=0.,
                head_weight=1., soft=False):
        dt = max(0., seconds)
        active = self.identity is not None and local_point is not None
        if not active and not self._settling:
            self.look = QPointF()
            self.head_yaw, self.face_tilt = base_head, base_tilt
            self.head_pitch = 0.
            return
        old_age = self.age
        if active:
            self.age += dt
        if active and not viewer:
            x, y, head, tilt, pitch = gaze_pose(local_point.x(), local_point.y()+85., head_weight)
        else:
            x = y = 0.
            head, tilt = (0., 0.) if active else (base_head, base_tilt)
            pitch = 0.
        eye_frequency, head_frequency = (20., 8.) if soft else (32., 15.)
        px, self._velocity['x'] = _spring(self.look.x(), self._velocity['x'], x, dt, eye_frequency)
        py, self._velocity['y'] = _spring(self.look.y(), self._velocity['y'], y, dt, eye_frequency)
        self.look = QPointF(max(-2.6, min(2.6, px)), max(-2., min(2., py)))
        head_dt = max(0., dt-max(0., self.HEAD_LEAD-old_age)) if active else dt
        self.head_yaw, self._velocity['head'] = _spring(self.head_yaw, self._velocity['head'], head, head_dt, head_frequency)
        self.face_tilt, self._velocity['tilt'] = _spring(self.face_tilt, self._velocity['tilt'], tilt, head_dt, head_frequency)
        self.head_pitch, self._velocity['pitch'] = _spring(self.head_pitch, self._velocity['pitch'], pitch, head_dt, head_frequency)
        self.head_yaw = max(-1., min(1., self.head_yaw))
        self.face_tilt = max(-8., min(8., self.face_tilt))
        self.head_pitch = max(-MAX_HEAD_PITCH, min(MAX_HEAD_PITCH, self.head_pitch))
        if not active and abs(px)+abs(py)+abs(self.head_yaw-base_head)+abs(self.face_tilt-base_tilt)+abs(self.head_pitch) < 1e-5:
            self._settling = False
