"""Canonical in-memory snapshot for the first project Undo/Redo slice."""

from __future__ import annotations

from copy import deepcopy
import logging

from .canvas_project_participants import (
    CanvasProjectParticipantError,
    canvas_project_participant_registry,
)


logger = logging.getLogger(__name__)


CANVAS_LAYER_PARTICIPANT_ID = "canvas_layers"
FRAME_BOUND_INDEX_PARTICIPANT_ID = "frame_bound_index"
PARTICIPANT_MANIFEST_KEY = "project_state_participant_manifest"
PARTICIPANT_STATES_KEY = "project_state_participants"


def capture_canvas_project_state(controller) -> dict[str, object]:
    """Capture all mutable selector containers that participate in canvas edits."""

    graph_manager = controller.graph_manager
    registry = canvas_project_participant_registry(controller)
    participant_states: dict[str, object] | None = None
    participant_manifest: tuple[str, ...] | None = None
    if registry is not None:
        participant_states = registry.capture_all()
        participant_manifest = registry.participant_ids
        # Keep compatibility aliases pointing at the manifest-owned payload;
        # the final deepcopy preserves aliasing and avoids duplicating large
        # secondary states inside one checkpoint.
        layer_state = participant_states.get(CANVAS_LAYER_PARTICIPANT_ID)
        frame_bound_index = participant_states.get(
            FRAME_BOUND_INDEX_PARTICIPANT_ID
        )
    else:
        # Compatibility for isolated legacy embeddings. Production composition
        # installs a registry and never discovers participants through getattr.
        layer_state = None
        layer_getter = getattr(controller, "project_canvas_layer_state", None)
        if callable(layer_getter):
            layer_state = deepcopy(layer_getter())
        frame_bound_index = None
        main_window = getattr(controller, "main_window_logic", None)
        frame_capture = getattr(
            main_window,
            "frame_bound_series_capture_controller",
            None,
        )
        index_service = getattr(frame_capture, "index_service", None)
        index_snapshot = getattr(index_service, "snapshot", None)
        if callable(index_snapshot):
            frame_bound_index = deepcopy(index_snapshot())
    graph = getattr(graph_manager, "graph", None)
    graph_edges = []
    graph_nodes = {}
    if graph is not None:
        graph_nodes = {
            str(node_id): {
                str(key): deepcopy(value)
                for key, value in dict(attrs or {}).items()
                if key != "data"
            }
            for node_id, attrs in graph.nodes(data=True)
        }
        graph_edges = [
            (str(source), str(target), deepcopy(dict(attrs or {})))
            for source, target, attrs in graph.edges(data=True)
        ]
    return deepcopy(
        {
            "elements": dict(getattr(controller, "elements_cache", {}) or {}),
            "features": dict(getattr(controller, "features_cache", {}) or {}),
            "feature_matches": dict(
                getattr(controller, "feature_matches_cache", {}) or {}
            ),
            "markup_groups": dict(
                getattr(controller, "markup_groups_cache", {}) or {}
            ),
            "edges": dict(getattr(controller, "edges_map", {}) or {}),
            "graph_nodes": graph_nodes,
            "graph_edges": graph_edges,
            "graph_next_numeric_id": int(
                getattr(graph_manager, "_next_numeric_id", 1)
            ),
            "graph_reserved_ids": set(
                getattr(graph_manager, "_reserved_subject_numeric_ids", set())
            ),
            "graph_uuid_map": dict(
                getattr(graph_manager, "uuid_to_numeric_id_map", {}) or {}
            ),
            "graph_next_created_sequence": int(
                getattr(graph_manager, "_next_created_sequence", 1)
            ),
            "hidden_element_ids": set(
                getattr(controller, "hidden_element_ids", set())
            ),
            "hidden_feature_ids": set(
                getattr(controller, "hidden_feature_ids", set())
            ),
            "hidden_edge_ids": set(getattr(controller, "hidden_edge_ids", set())),
            "locked_canvas_objects": set(
                getattr(controller, "locked_canvas_objects", set())
            ),
            "tree_modules_registry": list(
                getattr(controller, "tree_modules_registry", []) or []
            ),
            "canvas_layer_state": layer_state,
            "frame_bound_index": frame_bound_index,
            PARTICIPANT_MANIFEST_KEY: participant_manifest,
            PARTICIPANT_STATES_KEY: participant_states,
            "feature_operation_history": list(
                getattr(controller, "feature_operation_history", []) or []
            ),
        }
    )


def restore_canvas_project_state(controller, payload: object) -> None:
    """Restore one snapshot as a single replaying state transition.

    The replay marker covers secondary state (layers and frame-bound indexes)
    as well as the final view publication.  Those collaborators can emit
    signals while restoring; exposing them as a normal user mutation could
    recursively create commands or reopen dirty bridges midway through Undo.
    """

    previous_replaying = bool(getattr(controller, "_history_replaying", False))
    controller._history_replaying = True
    rollback_snapshot = capture_canvas_project_state(controller)
    try:
        try:
            _restore_canvas_project_state(controller, payload)
        except Exception as exc:
            try:
                _restore_canvas_project_state(controller, rollback_snapshot)
            except Exception as rollback_exc:
                raise CanvasProjectParticipantError(
                    "Canvas project state restore failed and aggregate rollback "
                    "was incomplete.",
                    phase="rollback",
                    rollback_errors=(type(rollback_exc).__name__,),
                ) from exc
            raise
    finally:
        controller._history_replaying = previous_replaying


def _restore_canvas_project_state(controller, payload: object) -> None:
    """Restore the snapshot while preserving externally shared dict identities."""

    # History snapshots are shared between commands and never mutated. Every
    # value below is copied when it is installed; only the states handed to
    # external restorers are detached here, not the whole document twice.
    state = dict(payload or {})
    for key in (PARTICIPANT_STATES_KEY, "canvas_layer_state", "frame_bound_index"):
        if state.get(key) is not None:
            state[key] = deepcopy(state[key])
    graph_manager = controller.graph_manager

    def replace_mapping(target, values) -> None:
        if isinstance(target, dict):
            target.clear()
            target.update(deepcopy(dict(values or {})))

    replace_mapping(controller.elements_cache, state.get("elements"))
    graph_elements = getattr(graph_manager, "elements", None)
    if isinstance(graph_elements, dict) and graph_elements is not controller.elements_cache:
        graph_elements.clear()
        graph_elements.update(controller.elements_cache)
    replace_mapping(controller.features_cache, state.get("features"))
    replace_mapping(
        getattr(controller, "feature_matches_cache", None),
        state.get("feature_matches"),
    )
    replace_mapping(
        getattr(controller, "markup_groups_cache", None),
        state.get("markup_groups"),
    )
    edge_map = getattr(graph_manager, "edge_objects", None)
    if isinstance(edge_map, dict):
        replace_mapping(edge_map, state.get("edges"))
    controller_edge_map = getattr(controller, "edges_map", None)
    if isinstance(controller_edge_map, dict) and controller_edge_map is not edge_map:
        controller_edge_map.clear()
        if isinstance(edge_map, dict):
            controller_edge_map.update(edge_map)
        else:
            controller_edge_map.update(deepcopy(dict(state.get("edges") or {})))

    graph = getattr(graph_manager, "graph", None)
    if graph is not None:
        graph.clear()
        for node_id, attrs in dict(state.get("graph_nodes") or {}).items():
            node_attrs = deepcopy(dict(attrs or {}))
            element = controller.elements_cache.get(str(node_id))
            if element is not None:
                node_attrs["data"] = element
                node_attrs.setdefault("label", getattr(element, "name", ""))
                node_attrs.setdefault("uuid_val", getattr(element, "uuid_val", ""))
            graph.add_node(str(node_id), **node_attrs)
        for source, target, attrs in list(state.get("graph_edges") or []):
            graph.add_edge(str(source), str(target), **deepcopy(dict(attrs or {})))

    graph_manager._next_numeric_id = int(state.get("graph_next_numeric_id", 1))
    graph_manager._reserved_subject_numeric_ids = set(
        state.get("graph_reserved_ids") or set()
    )
    graph_manager.uuid_to_numeric_id_map = dict(state.get("graph_uuid_map") or {})
    graph_manager._next_created_sequence = int(
        state.get("graph_next_created_sequence", 1)
    )

    controller.hidden_element_ids = set(state.get("hidden_element_ids") or set())
    controller.hidden_feature_ids = set(state.get("hidden_feature_ids") or set())
    controller.hidden_edge_ids = set(state.get("hidden_edge_ids") or set())
    controller.locked_canvas_objects = set(
        state.get("locked_canvas_objects") or set()
    )
    controller.tree_modules_registry = deepcopy(
        list(state.get("tree_modules_registry") or [])
    )
    participant_manifest = state.get(PARTICIPANT_MANIFEST_KEY)
    participant_states = state.get(PARTICIPANT_STATES_KEY)
    if participant_manifest is not None:
        registry = canvas_project_participant_registry(controller)
        if registry is None:
            raise CanvasProjectParticipantError(
                "Canvas project state requires a participant registry.",
                phase="validate",
            )
        if not isinstance(participant_states, dict):
            raise CanvasProjectParticipantError(
                "Canvas project participant payload is invalid.",
                phase="validate",
            )
        registry.restore_all(
            participant_states,
            participant_ids=participant_manifest,
        )
    else:
        _restore_legacy_secondary_state(controller, state)
    controller.feature_operation_history = deepcopy(
        list(state.get("feature_operation_history") or [])
    )
    # Selection, hover and in-progress multi-selection are local UI state, not
    # part of a project command.  Reconcile only references that became
    # invalid after a deletion/restore, without replaying the user's focus.
    active = getattr(controller, "selection_subject", None)
    if getattr(active, "kind", None) is not None and getattr(active, "id", None):
        if active.id not in controller.elements_cache and active.id not in controller.features_cache:
            controller._restore_selection_subject_state(None)
    if getattr(controller, "selected_feature_id", None) not in controller.features_cache:
        controller.selected_feature_id = None
    if getattr(controller, "selected_feature_match_id", None) not in getattr(
        controller, "feature_matches_cache", {}
    ):
        controller.selected_feature_match_id = None
    if getattr(controller, "selected_edge_id", None) not in getattr(
        controller, "edges_map", {}
    ):
        controller.selected_edge_id = None

    controller.update_view()
    for signal_name in (
        "elements_changed_signal",
        "features_changed_signal",
        "edges_changed_signal",
        "markup_groups_changed_signal",
    ):
        signal = getattr(controller, signal_name, None)
        emit = getattr(signal, "emit", None)
        if callable(emit):
            emit()


def _restore_legacy_secondary_state(controller, state: dict[str, object]) -> None:
    """Read old unmanifested checkpoints without weakening new transactions."""

    layer_state = state.get("canvas_layer_state")
    if layer_state is not None:
        layer_restore = getattr(
            controller,
            "restore_project_canvas_layer_state",
            None,
        )
        if not callable(layer_restore):
            raise CanvasProjectParticipantError(
                "Legacy Canvas checkpoint contains layer state but no restorer.",
                participant_id=CANVAS_LAYER_PARTICIPANT_ID,
                phase="restore",
            )
        layer_restore(layer_state)

    frame_bound_index = state.get("frame_bound_index")
    if frame_bound_index is None:
        return
    main_window = getattr(controller, "main_window_logic", None)
    frame_capture = getattr(
        main_window,
        "frame_bound_series_capture_controller",
        None,
    )
    index_service = getattr(frame_capture, "index_service", None)
    index_restore = getattr(index_service, "restore_snapshot", None)
    if not callable(index_restore):
        raise CanvasProjectParticipantError(
            "Legacy Canvas checkpoint contains a frame-bound index but no "
            "restorer.",
            participant_id=FRAME_BOUND_INDEX_PARTICIPANT_ID,
            phase="restore",
        )
    index_restore(frame_bound_index)
    state_changed = getattr(frame_capture, "state_changed", None)
    emit = getattr(state_changed, "emit", None)
    if callable(emit):
        emit()
