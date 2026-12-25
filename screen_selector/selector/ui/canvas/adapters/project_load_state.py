"""Silent Canvas half of the DataManager document replacement transaction.

Preparation and rollback retain the objects already shared by subcontrollers.
Only publication reaches Qt projections, after DataManager has its receipt.
"""
from __future__ import annotations

from dataclasses import dataclass
from copy import deepcopy
from pathlib import Path
from typing import Any

from camera_calibration.application.library import CalibrationLibrary
from screen_selector.selector.application.geometry_edit_session import GeometryEditSessionManager
from screen_selector.selector.application.selection_state import SelectorSelectionState
from screen_selector.selector.application.undo.snapshot_values import snapshot_values_equal
from screen_selector.selector.domain.selection_subject import SelectionSubjectKind
from screen_selector.selector.persistence.project_load_contracts import PreparedProjectLoad


_MAPS = ("elements_cache", "features_cache", "feature_matches_cache", "markup_groups_cache")
_GRAPH_MAPS = ("elements", "edge_objects", "uuid_to_numeric_id_map")
_GRAPH_FIELDS = ("_next_numeric_id", "_reserved_subject_numeric_ids", "_next_created_sequence")
_FIELDS = (
    "base_pixmap", "image_source", "image_context", "_source_revision",
    "_context_revision", "_project_generation", "current_project_file_path",
    "current_project_name", "tree_modules_registry", "feature_operation_history",
    "hidden_element_ids", "hidden_feature_ids", "hidden_edge_ids",
    "locked_canvas_objects", "last_roi_element_id", "_selection_state",
    "selected_feature_id", "selected_feature_match_id", "selected_edge_id",
    "hover_element_id", "hover_feature_id", "_subject_pick_cycle",
    "_geometry_edit_manager", "_geometry_project_history_before",
)


@dataclass
class CanvasProjectLoadCheckpoint:
    controller: Any
    fields: dict[str, Any]
    mappings: dict[str, dict]
    graph_mappings: dict[str, dict]
    graph_fields: dict[str, Any]
    graph: Any
    layer_stack: Any
    calibration_library: CalibrationLibrary | None
    history_reset: Any = None
    registry_reset: Any = None
    value_baseline: Any = None
    handler: Any = None
    prepared_pixmap: Any = None
    prepared_calibration: CalibrationLibrary | None = None
    prepared_selection: SelectorSelectionState | None = None
    prepared_geometry: GeometryEditSessionManager | None = None
    prepared_path: str = ""
    prepared_name: str = ""

    def check_current(self) -> None:
        controller = self.controller
        for name in ("base_pixmap", "image_source", "image_context", "_selection_state"):
            if getattr(controller, name) is not self.fields[name]:
                raise RuntimeError("project_load_origin_changed")
        for name in ("_source_revision", "_context_revision", "_project_generation",
                     "current_project_file_path", "current_project_name"):
            if getattr(controller, name) != self.fields[name]:
                raise RuntimeError("project_load_origin_changed")
        if not snapshot_values_equal(_canonical_values(controller), self.value_baseline):
            raise RuntimeError("project_load_origin_changed")
        if controller.canvas_layer_controller.stack != self.layer_stack:
            raise RuntimeError("project_load_origin_changed")
        calibration = getattr(controller, "camera_calibration_project_service", None)
        if calibration is not None and calibration.library is not self.calibration_library:
            raise RuntimeError("project_load_origin_changed")
        if self.history_reset is not None:
            self.history_reset.check_current()
        if self.registry_reset is not None:
            self.registry_reset.check_current()

    def discard(self) -> None:
        errors = []
        for plan in (self.registry_reset, self.history_reset):
            if plan is not None:
                try:
                    plan.rollback()
                except Exception as exc:
                    errors.append(exc)
        if errors:
            raise ExceptionGroup("project_load_checkpoint_discard_failed", errors)
        if getattr(self.controller, "_project_load_checkpoint", None) is self:
            self.controller._project_load_checkpoint = None


def _canonical_values(controller):
    graph = controller.graph_manager
    calibration = getattr(controller, "camera_calibration_project_service", None)
    return deepcopy((
        {name: getattr(controller, name) for name in _MAPS},
        {name: getattr(graph, name) for name in (*_GRAPH_MAPS, *_GRAPH_FIELDS)},
        list(graph.graph.nodes(data=True)), list(graph.graph.edges(data=True)),
        {name: getattr(controller, name) for name in (
            "tree_modules_registry", "feature_operation_history", "hidden_element_ids",
            "hidden_feature_ids", "hidden_edge_ids", "locked_canvas_objects", "last_roi_element_id")},
        calibration.snapshot() if calibration is not None else None,
        controller._selection_state.active, controller._selection_state.selection_set,
        controller._selection_state.anchor,
        controller.image_context,
        controller.base_pixmap.cacheKey() if controller.base_pixmap is not None else None,
        controller.image_source.image.cacheKey() if controller.image_source is not None else None,
    ))


def require_project_load_admission(controller, filepath: str) -> None:
    """Reject live owners/drafts instead of cancelling A while preparing B."""
    window = controller.main_window_logic
    if getattr(controller, "_project_load_quarantined", False):
        raise RuntimeError("project_load_quarantined")
    if getattr(window, "_selector_close_accepted", False):
        raise RuntimeError("project_load_window_closing")
    recording_state = getattr(window, "recording_state", None)
    if callable(recording_state):
        state = recording_state()
        if getattr(state, "value", state) in {"starting", "recording", "paused", "stopping"}:
            raise RuntimeError("project_load_recording_busy")
    capture = getattr(window, "screen_capture_widget", None)
    pending = getattr(capture, "is_media_import_pending", None)
    if callable(pending) and pending():
        raise RuntimeError("project_load_import_busy")
    learning = getattr(window, "learning_workspace", None)
    blocker = getattr(learning, "project_operation_blocker", None)
    if callable(blocker) and blocker("open", filepath):
        raise RuntimeError("project_load_learning_busy")
    element = controller.element_controller
    feature = controller.feature_controller.creation
    edge = controller.edge_controller
    session = controller.interaction_session
    if (
        controller._geometry_edit_manager.session is not None
        or controller._selection_translation is not None
        or controller._selection_drag is not None
        or controller.object_marquee_active
        or controller.input_binding.gesture_active
        or (session is not None and session.gesture_pending())
        or controller.interaction_policy.pending is not None
        or controller.interaction_policy.gesture_mode is not None
        or any(getattr(element, name, False) for name in
               ("is_creating_element", "is_creating_polygon", "is_creating_lasso"))
        or any(getattr(feature, name, False) for name in
               ("is_creating_feature", "is_creating_polygon", "is_creating_lasso"))
        or edge.is_dragging_edge or edge.relation_pending
    ):
        raise RuntimeError("project_load_authoring_busy")


def capture_project_load_checkpoint(controller) -> CanvasProjectLoadCheckpoint:
    graph = controller.graph_manager
    calibration = getattr(controller, "camera_calibration_project_service", None)
    layer = controller.canvas_layer_controller
    checkpoint = CanvasProjectLoadCheckpoint(
        controller=controller,
        fields={name: getattr(controller, name) for name in _FIELDS},
        mappings={name: dict(getattr(controller, name)) for name in _MAPS},
        graph_mappings={name: dict(getattr(graph, name)) for name in _GRAPH_MAPS},
        graph_fields={name: getattr(graph, name) for name in _GRAPH_FIELDS},
        graph=graph.graph.copy(),
        layer_stack=layer.stack,
        calibration_library=calibration.library if calibration is not None else None,
        value_baseline=_canonical_values(controller),
    )
    window = controller.main_window_logic
    try:
        history = getattr(window, "project_undo_service", None)
        if history is not None:
            checkpoint.history_reset = history.prepare_document_reset(
                controller._project_generation + 1, initially_clean=True
            )
        registry = getattr(window, "undo_context_registry", None)
        if registry is not None:
            checkpoint.registry_reset = registry.prepare_project_generation_reset(
                controller._project_generation + 1
            )
    except Exception:
        checkpoint.discard()
        raise
    controller._project_load_checkpoint = checkpoint
    return checkpoint


def _replace_mapping(target, values) -> None:
    target.clear()
    target.update(values)


def _replace_graph(target, source) -> None:
    target.clear()
    target.graph.update(source.graph)
    target.add_nodes_from(source.nodes(data=True))
    target.add_edges_from(source.edges(data=True))


def apply_prepared_project_load(controller, prepared: PreparedProjectLoad) -> None:
    checkpoint = controller._project_load_checkpoint
    require_project_load_admission(controller, prepared.read_result.entry_project_path)
    # Allocate/validate everything that can fail before changing live state.
    checkpoint.prepared_pixmap = prepared.source.to_pixmap() if prepared.source is not None else None
    checkpoint.prepared_calibration = (
        CalibrationLibrary.from_dict(prepared.domain.calibration_library)
        if prepared.domain.calibration_library is not None else CalibrationLibrary()
    )
    checkpoint.prepared_selection = SelectorSelectionState()
    checkpoint.prepared_geometry = GeometryEditSessionManager()
    checkpoint.prepared_path = prepared.read_result.entry_project_path
    checkpoint.prepared_name = Path(checkpoint.prepared_path).stem
    window = controller.main_window_logic
    handler = getattr(window, "action_handler", None)
    checkpoint.handler = handler
    checkpoint.check_current()
    domain = prepared.domain
    staged_graph = domain.graph_manager
    graph = controller.graph_manager
    for name in _GRAPH_MAPS:
        _replace_mapping(getattr(graph, name), getattr(staged_graph, name))
    _replace_graph(graph.graph, staged_graph.graph)
    for name in _GRAPH_FIELDS:
        value = getattr(staged_graph, name)
        setattr(graph, name, set(value) if isinstance(value, set) else value)
    for name, values in zip(_MAPS, (
        staged_graph.elements, domain.features, domain.feature_matches, domain.markup_groups
    )):
        _replace_mapping(getattr(controller, name), values)
    controller.tree_modules_registry = domain.tree_modules
    controller.feature_operation_history = domain.feature_operation_history
    hidden = dict(domain.object_state.hidden_ids)
    controller.hidden_element_ids = set(hidden[SelectionSubjectKind.ELEMENT])
    controller.hidden_feature_ids = set(hidden[SelectionSubjectKind.FEATURE])
    controller.hidden_edge_ids = set(hidden[SelectionSubjectKind.EDGE])
    controller.locked_canvas_objects = set(domain.object_state.locked_objects)
    controller.last_roi_element_id = domain.object_state.last_roi_element_id
    controller.canvas_layer_controller.replace_stack_silently(domain.layer_stack)
    calibration = getattr(controller, "camera_calibration_project_service", None)
    if calibration is not None:
        calibration.replace_library_silently(checkpoint.prepared_calibration)
    _check_applied_project(controller, prepared, checkpoint)


def _check_applied_project(controller, prepared, checkpoint) -> None:
    domain = prepared.domain
    graph = controller.graph_manager
    staged = domain.graph_manager
    for actual, expected in (
        (controller.elements_cache, staged.elements),
        (controller.features_cache, domain.features),
        (controller.feature_matches_cache, domain.feature_matches),
        (controller.markup_groups_cache, domain.markup_groups),
        (graph.elements, staged.elements),
        (graph.edge_objects, staged.edge_objects),
    ):
        if actual.keys() != expected.keys() or any(actual[key] is not value for key, value in expected.items()):
            raise RuntimeError("project_load_apply_postcondition_failed")
    graph_state = lambda owner: (
        owner.uuid_to_numeric_id_map,
        tuple(getattr(owner, name) for name in _GRAPH_FIELDS),
        list(owner.graph.nodes(data=True)), list(owner.graph.edges(data=True)), owner.graph.graph,
    )
    hidden = dict(domain.object_state.hidden_ids)
    if (
        not snapshot_values_equal(graph_state(graph), graph_state(staged))
        or not snapshot_values_equal(controller.tree_modules_registry, domain.tree_modules)
        or not snapshot_values_equal(controller.feature_operation_history, domain.feature_operation_history)
        or controller.hidden_element_ids != set(hidden[SelectionSubjectKind.ELEMENT])
        or controller.hidden_feature_ids != set(hidden[SelectionSubjectKind.FEATURE])
        or controller.hidden_edge_ids != set(hidden[SelectionSubjectKind.EDGE])
        or controller.locked_canvas_objects != set(domain.object_state.locked_objects)
        or controller.last_roi_element_id != domain.object_state.last_roi_element_id
        or controller.canvas_layer_controller.stack is not domain.layer_stack
    ):
        raise RuntimeError("project_load_apply_postcondition_failed")
    calibration = getattr(controller, "camera_calibration_project_service", None)
    if calibration is not None and calibration.library is not checkpoint.prepared_calibration:
        raise RuntimeError("project_load_apply_postcondition_failed")
    for name in ("base_pixmap", "image_source", "image_context", "_selection_state"):
        if getattr(controller, name) is not checkpoint.fields[name]:
            raise RuntimeError("project_load_apply_postcondition_failed")
    for name in ("_source_revision", "_context_revision", "_project_generation",
                 "current_project_file_path", "current_project_name"):
        if getattr(controller, name) != checkpoint.fields[name]:
            raise RuntimeError("project_load_apply_postcondition_failed")


def verify_prepared_project_load(controller, prepared: PreparedProjectLoad) -> None:
    _check_applied_project(controller, prepared, controller._project_load_checkpoint)


def restore_project_load_checkpoint(controller, checkpoint: CanvasProjectLoadCheckpoint) -> None:
    errors = []
    for plan in (checkpoint.registry_reset, checkpoint.history_reset):
        if plan is not None:
            try:
                plan.rollback()
            except Exception as exc:
                errors.append(exc)
    graph = controller.graph_manager
    for name, values in checkpoint.graph_mappings.items():
        _replace_mapping(getattr(graph, name), values)
    _replace_graph(graph.graph, checkpoint.graph)
    for name, value in checkpoint.graph_fields.items():
        setattr(graph, name, value)
    for name, values in checkpoint.mappings.items():
        _replace_mapping(getattr(controller, name), values)
    for name, value in checkpoint.fields.items():
        setattr(controller, name, value)
    controller.canvas_layer_controller.replace_stack_silently(checkpoint.layer_stack)
    calibration = getattr(controller, "camera_calibration_project_service", None)
    if calibration is not None and checkpoint.calibration_library is not None:
        calibration.replace_library_silently(checkpoint.calibration_library)
    # No projection has seen B. Check exact shared contents before returning A.
    for name, values in checkpoint.mappings.items():
        actual = getattr(controller, name)
        if actual.keys() != values.keys() or any(actual[key] is not value for key, value in values.items()):
            raise RuntimeError("project_load_rollback_postcondition_failed")
    if (
        not snapshot_values_equal(_canonical_values(controller), checkpoint.value_baseline)
        or controller.canvas_layer_controller.stack is not checkpoint.layer_stack
        or (calibration is not None and calibration.library is not checkpoint.calibration_library)
    ):
        raise RuntimeError("project_load_rollback_postcondition_failed")
    if errors:
        raise ExceptionGroup("project_load_history_rollback_failed", errors)
    controller._project_load_checkpoint = None


def accept_project_load(controller, prepared: PreparedProjectLoad) -> None:
    checkpoint = controller._project_load_checkpoint
    _check_applied_project(controller, prepared, checkpoint)
    if checkpoint.registry_reset is not None:
        checkpoint.registry_reset.check_current()
    if checkpoint.history_reset is not None:
        checkpoint.history_reset.check_current()
    if checkpoint.registry_reset is not None:
        checkpoint.registry_reset.commit()
    if checkpoint.history_reset is not None:
        checkpoint.history_reset.commit()
    # No calls or signal emission after this acceptance swap.
    controller.base_pixmap = checkpoint.prepared_pixmap
    controller.image_source = prepared.source
    controller.image_context = prepared.image_context
    controller._selection_state = checkpoint.prepared_selection
    for name in ("selected_feature_id", "selected_feature_match_id", "selected_edge_id",
                 "hover_element_id", "hover_feature_id", "_subject_pick_cycle"):
        setattr(controller, name, None)
    controller._geometry_edit_manager = checkpoint.prepared_geometry
    controller._geometry_project_history_before = None
    controller.current_project_file_path = checkpoint.prepared_path
    controller.current_project_name = checkpoint.prepared_name
    controller._source_revision += 1
    controller._context_revision += 1
    controller._project_generation += 1


def publish_project_load(controller, prepared: PreparedProjectLoad) -> tuple[dict, ...]:
    checkpoint = controller._project_load_checkpoint
    controller._project_load_checkpoint = None
    warnings = []

    def publish(kind, callback):
        try:
            errors = callback()
            if isinstance(errors, tuple):
                for error in errors:
                    if isinstance(error, Exception):
                        warnings.append({"message": "project_load_projection_failed", "projection": kind,
                                         "error_type": type(error).__name__})
        except Exception as exc:
            warnings.append({"message": "project_load_projection_failed", "projection": kind,
                             "error_type": type(exc).__name__})

    ui_manager = getattr(controller.main_window_logic, "ui_manager", None)
    revoke_voice = getattr(ui_manager, "revoke_stale_voice_requests", None)
    if callable(revoke_voice):
        publish("voice_target", revoke_voice)
    # Admission excluded active drafts. Reset only their transient idle state;
    # never finalize an old gesture against the accepted document.
    controller._universal_resize_hover = None
    controller._universal_resize_target = None
    controller._universal_create_over = False
    publish("interaction", controller.interaction_policy.reset)
    publish("element_interaction", controller.element_controller.reset_state)
    publish("feature_interaction", controller.feature_controller.reset_state)
    publish("edge_interaction", controller.edge_controller.reset_state)
    if checkpoint.registry_reset is not None:
        publish("history_registry", checkpoint.registry_reset.publish)
    if checkpoint.history_reset is not None:
        publish("history", checkpoint.history_reset.publish)
    if checkpoint.handler is not None:
        from screen_selector.selector.application import code_tool_service
        publish("code_handoff", lambda: code_tool_service.reset_code_tool_handoff_for_project_transition(checkpoint.handler))
    controller.frame_action_state.isolated = frozenset()
    controller.frame_action_state.clipboard = None
    publish("layers", controller.canvas_layer_controller.publish_stack)
    calibration = getattr(controller, "camera_calibration_project_service", None)
    if calibration is not None:
        publish("calibration", calibration.publish_library)
    publish("source", controller._publish_current_image_source)
    for name in ("elements_changed_signal", "features_changed_signal", "edges_changed_signal",
                 "markup_groups_changed_signal", "selection_subject_changed", "selection_set_changed"):
        signal = getattr(controller, name)
        if name == "selection_subject_changed":
            publish(name, lambda: signal.emit(controller._selection_state.active))
        elif name == "selection_set_changed":
            publish(name, lambda: signal.emit(controller.selection_set_payload()))
        else:
            publish(name, signal.emit)
    publish("project_loaded", controller.project_data_loaded.emit)
    return tuple(warnings)


def quarantine_project_load(controller, reason: str) -> None:
    controller._project_load_quarantined = True
    controller._project_generation += 1
    controller._source_revision += 1
    controller._context_revision += 1
    history = getattr(controller.main_window_logic, "project_undo_service", None)
    if history is not None:
        history.quarantine_document(reason)
