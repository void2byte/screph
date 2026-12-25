"""One read-only candidate policy for Canvas gestures and menus.

Locks restrict mutation, never inspection. All frames use spatial priority;
source scope and individual visibility remain owned by CanvasController.
"""

from __future__ import annotations

from contextlib import contextmanager

from PySide6.QtGui import QPainterPathStroker

from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.selector.ui.canvas.geometry_qt_adapter import (
    geometry_to_painter_path,
)
from screen_selector.selector.ui.canvas.interaction.frames.geometry import (
    frame_pick_key,
    frame_contains_point,
    frame_may_contain_point,
    order_containing_frames,
)
from screen_selector.selector.ui.canvas.settings_access import (
    geometry_settings_for_controller,
)


def layer_selectable(controller, layer_id: str) -> bool:
    return bool(controller.view.layer_visible(layer_id))


def frames_at_point(controller, kind, pos):
    """One containment/visibility policy; entity controllers do not pick frames."""
    items = (
        controller.visible_features_map()
        if kind == "feature"
        else controller.visible_elements_map()
    )
    scale = controller.view.scale_factor
    width = geometry_settings_for_controller(controller).get_path_hit_width() / scale
    return order_containing_frames(
        item
        for item in items.values()
        if frame_contains_point(item, pos, stroke_width=width, point_radius=8.0 / scale)
    )


def _on_outline(controller, item, pos) -> bool:
    if not getattr(controller, "select_region_outlines", False):
        return True
    geometry = getattr(item, "geometry_v1", None)
    if geometry is None:
        geometry = getattr(getattr(item, "geometry", None), "geometry_v1", None)
    if geometry is None:
        return True
    scale = controller.view.scale_factor
    stroke = QPainterPathStroker()
    stroke.setWidth(12.0 / scale)
    return stroke.createStroke(geometry_to_painter_path(geometry)).contains(pos)


@contextmanager
def pointer_hit_scope(controller):
    """Share the hit tests of one pointer event.

    Hover, the resize-handle target, the cursor shape and the cursor hint each
    ask what lies under the same point while one move is dispatched (about
    five full visibility passes per move). The answer can change only when a
    projection is rebuilt in between, which advances the render revision.
    """
    if getattr(controller, "_pointer_hit_memo", None) is not None:
        yield
        return
    controller._pointer_hit_memo = {}
    try:
        yield
    finally:
        controller._pointer_hit_memo = None


def subjects_at_point(controller, pos, *, objects_only=False, prune_visibility=True):
    memo = getattr(controller, "_pointer_hit_memo", None)
    key = None
    if memo is not None:
        key = (
            float(pos.x()),
            float(pos.y()),
            bool(objects_only),
            bool(prune_visibility),
            int(getattr(controller, "_render_revision", 0)),
            float(controller.view.scale_factor),
        )
        cached = memo.get(key)
        if cached is not None:
            return cached
    found = _subjects_at_point(
        controller, pos, objects_only=objects_only, prune_visibility=prune_visibility
    )
    if key is not None:
        memo[key] = found
    return found


def _subjects_at_point(controller, pos, *, objects_only, prune_visibility):
    result = []
    scale = controller.view.scale_factor
    frames = controller.visible_frame_maps(
        prune=prune_visibility,
        candidate_filter=lambda item: frame_may_contain_point(item, pos, point_radius=8.0 / scale),
    )
    width = geometry_settings_for_controller(controller).get_path_hit_width() / scale
    layers = tuple(controller.view.canvas_layer_states)
    for layer in reversed(layers):
        if not layer_selectable(controller, layer):
            continue
        if layer == "measurements" and not objects_only:
            finder = getattr(controller.view, "measurement_at_canvas_position", None)
            identifier = str(finder(pos) or "") if callable(finder) else ""
            if identifier:
                result.append(SelectionSubject.measurement(identifier))
        if layer == "features":
            result.extend(
                SelectionSubject.feature(str(item.id))
                for item in frames.features.values()
                if frame_contains_point(item, pos, stroke_width=width, point_radius=8.0 / scale)
                and _on_outline(controller, item, pos)
            )
        if layer == "annotations":
            node_finder = getattr(
                getattr(controller.view, "element_renderer", None),
                "dataset_node_at",
                None,
            )
            node_edge = (
                node_finder(pos, scale_factor=scale) if callable(node_finder) and not objects_only else ""
            )
            if node_edge:
                result.append(SelectionSubject.edge(node_edge))
            renderer = getattr(controller.view, "edge_renderer", None)
            if renderer is not None and not objects_only:
                marker_getter = getattr(renderer, "get_marker_at_pos", None)
                marker = (
                    marker_getter(pos, scale_factor=controller.view.scale_factor)
                    if callable(marker_getter) else None
                )
                info = (
                    marker
                    if marker and marker.get("type") == "mid"
                    else renderer.get_edge_at_pos(
                        pos, controller._get_edge_hit_width_canvas()
                    )
                )
                identifier = str((info or {}).get("edge_id") or "")
                if identifier in controller.edges_map:
                    result.append(SelectionSubject.edge(identifier))
            result.extend(
                SelectionSubject.element(str(item.id))
                for item in frames.elements.values()
                if frame_contains_point(item, pos, stroke_width=width, point_radius=8.0 / scale)
                and _on_outline(controller, item, pos)
            )
    result = list(dict.fromkeys(result))
    # Frame kind and layer insertion do not change spatial priority. Preserve
    # the existing slots of edges/measurements while ordering all frame slots.
    stores = {
        "element": controller.elements_cache,
        "feature": controller.features_cache,
    }
    slots = [i for i, subject in enumerate(result) if subject.kind.value in stores]
    frames = sorted(
        (result[i] for i in slots),
        key=lambda subject: (
            frame_pick_key(stores[subject.kind.value][subject.id]),
            subject.kind.value,
        ),
    )
    for i, subject in zip(slots, frames):
        result[i] = subject
    return tuple(result)


def choose_at_point(
    controller, pos, *, cycle=False, objects_only=False, remember=True, candidates=None,
):
    if candidates is None:
        candidates = subjects_at_point(controller, pos, objects_only=objects_only)
    pin = getattr(controller, "_hover_pick_pin", None)
    if pin is not None:
        point, subject = pin
        scale = controller.view.scale_factor
        if (pos - point).manhattanLength() * scale <= 12 and subject in candidates:
            return subject
        controller._hover_pick_pin = None
    if not candidates:
        if remember:
            controller._subject_pick_cycle = None
        return None
    previous = getattr(controller, "_subject_pick_cycle", None)
    index = 0
    if cycle and previous is not None:
        x, y, old_candidates, old_index = previous
        if (abs(pos.x() - x) + abs(pos.y() - y)) * controller.view.scale_factor <= 3 and old_candidates == candidates:
            index = (old_index + 1) % len(candidates)
    if remember:
        controller._subject_pick_cycle = (pos.x(), pos.y(), candidates, index)
    return candidates[index]


def cycle_hover_candidate(controller, direction):
    """Preview overlaps without changing active subject or SelectionSet."""
    from PySide6.QtCore import QPointF
    from .hover import set_hover_subject

    point = controller.current_mouse_pos
    candidates = subjects_at_point(controller, point, objects_only=True)
    if not candidates:
        return False
    current = choose_at_point(controller, point, cycle=True, objects_only=True, remember=False)
    index = candidates.index(current) if current in candidates else 0
    subject = candidates[(index + direction) % len(candidates)]
    controller._hover_pick_pin = (QPointF(point), subject)
    set_hover_subject(controller, subject, publish=False)
    controller.interaction_policy.refresh_hover()
    return True


def select_subject(controller, subject):
    if subject.kind.value == "feature":
        controller.feature_controller.select_feature(subject.id)
    elif subject.kind.value == "element":
        controller._on_element_selected_from_controller(subject.id)
    else:
        controller.set_selection_subject(subject)


def describe_subject(controller, subject) -> str:
    stores = {
        "element": controller.elements_cache,
        "feature": controller.features_cache,
        "edge": controller.edges_map,
    }
    item = stores.get(subject.kind.value, {}).get(subject.id)
    return str(getattr(item, "name", "") or subject.id)
