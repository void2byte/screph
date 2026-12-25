"""Small adapter from authored cursor forecasts to the character's gaze.

Only the demonstration cursor and its current frame are read. There is no
global mouse polling, widget-tree scan, extra timer or scenario wait.
"""
from __future__ import annotations

from PySide6.QtCore import QObject, QPoint, QPointF, QRectF, Signal, Slot
from PySide6.QtWidgets import QWidget
from shiboken6 import isValid

from ..incidental_attention import IncidentalAttention


def forecast_rect(cursor, forecast):
    """Read a forecast's local logical rectangle, including live key targets."""
    reference = forecast.get("target_widget")
    if reference is None:
        return QRectF(forecast["target_rect"])
    target = reference()
    if target is None or not isValid(target) or not target.isVisible():
        return QRectF()
    local = forecast["target_local_rect"]
    if not QRectF(target.rect()).contains(local.center()):
        return QRectF()
    if local.width() > 2 or local.height() > 2:
        local = local.intersected(QRectF(target.rect()))
    origin = QPointF(cursor.mapFromGlobal(target.mapToGlobal(QPoint())))
    return local.translated(origin).intersected(QRectF(cursor.rect()))


def forecast_work_rect(cursor, forecast):
    """Live protection geometry is distinct from the point used for attention."""
    reference = forecast.get("work_widget", forecast.get("target_widget"))
    target = reference() if reference is not None else None
    if reference is not None and (target is None or not isValid(target) or not target.isVisible()):
        return QRectF()
    if target is not None:
        local = (QRectF(target.rect()) if forecast.get("work_full_widget", True) else
                 QRectF(forecast.get("work_local_rect", forecast.get("target_local_rect", QRectF()))))
        origin = QPointF(cursor.mapFromGlobal(target.mapToGlobal(QPoint())))
        rectangle = local.translated(origin).intersected(QRectF(cursor.rect()))
    elif cursor.action_forecast is not None and cursor.action_forecast["id"] == forecast["id"]:
        rectangle = QRectF(cursor.target_rect) if cursor.target_rect is not None else QRectF()
    else:
        rectangle = QRectF(forecast["target_rect"])
    if forecast["kind"] == "drag" and getattr(cursor, "tracing", False):
        rectangle = rectangle.united(cursor.frame_rect)
    return rectangle


class CursorAttention(QObject):
    action_planned = Signal(object)

    def __init__(self, director):
        super().__init__(director)
        self.director = director
        self.policy = IncidentalAttention()
        self.cursor = None
        self._connections = []
        self._forecasts = {}
        self._frames = {}
        self._frame_anchor = QRectF()
        self._frame_source = None
        self._frame_serial = 0
        self._pending_frame = None
        self._current_frame = None
        self._work_forecast = None

    def _current_cursor(self):
        execution = self.director.execution
        practice = getattr(execution, "cv_demo", None)
        if (isinstance(practice, QWidget) and isValid(practice)
                and practice is getattr(execution, "host", None)):
            return practice.cursor
        return getattr(execution, "cursor", None)

    def sync(self):
        cursor = self._current_cursor()
        if not isinstance(cursor, QWidget) or not isValid(cursor):
            cursor = None
        if cursor is self.cursor:
            return
        self.close()
        self.cursor = cursor
        if cursor is not None:
            self._connections = [cursor.action_planned.connect(self._on_plan),
                                 cursor.target_changed.connect(self._on_frame)]
            if cursor.action_forecast is not None:
                self._on_plan(cursor.action_forecast)
            self._on_frame(cursor.frame_rect)

    @Slot(object)
    def _on_plan(self, forecast):
        if forecast is None:
            self.reset()
            self.action_planned.emit(None)
            return
        identity = ("cursor", id(self.cursor), forecast["id"], forecast["kind"])
        self._forecasts[identity] = dict(forecast)
        while len(self._forecasts) > 128:
            self._forecasts.pop(next(iter(self._forecasts)))
        self.policy.offer(forecast["kind"], identity, now=self.director._now(),
                          duration=forecast["duration_s"], lead=forecast["lead_s"])
        # Signal delivery is synchronous: install the forecast before the input
        # producer resumes. The director remains the sole animation frame owner.
        self._apply_gaze()
        if forecast["kind"] in self.policy.ACTIONS:
            self._work_forecast = dict(forecast)
            if self.director._live():
                self.director.actor.work_area.protect(identity, self._work_regions)
            self.action_planned.emit(dict(forecast))

    def _work_regions(self):
        if self.cursor is None or not isValid(self.cursor) or self._work_forecast is None or not self.director._live():
            return ()
        rect = forecast_work_rect(self.cursor, self._work_forecast)
        if rect.isEmpty():
            return ()
        actor = self.director.actor
        external = actor.presentation.external
        source = getattr(getattr(external, "target", None), "widget", None)
        reference = self._work_forecast.get("work_widget", self._work_forecast.get("target_widget"))
        # An explicitly borrowed source may be carried during its explanation.
        # Actual held input and the finite input forecast keep strict exclusion.
        held = bool(getattr(self.cursor, "_held_buttons", ()) or getattr(self.cursor, "_held_keys", ()))
        strict = held or self.director._now() < self._work_forecast["issued_at"]+self._work_forecast["duration_s"]
        if (getattr(external, "item", None) is not None and source is not None and reference is not None
                and source is reference() and self._work_forecast.get("work_full_widget", True) and not strict):
            return ()
        origin = actor.viewport().mapFromGlobal(self.cursor.mapToGlobal(QPoint()))
        return (actor.mapToScene(rect.translated(QPointF(origin)).toAlignedRect()).boundingRect(),)

    @Slot(QRectF)
    def _on_frame(self, rectangle):
        rectangle = QRectF(rectangle)
        if rectangle.isEmpty():
            self._frame_anchor = QRectF()
            self._frame_source = None
            self._pending_frame = self._current_frame = None
            if self.policy.active is not None and self.policy.active.kind == "highlight":
                self.policy.clear()
            held = bool(getattr(self.cursor, "_held_buttons", ()) or getattr(self.cursor, "_held_keys", ()))
            if not held:
                self.release_work()
            return
        # A traced outline moves every frame. It belongs to the drag forecast;
        # its movement is not a succession of newly appearing objects.
        if getattr(self.cursor, "tracing", False):
            return
        previous = self._frame_anchor
        source = getattr(self.cursor, "_highlight_resolve", None)
        changed_source = source is not self._frame_source
        distance = (rectangle.center()-previous.center()).manhattanLength()
        overlap = rectangle.intersected(previous)
        area = max(1., min(rectangle.width()*rectangle.height(), previous.width()*previous.height()))
        fresh = (previous.isEmpty() or
                 (changed_source and (distance > 8. or overlap.width()*overlap.height()/area < .7)) or
                 (source is None and distance > 32. and overlap.width()*overlap.height()/area < .7))
        self._frame_source = source
        if fresh:
            self._frame_serial += 1
            self._frame_anchor = QRectF(rectangle)
            self._current_frame = ("highlight", id(self.cursor), self._frame_serial)
            self._pending_frame = self._current_frame
            if self._work_forecast is None or self.director._now() >= self._work_forecast["issued_at"]+self._work_forecast["duration_s"]:
                self._work_forecast = dict(id=self._frame_serial, kind="highlight",
                    target_rect=rectangle, issued_at=self.director._now(), duration_s=0.)
                self._work_forecast.update(getattr(self.cursor, "_work_target", None) or {})
                if self.director._live():
                    self.director.actor.work_area.protect(self._current_frame, self._work_regions)
        if self._current_frame is not None:
            self._frames[self._current_frame] = rectangle
        while len(self._frames) > 128:
            self._frames.pop(next(iter(self._frames)))

    def _scene_point(self):
        director, cursor = self.director, self.cursor
        notice = self.policy.active
        if (notice is None or not director._live() or cursor is None or not isValid(cursor)
                or (not cursor.isVisible() and notice.kind not in {"key", "modifier", "scroll"})
                or not director.host.isVisible()):
            return None
        window, host_window = cursor.window(), director.host.window()
        owner = window.parentWidget()
        # QWidget.isAncestorOf stops at a top-level window. An owned popup
        # keeps a QWidget parent even across that boundary; check one owner
        # window rather than scanning the interface or accepting foreign UI.
        if window is not host_window and (owner is None or owner.window() is not host_window):
            return None
        if notice.kind == "highlight":
            rectangle = self._frames.get(notice.identity, QRectF())
            if rectangle.isEmpty():
                return None
            point = rectangle.center()
        else:
            forecast = self._forecasts.get(notice.identity)
            if forecast is None:
                return None
            if notice.kind != "drag" or director._now() < notice.lead_until:
                rectangle = forecast_rect(cursor, forecast)
                current = cursor.action_forecast
                if (notice.kind in {"click", "drag"} and current is not None
                        and (current["id"], current["kind"]) == (forecast["id"], forecast["kind"])):
                    rectangle = cursor.frame_rect
                if rectangle.isEmpty():
                    return None
                point = rectangle.center()
            else:
                point = QPointF(cursor.position)
        # Both values are Qt logical coordinates, including nested viewports and
        # host changes. No device-pixel ratio or full ancestor inventory is needed.
        global_point = cursor.mapToGlobal(point.toPoint())
        viewport_point = director.actor.viewport().mapFromGlobal(global_point)
        return director.actor.mapToScene(viewport_point)

    def advance(self):
        self.sync()
        now = self.director._now()
        self.policy.advance(now)
        if self._pending_frame is not None:
            identity, self._pending_frame = self._pending_frame, None
            self.policy.offer("highlight", identity, now=now, duration=1.4)
        self._apply_gaze()

    def _apply_gaze(self):
        execution = self.director.execution
        if (not self.director._live() or getattr(getattr(execution, "clock", None), "paused", False)
                or getattr(getattr(execution, "demo_editor", None), "replay_paused", False)
                or (self.cursor is not None and getattr(self.cursor, "_paused_at", None) is not None)):
            return
        actor, notice = self.director.actor, self.policy.active
        if notice is None:
            actor.clear_look()
        elif actor.gaze_target is None or actor.gaze_target.identity != notice.identity:
            actor.look_at(self._scene_point, identity=notice.identity, head_weight=notice.head_weight)

    def reset(self):
        self.policy.clear()
        self._forecasts.clear()
        self._frames.clear()
        self._frame_anchor = QRectF()
        self._frame_source = None
        self._pending_frame = self._current_frame = None
        self.release_work()
        if self.director._live():
            self.director.actor.work_area.clear()
            self.director.actor.clear_look()

    def release_work(self):
        self._work_forecast = None
        if self.director._live():
            self.director.actor.work_area.clear()

    def finish_input(self):
        """End the press/type budget while retaining the displayed semantic target."""
        if self._work_forecast is not None:
            self._work_forecast["duration_s"] = 0.
            self._work_forecast["issued_at"] = self.director._now()

    def close(self):
        self.reset()
        for connection in self._connections:
            QObject.disconnect(connection)
        self._connections.clear()
        self.cursor = None
