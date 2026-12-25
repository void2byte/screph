"""One cancellable presentation session, advanced by the actor's existing clock."""
from __future__ import annotations

from dataclasses import dataclass
import math
from weakref import WeakSet

from PySide6.QtCore import QObject, QPointF, QRectF, Signal
from PySide6.QtGui import QTransform
from shiboken6 import isValid

from .host import PresentationHost
from .items import HandOverlay, SnapshotItem
from .recovery import NEUTRAL_ANGLES, PoseSample, PresentationReason, Recovery
from .targets import WidgetTarget
from ..attention import TargetSnapshot


def ease(value):
    value = min(1.0, max(0.0, value))
    return value*value*(3-2*value)


def mix(a, b, value):
    return a+(b-a)*ease(value)


def blend_rect(a, b, value):
    return QRectF(mix(a.topLeft(), b.topLeft(), value),
                  a.size()+(b.size()-a.size())*ease(value))


@dataclass
class Session:
    kind: str
    plane_home: QPointF
    target: WidgetTarget | None
    hold: float
    scale: float
    entry: Recovery
    elapsed: float = 0.0
    impulse_sent: bool = False
    snapshot_elapsed: float = 0.0
    nominal: PoseSample | None = None
    motion_velocity: dict[str, float] | None = None


class PresentationController(QObject):
    changed = Signal(str)

    def __init__(self, actor):
        super().__init__(actor)
        self.actor = actor
        self.session = None
        self.recovery = None
        self._retiring_target = None
        self._base_pose = None
        self.visible_pose = PoseSample.capture(actor)
        self.state = "idle"
        self.zoom = 1.0
        self.last_reason: PresentationReason | None = None
        self.item = None
        self.hands = HandOverlay(actor.robot)
        self.hosts = WeakSet()
        self.external = None

    @property
    def busy(self):
        return self.external is not None or self.session is not None or self.recovery is not None

    @property
    def owns_motion(self):
        return self.external is not None or self.session is not None or (self.recovery is not None and not self.recovery.follows_base)

    @property
    def target(self):
        if self.external is not None:
            return self.external.target
        return self.session.target if self.session is not None else self._retiring_target

    def attach_external(self, owner):
        """Bind a frame client to the existing presentation/pose clock."""
        self.dispose(PresentationReason.REPLACED)
        self.actor.relocation.cancel()
        self.actor._cancel_observation_for_command()
        self.actor.approach.cancel("superseded")
        self.actor.motion.stop()
        self.actor._clear_point_target()
        self.actor.mode = "idle"
        self.external = owner
        self._state(owner.state)

    def detach_external(self, owner):
        if self.external is owner:
            self.external = None
            self.zoom = 1.
            self.visible_pose = PoseSample.capture(self.actor)
            self._state("idle")

    def _state(self, state):
        if self.state != state:
            self.state = state
            self.changed.emit(state)

    def start(self, kind, widget=None, *, hold=1.5, scale=2.0):
        if kind not in {"present", "depth", "push"}:
            raise ValueError(kind)
        if not math.isfinite(hold) or hold < 0 or not math.isfinite(scale) or scale < 1:
            raise ValueError("Presentation hold must be non-negative and scale at least one")
        if not self.actor.power.powered or self.actor.power.busy:
            return False
        target = WidgetTarget(widget, self.actor) if widget is not None else None
        if kind != "depth" and (target is None or not target.valid()):
            if target is not None:
                target.close()
                target.deleteLater()
            return False
        if kind == "push" and not isinstance(widget.parentWidget(), PresentationHost):
            target.close()
            target.deleteLater()
            return False
        # Capture before taking ownership: a failed capture leaves the current session intact.
        try:
            pixmap = target.capture(scale=min(4.0, scale)) if kind == "present" else None
        except ValueError:
            target.close()
            target.deleteLater()
            return False
        actor = self.actor
        replaced = self.busy
        entry = self._visible()
        home = QPointF(self.session.plane_home if self.session is not None else
                       self.recovery.plane_home if self.recovery is not None else
                       QPointF(actor.motion.position.x, actor.motion.position.y-actor.FOOT_Y*actor.character_scale))
        if self.external is not None:
            external, self.external = self.external, None
            external.dispose(PresentationReason.REPLACED)
        self._clear_resources()
        self.recovery = None
        actor.approach.cancel("superseded")
        actor.motion.stop()
        actor._clear_point_target()
        actor.mode = "idle"
        self.session = Session(kind, home, target, hold, min(4.0, scale), Recovery(entry, .7 if kind != "push" else .75, home))
        self.last_reason = PresentationReason.REPLACED if replaced else None
        if target is not None:
            target.invalidated.connect(self._target_unavailable)
        if pixmap is not None:
            self.item = SnapshotItem(pixmap, actor.robot)
            self.item.hide()
        self._state("approach")
        return True

    def _target_unavailable(self, reason):
        self.dispose(PresentationReason.TARGET_DESTROYED if reason == "destroyed" else PresentationReason.TARGET_UNAVAILABLE)

    def _visible(self):
        # Values come from the scene, velocities from its last final applied frame.
        sample = PoseSample.capture(self.actor)
        sample.velocities = dict(self.visible_pose.velocities)
        return sample

    def _disconnect(self, target):
        if target is not None:
            target.invalidated.disconnect(self._target_unavailable)
            target.close()
            target.deleteLater()

    def _release_item(self):
        if self.item is not None:
            item, self.item = self.item, None
            item.hide()
            item.setParentItem(None)
            if item.scene() is not None:
                item.scene().removeItem(item)
            item.deleteLater()
        self.hands.hide()
        self.actor.robot.holding = False

    def _clear_resources(self):
        if self.session is not None:
            self._disconnect(self.session.target)
        self._disconnect(self._retiring_target)
        self._retiring_target = None
        self.session = None
        if self.actor.point_target is None and not self.actor.observation.active:
            self.actor.attention.release()
        self._release_item()
        for host in tuple(self.hosts):
            if isValid(host):
                host.reset()
        self.hosts.clear()

    def _sync_motion(self, home):
        actor = self.actor
        feet = actor._feet(home)
        actor.motion.place(feet, actor.nearby_world(feet))
        actor.motion_frame = actor.motion.frame
        point = actor.motion.position
        return QPointF(point.x, point.y-actor.FOOT_Y*actor.character_scale)

    def cancel(self, reason=PresentationReason.CANCELLED):
        if self.external is not None:
            self.external.finish()
            return
        self.begin_recovery(reason)

    def begin_recovery(self, reason=PresentationReason.CANCELLED):
        reason = PresentationReason(reason)
        if self.recovery is not None or self.session is None:
            return
        session, start = self.session, self._visible()
        home, _ = self._fit(self._sync_motion(session.plane_home), 1.)
        home = self._sync_motion(home)
        distance = math.hypot(start.values["x"]-home.x(), start.values["y"]-home.y())
        duration = min(.6, max(.25, .25+distance/1000))
        held = self.item is not None and self.item.isVisible()
        self.recovery = Recovery(start, duration, home, release_time=.1 if held else 0., contact=held)
        self._retiring_target = session.target
        self.session = None
        self.actor.attention.sync(self.actor.robot.look, self.actor.robot.head_yaw, self.actor.robot.face_tilt,
                                  self.actor.robot.head_pitch)
        self.actor.attention.release()
        self.last_reason = reason
        if not held:
            self._disconnect(self._retiring_target)
            self._retiring_target = None
            self._release_item()
        self._state("recover")

    def handoff(self, reason=PresentationReason.COMMAND):
        """Actor commands move immediately; a finite pose residual follows them."""
        if not self.busy:
            return
        if self.external is not None:
            self.dispose(reason)
            return
        start = self._visible()
        home = self._sync_motion(QPointF(start.values["x"], start.values["y"]))
        self._clear_resources()
        self.recovery = Recovery(start, .3, home, follows_base=True)
        self._base_pose = None
        self.last_reason = PresentationReason(reason)
        self._state("recover")

    def begin_pose_handoff(self, start):
        """Create a cosmetic residual; its caller binds ownership before notifying."""
        if self.busy:
            return None
        recovery = Recovery(start, .3, QPointF(start.values["x"], start.values["y"]),
                            follows_base=True, pose_only=True)
        self.recovery = recovery
        self._base_pose = None
        start.apply(self.actor, pose_only=True)
        self.visible_pose = start
        return recovery

    def notify_pose_handoff(self, recovery):
        if recovery is not None and self.recovery is recovery and recovery.pose_only:
            self._state("recover")

    def begin_performance_handoff(self, start, home):
        """Retire a finite performance without moving its durable work anchor."""
        if self.busy:
            return None
        recovery = Recovery(start, .3, QPointF(home.values["x"], home.values["y"]), follows_base=True)
        self.recovery = recovery
        self._base_pose = None
        start.apply(self.actor)
        self.visible_pose = start
        self._state("recover")
        return recovery

    def cancel_pose_handoff(self, recovery, *, destroyed=False):
        """Release this exact cosmetic residual without touching another owner."""
        if recovery is None or self.recovery is not recovery or not recovery.pose_only:
            return False
        self.recovery = None
        self._base_pose = None
        if destroyed:
            self.state = "idle"
            return True
        robot = self.actor.robot
        robot.pose(dict(robot.angles), {"l": "relaxed", "r": "relaxed"})
        robot.hand_angles = {}
        self.visible_pose = PoseSample.capture(self.actor)
        self._state("idle")
        return True

    def dispose(self, reason=PresentationReason.STOP):
        """Immediate logical teardown; no clock or eventual callback is needed."""
        if self.external is not None:
            external, self.external = self.external, None
            external.dispose(reason)
        if reason in {PresentationReason.STOP, PresentationReason.POWER, PresentationReason.HIDDEN,
                      PresentationReason.HOST_HIDDEN, PresentationReason.TARGET_DESTROYED,
                      PresentationReason.TARGET_UNAVAILABLE}:
            self.actor._clear_expression()
        self.actor.attention.sync(self.actor.robot.look, self.actor.robot.head_yaw, self.actor.robot.face_tilt,
                                  self.actor.robot.head_pitch)
        had_activity = self.busy
        home = (self.session.plane_home if self.session is not None else
                self.recovery.plane_home if self.recovery is not None else None)
        self._clear_resources()
        self.recovery = None
        self.actor.robot.hand_angles = {}
        self.actor.robot.thrust = 0.0
        self.actor.robot.jet_vector = QPointF(0, 1)
        self.zoom = 1.0
        self.actor.robot.setScale(self.actor.character_scale)
        self.actor.robot.setTransform(QTransform())
        if had_activity:
            self.actor.robot.setPos(self._sync_motion(home))
            self.actor.robot.pose(NEUTRAL_ANGLES, {"l": "relaxed", "r": "relaxed"})
            self.last_reason = PresentationReason(reason)
        self._state("idle")
        if self.actor.point_target is None and not self.actor.observation.active:
            self.actor.target_snapshot = TargetSnapshot(None, None)
            self.actor.attention.release()
        self.visible_pose = PoseSample.capture(self.actor)
        self.actor._update_foreground()

    def collision(self, widget, direction):
        """A real collision can nudge only a prepared control, once per engine event."""
        if widget is None or not isValid(widget) or self.busy:
            return
        host = widget.parentWidget()
        if isinstance(host, PresentationHost) and host.push(QPointF(9*(direction or 1), -1)):
            self.hosts.add(host)

    def _fit(self, point, zoom, transform=None):
        actor = self.actor
        bounds = actor.sceneRect().adjusted(10, 10, -10, -10)
        body = (transform or QTransform()).mapRect(actor.robot.boundingRect())
        base = actor.character_scale
        zoom = max(.01, min(max(1., zoom), max(.01, bounds.width()/(body.width()*base)),
                            max(.01, bounds.height()/(body.height()*base))))
        size = base*zoom
        x = min(bounds.right()-body.right()*size,
                max(bounds.left()-body.left()*size, point.x()))
        y = min(bounds.bottom()-body.bottom()*size,
                max(bounds.top()-body.top()*size, point.y()))
        return QPointF(x, y), zoom

    def _pose(self, grip=0.0, width=136.0):
        robot = self.actor.robot
        # Keep the face readable while carrying, with a slight shoulder view on flight.
        robot.body_yaw *= 1-ease(grip)
        if grip <= 0:
            return
        angles = dict(robot.angles)
        for side, x in (("l", -width/2-6), ("r", width/2+6)):
            dx = x-(-32 if side == "l" else 32)
            dy = 40.0
            length = math.hypot(dx, dy)
            elbow = math.acos(max(-1, min(1, (length*length-32*32-28*28)/(2*32*28))))
            if side == "r":
                elbow = -elbow
            shoulder = math.atan2(dy, dx)-math.atan2(28*math.sin(elbow), 32+28*math.cos(elbow))
            angles[side+"a"] = mix(angles.get(side+"a", 110 if side == "l" else 70), math.degrees(shoulder), grip)
            angles[side+"f"] = mix(angles.get(side+"f", 0), math.degrees(elbow), grip)
        robot.pose(angles, {"l": "grip", "r": "grip"})
        robot.hand_angles = {"l": 0, "r": 180}
        robot.face_tilt = 0
        robot.emotion = "focused"

    def advance(self, seconds):
        if not math.isfinite(seconds) or seconds < 0:
            raise ValueError("Presentation frame duration must be finite and non-negative")
        if self.external is not None:
            owner = self.external
            owner.advance_frame(seconds)
            if self.external is owner:
                self.zoom = self.actor.robot.scale()/self.actor.character_scale
                self.visible_pose = PoseSample.capture(self.actor).measure_velocity(self.visible_pose, seconds)
                self._state(owner.state)
            return
        if self.session is None:
            self.actor._advance_attention(seconds)
        base = PoseSample.capture(self.actor).measure_velocity(self._base_pose, seconds)
        frame = self.actor.motion_frame
        base.velocities.update(x=frame.velocity.x, y=frame.velocity.y, log_zoom=0.)
        self._base_pose = base
        for host in tuple(self.hosts):
            if isValid(host):
                host.advance(seconds)
                if not host.busy:
                    self.hosts.discard(host)
            else:
                self.hosts.discard(host)
        session = self.session
        recovery = self.recovery
        if recovery is not None:
            if self._retiring_target is not None and not self.actor.target_snapshot.available:
                self.dispose(PresentationReason.TARGET_UNAVAILABLE)
                return
            recovery.elapsed = min(recovery.duration, recovery.elapsed+seconds)
            # A decimal marker may land one ulp below its value after fixed steps.
            if recovery.elapsed >= recovery.duration-1e-10:
                recovery.elapsed = recovery.duration
            elif recovery.release_time and abs(recovery.elapsed-recovery.release_time) <= 1e-10:
                recovery.elapsed = recovery.release_time
            goal = PoseSample(dict(base.values), dict(base.velocities), dict(base.hands))
            if not recovery.follows_base:
                goal.values.update(x=recovery.plane_home.x(), y=recovery.plane_home.y(), log_zoom=0., thrust=0., jet_x=0., jet_y=1.)
                goal.velocities.update(x=0., y=0., log_zoom=0., thrust=0., jet_x=0., jet_y=0.)
            pose = recovery.sample(goal)
            if recovery.pose_only:
                pose.apply(self.actor, pose_only=True)
                # Anchor values come from the actual engine-owned base, not
                # from Hermite interpolation of the cosmetic residual.
                pose.values.update({key: base.values[key] for key in ("x", "y", "log_zoom")})
                self.visible_pose = pose
            else:
                self._apply(pose)
            if recovery.contact and recovery.elapsed >= recovery.release_time:
                self._disconnect(self._retiring_target)
                self._retiring_target = None
                self._release_item()
            elif self.item is not None:
                self.item.setOpacity(1-ease(recovery.elapsed/recovery.release_time))
                self.hands.update()
            if recovery.finished:
                if not recovery.follows_base:
                    anchor = self._sync_motion(QPointF(pose.values["x"], pose.values["y"]))
                    self.actor.robot.setPos(anchor)
                if not recovery.pose_only:
                    self._clear_resources()
                self.recovery = None
                self.zoom = 1.
                if not recovery.pose_only:
                    self.actor.robot.setScale(self.actor.character_scale)
                self._state("idle")
                self.visible_pose = PoseSample.capture(self.actor).measure_velocity(self.visible_pose, seconds)
            return
        if session is None:
            self.visible_pose = base
            return
        if session.target is not None and not self.actor.target_snapshot.available:
            self.dispose(PresentationReason.TARGET_UNAVAILABLE)
            return
        session.elapsed += max(0.0, seconds)
        session.snapshot_elapsed += max(0.0, seconds)
        if session.kind == "push":
            self._push(session)
        else:
            self._present(session)
        if self.session is not None:
            # Source geometry was resolved once by the actor. The held image's
            # center is a scene projection of that same frame's geometry, not a
            # second read of the QWidget. Arm contacts remain exact and frontal.
            focus = (self.item.mapToScene(self.item.rect.center())
                     if self.item is not None and self.item.isVisible() else None)
            viewer = self.state == "hold" and .35 <= session.elapsed-2.0 < .95
            self.actor._advance_attention(seconds, focus=focus, viewer=viewer)
            nominal = PoseSample.capture(self.actor).measure_velocity(session.nominal, seconds)
            nominal.velocities.update(session.motion_velocity or {})
            session.nominal = nominal
            # Approach starts from the last visible frame, including its velocity.
            session.entry.elapsed = min(session.entry.duration, session.elapsed)
            pose = session.entry.sample(nominal) if session.elapsed < session.entry.duration else nominal
            self._apply(pose)

    def _apply(self, pose):
        v = pose.values
        pivot = self.actor.FOOT_Y*self.actor.character_scale
        transform = QTransform().translate(0, pivot).rotate(v["lean"]).scale(1, max(.1, v["squash"])).translate(0, -pivot)
        position, zoom = self._fit(QPointF(v["x"], v["y"]), math.exp(v["log_zoom"]), transform)
        for key, value in (("x", position.x()), ("y", position.y()), ("log_zoom", math.log(zoom))):
            if abs(pose.values[key]-value) > 1e-9:
                pose.velocities[key] = 0.
            pose.values[key] = value
        pose.apply(self.actor)
        self.zoom = zoom
        self.visible_pose = pose

    def _push(self, session):
        actor, robot = self.actor, self.actor.robot
        rect = self.actor.target_snapshot.rect
        direction = 1 if session.plane_home.x() <= rect.center().x() else -1
        edge = rect.left() if direction > 0 else rect.right()
        contact = QPointF(edge, rect.center().y())
        near = QPointF(edge-direction*74*actor.character_scale, contact.y()+8*actor.character_scale)
        t = session.elapsed
        velocity = QPointF()
        if t < .75:
            self._state("approach")
            pos = near
        elif t < 1.85:
            self._state("push" if t < .95 else "settle")
            pos = near+QPointF(-direction*4*math.sin(min(1,(t-.75)/.4)*math.pi), 0)
            if t < 1.15:
                velocity = QPointF(-direction*4*math.pi/.4*math.cos((t-.75)/.4*math.pi), 0)
            if not session.impulse_sent:
                session.impulse_sent = True
                host = session.target.widget.parentWidget()
                if not isinstance(host, PresentationHost) or not host.push(QPointF(10*direction, -1)):
                    self.begin_recovery(PresentationReason.TARGET_BUSY)
                    return
                self.hosts.add(host)
        elif t < 2.5:
            self._state("return")
            pos = mix(near, session.plane_home, (t-1.85)/.65)
            u = (t-1.85)/.65
            velocity = (session.plane_home-near)*(6*u*(1-u)/.65)
        else:
            self.dispose(PresentationReason.COMPLETED)
            return
        robot.setTransform(QTransform())
        robot.setPos(pos)
        robot.body_yaw = 0
        angles, hands = dict(robot.angles), dict(robot.hands)
        actor._aim(contact, angles, hands)
        robot.pose(angles, hands)
        robot.thrust = .18 if t < .75 or t > 1.85 else .08
        robot.jet_vector = QPointF(0, 1)
        session.motion_velocity = dict(x=velocity.x(), y=velocity.y(), log_zoom=0.)

    def _present(self, session):
        actor, robot = self.actor, self.actor.robot
        t, hold = session.elapsed, session.hold
        target_rect = self.actor.target_snapshot.rect if session.target is not None else None
        aspect = target_rect.height()/max(1.0, target_rect.width()) if target_rect else .3
        width = min(136.0, 44.0/aspect)
        height = width*aspect
        near = (target_rect.center()-QPointF(0, 30*actor.character_scale) if target_rect else
                QPointF(session.entry.start.values["x"], session.entry.start.values["y"]))
        initial_zoom = math.exp(session.entry.start.values["log_zoom"]) if session.kind == "depth" else 1.
        near, _ = self._fit(near, 1.0)
        viewer = QPointF(actor.sceneRect().width()*.55, actor.sceneRect().height()*.56)
        viewer, maximum = self._fit(viewer, session.scale)
        grip_end, forward_end = 1.1, 2.0
        back_start, back_end = forward_end+hold, forward_end+hold+.9
        release_end, end = back_end+.4, back_end+1.15
        grip = 0.0
        velocity, zoom_velocity = QPointF(), 0.
        if t < .7:
            self._state("approach")
            position, zoom = near, initial_zoom
        elif t < grip_end:
            self._state("grip")
            position, zoom, grip = near, initial_zoom, (t-.7)/.4
        elif t < forward_end:
            self._state("forward")
            u = (t-grip_end)/.9
            position, zoom, grip = mix(near, viewer, u), mix(initial_zoom, maximum, u), 1.0
            derivative = 6*u*(1-u)/.9
            velocity, zoom_velocity = (viewer-near)*derivative, (maximum-initial_zoom)*derivative
        elif t < back_start:
            self._state("hold")
            position, zoom, grip = viewer, maximum, 1.0
        elif t < back_end:
            self._state("back")
            u = (t-back_start)/.9
            position, zoom, grip = mix(viewer, near, u), mix(maximum, 1.0, u), 1.0
            derivative = 6*u*(1-u)/.9
            velocity, zoom_velocity = (near-viewer)*derivative, (1-maximum)*derivative
        elif t < release_end:
            self._state("release")
            position, zoom, grip = near, 1.0, 1-(t-back_end)/.4
        elif t < end:
            self._state("return")
            position, zoom = mix(near, session.plane_home, (t-release_end)/.75), 1.0
            u = (t-release_end)/.75
            velocity = (session.plane_home-near)*(6*u*(1-u)/.75)
        else:
            self.dispose(PresentationReason.COMPLETED)
            return
        self.zoom = zoom
        robot.setTransform(QTransform())
        robot.setScale(actor.character_scale*zoom)
        robot.setPos(position)
        robot.body_yaw = 0
        if session.kind == "present":
            self._pose(grip, width)
        else:
            robot.emotion = "happy"
            # Limbs lag the acceleration, then swing forward at braking.
            moving = self.state in {"forward", "back"}
            start = grip_end if self.state == "forward" else back_start
            inertia = math.sin(2*math.pi*(t-start)/.9)*(1 if self.state == "forward" else -1) if moving else 0
            angles = dict(robot.angles)
            angles.update(la=110+12*inertia, ra=70-12*inertia, lf=-20-15*inertia,
                          rf=20+15*inertia, ll=98+14*inertia, rl=82-14*inertia,
                          lk=-12-18*inertia, rk=12+18*inertia)
            robot.pose(angles)
        robot.thrust = .12 if self.state in {"hold", "grip", "release"} else .38
        robot.jet_vector = QPointF(0, 1)
        session.motion_velocity = dict(x=velocity.x(), y=velocity.y(), log_zoom=zoom_velocity/zoom)
        if self.item is not None:
            visible = .7 <= t < release_end
            robot.holding = visible
            self.item.setVisible(visible)
            self.hands.setVisible(visible)
            if visible:
                # Refresh only the source, at a bounded rate, so edits remain visible.
                # Do not capture from paint(): QWidget.render may itself dispatch paints.
                if session.snapshot_elapsed >= .25:
                    self.item.pixmap = session.target.capture(scale=session.scale)
                    session.snapshot_elapsed = 0.0
                    self.item.update()
                source = robot.mapRectFromScene(target_rect)
                held = QRectF(-width/2, 30-height/2, width, height)
                self.item.set_rect(blend_rect(source, held, grip))
                self.hands.update()
            else:
                robot.hand_angles = {}
        robot.update()
