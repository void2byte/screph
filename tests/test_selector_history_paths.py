"""Behavioral regressions for history navigation through overlapping deltas."""

from copy import deepcopy
from types import SimpleNamespace

import pytest

from screen_selector.selector.application.geometry_edit_session import ElementGeometrySnapshot
from screen_selector.selector.application.undo.canvas.gateway import (CanvasProjectMutationGateway)
from screen_selector.selector.application.undo.project_undo_service import ProjectUndoService
from screen_selector.selector.domain.graph import GraphManager
from screen_selector.selector.domain.models import Edge, EdgeEndpoint, EdgeType, ScreenElement
from screen_selector.selector.domain.selection_subject import SelectionSubject


def _workspace():
    graph = GraphManager()
    canvas = SimpleNamespace(
        graph_manager=graph, elements_cache=graph.elements, edges_map=graph.edge_objects,
        features_cache={}, feature_matches_cache={}, markup_groups_cache={},
        feature_operation_history=[], hidden_element_ids=set(), hidden_feature_ids=set(),
        hidden_edge_ids=set(), locked_canvas_objects=set(),
        selection_subject=SelectionSubject.none(), update_view=lambda: None,
        canvas_object_state_changed=SimpleNamespace(emit=lambda _payload: None),
    )
    history = ProjectUndoService(project_generation=1)
    return canvas, history, CanvasProjectMutationGateway(canvas, history)


def _move(canvas, gateway, element_id, x):
    element = canvas.elements_cache[element_id]
    before = ElementGeometrySnapshot.capture(element)
    element.x1, element.x2 = x, x + 10
    element.geometry_revision += 1
    after = ElementGeometrySnapshot.capture(element)
    gateway.record_geometry_applied({element_id: before}, {element_id: after}, label="Move")


def test_history_path_combines_element_creation_geometry_annotation_and_deletion():
    canvas, history, gateway = _workspace()
    element = ScreenElement(0, 0, 10, 10, name="Initial")
    gateway.run_element_creation(
        element, lambda: canvas.graph_manager.add_element(element), label="Create",
    )
    element_id = element.id
    _move(canvas, gateway, element_id, 20)
    gateway.run_element_mutation(
        (element_id,), lambda: setattr(element, "name", "Renamed"), label="Rename",
    )
    gateway.run_element_deletion(
        element_id, lambda: canvas.graph_manager.remove_element(element_id), label="Delete",
    )

    assert history.move_to(0).ok
    assert not canvas.elements_cache
    assert history.move_to(4).ok
    assert not canvas.elements_cache
    assert history.move_to(2).ok
    assert canvas.elements_cache[element_id].name == "Initial"
    assert canvas.elements_cache[element_id].x1 == 20
    assert history.move_to(1).ok
    assert canvas.elements_cache[element_id].x1 == 0


def test_feature_lifecycle_shares_projection_with_edits_matches_and_flags():
    canvas, history, gateway = _workspace()
    feature = SimpleNamespace(id="f", name="Before")
    gateway.run_feature_presence_mutation(
        "f", lambda: canvas.features_cache.__setitem__("f", feature), label="Create feature",
    )
    gateway.run_feature_mutation("f", lambda: setattr(feature, "name", "After"), label="Edit")
    match = SimpleNamespace(id="match", feature_id="f", score=1.0)

    def add_match():
        canvas.feature_matches_cache[match.id] = match
        canvas.feature_operation_history.append({"op": "match"})

    gateway.run_mapping_item_mutation("feature_matches_cache", match.id, add_match, label="Match")
    gateway.run_object_flag_mutation(
        "hidden_feature_ids", ("f",), lambda: canvas.hidden_feature_ids.add("f"), label="Hide",
    )

    def delete():
        canvas.features_cache.pop("f")
        canvas.feature_matches_cache.clear()
        canvas.hidden_feature_ids.clear()
        canvas.feature_operation_history.append({"op": "delete"})

    gateway.run_feature_presence_mutation("f", delete, label="Delete feature")
    assert history.move_to(0).ok
    assert not canvas.features_cache and not canvas.feature_matches_cache
    assert canvas.feature_operation_history == []
    assert history.move_to(4).ok
    assert canvas.features_cache["f"].name == "After"
    assert canvas.feature_matches_cache["match"].feature_id == "f"
    assert canvas.hidden_feature_ids == {"f"}
    assert canvas.feature_operation_history == [{"op": "match"}]
    assert history.move_to(5).ok
    assert not canvas.features_cache


@pytest.mark.parametrize("family", ["element", "feature", "group", "layer", "flags"])
def test_repeated_delta_families_allow_multistep_undo_and_redo(family):
    canvas, history, gateway = _workspace()
    element = ScreenElement(0, 0, 10, 10, name="0")
    canvas.graph_manager.add_element(element)
    canvas.features_cache["f"] = SimpleNamespace(id="f", value=0)
    canvas.markup_groups_cache["g"] = {"value": 0}
    layer = {"value": 0}
    canvas.project_canvas_layer_state = lambda: dict(layer)
    canvas.restore_project_canvas_layer_state = lambda value: layer.update(value)
    for step in (1, 2):
        if family == "element":
            gateway.run_element_mutation(
                (element.id,), lambda: setattr(element, "name", str(step)), label="Edit element",
            )
        elif family == "feature":
            gateway.run_feature_mutation(
                "f", lambda: setattr(canvas.features_cache["f"], "value", step), label="Edit feature",
            )
        elif family == "group":
            gateway.run_mapping_item_mutation(
                "markup_groups_cache", "g",
                lambda: canvas.markup_groups_cache["g"].update(value=step), label="Edit group",
            )
        elif family == "layer":
            before = dict(layer)
            layer["value"] = step
            gateway.record_layer_state_applied(before, dict(layer), label="Layer")
        else:
            members = {"a", "b"} if step == 1 else {"b", "c"}
            gateway.run_object_flag_mutation(
                "hidden_element_ids", members,
                lambda: canvas.hidden_element_ids.symmetric_difference_update(members), label="Flags",
            )

    def value():
        return {
            "element": element.name, "feature": canvas.features_cache["f"].value,
            "group": canvas.markup_groups_cache["g"]["value"], "layer": layer["value"],
            "flags": set(canvas.hidden_element_ids),
        }[family]

    final = value()
    assert history.move_to(0).ok
    assert value() == ({"element": "0", "flags": set()}.get(family, 0))
    assert history.move_to(2).ok
    assert value() == final


def test_rejected_late_preflight_does_not_publish_earlier_projected_steps():
    canvas, history, gateway = _workspace()
    feature = SimpleNamespace(id="f", name="Before")
    canvas.features_cache["f"] = feature
    gateway.run_feature_mutation("f", lambda: setattr(feature, "name", "After"), label="Edit")
    gateway.run_object_flag_mutation(
        "hidden_feature_ids", ("f",), lambda: canvas.hidden_feature_ids.add("f"), label="Hide",
    )
    feature.name = "External edit"
    published = []
    canvas.update_view = lambda: published.append(True)
    result = history.move_to(0)
    assert not result.ok
    assert history.stack.index() == 2
    assert feature.name == "External edit" and canvas.hidden_feature_ids == {"f"}
    assert not published
    feature.name = "After"
    assert history.move_to(0).ok  # discarded preparation does not poison the retry


def test_delete_undo_preserves_sibling_order_and_separate_edge_mapping():
    canvas, history, gateway = _workspace()
    parent = ScreenElement(0, 0, 100, 100)
    canvas.graph_manager.add_element(parent)
    children = [ScreenElement(0, 0, 10, 10, parent_id=parent.id) for _ in range(3)]
    for child in children:
        canvas.graph_manager.add_element(child)
    middle = children[1]
    relation = Edge(EdgeEndpoint.element(parent.id), EdgeEndpoint.element(middle.id), EdgeType.HIERARCHY)
    canvas.graph_manager.add_edge_object(relation)
    canvas.edges_map = dict(canvas.graph_manager.edge_objects)
    expected_order = list(parent.children_ids)

    def delete():
        canvas.graph_manager.remove_element(middle.id)
        canvas.edges_map.pop(relation.id)

    gateway.run_element_deletion(middle.id, delete, label="Delete middle child")
    assert history.undo().ok
    assert parent.children_ids == expected_order
    assert relation.id in canvas.edges_map
    assert history.redo().ok
    assert relation.id not in canvas.edges_map
    assert history.undo().ok
    assert parent.children_ids == expected_order


def test_geometry_command_owns_mutable_snapshot_payload():
    canvas, history, gateway = _workspace()
    element = ScreenElement(0, 0, 10, 10)
    canvas.graph_manager.add_element(element)
    element.geometry_type = "polygon"
    element.geometry_data = [(0, 0), (10, 0), (10, 10)]
    before = ElementGeometrySnapshot.capture(element)
    element.geometry_data = [(0, 0), (20, 0), (20, 20)]
    after = ElementGeometrySnapshot.capture(element)
    expected = deepcopy(before.geometry_data)
    gateway.record_geometry_applied({element.id: before}, {element.id: after}, label="Polygon")
    before.geometry_data[0] = (999, 999)
    assert history.undo().ok
    assert element.geometry_data == expected


def test_rejected_geometry_preflight_keeps_live_revision_and_unrelated_payload():
    class MustNotCopy:
        def __deepcopy__(self, _memo):
            raise AssertionError("geometry preparation copied unrelated element payload")

    canvas, history, gateway = _workspace()
    feature = SimpleNamespace(id="f", value=0)
    canvas.features_cache["f"] = feature
    gateway.run_feature_mutation("f", lambda: setattr(feature, "value", 1), label="Feature")
    element = ScreenElement(0, 0, 10, 10)
    canvas.graph_manager.add_element(element)
    element.properties["unrelated"] = MustNotCopy()
    _move(canvas, gateway, element.id, 20)
    actual_revision = element.geometry_revision
    feature.value = 9
    assert not history.move_to(0).ok
    assert element.x1 == 20 and element.geometry_revision == actual_revision
    assert history.stack.index() == 2


def test_snapshot_boundary_updates_projection_for_following_deltas():
    canvas, history, gateway = _workspace()
    element = ScreenElement(0, 0, 10, 10, name="Before")
    canvas.graph_manager.add_element(element)
    _move(canvas, gateway, element.id, 20)
    gateway.run(lambda: setattr(element, "name", "Bulk edit"), label="Checkpoint")
    _move(canvas, gateway, element.id, 40)
    assert history.move_to(0).ok
    assert canvas.elements_cache[element.id].x1 == 0
    assert canvas.elements_cache[element.id].name == "Before"
    assert history.move_to(3).ok
    assert canvas.elements_cache[element.id].x1 == 40
    assert canvas.elements_cache[element.id].name == "Bulk edit"


def test_snapshot_history_keeps_polygon_change_with_unchanged_bounding_box():
    canvas, history, gateway = _workspace()
    element = ScreenElement(0, 0, 10, 10)
    element.geometry_type = "polygon"
    initial = [[0, 0], [10, 0], [10, 10], [0, 10]]
    final = [[0, 0], [10, 0], [10, 10], [5, 5], [0, 10]]
    element.geometry_data = initial
    canvas.graph_manager.add_element(element)
    assert gateway.run(lambda: setattr(element, "geometry_data", final), label="Edit polygon")
    assert history.stack.count() == 1
    assert history.undo().ok
    assert canvas.elements_cache[element.id].geometry_data == initial
    assert history.redo().ok
    assert canvas.elements_cache[element.id].geometry_data == final


def test_unexpected_preflight_exception_discards_previous_tokens(monkeypatch):
    canvas, history, gateway = _workspace()
    for feature_id in ("a", "b"):
        canvas.features_cache[feature_id] = SimpleNamespace(id=feature_id, value=0)
        gateway.run_feature_mutation(
            feature_id, lambda: setattr(canvas.features_cache[feature_id], "value", 1), label="Edit",
        )
    command = history.stack.command(0)
    prepare = command._prepare_transition

    def fail(_direction):
        raise OSError("temporary resource unavailable")

    monkeypatch.setattr(command, "_prepare_transition", fail)
    with pytest.raises(OSError, match="temporary resource"):
        history.move_to(0)
    assert history.stack.index() == 2
    assert all(feature.value == 1 for feature in canvas.features_cache.values())
    monkeypatch.setattr(command, "_prepare_transition", prepare)
    assert history.move_to(0).ok


def test_temporal_history_path_keeps_intermediate_tracks_and_atomic_publication(tmp_path, monkeypatch):
    from screen_selector.selector.application.temporal_markup_service import TemporalMarkupService
    from screen_selector.selector.domain.temporal_markup import TemporalTrack, TemporalTrackObservation
    from screen_selector.capture.domain.temporal_identity import SourceFrameRef

    markup = TemporalMarkupService(tmp_path / "project.json")
    history = ProjectUndoService(project_generation=1)
    markup.bind_project_history(history)
    frame = SourceFrameRef("asset", "revision", source_frame_ordinal=0)
    observation = TemporalTrackObservation(frame, (1.0, 2.0, 10.0, 12.0), "tracked", 1.0, True)
    for revision, label in enumerate(("Before", "Middle", "After")):
        markup.apply_track(TemporalTrack("track", label, (observation,)), expected_revision=revision)
    assert history.move_to(0).ok
    assert markup.snapshot().tracks == ()
    assert history.move_to(3).ok
    assert markup.snapshot().tracks[0].label == "After"
    assert history.move_to(1).ok
    assert markup.snapshot().tracks[0].label == "Before"

    existing = markup.path.read_bytes()
    foreign_temp = markup.path.with_suffix(markup.path.suffix + ".tmp")
    foreign_temp.write_bytes(b"another writer's file")
    from utils import file_publication

    def fail_publish(*_args, **_kwargs):
        raise OSError("replace failed")

    monkeypatch.setattr(file_publication, "publish_staged_file", fail_publish)
    with pytest.raises(OSError, match="replace failed"):
        markup.apply_track(
            TemporalTrack("track", "Failed", (observation,)),
            expected_revision=markup.snapshot().revision,
        )
    assert markup.path.read_bytes() == existing
    assert foreign_temp.read_bytes() == b"another writer's file"
    assert not list(tmp_path.glob(f".{markup.path.name}.*.tmp"))
