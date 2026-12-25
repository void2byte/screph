"""Screph on Canvas: the Screph robot keeps the user company near the pointer.

Display only. The robot (``screph_character.RobotActor``) flies to a spot
beside the pointer, watches it and shows its own small habits while the user
pauses. It never takes input: the actor overlay is transparent for the mouse,
and no command of the application goes through it. One switch above Canvas
turns it on and off; the choice is remembered on this machine.
"""

from __future__ import annotations

import random
from time import monotonic

from PySide6.QtCore import QObject, QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QCursor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QGraphicsScene, QToolButton

_FOLLOW_MS = 120
_STEP = 48           # px the pointer must move before the robot follows
_OFFSET = QPointF(78, -6)
_MARGIN = 70         # keep the whole figure inside the pane
_RECEIPTS = 64       # command receipts the actor keeps while it follows the pointer


def robot_icon(size: int = 32) -> QIcon:
    """The robot itself, drawn small: the switch shows who comes."""
    from screph_character import BrandRobot
    from screph_character.presentation.recovery import NEUTRAL_ANGLES

    scene = QGraphicsScene()
    robot = BrandRobot()
    robot.pose(NEUTRAL_ANGLES)
    scene.addItem(robot)
    bounds = robot.sceneBoundingRect()
    icon = QIcon()
    for scale in (1, 2):
        pixmap = QPixmap(QSize(size, size) * scale)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        side = max(bounds.width(), bounds.height())
        source = QRectF(bounds.center().x() - side / 2, bounds.top(), side, side)
        scene.render(painter, QRectF(pixmap.rect()), source)
        painter.end()
        pixmap.setDevicePixelRatio(scale)
        icon.addPixmap(pixmap)
    scene.removeItem(robot)
    return icon


class CanvasCompanion(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.workspace = window.canvas_workspace
        self.actor = None
        self._last_target = None
        self._last_move = monotonic()
        self._last_habit = monotonic()
        self._sleeping = False
        from screen_selector.local_state_service import SelectorLocalStateService

        self._local_state = SelectorLocalStateService()
        self.button = QToolButton(self.workspace.controls_widget)
        self.button.setObjectName("canvasCompanionToggle")
        self.button.setAutoRaise(True)
        self.button.setCheckable(True)
        self.button.setIconSize(QSize(16, 16))
        self.button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        try:
            self.button.setIcon(robot_icon())
        except Exception:  # the switch must exist even if the figure cannot be drawn
            pass
        self.workspace.controls_widget.layout().addWidget(self.button)
        self._timer = QTimer(self)
        self._timer.setInterval(_FOLLOW_MS)
        self._timer.timeout.connect(self._follow)
        self._translate()
        try:
            enabled = self._local_state.load_companion_enabled()
        except Exception:
            enabled = False
        self.button.setChecked(enabled)
        self.button.toggled.connect(self.set_enabled)
        if enabled:
            QTimer.singleShot(0, lambda: self.set_enabled(True))

    def _translate(self):
        name = self.tr("Скреп рядом с курсором")
        self.button.setToolTip(self.tr("Скреп рядом с курсором\n"
                                       "Робот Screph летает за указателем по холсту. Нажмите ещё раз, чтобы отпустить."))
        self.button.setAccessibleName(name)

    def _host(self):
        pane = self.workspace.primary_pane()
        view = getattr(pane, "canvas_view", None) or self.window.canvas_controller.primary_view
        return view.parentWidget()

    def set_enabled(self, enabled: bool):
        enabled = bool(enabled)
        try:
            self._local_state.save_companion_enabled(enabled)
        except Exception:
            pass
        if enabled and self.actor is None:
            try:
                from screph_character import RobotActor
            except ImportError:
                self.button.setChecked(False)
                self.window.update_status_bar(self.tr("Персонаж недоступен в этой сборке."))
                return
            host = self._host()
            self.actor = RobotActor(host)
            start = host.mapFromGlobal(QCursor.pos())
            if not host.rect().adjusted(_MARGIN, _MARGIN, -_MARGIN, -_MARGIN).contains(start):
                start = host.rect().center()
            self.actor.place(QPointF(start) + _OFFSET)
            self.actor.show()
            self.actor.raise_()
            self.actor.wave()
            self._last_target = QPointF(start) + _OFFSET
            self._last_move = self._last_habit = monotonic()
            self._timer.start()
        elif not enabled and self.actor is not None:
            self._timer.stop()
            actor, self.actor = self.actor, None
            actor.stop()
            actor.hide()
            actor.deleteLater()

    def cleanup(self):
        self._timer.stop()
        if self.actor is not None:
            actor, self.actor = self.actor, None
            actor.stop()
            actor.deleteLater()

    def _follow(self):
        actor = self.actor
        if actor is None:
            return
        host = actor.parentWidget()
        if host is None or not host.isVisible():
            return
        actor.raise_()
        pointer = QPointF(host.mapFromGlobal(QCursor.pos()))
        now = monotonic()
        inside = QRectF(host.rect()).contains(pointer)
        if inside:
            # Beside the pointer, on the side with more room, never under it.
            side = 1 if pointer.x() < host.width() - 2 * _OFFSET.x() else -1
            target = pointer + QPointF(_OFFSET.x() * side, _OFFSET.y())
            target.setX(min(max(target.x(), _MARGIN), host.width() - _MARGIN))
            # The feet stand below the anchor. A destination with the feet outside the pane
            # is refused, and the refusal comes after the flight in progress was cancelled:
            # the robot used to halt in mid-air while the pointer was near the bottom edge.
            floor = host.height() - actor.FOOT_Y * actor.character_scale - 2
            target.setY(min(max(target.y(), _MARGIN * 1.6), floor))
            last = self._last_target
            if last is None or (target - last).manhattanLength() > _STEP:
                distance = (target - (last or target)).manhattanLength()
                actor.relocate_to(target, seconds=min(1.2, 0.35 + distance / 1400))
                # The actor keeps a receipt of every command for its demonstrations. A robot
                # left on all day follows the pointer thousands of times: keep the recent ones.
                del actor.records[:-_RECEIPTS]
                self._last_target = target
                self._last_move = now
                if self._sleeping:
                    self._sleeping = False
                    actor.emotion("surprised", seconds=1.2)
            actor.look_at(lambda: actor.mapToScene(actor.mapFromGlobal(QCursor.pos())), identity="pointer")
        self._habit(now)

    def _habit(self, now):
        """Small programmed habits while the user pauses; sleepy after a long rest."""
        actor = self.actor
        idle = now - self._last_move
        if idle > 45 and not self._sleeping:
            self._sleeping = True
            actor.emotion("sleepy", seconds=30)
            return
        if idle < 6 or now - self._last_habit < 9 or self._sleeping:
            return
        self._last_habit = now
        habit = random.choice(("wave", "peace", "thumbs_up", "curious", "happy", "focused", "look"))
        if habit in ("wave", "peace", "thumbs_up"):
            actor.gesture(habit, seconds=2.0)
        elif habit == "look":
            actor.clear_look()
        else:
            actor.emotion(habit, seconds=2.4)
