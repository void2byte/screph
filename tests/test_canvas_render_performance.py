from __future__ import annotations

import gc
import math
from time import perf_counter_ns, process_time_ns
from types import SimpleNamespace

import pytest

from screen_selector.selector.application.feature_semantic_overlay import (
    feature_semantic_overlay_for_feature,
    feature_semantic_overlays_for_features,
)
from screen_selector.selector.application.feature_status import (
    feature_relation_index,
    feature_status_for_feature,
    feature_statuses_for_features,
)
from screen_selector.selector.application.canvas.projection.render_metrics import (canvas_render_budget_ms)
from screen_selector.selector.domain.features import (
    FeatureGeometry,
    FeatureKind,
    ImagePrimitiveFeature,
)
from screen_selector.selector.domain.models import Edge, EdgeEndpoint, ScreenElement
from screen_selector.selector.ui.canvas.rendering.edge_layout import (EdgeLayoutEngine)


def _derived_fixture(size: int):
    elements = {
        f"element-{index}": ScreenElement(
            index,
            index,
            index + 10,
            index + 10,
            id=f"element-{index}",
        )
        for index in range(size)
    }
    features = {
        f"feature-{index}": ImagePrimitiveFeature(
            id=f"feature-{index}",
            display_id=str(index + 1),
            kind=FeatureKind.REGION,
            owner_element_id=f"element-{index}",
            geometry=FeatureGeometry(
                type="rect",
                bbox={"x": index, "y": index, "w": 5, "h": 5},
            ),
        )
        for index in range(size)
    }
    edges = {
        f"relation-{index}": Edge(
            EdgeEndpoint.feature(f"feature-{index}"),
            EdgeEndpoint.element(f"element-{index}"),
            id=f"relation-{index}",
        )
        for index in range(size)
    }
    return elements, features, edges


def _measure_ms(operation, *, samples: int = 20) -> list[float]:
    """Measure algorithm CPU time without unrelated scheduler/GC pauses."""

    operation()
    gc.collect()
    gc_was_enabled = gc.isenabled()
    gc.disable()
    try:
        durations = []
        for _index in range(samples):
            started_ns = process_time_ns()
            operation()
            durations.append((process_time_ns() - started_ns) / 1_000_000.0)
        return durations
    finally:
        if gc_was_enabled:
            gc.enable()


def _p95(values: list[float]) -> float:
    ordered = sorted(values)
    return ordered[math.ceil(len(ordered) * 0.95) - 1]


def _measure_wall_ms(operation, *, samples: int = 20) -> list[float]:
    operation()
    gc.collect()
    gc_was_enabled = gc.isenabled()
    gc.disable()
    try:
        durations = []
        for _index in range(samples):
            started_ns = perf_counter_ns()
            operation()
            durations.append((perf_counter_ns() - started_ns) / 1_000_000.0)
        return durations
    finally:
        if gc_was_enabled:
            gc.enable()


def test_relation_index_reduces_problem_fixture_p95_without_semantic_change() -> None:
    elements, features, edges = _derived_fixture(400)

    def indexed():
        relations = feature_relation_index(edges)
        return (
            feature_statuses_for_features(
                features,
                elements_map=elements,
                edges_map=edges,
                relation_index=relations,
            ),
            feature_semantic_overlays_for_features(
                features,
                elements_map=elements,
                edges_map=edges,
                active_selector_mode="general",
                relation_counts={
                    feature_id: len(feature_edges)
                    for feature_id, feature_edges in relations.items()
                },
            ),
        )

    def per_feature_scan():
        statuses = {
            feature_id: feature_status_for_feature(
                feature,
                elements_map=elements,
                features_map=features,
                edges_map=edges,
            )
            for feature_id, feature in features.items()
        }
        semantics = {
            feature_id: feature_semantic_overlay_for_feature(
                feature,
                elements_map=elements,
                edges_map=edges,
                active_selector_mode="general",
            )
            for feature_id, feature in features.items()
        }
        return statuses, semantics

    indexed_result = indexed()
    scan_result = per_feature_scan()
    assert indexed_result == scan_result

    indexed_samples = _measure_ms(indexed)
    scan_samples = _measure_ms(per_feature_scan)
    indexed_p95 = _p95(indexed_samples)
    scan_p95 = _p95(scan_samples)

    assert indexed_p95 < scan_p95 * 0.50
    assert indexed_p95 < 250.0


def test_relation_index_counts_one_edge_once_for_each_feature_endpoint() -> None:
    features = {
        feature_id: ImagePrimitiveFeature(
            id=feature_id,
            display_id=str(index),
            kind=FeatureKind.REGION,
            geometry=FeatureGeometry(
                type="rect",
                bbox={"x": 0, "y": 0, "w": 5, "h": 5},
            ),
        )
        for index, feature_id in enumerate(("feature-a", "feature-b"), start=1)
    }
    edge = Edge(
        EdgeEndpoint.feature("feature-a"),
        EdgeEndpoint.feature("feature-b"),
        id="feature-relation",
    )

    semantics = feature_semantic_overlays_for_features(
        features,
        edges_map={edge.id: edge},
    )

    assert semantics["feature-a"].relation_count == 1
    assert semantics["feature-b"].relation_count == 1


def test_element_endpoint_with_same_id_is_not_a_feature_relation() -> None:
    feature = ImagePrimitiveFeature(
        id="shared-id",
        display_id="1",
        kind=FeatureKind.REGION,
        geometry=FeatureGeometry(
            type="rect",
            bbox={"x": 0, "y": 0, "w": 5, "h": 5},
        ),
    )
    element = ScreenElement(0, 0, 10, 10, id="shared-id")
    unrelated = Edge(
        EdgeEndpoint.element("shared-id"),
        EdgeEndpoint.element("missing-element"),
        id="unrelated-element-edge",
    )
    features = {feature.id: feature}
    elements = {element.id: element}
    edges = {unrelated.id: unrelated}

    assert feature_relation_index(edges) == {}
    status = feature_statuses_for_features(
        features,
        elements_map=elements,
        edges_map=edges,
    )[feature.id]
    semantics = feature_semantic_overlays_for_features(
        features,
        elements_map=elements,
        edges_map=edges,
    )[feature.id]

    assert status.status == "ok"
    assert semantics.relation_count == 0


def test_empty_feature_projection_does_not_scan_edges() -> None:
    class _ExplodingEdges(dict):
        def values(self):
            raise AssertionError("empty feature projection must not scan edges")

    edges = _ExplodingEdges({"unused": object()})

    assert feature_statuses_for_features({}, edges_map=edges) == {}
    assert feature_semantic_overlays_for_features({}, edges_map=edges) == {}


@pytest.mark.parametrize("size", (100, 2000))
def test_indexed_feature_derivation_meets_document_fixture_budget(size: int) -> None:
    elements, features, edges = _derived_fixture(size)

    def derive_render_payloads():
        relations = feature_relation_index(edges)
        statuses = feature_statuses_for_features(
            features,
            validation_features_map=features,
            elements_map=elements,
            edges_map=edges,
            relation_index=relations,
        )
        status_payload = {
            feature_id: status.as_render_payload()
            for feature_id, status in statuses.items()
        }
        semantics = feature_semantic_overlays_for_features(
            features,
            elements_map=elements,
            edges_map=edges,
            active_selector_mode="general",
            relation_counts={
                feature_id: len(feature_edges)
                for feature_id, feature_edges in relations.items()
            },
        )
        semantic_payload = {
            feature_id: semantic.as_render_payload()
            for feature_id, semantic in semantics.items()
        }
        return status_payload, semantic_payload

    p95_ms = _p95(_measure_wall_ms(derive_render_payloads))
    budget_ms = canvas_render_budget_ms(
        "feature_derivation",
        pane_count=1,
        element_count=size,
        feature_count=size,
    )

    assert p95_ms <= budget_ms


def test_edge_layout_reports_exact_key_cache_hit_without_stale_geometry() -> None:
    elements = {
        "left": ScreenElement(0, 0, 10, 10, id="left"),
        "right": ScreenElement(40, 0, 50, 10, id="right"),
    }
    edge = Edge(
        EdgeEndpoint.element("left"),
        EdgeEndpoint.element("right"),
        id="edge-a",
    )
    style = SimpleNamespace(
        fixed_thickness=True,
        edge_min_length=14.0,
        edge_parallel_offset=8.0,
        edge_endpoint_offset=6.0,
        edge_repulsion_distance=18.0,
        edge_repulsion_strength=10.0,
        edge_bend_stability=True,
        edge_repulsion_smoothing=0.0,
    )
    engine = EdgeLayoutEngine()

    first = engine.compute([edge], elements, {}, style, 1.0)
    second = engine.compute([edge], elements, {}, style, 1.0)

    assert second is first
    assert engine.last_compute_cache_hit is True

    elements["right"].x1 = 60
    elements["right"].x2 = 70
    moved = engine.compute([edge], elements, {}, style, 1.0)

    assert moved is not first
    assert engine.last_compute_cache_hit is False
    assert moved.edge_paths[edge.id] != first.edge_paths[edge.id]


def test_edge_neighbor_index_keeps_close_segments_without_indexing_rectangular_area():
    import random
    from PySide6.QtCore import QPointF
    from screen_selector.selector.ui.canvas.rendering.edge_routing import segment_distance_sq
    randomizer = random.Random(903)
    segments = [(QPointF(0, 0), QPointF(18000, 18000)),
                (QPointF(18, 36), QPointF(-36, -18)),
                (QPointF(0, 0), QPointF(0, 0))]
    segments += [tuple(QPointF(randomizer.uniform(-100, 100), randomizer.uniform(-100, 100))
                       for _ in range(2)) for _ in range(55)]
    engine = EdgeLayoutEngine()
    long_grid = engine._build_segment_grid(segments[:1], 18)
    assert len(long_grid) <= 2001
    grid = engine._build_segment_grid(segments, 18)
    for index, segment in enumerate(segments):
        candidates = engine._query_candidates(segment, grid, 18)
        for other_index, other in enumerate(segments):
            if segment_distance_sq(*segment, *other) < 18**2:
                assert other_index in candidates, (index, other_index)


def test_batched_edge_distances_match_routing_for_degenerate_and_crossing_segments():
    import numpy as np
    from PySide6.QtCore import QPointF
    from screen_selector.selector.ui.canvas.rendering.edge_layout import _segment_distances_sq
    from screen_selector.selector.ui.canvas.rendering.edge_routing import segment_distance_sq
    randomizer = np.random.default_rng(813)
    coordinates = randomizer.normal(size=(80, 2, 2)) * 100
    coordinates[0] = ((0, 0), (0, 0))
    coordinates[1] = ((-20, 0), (20, 0))
    coordinates[2] = ((0, -20), (0, 20))
    for segment in coordinates[:10]:
        actual = _segment_distances_sq(segment, coordinates)
        expected = [segment_distance_sq(*(QPointF(*point) for point in (*segment, *other)))
                    for other in coordinates]
        np.testing.assert_allclose(actual, expected, rtol=1e-10, atol=1e-10)
