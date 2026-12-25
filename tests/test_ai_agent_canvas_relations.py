"""Reviewed relation commands use the real Selector owner and one undo entry."""

import pytest
from PySide6.QtGui import QPixmap

from ai_agent.adapters.canvas_relations import CanvasRelationsAgentAdapter, canvas_relation_specs
from ai_agent.contracts import ActionRequest, ActionStatus
from screen_selector.selector.application.element_commands import ElementCommandService
from screen_selector.selector.application.undo.project_undo_service import ProjectUndoService
from screen_selector.selector.domain.models import EdgeType, ScreenElement
from screen_selector.selector.domain.selection_area import mark_as_selection_area
from screen_selector.selector.domain.selection_subject import SelectionSubjectKind
from tests.test_selector_canvas_selection_area_multi_selection import _make_controller


@pytest.fixture
def relations(qtbot):
    canvas, view, area, feature = _make_controller()
    qtbot.addWidget(view)
    history = ProjectUndoService(project_generation=0)
    canvas.main_window_logic.project_undo_service = history
    mark_as_selection_area(area)
    for identity in ("3", "4"):
        canvas.graph_manager.add_element(ScreenElement(0, 0, 10, 10, id=identity))
    canvas.image_source = QPixmap(100, 100)
    source_token = canvas.geometry_source_revision_token()
    for element in canvas.elements_cache.values():
        element.properties["geometry_source_revision"] = source_token
    feature.properties["geometry_source_revision"] = source_token
    elements = ElementCommandService(canvas)
    adapter = CanvasRelationsAgentAdapter(canvas, element_commands=elements)
    specs = {spec.kind: spec for spec in canvas_relation_specs()}
    return canvas, history, elements, adapter, specs, feature


def _revision(relations):
    return relations[2].inspect_objects({})["revision"]


def _prepare(relations, kind, arguments):
    adapter, specs = relations[3:5]
    request = ActionRequest(kind, {"expected_revision": _revision(relations), **arguments})
    preview = adapter.preview(request, specs[kind])
    assert preview.status == ActionStatus.PREVIEW, preview
    return request, preview


def _apply(relations, request, preview):
    adapter, specs = relations[3:5]
    return adapter.apply(ActionRequest(request.kind, request.input_payload,
                                       preview_token=preview.preview_token, confirmed=True),
                         specs[request.kind])


def test_specs_exclude_dataset_relations_and_mutations_require_revision(relations):
    specs = relations[4]
    describe = relations[3].preview(ActionRequest("canvas.describe_relations", {}), specs["canvas.describe_relations"])
    assert describe.status == ActionStatus.APPLIED
    assert {item["type"] for item in describe.output_payload["relation_types"]} == {"association", "hierarchy"}
    for kind in ("canvas.create_relation", "canvas.remove_relation", "canvas.assign_feature_owner"):
        assert "expected_revision" in specs[kind].input_schema["required"]


def test_create_reparent_remove_hierarchy_has_single_undo_each(relations):
    canvas, history = relations[:2]
    source = {"kind": "element", "id": "1"}
    child = {"kind": "element", "id": "3"}
    req, preview = _prepare(relations, "canvas.create_relation", {"source": source, "target": child,
                                                                  "relation_type": "hierarchy"})
    result = _apply(relations, req, preview)
    assert result.status == ActionStatus.APPLIED, result
    assert canvas.elements_cache["3"].parent_id == "1"
    assert history.stack.count() == 1
    assert history.undo().ok
    assert not canvas.elements_cache["3"].parent_id

    req, preview = _prepare(relations, "canvas.create_relation", {"source": source, "target": child,
                                                                  "relation_type": "hierarchy"})
    assert _apply(relations, req, preview).status == ActionStatus.APPLIED
    req, preview = _prepare(relations, "canvas.create_relation", {
        "source": {"kind": "element", "id": "4"}, "target": child,
        "relation_type": "hierarchy"})
    assert preview.preview_payload["detached_edge_ids"]
    assert any("Отвязать" in effect for effect in preview.preview_payload["effects"])
    assert _apply(relations, req, preview).status == ActionStatus.APPLIED
    assert canvas.elements_cache["3"].parent_id == "4"
    assert history.undo().ok
    assert canvas.elements_cache["3"].parent_id == "1"

    edge = next(edge for edge in canvas.edges_map.values()
                if edge.edge_type is EdgeType.HIERARCHY and edge.target.id == "3")
    req, preview = _prepare(relations, "canvas.remove_relation", {"edge_id": edge.id})
    assert _apply(relations, req, preview).status == ActionStatus.APPLIED
    assert not canvas.elements_cache["3"].parent_id
    assert history.undo().ok
    assert canvas.elements_cache["3"].parent_id == "1"


def test_stale_cycle_locks_and_preview_token_are_rejected(relations):
    canvas, history, _elements, adapter, specs = relations[:5]
    req, preview = _prepare(relations, "canvas.create_relation", {
        "source": {"kind": "element", "id": "1"},
        "target": {"kind": "element", "id": "3"}, "relation_type": "hierarchy"})
    canvas.elements_cache["3"].name = "changed"
    blocked = _apply(relations, req, preview)
    assert blocked.status == ActionStatus.BLOCKED and blocked.error_code.endswith("stale_query")
    assert history.stack.count() == 0

    req, preview = _prepare(relations, "canvas.create_relation", {
        "source": {"kind": "element", "id": "1"},
        "target": {"kind": "element", "id": "3"}, "relation_type": "hierarchy"})
    adapter.discard_preview_token(preview.preview_token)
    assert _apply(relations, req, preview).error_code.endswith("preview_expired")
    req, preview = _prepare(relations, "canvas.create_relation", {
        "source": {"kind": "element", "id": "1"},
        "target": {"kind": "element", "id": "3"}, "relation_type": "hierarchy"})
    assert _apply(relations, req, preview).status == ActionStatus.APPLIED
    req, preview = _prepare(relations, "canvas.create_relation", {
        "source": {"kind": "element", "id": "3"},
        "target": {"kind": "element", "id": "4"}, "relation_type": "hierarchy"})
    assert _apply(relations, req, preview).status == ActionStatus.APPLIED
    req = ActionRequest("canvas.create_relation", {"expected_revision": _revision(relations),
        "source": {"kind": "element", "id": "4"},
        "target": {"kind": "element", "id": "1"}, "relation_type": "hierarchy"})
    assert adapter.preview(req, specs[req.kind]).error_code.endswith("cycle")
    canvas.locked_canvas_objects.add((SelectionSubjectKind.ELEMENT, "4"))
    req = ActionRequest("canvas.create_relation", {"expected_revision": _revision(relations),
        "source": {"kind": "element", "id": "4"},
        "target": {"kind": "element", "id": "3"}, "relation_type": "hierarchy"})
    assert adapter.preview(req, specs[req.kind]).status == ActionStatus.BLOCKED


def test_only_project_associations_cross_images_and_keep_layer_guards(relations, monkeypatch):
    canvas, history, _, adapter, specs = relations[:5]
    canvas.elements_cache["1"].properties.update(geometry_source_frame_ref="a@r:1")
    canvas.elements_cache["3"].properties.update(geometry_source_revision="different",
                                                  geometry_source_frame_ref="a@r:2")
    kind = "canvas.create_relation"
    endpoints = {"source": {"kind": "element", "id": "1"}, "target": {"kind": "element", "id": "3"}}
    hierarchy = ActionRequest(kind, {**endpoints, "expected_revision": _revision(relations),
                                     "relation_type": "hierarchy"})
    assert adapter.preview(hierarchy, specs[kind]).error_code.endswith("geometry_source_stale")
    req, preview = _prepare(relations, kind, {**endpoints, "relation_type": "association"})
    assert _apply(relations, req, preview).status == ActionStatus.APPLIED
    assert len(canvas.edges_map) == 1 and history.undo().ok
    assert not canvas.edges_map
    monkeypatch.setattr(canvas.view, "layer_locked", lambda layer: layer == "annotations")
    request = ActionRequest(kind, {**endpoints, "expected_revision": _revision(relations),
                                   "relation_type": "association"})
    assert adapter.preview(request, specs[kind]).status == ActionStatus.BLOCKED


def test_feature_owner_assignment_uses_selection_area_and_undo(relations):
    canvas, history, _elements, adapter, specs, feature = relations
    req, preview = _prepare(relations, "canvas.assign_feature_owner",
                            {"feature_id": feature.id, "area_id": "1"})
    assert _apply(relations, req, preview).status == ActionStatus.APPLIED
    assert feature.owner_element_id == "1"
    assert history.stack.count() == 1
    assert history.undo().ok
    assert canvas.features_cache[feature.id].owner_element_id != "1"
    req = ActionRequest("canvas.assign_feature_owner", {"expected_revision": _revision(relations),
        "feature_id": feature.id, "area_id": "3"})
    assert adapter.preview(req, specs[req.kind]).error_code == "agent.canvas.unsupported_object"


def test_element_feature_association_and_exact_reviewed_arguments(relations):
    canvas, history, _elements, adapter, _specs, feature = relations
    req, preview = _prepare(relations, "canvas.create_relation", {
        "source": {"kind": "element", "id": "3"},
        "target": {"kind": "feature", "id": feature.id},
        "relation_type": "association"})
    changed = dict(req.input_payload)
    changed["target"] = {"kind": "feature", "id": "missing"}
    blocked = adapter.apply(ActionRequest(req.kind, changed,
                                          preview_token=preview.preview_token, confirmed=True),
                            relations[4][req.kind])
    assert blocked.error_code.endswith("preview_mismatch")
    assert not canvas.edges_map and history.stack.count() == 0
    req, preview = _prepare(relations, "canvas.create_relation", {
        "source": {"kind": "element", "id": "3"},
        "target": {"kind": "feature", "id": feature.id},
        "relation_type": "association"})
    result = _apply(relations, req, preview)
    assert result.status == ActionStatus.APPLIED
    edge_id = result.output_payload["edge_id"]
    assert canvas.edges_map[edge_id].edge_type is EdgeType.ASSOCIATION
    assert history.stack.count() == 1
    req, preview = _prepare(relations, "canvas.remove_relation", {"edge_id": edge_id})
    assert preview.preview_payload["before_relation"]["target"]["id"] == feature.id
    assert _apply(relations, req, preview).status == ActionStatus.APPLIED
    assert edge_id not in canvas.edges_map
    assert history.undo().ok and edge_id in canvas.edges_map


def test_owner_failure_rolls_back_and_consumes_token(relations, monkeypatch):
    canvas, history, _elements, adapter, _specs, _feature = relations
    req, preview = _prepare(relations, "canvas.create_relation", {
        "source": {"kind": "element", "id": "1"},
        "target": {"kind": "element", "id": "3"}, "relation_type": "hierarchy"})
    original = canvas._create_subject_relation_without_history
    def fail_after_write(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError("injected owner failure")
    monkeypatch.setattr(canvas, "_create_subject_relation_without_history", fail_after_write)
    blocked = _apply(relations, req, preview)
    assert blocked.status == ActionStatus.BLOCKED
    assert blocked.error_code.endswith("owner_rejected")
    assert not canvas.elements_cache["3"].parent_id
    assert not canvas.edges_map
    assert history.stack.count() == 0
    assert _apply(relations, req, preview).error_code.endswith("preview_expired")


def test_corrupt_owner_relation_rolls_back_and_wrong_source_is_rejected(relations, monkeypatch):
    canvas, history, _elements, adapter, specs, feature = relations
    canvas.elements_cache["3"].properties["geometry_source_revision"] = "another-source"
    req = ActionRequest("canvas.create_relation", {"expected_revision": _revision(relations),
        "source": {"kind": "element", "id": "1"},
        "target": {"kind": "element", "id": "3"}, "relation_type": "hierarchy"})
    blocked = adapter.preview(req, specs[req.kind])
    assert blocked.error_code.endswith("geometry_source_stale")
    canvas.elements_cache["3"].properties["geometry_source_revision"] = canvas.geometry_source_revision_token()

    feature.properties["geometry_source_revision"] = "another-source"
    req = ActionRequest("canvas.assign_feature_owner", {"expected_revision": _revision(relations),
        "feature_id": feature.id, "area_id": "1"})
    blocked = adapter.preview(req, specs[req.kind])
    assert blocked.error_code.endswith("geometry_source_stale")
    feature.properties["geometry_source_revision"] = canvas.geometry_source_revision_token()

    req, preview = _prepare(relations, "canvas.create_relation", {
        "source": {"kind": "element", "id": "1"},
        "target": {"kind": "element", "id": "3"}, "relation_type": "hierarchy"})
    original = canvas._create_subject_relation_without_history
    def corrupt_return(*args, **kwargs):
        edge = original(*args, **kwargs)
        edge.edge_type = EdgeType.ASSOCIATION
        return edge
    monkeypatch.setattr(canvas, "_create_subject_relation_without_history", corrupt_return)
    blocked = _apply(relations, req, preview)
    assert blocked.status == ActionStatus.BLOCKED
    assert blocked.error_code.endswith("owner_rejected")
    assert not canvas.edges_map and not canvas.elements_cache["3"].parent_id
    assert history.stack.count() == 0
