from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from typing import Any, Mapping

import numpy as np

from screen_selector.cv.app_mode import AppMode
from screen_selector.cv.pipeline.method_graph_ui.catalog import build_graph_node
from screen_selector.cv.pipeline.method_graph_ui.models import (
    GraphOutputBinding,
    GraphSpec,
    new_graph_edge,
    serialize_graph_spec,
)
from screen_selector.cv.pipeline.models import (
    PipelineSpec,
    StepSpec,
    serialize_pipeline_spec,
)

EXPECTED_PIPELINE_GRAPH_CORPUS_HASHES = {
    "plan49-linear-image-chain-v1": (
        "95971c4074e498b1470acab12bc58421fcc1834b3e0d4d1e19bebae77db09b1b"
    ),
    "plan49-linear-mask-to-image-v1": (
        "2d7969e54ca25c9cdfae5d95962a894caecfb398ce95accd8b0282706d80f00e"
    ),
    "plan49-branched-merge-v1": (
        "b72fad71aa1ecc8d1f7593113b7f4fb84a74e84ab538d69a8df0958b0686ff3a"
    ),
}


@dataclass(frozen=True, slots=True)
class PipelineGraphCorpusCase:
    fixture_id: str
    source_image: np.ndarray
    source_identity: Mapping[str, Any]
    graph_spec: GraphSpec
    pipeline_spec: PipelineSpec | None
    fixture_hash: str


def make_pipeline_graph_corpus() -> tuple[PipelineGraphCorpusCase, ...]:
    cases = (
        _linear_image_chain_case(),
        _linear_mask_to_image_case(),
        _branched_merge_case(),
    )
    return tuple(_with_fixture_hash(case) for case in cases)


def _linear_image_chain_case() -> PipelineGraphCorpusCase:
    fixture_id = "plan49-linear-image-chain-v1"
    image = _make_pattern_image(seed=4901)
    pipeline = PipelineSpec(
        spec_id=f"{fixture_id}:linear",
        cv_mode=AppMode.GENERAL,
        steps=[
            StepSpec(
                id="gamma",
                type="preprocess_gamma",
                params={"gamma": 0.8},
            ),
            StepSpec(
                id="gray",
                type="preprocess_grayscale",
                params={"keep_channels": True},
            ),
        ],
    )
    graph = _graph(
        fixture_id,
        nodes=(
            _node("source_image", "source", 40.0),
            _node("preprocess_gamma", "gamma", 260.0, params={"gamma": 0.8}),
            _node(
                "preprocess_grayscale",
                "gray",
                480.0,
                params={"keep_channels": True},
            ),
            _node("result_output", "result", 700.0),
        ),
        edges=(
            ("source", "image", "gamma", "image"),
            ("gamma", "image", "gray", "image"),
            ("gray", "image", "result", "image"),
        ),
    )
    return _case(fixture_id, image, graph, pipeline)


def _linear_mask_to_image_case() -> PipelineGraphCorpusCase:
    fixture_id = "plan49-linear-mask-to-image-v1"
    image = _make_pattern_image(seed=4902)
    pipeline = PipelineSpec(
        spec_id=f"{fixture_id}:linear",
        cv_mode=AppMode.GENERAL,
        steps=[
            StepSpec(
                id="masker",
                type="adaptive_threshold",
                params={"block_size": 7, "c": 2},
            ),
            StepSpec(
                id="gray",
                type="preprocess_grayscale",
                params={"keep_channels": True},
            ),
        ],
    )
    graph = _graph(
        fixture_id,
        nodes=(
            _node("source_image", "source", 40.0),
            _node(
                "adaptive_threshold",
                "masker",
                260.0,
                params={"block_size": 7, "c": 2},
            ),
            _node("apply_mask_to_image", "mask-adapter", 480.0),
            _node(
                "preprocess_grayscale",
                "gray",
                700.0,
                params={"keep_channels": True},
            ),
            _node("result_output", "result", 920.0),
        ),
        edges=(
            ("source", "image", "masker", "image"),
            ("source", "image", "mask-adapter", "image"),
            ("masker", "mask", "mask-adapter", "mask"),
            ("mask-adapter", "image", "gray", "image"),
            ("gray", "image", "result", "image"),
        ),
    )
    return _case(fixture_id, image, graph, pipeline)


def _branched_merge_case() -> PipelineGraphCorpusCase:
    fixture_id = "plan49-branched-merge-v1"
    image = _make_pattern_image(seed=4903)
    graph = _graph(
        fixture_id,
        nodes=(
            _node("source_image", "source", 40.0),
            _node(
                "preprocess_gamma",
                "gamma-a",
                260.0,
                y=20.0,
                params={"gamma": 0.7},
            ),
            _node(
                "preprocess_gamma",
                "gamma-b",
                260.0,
                y=180.0,
                params={"gamma": 1.4},
            ),
            _node("merge_image", "merge", 500.0),
            _node("result_output", "result", 720.0),
        ),
        edges=(
            ("source", "image", "gamma-a", "image"),
            ("source", "image", "gamma-b", "image"),
            ("gamma-a", "image", "merge", "image_a"),
            ("gamma-b", "image", "merge", "image_b"),
            ("merge", "image", "result", "image"),
        ),
    )
    return _case(fixture_id, image, graph, None)


def _case(
    fixture_id: str,
    image: np.ndarray,
    graph: GraphSpec,
    pipeline: PipelineSpec | None,
) -> PipelineGraphCorpusCase:
    source_sha256 = hashlib.sha256(np.ascontiguousarray(image).tobytes()).hexdigest()
    return PipelineGraphCorpusCase(
        fixture_id=fixture_id,
        source_image=image,
        source_identity={
            "fixture_id": fixture_id,
            "source_sha256": source_sha256,
            "source_revision": 1,
        },
        graph_spec=graph,
        pipeline_spec=pipeline,
        fixture_hash="",
    )


def _with_fixture_hash(
    case: PipelineGraphCorpusCase,
) -> PipelineGraphCorpusCase:
    manifest = {
        "fixture_id": case.fixture_id,
        "image_shape": list(case.source_image.shape),
        "image_dtype": str(case.source_image.dtype),
        "source_identity": dict(case.source_identity),
        "pipeline_spec": (
            serialize_pipeline_spec(case.pipeline_spec)
            if case.pipeline_spec is not None
            else None
        ),
        "graph_spec": serialize_graph_spec(case.graph_spec),
    }
    digest = hashlib.sha256()
    digest.update(np.ascontiguousarray(case.source_image).tobytes())
    digest.update(
        json.dumps(
            manifest,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    )
    return PipelineGraphCorpusCase(
        fixture_id=case.fixture_id,
        source_image=case.source_image,
        source_identity=case.source_identity,
        graph_spec=case.graph_spec,
        pipeline_spec=case.pipeline_spec,
        fixture_hash=digest.hexdigest(),
    )


def _graph(
    fixture_id: str,
    *,
    nodes: tuple,
    edges: tuple[tuple[str, str, str, str], ...],
) -> GraphSpec:
    return GraphSpec(
        spec_id=f"{fixture_id}:graph",
        output_binding=GraphOutputBinding(result_node_id="result"),
        nodes=list(nodes),
        edges=[
            new_graph_edge(
                source_node_id=source_node_id,
                source_port_key=source_port_key,
                target_node_id=target_node_id,
                target_port_key=target_port_key,
                edge_id=f"{fixture_id}:edge:{index}",
            )
            for index, (
                source_node_id,
                source_port_key,
                target_node_id,
                target_port_key,
            ) in enumerate(edges, start=1)
        ],
        metadata={"fixture_id": fixture_id},
        cv_mode=AppMode.GENERAL,
        execution_family="frame",
    )


def _node(
    node_type: str,
    node_id: str,
    x: float,
    *,
    y: float = 80.0,
    params: Mapping[str, Any] | None = None,
):
    return build_graph_node(
        node_type,
        node_id=node_id,
        position=(x, y),
        params=dict(params or {}),
        cv_mode=AppMode.GENERAL,
    )


def _make_pattern_image(*, seed: int) -> np.ndarray:
    yy, xx = np.indices((36, 48), dtype=np.uint16)
    blue = (xx * 13 + yy * 3 + int(seed)) % 256
    green = (xx * 5 + yy * 17 + int(seed) * 3) % 256
    red = ((xx // 4 + yy // 3) * 41 + int(seed) * 7) % 256
    return np.stack((blue, green, red), axis=2).astype(np.uint8)


__all__ = [
    "EXPECTED_PIPELINE_GRAPH_CORPUS_HASHES",
    "PipelineGraphCorpusCase",
    "make_pipeline_graph_corpus",
]
