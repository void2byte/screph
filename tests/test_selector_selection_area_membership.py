from __future__ import annotations

from types import SimpleNamespace

import pytest

from screen_selector.selector.application.relation_service import RelationService
from screen_selector.selector.application.selection_area_service import (
    SelectionAreaService,
)
from screen_selector.selector.application.undo.canvas.gateway import (CanvasProjectMutationGateway)
from screen_selector.selector.application.undo.canvas.membership import (SelectionAreaMembershipProjectCommand)
from screen_selector.selector.application.undo.project_undo_service import (
    ProjectUndoService,
)
from screen_selector.selector.domain.features import (
    FeatureGeometry,
    FeatureKind,
    ImagePrimitiveFeature,
)
from screen_selector.selector.domain.geometry import (
    GeometryBounds,
    GeometryKind,
    GeometryV1,
)
from screen_selector.selector.domain.graph import GraphManager
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.domain.selection_area import (
    SelectionAreaMembershipPolicy,
    SelectionAreaPolicyError,
    mark_as_selection_area,
    selection_area_contains_element,
    selection_area_contains_feature,
    selection_area_membership_policy,
)


SOURCE_REVISION = "capture:unit@presentation:1"
SOURCE_SIZE = (640, 480)


@pytest.mark.parametrize("route", ("dataset_direct", "roi_result_to_dataset"))
def test_dataset_areas_require_manual_membership_and_survive_refresh(route):
    graph = GraphManager()
    area = _area("area")
    child = _element("dataset", 10, 10, 20, 20, properties={
        "learning_handoff": {"format": "screph.learning-canvas-handoff.v1", "route": route},
    })
    normal = _element("normal", 30, 30, 40, 40)
    _add(graph, area, child, normal)
    service = _service(graph)
    assert service.auto_parent_created_element(child.id) == ""
    assert service.auto_collect_contained_elements(area.id) == (normal.id,)
    assert child.parent_id is None
    assert child.id not in area.children_ids
    assert ("element", child.id, "dataset_area") in service.preview_area(area.id).exclusions
    assert any(item["id"] == child.id for item in service.manual_attach_candidates(area.id))
    assert service.attach_to_area(area_id=area.id, subject_id=child.id)
    before = dict(graph.edge_objects)
    service.apply_membership_preview(service.preview_area(area.id))
    assert child.parent_id == area.id
    assert graph.edge_objects == before


class _Settings:
    def get_setting(self, _key, default=None, **_kwargs):
        return default


def _element(
    element_id: str,
    x1: int,
    y1: int,
    x2: int,
    y2: int,
    *,
    source_revision: str = SOURCE_REVISION,
    coordinate_space: str = "screenshot_raw_px",
    source_size: tuple[int, int] | None = SOURCE_SIZE,
    properties: dict | None = None,
) -> ScreenElement:
    payload = dict(properties or {})
    if source_revision:
        payload["geometry_source_revision"] = source_revision
    if coordinate_space != "screenshot_raw_px":
        payload["geometry_coordinate_space"] = coordinate_space
    if source_size is not None:
        payload["geometry_source_size_px"] = {
            "w": source_size[0],
            "h": source_size[1],
        }
    return ScreenElement(
        x1,
        y1,
        x2,
        y2,
        id=element_id,
        uuid_val=f"uuid-{element_id}",
        properties=payload,
    )


def _area(
    area_id: str,
    x1: int = 0,
    y1: int = 0,
    x2: int = 100,
    y2: int = 100,
    **kwargs,
) -> ScreenElement:
    return mark_as_selection_area(
        _element(area_id, x1, y1, x2, y2, **kwargs)
    )


def _feature(
    feature_id: str,
    x: int,
    y: int,
    w: int,
    h: int,
    *,
    source_revision: str = SOURCE_REVISION,
    coordinate_space: str = "screenshot_raw_px",
    source_size: tuple[int, int] | None = SOURCE_SIZE,
    properties: dict | None = None,
) -> ImagePrimitiveFeature:
    return ImagePrimitiveFeature(
        id=feature_id,
        kind=FeatureKind.REGION,
        geometry=FeatureGeometry(
            type="rect",
            bbox={"x": x, "y": y, "w": w, "h": h},
            coordinate_space=coordinate_space,
            source_revision=source_revision,
            source_size=source_size,
        ),
        properties=dict(properties or {}),
    )


def _service(
    graph: GraphManager,
    features: dict[str, ImagePrimitiveFeature] | None = None,
    *,
    mutation_guard=None,
) -> SelectionAreaService:
    return SelectionAreaService(
        graph_manager=graph,
        elements_map=graph.elements,
        features_map=features or {},
        feature_profile_owner=SimpleNamespace(settings_manager=_Settings()),
        mutation_guard=mutation_guard or (lambda *_args, **_kwargs: True),
    )


def _add(graph: GraphManager, *elements: ScreenElement) -> None:
    for element in elements:
        graph.add_element(element)


def _attach_auto(
    graph: GraphManager,
    parent_id: str,
    child_id: str,
    *,
    features: dict[str, ImagePrimitiveFeature] | None = None,
) -> None:
    edge = RelationService(
        graph_manager=graph,
        elements_map=graph.elements,
        features_map=features or {},
        allow_unguarded_mutation=True,
    ).establish_hierarchy(
        parent_id,
        child_id,
        properties={"source": "selection_area_auto_collect"},
    )
    assert edge is not None


def test_selection_area_policy_is_strict_and_persisted_per_area():
    area = _area("area")
    policy = selection_area_membership_policy(area)

    assert policy == SelectionAreaMembershipPolicy(
        collect_elements=True,
        collect_features=True,
        route_to_nearest_area=True,
        route_features_to_nearest_child=False,
        allow_nested_areas=True,
    )

    del area.properties["selection_area"]
    with pytest.raises(SelectionAreaPolicyError) as error:
        selection_area_membership_policy(area)
    assert error.value.code == "policy_missing"


def test_selection_area_invalid_policy_blocks_preview_without_mutation():
    graph = GraphManager()
    area = _area("area")
    child = _element("child", 10, 10, 20, 20)
    _add(graph, area, child)
    area.properties["selection_area"]["membership"]["contains_mode"] = "full_bbox"

    preview = _service(graph).preview_area(area.id)

    assert preview.blocking_issues == (
        ("area", area.id, "contains_mode_unsupported"),
    )
    assert child.parent_id is None
    assert graph.edge_objects == {}


@pytest.mark.parametrize(
    ("candidate_kwargs", "issue_code"),
    [
        ({"source_revision": ""}, "geometry_lineage_missing"),
        ({"source_revision": "capture:other"}, "geometry_lineage_mismatch"),
        ({"coordinate_space": "canvas_logical_px"}, "geometry_coordinate_space_mismatch"),
        ({"source_size": (320, 240)}, "geometry_presentation_mismatch"),
    ],
)
def test_exact_membership_requires_matching_source_and_presentation_lineage(
    candidate_kwargs,
    issue_code,
):
    area = _area("area")
    candidate = _element("candidate", 10, 10, 20, 20, **candidate_kwargs)

    with pytest.raises(SelectionAreaPolicyError) as error:
        selection_area_contains_element(area, candidate)

    assert error.value.code == issue_code


def test_exact_concave_polygon_rejects_bbox_false_positive():
    area = _area("area")
    area.geometry_v1 = GeometryV1(
        GeometryKind.POLYGON,
        points=(
            (0, 0),
            (100, 0),
            (100, 30),
            (30, 30),
            (30, 70),
            (100, 70),
            (100, 100),
            (0, 100),
        ),
        closed=True,
        source_revision=SOURCE_REVISION,
        source_size=SOURCE_SIZE,
    )
    crossing_notch = _element("candidate", 20, 40, 40, 60)
    contained = _element("inside", 5, 40, 20, 60)

    assert selection_area_contains_element(area, crossing_notch) is False
    assert selection_area_contains_element(area, contained) is True


def test_polyline_membership_requires_explicit_stroke_and_contains_the_footprint():
    area = _area("area")
    feature = ImagePrimitiveFeature(
        id="path",
        kind=FeatureKind.REGION,
        geometry=FeatureGeometry(
            type="path",
            points=[(10, 50), (99, 50)],
            bbox={"x": 10, "y": 50, "w": 89, "h": 0},
            source_revision=SOURCE_REVISION,
            source_size=SOURCE_SIZE,
            closed=False,
        ),
    )

    with pytest.raises(SelectionAreaPolicyError) as error:
        selection_area_contains_feature(area, feature)
    assert error.value.code == "polyline_stroke_width_missing"

    feature.properties["geometry_stroke_width_px"] = 4.0
    assert selection_area_contains_feature(area, feature) is False

    feature.geometry.points[-1] = (95, 50)
    feature.geometry.bbox["w"] = 85
    assert selection_area_contains_feature(area, feature) is True


def test_open_path_cannot_become_structural_area():
    element = _element("path", 0, 0, 20, 20)
    element.geometry_v1 = GeometryV1(
        GeometryKind.POLYLINE,
        points=((0, 0), (20, 20)),
        closed=False,
        source_revision=SOURCE_REVISION,
        source_size=SOURCE_SIZE,
    )

    with pytest.raises(ValueError, match="Open path"):
        mark_as_selection_area(element)


def test_persisted_open_path_area_blocks_preview_even_without_subjects():
    graph = GraphManager()
    area = _area("area")
    area.geometry_v1 = GeometryV1(
        GeometryKind.POLYLINE,
        points=((0, 0), (20, 20)),
        closed=False,
        source_revision=SOURCE_REVISION,
        source_size=SOURCE_SIZE,
    )
    _add(graph, area)

    preview = _service(graph).preview_area(area.id)

    assert preview.blocking_issues == (
        ("area", area.id, "area_open_path_unsupported"),
    )


def test_preview_is_read_only_and_apply_commits_elements_features_and_invalidations():
    graph = GraphManager()
    area = _area("area")
    child = _element("child", 10, 10, 20, 20)
    feature = _feature("feature", 30, 30, 10, 10)
    _add(graph, area, child)
    service = _service(graph, {feature.id: feature})

    preview = service.preview_area(area.id, reason="unit")

    assert preview.additions == (
        ("element", child.id, "", area.id),
        ("feature", feature.id, "", area.id),
    )
    assert preview.invalidations == ("tree", "module_export", "agent_handoff")
    assert preview.metrics.area_count == 1
    assert preview.metrics.source_subject_count == 2
    assert preview.metrics.broad_phase_candidate_count == 2
    assert preview.metrics.exact_predicate_count == 2
    assert preview.metrics.planned_mutation_count == 2
    assert preview.metrics.estimated_history_bytes == 2048
    assert child.parent_id is None
    assert feature.owner_element_id == ""

    report = service.apply_membership_preview(preview)

    assert report.attached_element_ids == [child.id]
    assert report.attached_feature_ids == [feature.id]
    assert child.parent_id == area.id
    assert feature.owner_element_id == area.id
    assert feature.properties["owner_assignment"] == "auto"
    assert report.metrics.mutation_count == 2
    assert report.metrics.preflight_ms >= 0.0
    assert report.metrics.apply_ms >= 0.0
    assert report.metrics.estimated_history_bytes == 2048
    hierarchy = next(iter(graph.edge_objects.values()))
    assert hierarchy.properties["source"] == "selection_area_auto_collect"


def test_membership_apply_records_one_bounded_project_command_and_round_trips():
    graph = GraphManager()
    area = _area("area")
    child = _element("child", 10, 10, 20, 20)
    feature = _feature("feature", 30, 30, 10, 10)
    _add(graph, area, child)
    features = {feature.id: feature}
    membership = _service(graph, features)
    preview = membership.preview_area(area.id)
    canvas = SimpleNamespace(
        graph_manager=graph,
        elements_cache=graph.elements,
        features_cache=features,
        edges_map=graph.edge_objects,
        update_view=lambda: None,
    )
    history = ProjectUndoService(project_generation=7)
    gateway = CanvasProjectMutationGateway(canvas, history)
    boundary = gateway.begin_selection_area_membership(preview)

    membership.apply_membership_preview(preview)
    assert gateway.record_selection_area_membership_applied(
        boundary,
        label="Membership Apply",
    )

    assert history.stack.count() == 1
    command = history.stack.command(0)
    assert isinstance(command, SelectionAreaMembershipProjectCommand)
    assert command.metadata.estimated_bytes < 10_000
    assert child.parent_id == area.id
    assert feature.owner_element_id == area.id

    assert history.undo().ok
    assert child.parent_id is None
    assert area.children_ids == []
    assert feature.owner_element_id == ""
    assert graph.edge_objects == {}

    assert history.redo().ok
    assert child.parent_id == area.id
    assert area.children_ids == [child.id]
    assert feature.owner_element_id == area.id
    assert len(graph.edge_objects) == 1


def test_membership_history_jump_projects_overlapping_areas_and_geometry():
    from screen_selector.selector.application.geometry_edit_session import ElementGeometrySnapshot

    graph = GraphManager()
    first = _area("first", 0, 0, 100, 100)
    second = _area("second", 200, 0, 300, 100)
    child = _element("child", 10, 10, 20, 20)
    _add(graph, first, second, child)
    membership = _service(graph)
    canvas = SimpleNamespace(
        graph_manager=graph, elements_cache=graph.elements,
        features_cache={}, edges_map=graph.edge_objects, update_view=lambda: None,
    )
    history = ProjectUndoService(project_generation=1)
    gateway = CanvasProjectMutationGateway(canvas, history)

    def apply(area_id):
        preview = membership.preview_area(area_id)
        boundary = gateway.begin_selection_area_membership(preview)
        membership.apply_membership_preview(preview)
        assert gateway.record_selection_area_membership_applied(boundary, label="Membership")

    apply(first.id)
    before = ElementGeometrySnapshot.capture(child)
    child.x1, child.x2 = 210, 220
    child.geometry_revision += 1
    after = ElementGeometrySnapshot.capture(child)
    gateway.record_geometry_applied({child.id: before}, {child.id: after}, label="Move")
    apply(second.id)
    assert child.parent_id == second.id

    assert history.move_to(0).ok
    assert child.parent_id is None
    assert child.x1 == 10
    assert first.children_ids == second.children_ids == []
    assert history.move_to(3).ok
    assert child.parent_id == second.id and child.x1 == 210
    assert first.children_ids == [] and second.children_ids == [child.id]


def test_preview_reports_removal_reparent_and_manual_exclusion():
    graph = GraphManager()
    target = _area("target", 0, 0, 100, 100)
    old = _area("old", 150, 0, 250, 100)
    removable = _element("removable", 120, 10, 130, 20)
    reparented = _element("reparented", 10, 10, 20, 20)
    manual = _element("manual", 120, 30, 130, 40)
    _add(graph, target, old, removable, reparented, manual)
    _attach_auto(graph, target.id, removable.id)
    _attach_auto(graph, old.id, reparented.id)
    manual_edge = RelationService(
        graph_manager=graph,
        elements_map=graph.elements,
        allow_unguarded_mutation=True,
    ).establish_hierarchy(
        target.id,
        manual.id,
        properties={"source": "selection_area_manual_attach"},
    )
    assert manual_edge is not None

    preview = _service(graph).preview_area(target.id)

    assert ("element", removable.id, target.id, "") in preview.removals
    assert ("element", reparented.id, old.id, target.id) in preview.reparents
    assert ("element", manual.id, "manual_parent") in preview.exclusions


def test_nested_area_preview_builds_and_applies_one_final_graph_plan():
    graph = GraphManager()
    outer = _area("outer", 0, 0, 200, 200)
    inner = _area("inner", 20, 20, 100, 100)
    child = _element("child", 30, 30, 40, 40)
    _add(graph, outer, inner, child)
    service = _service(graph)

    preview = service.preview_area(outer.id)

    assert preview.element_changes == (
        (inner.id, "", outer.id),
        (child.id, "", inner.id),
    )
    service.apply_membership_preview(preview)
    assert inner.parent_id == outer.id
    assert child.parent_id == inner.id


def test_created_container_automatically_collects_fully_contained_elements():
    graph = GraphManager()
    area = _area("area", 0, 0, 100, 100)
    contained = _element("contained", 10, 10, 30, 30)
    crossing = _element("crossing", 90, 90, 120, 120)
    _add(graph, area, contained, crossing)

    attached = _service(graph).auto_collect_contained_elements(
        area.id,
        reason="unit_created_area",
    )

    assert attached == (contained.id,)
    assert contained.parent_id == area.id
    assert crossing.parent_id is None
    hierarchy = next(iter(graph.edge_objects.values()))
    assert hierarchy.properties["source"] == "selection_area_auto_collect"


def test_created_element_automatically_uses_nearest_containing_area():
    graph = GraphManager()
    outer = _area("outer", 0, 0, 200, 200)
    inner = _area("inner", 20, 20, 100, 100)
    child = _element("child", 30, 30, 40, 40)
    _add(graph, outer, inner, child)

    parent_id = _service(graph).auto_parent_created_element(
        child.id,
        reason="unit_created_element",
    )

    assert parent_id == inner.id
    assert child.parent_id == inner.id
    assert child.id in inner.children_ids
    assert child.id not in outer.children_ids


def test_feature_child_routing_uses_the_frozen_final_membership_graph():
    graph = GraphManager()
    area = _area("area", 0, 0, 100, 100)
    area.properties["selection_area"]["membership"][
        "route_features_to_nearest_child"
    ] = True
    child = _element("child", 10, 10, 80, 80)
    feature = _feature("feature", 20, 20, 10, 10)
    _add(graph, area, child)
    service = _service(graph, {feature.id: feature})

    preview = service.preview_area(area.id)

    assert preview.element_changes == ((child.id, "", area.id),)
    assert preview.feature_changes == ((feature.id, "", child.id),)
    assert preview.metrics.broad_phase_candidate_count == 3
    assert preview.metrics.exact_predicate_count == 3
    service.apply_membership_preview(preview)
    assert child.parent_id == area.id
    assert feature.owner_element_id == child.id


def test_preview_exposes_final_graph_cycle_as_a_blocking_conflict():
    graph = GraphManager()
    outer = _area("outer", 0, 0, 100, 100)
    inner = _area("inner", 10, 10, 90, 90)
    _add(graph, outer, inner)
    existing = RelationService(
        graph_manager=graph,
        elements_map=graph.elements,
        allow_unguarded_mutation=True,
    ).establish_hierarchy(
        inner.id,
        outer.id,
        properties={"source": "selection_area_auto_collect"},
    )
    assert existing is not None

    preview = _service(graph).preview_area(outer.id)

    assert ("plan", outer.id, "hierarchy_cycle") in preview.blocking_issues
    assert preview.can_apply is False
    assert inner.parent_id is None
    assert outer.parent_id == inner.id


def test_stale_preview_is_rejected_before_mutation():
    graph = GraphManager()
    area = _area("area")
    child = _element("child", 10, 10, 20, 20)
    _add(graph, area, child)
    service = _service(graph)
    preview = service.preview_area(area.id)
    child.geometry_v1 = child.geometry_v1.translated(2, 0)

    with pytest.raises(RuntimeError, match="stale"):
        service.apply_membership_preview(preview)

    assert child.parent_id is None
    assert graph.edge_objects == {}


def test_atomic_apply_rolls_back_hierarchy_when_feature_write_fails():
    graph = GraphManager()
    area = _area("area")
    child = _element("child", 10, 10, 20, 20)
    feature = _feature("feature", 30, 30, 10, 10)
    _add(graph, area, child)
    service = _service(graph, {feature.id: feature})
    preview = service.preview_area(area.id)

    def fail_touch():
        raise RuntimeError("feature write failed")

    feature.touch = fail_touch
    with pytest.raises(RuntimeError, match="feature write failed"):
        service.apply_membership_preview(preview)

    assert child.parent_id is None
    assert area.children_ids == []
    assert feature.owner_element_id == ""
    assert graph.edge_objects == {}


def test_geometry_changes_only_mark_membership_stale():
    graph = GraphManager()
    area = _area("area")
    child = _element("child", 10, 10, 20, 20)
    _add(graph, area, child)
    service = _service(graph)

    affected = service.mark_membership_stale_for_element(child.id, reason="move")

    assert affected == (area.id,)
    assert service.stale_area_ids == (area.id,)
    assert child.parent_id is None
    assert graph.edge_objects == {}


def test_area_creation_requires_explicit_geometry_context_and_does_not_auto_apply():
    graph = GraphManager()
    service = _service(graph)

    with pytest.raises(ValueError, match="coordinate_space and source_revision"):
        service.create_area_from_bbox(
            {"x": 1, "y": 2, "w": 30, "h": 40},
            coordinate_space="",
            source_revision="",
        )

    area = service.create_area_from_bbox(
        {"x": 1, "y": 2, "w": 30, "h": 40},
        coordinate_space="screenshot_raw_px",
        source_revision=SOURCE_REVISION,
    )
    assert area.id in graph.elements
    assert area.properties["geometry_source_revision"] == SOURCE_REVISION
    assert service.stale_area_ids == (area.id,)


def test_create_area_around_subjects_rejects_mixed_lineage():
    graph = GraphManager()
    first = _element("first", 10, 10, 20, 20)
    second = _element(
        "second",
        30,
        30,
        40,
        40,
        source_revision="capture:other",
    )
    _add(graph, first, second)

    with pytest.raises(ValueError, match="one coordinate/source context"):
        _service(graph).create_area_around_subjects(
            element_ids=[first.id, second.id]
        )


def test_manual_membership_is_never_removed_by_spatial_preview():
    graph = GraphManager()
    area = _area("area")
    child = _element("child", 120, 120, 130, 130)
    feature = _feature(
        "feature",
        120,
        120,
        10,
        10,
        properties={"owner_assignment": "manual"},
    )
    _add(graph, area, child)
    feature.owner_element_id = area.id
    edge = RelationService(
        graph_manager=graph,
        elements_map=graph.elements,
        allow_unguarded_mutation=True,
    ).establish_hierarchy(
        area.id,
        child.id,
        properties={"source": "selection_area_manual_attach"},
    )
    assert edge is not None

    preview = _service(graph, {feature.id: feature}).preview_area(area.id)

    assert ("element", child.id, "manual_parent") in preview.exclusions
    assert ("feature", feature.id, "manual_owner") in preview.exclusions
    assert preview.has_changes is False


def test_loaded_membership_validation_is_read_only():
    graph = GraphManager()
    area = _area("area")
    child = _element("child", 120, 120, 130, 130)
    _add(graph, area, child)
    area.children_ids = [child.id]
    child.parent_id = area.id

    issues = _service(graph).validate_loaded_membership()

    assert {
        "area_id": area.id,
        "subject_kind": "element",
        "subject_id": child.id,
        "reason": "persisted_child_outside_area",
    } in issues
    assert child.parent_id == area.id
    assert area.children_ids == [child.id]
