"""Translate reviewed work into current, visible Canvas coordinates for the optional actor."""

from __future__ import annotations

from collections.abc import Mapping

from PySide6.QtCore import QCoreApplication, QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import QCursor, QPainterPath, QTransform
from PySide6.QtWidgets import QApplication
from shiboken6 import isValid

from screen_selector.selector.application.authoring.frame_scope import parse_source_frame_ref


def effect_kind(place):
    if place.stale or place.phase in {"failed", "cancelled", "refused", "rejected", "unknown"}:
        return ""
    if place.kind in ("capture.read_frame", "capture.seek_frame"):
        return "scan"
    if place.kind == "cv.run_current":
        return "analyze" if place.phase == "running" else "pulse"
    if place.kind == "image_edit.apply_operation":
        return "pulse"
    if place.regions and place.phase in {"proposed", "applied"}:
        return "laser"
    return ""


def region_outline(region):
    points = region.points
    path = QPainterPath()
    if region.shape in {"rect", "ellipse"}:
        rect = QRectF(QPointF(*points[0]), QPointF(*points[1])).normalized()
        if region.shape == "rect":
            path.addRect(rect)
        else:
            path.addEllipse(rect)
    else:
        path.moveTo(*points[0])
        for point in points[1:]:
            path.lineTo(*point)
        if region.shape == "polygon":
            path.closeSubpath()
    return path


def shows_placement(window, target, frame, size=None):
    """Match published pixels, not just Capture's (possibly ahead) playhead."""
    if window.canvas_map_layer.covers_image:
        return False
    view = window.canvas_workspace.primary_pane().canvas_view
    return (view.presentation_id == "source" and view.isVisible() and view.image_crop_rect() is None
            and shows_frame(window.canvas_controller.image_source, target, frame, size))


def shows_frame(source, target, frame, size=None):
    """Whether Canvas holds the picture of this place on the timeline, however it is looked at now."""
    if source is None or target is None or frame is None or size and size != (source.width, source.height):
        return False
    # The same source image can occur in several clips. The line's index
    # has been resolved again after edits, unlike the index in the receipt.
    placement = source.context.metadata.get("capture_timeline_placement")
    if (not isinstance(placement, Mapping)
            or placement.get("timeline_id") != target.timeline_id
            or placement.get("clip_id") != target.clip_id
            or placement.get("timeline_frame_index") != frame):
        return False
    bound = parse_source_frame_ref(source.frame_ref)
    expected = target.source_frame_ref
    return (bound is not None and bound.asset_id == expected.asset_id
            and bound.asset_revision_id == expected.asset_revision_id
            and bound.source_frame_ordinal == expected.source_frame_ordinal)


def source_area(place):
    """Include the old contour in a move, even when only the new one is traced."""
    points = [point for region in (*place.before_regions, *place.regions) for point in region.points]
    if not points:
        return QRectF(*place.focus_rect) if place.focus_rect else QRectF()
    xs, ys = zip(*points)
    return QRectF(min(xs), min(ys), max(1., max(xs) - min(xs)), max(1., max(ys) - min(ys)))


def current_frame(window, line):
    return shows_placement(window, line.place.target, line.frame, line.place.source_size)


def visible_canvas(actor, view):
    viewport = view.parentWidget()
    top = actor.viewport().mapFromGlobal(viewport.mapToGlobal(QPoint()))
    return QRectF(top.x(), top.y(), viewport.width(), viewport.height()).intersected(actor.sceneRect())


def work_area(actor, view, area):
    offset = QPointF(actor.viewport().mapFromGlobal(view.mapToGlobal(QPoint())))
    return QRectF(offset + view.map_canvas_to_widget(area.topLeft()),
                  offset + view.map_canvas_to_widget(area.bottomRight())).normalized()


def monitor_origin(actor, monitor):
    return actor.mapToScene(actor.viewport().mapFromGlobal(monitor.mapToGlobal(QPoint())))


def monitor_target(actor, monitor, kind):
    """Reproject through the monitor's live crop, independent of the person's Canvas transform."""
    from screph_character import AgentEffectTarget

    picture = monitor.picture
    if picture is None or not monitor.expanded or not kind or not actor.isVisible():
        return None
    origin = monitor_origin(actor, monitor)
    screen = monitor.screen.translated(origin)
    bounds = monitor.projection().translated(origin)
    area = screen.intersected(bounds)
    if area.isEmpty() or not actor.sceneRect().contains(area):
        return None
    mapping = QTransform.fromTranslate(bounds.x(), bounds.y())
    mapping.scale(bounds.width() / picture.size[0], bounds.height() / picture.size[1])
    paths = ()
    if kind == "laser":
        paths = tuple(mapping.map(path) for path in picture.after[:AgentEffectTarget.TRACE_LIMIT])
        if not paths or not all(screen.adjusted(-.1, -.1, .1, .1).contains(path.boundingRect()) for path in paths):
            return None
    elif not picture.focus.isEmpty():
        area = mapping.mapRect(picture.focus).intersected(area)
    return AgentEffectTarget(kind, area, paths, picture.proposed)


def _board(actor, visible, overlays, pointer, pinned):
    from screph_character import preview_board

    viewport = actor.viewport()
    avoid = [QRectF(pointer.x() - 24, pointer.y() - 24, 48, 48)]
    for widget in overlays:
        if widget is not None and isValid(widget) and widget.isVisible():
            origin = viewport.mapFromGlobal(widget.mapToGlobal(QPoint()))
            avoid.append(QRectF(origin.x(), origin.y(), widget.width(), widget.height()))
    if pinned is None:
        return preview_board(actor.robot.pos(), visible, avoid)
    if visible.contains(pinned) and not any(pinned.intersects(item) for item in avoid):
        return pinned
    return None


def resolve_effect(actor, window, line, kind, paths, overlays, prior, focus):
    """Never project a remote outline onto a different document or a processed pane."""
    from screph_character import AgentEffectTarget

    if QApplication.mouseButtons() != Qt.MouseButton.NoButton or not actor.isVisible():
        return None
    place = line.place
    view = window.canvas_workspace.primary_pane().canvas_view
    source = window.canvas_controller.image_source
    viewport = actor.viewport()
    pointer = viewport.mapFromGlobal(QCursor.pos())
    visible = visible_canvas(actor, view)
    bounds = None
    label, board = "", None
    if (prior is None or prior.board is None) and current_frame(window, line):
        bounds = work_area(actor, view, QRectF(0, 0, source.width, source.height))
        size = source.width, source.height
        if bounds.isEmpty() or not visible.intersects(bounds):
            bounds = None
        elif paths:
            transform = QTransform.fromTranslate(bounds.left(), bounds.top())
            transform.scale(bounds.width() / size[0], bounds.height() / size[1])
            if not all(visible.contains(transform.mapRect(path.boundingRect())) for path in paths):
                bounds = None
    if bounds is None:
        if prior is not None and prior.board is None:
            return None  # The contour left the visible source during this gesture.
        if line.frame is None and place.target is not None:
            return None
        board = _board(actor, visible, overlays, pointer, prior.board if prior is not None else None)
        if board is None:
            return None
        label = (QCoreApplication.translate("CanvasCompanion", "Кадр {number}").format(number=line.frame + 1)
                 if line.frame is not None else place.method)
        if kind == "laser" and len(place.regions) > len(paths):
            label = QCoreApplication.translate("CanvasCompanion", "{frame} · {shown} из {total}").format(
                frame=label, shown=len(paths), total=len(place.regions))
        bounds = board.adjusted(5., 23., -5., -5.)
        size = place.source_size
        if size:
            scale = min(bounds.width() / size[0], bounds.height() / size[1])
            center = bounds.center()
            bounds = QRectF(0, 0, scale * size[0], scale * size[1])
            bounds.moveCenter(center)
    area = bounds.intersected(visible)
    transformed = ()
    if size:
        mapping = QTransform.fromTranslate(bounds.left(), bounds.top())
        mapping.scale(bounds.width() / size[0], bounds.height() / size[1])
        if kind == "laser":
            transformed = tuple(mapping.map(path) for path in paths)
            if not transformed:
                return None
        elif focus is not None:
            area = mapping.mapRect(focus).intersected(area)
    if area.isEmpty():
        return None
    return AgentEffectTarget(kind, area, transformed, place.phase == "proposed", board, label)


def watch_work(actor, window, line, overlays):
    """The character owns timing and painting. Selector supplies only verified source geometry."""
    from screph_character import AgentEffectTarget

    place = line.place
    kind = effect_kind(place)
    if not kind:
        actor.clear_agent_effect()
        return
    identity = place.agent_key, place.operation_id, kind, place.phase == "proposed"
    if actor.agent_effects.identity == identity:
        return
    paths = tuple(region_outline(row) for row in place.regions[:AgentEffectTarget.TRACE_LIMIT]) if kind == "laser" else ()
    focus = QRectF(*place.focus_rect) if place.focus_rect else None
    if kind == "pulse" and place.regions:
        focus = source_area(place)
    prior = None

    def resolve():
        nonlocal prior
        prior = resolve_effect(actor, window, line, kind, paths, overlays, prior, focus)
        return prior

    actor.show_agent_effect(identity, resolve)
