"""Finite authoring gestures on the existing actor presentation clock."""
from __future__ import annotations

import math

from PySide6.QtCore import QObject
from PySide6.QtWidgets import QWidget

from .presentation.recovery import NEUTRAL_ANGLES, PoseSample, natural_palm_angle
from .presentation.targets import WidgetTarget
from .action_catalog import ACTION_BY_NAME, EDITOR_ACTIONS, TARGET_ACTIONS
from .scripted_motion import envelope, sample
from .scripted_motion import smooth


def apply_gesture(name, elapsed, side, angles, hands, *, duration=None):
    """Shared rig mathematics for ordinary commands and editor previews."""
    entry = dict(angles)
    if name == "wave":
        angles.update({side+"a": -15 if side == "r" else 195,
                       side+"f": (-1 if side == "r" else 1)*(70-15*math.sin(elapsed*8))})
        hands[side] = "wave"
    elif name == "celebrate":
        angles.update(la=220, lf=-15, ra=-40, rf=15)
        hands.update(l="open", r="peace")
    elif name in {"thumbs_up", "peace"}:
        upper, lower = (-10, 10) if name == "thumbs_up" else (-20, -55)
        angles.update({side+"a": upper if side == "r" else 180-upper,
                       side+"f": lower if side == "r" else -lower})
        hands[side] = name
    if duration is not None:
        weight = envelope(elapsed/max(.05, duration))
        for key in ("la", "lf", "ra", "rf"):
            angles[key] = entry[key]+((angles[key]-entry[key]+180)%360-180)*weight
        if weight < .2:
            hands.update(l="relaxed", r="relaxed")


class EditorAction(QObject):
    allows_incidental_gaze = True

    def __init__(self, actor):
        super().__init__(actor)
        self.actor = actor
        self.state = "idle"
        self._elapsed = 0.
        self.target = None
        self.records = []
        self.run_id = 0

    @property
    def busy(self):
        return self.state != "idle"

    def start(self, name, seconds=None, *, target=None, reduced_motion=False):
        if name not in EDITOR_ACTIONS:
            raise ValueError("Unknown editor character action: "+str(name))
        seconds = ACTION_BY_NAME[name].seconds if seconds is None else seconds
        if not math.isfinite(seconds) or seconds <= 0:
            raise ValueError("Editor action duration must be positive and finite")
        if name in TARGET_ACTIONS and not isinstance(target, QWidget):
            raise ValueError("This character action requires a visible widget target")
        actor = self.actor
        if actor._stopped or not actor.power.powered or actor.power.busy or not actor.isVisible():
            return False
        pending = WidgetTarget(target, actor) if target is not None else None
        if pending is not None and not pending.valid():
            pending.close()
            pending.deleteLater()
            return False
        entry = (PoseSample.capture(actor) if actor.presentation.external is self
                 or (actor.presentation.recovery is not None
                     and actor.presentation.recovery.follows_base
                     and abs(actor.robot.scale()/actor.character_scale-1.) < 1e-7) else None)
        # Superseded presentation/drag ownership is released before capturing
        # the stable anchor. The action never inherits a held snapshot's scale.
        actor.presentation.attach_external(self)
        self._position_was_owned = actor.editor_position_owned
        actor.editor_drag.position_owned = True
        self._home = PoseSample.capture(actor)
        self._entry = entry or self._home
        self._emotion = actor.robot.emotion
        self._props = actor.robot.action_props
        self._reach = actor.robot.arm_reach
        self._reduced_motion = bool(reduced_motion)
        self.target = pending
        if pending is not None:
            pending.invalidated.connect(self._target_gone)
            actor.target_snapshot = pending.snapshot()
        self._name, self._seconds, self._elapsed = name, seconds, 0.
        self.run_id += 1
        self._side = actor.robot.near_side
        self.state = "editor_"+name
        self._render()
        actor.presentation._state(self.state)
        return True

    def _target_gone(self, *_):
        self.dispose("target-unavailable")

    def _render(self, seconds=0.):
        actor, robot = self.actor, self.actor.robot
        # The source frame has already resolved semantic action attention. A
        # hand performance must not turn the head away from a scheduled click.
        self._home.apply(actor)
        robot.set_arm_reach(1.)
        robot.set_boost_level(0.)
        robot.holding = False
        robot.hand_angles = {}
        target, region = None, None
        if self.target is not None:
            snapshot = actor.target_snapshot
            if not snapshot.available:
                self.dispose("target-unavailable")
                return
            local = robot.mapFromScene(snapshot.point)
            target = local.x(), local.y()
            rect = robot.mapRectFromScene(snapshot.rect) if snapshot.rect is not None else None
            if rect is not None:
                region = rect.left(), rect.top(), rect.right(), rect.bottom()
        fraction = self._elapsed/self._seconds
        frame = sample(self._name, fraction, self._seconds, side=self._side,
                       target=target, region=region, reduced_motion=self._reduced_motion)
        weight = envelope(fraction)
        # Replacement starts at the visible pose; its durable anchor is still
        # the home pose captured after the previous owner was released.
        entry_weight = 1-smooth(fraction/.16)
        values = {key: value+(self._entry.values[key]-value)*entry_weight
                  for key, value in self._home.values.items()}
        for key, value in frame.angles.items():
            initial = values[key]
            values[key] = initial+((value-initial+180)%360-180)*weight
        values.update(lean=values["lean"]+frame.lean*weight,
                      y=values["y"]+frame.bob*weight,
                      squash=values["squash"]*(1+(frame.squash-1)*weight),
                      head_pitch=values["head_pitch"]+frame.pitch*weight,
                      face_tilt=values["face_tilt"]+frame.tilt*weight,
                      head_yaw=values["head_yaw"]+frame.yaw*weight)
        hands = (self._entry.hands if entry_weight > .8 else
                 frame.hands if weight > .2 else self._home.hands)
        PoseSample(values, hands=hands).apply(actor)
        palms = {}
        for side in ("l", "r"):
            key = "palm_"+side
            home = self._home.values[key]
            goal = frame.palms.get(side, natural_palm_angle(robot, side))
            palm = home+((goal-home+180)%360-180)*weight
            palm += ((self._entry.values[key]-home+180)%360-180)*entry_weight
            palms[side] = palm
        robot.hand_angles = palms
        robot.set_action_props(frame.props)
        if actor.gaze_target is not None or self.target is not None:
            actor._advance_attention(seconds)
        robot.emotion = ACTION_BY_NAME[self._name].emotion
        self.phase = frame.phase
        actor._update_foreground()

    def advance_frame(self, seconds):
        if not self.busy:
            return
        self._elapsed = min(self._seconds, self._elapsed+seconds)
        if self._elapsed >= self._seconds-1e-10:
            self.dispose("completed")
        else:
            self._render(seconds)

    def finish(self):
        self.dispose("cancelled")

    def dispose(self, reason):
        if not self.busy:
            return
        actor = self.actor
        standalone = actor.presentation.external is self
        visible = PoseSample.capture(actor)
        visible.velocities = dict(actor.presentation.visible_pose.velocities)
        self.state = "idle"
        self._home.apply(actor)
        actor.robot.emotion = self._emotion
        actor.robot.set_arm_reach(self._reach)
        actor.robot.set_action_props(self._props)
        actor.editor_drag.position_owned = self._position_was_owned
        target, self.target = self.target, None
        if target is not None:
            target.invalidated.disconnect(self._target_gone)
            target.close()
            target.deleteLater()
        self.records.append({"action": self._name, "seconds": self._seconds,
                             "run_id": self.run_id,
                             "actual_seconds": self._elapsed, "reason": str(reason),
                             "duration_matches": abs(self._elapsed-self._seconds) <= 1e-9,
                             "reduced_motion": self._reduced_motion})
        del self.records[:-64]
        actor.presentation.detach_external(self)
        if (standalone and str(reason) != "completed" and not actor._stopped
                and actor.power.powered and actor.isVisible()):
            actor.presentation.begin_performance_handoff(visible, self._home)
        actor._update_foreground()
