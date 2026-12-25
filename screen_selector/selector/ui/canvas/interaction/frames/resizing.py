"""Shared resize targeting and transaction lifecycle for every frame kind."""

from dataclasses import dataclass, replace

from PySide6.QtCore import Qt, QRectF, QCoreApplication

from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.selector.ui.canvas.interaction.frames.geometry import (
    frame_pick_key,
    frame_geometry,
)
from screen_selector.selector.application.authoring.geometry_transaction import (
    FrameGeometryTransaction,
)
from visual_authoring import GeometryBounds
from screen_selector.selector.ui.canvas.settings_access import (
    geometry_settings_for_controller,
)
from screen_selector.selector.ui.canvas.interaction.frames.handles import (
    handle_distance,
    handle_size,
    resize_handle_at_point,
)
from screen_selector.selector.ui.canvas.interaction.frames.picking import (
    choose_at_point,
    select_subject,
)


@dataclass(frozen=True)
class ResizeTarget:
    subject: SelectionSubject
    handle: object
    transaction: FrameGeometryTransaction | None = None
    geometry: object = None


def _owner(controller, subject):
    return (
        controller.element_controller
        if subject.kind.value == "element"
        else controller.feature_controller
    )


def _item(controller, subject):
    cache = (
        controller.elements_cache
        if subject.kind.value == "element"
        else controller.features_cache
    )
    return cache.get(subject.id)


def _editable(controller, subject, item):
    layer = "annotations" if subject.kind.value == "element" else "features"
    return (
        item is not None
        and controller.view.layer_visible(layer)
        and controller.frame_document.availability((subject,)) is None
    )


def _hit(controller, subject, item, point):
    """(distance, target) of a handle under the pointer, else None."""
    if not _editable(controller, subject, item):
        return None
    handle = resize_handle_at_point(_owner(controller, subject), item, point)
    if handle is None:
        return None
    return handle_distance(item, handle, point), ResizeTarget(subject, handle)


def _visible(controller, subject):
    if subject.kind.value == "element":
        return controller.is_element_visible(subject.id)
    return controller.is_feature_visible(subject.id)


def _pinned(controller, point):
    """An explicit [ / ] choice still holds for the next gesture."""
    pin = getattr(controller, "_hover_pick_pin", None)
    if pin is None:
        return None
    pinned_point, subject = pin
    if (point - pinned_point).manhattanLength() * controller.view.scale_factor <= 12:
        return subject
    return None


def _selected_hit(controller, point):
    subject = controller.selection_subject
    if subject.kind.value not in {"element", "feature"}:
        return None
    item = _item(controller, subject)
    if item is None or not _visible(controller, subject):
        return None
    return _hit(controller, subject, item, point)


def target_at_point(controller, point):
    """Choose whose handle the pointer takes, as editors with selection handles do.

    The selected frame's handles come first (Fabric.js tests the active
    object's controls before any other object, draw.io asks the selection
    handlers first). Another border takes the pointer only when it is clearly
    closer: nearer than the selected border by more than half a visible
    handle. Otherwise the frame under the pointer keeps its handles, and
    outside every frame the nearest border wins. Containment and selection
    rules of clicks and relations do not change.
    """
    pinned = _pinned(controller, point)
    selected = None if pinned is not None else _selected_hit(controller, point)
    subject = choose_at_point(
        controller, point, cycle=True, objects_only=True, remember=False
    )
    if subject is not None:
        hit = _hit(controller, subject, _item(controller, subject), point)
        others = [hit] if hit is not None else []
    else:
        others = []
        for kind, items in (
            ("element", controller.visible_elements_map()),
            ("feature", controller.visible_features_map()),
        ):
            for item_id, item in items.items():
                candidate = (
                    SelectionSubject.element(item_id)
                    if kind == "element"
                    else SelectionSubject.feature(item_id)
                )
                hit = _hit(controller, candidate, item, point)
                if hit is not None:
                    others.append(
                        (hit[0], frame_pick_key(item), hit[1])
                    )
        others = [
            (distance, target)
            for distance, _key, target in sorted(others, key=lambda e: (e[0], e[1]))
        ]
    if selected is not None:
        others = [hit for hit in others if hit[1].subject != selected[1].subject]
    if selected is None:
        return others[0][1] if others else None
    if not others:
        return selected[1]
    # Half a visible handle: inside it the selected frame's handle is what the
    # user sees under the pointer, whichever border is a little closer.
    band = handle_size(_owner(controller, selected[1].subject)) / 2.0
    nearest = others[0]
    return nearest[1] if nearest[0] + band < selected[0] else selected[1]


def begin_resize(controller, event):
    if event.modifiers() != Qt.KeyboardModifier.NoModifier:
        return False
    point = controller.view.map_widget_to_canvas(event.position())
    target = target_at_point(controller, point)
    if target is None:
        return False
    if not controller.finalize_pending_geometry_edit(trigger="universal_resize"):
        return True
    select_subject(controller, target.subject)
    controller.clear_selection_set(reason="universal_resize")
    item = _item(controller, target.subject)
    if not _editable(controller, target.subject, item):
        return True
    subject = target.subject
    session = FrameGeometryTransaction(
        controller.frame_document,
        (point.x(), point.y()),
        (subject.id,) if subject.kind.value == "element" else (),
        (subject.id,) if subject.kind.value == "feature" else (),
    )
    controller._universal_resize_target = replace(
        target,
        transaction=session,
        geometry=frame_geometry(item),
    )
    controller._universal_resize_hover = target
    if isinstance(target.handle, tuple):
        _owner(controller, subject).active_vertex_index = target.handle[1]
    controller._subject_pick_cycle = None
    controller._update_cursor_shape(point)
    controller.update_view()
    return True


def update_resize(controller, event):
    target = controller._universal_resize_target
    if target is None:
        return False
    session = target.transaction
    if (
        not event.buttons() & Qt.MouseButton.LeftButton
        or not session.current()
        or not session.allowed()
    ):
        cancel_resize(controller)
        return True
    from screen_selector.selector.ui.canvas.interaction.frames.constraints import (
        resized_rect,
        snap_point,
    )
    from screen_selector.selector.ui.authoring.frames.contour import vertex_position
    from screen_selector.selector.ui.canvas.interaction.frames.source_affinity import (
        report_block,
    )

    subject, geometry = target.subject, target.geometry
    point = controller.view.map_widget_to_canvas(event.position())
    modifiers = event.modifiers()
    try:
        if isinstance(target.handle, tuple) and target.handle[0] == "vertex":
            point = vertex_position(controller, subject, point, modifiers)
            points = list(geometry.points)
            points[target.handle[1]] = (point.x(), point.y())
            changed = replace(geometry, points=tuple(points))
        else:
            point = snap_point(
                controller,
                point,
                excluded=((subject.kind.value, subject.id),),
                modifiers=modifiers,
            )
            b = geometry.bounds
            rect = resized_rect(
                QRectF(b.left, b.top, b.width, b.height),
                target.handle,
                point,
                minimum=geometry_settings_for_controller(controller).get_min_size(),
                proportions=controller.frame_action_state.keep_proportions
                or bool(modifiers & Qt.KeyboardModifier.ShiftModifier),
            )
            changed = geometry.transformed_to_bounds(
                GeometryBounds(rect.left(), rect.top(), rect.right(), rect.bottom())
            )
        session.apply_geometries({(subject.kind.value, subject.id): changed})
    except ValueError as error:
        report_block(controller, str(error))
    controller.update_view()
    return True


def finish_resize(controller, event):
    target = controller._universal_resize_target
    if target is None:
        return False
    controller._universal_resize_target = None
    # The caller rebuilds the projection after the cursor follows the result.
    target.transaction.finish(
        label=QCoreApplication.translate("FrameGeometryDialog", "Геометрия областей"),
        reason="resize_frame",
    )
    return True


def cancel_resize(controller):
    target = getattr(controller, "_universal_resize_target", None)
    if target is None:
        return False
    controller._universal_resize_target = None
    controller._universal_resize_hover = None
    target.transaction.cancel()
    controller.selection_auto_pan.stop()
    controller._update_cursor_shape(controller.current_mouse_pos)
    controller.update_view()
    return True


def invalidate_objects(controller, kind, object_ids):
    """Cancel before a visibility/lock transition discards owner snapshots."""
    target = getattr(controller, "_universal_resize_target", None)
    if (
        target is not None
        and target.subject.kind == kind
        and target.subject.id in object_ids
    ):
        cancel_resize(controller)
    hover = getattr(controller, "_universal_resize_hover", None)
    if (
        hover is not None
        and hover.subject.kind == kind
        and hover.subject.id in object_ids
    ):
        controller._universal_resize_hover = None
