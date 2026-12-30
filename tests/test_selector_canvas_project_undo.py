from __future__ import annotations

import networkx as nx
import pytest
from pathlib import Path
from types import SimpleNamespace

from screen_selector.selector.domain.graph import GraphManager
from screen_selector.selector.domain.models import (
    Edge,
    EdgeEndpoint,
    EdgeType,
    ScreenElement,
)
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.selector.ui.canvas.controller import (CanvasController)
from screen_selector.selector.ui.canvas.actions.object_mutations import project_mutation_gateway

from screen_selector.selector.application.undo.canvas.elements import (CanvasElementCreationCommand, CanvasElementDeletionCommand, CanvasElementStateCommand)
from screen_selector.selector.application.undo.canvas.features import (CanvasFeaturePresenceCommand, CanvasFeatureStateCommand)
from screen_selector.selector.application.undo.canvas.gateway import (CanvasProjectMutationGateway)
from screen_selector.selector.application.undo.canvas.geometry import (CanvasElementGeometryCommand)
from screen_selector.selector.application.undo.canvas.objects import (CanvasLayerStateCommand, CanvasMappingItemCommand, CanvasObjectFlagCommand)
from screen_selector.selector.application.undo.canvas import gateway as canvas_gateway
from screen_selector.selector.application.undo.project_command import SubjectRef
from screen_selector.selector.application.undo.canvas_project_state import (
    capture_canvas_project_state,
    restore_canvas_project_state,
)
from screen_selector.selector.application.undo.project_undo_service import (
    ProjectUndoService,
)
from screen_selector.selector.application.geometry_edit_session import (
    ElementGeometrySnapshot,
)


class _GraphManager:
    def __init__(self) -> None:
        self.elements = {}
        self.edge_objects = {}
        self.graph = nx.DiGraph()
        self._next_numeric_id = 1
        self._reserved_subject_numeric_ids = set()
        self.uuid_to_numeric_id_map = {}
        self._next_created_sequence = 1


class _Canvas:
    def __init__(self) -> None:
        self.graph_manager = _GraphManager()
        self.elements_cache = self.graph_manager.elements
        self.features_cache = {}
        self.feature_matches_cache = {}
        self.markup_groups_cache = {}
        self.edges_map = self.graph_manager.edge_objects
        self.selection_subject = SelectionSubject.none()
        self.selected_feature_id = None
        self.selected_feature_match_id = None
        self.selected_edge_id = None
        self.hover_feature_id = None
        self.hidden_element_ids = set()
        self.hidden_feature_ids = set()
        self.hidden_edge_ids = set()
        self.locked_canvas_objects = set()
        self.tree_modules_registry = []
        self.feature_operation_history = []
        self.update_count = 0
        self.canvas_object_state_changed = SimpleNamespace(emit=lambda _payload: None)

    def update_view(self) -> None:
        self.update_count += 1


class _FrameIndex:
    def __init__(self) -> None:
        self.value = {"areas": {}}

    def snapshot(self):
        return dict(self.value)

    def restore_snapshot(self, payload):
        self.value = dict(payload or {})


def _writable_project():
    return SimpleNamespace(require_project_mutation_allowed=lambda: None, trigger_auto_save=lambda: None)


def test_canvas_snapshot_round_trip_includes_frame_bound_index() -> None:
    canvas = _Canvas()
    index = _FrameIndex()
    canvas.main_window_logic = SimpleNamespace(
        frame_bound_series_capture_controller=SimpleNamespace(
            index_service=index,
        )
    )
    index.value = {"areas": {"area-1": ["capture-1"]}}
    snapshot = capture_canvas_project_state(canvas)
    index.value = {"areas": {}}

    restore_canvas_project_state(canvas, snapshot)

    assert index.value == {"areas": {"area-1": ["capture-1"]}}


def test_canvas_snapshot_marks_whole_secondary_restore_as_history_replay() -> None:
    canvas = _Canvas()
    replay_states: list[bool] = []
    canvas.project_canvas_layer_state = lambda: {"layers": []}
    canvas.restore_project_canvas_layer_state = lambda _payload: replay_states.append(
        bool(getattr(canvas, "_history_replaying", False))
    )
    snapshot = capture_canvas_project_state(canvas)

    restore_canvas_project_state(canvas, snapshot)

    assert replay_states == [True]
    assert canvas._history_replaying is False


def test_canvas_snapshot_round_trip_preserves_shared_element_mapping() -> None:
    canvas = _Canvas()
    canvas.elements_cache["a"] = {"name": "before"}
    canvas.graph_manager.graph.add_node("a", data=canvas.elements_cache["a"])
    snapshot = capture_canvas_project_state(canvas)

    canvas.elements_cache["a"] = {"name": "after"}
    canvas.graph_manager.graph.clear()
    restore_canvas_project_state(canvas, snapshot)

    assert canvas.elements_cache == {"a": {"name": "before"}}
    assert canvas.graph_manager.elements is canvas.elements_cache
    assert canvas.graph_manager.graph.nodes["a"]["data"] == {"name": "before"}
    assert canvas.update_count == 1


def test_canvas_restore_keeps_canonical_values_shared_across_separate_maps() -> None:
    canvas = _Canvas()
    canvas.elements_cache = {"a": {"name": "before"}}
    canvas.edges_map = {"edge-a": {"description": "before"}}
    canvas.graph_manager.elements = {}
    canvas.graph_manager.edge_objects = {}
    canvas.graph_manager.graph.add_node("a", data=canvas.elements_cache["a"])
    snapshot = capture_canvas_project_state(canvas)

    canvas.elements_cache["a"]["name"] = "after"
    canvas.edges_map["edge-a"]["description"] = "after"
    restore_canvas_project_state(canvas, snapshot)

    assert canvas.graph_manager.elements is not canvas.elements_cache
    assert canvas.graph_manager.elements["a"] is canvas.elements_cache["a"]
    assert canvas.graph_manager.graph.nodes["a"]["data"] is canvas.elements_cache["a"]
    assert canvas.graph_manager.edge_objects is not canvas.edges_map
    assert canvas.graph_manager.edge_objects["edge-a"] is canvas.edges_map["edge-a"]


def test_canvas_mutation_gateway_is_one_project_history_command() -> None:
    canvas = _Canvas()
    service = ProjectUndoService(project_generation=3)
    gateway = CanvasProjectMutationGateway(canvas, service)

    assert gateway.run(
        lambda: canvas.elements_cache.update({"a": {"name": "created"}}),
        label="Создать элемент",
    )
    assert service.stack.count() == 1
    assert canvas.elements_cache["a"]["name"] == "created"

    assert service.undo().ok
    assert canvas.elements_cache == {}
    assert service.redo().ok
    assert canvas.elements_cache["a"]["name"] == "created"


def test_cv_style_create_element_records_graph_and_cache_as_one_command() -> None:
    graph_manager = GraphManager()
    service = ProjectUndoService(project_generation=4)
    canvas = SimpleNamespace(
        graph_manager=graph_manager,
        elements_cache=graph_manager.elements,
        features_cache={},
        edges_map=graph_manager.edge_objects,
        feature_matches_cache={},
        markup_groups_cache={},
        hidden_element_ids=set(),
        hidden_feature_ids=set(),
        hidden_edge_ids=set(),
        locked_canvas_objects=set(),
        tree_modules_registry=[],
        feature_operation_history=[],
        main_window_logic=SimpleNamespace(project_undo_service=service),
        data_manager=_writable_project(),
        update_view=lambda: None,
    )
    canvas.element_controller = SimpleNamespace(
        add_element_programmatically=lambda element, skip_signal=False: (
            canvas.elements_cache.__setitem__(element.id, element) or True
        ),
    )
    canvas.mutation_scope = SimpleNamespace(active=False)
    canvas._project_mutation_gateway = CanvasController._project_mutation_gateway.__get__(
        canvas
    )
    canvas._run_project_mutation = CanvasController._run_project_mutation.__get__(
        canvas
    )

    element = ScreenElement(0, 0, 12, 8, name="CV")
    element_id = CanvasController.create_element(canvas, element)

    assert element_id == element.id
    assert list(graph_manager.elements) == [element.id]
    assert service.stack.count() == 1
    command = service.stack.command(0)
    assert isinstance(command, CanvasElementCreationCommand)
    assert command.metadata.affected_subjects[0].subject_id == element.id
    assert service.undo().ok
    assert graph_manager.elements == {}
    assert graph_manager.graph.number_of_nodes() == 0
    assert service.redo().ok
    assert list(graph_manager.elements) == [element.id]


def test_cv_element_producers_require_canonical_creation_boundary() -> None:
    paths = ("screen_selector/cv/segmentation/segment_extractor.py",)

    for path in paths:
        source = Path(path).read_text(encoding="utf-8")
        assert 'getattr(canvas, "create_element", None)' in source
        assert "CanvasController.create_element is required" in source
        assert "canvas.add_element(elem" not in source


def test_live_shared_graph_cache_publishes_the_same_created_element() -> None:
    from screen_selector.selector.ui.canvas.elements.controller import (ElementController)

    graph_manager = GraphManager()
    autosaves = []
    canvas = SimpleNamespace(
        elements_changed_signal=SimpleNamespace(emit=lambda: None),
        data_manager=SimpleNamespace(trigger_auto_save=lambda: autosaves.append(True)),
    )
    controller = ElementController(
        view=SimpleNamespace(),
        graph_manager=graph_manager,
        selection_manager=SimpleNamespace(),
        elements_cache=graph_manager.elements,
        main_window_logic=SimpleNamespace(
            settings_manager=SimpleNamespace(get=lambda *_args: None)
        ),
        canvas_controller=canvas,
    )
    element = ScreenElement(0, 0, 8, 6, name="Shared")
    assert graph_manager.add_element(element)

    assert controller.add_element_programmatically(element, skip_signal=True)
    assert graph_manager.elements[element.id] is element
    assert autosaves == [True]


def test_element_creation_delta_does_not_copy_unrelated_large_graph() -> None:
    class _MustNotCopy:
        def __deepcopy__(self, _memo):
            raise AssertionError("unrelated element was copied")

    graph_manager = GraphManager()
    for index in range(1000):
        graph_manager.elements[f"unrelated-{index}"] = _MustNotCopy()
    service = ProjectUndoService(project_generation=8)
    canvas = SimpleNamespace(
        graph_manager=graph_manager,
        elements_cache=graph_manager.elements,
        features_cache={},
        feature_matches_cache={},
        markup_groups_cache={},
        edges_map=graph_manager.edge_objects,
        main_window_logic=SimpleNamespace(project_undo_service=service),
        data_manager=_writable_project(),
        update_view=lambda: None,
    )
    canvas.element_controller = SimpleNamespace(
        add_element_programmatically=lambda element, skip_signal=False: True,
    )
    canvas.mutation_scope = SimpleNamespace(active=False)
    canvas._project_mutation_gateway = CanvasController._project_mutation_gateway.__get__(
        canvas
    )
    element = ScreenElement(0, 0, 4, 5, name="Bounded")

    element_id = CanvasController.create_element(canvas, element)

    command = service.stack.command(0)
    assert element_id == element.id
    assert isinstance(command, CanvasElementCreationCommand)
    assert command.metadata.estimated_bytes < 4096
    assert len(graph_manager.elements) == 1001


def test_element_creation_undo_rejects_untracked_incident_graph_change() -> None:
    graph_manager = GraphManager()
    parent = ScreenElement(0, 0, 8, 8, name="Parent")
    graph_manager.add_element(parent)
    service = ProjectUndoService(project_generation=9)
    canvas = SimpleNamespace(
        graph_manager=graph_manager,
        elements_cache=graph_manager.elements,
        features_cache={},
        feature_matches_cache={},
        markup_groups_cache={},
        edges_map=graph_manager.edge_objects,
        main_window_logic=SimpleNamespace(project_undo_service=service),
        data_manager=_writable_project(),
        update_view=lambda: None,
    )
    canvas.element_controller = SimpleNamespace(
        add_element_programmatically=lambda element, skip_signal=False: True,
    )
    canvas.mutation_scope = SimpleNamespace(active=False)
    canvas._project_mutation_gateway = CanvasController._project_mutation_gateway.__get__(
        canvas
    )
    created = ScreenElement(20, 0, 30, 10, name="Created")
    created_id = CanvasController.create_element(canvas, created)
    graph_manager.graph.add_edge(parent.id, created_id, relationship="untracked")

    result = service.undo()

    assert not result.ok
    assert created_id in graph_manager.elements


def test_interactive_creation_boundary_restores_parent_edge_and_selection() -> None:
    graph_manager = GraphManager()
    parent = ScreenElement(0, 0, 30, 30, name="Parent")
    graph_manager.add_element(parent)
    service = ProjectUndoService(project_generation=10)
    canvas = SimpleNamespace(
        graph_manager=graph_manager,
        elements_cache=graph_manager.elements,
        edges_map=graph_manager.edge_objects,
        selection_subject=SelectionSubject.element(parent.id),
        update_view=lambda: None,
    )
    gateway = CanvasProjectMutationGateway(canvas, service)
    boundary = gateway.begin_element_creation()
    child = ScreenElement(2, 2, 8, 8, name="Child", parent_id=parent.id)
    graph_manager.add_element(child)
    hierarchy = Edge(
        source=EdgeEndpoint.element(parent.id),
        target=EdgeEndpoint.element(child.id),
        edge_type=EdgeType.HIERARCHY,
    )
    graph_manager.add_edge_object(hierarchy)
    canvas.selection_subject = SelectionSubject.element(child.id)

    assert gateway.record_element_creation_applied(
        child,
        boundary,
        label="Создать элемент",
    )
    assert service.undo().ok
    assert child.id not in graph_manager.elements
    assert child.id not in parent.children_ids
    assert hierarchy.id not in graph_manager.edge_objects
    assert canvas.selection_subject == SelectionSubject.element(parent.id)

    assert service.redo().ok
    restored = graph_manager.elements[child.id]
    assert restored.parent_id == parent.id
    assert child.id in parent.children_ids
    assert hierarchy.id in graph_manager.edge_objects
    assert canvas.selection_subject == SelectionSubject.element(child.id)


def test_element_deletion_delta_restores_hierarchy_and_owned_features() -> None:
    class _MustNotCopy:
        owner_element_id = ""

        def __deepcopy__(self, _memo):
            raise AssertionError("unrelated project participant was copied")

    graph_manager = GraphManager()
    deleted = ScreenElement(0, 0, 40, 40, name="Deleted")
    graph_manager.add_element(deleted)
    child = ScreenElement(5, 5, 10, 10, name="Child", parent_id=deleted.id)
    graph_manager.add_element(child)
    feature = SimpleNamespace(
        id="owned-feature",
        owner_element_id=deleted.id,
        properties={"owner_assignment": "auto"},
        updated_at="before",
    )
    for index in range(2000):
        graph_manager.elements[f"unrelated-{index}"] = _MustNotCopy()
    service = ProjectUndoService(project_generation=13)
    canvas = SimpleNamespace(
        graph_manager=graph_manager,
        elements_cache=graph_manager.elements,
        features_cache={
            feature.id: feature,
            "unrelated-feature": _MustNotCopy(),
        },
        edges_map=graph_manager.edge_objects,
        selection_subject=SelectionSubject.element(deleted.id),
        update_view=lambda: None,
    )
    gateway = CanvasProjectMutationGateway(canvas, service)

    def delete_operation() -> None:
        assert graph_manager.remove_element(deleted.id)
        feature.owner_element_id = ""
        feature.properties = {"owner_assignment": "detached"}
        feature.updated_at = "after"
        canvas.selection_subject = SelectionSubject.none()

    assert gateway.run_element_deletion(
        deleted.id,
        delete_operation,
        label="Удалить элемент",
    )
    command = service.stack.command(0)
    assert isinstance(command, CanvasElementDeletionCommand)
    assert command.metadata.estimated_bytes < 4096
    assert command.metadata.affected_subjects == (
        SubjectRef("element", deleted.id),
        SubjectRef("feature", feature.id),
    )
    assert deleted.id not in graph_manager.elements
    assert child.parent_id is None
    assert feature.owner_element_id == ""

    assert service.undo().ok
    restored = graph_manager.elements[deleted.id]
    assert child.parent_id == deleted.id
    assert child.id in restored.children_ids
    assert graph_manager.graph.has_edge(deleted.id, child.id)
    assert feature.owner_element_id == deleted.id
    assert feature.properties["owner_assignment"] == "auto"
    assert feature.updated_at == "before"
    assert canvas.selection_subject == SelectionSubject.element(deleted.id)

    assert service.redo().ok
    assert deleted.id not in graph_manager.elements
    assert child.parent_id is None
    assert feature.owner_element_id == ""
    assert feature.updated_at == "after"


def test_element_deletion_undo_rejects_untracked_owned_feature_change() -> None:
    graph_manager = GraphManager()
    deleted = ScreenElement(0, 0, 10, 10, name="Deleted")
    graph_manager.add_element(deleted)
    feature = SimpleNamespace(
        id="owned-feature",
        owner_element_id=deleted.id,
        properties={"owner_assignment": "auto"},
    )
    canvas = SimpleNamespace(
        graph_manager=graph_manager,
        elements_cache=graph_manager.elements,
        features_cache={feature.id: feature},
        edges_map=graph_manager.edge_objects,
        update_view=lambda: None,
    )
    service = ProjectUndoService(project_generation=14)
    gateway = CanvasProjectMutationGateway(canvas, service)

    def delete_operation() -> None:
        assert graph_manager.remove_element(deleted.id)
        feature.owner_element_id = ""
        feature.properties = {"owner_assignment": "detached"}

    gateway.run_element_deletion(
        deleted.id,
        delete_operation,
        label="Удалить элемент",
    )
    feature.properties["untracked"] = True

    result = service.undo()

    assert not result.ok
    assert deleted.id not in graph_manager.elements
    assert feature.properties["untracked"] is True


def test_canvas_mutation_gateway_noop_does_not_grow_history() -> None:
    canvas = _Canvas()
    service = ProjectUndoService(project_generation=3)
    gateway = CanvasProjectMutationGateway(canvas, service)

    assert not gateway.run(lambda: None, label="Пустая операция")
    assert service.stack.count() == 0


def test_canvas_mutation_gateway_rolls_back_when_after_snapshot_fails(
    monkeypatch,
) -> None:
    canvas = _Canvas()
    service = ProjectUndoService(project_generation=3)
    gateway = CanvasProjectMutationGateway(canvas, service)
    real_capture = canvas_gateway.capture_canvas_project_state
    capture_count = 0

    def fail_second_capture(controller):
        nonlocal capture_count
        capture_count += 1
        if capture_count == 2:
            raise RuntimeError("after snapshot failed")
        return real_capture(controller)

    monkeypatch.setattr(
        canvas_gateway,
        "capture_canvas_project_state",
        fail_second_capture,
    )

    with pytest.raises(RuntimeError, match="after snapshot failed"):
        gateway.run(
            lambda: canvas.elements_cache.update({"a": {"name": "orphan"}}),
            label="Mutation",
        )

    assert canvas.elements_cache == {}
    assert canvas.graph_manager.elements == {}
    assert service.stack.count() == 0


def test_geometry_delta_does_not_snapshot_unrelated_project_graph() -> None:
    class _MustNotCopy:
        def __deepcopy__(self, _memo):
            raise AssertionError("unrelated project payload was copied")

    canvas = _Canvas()
    service = ProjectUndoService(project_generation=5)
    gateway = CanvasProjectMutationGateway(canvas, service)
    element = ScreenElement(1, 2, 11, 12, name="Geometry")
    element.id = "geometry"
    canvas.elements_cache[element.id] = element
    canvas.elements_cache["unrelated"] = _MustNotCopy()
    before = ElementGeometrySnapshot.capture(element)
    element.x1 = 20
    element.x2 = 30
    element.geometry_revision = before.geometry_revision + 1
    after = ElementGeometrySnapshot.capture(element)

    assert gateway.record_geometry_applied(
        {element.id: before},
        {element.id: after},
        label="Изменить геометрию элемента",
    )
    command = service.stack.command(0)
    assert isinstance(command, CanvasElementGeometryCommand)
    assert command.metadata.estimated_bytes < 1024
    assert command.metadata.affected_subjects[0].subject_id == element.id

    assert service.undo().ok
    assert (element.x1, element.x2) == (1, 11)
    assert service.redo().ok
    assert (element.x1, element.x2) == (20, 30)


def test_geometry_history_jump_preflights_intermediate_element_states():
    canvas = _Canvas()
    service = ProjectUndoService(project_generation=5)
    gateway = CanvasProjectMutationGateway(canvas, service)
    element = ScreenElement(1, 2, 11, 12, name="Geometry")
    element.id = "geometry"
    canvas.elements_cache[element.id] = element
    for position in [20, 40]:
        before = ElementGeometrySnapshot.capture(element)
        element.x1, element.x2 = position, position + 10
        element.geometry_revision = before.geometry_revision + 1
        after = ElementGeometrySnapshot.capture(element)
        assert gateway.record_geometry_applied(
            {element.id: before}, {element.id: after}, label="Move",
        )
    assert service.move_to(0).ok
    assert (element.x1, element.x2) == (1, 11)
    assert service.move_to(2).ok
    assert (element.x1, element.x2) == (40, 50)


def test_geometry_participant_failure_rolls_back_without_partial_transition() -> None:
    canvas = _Canvas()
    service = ProjectUndoService(project_generation=6)
    gateway = CanvasProjectMutationGateway(canvas, service)
    element = ScreenElement(1, 2, 11, 12, name="Geometry")
    element.id = "geometry"
    canvas.elements_cache[element.id] = element
    before = ElementGeometrySnapshot.capture(element)
    element.x1 = 9
    element.x2 = 19
    element.geometry_revision = before.geometry_revision + 1
    after = ElementGeometrySnapshot.capture(element)
    gateway.record_geometry_applied(
        {element.id: before},
        {element.id: after},
        label="Изменить геометрию элемента",
    )
    attempts = 0

    def fail_once(_element_id, *, reason):
        nonlocal attempts
        assert reason == "geometry_history_replay"
        attempts += 1
        if attempts == 1:
            raise RuntimeError("membership participant failed")

    canvas._mark_selection_area_membership_stale_for_geometry_commit = fail_once

    result = service.undo()

    assert not result.ok
    assert (element.x1, element.x2) == (9, 19)
    assert service.stack.count() == 1


def test_geometry_hot_path_uses_typed_group_snapshots_not_project_capture() -> None:
    import inspect

    from screen_selector.selector.ui.canvas.actions import (geometry_edit)

    source = inspect.getsource(geometry_edit)
    begin = inspect.getsource(geometry_edit.begin_geometry_edit)
    finalize = inspect.getsource(geometry_edit.finalize_pending_geometry_edit)

    assert "capture_canvas_project_state" not in begin
    assert "capture_canvas_project_state" not in finalize
    assert "related_element_ids" in begin
    assert "related_elements=related_elements" in begin
    assert "_geometry_related_elements" not in source
    assert "record_geometry_applied" in finalize


def test_feature_geometry_delta_copies_only_the_affected_feature() -> None:
    class _MustNotCopy:
        def __deepcopy__(self, _memo):
            raise AssertionError("unrelated feature was copied")

    canvas = _Canvas()
    feature = SimpleNamespace(
        id="feature-a",
        geometry={"x": 1, "y": 2, "w": 3, "h": 4},
        owner_element_id="area-a",
        summary={"mean": 12},
        properties={"owner_assignment": "auto"},
    )
    canvas.features_cache[feature.id] = feature
    canvas.features_cache["unrelated"] = _MustNotCopy()
    service = ProjectUndoService(project_generation=11)
    gateway = CanvasProjectMutationGateway(canvas, service)
    before = gateway.capture_feature_state(feature.id)
    feature.geometry = {"x": 20, "y": 30, "w": 3, "h": 4}
    feature.owner_element_id = "area-b"
    feature.summary = {"mean": 44}
    after = gateway.capture_feature_state(feature.id)

    assert gateway.record_feature_state_applied(
        before,
        after,
        label="Изменить геометрию признака",
    )
    command = service.stack.command(0)
    assert isinstance(command, CanvasFeatureStateCommand)
    assert command.metadata.affected_subjects[0].subject_id == feature.id
    assert command.metadata.estimated_bytes < 4096

    assert service.undo().ok
    assert feature.geometry["x"] == 1
    assert feature.owner_element_id == "area-a"
    assert service.redo().ok
    assert feature.geometry["x"] == 20
    assert feature.owner_element_id == "area-b"


def test_feature_owner_assignment_uses_bounded_typed_mutation() -> None:
    class _MustNotCopy:
        def __deepcopy__(self, _memo):
            raise AssertionError("unrelated project graph was copied")

    canvas = _Canvas()
    feature = SimpleNamespace(
        id="feature-owner",
        owner_element_id="area-before",
        properties={"owner_assignment": "auto"},
    )
    canvas.features_cache[feature.id] = feature
    canvas.elements_cache["unrelated"] = _MustNotCopy()
    canvas.features_cache["unrelated"] = _MustNotCopy()
    service = ProjectUndoService(project_generation=15)
    gateway = CanvasProjectMutationGateway(canvas, service)

    def assign_owner() -> bool:
        feature.owner_element_id = "area-after"
        feature.properties = {"owner_assignment": "manual"}
        return True

    assert gateway.run_feature_mutation(
        feature.id,
        assign_owner,
        label="Назначить владельца",
    )
    command = service.stack.command(0)
    assert isinstance(command, CanvasFeatureStateCommand)
    assert command.metadata.estimated_bytes < 4096

    assert service.undo().ok
    assert feature.owner_element_id == "area-before"
    assert service.redo().ok
    assert feature.owner_element_id == "area-after"


def test_feature_presence_delta_restores_feature_matches_and_history() -> None:
    class _UnrelatedMatch:
        feature_id = "other-feature"

        def __deepcopy__(self, _memo):
            raise AssertionError("unrelated feature match was copied")

    canvas = _Canvas()
    feature = SimpleNamespace(id="feature-life", name="Feature")
    match = SimpleNamespace(id="match-life", feature_id=feature.id)
    canvas.features_cache[feature.id] = feature
    canvas.feature_matches_cache[match.id] = match
    canvas.feature_matches_cache["unrelated"] = _UnrelatedMatch()
    canvas.hidden_feature_ids.add(feature.id)
    canvas.feature_operation_history = [{"subject_id": "before"}]
    service = ProjectUndoService(project_generation=16)
    gateway = CanvasProjectMutationGateway(canvas, service)

    def delete_feature() -> str:
        canvas.features_cache.pop(feature.id)
        canvas.feature_matches_cache.pop(match.id)
        canvas.hidden_feature_ids.discard(feature.id)
        canvas.feature_operation_history.append({"subject_id": feature.id})
        return feature.id

    assert gateway.run_feature_presence_mutation(
        feature.id,
        delete_feature,
        label="Удалить признак",
    ) == feature.id
    command = service.stack.command(0)
    assert isinstance(command, CanvasFeaturePresenceCommand)
    assert command.metadata.affected_subjects == (
        SubjectRef("feature", feature.id),
        SubjectRef("feature_match", match.id),
    )

    assert service.undo().ok
    assert canvas.features_cache[feature.id].name == "Feature"
    assert canvas.feature_matches_cache[match.id].feature_id == feature.id
    assert feature.id in canvas.hidden_feature_ids
    assert canvas.feature_operation_history == [{"subject_id": "before"}]

    assert service.redo().ok
    assert feature.id not in canvas.features_cache
    assert match.id not in canvas.feature_matches_cache
    assert feature.id not in canvas.hidden_feature_ids
    assert canvas.feature_operation_history[-1] == {"subject_id": feature.id}


def test_feature_mutation_failure_restores_subject_without_history() -> None:
    canvas = _Canvas()
    feature = SimpleNamespace(id="feature-fault", owner_element_id="before")
    canvas.features_cache[feature.id] = feature
    service = ProjectUndoService(project_generation=17)
    gateway = CanvasProjectMutationGateway(canvas, service)

    def fail_after_write() -> None:
        feature.owner_element_id = "orphaned"
        raise RuntimeError("participant failed")

    with pytest.raises(RuntimeError, match="participant failed"):
        gateway.run_feature_mutation(
            feature.id,
            fail_after_write,
            label="Fault",
        )

    assert feature.owner_element_id == "before"
    assert service.stack.count() == 0


def test_canvas_object_flag_delta_preserves_unrelated_members() -> None:
    canvas = _Canvas()
    canvas.hidden_element_ids = {f"unrelated-{index}" for index in range(10_000)}
    service = ProjectUndoService(project_generation=18)
    gateway = CanvasProjectMutationGateway(canvas, service)

    assert gateway.run_object_flag_mutation(
        "hidden_element_ids",
        {"target"},
        lambda: canvas.hidden_element_ids.add("target"),
        label="Скрыть элемент",
    )
    command = service.stack.command(0)
    assert isinstance(command, CanvasObjectFlagCommand)
    assert command.metadata.estimated_bytes < 1024
    assert len(canvas.hidden_element_ids) == 10_001

    assert service.undo().ok
    assert "target" not in canvas.hidden_element_ids
    assert len(canvas.hidden_element_ids) == 10_000
    assert service.redo().ok
    assert "target" in canvas.hidden_element_ids


def test_mapping_item_delta_does_not_copy_unrelated_canvas_graph() -> None:
    class _MustNotCopy:
        def __deepcopy__(self, _memo):
            raise AssertionError("unrelated Canvas object was copied")

    canvas = _Canvas()
    canvas.elements_cache["unrelated"] = _MustNotCopy()
    canvas.markup_groups_cache["other"] = _MustNotCopy()
    group = SimpleNamespace(id="group-a", members=("feature-a",))
    service = ProjectUndoService(project_generation=19)
    gateway = CanvasProjectMutationGateway(canvas, service)

    assert gateway.run_mapping_item_mutation(
        "markup_groups_cache",
        group.id,
        lambda: canvas.markup_groups_cache.__setitem__(group.id, group),
        label="Создать группу",
    )
    command = service.stack.command(0)
    assert isinstance(command, CanvasMappingItemCommand)
    assert command.metadata.estimated_bytes < 4096

    assert service.undo().ok
    assert group.id not in canvas.markup_groups_cache
    assert "other" in canvas.markup_groups_cache
    assert service.redo().ok
    assert canvas.markup_groups_cache[group.id].members == ("feature-a",)


def test_nonhierarchy_relation_creation_uses_one_edge_delta() -> None:
    class _Signal:
        def emit(self, *_args) -> None:
            return None

    graph_manager = GraphManager()
    first = ScreenElement(0, 0, 10, 10, name="First")
    second = ScreenElement(20, 0, 30, 10, name="Second")
    graph_manager.add_element(first)
    graph_manager.add_element(second)
    service = ProjectUndoService(project_generation=20)
    canvas = SimpleNamespace(
        graph_manager=graph_manager,
        elements_cache=graph_manager.elements,
        features_cache={},
        edges_map=graph_manager.edge_objects,
        main_window_logic=SimpleNamespace(project_undo_service=service),
        data_manager=_writable_project(),
        edges_changed_signal=_Signal(),
        update_view=lambda: None,
        require_objects_unlocked=lambda *_args, **_kwargs: True,
    )
    canvas.mutation_scope = SimpleNamespace(active=False)
    canvas._project_mutation_gateway = CanvasController._project_mutation_gateway.__get__(
        canvas
    )
    canvas._relation_service = CanvasController._relation_service.__get__(canvas)
    canvas._create_subject_relation_without_history = (
        CanvasController._create_subject_relation_without_history.__get__(canvas)
    )

    edge = CanvasController.create_subject_relation(
        canvas,
        SelectionSubject.element(first.id),
        SelectionSubject.element(second.id),
        edge_type=EdgeType.ASSOCIATION,
    )

    assert isinstance(edge, Edge)
    command = service.stack.command(0)
    assert isinstance(command, CanvasMappingItemCommand)
    assert command.metadata.affected_subjects == (
        SubjectRef("edge", edge.id),
    )
    assert service.undo().ok
    assert edge.id not in graph_manager.edge_objects
    assert service.redo().ok
    assert graph_manager.edge_objects[edge.id].edge_type == EdgeType.ASSOCIATION


def test_element_annotation_delta_does_not_copy_unrelated_graph() -> None:
    class _MustNotCopy:
        def __deepcopy__(self, _memo):
            raise AssertionError("unrelated element was copied")

    graph_manager = GraphManager()
    target = ScreenElement(0, 0, 10, 10, name="Target")
    graph_manager.add_element(target)
    graph_manager.elements["unrelated"] = _MustNotCopy()
    canvas = SimpleNamespace(
        graph_manager=graph_manager,
        elements_cache=graph_manager.elements,
        update_view=lambda: None,
    )
    service = ProjectUndoService(project_generation=21)
    gateway = CanvasProjectMutationGateway(canvas, service)

    assert gateway.run_element_mutation(
        (target.id,),
        lambda: setattr(target, "description_human", "after"),
        label="Изменить аннотацию",
    )
    command = service.stack.command(0)
    assert isinstance(command, CanvasElementStateCommand)
    assert command.metadata.estimated_bytes < 4096

    assert service.undo().ok
    assert target.description_human == ""
    assert service.redo().ok
    assert target.description_human == "after"


def test_element_state_delta_rejects_hierarchy_mutation_and_rolls_back() -> None:
    graph_manager = GraphManager()
    target = ScreenElement(0, 0, 10, 10, name="Target")
    graph_manager.add_element(target)
    canvas = SimpleNamespace(
        graph_manager=graph_manager,
        elements_cache=graph_manager.elements,
        update_view=lambda: None,
    )
    service = ProjectUndoService(project_generation=22)
    gateway = CanvasProjectMutationGateway(canvas, service)

    with pytest.raises(RuntimeError, match="hierarchy edits require"):
        gateway.run_element_mutation(
            (target.id,),
            lambda: setattr(target, "parent_id", "untracked-parent"),
            label="Invalid hierarchy edit",
        )

    assert target.parent_id is None
    assert service.stack.count() == 0


def test_feature_geometry_hot_path_has_no_full_project_capture() -> None:
    from screen_selector.selector.application.authoring.geometry_transaction import FrameGeometryTransaction
    from screen_selector.selector.application.undo.canvas.gateway import CanvasProjectMutationGateway
    import inspect
    source = inspect.getsource(FrameGeometryTransaction)
    command = inspect.getsource(CanvasProjectMutationGateway.run_frame_mutation)
    assert "capture_canvas_project_state" not in source + command
    assert "FrameMutationSnapshot.capture" in command


def test_canvas_layer_state_uses_small_typed_command() -> None:
    layer_state = {
        "value": {
            "schema_version": "canvas-layer-stack.v1",
            "layers": [{"layer_id": "annotations", "visible": True}],
        }
    }
    canvas = _Canvas()
    canvas.project_canvas_layer_state = lambda: layer_state["value"]
    canvas.restore_project_canvas_layer_state = lambda payload: layer_state.update(
        value=payload
    )
    service = ProjectUndoService(project_generation=12)
    gateway = CanvasProjectMutationGateway(canvas, service)
    before = canvas.project_canvas_layer_state()
    layer_state["value"] = {
        "schema_version": "canvas-layer-stack.v1",
        "layers": [{"layer_id": "annotations", "visible": False}],
    }

    assert gateway.record_layer_state_applied(
        before,
        layer_state["value"],
        label="Изменить слой canvas",
    )
    command = service.stack.command(0)
    assert isinstance(command, CanvasLayerStateCommand)
    assert command.metadata.estimated_bytes < 2048
    assert service.undo().ok
    assert layer_state["value"]["layers"][0]["visible"] is True
    assert service.redo().ok
    assert layer_state["value"]["layers"][0]["visible"] is False


def test_consecutive_checkpoints_share_unchanged_objects() -> None:
    """A checkpoint history keeps one copy of every distinct object state."""

    canvas = _Canvas()
    canvas.elements_cache.update(
        {f"e{index}": {"name": f"n{index}", "properties": {"path": [index]}} for index in range(50)}
    )
    service = ProjectUndoService(project_generation=3)
    canvas.data_manager = _writable_project()
    canvas.mutation_scope = SimpleNamespace(active=False)
    canvas.main_window_logic = SimpleNamespace(project_undo_service=service)

    assert project_mutation_gateway(canvas).run(
        lambda: canvas.elements_cache["e0"].update(name="first"), label="Правка 1")
    assert project_mutation_gateway(canvas).run(
        lambda: canvas.elements_cache["e1"].update(name="second"), label="Правка 2")
    first, second = service.stack.command(0), service.stack.command(1)

    assert first._before["elements"]["e7"] is first._after["elements"]["e7"]
    assert first._before["elements"]["e0"] is not first._after["elements"]["e0"]
    assert second._before["elements"] is first._after["elements"]
    assert second._after["elements"]["e0"] is first._after["elements"]["e0"]
    assert second._after["elements"]["e1"] is not second._before["elements"]["e1"]
    assert second.metadata.estimated_bytes < 1024

    assert service.undo().ok and service.undo().ok
    assert canvas.elements_cache["e0"]["name"] == "n0"
    assert canvas.elements_cache["e1"]["name"] == "n1"
    assert service.redo().ok and service.redo().ok
    assert canvas.elements_cache["e0"]["name"] == "first"
    assert canvas.elements_cache["e1"]["name"] == "second"

    # Live objects are copies: editing them never reaches the shared history.
    canvas.elements_cache["e7"]["properties"]["path"].append("live")
    assert first._after["elements"]["e7"]["properties"]["path"] == [7]
    assert second._after["elements"]["e7"]["properties"]["path"] == [7]


def test_checkpoint_branches_from_applied_macro_and_never_from_redo() -> None:
    canvas = _Canvas()
    canvas.elements_cache["stable"] = {"name": "stable"}
    service = ProjectUndoService(project_generation=3)
    gateway = CanvasProjectMutationGateway(canvas, service)
    with service.transaction("First turn"):
        assert gateway.run(lambda: canvas.elements_cache.update(first={}), label="First")
    first = service.stack.command(0).child(0)
    assert gateway.run(lambda: canvas.elements_cache.update(discarded={}), label="Discarded")
    assert service.stack.command(1)._before["elements"] is first._after["elements"]
    assert service.undo().ok
    assert gateway.run(lambda: canvas.elements_cache.update(branch={}), label="Branch")
    assert not service.can_redo and "discarded" not in canvas.elements_cache
    assert service.stack.command(1)._before["elements"] is first._after["elements"]

    stable = first._after["elements"]["stable"]
    assert service.move_to(0).ok
    assert gateway.run(lambda: canvas.elements_cache.update(other={}), label="Other")
    assert service.stack.command(0)._before["elements"]["stable"] is not stable
    assert service.undo().ok and canvas.elements_cache == {"stable": {"name": "stable"}}


@pytest.mark.parametrize("generation", [3, 4])
def test_checkpoint_sharing_stops_at_canvas_and_document_boundaries(generation) -> None:
    service = ProjectUndoService(project_generation=3)
    left, right = _Canvas(), _Canvas()
    left.elements_cache["same"] = {"name": "same"}
    right.elements_cache["same"] = {"name": "same"}
    assert CanvasProjectMutationGateway(left, service).run(
        lambda: left.elements_cache.update(first={}), label="First")
    gateway = CanvasProjectMutationGateway(right, service)
    assert gateway.run(lambda: right.elements_cache.update(second={}), label="Second")
    old_value = service.stack.command(1)._after["elements"]["same"]
    assert old_value is not service.stack.command(0)._after["elements"]["same"]
    service.reset_for_document(generation, initially_clean=True)
    assert gateway.run(lambda: right.elements_cache.update(third={}), label="Third")
    assert service.stack.count() == 1
    assert service.stack.command(0)._before["elements"]["same"] is not old_value


def test_checkpoint_reads_the_replaced_snapshot_after_source_remap() -> None:
    canvas = _Canvas()
    canvas.elements_cache["a"] = {"source": "original"}
    service = ProjectUndoService(project_generation=3)
    gateway = CanvasProjectMutationGateway(canvas, service)
    assert gateway.run(lambda: canvas.elements_cache.update(b={}), label="First")
    first = service.stack.command(0)
    original = first._after["elements"]

    def remap(subject):
        if subject.get("source") != "original":
            return False
        subject["source"] = "published"
        return True

    plan = service.prepare_source_remap(remap)
    remap(canvas.elements_cache["a"])
    plan.commit()
    assert first._after["elements"] is not original
    boundary = gateway.begin_checkpoint()
    canvas.elements_cache["b"]["name"] = "changed"
    assert gateway.record_checkpoint_applied(boundary, label="Second")
    assert service.stack.command(1)._before["elements"] is first._after["elements"]
    assert service.undo().ok and service.undo().ok
    assert canvas.elements_cache == {"a": {"source": "published"}}
    assert service.redo().ok and service.redo().ok
    assert canvas.elements_cache == {"a": {"source": "published"}, "b": {"name": "changed"}}
