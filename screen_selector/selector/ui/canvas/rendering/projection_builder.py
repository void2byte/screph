from __future__ import annotations

from screen_selector.selector.ui.canvas.interaction.gesture_policy import effective_mode, uses_resize_handles

from screen_selector.selector.ui.canvas.adapters.visibility import (
    visible_edges_for_frames,
    feature_matches_for_frames,
)

import logging
from time import perf_counter_ns

from screen_selector.selector.domain.canvas_render_snapshot import (
    BorrowedCanvasRenderView,
)

from screen_selector.selector.ui.canvas.settings_access import (
    geometry_settings_for_controller,
)
from screen_selector.selector.application.creation_tools import (
    is_creation_interaction_mode,
)
from screen_selector.selector.application.feature_status import (
    feature_relation_index,
    feature_statuses_for_features,
    feature_validation_context_from_canvas,
)
from screen_selector.selector.application.feature_semantic_overlay import (
    active_selector_mode_for_canvas,
    feature_semantic_overlays_for_features,
)
from screen_selector.selector.domain.selection_subject import (
    SelectionSubjectKind,
)
from screen_selector.selector.domain.selection_area import (
    is_geometry_only_selection_area,
)
from screen_selector.shared.enums import InteractionMode

logger = logging.getLogger(__name__)


def _record_render_stage(
    controller,
    stage: str,
    started_ns: int,
    *,
    render_revision: int,
    element_count: int = 0,
    feature_count: int = 0,
    accepted: bool = True,
    cache_hit: bool = False,
    duration_ns: int | None = None,
) -> None:
    metrics = getattr(controller, "render_metrics", None)
    recorder = getattr(metrics, "record", None)
    if not callable(recorder):
        return
    hub = getattr(controller, "projection_hub", None)
    pane_ids_getter = getattr(hub, "pane_ids", None)
    pane_ids = pane_ids_getter() if callable(pane_ids_getter) else ()
    recorder(
        stage,
        (
            perf_counter_ns() - started_ns
            if duration_ns is None
            else max(0, int(duration_ns))
        ),
        render_revision=render_revision,
        pane_count=len(pane_ids),
        element_count=element_count,
        feature_count=feature_count,
        accepted=accepted,
        cache_hit=cache_hit,
    )


def get_edge_hit_width_canvas(controller) -> float:
    base = geometry_settings_for_controller(controller).get_path_hit_width()
    return base / controller.view.scale_factor


def edge_focus_enabled(controller) -> bool:
    return geometry_settings_for_controller(controller).edge_focus_enabled()


def edge_focus_id(controller, selected_id: str | None) -> str | None:
    if selected_id:
        return selected_id
    if controller.hover_element_id:
        return controller.hover_element_id
    if (
        controller.edge_controller
        and controller.edge_controller.is_dragging_edge
        and controller.edge_controller.drag_edge_start_subject
    ):
        return controller.edge_controller.drag_edge_start_subject.id
    return None


def _build_region_draft_overlay(controller) -> dict[str, object]:
    for child_name in ("element_controller", "feature_controller"):
        child = getattr(controller, child_name, None)
        draft = getattr(child, "region_draft", None)
        if draft is not None:
            return draft.preview_payload()
    return {}


def build_canvas_render_snapshot(
    controller,
    *,
    render_revision: int,
) -> BorrowedCanvasRenderView | None:
    """Build one GUI-thread borrowed render projection for every canvas pane."""
    if not controller.view:
        logger.error("CanvasController.update_view() was called without self.view")
        return

    visible_started_ns = perf_counter_ns()
    frames = controller.visible_frame_maps()
    elements_data_dict = frames.elements
    visible_features = frames.features
    _record_render_stage(
        controller,
        "visible_maps",
        visible_started_ns,
        render_revision=render_revision,
        element_count=len(elements_data_dict),
        feature_count=len(visible_features),
    )

    selected_id = (
        controller.selection_subject.id
        if controller.selection_subject.kind == SelectionSubjectKind.ELEMENT
        else None
    )
    if selected_id and selected_id not in elements_data_dict:
        selected_id = None

    if effective_mode(controller) in {
        InteractionMode.SELECT,
        InteractionMode.RELATION,
        InteractionMode.UNIVERSAL,
    }:
        source_node_id_for_highlight = controller.hover_element_id
    elif (
        controller.edge_controller
        and hasattr(controller.edge_controller, "is_dragging_edge")
        and controller.edge_controller.is_dragging_edge
    ):
        drag_subject = getattr(
            controller.edge_controller,
            "drag_edge_start_subject",
            None,
        )
        source_node_id_for_highlight = (
            drag_subject.id
            if getattr(drag_subject, "kind", None) == SelectionSubjectKind.ELEMENT
            else None
        )
    else:
        source_node_id_for_highlight = (
            _feature_owner_highlight_id(
                controller,
                elements_data_dict,
                visible_features,
            )
            or controller.hover_element_id
        )
    if (
        source_node_id_for_highlight
        and source_node_id_for_highlight not in elements_data_dict
    ):
        source_node_id_for_highlight = None

    from screen_selector.selector.ui.authoring.presentation import (
        proposed_parent,
        annotations_for,
    )

    controller._proposed_parent_id = proposed_parent(controller)
    source_node_id_for_highlight = (
        controller._proposed_parent_id or source_node_id_for_highlight
    )

    edge_collection_started_ns = perf_counter_ns()
    edges_list = visible_edges_for_frames(controller, frames)

    if edges_list and edge_focus_enabled(controller):
        focus_id = edge_focus_id(controller, selected_id)
        if focus_id:
            from screen_selector.selector.domain.dataset_relations import (
                visual_endpoint,
            )

            edges_list = [
                edge
                for edge in edges_list
                if any(
                    endpoint is not None and endpoint.id == focus_id
                    for endpoint in (
                        edge.source,
                        edge.target,
                        visual_endpoint(
                            edge,
                            "source",
                            controller.elements_cache,
                            controller.features_cache,
                        ),
                        visual_endpoint(
                            edge,
                            "target",
                            controller.elements_cache,
                            controller.features_cache,
                        ),
                    )
                )
            ]
    _record_render_stage(
        controller,
        "edge_collection",
        edge_collection_started_ns,
        render_revision=render_revision,
        element_count=len(elements_data_dict),
        feature_count=len(visible_features),
    )

    from screen_selector.selector.ui.canvas.dataset_nodes import project_dataset_nodes

    elements_data_dict = project_dataset_nodes(
        edges_list,
        elements_data_dict,
        visible_features,
        scale=max(0.01, float(getattr(controller.view, "scale_factor", 1.0))),
    )

    temp_edge_payload = None
    if (
        controller.edge_controller
        and controller.edge_controller.is_dragging_edge
        and controller.edge_controller.drag_edge_start_pos
    ):
        temp_edge_payload = (
            controller.edge_controller.drag_edge_start_pos,
            controller.current_mouse_pos,
        )

    resize_handles_payload = None
    resize_handles_layer = "annotations"
    target = None
    if uses_resize_handles(controller) and not controller.edge_controller.is_dragging_edge:
        target = (
            controller._universal_resize_target or controller._universal_resize_hover
        )
    if target is not None:
        # The handles drawn are the ones the pointer would drag right now.
        owner = (
            controller.element_controller
            if target.subject.kind.value == "element"
            else controller.feature_controller
        )
        resize_handles_payload = owner.get_resize_handles_rects(target.subject.id)
        resize_handles_layer = "features" if target.subject.kind.value == "feature" else "annotations"
    show_selected_handles = target is None and (
        effective_mode(controller) == InteractionMode.RESIZE
        or (effective_mode(controller) == InteractionMode.SELECT and uses_resize_handles(controller))
    ) and not controller.edge_controller.relation_pending
    show_selected_handles = show_selected_handles and controller.frame_document.availability(
        (controller.selection_subject,)
    ) is None
    if (
        show_selected_handles
        and getattr(controller, "selected_feature_id", None)
        and controller.feature_controller
        and hasattr(controller.feature_controller, "get_resize_handles_rects")
    ):
        resize_handles_payload = controller.feature_controller.get_resize_handles_rects(
            getattr(controller, "selected_feature_id", None)
        )
        resize_handles_layer = "features"
    elif (
        show_selected_handles
        and selected_id
        and controller.element_controller
        and hasattr(controller.element_controller, "get_resize_handles_rects")
    ):
        resize_handles_payload = controller.element_controller.get_resize_handles_rects(
            selected_id
        )
        resize_handles_layer = "annotations"

    edge_paths_payload = None
    edge_layout_started_ns = perf_counter_ns()
    edge_layout_accepted = True
    edge_layout_cache_hit = False
    try:
        if edges_list and controller.view and hasattr(controller.view, "edge_renderer"):
            layout = _edge_layout(
                controller,
                edges_list,
                elements_data_dict,
                visible_features,
                controller.view.edge_renderer.style,
                getattr(controller.view, "scale_factor", 1.0),
            )
            edge_paths_payload = layout.edge_paths
            edge_layout_cache_hit = bool(
                getattr(
                    controller.edge_layout_engine,
                    "last_compute_cache_hit",
                    False,
                )
            )
    except Exception:
        edge_layout_accepted = False
        edge_paths_payload = None
        logger.exception(
            "Canvas edge layout failed: render_revision=%s edge_count=%s",
            render_revision,
            len(edges_list),
        )
    _record_render_stage(
        controller,
        "edge_layout",
        edge_layout_started_ns,
        render_revision=render_revision,
        element_count=len(elements_data_dict),
        feature_count=len(visible_features),
        accepted=edge_layout_accepted,
        cache_hit=edge_layout_cache_hit,
    )

    feature_derivation_started_ns = perf_counter_ns()
    source_images, current_source_hash = feature_validation_context_from_canvas(
        controller
    )
    all_features = getattr(controller, "features_cache", {})
    all_elements = getattr(controller, "elements_cache", {})
    all_edges = getattr(controller, "edges_map", {})
    active_selector_mode = active_selector_mode_for_canvas(controller)
    feature_status_started_ns = perf_counter_ns()
    feature_relations = feature_relation_index(all_edges) if visible_features else {}
    feature_statuses = feature_statuses_for_features(
        visible_features,
        validation_features_map=all_features,
        elements_map=all_elements,
        edges_map=all_edges,
        source_images=source_images,
        current_source_hash=current_source_hash,
        relation_index=feature_relations,
    )
    visible_feature_statuses = {
        feature_id: status.as_render_payload()
        for feature_id, status in feature_statuses.items()
        if feature_id in visible_features
    }
    feature_status_duration_ns = perf_counter_ns() - feature_status_started_ns
    feature_semantics_started_ns = perf_counter_ns()
    feature_semantics = feature_semantic_overlays_for_features(
        visible_features,
        elements_map=all_elements,
        edges_map=all_edges,
        active_selector_mode=active_selector_mode,
        relation_counts={
            feature_id: len(feature_edges)
            for feature_id, feature_edges in feature_relations.items()
        },
    )
    visible_feature_semantics = {
        feature_id: semantic.as_render_payload()
        for feature_id, semantic in feature_semantics.items()
    }
    feature_semantics_duration_ns = perf_counter_ns() - feature_semantics_started_ns
    feature_derivation_duration_ns = perf_counter_ns() - feature_derivation_started_ns
    _record_render_stage(
        controller,
        "feature_status",
        feature_derivation_started_ns,
        render_revision=render_revision,
        element_count=len(elements_data_dict),
        feature_count=len(visible_features),
        duration_ns=feature_status_duration_ns,
    )
    _record_render_stage(
        controller,
        "feature_semantics",
        feature_derivation_started_ns,
        render_revision=render_revision,
        element_count=len(elements_data_dict),
        feature_count=len(visible_features),
        duration_ns=feature_semantics_duration_ns,
    )
    _record_render_stage(
        controller,
        "feature_derivation",
        feature_derivation_started_ns,
        render_revision=render_revision,
        element_count=len(elements_data_dict),
        feature_count=len(visible_features),
        duration_ns=feature_derivation_duration_ns,
    )

    view = controller.view
    layer_controller = getattr(controller, "canvas_layer_controller", None)
    measurements, selected_measurement_id = view.measurement_state()
    return BorrowedCanvasRenderView(
        source_revision=int(getattr(controller, "source_revision", 0)),
        context_revision=int(getattr(controller, "context_revision", 0)),
        render_revision=int(render_revision),
        elements=elements_data_dict,
        selected_id=selected_id,
        multi_selected_element_ids=controller._selection_state.ids(
            SelectionSubjectKind.ELEMENT
        ),
        cv_context_annotations=_cv_context_annotations(
            controller,
            elements_data_dict,
        ),
        authoring_annotations=annotations_for(controller, elements_data_dict),
        source_node_id=source_node_id_for_highlight,
        edges=edges_list,
        edge_paths=edge_paths_payload,
        temp_edge=temp_edge_payload,
        control_points=None,
        features=visible_features,
        feature_statuses=visible_feature_statuses,
        feature_semantics=visible_feature_semantics,
        selected_feature_id=getattr(controller, "selected_feature_id", None),
        multi_selected_feature_ids=controller._selection_state.ids(
            SelectionSubjectKind.FEATURE
        ),
        hover_feature_id=getattr(controller, "hover_feature_id", None),
        feature_matches=feature_matches_for_frames(
            controller.feature_matches_cache, frames
        ),
        selected_feature_match_id=getattr(
            controller,
            "selected_feature_match_id",
            None,
        ),
        resize_handles_data=resize_handles_payload,
        resize_handles_layer=resize_handles_layer,
        resize_handles_scale=controller.view.scale_factor,
        measurements=tuple(measurements),
        selected_measurement_id=str(selected_measurement_id or ""),
        profile_line=(
            view.profile_line()
            if callable(getattr(view, "profile_line", None))
            else None
        ),
        layer_stack=getattr(layer_controller, "stack", None),
        view_options={
            "interpolation_policy": str(getattr(view, "interpolation_policy", "auto")),
            "pixel_grid_enabled": bool(getattr(view, "pixel_grid_enabled", True)),
            "pixel_grid_values_enabled": bool(
                getattr(view, "pixel_grid_values_enabled", True)
            ),
            "cursor_guides": _cursor_guides_payload(controller),
        },
    )


def update_view(controller) -> None:
    """Build the render snapshot once and publish it through the projection hub."""
    revision = int(getattr(controller, "_render_revision", 0)) + 1
    controller._render_revision = revision
    frame_started_ns = perf_counter_ns()
    started_ns = perf_counter_ns()
    region_draft_overlay = _build_region_draft_overlay(controller)
    overlay_setter = getattr(controller.view, "set_region_draft_overlay", None)
    if callable(overlay_setter):
        overlay_setter(region_draft_overlay)
    snapshot = build_canvas_render_snapshot(
        controller,
        render_revision=revision,
    )
    element_count = len(snapshot.elements) if snapshot is not None else 0
    feature_count = len(snapshot.features) if snapshot is not None else 0
    _record_render_stage(
        controller,
        "snapshot_build",
        started_ns,
        render_revision=revision,
        element_count=element_count,
        feature_count=feature_count,
        accepted=snapshot is not None,
    )
    if snapshot is None:
        _record_render_stage(
            controller,
            "frame_total",
            frame_started_ns,
            render_revision=revision,
            accepted=False,
        )
        return
    hub = getattr(controller, "projection_hub", None)
    publisher = getattr(hub, "publish", None)
    publish_started_ns = perf_counter_ns()
    if callable(publisher):
        accepted = publisher(snapshot) is not False
        _record_render_stage(
            controller,
            "snapshot_publish",
            publish_started_ns,
            render_revision=revision,
            element_count=element_count,
            feature_count=feature_count,
            accepted=accepted,
        )
        _record_render_stage(
            controller,
            "frame_total",
            frame_started_ns,
            render_revision=revision,
            element_count=element_count,
            feature_count=feature_count,
            accepted=accepted,
        )
        return
    apply_snapshot = getattr(controller.view, "apply_render_snapshot", None)
    if callable(apply_snapshot):
        accepted = apply_snapshot(snapshot) is not False
        _record_render_stage(
            controller,
            "snapshot_publish",
            publish_started_ns,
            render_revision=revision,
            element_count=element_count,
            feature_count=feature_count,
            accepted=accepted,
        )
        _record_render_stage(
            controller,
            "frame_total",
            frame_started_ns,
            render_revision=revision,
            element_count=element_count,
            feature_count=feature_count,
            accepted=accepted,
        )
        return
    controller.view.update_render_data(**snapshot.render_kwargs())
    controller.view.update()
    _record_render_stage(
        controller,
        "snapshot_publish",
        publish_started_ns,
        render_revision=revision,
        element_count=element_count,
        feature_count=feature_count,
    )
    _record_render_stage(
        controller,
        "frame_total",
        frame_started_ns,
        render_revision=revision,
        element_count=element_count,
        feature_count=feature_count,
    )


def _edge_layout(controller, edges, elements, features, style, scale):
    """Relation layout; a drag or resize re-routes only the relations it moves.

    The full layout spreads every relation away from its neighbours, so one
    moved frame made each pointer move recompute all relations of the frame
    (16-37 ms for about a hundred). During the gesture the other relations
    keep the layout from its first move and only the relations of the moved
    objects are routed again, among themselves. The commit rebuilds the full
    layout because the gesture has ended.
    """
    from screen_selector.selector.ui.authoring.presentation import (
        active_geometry_gesture,
    )
    from screen_selector.selector.ui.canvas.rendering.edge_layout import (
        EdgeLayoutEngine,
        EdgeLayoutResult,
    )

    engine = controller.edge_layout_engine
    gesture = active_geometry_gesture(controller)
    if gesture is None:
        controller._gesture_edge_layout = None
        return engine.compute(edges, elements, features, style, scale)
    moving = set(getattr(gesture, "elements", ())) | set(getattr(gesture, "features", ()))
    signature = (
        tuple(getattr(edge, "id", None) for edge in edges),
        float(scale),
        tuple(vars(style).items()),
    )
    frozen = getattr(controller, "_gesture_edge_layout", None)
    if frozen is None or frozen[0] is not gesture or frozen[1] != signature:
        result = engine.compute(edges, elements, features, style, scale)
        controller._gesture_edge_layout = (gesture, signature, dict(result.edge_paths))
        return result
    moved = [
        edge for edge in edges
        if getattr(edge.source, "id", None) in moving or getattr(edge.target, "id", None) in moving
    ]
    if not moved:
        return EdgeLayoutResult(edge_paths=frozen[2])
    local = getattr(controller, "_gesture_edge_layout_engine", None)
    if local is None:
        # Its own engine: the main one keeps its cache and bend smoothing.
        local = controller._gesture_edge_layout_engine = EdgeLayoutEngine()
    paths = dict(frozen[2])
    paths.update(local.compute(moved, elements, features, style, scale).edge_paths)
    return EdgeLayoutResult(edge_paths=paths)


def _feature_owner_highlight_id(
    controller,
    visible_elements: dict,
    visible_features: dict,
) -> str | None:
    candidate_ids = (
        getattr(controller, "selected_feature_id", None),
        getattr(controller, "hover_feature_id", None),
    )
    for feature_id in candidate_ids:
        feature = visible_features.get(str(feature_id or ""))
        owner_id = str(getattr(feature, "owner_element_id", "") or "")
        if owner_id and owner_id in visible_elements:
            return owner_id
    return None


def _cv_context_annotations(
    controller,
    visible_elements: dict,
) -> dict[str, str]:
    panel = getattr(
        getattr(controller, "main_window_logic", None),
        "cv_panel_widget",
        None,
    )
    builder = getattr(panel, "canvas_cv_context_annotations", None)
    if not callable(builder):
        return {}
    try:
        annotations = dict(builder() or {})
    except Exception:
        logger.exception("Failed to build canvas CV-context annotations")
        return {}
    return {
        str(element_id): str(tooltip)
        for element_id, tooltip in annotations.items()
        if str(element_id) in visible_elements
        and not is_geometry_only_selection_area(visible_elements.get(str(element_id)))
        and str(tooltip or "").strip()
    }


def _cursor_guides_payload(controller) -> dict[str, object]:
    settings = geometry_settings_for_controller(controller)
    return {
        "enabled": bool(
            settings.cursor_guides_enabled()
            and is_creation_interaction_mode(getattr(controller, "mode", None))
        ),
        "cursor_mode": settings.cursor_guides_cursor_mode(),
        "horizontal": settings.cursor_guides_horizontal_enabled(),
        "vertical": settings.cursor_guides_vertical_enabled(),
        "color": settings.cursor_guides_color(),
        "width": settings.cursor_guides_width(),
        "opacity_percent": settings.cursor_guides_opacity_percent(),
        "dashed": settings.cursor_guides_dashed(),
    }
