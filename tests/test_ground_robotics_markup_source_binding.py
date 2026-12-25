"""Stored candidate packages must not silently retarget a source-keyed read."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest

from screen_selector.cv.ground_robotics import review_repository
from screen_selector.cv.ground_robotics.domain.markup import (
    map_ground_robotics_evidence_to_markup_refs,
)
from screen_selector.cv.ground_robotics.domain.review import GroundRoboticsReviewDecision
from screen_selector.cv.ground_robotics.store import GroundRoboticsMarkupStore


def _write_json(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _files(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file()
    }


@pytest.fixture
def stored(tmp_path):
    store = GroundRoboticsMarkupStore.at(tmp_path / "ground", session_id="session-a")
    packages = {}
    refs = {}
    for source_id in ("source-a", "source-b"):
        package = map_ground_robotics_evidence_to_markup_refs(
            {"obstacles": [{"obstacle_id": "box", "bbox": {"x": 1, "y": 2, "w": 3, "h": 4}}]},
            source_id=source_id,
            artifact_refs={"obstacles": f"artifacts/{source_id}/obstacles.jsonl"},
        )
        packages[source_id] = package
        refs[source_id] = store.persist_markup_refs(package).markup_refs_ref
    return store, packages, refs


def _misbind_manifest(store, refs) -> None:
    manifest = store.read_manifest()
    manifest["markup_refs_by_source"]["source-a"] = refs["source-b"]
    _write_json(store.root / "session_manifest.json", manifest)


def _review(package, decision_id="review-b"):
    candidate = package.refs[0]
    return GroundRoboticsReviewDecision(
        decision_id=decision_id,
        source_id=package.source_id,
        markup_candidate_id=candidate.markup_candidate_id,
        artifact_ref=candidate.source_artifact_ref,
        decision="accepted",
    )


@pytest.mark.parametrize("query", ["source-a", "source-b", " source-a\t"])
def test_roundtrip_preserves_source_and_query_normalization(stored, query):
    store, packages, _ = stored
    reopened = GroundRoboticsMarkupStore.at(store.root, session_id=store.session_id)
    before = _files(store.root)
    loaded = reopened.read_markup_refs(source_id=query)
    assert loaded.to_dict() == packages[query.strip()].to_dict()
    assert _files(store.root) == before


def test_manifest_alias_to_another_source_is_rejected_without_repair(stored):
    store, packages, refs = stored
    _misbind_manifest(store, refs)
    before = _files(store.root)
    with pytest.raises(ValueError, match="source_id does not match requested source_id"):
        store.read_markup_refs(source_id="source-a")
    # The bad binding must not be rewritten, nor must the valid source be lost.
    assert store.read_markup_refs(source_id="source-b").to_dict() == packages["source-b"].to_dict()
    assert _files(store.root) == before


@pytest.mark.parametrize("stored_source", ["source-b", "SOURCE-A", "", None])
def test_wrong_or_missing_package_source_is_rejected(stored, stored_source):
    store, _, refs = stored
    path = store.root / refs["source-a"]
    payload = json.loads(path.read_text(encoding="utf-8"))
    if stored_source is None:
        payload.pop("source_id")
    else:
        payload["source_id"] = stored_source
    _write_json(path, payload)
    before = _files(store.root)
    with pytest.raises(ValueError, match="source_id does not match requested source_id"):
        store.read_markup_refs(source_id="source-a")
    assert _files(store.root) == before


def test_manifest_path_need_not_encode_source_identity(stored):
    store, packages, refs = stored
    original = store.root / refs["source-a"]
    relocated = store.root / "candidate-evidence.json"
    relocated.write_bytes(original.read_bytes())
    original.unlink()
    manifest = store.read_manifest()
    manifest["markup_refs_by_source"]["source-a"] = relocated.name
    _write_json(store.root / "session_manifest.json", manifest)
    before = _files(store.root)
    assert store.read_markup_refs(source_id="source-a").to_dict() == packages["source-a"].to_dict()
    assert _files(store.root) == before


@pytest.mark.parametrize("query", ["missing-source", "SOURCE-A"])
def test_unknown_source_does_not_fall_back_to_available_package(stored, query):
    store, _, _ = stored
    before = _files(store.root)
    with pytest.raises(ValueError, match="unknown source_id"):
        store.read_markup_refs(source_id=query)
    assert _files(store.root) == before


@pytest.mark.parametrize("field,value,reason", [
    ("schema_version", "future", "unsupported schema_version"),
    ("cv_mode", "uav", "cv_mode must be ground_robotics"),
])
def test_existing_package_validation_is_preserved(stored, field, value, reason):
    store, _, refs = stored
    path = store.root / refs["source-a"]
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload[field] = value
    _write_json(path, payload)
    before = _files(store.root)
    with pytest.raises(ValueError, match=reason):
        store.read_markup_refs(source_id="source-a")
    assert _files(store.root) == before


def test_wrong_source_package_cannot_supply_artifacts_for_new_review(stored):
    store, packages, refs = stored
    accepted_b = store.append_review_decision(_review(packages["source-b"]))
    _misbind_manifest(store, refs)
    before = _files(store.root)
    # A decision for A must not borrow the known artifact set of B.
    attempted = replace(
        _review(packages["source-b"], "wrong-source-review"),
        source_id="source-a",
        markup_candidate_id=packages["source-a"].refs[0].markup_candidate_id,
    )
    with pytest.raises(ValueError, match="source_id does not match requested source_id"):
        store.append_review_decision(attempted)
    assert store.list_review_decisions() == (accepted_b,)
    assert _files(store.root) == before


def test_prepare_cannot_use_other_source_acceptance_after_manifest_alias(stored, monkeypatch):
    store, packages, refs = stored
    accepted_b = store.append_review_decision(_review(packages["source-b"]))
    _misbind_manifest(store, refs)
    before = _files(store.root)
    promotion = Mock(side_effect=AssertionError("wrong source reached promotion"))
    monkeypatch.setattr(
        review_repository, "promote_ground_robotics_markup_ref_to_screen_element", promotion
    )
    with pytest.raises(ValueError, match="source_id does not match requested source_id"):
        store.build_markup_promotion_patch(
            source_id="source-a",
            markup_candidate_id=packages["source-b"].refs[0].markup_candidate_id,
        )
    promotion.assert_not_called()
    assert store.list_review_decisions() == (accepted_b,)
    assert _files(store.root) == before


def test_matching_source_still_reaches_existing_promotion(stored, monkeypatch):
    store, packages, _ = stored
    accepted_b = store.append_review_decision(_review(packages["source-b"]))
    before = _files(store.root)

    class PromotionReached(Exception):
        pass

    promotion = Mock(side_effect=PromotionReached)
    monkeypatch.setattr(
        review_repository, "promote_ground_robotics_markup_ref_to_screen_element", promotion
    )
    with pytest.raises(PromotionReached):
        store.build_markup_promotion_patch(
            source_id="source-b",
            markup_candidate_id=packages["source-b"].refs[0].markup_candidate_id,
        )
    promotion.assert_called_once()
    assert promotion.call_args.args == (packages["source-b"].refs[0], accepted_b)
    assert _files(store.root) == before
