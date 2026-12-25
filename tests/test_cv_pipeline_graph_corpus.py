import json
from copy import deepcopy

import numpy as np

from screen_selector.cv.pipeline.method_graph_ui.models import (
    graph_spec_semantic_digest,
    deserialize_graph_spec_strict,
    serialize_graph_spec,
)
from screen_selector.cv.pipeline.method_graph_ui.compiler import compile_graph_spec
from screen_selector.cv.pipeline.models import (
    deserialize_pipeline_spec_strict,
    serialize_pipeline_spec,
)
from tests.cv_fixtures.pipeline_graph_corpus import (
    EXPECTED_PIPELINE_GRAPH_CORPUS_HASHES,
    make_pipeline_graph_corpus,
)


def _canonical_json(payload) -> str:
    return json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def test_plan49_pipeline_graph_corpus_is_deterministic_and_strictly_readable():
    first = make_pipeline_graph_corpus()
    second = make_pipeline_graph_corpus()

    assert [case.fixture_id for case in first] == [
        "plan49-linear-image-chain-v1",
        "plan49-linear-mask-to-image-v1",
        "plan49-branched-merge-v1",
    ]
    assert [case.fixture_hash for case in first] == [
        case.fixture_hash for case in second
    ]
    assert {
        case.fixture_id: case.fixture_hash for case in first
    } == EXPECTED_PIPELINE_GRAPH_CORPUS_HASHES
    assert len({case.fixture_hash for case in first}) == len(first)

    for left, right in zip(first, second):
        assert len(left.fixture_hash) == 64
        assert np.array_equal(left.source_image, right.source_image)
        graph_payload = serialize_graph_spec(left.graph_spec)
        assert serialize_graph_spec(
            deserialize_graph_spec_strict(graph_payload)
        ) == graph_payload
        assert all(
            edge.id.startswith(f"{left.fixture_id}:edge:")
            for edge in left.graph_spec.edges
        )

        if left.pipeline_spec is not None:
            pipeline_payload = serialize_pipeline_spec(left.pipeline_spec)
            assert _canonical_json(
                serialize_pipeline_spec(
                    deserialize_pipeline_spec_strict(pipeline_payload)
                )
            ) == _canonical_json(pipeline_payload)


def test_graph_projection_and_compile_order_ignore_authored_collection_order():
    graph = make_pipeline_graph_corpus()[-1].graph_spec
    reordered = deepcopy(graph)
    reordered.nodes.reverse()
    reordered.edges.reverse()

    assert graph_spec_semantic_digest(reordered) == (
        graph_spec_semantic_digest(graph)
    )
    assert compile_graph_spec(reordered).ordered_node_ids == (
        compile_graph_spec(graph).ordered_node_ids
    )
