"""Independent desktop/server acceptance and rejection for bounded F4 payloads."""

from copy import deepcopy
import json
from pathlib import Path
import runpy

import pytest

from feedback.authoring_policy import authoring_identity, validate_authoring_metadata


def properties(owner):
    return deepcopy({
        "cv": {"schema": "cv-authoring-feedback.v1", "source": "graph", "spec_id": "graph-123",
               "spec_kind": "method_graph", "semantic_revision": 2, "layout_revision": 3,
               "entity_kind": "step", "entity_id": "step-1", "enabled": True, "port": None, "connection": None},
        "capture": {"schema": "capture-frame-feedback.v1", "source": "timeline", "timeline_id": "timeline-1",
                    "timeline_revision": 5, "source_generation": 2,
                    "placement": {"clip_id": "clip-1", "timeline_frame_index": 6},
                    "frame": {"asset_id": "asset-1", "asset_revision_id": "revision-1", "source_frame_ordinal": 7,
                              "pts_ns": 1740000000000000000, "duration_ns": None, "member_revision_id": None}},
        "learning": {"schema": "learning-authoring-feedback.v1", "source": "sample", "entity_kind": "sample",
                     "draft_id": "dataset-1", "draft_revision": 4, "revision_scope": "displayed", "task": "classification",
                     "sample": {"sample_id": "sample-1", "width": 640, "height": 480, "content_sha256": "sha256:" + "a" * 64}},
    }[owner])


def observation(owner, payload):
    key, revision = authoring_identity(owner, payload)
    return {"level": "domain", "status": "ready", "target": {
        "kind": "domain", "owner": owner, "project_id": "project-1", "key": key, "revision": revision}}


@pytest.fixture(params=["desktop", "server"])
def validators(request):
    if request.param == "desktop":
        return (validate_authoring_metadata,)
    path = Path(__file__).parents[1] / "WebSite/src/user_management/profile_support/context_authoring_policy.py"
    if not path.is_file():
        pytest.skip("the website backend is not part of this copy")
    return (runpy.run_path(str(path))["validate_authoring_metadata"],)


@pytest.mark.parametrize("owner", ["cv", "capture", "learning"])
def test_owner_metadata_round_trips_at_both_boundaries(validators, owner):
    payload = properties(owner)
    item = observation(owner, payload)
    for validate in validators:
        validate(item, json.loads(json.dumps(payload)))


@pytest.mark.parametrize("mutation", ["secret", "identity", "revision", "foreign_project", "nonfinite", "bool_revision"])
@pytest.mark.parametrize("owner", ["cv", "capture", "learning"])
def test_owner_metadata_rejects_injection_and_revision_mismatch(validators, owner, mutation):
    payload = properties(owner)
    item = observation(owner, payload)
    if mutation == "secret":
        payload["private_path"] = "C:/secret/image.png"
    elif mutation == "identity":
        item["target"]["key"] = '["path/secret"]'
    elif mutation == "revision":
        item["target"]["revision"] = "999"
    elif mutation == "foreign_project":
        item["target"]["project_id"] = "C:/secret/project"
    else:
        field = {"cv": "semantic_revision", "capture": "timeline_revision", "learning": "draft_revision"}[owner]
        payload[field] = float("nan") if mutation == "nonfinite" else True
    for validate in validators:
        with pytest.raises(ValueError):
            validate(item, payload)


def test_graph_port_edge_and_learning_draft_are_exact_distinct_contracts(validators):
    cases = []
    port = properties("cv")
    port.update(entity_kind="port", port={"key": "image", "direction": "input", "optional": False})
    cases.append(("cv", port))
    edge = properties("cv")
    edge.update(entity_kind="edge", connection={"source_node_id": "step-1", "source_port_key": "image",
                "target_node_id": "step-2", "target_port_key": "image"})
    cases.append(("cv", edge))
    draft = properties("learning")
    draft.update(entity_kind="draft", source="draft", sample=None)
    cases.append(("learning", draft))
    for owner, payload in cases:
        for validate in validators:
            validate(observation(owner, payload), payload)


def test_bounded_native_identity_cannot_carry_paths_even_with_matching_wire(validators):
    for owner, field in (("cv", "entity_id"), ("learning", "draft_id"), ("capture", "timeline_id")):
        payload = properties(owner)
        item = observation(owner, payload)
        payload[field] = "secret/file.png"
        for validate in validators:
            with pytest.raises(ValueError):
                validate(item, payload)


def test_learning_native_namespaces_are_exact_and_do_not_allow_paths(validators):
    payload = properties("learning")
    payload["draft_id"] = "dataset:fixture-uuid"
    payload["sample"]["sample_id"] = "sample:" + "a" * 64
    for validate in validators:
        validate(observation("learning", payload), payload)
    for unsafe in ("dataset:C:/secret", "dataset:folder\\secret", "dataset:a:b", "dataset:../secret"):
        payload["draft_id"] = unsafe
        with pytest.raises(ValueError):
            authoring_identity("learning", payload)
