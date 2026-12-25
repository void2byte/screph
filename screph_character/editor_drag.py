"""Editor-authored presenter paths, using the actor's single presentation clock."""
from __future__ import annotations

import math

from PySide6.QtCore import QEvent, QObject, QPointF, Qt
from PySide6.QtGui import QTransform
from PySide6.QtWidgets import QApplication, QWidget
from shiboken6 import isValid

from .presentation.recovery import NEUTRAL_ANGLES


class EditorDrag(QObject):
    target = None

    def __init__(self, actor):
        super().__init__(actor)
        self.actor = actor
        self.enabled = False
        self.position_owned = False
        self.state = "idle"
        self.points = []
        self._elapsed = 0.
        self._point = QPointF(actor.robot.pos())
        self._authoring_guard = None

    @property
    def busy(self):
        return self.state != "idle"

    @property
    def position(self):
        scene = self.actor.sceneRect()
        point = self.actor.robot.pos()
        return (point.x()/max(1., scene.width()), point.y()/max(1., scene.height()))

    def set_enabled(self, enabled, *, authoring_guard=None):
        if authoring_guard is not None and not callable(authoring_guard):
            raise TypeError("Editor authoring guard must be callable")
        if not enabled and self.state == "dragging":
            self.finish()
        enabled = bool(enabled)
        app = QApplication.instance()
        if enabled != self.enabled and app is not None:
            if enabled:
                app.installEventFilter(self)
            else:
                app.removeEventFilter(self)
        self.enabled = enabled
        self._authoring_guard = authoring_guard
        if self.actor.overlay:
            self.actor.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def _clamp(self, point):
        rect, scale = self.actor.sceneRect(), self.actor.character_scale
        left, right = 60*scale, rect.width()-60*scale
        top, bottom = 125*scale, rect.height()-100*scale
        return QPointF(min(max(point.x(), left), max(left, right)),
                       min(max(point.y(), top), max(top, bottom)))

    def _render(self):
        actor, robot = self.actor, self.actor.robot
        robot.setScale(actor.character_scale)
        robot.setTransform(QTransform())
        robot.setPos(self._point)
        robot.set_arm_reach(1.)
        robot.holding = False
        robot.hand_angles = {}
        robot.pose(NEUTRAL_ANGLES, {"l": "relaxed", "r": "relaxed"})
        robot.thrust = .12 if self.state == "replay" else 0.
        robot.jet_vector = QPointF(0, 1)
        actor._update_foreground()

    def _record(self):
        point = self.position
        if not self.points or self.points[-1] != point:
            self.points.append(point)

    def eventFilter(self, watched, event):
        if not self.enabled:
            return False
        event_type = event.type()
        if event_type == QEvent.Type.UngrabMouse and watched is self.actor.viewport() and self.state == "dragging":
            self.dispose("capture_lost")
            return False
        if event_type not in {QEvent.Type.MouseButtonPress, QEvent.Type.MouseMove, QEvent.Type.MouseButtonRelease}:
            return False
        actor = self.actor
        host = actor.parentWidget() if actor.overlay else actor
        if (not isinstance(watched, QWidget) or not isValid(actor) or host is None
                or not isValid(host) or not host.isVisible()
                or (watched is not host and not host.isAncestorOf(watched))):
            return False
        scene_point = actor.mapToScene(actor.viewport().mapFromGlobal(event.globalPosition().toPoint()))
        if event.type() == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
            if self._authoring_guard is not None and not self._authoring_guard():
                return False
            if not actor.robot.sceneBoundingRect().contains(scene_point) or not actor.power.powered or actor._stopped:
                return False
            self._offset = scene_point-actor.robot.pos()
            self._point = QPointF(actor.robot.pos())
            actor.presentation.attach_external(self)
            self.position_owned = True
            self.state = "dragging"
            self.points = []
            self._render()
            self._record()
            actor.viewport().grabMouse()
            actor.editorDragStarted.emit(self.points[0])
            event.accept()
            return True
        if self.state == "dragging" and event.type() == QEvent.Type.MouseMove:
            self._point = self._clamp(scene_point-self._offset)
            self._render()
            self._record()
            event.accept()
            return True
        if (self.state == "dragging" and event.type() == QEvent.Type.MouseButtonRelease
                and event.button() == Qt.MouseButton.LeftButton):
            self._point = self._clamp(scene_point-self._offset)
            self._render()
            self._record()
            self.finish()
            event.accept()
            return True
        return False

    def replay(self, points, seconds=1.):
        parsed = []
        for point in points:
            if len(point) != 2 or not all(math.isfinite(value) and 0 <= value <= 1 for value in point):
                raise ValueError("Presenter path points must be normalized finite pairs")
            parsed.append((float(point[0]), float(point[1])))
        if not parsed or not math.isfinite(seconds) or seconds <= 0:
            raise ValueError("Presenter path needs points and a positive finite duration")
        if self.actor._stopped or not self.actor.power.powered or self.actor.power.busy:
            return False
        self.actor.presentation.attach_external(self)
        self.position_owned = True
        self.points = parsed
        self._elapsed, self._seconds = 0., seconds
        self.state = "replay"
        self.advance_frame(0.)
        return True

    def advance_frame(self, seconds):
        if not self.busy:
            return
        if self.state == "replay":
            self._elapsed = min(self._seconds, self._elapsed+seconds)
            progress = self._elapsed/self._seconds*(len(self.points)-1)
            index = min(int(progress), len(self.points)-1)
            a, b = self.points[index], self.points[min(index+1, len(self.points)-1)]
            fraction = progress-index
            rect = self.actor.sceneRect()
            self._point = self._clamp(QPointF((a[0]+(b[0]-a[0])*fraction)*rect.width(),
                                             (a[1]+(b[1]-a[1])*fraction)*rect.height()))
        self._render()
        if self.state == "replay" and self._elapsed >= self._seconds-1e-10:
            self.finish()

    def finish(self):
        self.dispose("completed")

    def dispose(self, reason):
        if not self.busy:
            return
        was_drag = self.state == "dragging"
        self.state = "idle"
        actor = self.actor
        if QWidget.mouseGrabber() is actor.viewport():
            actor.viewport().releaseMouse()
        feet = actor._feet(self._point)
        actor.motion.place(feet, actor.nearby_world(feet), allow_overlap=True)
        actor.motion_frame = actor.motion.frame
        actor.presentation.detach_external(self)
        self._render()
        if was_drag:
            actor.editorDragFinished.emit(tuple(self.points))
