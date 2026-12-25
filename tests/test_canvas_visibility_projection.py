"""PERF-01..04: bounded graph scans and fresh visibility for every pass."""

import pytest

from screen_selector.selector.domain.canvas_object_display import CanvasObjectDisplayMode
from screen_selector.selector.domain.models import Edge, EdgeEndpoint
from screen_selector.selector.ui.canvas.adapters.visibility import (
    visible_edges_for_frames,
    visible_frame_maps,
)
from test_canvas_element_visibility import _controller_with_visibility_methods
from test_canvas_frame_picking import _mark_dataset
from test_canvas_render_performance import _derived_fixture


class _CountedEdges(dict):
    def __init__(self, edges):
        super().__init__(edges)
        self.full_scans = 0

    def values(self):
        self.full_scans += 1
        return super().values()


def _scene(size=6):
    elements, features, edges = _derived_fixture(size)
    controller = _controller_with_visibility_methods(elements, _CountedEdges(edges), features)
    controller.image_source = object()
    controller.geometry_source_revision_token = lambda: "sha256:current"
    for index, item in enumerate(elements.values()):
        item.properties["geometry_source_revision"] = "current" if index % 2 else "foreign"
        if index % 3 == 0:
            _mark_dataset(item)
    for feature in features.values():
        feature.geometry.source_revision = elements[feature.owner_element_id].properties["geometry_source_revision"]
    return controller


@pytest.mark.parametrize("ordinary", tuple(CanvasObjectDisplayMode))
@pytest.mark.parametrize("dataset", tuple(CanvasObjectDisplayMode))
def test_joint_visibility_preserves_source_scopes_and_individual_hiding(ordinary, dataset):
    controller = _scene()
    controller.object_display_mode = ordinary
    controller.dataset_object_display_mode = dataset
    controller.hidden_element_ids.add("element-1")
    controller.hidden_feature_ids.add("feature-2")
    controller.hidden_edge_ids.add("relation-3")
    frames = visible_frame_maps(controller)
    edges = visible_edges_for_frames(controller, frames)

    assert set(frames.elements) == {
        key for key in controller.elements_cache if controller.is_element_visible(key)
    }
    assert set(frames.features) == {
        key for key in controller.features_cache if controller.is_feature_visible(key)
    }
    assert {edge.id for edge in edges if not edge.properties.get("transient")} == {
        edge.id for edge in controller.edges_map.values()
        if edge.id not in controller.hidden_edge_ids
        and edge.source.id in frames.features and edge.target.id in frames.elements
    }
    assert "element-1" not in frames.elements
    assert "feature-2" not in frames.features


def test_next_pass_observes_relation_source_filter_and_visibility_changes():
    controller = _scene()
    # element-0 and its feature are foreign dataset frames: an explicit link
    # exposes them in F6's all-project scope, and removing it hides both again.
    before = visible_frame_maps(controller)
    assert "element-0" in before.elements and "feature-0" in before.features
    controller.edges_map.pop("relation-0")
    assert "element-0" not in visible_frame_maps(controller).elements
    assert "feature-0" not in visible_frame_maps(controller).features
    controller.edges_map["new-link"] = Edge(
        EdgeEndpoint.element("element-0"), EdgeEndpoint.element("element-1"), id="new-link"
    )
    assert "element-0" in visible_frame_maps(controller).elements
    controller.hidden_element_ids.add("element-0")
    assert "element-0" not in visible_frame_maps(controller).elements
    controller.hidden_element_ids.clear()
    controller.object_display_mode = CanvasObjectDisplayMode.CURRENT_IMAGE
    assert "element-0" not in visible_frame_maps(controller).elements
    controller.geometry_source_revision_token = lambda: "foreign"
    assert "element-0" in visible_frame_maps(controller).elements


@pytest.mark.parametrize("size", (50, 200, 800))
def test_edge_visibility_does_not_rescan_graph_per_endpoint(size):
    controller = _scene(size)
    result = controller.visible_edges_list()
    assert len(result) == size * 2  # explicit relations plus feature ownership
    assert controller.edges_map.full_scans <= 2
