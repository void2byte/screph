from __future__ import annotations

from types import MethodType, SimpleNamespace

from screen_selector.selector.domain.features import (
    FeatureKind,
    FeaturePoint,
    ImagePrimitiveFeature,
)
from screen_selector.selector.domain.models import Edge, EdgeEndpoint, ScreenElement
from screen_selector.selector.application.selection_state import SelectorSelectionState
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.selector.domain.canvas_object_display import CanvasObjectDisplayMode
from screen_selector.selector.ui.canvas.controller import (CanvasController)
from screen_selector.selector.ui.canvas.relations.controller import (EdgeController)


class _Signal:
    def __init__(self) -> None:
        self.payloads = []

    def emit(self, payload=None) -> None:
        self.payloads.append(payload)


class _Settings:
    def get_setting(self, key, default=None, expected_type=None):
        value = "general" if key == "selector.app_mode" else default
        return expected_type(value) if expected_type is not None else value


def _controller_with_visibility_methods(
    elements: dict[str, ScreenElement],
    edges: dict[str, Edge],
    features: dict[str, ImagePrimitiveFeature] | None = None,
):
    controller = SimpleNamespace(
        elements_cache=elements,
        features_cache=dict(features or {}),
        object_display_mode=CanvasObjectDisplayMode.ALL,
        dataset_object_display_mode=CanvasObjectDisplayMode.CURRENT_IMAGE,
        hidden_element_ids=set(),
        hidden_feature_ids=set(),
        hidden_edge_ids=set(),
        last_roi_element_id="",
        locked_canvas_objects=set(),
        edges_map=edges,
        graph_manager=SimpleNamespace(),
        selection_subject=SelectionSubject.none(),
        _selection_state=SelectorSelectionState(),
        edge_controller=None,
        element_selected_on_canvas=_Signal(),
        element_visibility_changed=_Signal(),
        data_manager=SimpleNamespace(trigger_auto_save=lambda: None),
        main_window_logic=SimpleNamespace(
            mark_dirty=lambda: None,
            settings_manager=_Settings(),
        ),
        update_calls=0,
    )
    controller.update_view = lambda: setattr(
        controller,
        "update_calls",
        controller.update_calls + 1,
    )
    controller.set_selection_subject = lambda _subject: None
    for name in (
        "_prune_hidden_element_ids",
        "_prune_selection_set",
        "hidden_element_ids_for_tree",
        "is_element_visible",
        "_selector_object_matches_current_source",
        "visible_elements_map",
        "_prune_canvas_object_state",
        "is_feature_visible",
        "visible_features_map",
        "visible_edges_list",
        "set_element_visibility",
        "_mark_canvas_object_state_changed",
    ):
        setattr(
            controller, name, MethodType(getattr(CanvasController, name), controller)
        )
    return controller


def test_hiding_element_subtree_filters_elements_and_connected_edges():
    parent = ScreenElement(0, 0, 100, 100, id="parent", children_ids=["child"])
    child = ScreenElement(10, 10, 40, 40, id="child", parent_id="parent")
    outside = ScreenElement(150, 0, 200, 50, id="outside")
    edge_to_child = Edge(EdgeEndpoint.element("outside"), EdgeEndpoint.element("child"), id="edge_child")
    edge_to_parent = Edge(EdgeEndpoint.element("outside"), EdgeEndpoint.element("parent"), id="edge_parent")

    controller = _controller_with_visibility_methods(
        {
            parent.id: parent,
            child.id: child,
            outside.id: outside,
        },
        {
            edge_to_child.id: edge_to_child,
            edge_to_parent.id: edge_to_parent,
        },
    )

    assert controller.set_element_visibility(["parent", "child"], False)

    assert controller.hidden_element_ids == {"parent", "child"}
    assert set(controller.visible_elements_map()) == {"outside"}
    assert controller.visible_edges_list() == []
    assert controller.update_calls == 1

    assert controller.set_element_visibility(["parent", "child"], True)
    assert controller.hidden_element_ids == set()
    assert set(controller.visible_elements_map()) == {"parent", "child", "outside"}
    assert {edge.id for edge in controller.visible_edges_list()} == {
        "edge_child",
        "edge_parent",
    }


def test_visible_edges_include_feature_owner_edges_for_canvas():
    area = ScreenElement(0, 0, 100, 100, id="area")
    feature = ImagePrimitiveFeature(
        id="feat_pixel",
        kind=FeatureKind.PIXEL,
        owner_element_id=area.id,
        point=FeaturePoint(20, 20),
    )
    controller = _controller_with_visibility_methods(
        {area.id: area},
        {},
        {feature.id: feature},
    )

    edges = controller.visible_edges_list()

    assert [edge.id for edge in edges] == [f"feature_owner:{area.id}:{feature.id}"]
    owner_edge = edges[0]
    assert owner_edge.source == EdgeEndpoint.element(area.id)
    assert owner_edge.target == EdgeEndpoint.feature(feature.id)
    assert owner_edge.properties["system_relation"] == "feature_owner"
    assert owner_edge.properties["edge_kind"] == "owns_feature"
    assert owner_edge.id not in controller.edges_map


def test_feature_owner_canvas_edge_respects_owner_and_feature_visibility():
    area = ScreenElement(0, 0, 100, 100, id="area")
    feature = ImagePrimitiveFeature(
        id="feat_pixel",
        kind=FeatureKind.PIXEL,
        owner_element_id=area.id,
        point=FeaturePoint(20, 20),
    )
    controller = _controller_with_visibility_methods(
        {area.id: area},
        {},
        {feature.id: feature},
    )

    controller.hidden_element_ids.add(area.id)
    assert controller.visible_edges_list() == []

    controller.hidden_element_ids.clear()
    controller.hidden_feature_ids.add(feature.id)
    assert controller.visible_edges_list() == []


def test_programmatic_edge_rejects_hidden_endpoint():
    parent = ScreenElement(0, 0, 100, 100, id="parent")
    child = ScreenElement(10, 10, 40, 40, id="child")
    added_edges: list[Edge] = []
    edge_controller = SimpleNamespace(
        graph_manager=object(),
        canvas_controller=SimpleNamespace(
            is_element_visible=lambda element_id: str(element_id) != "parent",
        ),
        elements_cache={parent.id: parent, child.id: child},
        relation_service=SimpleNamespace(
            add_edge_object=lambda edge: added_edges.append(edge)
        ),
    )
    for name in (
        "_element_hidden",
        "_endpoint_hidden",
        "_edge_has_hidden_endpoint",
        "add_edge_programmatically",
    ):
        setattr(
            edge_controller,
            name,
            MethodType(getattr(EdgeController, name), edge_controller),
        )

    edge_controller.add_edge_programmatically(
        Edge(EdgeEndpoint.element("parent"), EdgeEndpoint.element("child"))
    )

    assert added_edges == []
