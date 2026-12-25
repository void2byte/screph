import hashlib
import json
from pathlib import Path

from screen_selector.cv.performance_profiles import (
    CVPerformanceWorkloadProfile,
    performance_profile_digest,
)
from screen_selector.cv.pipeline.method_graph_ui.models import serialize_graph_spec
from tests.cv_fixtures.method_graph_ui_workloads import (
    build_method_graph_ui_workload,
)
from tests.cv_fixtures.pipeline_graph_corpus import make_pipeline_graph_corpus


_CATALOG_PATH = Path("tests/cv_fixtures/performance_workloads_v1.json")
_UI_WORKLOADS = {
    "ui-small": {"nodes": 16, "edges": 24, "comment_frames": 2, "columns": 4},
    "ui-medium": {"nodes": 64, "edges": 96, "comment_frames": 8, "columns": 8},
    "ui-large": {"nodes": 256, "edges": 384, "comment_frames": 32, "columns": 16},
}
_CORPUS_SEEDS = {
    "plan49-linear-image-chain-v1": 4901,
    "plan49-linear-mask-to-image-v1": 4902,
    "plan49-branched-merge-v1": 4903,
}


def _sha256_json(payload) -> str:
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def _catalog():
    payload = json.loads(_CATALOG_PATH.read_text(encoding="utf-8"))
    profiles = tuple(
        CVPerformanceWorkloadProfile.from_dict(item)
        for item in payload["profiles"]
    )
    return payload, profiles


def test_checked_performance_catalog_is_strict_unique_and_unqualified():
    payload, profiles = _catalog()

    assert set(payload) == {
        "json_role", "schema_version", "catalog_id", "qualification_state", "profiles",
    }
    assert payload["json_role"] == "cv_performance_workload_catalog"
    assert payload["schema_version"] == "1.0.0"
    assert payload["qualification_state"] == "unqualified"
    assert len(profiles) == 15
    assert len({item.workload_id for item in profiles}) == len(profiles)
    assert len({performance_profile_digest(item) for item in profiles}) == len(profiles)


def test_checked_ui_workloads_match_plan49_structural_identities():
    _payload, profiles = _catalog()
    ui_profiles = {item.fixture_id: item for item in profiles if item.family == "authoring_ui"}

    assert set(ui_profiles) == set(_UI_WORKLOADS)
    for fixture_id, expected in _UI_WORKLOADS.items():
        profile = ui_profiles[fixture_id]
        parameters = dict(profile.workload_parameters)
        assert parameters == {**expected, "edge_pattern": "i%N->(i+1)%N"}
        graph = build_method_graph_ui_workload(fixture_id.removeprefix("ui-"))
        assert profile.fixture_digest == _sha256_json(serialize_graph_spec(graph))
        assert dict(profile.runtime_parameters) == {
            "layout_delta_x": 1.0,
            "layout_delta_y": 0.5,
            "operation": "layout_only_update",
            "representation": "graph_ui",
            "selected_node_id": "node-1",
            "view_transform": "identity",
        }
        assert profile.settings_digest == _sha256_json(dict(profile.runtime_parameters))
        assert profile.sample_count == (100 if fixture_id == "ui-medium" else 1)


def test_checked_execution_workloads_match_existing_linear_graph_corpus():
    _payload, profiles = _catalog()
    execution_profiles = [item for item in profiles if item.family == "still_image"]
    corpus = {case.fixture_id: case for case in make_pipeline_graph_corpus()}

    assert {item.fixture_id for item in execution_profiles} == set(corpus)
    assert {dict(item.runtime_parameters)["representation"] for item in execution_profiles} == {
        "linear", "graph",
    }
    for profile in execution_profiles:
        case = corpus[profile.fixture_id]
        parameters = dict(profile.workload_parameters)
        assert profile.fixture_digest == "sha256:" + case.fixture_hash
        assert profile.seed == _CORPUS_SEEDS[case.fixture_id]
        assert parameters["source_width"] == int(case.source_image.shape[1])
        assert parameters["source_height"] == int(case.source_image.shape[0])
        assert parameters["channels"] == int(case.source_image.shape[2])
        assert parameters["dtype"] == str(case.source_image.dtype)
        assert parameters["graph_nodes"] == len(case.graph_spec.nodes)
        assert parameters["graph_edges"] == len(case.graph_spec.edges)
        assert parameters["pipeline_steps"] == len(case.pipeline_spec.steps if case.pipeline_spec else ())
        assert profile.settings_digest == _sha256_json(dict(profile.runtime_parameters))


def test_checked_sequence_query_workloads_pin_existing_bounded_read_contracts():
    _payload, profiles = _catalog()
    sequence_profiles = {
        item.workload_id: item
        for item in profiles
        if item.family == "sequence_query"
    }

    assert set(sequence_profiles) == {
        "sequence-result-catalog-inventory-dev-observation-v1",
        "sequence-schema-presentation-viewport-dev-observation-v1",
    }
    assert {
        item.capability_id for item in sequence_profiles.values()
    } == {
        "cv.sequences.result_catalog.bounded_query",
        "cv.sequences.result_presentation.bounded_query",
    }
    for profile in sequence_profiles.values():
        parameters = dict(profile.workload_parameters)
        runtime = dict(profile.runtime_parameters)
        assert profile.fixture_id == "sequence-result-query-4096-v1"
        assert profile.fixture_digest == (
            "sha256:58874c1aeec5eb9b0be4809af81eb45e"
            "aa07fb9e7f85aad8160e59e92fc4fdf3"
        )
        assert parameters == {
            "chunk_size": 64,
            "entity_count": 16,
            "frame_count": 4096,
            "issue_rows": 1,
            "output_channels": 2,
        }
        assert runtime["indexed_required"] is True
        assert runtime["device"] == "cpu"
        assert runtime["model_assets"] == "none"
        assert runtime["network_policy"] == "deny"
        assert profile.settings_digest == _sha256_json(runtime)


def test_catalog_contains_no_host_claims_thresholds_or_mode_platform_semantics():
    payload, profiles = _catalog()
    serialized = json.dumps(payload, ensure_ascii=False, sort_keys=True).lower()

    for forbidden in (
        "host_profile", "reference_tier", "supported", "latency_ms", "rss_bytes",
        "threshold", "budget", "industrial", "uav", "robotics",
    ):
        assert forbidden not in serialized
    assert all(item.procedure_state == "warm" for item in profiles)
    assert all(item.concurrency == 1 for item in profiles)
    ui_profiles = [item for item in profiles if item.family == "authoring_ui"]
    execution_profiles = [
        item for item in profiles if item.family == "still_image"
    ]
    assert all(
        "preview_retention" not in dict(item.runtime_parameters)
        for item in ui_profiles
    )
    assert {
        dict(item.runtime_parameters)["preview_retention"]
        for item in execution_profiles
    } == {"full"}
