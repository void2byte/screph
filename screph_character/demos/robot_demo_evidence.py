"""Finite, typed interaction receipts for the character's settings tour."""
from dataclasses import asdict
import math

from PySide6.QtCore import QEvent, QObject, QPoint, Qt
from shiboken6 import isValid


def rect_values(rect):
    return [rect.x(), rect.y(), rect.width(), rect.height()]


def _widget_rect(actor, widget):
    if not isValid(widget) or not widget.isVisible():
        return None
    origin = actor.viewport().mapFromGlobal(widget.mapToGlobal(QPoint()))
    return rect_values(actor.mapToScene(widget.rect().translated(origin)).boundingRect())


def _control_name(actor, widget):
    for attr in ("tray_app_tab", "logging_settings_tab"):
        page = getattr(actor.parentWidget(), attr, None)
        if page is not None and isValid(page):
            for name, value in vars(page).items():
                if value is widget:
                    return attr+"."+name
    return widget.objectName() or type(widget).__name__


def pointing_sample(actor, widget, avoid, *, expected_command_id=None):
    """Read the already resolved actor frame; never invoke its target resolver."""
    snapshot = actor.target_snapshot
    state = actor.approach_state
    target = actor.point_target
    owns_target = (actor.approach.active and not actor.observation.active
                   and (expected_command_id is None or state.command_id == expected_command_id)
                   and target is not None and target.widget is widget
                   and snapshot.identity == target.identity)
    target_available = owns_target and snapshot.available
    robot = actor.robot
    tip = robot.finger_tip(actor.point_side) if owns_target and actor._point_rendered else None
    candidate = actor.approach.candidate
    candidate_current = owns_target and state.accepted and candidate is not None
    omitted = (None if candidate_current else "rejected_command" if not state.accepted
               else "inactive_command" if not actor.approach.active else "superseded_command")
    return {
        "kind": "strict_point",
        "command": asdict(state),
        "target_available": target_available,
        "target_scene_rect": rect_values(snapshot.rect) if target_available else None,
        "target_point": [snapshot.point.x(), snapshot.point.y()] if target_available else None,
        "source_visible": bool(isValid(widget) and widget.isVisible()),
        "avoid": [{"name": _control_name(actor, value),
                   "scene_rect": _widget_rect(actor, value)} if isValid(value)
                  else {"name": "destroyed", "scene_rect": None} for value in avoid],
        "position": [robot.x(), robot.y()], "scale": robot.scale(),
        "device_pixel_ratio": actor.devicePixelRatioF(),
        "viewport_transform": [getattr(actor.viewportTransform(), f"m{row}{col}")()
                               for row in (1, 2, 3) for col in (1, 2, 3)],
        "angles": dict(robot.angles), "body_yaw": robot.body_yaw,
        "head_yaw": robot.head_yaw, "thrust": robot.thrust,
        "finger_tip": [tip.x(), tip.y()] if tip is not None else None,
        "finger_error": (math.hypot(tip.x()-snapshot.point.x(), tip.y()-snapshot.point.y())
                         if tip is not None and target_available else None),
        "candidate": asdict(candidate) if candidate_current else None,
        "candidate_current": candidate_current,
        "candidate_omitted_reason": omitted,
        "motion_busy": actor.motion.busy,
        "flight_phase": actor.motion_frame.flight_phase,
    }


def observation_sample(actor, widget, avoid, *, expected_command_id=None):
    """Observation evidence has no hand-contact or point-ready measurements."""
    snapshot = actor.target_snapshot
    state = actor.observation_state
    target = actor.observation.target
    target_available = (actor.observation.active
                        and (expected_command_id is None or state.command_id == expected_command_id)
                        and target is not None and target.widget is widget
                        and snapshot.identity == target.identity and snapshot.available)
    robot = actor.robot
    return {
        "kind": "read_only_observation",
        "command": asdict(state),
        "target_available": target_available,
        "target_scene_rect": rect_values(snapshot.rect) if target_available else None,
        "target_point": [snapshot.point.x(), snapshot.point.y()] if target_available else None,
        "source_visible": bool(isValid(widget) and widget.isVisible()),
        "avoid": [{"name": _control_name(actor, value),
                   "scene_rect": _widget_rect(actor, value)} if isValid(value)
                  else {"name": "destroyed", "scene_rect": None} for value in avoid],
        "position": [robot.x(), robot.y()], "scale": robot.scale(),
        "paint_scene_rect": rect_values(robot.sceneBoundingRect()),
        "motion_busy": actor.motion.busy,
        "head_yaw": robot.head_yaw,
    }


class NavigationInputEvidence(QObject):
    """Observe only the two nav clicks; dispatch stays in shared click_widget."""
    def __init__(self, widget, callback, parent):
        super().__init__(parent)
        self.widget, self.callback = widget, callback
        self.errors = []
        widget.installEventFilter(self)

    def eventFilter(self, watched, event):
        if (event.type() in {QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease}
                and event.button() == Qt.MouseButton.LeftButton):
            try:
                self.callback("press" if event.type() == QEvent.Type.MouseButtonPress else "release",
                              input_position=[event.position().x(), event.position().y()])
            except Exception as error:
                # A diagnostic cannot prevent shared finally from releasing input.
                self.errors.append(str(error))
        return False

    def close(self):
        if isValid(self.widget):
            self.widget.removeEventFilter(self)
        self.callback = None
        self.widget = None
        self.deleteLater()


def stopped_resources(actor, cursor, intro):
    """Inspect stopped resources before they are scheduled for deletion."""
    return {
        "actor": ({"visible": actor.isVisible(), "timer_active": actor.timer.isActive(),
                   "motion_busy": actor.motion.busy, "point_target": actor.point_target is not None,
                   "approach_active": actor.approach.active,
                   "relocation_active": actor.relocation.active,
                   "observation_active": actor.observation_state.phase in {"acquiring", "observed"},
                   "presentation_busy": actor.presentation.busy,
                   "target_available": actor.target_snapshot.available}
                  if actor is not None and isValid(actor) else None),
        "cursor": ({"visible": cursor.isVisible(), "timer_active": cursor.timer.isActive(),
                    "highlight_timer_active": cursor._highlight_timer.isActive(),
                    "animation_timer_active": cursor._animation_timer.isActive(),
                    "resolver": cursor.resolve is not None,
                    "highlight_resolver": cursor._highlight_resolve is not None,
                    "held_buttons": bool(cursor._held_buttons), "held_keys": bool(cursor._held_keys)}
                   if cursor is not None and isValid(cursor) else None),
        "intro_visible": bool(intro is not None and isValid(intro) and intro.isVisible()),
    }
