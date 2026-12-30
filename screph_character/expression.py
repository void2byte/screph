"""Deterministic expression state driven only by the actor's frame clock."""
from __future__ import annotations

from dataclasses import dataclass, field
import math


EMOTIONS = ("friendly", "happy", "curious", "surprised", "focused", "sleepy")
_BLEND = .18
_FACE_FIELDS = ("eye_scale", "eye_open", "brow_alpha", "brow_left_y",
                "brow_right_y", "brow_left_slope", "brow_right_slope",
                "mouth_width", "mouth_height", "smile")
_FACES = {
    "friendly": (1., 1., 0., -101., -101., 0., 0., 20., 5., .25),
    "happy": (1., .9, 0., -101., -101., 0., 0., 25., 9., 1.),
    "curious": (1., 1., 1., -103., -101., 0., 2., 20., 5., .15),
    "surprised": (1.12, 1., 1., -104., -104., 0., 0., 11., 16., 0.),
    "focused": (1., .82, 1., -101., -101., -2., 2., 17., 3., 0.),
    "sleepy": (1., .12, 0., -101., -101., 0., 0., 18., 3., .05),
}
_NEUTRAL_ARMS = dict(la=112., lf=-18., ra=68., rf=18.)
_DURATIONS = {"success": 1.5, "error": 1.8}
_GESTURES = {
    "success": ({"ra": -10., "rf": 10.}, {"r": "thumbs_up"}),
    "error": ({"la": 155., "lf": -60., "ra": 25., "rf": 60.},
              {"l": "open", "r": "open"}),
    "waiting": ({"la": 70., "lf": -60., "ra": 40., "rf": -120.},
                {"l": "relaxed", "r": "fist"}),
}


def _smooth(value):
    value = max(0., min(1., value))
    return value * value * (3. - 2. * value)


def _mix(start, goal, weight):
    return start + (goal - start) * weight


def _emotion(name):
    if name not in EMOTIONS:
        raise ValueError("Unknown emotion: " + str(name))
    return name


def _seconds(value, *, minimum=0., maximum=None):
    value = float(value)
    if not math.isfinite(value) or value < minimum or (maximum is not None and value > maximum):
        raise ValueError("Seconds must be finite and within the supported range")
    return value


@dataclass(frozen=True)
class ExpressionFrame:
    eye_scale: float = 1.
    eye_open: float = 1.
    brow_alpha: float = 0.
    brow_left_y: float = -101.
    brow_right_y: float = -101.
    brow_left_slope: float = 0.
    brow_right_slope: float = 0.
    mouth_width: float = 20.
    mouth_height: float = 5.
    smile: float = .25
    blink: float = 0.
    head_bob: float = 0.
    head_yaw: float = 0.
    head_tilt: float = 0.
    gesture_angles: dict[str, float] = field(default_factory=dict)
    gesture_hands: dict[str, str] = field(default_factory=dict)
    gesture_weight: float = 0.


class ReactionToken:
    """Opaque identity returned to the owner of one explicit reaction."""
    __slots__ = ()


class ExpressionController:
    """Finite face blends and owner-cancelled reactions; no Qt or wall clock.

    Head values are additive offsets. Arm angles are absolute local rig angles,
    blended by the consumer using gesture_weight. Mouth presets apply only when
    speech does not own the jaw.
    """

    def __init__(self):
        self.reset()

    @property
    def frame(self):
        return self._frame

    @property
    def manual_emotion(self):
        return self._manual

    @property
    def active_kind(self):
        return self._kind

    @property
    def active_token(self):
        return self._token

    @property
    def busy(self):
        return self._kind in _DURATIONS or self._clock < self._settle_until

    @property
    def changing(self):
        """The face blends now, was asked to, or is about to lose a finite emotion."""
        return (self.busy or self._clock < self._face_since + _BLEND
                or self._manual is not None and (self._manual != self._face_goal
                                                 or self._clock > self._manual_until - 2 * _BLEND))

    def set_manual(self, name, seconds=2.4):
        name = _emotion(name)
        duration = _seconds(seconds, minimum=.05, maximum=30.)
        self._manual, self._manual_until = name, self._clock + duration

    def clear_manual(self):
        self._manual = None

    def react(self, kind):
        if kind not in _GESTURES:
            raise ValueError("Unknown reaction: " + str(kind))
        self._kind, self._token = kind, ReactionToken()
        self._reaction_start = self._clock
        self._settle_until = self._clock + _BLEND if kind == "waiting" else self._clock
        return self._token

    def cancel(self, token):
        if token is not self._token or self._token is None:
            return False
        self._kind = self._token = None
        self._settle_until = self._clock + _BLEND
        return True

    def reset(self):
        self._clock = 0.
        self._frame = ExpressionFrame()
        self._manual = self._kind = self._token = None
        self._manual_until = self._reaction_start = self._settle_until = 0.
        self._face_goal = "friendly"
        self._face_start = _FACES["friendly"]
        self._face_since = 0.
        self._head_key = None
        self._head_start = (0., 0., 0.)
        self._head_since = 0.
        self._gesture_key = None
        self._gesture_since = 0.
        self._gesture_start = {}
        self._gesture_goal = {}
        self._gesture_hands = {}
        self._weight_start = self._weight_goal = 0.

    def _configure(self, base, priority, gestures_allowed):
        active = self._token if not priority else None
        if active is not None:
            goal = ("happy" if self._kind == "success" else
                    "surprised" if self._kind == "error" and
                    self._clock < self._reaction_start + .48 else "curious")
        else:
            goal = base if priority else self._manual or base
        if goal != self._face_goal:
            self._face_start = tuple(getattr(self._frame, name) for name in _FACE_FIELDS)
            self._face_goal, self._face_since = goal, self._clock
        if active is not self._head_key:
            self._head_start = (self._frame.head_bob, self._frame.head_yaw, self._frame.head_tilt)
            self._head_key, self._head_since = active, self._clock
            self._settle_until = max(self._settle_until, self._clock + _BLEND)
        gesture = active if gestures_allowed else None
        if gesture is not self._gesture_key:
            self._gesture_start = dict(self._frame.gesture_angles)
            self._weight_start = self._frame.gesture_weight
            self._gesture_key, self._gesture_since = gesture, self._clock
            self._weight_goal = float(gesture is not None)
            if gesture is not None:
                angles, hands = _GESTURES[self._kind]
                self._gesture_goal, self._gesture_hands = dict(angles), dict(hands)
            else:
                # Retain the outgoing pose while its contribution fades away.
                self._gesture_goal = dict(self._gesture_start)
        if not gestures_allowed:
            self._weight_start = self._weight_goal = 0.
            self._gesture_since = self._clock

    def _head_goal(self):
        if self._head_key is None:
            return 0., 0., 0.
        age = self._clock - self._reaction_start
        if self._kind == "waiting":
            return 0., 0., -6.
        if self._kind == "success":
            phase = max(0., min(1., age / .7))
            return 6. * math.sin(math.pi * phase) ** 2, 0., 0.
        phase = max(0., min(1., age / .9))
        return 0., .18 * math.sin(4. * math.pi * phase) * math.sin(math.pi * phase) ** 2, 0.

    def _evaluate(self, gestures_allowed):
        weight = _smooth((self._clock - self._face_since) / _BLEND)
        face = dict(zip(_FACE_FIELDS, (_mix(start, goal, weight) for start, goal in
                                      zip(self._face_start, _FACES[self._face_goal]))))
        head_weight = _smooth((self._clock - self._head_since) / _BLEND)
        head = tuple(_mix(start, goal, head_weight) for start, goal in
                     zip(self._head_start, self._head_goal()))
        gesture_blend = _smooth((self._clock - self._gesture_since) / _BLEND)
        angles = {key: _mix(self._gesture_start.get(key, _NEUTRAL_ARMS[key]),
                            self._gesture_goal.get(key, _NEUTRAL_ARMS[key]), gesture_blend)
                  for key in self._gesture_start.keys() | self._gesture_goal.keys()}
        if gesture_blend >= 1.:
            angles = dict(self._gesture_goal)
        gesture_weight = _mix(self._weight_start, self._weight_goal, gesture_blend)
        if gesture_weight == 0.:
            angles, hands = {}, {}
        else:
            hands = dict(self._gesture_hands)
        # A continuous eyelid envelope leaves the underlying eye shapes intact.
        phase = self._clock % 4.8
        blink = (_smooth((phase - 4.4) / .08) if phase < 4.48 else
                 1. if phase < 4.52 else 1. - _smooth((phase - 4.52) / .14))
        self._frame = ExpressionFrame(**face, blink=blink,
                                      head_bob=head[0], head_yaw=head[1], head_tilt=head[2],
                                      gesture_angles=angles, gesture_hands=hands,
                                      gesture_weight=gesture_weight if gestures_allowed else 0.)

    def advance(self, seconds, base_emotion="friendly", *, priority=False, gestures_allowed=True):
        dt, base = _seconds(seconds), _emotion(base_emotion)
        if not math.isfinite(self._clock + dt):
            raise ValueError("Expression clock must remain finite")
        self._configure(base, priority, gestures_allowed)
        end = self._clock + dt
        # Stop at ownership/face changes so one large step has the same result
        # as smaller steps, including a reaction's finite settlement.
        while self._clock < end:
            events = [end]
            if self._manual is not None:
                events.append(self._manual_until)
            if self._kind in _DURATIONS:
                events.append(self._reaction_start + _DURATIONS[self._kind])
                if self._kind == "error" and self._clock < self._reaction_start + .48:
                    events.append(self._reaction_start + .48)
            self._clock = min(events)
            self._evaluate(gestures_allowed)
            if self._manual is not None and self._clock >= self._manual_until:
                self._manual = None
            if self._kind in _DURATIONS and self._clock >= self._reaction_start + _DURATIONS[self._kind]:
                self._kind = self._token = None
                self._settle_until = self._clock + _BLEND
            self._configure(base, priority, gestures_allowed)
        self._evaluate(gestures_allowed)
        return self._frame
