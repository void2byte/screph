"""An optional clickable companion above the primary Canvas, with short visits to actual edits."""

from __future__ import annotations

import logging
from dataclasses import replace
from time import monotonic

from PySide6.QtCore import QObject, QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QGraphicsScene, QMenu, QStyle, QToolButton

from .companion_camera import CompanionCamera
from .companion_focus import CompanionFlight, DOCK_SCALE, WORK_SCALE, agent_gaze, work_position
from .companion_sign import CompanionPerch
from .companion_target import (
    current_frame, effect_kind, monitor_origin, monitor_target, source_area, visible_canvas, watch_work, work_area,
)

logger = logging.getLogger(__name__)

_REST_SECONDS = 12.
_STEADY_SECONDS = 2.  # «works» comes and goes between two steps on frames
_NAP_SECONDS = 25.
_AWAY_OPACITY = .55
_RECEIPTS = 32
_STOPS = (0, -1, 0, 1)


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
    def __init__(self, window, *, agent_view=None, agent=None, monitor=None, processing=None):
        """``agent``: the one the character stands for, always together with ``agent_view``.

        ``processing``: the settings on Canvas whose edits by an agent the character acts out.
        """
        super().__init__(window)
        from screen_selector.local_state_service import SelectorLocalStateService

        self.window = window
        self.workspace = window.canvas_workspace
        self.pane = self.workspace.primary_pane()
        self._agent_view, self.agent = agent_view, agent
        self._local_state = SelectorLocalStateService()
        self.preferences = self._local_state.load_companion_behavior()
        self.monitor = monitor
        self.settings = None
        self._visit = self._responses = None
        self._replay = 0
        self.contact = self.actor = self.flight = self.tuning = None
        self.camera = CompanionCamera(window, self)
        self.camera.interrupted.connect(self._interrupt)
        self._timer = QTimer(self)
        self._timer.setInterval(100)
        self._timer.timeout.connect(self._follow)
        self._operation = None
        self._active = False
        self._away = False
        self._stop = 0
        self._listening = False
        self._state = self._next_state = ""  # the sign, and the one which may replace it
        self._state_since = self._nap = 0.
        self.button = QToolButton(self.workspace.controls_widget)
        self.button.setObjectName("canvasCompanionToggle")
        self.button.setAutoRaise(True)
        self.button.setCheckable(True)
        self.button.setIconSize(QSize(18, 18))
        self.button.setFixedHeight(22)
        self.button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        self.workspace.controls_widget.layout().addWidget(self.button)
        if self.monitor is not None:
            self.monitor.fold_requested.connect(self._fold)
            self.monitor.settings_requested.connect(self.show_settings)
            self.monitor.replay_requested.connect(self._replay_monitor)
            self.monitor.visit_ready.connect(self._visit_frame)
            self.monitor.changed.connect(self._changed)
            self.monitor.configure(self.preferences, character=False)
        try:
            self.button.setIcon(robot_icon())
        except ImportError:
            logger.warning("Canvas companion unavailable", exc_info=True)
            # Keep the independent preview configurable even if it is hidden.
            if self.monitor is None:
                self.button.setEnabled(False)
                self.button.setToolTip(self.tr("Персонаж недоступен в этой сборке."))
            else:
                self.button.setCheckable(False)
                self.button.setIcon(self.button.style().standardIcon(QStyle.StandardPixmap.SP_ComputerIcon))
                self.button.setToolTip(self.tr("Настройки миниатюры агента"))
                self.button.setAccessibleName(self.button.toolTip())
                self.button.clicked.connect(self.show_settings)
            return
        if processing is not None:
            from .companion_tuning import CompanionTuning

            self.tuning = CompanionTuning(self, processing)
        # The transparent actor takes no input. CompanionContact accepts a click
        # only where the character or its sign is drawn.
        self.perch = CompanionPerch(self.pane.top_row)
        self.pane.set_status_widget(self.perch)
        menu = QMenu(self.button)
        if agent_view is not None:
            from .companion_contact import CompanionContact

            self.contact = CompanionContact(self, self._local_state, menu)
            agent_view.anchors_changed.connect(self._changed)
            agent.changed.connect(self._changed)
        else:
            menu.addAction(self.tr("Настройки Скрепа…"), self.show_settings)
        self.button.setMenu(menu)
        self.button.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        self.button.setChecked(self._local_state.load_companion_enabled())
        self._appearance()
        self.button.toggled.connect(self._local_state.save_companion_enabled)
        self.button.toggled.connect(self._apply_enabled)
        if self.button.isChecked():
            QTimer.singleShot(0, self, self._restore)

    def _restore(self):
        if self.button.isChecked() and not self._timer.isActive():
            self._apply_enabled(True)

    def _appearance(self):
        enabled = self.button.isChecked()
        self.perch.setVisible(enabled)
        name = self.tr("Выключить Скрепа") if enabled else self.tr("Включить Скрепа")
        tip = name
        if enabled and self.contact is not None:
            tip += "\n" + self.tr("Щёлкните по самому Скрепу, чтобы поговорить. "
                                "Правая кнопка открывает настройки.")
        self.button.setAccessibleName(name)
        self.button.setToolTip(tip)
        self._configure_monitor()
        self.refresh_settings()

    def show_settings(self):
        if self.settings is None:
            from .companion_settings import CompanionSettings

            self.settings = CompanionSettings(self)
        self.settings.refresh()
        self.settings.show()
        self.settings.raise_()
        self.settings.activateWindow()

    def refresh_settings(self):
        if self.settings is not None:
            self.settings.refresh()

    def _configure_monitor(self):
        if self.monitor is not None:
            self.monitor.configure(self.preferences, character=self.button.isChecked() and self.preferences.beside)

    def _fold(self, folded):
        self.set_preferences(replace(self.preferences, collapsed=folded))

    def set_preferences(self, choices):
        old = self.preferences
        if old != choices:
            self.preferences = choices
            self._local_state.save_companion_behavior(choices)
        if self.actor is not None:
            if old.idle != choices.idle:
                # Time spent with idle motion off is not a missed animation.
                self._last_habit = monotonic()
                if not choices.idle and not self._away and not self._active:
                    self.flight.stop()
            if old.camera and not choices.camera:
                self.camera.fit()
            if old.travel and not choices.travel and self._active:
                self._editing = False
            if old.gestures and not choices.gestures:
                self.actor.command("idle")
            line = self._line()
            if line and not self._light(effect_kind(line.place)):
                self.actor.clear_agent_effect()
        self._configure_monitor()
        self.refresh_settings()
        self._changed()

    def _visit_frame(self):
        # A visit is the person's request to look at this step on Canvas.
        # A normal timeline change must never replay it or take the camera.
        if self.actor is not None:
            self._operation = None
            self._changed()

    def _replay_monitor(self):
        if self.actor is not None and self.monitor.expanded:
            self._replay += 1
            self.monitor.replay()
            self._changed()

    def _apply_enabled(self, enabled):
        if not enabled:
            self._stop_character()
        self._appearance()
        if enabled:
            self._timer.start()
            self._follow()

    def _create_actor(self):
        from screph_character import ContactGestures, MonitorPerformance, RobotActor

        # A single transparent scene spans the header and the scroll area. Its flight
        # path must not collide with controls behind the overlay.
        actor = self.actor = RobotActor(self.pane, base_scale=DOCK_SCALE, widget_surfaces=False)
        actor.show()
        actor.raise_()
        actor.place(self._home())
        self.flight = CompanionFlight(actor)
        self._visit = MonitorPerformance(actor, self.flight)
        self._responses = ContactGestures(actor)
        self._last_habit = monotonic()
        self._nap = 0.
        self._away = False
        # Reopening the window must not move the camera to an old receipt.
        self._operation = self._identity(self._line())

    def _home(self):
        center = self.actor.viewport().mapFromGlobal(self.perch.mapToGlobal(self.perch.rect().center()))
        return QPointF(center.x() + 19 * _STOPS[self._stop], center.y() + 1)

    def cleanup(self):
        self._stop_character()
        if self.monitor is not None:
            self.monitor.cleanup()
        if self.settings is not None:
            self.settings.close()

    def _stop_character(self):
        self._timer.stop()
        self._operation = None
        self._remove_actor()

    def reset_agent(self):
        if self.contact is not None:
            self.contact.cancel(forget=True)
        self._operation = None
        self._leave_monitor()
        self._interrupt()
        if self.actor is not None:
            self._dock(immediate=True)

    def _remove_actor(self):
        self._interrupt()
        self._visit = self._responses = None
        if self.contact is not None:
            self.contact.cancel()
        if self.actor is not None:
            actor, self.actor = self.actor, None
            self.flight = None
            actor.stop()
            actor.hide()
            actor.deleteLater()
        self._away = False

    def _clear_gesture(self):
        if self.actor.mode != "idle":
            self.actor.command("idle")
        self.actor.clear_look()

    def _interrupt(self, *, hover=False):
        self._active = False
        if self.tuning is not None:
            self.tuning.cancel()
        if hover:
            self.camera.hold()
        else:
            self.camera.cancel()
        if self.actor is not None:
            self.flight.stop()
            self._clear_gesture()
            self._last_habit = monotonic()

    def _occupied(self):
        return self._active or self.camera.moving or self.tuning is not None and self.tuning.busy

    def manual_input(self):
        """A quick Canvas gesture can begin and end between two follow ticks."""
        if self._occupied():
            self._interrupt()
        else:
            # A paused close-up can still own the automatic return.
            self.camera.cancel()

    def pause_for_person(self):
        self._interrupt(hover=True)
        if self.preferences.gestures:
            self._responses.greet(monotonic())
        else:
            self.actor.set_facing("auto")
        self._nap = 0.  # it looks up at the person and dozes off again

    def listening(self, active):
        if active != self._listening:
            self._listening = active
            self._changed()
        if self._responses and self.preferences.gestures:
            self._responses.listen(active)

    def acknowledge(self, ok):
        if self._responses and self.preferences.gestures:
            self._responses.received(ok)

    def _line(self):
        if self.agent is not None:
            key = self.agent.key
            return next((line for line in self._agent_view.lines if line.place.agent_key == key), None)

    @staticmethod
    def _identity(line):
        if line is not None:
            p = line.place
            return p.agent_key, p.operation_id, effect_kind(p), p.phase == "proposed"

    def _changed(self):
        if self._timer.isActive():
            self._follow()

    def _dock(self, *, immediate=False):
        home = self._home()
        if immediate or not self._away:
            if immediate or (home - self.flight.target).manhattanLength() > 2:
                self.flight.stop()
                self.actor.place(home, base_scale=DOCK_SCALE)
                self.flight.target = home
        else:
            self.flight.go(home, DOCK_SCALE)
        if self._away and not self.flight.moving:
            self._away = False

    def _begin(self, line, now):
        self._last_habit = now
        self._clear_gesture()
        self._active = bool(line and effect_kind(line.place))
        self._showing_since = None
        self._work_stop = None
        if not self._active:
            self.camera.fit()
            return
        self.actor.emotion("focused", seconds=1.2)
        self._local = current_frame(self.window, line)
        self._area = source_area(line.place)
        self._editing = (self.preferences.travel and self._local
                         and (line.place.phase == "applied" or line.place.kind == "image_edit.apply_operation"))
        if self.preferences.camera and self._local and not self._area.isEmpty():
            self.camera.focus(self._area)
        else:
            self.camera.fit()
        # The destination depends on the final projection. At a fixed zoom
        # go() can continue the same flight across consecutive edits.
        if self._editing and self.camera.moving:
            self.flight.stop()

    def _follow(self):
        if not self.perch.isVisible():
            if self.actor is not None:
                self._remove_actor()
            return
        if self.actor is None:
            self._create_actor()
        actor = self.actor
        self._show_state(monotonic())
        line = self._line()
        operation = self._identity(line)
        if self.contact is not None and self.contact.hold():
            self._operation = operation
            return
        if QApplication.mouseButtons() != Qt.MouseButton.NoButton:
            changed_step = self._operation != operation
            self._operation = operation
            self.manual_input()
            if self._visit.identity is not None:
                # Do not fly across a drag. A beam already confined to the
                # other frame can finish while the person edits their own.
                self.flight.stop()
                if (changed_step or not self.monitor.expanded or self.monitor.line != line
                        or not self.preferences.beside):
                    self._leave_monitor()
                return
            if self._away:
                self._dock()
            return
        # The selection changes before its pixels arrive. While Capture covers
        # the workspace, keep the latest step pending and leave the old image alone.
        if self.window.capture_bridge.pending_frame_publication() is not None:
            if self._occupied():
                self._interrupt()
            if self._away and self._visit.identity is None:
                self._dock()
            return
        now = monotonic()
        if self.tuning is not None and self.tuning.busy and self._tune():
            self._operation = operation
            self._last_habit = now
            del actor.records[:-_RECEIPTS]
            return
        if self.monitor is not None and self.monitor.other_frame(line):
            self._operation = operation
            self._watch_monitor(line, now)
            del actor.records[:-_RECEIPTS]
            return
        self._leave_monitor()
        if operation != self._operation:
            self._operation = operation
            self._begin(line, now)
        if self._active:
            if self._local and not current_frame(self.window, line):
                self._interrupt()
            else:
                self._watch(line, now)
        if not self._active:
            self.camera.fit()
            self._dock()
            if not self._away:
                self._rest(now)
        del actor.records[:-_RECEIPTS]

    def _show_state(self, now):
        """The state is a row of the list «Агенты». The work on a frame is its own sign."""
        if self.agent is None:
            return
        state = "listens" if self._listening else self.agent.sign
        if state == "works" and (self._active or self._away):
            state = ""
        if state != self._next_state:
            self._next_state, self._state_since = state, now
        if state != self._state and (now - self._state_since >= _STEADY_SECONDS
                                     or not {state, self._state} <= {"", "works"}):
            if self._state == "away":
                self.actor.clear_emotion()
            self._state = state
        self.actor.robot.setOpacity(_AWAY_OPACITY if self._state == "away" else 1.)
        self.perch.show_sign(self._state, self.agent.words)

    def _light(self, kind):
        return self.preferences.laser if kind == "laser" else self.preferences.spotlight

    def _leave_monitor(self):
        if self._visit is not None and self._visit.identity is not None:
            self._visit.release()
            self._last_habit = monotonic()

    def _watch_monitor(self, line, now):
        monitor, actor = self.monitor, self.actor
        if self._active:
            self._interrupt()
        else:
            self.camera.cancel()
        if not (monitor.expanded and monitor.line == line and self.preferences.beside):
            self._leave_monitor()
            self._dock()
            if not self._away:
                self._rest(now)
            return
        origin = monitor_origin(actor, monitor)
        station = origin + QPointF(monitor.width() + 24., monitor.height() - 13.)
        self._away = True
        kind = effect_kind(line.place)
        operation = self._operation
        identity = (operation, "monitor", self._replay)

        def aim():
            return monitor_origin(actor, monitor) + monitor.interest()

        def resolve():
            if monitor.line is None or self._identity(monitor.line) != operation:
                return None
            return monitor_target(actor, monitor, kind)

        self._visit.advance(now, identity, station, aim, resolve, ready=monitor.picture is not None,
                            light=bool(kind) and self._light(kind), gestures=self.preferences.gestures,
                            idle=self.preferences.idle, inspecting=monitor.inspection() is not None,
                            lift=monitor.screen.height() * .30)
        if self._visit.started is not None:
            monitor.presented()

    def _tune(self):
        """An edit of a setting stands beside its region, so it comes before the work on the image."""
        self._leave_monitor()
        if self._active:
            self._active = False
            self.flight.stop()
            self._clear_gesture()
        self.camera.fit()
        if self.camera.moving:
            return True
        if not self.tuning.follow(self._overlays()):
            return False
        self._away = True
        return True

    def _overlays(self):
        return (getattr(self.window, "_navigator_overlay", None), self.window.canvas_map_layer.minimap,
                self.monitor)

    def _watch(self, line, now):
        actor = self.actor
        view = self.pane.canvas_view
        overlays = self._overlays()
        if self._editing and not self.camera.moving:
            visible = visible_canvas(actor, view)
            area = (work_area(actor, view, self._area) if not self._area.isEmpty()
                    else QRectF(visible.center(), visible.center()))
            # A panel can appear during the flight or resize the viewport.
            # Reconsider the landing without replaying the agent's work.
            target = work_position(actor, visible, area, overlays, previous=self._work_stop)
            if target != self._work_stop and self._showing_since is not None:
                self._active = False
                self._clear_gesture()
                return
            if target is None:
                self._editing = False
            elif target != self._work_stop:
                self._work_stop = target
                self._away = True
                self.flight.go(target, WORK_SCALE)
        if not self._editing:
            self._dock()
        if self.camera.moving or self.flight.moving:
            return
        if self._showing_since is None:
            self._showing_since = now
            if self._light(effect_kind(line.place)):
                watch_work(actor, self.window, line, overlays)
        elapsed = now - self._showing_since
        gaze = agent_gaze(actor, self._agent_view.anchors())
        identity, point = gaze if gaze else (self._operation, visible_canvas(actor, view).center())
        actor.look_at(lambda: actor.agent_effects.aim or point, identity=identity)
        if self.preferences.gestures and self._local and .25 < elapsed < 1.65:
            # Framing includes the old contour of a move. Point at the
            # actual trace or scan, which can be far from that union's centre.
            def aim():
                if actor.agent_effects.aim is not None:
                    return actor.agent_effects.aim
                return point if self._area.isEmpty() else work_area(actor, view, self._area).center()

            actor.point_at(aim, identity=self._operation)
        elif actor.mode == "point":
            actor.command("idle")
        duration = max(3., min(6, len(line.place.regions)) * 1.05 + .45)
        if elapsed >= duration and line.place.phase != "running":
            self._active = False
            self._clear_gesture()
            self._last_habit = now

    def _rest(self, now):
        """At the scale. Only a free agent steps aside, and only one that nobody can reach sleeps."""
        if self._state or self.agent is not None and self.agent.sign:
            if self._stop:  # the place beside the figure is for the sign
                self._stop = 0
                self.flight.go(self._home(), DOCK_SCALE)
            if self._state == "away" and now >= self._nap:
                self._nap = now + _NAP_SECONDS
                self.actor.emotion("sleepy", seconds=_NAP_SECONDS + 5.)
        else:
            self._habit(now)

    def _habit(self, now):
        if not self.preferences.idle or now - self._last_habit < _REST_SECONDS or self.flight.moving:
            return
        self._last_habit = now
        self._stop = (self._stop + 1) % len(_STOPS)
        self.flight.go(self._home(), DOCK_SCALE)
        self.actor.emotion("curious", seconds=3.)
