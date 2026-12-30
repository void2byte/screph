"""Plays one skit on the frame clock of the actor and keeps its picture inside the actor's own damage."""
from __future__ import annotations

import math

from PySide6.QtCore import QObject, QPointF, QRectF
from PySide6.QtGui import QPainter, QPicture, QTransform
from PySide6.QtWidgets import QGraphicsItem

from ..attention import gaze_pose
from ..lip_sync.analysis import MouthPose
from ..presentation.recovery import NEUTRAL_ANGLES, PoseSample
from ..robot_projection import YawProjection
from ..scripted_motion import aim_hand, smooth
from .skit import FLOOR, Place

BLEND = .25  # seconds from the pose of the figure into the skit and back
# Degrees a second. A limb or a head that a skit moves to another position at once still travels there.
SPEEDS = {**dict.fromkeys(NEUTRAL_ANGLES, 1100.), "lean": 300., "face_tilt": 180., "head_pitch": 120.}


class SkitLayer(QGraphicsItem):
    """A recorded picture. An error in a skit happens while recording, never inside a paint event."""

    def __init__(self, z):
        super().__init__()
        self.setZValue(z)
        self.picture = QPicture()
        self.bounds = QRectF()
        self.robot = None

    def show_picture(self, picture, robot=None):
        self.prepareGeometryChange()
        self.picture, self.robot = picture, robot
        self.bounds = QRectF(picture.boundingRect()).adjusted(-3, -3, 3, 3)
        if robot is not None:
            self.bounds = self.bounds.united(robot.mapRectToItem(self, QRectF(-155, -145, 310, 280)))
        self.setVisible(robot is not None or not picture.boundingRect().isEmpty())
        self.update()

    def boundingRect(self):
        return self.bounds

    def paint(self, painter, option, widget=None):
        painter.save()
        self.picture.play(painter)  # leaves its own transform behind, a mirrored picture leaves the mirror
        painter.restore()
        if self.robot is not None:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setTransform(self.robot.itemTransform(self)[0], True)
            self.robot.paint_hands(painter)


def _record(draw, t, place):
    picture = QPicture()
    painter = QPainter(picture)
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        if place.mirrored:
            painter.scale(-1, 1)
        draw(painter, t, place)
    finally:
        painter.end()
    return picture


def _body(pose):
    """Rig units of the figure to rig units of the place: the feet are the pivot, as in the actor."""
    return (QTransform().translate(pose.x, pose.y + FLOOR).rotate(pose.lean)
            .scale(pose.size, pose.squash * pose.size).translate(0, -FLOOR))


def _facing(turn):
    """Quarter turns to the yaw of the rig and whether it shows its back."""
    turn = (turn + 2) % 4 - 2
    if abs(turn) <= 1:
        return turn, False
    return (turn - 2 if turn > 0 else turn + 2), True


def _other(side):
    return "l" if side == "r" else "r"


def _mirror(pose):
    pose.angles = {_other(key[0]) + key[1]: 180 - value if key[1] in "al" else -value
                   for key, value in pose.angles.items()}
    pose.hands = {_other(side): hand for side, hand in pose.hands.items()}
    pose.palms = {_other(side): 180 - angle for side, angle in pose.palms.items()}
    for name in ("x", "lean", "spin", "turn", "yaw", "tilt"):
        setattr(pose, name, -getattr(pose, name))


class SkitPlayer(QObject):
    """An external owner of the pose, like the authored gestures. One skit at a time."""

    target = None

    def __init__(self, actor):
        super().__init__(actor)
        self.actor = actor
        self.state = "idle"
        self.skit = None
        self.elapsed = 0.
        self._layers = ()

    @property
    def busy(self):
        return self.skit is not None

    def start(self, skit, resolve, sight=None):
        """``resolve`` gives the object in scene coordinates for every frame, None ends the skit."""
        actor = self.actor
        if actor._stopped or not actor.power.powered or actor.power.busy or not actor.isVisible():
            return False
        if resolve() is None:
            return False
        actor.presentation.attach_external(self)
        self._home = PoseSample.capture(actor)
        self._emotion = actor.robot.emotion
        self._resolve, self._sight = resolve, sight
        self.skit, self.elapsed = skit, 0.
        self._last = None
        self._stay = QPointF(0, 0)
        self.state = "skit_" + skit.name
        if not self._layers:
            self._layers = SkitLayer(-1), SkitLayer(1)
            for layer in self._layers:
                layer.hide()
                actor.stage.addItem(layer)
        self._render()
        return True

    def seek(self, seconds):
        """Show another moment. The next frame continues from it."""
        if self.busy:
            self.elapsed = max(0., min(self.skit.seconds, seconds))
            self._last = None

    def advance_frame(self, seconds):
        if not self.busy:
            return
        self.elapsed += seconds
        if self.elapsed >= self.skit.seconds:
            self._home.values["x"] += self._stay.x()
            self._home.values["y"] += self._stay.y()
            self.dispose("completed")
        else:
            self._render(seconds)

    def finish(self):
        self.dispose("cancelled")

    def _render(self, seconds=0.):
        actor, robot = self.actor, self.actor.robot
        area = self._resolve()
        if area is None or area.isEmpty():
            self.dispose("target-unavailable")
            return
        t, skit, home, scale = self.elapsed, self.skit, self._home.values, actor.character_scale
        origin = QPointF(home["x"], home["y"])
        area = QRectF((area.topLeft() - origin) / scale, (area.bottomRight() - origin) / scale)
        mirrored = area.center().x() < 0
        if mirrored:
            area = QRectF(-area.right(), area.top(), area.width(), area.height())
        view = QRectF(actor.rect())
        room = QRectF((view.topLeft() - origin) / scale, (view.bottomRight() - origin) / scale)
        if mirrored:
            room = QRectF(-room.right(), room.top(), room.width(), room.height())
        self._place = place = Place(area, mirrored, self._sight, room)
        pose = skit.pose(t, place)
        if pose.spin:
            # The rig turns around its feet. Bring the middle of the body back to where it was.
            angle, middle = math.radians(pose.spin), FLOOR * pose.size
            pose.x -= middle * math.sin(angle)
            pose.y -= middle * (1 - math.cos(angle))
        pose.lean += pose.spin
        inward = _body(pose).inverted()[0]
        yaw, behind = _facing(pose.turn)
        shoulder = 32 * (1 - YawProjection(yaw, 84).cosine)
        for side, point in pose.reaches.items():
            hand = pose.hands[side]
            local = inward.map(point)
            aim_hand(pose, side, (local.x() + (shoulder if side == "r" else -shoulder), local.y()), pointing=hand == "point")
            pose.hands[side] = hand
        look = head = tilt = pitch = 0.
        eyes = 0.
        if pose.watch is not None:
            local = inward.map(pose.watch)
            look, eyes, head, tilt, pitch = gaze_pose(local.x(), local.y() + 85.)
        if mirrored:
            _mirror(pose)
            look, head, tilt, yaw = -look, -head, -tilt, -yaw
        weight = smooth(t / BLEND) * smooth((skit.seconds - t) / BLEND)
        stay = QPointF(0, 0)  # at the end the pose fades out where the skit has brought the figure
        if t > skit.seconds / 2:
            stay = skit.arrival(place) or stay
            if mirrored:
                stay = QPointF(-stay.x(), stay.y())
        self._stay = stay * scale
        values = dict(home)
        for key in NEUTRAL_ANGLES:
            values[key] += ((pose.angles[key] - values[key] + 180) % 360 - 180) * weight
        values.update(x=home["x"] + (stay.x() + (pose.x - stay.x()) * weight) * scale,
                      y=home["y"] + (stay.y() + (pose.y - stay.y()) * weight) * scale,
                      log_zoom=home["log_zoom"] + math.log(max(.02, pose.size)) * weight,
                      lean=home["lean"] + (pose.lean - pose.spin) * weight,
                      squash=home["squash"] * (1 + (pose.squash - 1) * weight),
                      body_yaw=home["body_yaw"] * (1 - weight) + yaw * weight,
                      # The head leads the body only within a quarter turn, behind it follows.
                      head_yaw=home["head_yaw"] * (1 - weight)
                      + max(-1., min(1., yaw if behind else yaw + (pose.yaw + head) * (1 - abs(yaw)))) * weight,
                      face_tilt=home["face_tilt"] + (pose.tilt + tilt) * weight,
                      head_pitch=home["head_pitch"] + (pose.pitch + pitch) * weight,
                      look_x=home["look_x"] * (1 - weight) + look * weight,
                      look_y=home["look_y"] * (1 - weight) + eyes * weight,
                      thrust=home["thrust"] * (1 - weight) + pose.thrust * weight)
        if self._last is not None and seconds > 0:
            for key, speed in SPEEDS.items():
                step, before = speed * seconds, self._last[key]
                values[key] = before + max(-step, min(step, (values[key] - before + 180) % 360 - 180))
        self._last = {key: values[key] for key in SPEEDS}
        values["lean"] += pose.spin * weight
        # The actor scales the figure around its middle and leans it around the feet of the full size.
        # Here a small figure stands where the full one would.
        lost = FLOOR * scale * (1 - math.exp(values["log_zoom"] - home["log_zoom"])) * values["squash"]
        values["x"] -= math.sin(math.radians(values["lean"])) * lost
        values["y"] += math.cos(math.radians(values["lean"])) * lost
        robot.flat_limbs, robot.from_behind = True, behind and weight > .5
        PoseSample(values, hands=pose.hands if weight > .2 else self._home.hands).apply(actor)
        robot.holding = pose.grip and weight > .2
        clip = None
        if pose.shown is not None:
            outward = QTransform().translate(origin.x(), origin.y()).scale(-scale if mirrored else scale, scale)
            clip = robot.mapFromScene(outward.map(pose.shown))
        robot.set_shown(clip)
        robot.hand_angles = {side: angle for side, angle in pose.palms.items()} if weight > .2 else {}
        robot.emotion = pose.emotion
        if pose.mouth is not None:
            robot.mouth = MouthPose(pose.mouth)
        for side in ("l", "r"):
            wrist = (robot.mapToScene(robot.wrist(side)) - origin) / scale
            place.hands[_other(side) if mirrored else side] = QPointF(-wrist.x() if mirrored else wrist.x(), wrist.y())
        flip = QTransform.fromScale(-1 if mirrored else 1, 1)
        place.head = flip * robot.head_transform() * robot.sceneTransform() * QTransform.fromTranslate(
            -origin.x(), -origin.y()) * QTransform.fromScale(1 / scale, 1 / scale) * flip
        behind, front = _record(skit.behind, t, place), _record(skit.front, t, place)
        for layer in self._layers:
            layer.setPos(origin)
            layer.setScale(scale)
        self._layers[0].show_picture(behind)
        self._layers[1].show_picture(front, robot if robot.holding else None)

    def dispose(self, reason):
        if not self.busy:
            return
        actor = self.actor
        visible = PoseSample.capture(actor)
        self.skit, self.state = None, "idle"
        for layer in self._layers:
            layer.hide()
        self._home.apply(actor)
        actor.robot.holding = actor.robot.flat_limbs = actor.robot.from_behind = False
        actor.robot.set_shown(None)
        actor.robot.emotion = self._emotion
        standalone = actor.presentation.external is self
        actor.presentation.detach_external(self)
        if standalone and str(reason) != "completed" and not actor._stopped and actor.power.powered and actor.isVisible():
            actor.presentation.begin_performance_handoff(visible, self._home)
        actor._update_foreground()


__all__ = ["SkitPlayer"]
