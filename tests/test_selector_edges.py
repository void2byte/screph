from __future__ import annotations

from types import SimpleNamespace

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication

from screen_selector.selector.application.relation_service import RelationService
from screen_selector.selector.application.selector_mode_settings import (
    SELECTOR_APP_MODE_KEY,
)
from screen_selector.selector.domain.features import (
    FeatureGeometry,
    FeatureKind,
    ImagePrimitiveFeature,
)
from screen_selector.selector.domain.graph import GraphManager
from screen_selector.selector.domain.models import (
    Edge,
    EdgeEndpoint,
    EdgeType,
    ScreenElement,
)
from screen_selector.selector.domain.relation_types import (
    RELATION_TYPE_SPECS,
    relation_type_spec,
    relation_type_specs_for_endpoints,
)
from screen_selector.selector.domain.selection_subject import (
    SelectionSubject,
    SelectionSubjectKind,
)
from screen_selector.selector.persistence.project_domain_payload_loader import (
    ProjectDomainLoadReport,
    ProjectDomainPayloadLoader,
)
from screen_selector.selector.persistence.serializers import edge_from_dict, edge_to_dict
from screen_selector.selector.ui.canvas.relations.controller import (EdgeController)
from screen_selector.selector.ui.canvas.rendering.edge_layout import (EdgeLayoutEngine)
from screen_selector.selector.ui.canvas.rendering.edge_renderer_view import (EdgeRendererView)
from screen_selector.selector.ui.info_panel.views.edge_properties_widget import (
    EdgePropertiesWidget,
)
from screen_selector.selector.ui.relation_creation_dialog import (
    RelationCreationDialog,
)
from screen_selector.shared.enums import InteractionMode


_APP = QApplication.instance() or QApplication([])


def _graph_with_two_elements() -> GraphManager:
    graph = GraphManager()
    graph.add_element(ScreenElement(0, 0, 10, 10, id="1", uuid_val="u1"))
    graph.add_element(ScreenElement(20, 0, 30, 10, id="2", uuid_val="u2"))
    return graph


def _service(
    graph: GraphManager,
    *,
    features: dict[str, ImagePrimitiveFeature] | None = None,
    guard=None,
    profile_owner=None,
) -> RelationService:
    return RelationService(
        graph_manager=graph,
        elements_map=graph.elements,
        features_map=features or {},
        mutation_guard=guard,
        allow_unguarded_mutation=guard is None,
        feature_profile_owner=profile_owner,
    )


class _SettingsManager:
    def __init__(self, mode: str):
        self.mode = mode

    def get_setting(self, key, default=None, expected_type=None):
        value = self.mode if key == SELECTOR_APP_MODE_KEY else default
        return expected_type(value) if expected_type is not None else value


def test_relation_vocabulary_distinguishes_dataset_model_from_manual_tools():
    specs = RELATION_TYPE_SPECS

    assert {spec.edge_type for spec in specs} == {
        EdgeType.HIERARCHY,
        EdgeType.ASSOCIATION,
        EdgeType.DATASET_MODEL,
    }
    assert {item.value for item in EdgeType} == {"hierarchy", "association", "dataset_model"}
    assert not relation_type_spec(EdgeType.DATASET_MODEL).projects_hierarchy
    assert not relation_type_spec(EdgeType.DATASET_MODEL).manual_tool
    assert InteractionMode.RELATION.value == "relation"
    hierarchy = relation_type_spec(EdgeType.HIERARCHY)
    association = relation_type_spec(EdgeType.ASSOCIATION)
    assert hierarchy.ownership == "user_or_selection_area_service"
    assert association.persistence == "canonical_project"
    assert hierarchy.unique_per_directed_pair is True


def test_relation_type_specs_are_the_endpoint_authority():
    element_feature = relation_type_specs_for_endpoints(
        SelectionSubjectKind.ELEMENT,
        SelectionSubjectKind.FEATURE,
    )

    assert {spec.edge_type for spec in element_feature} == {EdgeType.ASSOCIATION}
    assert relation_type_spec(EdgeType.HIERARCHY).allows(
        SelectionSubjectKind.ELEMENT,
        SelectionSubjectKind.ELEMENT,
    )


def test_graph_storage_keeps_the_two_typed_relations_without_reinterpretation():
    graph = _graph_with_two_elements()
    association = graph.add_edge(
        EdgeEndpoint.element("1"),
        EdgeEndpoint.element("2"),
        edge_type=EdgeType.ASSOCIATION,
        edge_id="association",
    )
    hierarchy = graph.add_edge(
        EdgeEndpoint.element("1"),
        EdgeEndpoint.element("2"),
        edge_type=EdgeType.HIERARCHY,
        edge_id="hierarchy",
    )

    assert association.edge_type is EdgeType.ASSOCIATION
    assert hierarchy.edge_type is EdgeType.HIERARCHY
    assert set(graph.edge_objects) == {"association", "hierarchy"}

    duplicate = graph.add_edge(
        EdgeEndpoint.element("1"),
        EdgeEndpoint.element("2"),
        edge_type=EdgeType.ASSOCIATION,
        edge_id="association",
        description="must not upsert",
    )
    assert duplicate is None
    assert graph.edge_objects["association"].description == ""


def test_create_duplicate_is_typed_already_exists_and_never_upserts():
    graph = _graph_with_two_elements()
    service = _service(graph)
    first = service.create_edge(
        EdgeEndpoint.element("1"),
        EdgeEndpoint.element("2"),
        edge_type=EdgeType.ASSOCIATION,
        edge_id="first",
        description="original",
        properties={"owner": "original"},
    )

    preflight = service.preflight_create_edge(
        EdgeEndpoint.element("1"),
        EdgeEndpoint.element("2"),
        edge_type=EdgeType.ASSOCIATION,
        edge_id="second",
    )
    second = service.create_edge(
        EdgeEndpoint.element("1"),
        EdgeEndpoint.element("2"),
        edge_type=EdgeType.ASSOCIATION,
        edge_id="second",
        description="replacement",
        properties={"owner": "replacement"},
    )

    assert first is not None
    assert preflight.code == "already_exists"
    assert second is None
    assert graph.edge_objects["first"].description == "original"
    assert graph.edge_objects["first"].properties == {"owner": "original"}


def test_relation_preflight_revision_fences_hover_and_commit():
    graph = _graph_with_two_elements()
    service = _service(graph)
    revision = service.revision
    graph.add_element(ScreenElement(40, 0, 50, 10, id="3", uuid_val="u3"))

    preflight = service.preflight_create_edge(
        EdgeEndpoint.element("1"),
        EdgeEndpoint.element("2"),
        expected_revision=revision,
    )

    assert preflight.code == "stale_revision"
    assert graph.edge_objects == {}


def test_association_and_hierarchy_can_coexist_for_one_directed_pair():
    graph = _graph_with_two_elements()
    service = _service(graph)

    hierarchy = service.establish_hierarchy("1", "2", edge_id="hierarchy")
    association = service.create_edge(
        EdgeEndpoint.element("1"),
        EdgeEndpoint.element("2"),
        edge_type=EdgeType.ASSOCIATION,
        edge_id="association",
    )

    assert hierarchy is not None
    assert association is not None
    assert graph.elements["2"].parent_id == "1"
    assert set(graph.edge_objects) == {"hierarchy", "association"}


def test_hierarchy_reparent_preflight_exposes_detach_and_commit_is_atomic():
    graph = GraphManager()
    for index, x in enumerate((0, 30, 60), start=1):
        graph.add_element(
            ScreenElement(x, 0, x + 10, 10, id=str(index), uuid_val=f"u{index}")
        )
    service = _service(graph)
    old_edge = service.establish_hierarchy("1", "3", edge_id="old")

    preflight = service.preflight_create_edge(
        EdgeEndpoint.element("2"),
        EdgeEndpoint.element("3"),
        edge_type=EdgeType.HIERARCHY,
        edge_id="new",
    )
    new_edge = service.establish_hierarchy("2", "3", edge_id="new")

    assert old_edge is not None
    assert preflight.ok
    assert preflight.detach_edge_ids == ("old",)
    assert new_edge is not None
    assert graph.elements["3"].parent_id == "2"
    assert graph.elements["1"].children_ids == []
    assert graph.elements["2"].children_ids == ["3"]
    assert set(graph.edge_objects) == {"new"}


def test_failed_reparent_restores_old_edge_and_hierarchy_indexes():
    graph = GraphManager()
    for index, x in enumerate((0, 30, 60), start=1):
        graph.add_element(
            ScreenElement(x, 0, x + 10, 10, id=str(index), uuid_val=f"u{index}")
        )
    service = _service(graph)
    assert service.establish_hierarchy("1", "3", edge_id="old") is not None
    add_edge = graph.add_edge
    graph.add_edge = lambda *args, **kwargs: None
    try:
        assert service.establish_hierarchy("2", "3", edge_id="new") is None
    finally:
        graph.add_edge = add_edge

    assert graph.elements["3"].parent_id == "1"
    assert graph.elements["1"].children_ids == ["3"]
    assert graph.elements["2"].children_ids == []
    assert set(graph.edge_objects) == {"old"}


def test_hierarchy_cycle_is_rejected_before_mutation():
    graph = GraphManager()
    for index, x in enumerate((0, 30, 60), start=1):
        graph.add_element(
            ScreenElement(x, 0, x + 10, 10, id=str(index), uuid_val=f"u{index}")
        )
    service = _service(graph)
    assert service.establish_hierarchy("1", "2") is not None
    assert service.establish_hierarchy("2", "3") is not None

    preflight = service.preflight_create_edge(
        EdgeEndpoint.element("3"),
        EdgeEndpoint.element("1"),
        edge_type=EdgeType.HIERARCHY,
    )

    assert preflight.code == "cycle"
    assert graph.elements["1"].parent_id is None
    assert graph.elements["2"].parent_id == "1"
    assert graph.elements["3"].parent_id == "2"


def test_relation_rollback_after_storage_write_preserves_unrelated_payload(monkeypatch):
    graph = _graph_with_two_elements()
    graph.add_element(ScreenElement(40, 0, 50, 10, id="3", uuid_val="u3"))
    service = _service(graph)
    untouched = service.create_edge(EdgeEndpoint.element("1"), EdgeEndpoint.element("2"),
                                    edge_id="unrelated", properties={"receipt": {"data": [1, 2, 3]}})
    assert service.establish_hierarchy("1", "3", edge_id="old")
    add_edge = graph.add_edge
    def failing_write(**kwargs):
        add_edge(**kwargs)
        raise RuntimeError("storage failed after write")
    monkeypatch.setattr(graph, "add_edge", failing_write)
    assert service.establish_hierarchy("2", "3") is None
    assert set(graph.edge_objects) == {"unrelated", "old"}
    assert graph.edge_objects["unrelated"] is untouched
    assert graph.elements["3"].parent_id == "1"
    assert graph.elements["2"].children_ids == []
    assert graph.graph.has_edge("1", "3")
    assert not graph.graph.has_edge("2", "3")


def test_reverse_hierarchy_preflight_detaches_old_direction_atomically():
    graph = _graph_with_two_elements()
    service = _service(graph)
    old = service.establish_hierarchy("1", "2", edge_id="old")

    plan = service.preflight_create_edge(
        EdgeEndpoint.element("2"),
        EdgeEndpoint.element("1"),
        edge_type=EdgeType.HIERARCHY,
        edge_id="reversed",
    )
    reversed_edge = service.establish_hierarchy(
        "2",
        "1",
        edge_id="reversed",
    )

    assert old is not None
    assert plan.ok
    assert plan.detach_edge_ids == ("old",)
    assert reversed_edge is not None
    assert graph.elements["1"].parent_id == "2"
    assert graph.elements["2"].parent_id is None
    assert graph.elements["2"].children_ids == ["1"]
    assert set(graph.edge_objects) == {"reversed"}


def test_hierarchy_batch_checks_one_final_graph_and_applies_topologically():
    graph = GraphManager()
    for index, x in enumerate((0, 30, 60), start=1):
        graph.add_element(
            ScreenElement(x, 0, x + 10, 10, id=str(index), uuid_val=f"u{index}")
        )
    service = _service(graph)
    plan = service.preflight_hierarchy_changes(
        (("2", "", "1"), ("3", "", "2")),
        expected_revision=service.revision,
    )

    created = service.apply_hierarchy_changes(plan)

    assert plan.ok
    assert created is not None
    assert graph.elements["2"].parent_id == "1"
    assert graph.elements["3"].parent_id == "2"

    cycle = service.preflight_hierarchy_changes(
        (("1", "", "3"),),
        expected_revision=service.revision,
    )
    assert cycle.code == "cycle"


def test_relation_type_transition_detaches_and_attaches_atomically():
    graph = _graph_with_two_elements()
    service = _service(graph)
    association = service.create_edge(
        EdgeEndpoint.element("1"),
        EdgeEndpoint.element("2"),
        edge_type=EdgeType.ASSOCIATION,
        edge_id="transition",
    )

    hierarchy_plan = service.preflight_set_edge_type(
        association.id,
        EdgeType.HIERARCHY,
        expected_revision=service.revision,
    )
    hierarchy = service.set_edge_type(association.id, EdgeType.HIERARCHY)
    restored = service.set_edge_type(hierarchy.id, EdgeType.ASSOCIATION)

    assert hierarchy_plan.ok
    assert hierarchy_plan.detach_edge_ids == ("transition",)
    assert hierarchy.edge_type is EdgeType.HIERARCHY
    assert restored.edge_type is EdgeType.ASSOCIATION
    assert restored.id == "transition"
    assert graph.elements["2"].parent_id is None
    assert graph.elements["1"].children_ids == []


def test_repoint_preflight_rejects_duplicate_and_keeps_both_edges():
    graph = _graph_with_two_elements()
    feature = ImagePrimitiveFeature(kind=FeatureKind.PIXEL, id="feature")
    features = {feature.id: feature}
    service = _service(graph, features=features)
    first = service.create_edge(
        EdgeEndpoint.element("1"),
        EdgeEndpoint.feature(feature.id),
        edge_id="first",
    )
    second = service.create_edge(
        EdgeEndpoint.element("2"),
        EdgeEndpoint.feature(feature.id),
        edge_id="second",
    )

    plan = service.preflight_repoint_edge_endpoint(
        second.id,
        "source",
        EdgeEndpoint.element("1"),
    )
    result = service.repoint_edge_endpoint(
        second.id,
        "source",
        EdgeEndpoint.element("1"),
    )

    assert first is not None and second is not None
    assert plan.code == "already_exists"
    assert result is None
    assert graph.edge_objects["second"].source == EdgeEndpoint.element("2")


def test_repoint_hierarchy_target_updates_all_indexes():
    graph = GraphManager()
    for index, x in enumerate((0, 30, 60), start=1):
        graph.add_element(
            ScreenElement(x, 0, x + 10, 10, id=str(index), uuid_val=f"u{index}")
        )
    service = _service(graph)
    edge = service.establish_hierarchy("1", "2", edge_id="hierarchy")

    repointed = service.repoint_edge_endpoint(
        edge.id,
        "target",
        EdgeEndpoint.element("3"),
    )

    assert repointed is not None
    assert repointed.id == edge.id
    assert graph.elements["2"].parent_id is None
    assert graph.elements["3"].parent_id == "1"
    assert graph.elements["1"].children_ids == ["3"]
    assert not graph.graph.has_edge("1", "2")
    assert graph.graph.has_edge("1", "3")


def test_mutation_guard_fails_closed_and_preflight_reports_the_reason():
    graph = _graph_with_two_elements()
    service = _service(graph, guard=lambda *_args, **_kwargs: False)

    plan = service.preflight_create_edge(
        EdgeEndpoint.element("1"),
        EdgeEndpoint.element("2"),
    )
    created = service.create_edge(
        EdgeEndpoint.element("1"),
        EdgeEndpoint.element("2"),
    )

    assert plan.code == "mutation_blocked"
    assert created is None
    assert graph.edge_objects == {}


def test_feature_endpoint_capability_is_checked_by_shared_preflight():
    graph = _graph_with_two_elements()
    feature = ImagePrimitiveFeature(kind=FeatureKind.PIXEL, id="feature")
    features = {feature.id: feature}
    settings = _SettingsManager("industrial")
    service = _service(
        graph,
        features=features,
        profile_owner=SimpleNamespace(settings_manager=settings),
    )

    blocked = service.preflight_create_edge(
        EdgeEndpoint.element("1"),
        EdgeEndpoint.feature(feature.id),
    )
    settings.mode = "gui_automation"
    allowed = service.preflight_create_edge(
        EdgeEndpoint.element("1"),
        EdgeEndpoint.feature(feature.id),
    )

    assert blocked.code == "capability_disabled"
    assert allowed.ok


def test_edge_serializer_requires_typed_endpoints_and_edge_type():
    edge = edge_from_dict(
        {
            "id": "typed",
            "source": {"kind": "element", "id": "1"},
            "target": {"kind": "feature", "id": "feature"},
            "edge_type": "association",
        }
    )

    assert edge_to_dict(edge) == {
        "id": "typed",
        "source": {"kind": "element", "id": "1"},
        "target": {"kind": "feature", "id": "feature"},
        "edge_type": "association",
        "description": "",
    }

    try:
        edge_from_dict(
            {"source_element_id": "1", "target_element_id": "2", "edge_type": "association"}
        )
    except ValueError as exc:
        assert "Legacy edge endpoints" in str(exc)
    else:
        raise AssertionError("Legacy edge endpoints must be rejected.")

    try:
        edge_from_dict(
            {
                "source": {"kind": "element", "id": "1"},
                "target": {"kind": "element", "id": "2"},
            }
        )
    except KeyError as exc:
        assert exc.args == ("edge_type",)
    else:
        raise AssertionError("edge_type is required.")


def test_project_loader_rejects_missing_edge_type_without_legacy_reader():
    graph = _graph_with_two_elements()
    report = ProjectDomainLoadReport.create()

    loaded = ProjectDomainPayloadLoader.load_graph_edges(
        graph_manager=graph,
        raw_edges=[
            {
                "id": "typed",
                "source": {"kind": "element", "id": "1"},
                "target": {"kind": "element", "id": "2"},
                "edge_type": "association",
            },
            {
                "id": "missing-type",
                "source": {"kind": "element", "id": "1"},
                "target": {"kind": "element", "id": "2"},
            },
        ],
        get_numeric_id_by_uuid=lambda _value: None,
        load_report=report,
        features_map={},
    )

    assert loaded is True
    assert set(graph.edge_objects) == {"typed"}
    assert report.errors == [
        {
            "message": "edge_missing_required_field",
            "index": 1,
            "edge_id": "missing-type",
            "field": "'edge_type'",
        }
    ]


def test_relation_dialog_and_inspector_show_only_valid_human_labeled_types():
    dialog = RelationCreationDialog(
        source=SelectionSubject.element("1"),
        target=SelectionSubject.feature("feature"),
    )
    widget = EdgePropertiesWidget()
    widget.set_edge(
        Edge(
            id="edge",
            source=EdgeEndpoint.element("1"),
            target=EdgeEndpoint.feature("feature"),
            edge_type=EdgeType.ASSOCIATION,
        )
    )
    try:
        dialog_values = {
            str(dialog.type_combo.itemData(index))
            for index in range(dialog.type_combo.count())
        }
        inspector_values = {
            str(widget.type_combo.itemData(index))
            for index in range(widget.type_combo.count())
        }
        assert dialog_values == {EdgeType.ASSOCIATION.value}
        assert inspector_values == {EdgeType.ASSOCIATION.value}
        assert dialog.type_combo.currentText() == "Ассоциация"
        assert widget.type_combo.currentText() == "Ассоциация"
    finally:
        dialog.deleteLater()
        widget.deleteLater()


def test_edge_layout_resolves_feature_endpoint_geometry():
    graph = _graph_with_two_elements()
    feature = ImagePrimitiveFeature(
        kind=FeatureKind.REGION,
        id="feature",
        geometry=FeatureGeometry(
            type="rect",
            bbox={"x": 40, "y": 10, "w": 20, "h": 20},
        ),
    )
    edge = Edge(
        source=EdgeEndpoint.element("1"),
        target=EdgeEndpoint.feature(feature.id),
        id="layout",
    )
    style = SimpleNamespace(
        edge_min_length=14.0,
        edge_parallel_offset=8.0,
        edge_endpoint_offset=6.0,
        edge_repulsion_distance=18.0,
        edge_repulsion_strength=10.0,
        edge_bend_stability=True,
        edge_repulsion_smoothing=0.0,
        fixed_thickness=True,
    )

    result = EdgeLayoutEngine().compute(
        [edge],
        graph.elements,
        {feature.id: feature},
        style,
        1.0,
    )

    assert len(result.edge_paths[edge.id]) == 2


def test_transient_feature_owner_edge_uses_hierarchy_style_but_is_not_interactive():
    edge = Edge(
        source=EdgeEndpoint.element("1"),
        target=EdgeEndpoint.feature("feature"),
        id="feature_owner:1:feature",
        properties={"system_relation": "feature_owner", "transient": True},
    )
    renderer = EdgeRendererView()
    image = QImage(100, 100, QImage.Format.Format_ARGB32)
    painter = QPainter(image)
    try:
        renderer.draw_edges(
            painter,
            [edge],
            {},
            {},
            edge_paths={edge.id: [QPointF(10, 10), QPointF(90, 90)]},
        )
    finally:
        painter.end()

    assert renderer._visual_edge_type_value(edge) == EdgeType.HIERARCHY.value
    assert renderer._edge_is_interactive(edge) is False
    assert renderer.get_edge_at_pos(QPointF(50, 50), 5.0) is None


def test_relation_gesture_freezes_source_and_uses_relation_mode(monkeypatch):
    graph = _graph_with_two_elements()
    feature = ImagePrimitiveFeature(
        kind=FeatureKind.REGION,
        id="feature",
        geometry=FeatureGeometry(
            type="rect",
            bbox={"x": 40, "y": 0, "w": 10, "h": 10},
        ),
    )
    created = []

    class _View:
        # Hit testing reads the view scale for its screen-size tolerance.
        scale_factor = 1.0

        @staticmethod
        def map_widget_to_canvas(position):
            return position

        @staticmethod
        def layer_visible(_layer_id):
            return True

        @staticmethod
        def layer_locked(_layer_id):
            return False

    class _FeatureFinder:
        @staticmethod
        def _find_feature_at_point(point):
            return feature if point.x() >= 40 else None

    canvas = SimpleNamespace(
        features_map={feature.id: feature},
        feature_controller=_FeatureFinder(),
        require_objects_unlocked=lambda *_args, **_kwargs: True,
        create_subject_relation=lambda source, target, **kwargs: created.append(
            (source, target, kwargs["edge_type"])
        )
        or object(),
        update_view=lambda: None,
    )
    canvas.view = _View()
    canvas.view.canvas_layer_states = {"annotations": {}, "features": {}}
    canvas.elements_cache = graph.elements
    canvas.features_cache = canvas.features_map
    canvas.visible_elements_map = lambda: canvas.elements_cache
    canvas.visible_features_map = lambda: canvas.features_cache
    from screen_selector.selector.ui.canvas.adapters.visibility import VisibleFrameMaps
    canvas.visible_frame_maps = lambda *, prune=True, candidate_filter=None: VisibleFrameMaps(
        {key: value for key, value in canvas.elements_cache.items()
         if candidate_filter is None or candidate_filter(value)},
        {key: value for key, value in canvas.features_cache.items()
         if candidate_filter is None or candidate_filter(value)},
    )
    canvas.hover_element_id = canvas.hover_feature_id = None
    canvas.element_controller = SimpleNamespace(_elements_at_point=lambda point: (
        item for item in graph.elements.values()
        if item.geometry_v1.contains_point((point.x(), point.y()))
    ))
    controller = EdgeController(
        view=_View(),
        graph_manager=graph,
        selection_manager=graph,
        elements_cache=graph.elements,
        main_window_logic=SimpleNamespace(
            mark_dirty=lambda: None,
            settings_manager=_SettingsManager("general"),
        ),
        canvas_controller=canvas,
    )
    controller.set_relation_type(EdgeType.ASSOCIATION)
    press = SimpleNamespace(
        button=lambda: Qt.MouseButton.LeftButton,
        position=lambda: QPointF(45, 5),
    )
    release = SimpleNamespace(position=lambda: QPointF(5, 5))
    warnings = []
    monkeypatch.setattr(
        'ui_common.notifications.warning',
        lambda _parent, title, message: warnings.append((title, message)),
    )

    try:
        assert controller.handle_mouse_press(press, InteractionMode.RELATION)
        assert controller.drag_edge_start_subject == SelectionSubject.feature(feature.id)
        assert controller.handle_mouse_release(release, InteractionMode.RELATION)
    finally:
        controller.deleteLater()

    assert created == [
        (
            SelectionSubject.feature(feature.id),
            SelectionSubject.element("1"),
            EdgeType.ASSOCIATION,
        )
    ]
    assert warnings == []


def test_element_relation_gesture_can_choose_association_and_caches_hover(monkeypatch):
    graph = _graph_with_two_elements()
    created = []

    class _View:
        # Hit testing reads the view scale for its screen-size tolerance.
        scale_factor = 1.0

        @staticmethod
        def map_widget_to_canvas(position):
            return position

        @staticmethod
        def layer_visible(_layer_id):
            return True

        @staticmethod
        def layer_locked(_layer_id):
            return False

    canvas = SimpleNamespace(
        features_map={},
        feature_controller=SimpleNamespace(
            _find_feature_at_point=lambda _point: None
        ),
        require_objects_unlocked=lambda *_args, **_kwargs: True,
        create_subject_relation=lambda source, target, **kwargs: created.append(
            (source, target, kwargs["edge_type"])
        )
        or object(),
        update_view=lambda: None,
    )
    canvas.view = _View()
    canvas.view.canvas_layer_states = {"annotations": {}, "features": {}}
    canvas.elements_cache = graph.elements
    canvas.features_cache = canvas.features_map
    canvas.visible_elements_map = lambda: canvas.elements_cache
    canvas.visible_features_map = lambda: canvas.features_cache
    from screen_selector.selector.ui.canvas.adapters.visibility import VisibleFrameMaps
    canvas.visible_frame_maps = lambda *, prune=True, candidate_filter=None: VisibleFrameMaps(
        {key: value for key, value in canvas.elements_cache.items()
         if candidate_filter is None or candidate_filter(value)},
        {key: value for key, value in canvas.features_cache.items()
         if candidate_filter is None or candidate_filter(value)},
    )
    canvas.hover_element_id = canvas.hover_feature_id = None
    canvas.element_controller = SimpleNamespace(_elements_at_point=lambda point: (
        item for item in graph.elements.values()
        if item.geometry_v1.contains_point((point.x(), point.y()))
    ))
    controller = EdgeController(
        view=_View(),
        graph_manager=graph,
        selection_manager=graph,
        elements_cache=graph.elements,
        main_window_logic=SimpleNamespace(
            mark_dirty=lambda: None,
            settings_manager=_SettingsManager("general"),
        ),
        canvas_controller=canvas,
    )
    controller.set_relation_type(EdgeType.ASSOCIATION)
    calls = []
    original_preflight = controller.relation_service.preflight_create_edge

    def tracked_preflight(*args, **kwargs):
        calls.append(kwargs.get("operation"))
        return original_preflight(*args, **kwargs)

    controller.relation_service.preflight_create_edge = tracked_preflight
    press = SimpleNamespace(
        button=lambda: Qt.MouseButton.LeftButton,
        position=lambda: QPointF(5, 5),
    )
    move = SimpleNamespace(position=lambda: QPointF(25, 5))
    warnings = []
    monkeypatch.setattr(
        'ui_common.notifications.warning',
        lambda _parent, title, message: warnings.append((title, message)),
    )

    try:
        assert controller.handle_mouse_press(press, InteractionMode.RELATION)
        controller.handle_mouse_move(move, InteractionMode.RELATION)
        controller.handle_mouse_move(move, InteractionMode.RELATION)
        assert controller.handle_mouse_release(move, InteractionMode.RELATION)
    finally:
        controller.deleteLater()

    assert calls == ["relation_hover", "relation_commit"]
    assert created == [
        (
            SelectionSubject.element("1"),
            SelectionSubject.element("2"),
            EdgeType.ASSOCIATION,
        )
    ]
    assert warnings == []
