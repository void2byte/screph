"""Host-centred element zoom, with an optional character carrying the same frame."""
from __future__ import annotations

import math
from time import monotonic

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QPainter, QRegion, QTransform
from PySide6.QtWidgets import QFrame, QGraphicsScene, QGraphicsView, QWidget
from shiboken6 import isValid

from .items import SnapshotItem
from .recovery import NEUTRAL_ANGLES, PoseSample
from .session import blend_rect, ease, mix
from .targets import WidgetTarget


class _ZoomView(QGraphicsView):
    """A masked snapshot layer; invalidate only old/new artwork in the host."""

    def __init__(self, host):
        super().__init__(host)
        self.setObjectName("screphElementZoomOverlay")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.setStyleSheet("background: transparent; border: none;")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.MinimalViewportUpdate)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.viewport().setAutoFillBackground(False)
        self.setScene(QGraphicsScene(self))
        self.setGeometry(host.rect())
        self.setSceneRect(QRectF(self.viewport().rect()))
        self.setMask(QRegion(QRect(-2, -2, 1, 1)))

    def damage(self):
        region = QRegion()
        for item in self.scene().items():
            if item.isVisible():
                region |= QRegion(self.mapFromScene(item.sceneBoundingRect()).boundingRect().adjusted(-4, -4, 4, 4))
        region = region.translated(self.viewport().pos()).intersected(QRegion(self.rect()))
        if region.isEmpty():
            region = QRegion(QRect(-2, -2, 1, 1))
        old = self.mask()
        self.setMask(region)
        host = self.parentWidget()
        if host is None or not isValid(host):
            return
        damage = old.united(region).translated(self.pos())
        # Opaque child backing stores need their own invalidation as well.
        for widget in [host, *host.findChildren(QWidget)]:
            if widget is self or self.isAncestorOf(widget) or not widget.isVisible():
                continue
            local = damage.translated(-widget.mapTo(host, QPoint())).intersected(QRegion(widget.rect()))
            if not local.isEmpty():
                QWidget.update(widget, local)


class ElementZoom(QObject):
    """One reusable, cancellable owner of snapshot geometry and optional rig pose.

    ``element_rect`` always uses host coordinates. ``advance_frame`` is the same
    deterministic step used by the live timer (or the actor's presentation clock).
    A character performs approach/grip before any element movement; the element
    then follows exactly the same lift/forward/return path as an unaccompanied one.
    The original widget remains live, in its original layout and geometry.
    """

    stateChanged = Signal(str)
    finished = Signal(str)
    APPROACH_SECONDS = .55
    GRIP_SECONDS = .25
    LIFT_SECONDS = .2

    def __init__(self, host: QWidget, actor=None):
        super().__init__(host)
        if actor is not None and (actor.parentWidget() is not host or not actor.overlay):
            raise ValueError("Character must be an overlay owned by the zoom host")
        self.host = host
        self.actor = actor
        self.view = actor if actor is not None else _ZoomView(host)
        self.target = None
        self.item = None
        self.state = "idle"
        self.current_scale = 1.
        self.element_rect = QRectF()
        self._closed = False
        self._live = True
        self._paused = False
        self.last_start_failure = None
        self._elapsed = 0.
        self._refresh_elapsed = 0.
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick)
        host.installEventFilter(self)

    @property
    def busy(self):
        return self.target is not None

    def _state(self, value):
        if self.state != value:
            self.state = value
            self.stateChanged.emit(value)

    def _tick(self):
        now = monotonic()
        self.advance_frame(now-self._last_tick)
        self._last_tick = now

    @staticmethod
    def _validate_scale(scale):
        if not math.isfinite(scale) or not 1 <= scale <= 4:
            raise ValueError("Element scale must be finite and between 1 and 4")

    def start(self, widget, *, scale=2., seconds=.8, hold_seconds=1.5, interactive=False):
        self.last_start_failure = None
        self._validate_scale(scale)
        if not math.isfinite(seconds) or seconds <= 0 or not math.isfinite(hold_seconds) or hold_seconds < 0:
            raise ValueError("Zoom duration must be positive and hold non-negative")
        if self._closed or not isValid(self.host) or not self.host.isVisible():
            self.last_start_failure = {"reason": "host_unavailable"}
            return False
        if self.actor is not None and (self.actor._stopped or not self.actor.power.powered or self.actor.power.busy):
            self.last_start_failure = dict(reason="character_not_ready", stopped=self.actor._stopped,
                power=self.actor.power.state, power_busy=self.actor.power.busy)
            return False
        if self.actor is None:
            self.view.setGeometry(self.host.rect())
            self.view.setSceneRect(QRectF(self.view.viewport().rect()))
            self.view.show()
            self.view.raise_()
        target = WidgetTarget(widget, self.view)
        try:
            pixmap = target.capture(scale=scale)
            source = self._host_rect(target.scene_rect())
        except ValueError as error:
            self.last_start_failure = dict(reason="source_unavailable", error=str(error),
                                           target=target.capture_diagnostics())
            target.close()
            target.deleteLater()
            if self.actor is None and not self.busy:
                self.view.hide()
            return False
        if widget is self.host or not self.host.isAncestorOf(widget):
            self.last_start_failure = {"reason": "target_outside_host"}
            target.close()
            target.deleteLater()
            return False
        if self.busy:
            self.dispose("replaced")
        self._source = QRectF(source)
        self._lifted = source.translated(0, -12.)
        self._requested_scale = scale
        self._seconds = seconds
        self._hold_seconds = hold_seconds
        self._interactive = bool(interactive)
        self._elapsed = self._refresh_elapsed = 0.
        self._paused = False
        self._reverse_from = None
        if self.actor is not None:
            self._home = PoseSample.capture(self.actor)
            self.actor.presentation.attach_external(self)
        self.target = target
        target.invalidated.connect(self.dispose)
        target.geometryChanged.connect(self._geometry_changed)
        self.item = SnapshotItem(pixmap, self.actor.robot if self.actor is not None else None)
        if self.actor is None:
            self.view.scene().addItem(self.item)
        self.item.setZValue(1 if self.actor is not None else 100)
        if self.actor is None:
            self.view.show()
            self.view.raise_()
        self._state("approach" if self.actor is not None else "lift")
        self._render(source, 1., 0., phase="approach")
        if self.actor is None:
            self._last_tick = monotonic()
            if self._live:
                self._timer.start()
        return True

    def _host_rect(self, scene_rect):
        origin = self.view.viewport().mapTo(self.host, QPoint())
        return self.view.viewportTransform().mapRect(scene_rect).translated(origin)

    def _scene_rect(self, rect):
        origin = self.view.viewport().mapTo(self.host, QPoint())
        inverse, _ = self.view.viewportTransform().inverted()
        return inverse.mapRect(rect.translated(-origin))

    def _destination(self):
        rect = QRectF(0, 0, self._source.width()*self._requested_scale,
                      self._source.height()*self._requested_scale)
        rect.moveCenter(QRectF(self.host.rect()).center())
        return rect

    def _geometry_changed(self):
        # Parent/scroll movement is observable, so a moved binding never leaves
        # a snapshot floating over the former source location.
        if self.busy:
            self.dispose("geometry_changed")

    def eventFilter(self, watched, event):
        if watched is self.host and self.busy and event.type() in {
                QEvent.Type.Hide, QEvent.Type.Close, QEvent.Type.Resize, QEvent.Type.ParentAboutToChange}:
            self.dispose("host_changed")
        return False

    def set_paused(self, paused):
        self._paused = bool(paused)
        if self.actor is None:
            self._last_tick = monotonic()

    def set_live(self, enabled):
        """Select timer or explicit frame steps in the character-free mode.

        A character's clock belongs to its actor/director and is never changed
        here. Return False when that clock must be controlled by its own owner.
        """
        if self.actor is not None:
            return False
        self._live = bool(enabled)
        self._last_tick = monotonic()
        if self._live and self.busy:
            self._timer.start()
        else:
            self._timer.stop()
        return True

    def set_scale(self, scale):
        self._validate_scale(scale)
        if not self.busy or self._reverse_from is not None:
            return False
        if scale == 1:
            self.finish()
            return True
        self._requested_scale = scale
        if self.state in {"forward", "hold"}:
            # Continue from the currently visible frame, including rapid wheel
            # increments, instead of jumping to the previous destination.
            self._forward_from = QRectF(self.element_rect)
            self._forward_start_scale = self.current_scale
            self._elapsed = 0.
            self._state("forward")
        return True

    def finish(self):
        if not self.busy or self._reverse_from is not None:
            return
        if self.state in {"approach", "grip"}:
            self.dispose("cancelled")
            return
        self._reverse_from = QRectF(self.element_rect)
        self._reverse_scale = self.current_scale
        self._elapsed = 0.
        self._paused = False
        self._state("back")

    def close(self):
        self.dispose("closed")
        self._closed = True
        if isValid(self.host):
            self.host.removeEventFilter(self)
        if self.actor is None and isValid(self.view):
            self.view.hide()
            self.view.deleteLater()

    def dispose(self, reason="cancelled"):
        if not self.busy:
            return
        self._timer.stop()
        target, self.target = self.target, None
        target.close()
        target.deleteLater()
        item, self.item = self.item, None
        item.hide()
        item.setParentItem(None)
        self.view.scene().removeItem(item)
        item.deleteLater()
        self.current_scale = 1.
        self.element_rect = QRectF(self._source)
        if self.actor is not None and isValid(self.actor):
            robot = self.actor.robot
            robot.holding = False
            robot.set_arm_reach(1.)
            self.actor.presentation.hands.hide()
            self.actor.presentation.hands.sync_bounds()
            self._home.apply(self.actor)
            self.actor.presentation.detach_external(self)
            self.actor._update_foreground()
        elif isValid(self.view):
            self.view.damage()
            self.view.hide()
        self._state("idle")
        self.finished.emit(str(reason))

    def advance_frame(self, seconds):
        if not math.isfinite(seconds) or seconds < 0:
            raise ValueError("Zoom frame duration must be finite and non-negative")
        if not self.busy:
            return
        if not self.target.valid():
            self.dispose("target_unavailable")
            return
        if self._paused:
            # The actor renders its base rig before dispatching its presentation
            # owner. Reapply the frozen frame without advancing any phase.
            self._render(self.element_rect, self.current_scale, self._grip, phase=self.state)
            return
        self._refresh_elapsed += seconds
        if self._refresh_elapsed >= .25:
            self.item.pixmap = self.target.capture(scale=self._requested_scale)
            self.item.update()
            self._refresh_elapsed = 0.
        remaining = seconds
        while self.busy:
            durations = {"approach": self.APPROACH_SECONDS, "grip": self.GRIP_SECONDS,
                         "lift": self.LIFT_SECONDS, "forward": self._seconds,
                         "hold": math.inf if self._interactive else self._hold_seconds,
                         "back": self._seconds}
            duration = durations[self.state]
            consumed = min(remaining, max(0., duration-self._elapsed))
            self._elapsed += consumed
            remaining -= consumed
            phase = self.state
            u = min(1., self._elapsed/duration) if duration > 0 and math.isfinite(duration) else 0.
            if phase in {"approach", "grip"}:
                rect, scale = self._source, 1.
                grip = u if phase == "grip" else 0.
            elif phase == "lift":
                rect, scale, grip = blend_rect(self._source, self._lifted, u), 1., 1.
            elif phase == "forward":
                rect = blend_rect(self._forward_from, self._destination(), u)
                scale, grip = mix(self._forward_start_scale, self._requested_scale, u), 1.
            elif phase == "hold":
                rect, scale, grip = self._destination(), self._requested_scale, 1.
            else:
                rect = blend_rect(self._reverse_from, self._source, u)
                scale, grip = mix(self._reverse_scale, 1., u), 1.
            self._render(rect, scale, grip, phase=phase)
            if self._elapsed < duration-1e-10 or not math.isfinite(duration):
                break
            self._elapsed = 0.
            if phase == "approach":
                self._state("grip")
            elif phase == "grip":
                self._state("lift")
            elif phase == "lift":
                self._forward_from = QRectF(self._lifted)
                self._forward_start_scale = 1.
                self._state("forward")
            elif phase == "forward":
                self._state("hold")
            elif phase == "hold":
                self.finish()
            else:
                self.dispose("completed")
                break
            if remaining <= 1e-10:
                break

    def _render(self, rect, scale, grip, *, phase):
        self.element_rect = QRectF(rect)
        self.current_scale = scale
        self._grip = grip
        scene_rect = self._scene_rect(rect)
        if self.actor is not None:
            self._render_actor(scene_rect, scale, grip, phase)
            self.item.set_rect(self.actor.robot.mapRectFromScene(scene_rect))
            self.actor._update_foreground()
        else:
            self.item.set_rect(scene_rect)
            self.view.damage()

    def _render_actor(self, rect, scale, grip, phase):
        actor, robot = self.actor, self.actor.robot
        robot.setTransform(QTransform())
        robot.setScale(actor.character_scale*scale)
        base = robot.scale()
        # Grip begins at chest level, then the arms lift to y=-132: the source
        # bottom stays above the head's y=-120 throughout forward/hold/back.
        lift = ease(self._elapsed/self.LIFT_SECONDS) if phase == "lift" else (
            1. if phase in {"forward", "hold", "back"} else 0.)
        local_y = mix(40., -132., lift)
        contact = QPointF(rect.center().x(), rect.bottom())
        near = contact-QPointF(0, local_y*base)
        if phase == "approach":
            start = QPointF(self._home.values["x"], self._home.values["y"])
            near = mix(start, near, self._elapsed/self.APPROACH_SECONDS)
        robot.setPos(near)
        robot.body_yaw = robot.head_yaw = robot.face_tilt = 0.
        robot.thrust = .2 if phase in {"approach", "lift", "forward", "back"} else .08
        robot.jet_vector = QPointF(0, 1)
        angles = dict(NEUTRAL_ANGLES)
        palm_x = min(36., max(2., rect.width()/(2*base)-4.))
        reach = max(1., math.hypot(32.-palm_x, local_y+10)/58.)
        robot.set_arm_reach(mix(1., reach, grip))
        for side, x in (("l", -palm_x), ("r", palm_x)):
            dx, dy = x-(-32 if side == "l" else 32), local_y+10
            upper, lower = 32*robot.arm_reach, 28*robot.arm_reach
            distance = min(upper+lower-1e-6, math.hypot(dx, dy))
            elbow = math.acos(max(-1., min(1., (distance**2-upper**2-lower**2)/(2*upper*lower))))
            if side == "r":
                elbow = -elbow
            shoulder = math.atan2(dy, dx)-math.atan2(lower*math.sin(elbow), upper+lower*math.cos(elbow))
            angles[side+"a"] = mix(angles[side+"a"], math.degrees(shoulder), grip)
            angles[side+"f"] = mix(angles[side+"f"], math.degrees(elbow), grip)
        robot.holding = grip > 0.
        robot.pose(angles, {"l": "grip", "r": "grip"} if grip else {"l": "relaxed", "r": "relaxed"})
        robot.hand_angles = {"l": -90., "r": -90.} if grip else {}
        actor.presentation.hands.sync_bounds()
        actor.presentation.hands.setVisible(grip > 0.)
        actor.presentation.hands.update()
        robot.emotion = "focused"
        robot.update()
