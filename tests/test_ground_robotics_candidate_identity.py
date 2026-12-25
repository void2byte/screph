"""One candidate ID must not authorize two refs in a Ground package."""

from __future__ import annotations

import copy
import json
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest

from screen_selector.cv.ground_robotics import review_repository
from screen_selector.cv.ground_robotics.domain.markup import (
    GroundRoboticsMarkupRefPackage,
    map_ground_robotics_evidence_to_markup_refs,
)
from screen_selector.cv.ground_robotics.domain.review import GroundRoboticsReviewDecision
from screen_selector.cv.ground_robotics.store import GroundRoboticsMarkupStore


_DUPLICATE = "duplicate markup_candidate_id"


def _row(evidence_id: str, x: int = 1) -> dict:
    return {"obstacle_id": evidence_id, "bbox": {"x": x, "y": 2, "w": 3, "h": 4}}


def _package(rows=None):
    return map_ground_robotics_evidence_to_markup_refs(
        {"obstacles": [_row("box")] if rows is None else rows},
        source_id="source-a",
        artifact_refs={"obstacles": "artifacts/obstacles.jsonl"},
    )


def _files(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in root.rglob("*") if path.is_file()
    }


@pytest.mark.parametrize("ids", [("crate/1", "crate:1"), ("box", "box")])
def test_mapper_rejects_collisions_without_renaming_or_deduplication(ids):
    rows = [_row(ids[0], 1), _row(ids[1], 50)]
    before = copy.deepcopy(rows)
    with pytest.raises(ValueError, match=_DUPLICATE):
        _package(rows)
    assert rows == before


def test_generated_fallback_id_cannot_alias_an_explicit_id():
    with pytest.raises(ValueError, match=_DUPLICATE):
        _package([_row("obstacle_000002"), {"bbox": {"x": 50, "w": 3, "h": 4}}])


def test_different_frames_do_not_make_duplicate_candidate_ids_unambiguous():
    # Review selection has no frame discriminator; don't pretend this is tracking.
    rows = [_row("box", 1), _row("box", 50)]
    rows[0]["frame_id"] = "frame-a"
    rows[1]["frame_id"] = "frame-b"
    with pytest.raises(ValueError, match=_DUPLICATE):
        _package(rows)


@pytest.mark.parametrize("different_evidence", [False, True])
def test_direct_constructor_rejects_duplicate_refs(different_evidence):
    ref = _package().refs[0]
    other = replace(ref, evidence_id="other") if different_evidence else ref
    with pytest.raises(ValueError, match=_DUPLICATE):
        GroundRoboticsMarkupRefPackage(source_id="source-a", refs=(ref, other))


@pytest.mark.parametrize("reverse", [False, True])
def test_serialized_duplicates_are_rejected_in_either_order(reverse):
    payload = _package([_row("first"), _row("second", 50)]).to_dict()
    payload["refs"][1]["markup_candidate_id"] = (
        "  " + payload["refs"][0]["markup_candidate_id"] + "\t"
    )
    if reverse:
        payload["refs"].reverse()
    before = copy.deepcopy(payload)
    with pytest.raises(ValueError, match=_DUPLICATE):
        GroundRoboticsMarkupRefPackage.from_dict(payload)
    assert payload == before


@pytest.mark.parametrize("rows", [[], [_row("first"), _row("second", 50)]])
def test_unique_or_empty_packages_roundtrip_without_id_or_order_changes(rows):
    package = _package(rows)
    payload = package.to_dict()
    assert GroundRoboticsMarkupRefPackage.from_dict(payload).to_dict() == payload
    assert [ref.markup_candidate_id for ref in package.refs] == [
        f"ground_robotics:source-a:obstacle:{row['obstacle_id']}" for row in rows
    ]
    assert package.schema_version == "ground-robotics-markup-refs.v1"


def test_same_raw_evidence_id_in_different_kinds_is_not_a_collision():
    package = map_ground_robotics_evidence_to_markup_refs(
        {"obstacles": [_row("box")], "hazards": [{"hazard_id": "box"}]},
        source_id="source-a",
    )
    assert [ref.markup_candidate_id for ref in package.refs] == [
        "ground_robotics:source-a:obstacle:box", "ground_robotics:source-a:hazard:box",
    ]


def test_uniqueness_is_package_local_and_does_not_restrict_explicit_ids():
    first = _package().refs[0]
    second = replace(first, markup_candidate_id=first.markup_candidate_id.upper())
    package = GroundRoboticsMarkupRefPackage(source_id="source-a", refs=(first, second))
    assert package.refs == (first, second)
    assert GroundRoboticsMarkupRefPackage(source_id="source-a", refs=(first,)).refs == (first,)


def test_caller_list_cannot_invalidate_checked_membership():
    ref = _package().refs[0]
    incoming = [ref]
    package = GroundRoboticsMarkupRefPackage(source_id="source-a", refs=incoming)
    incoming.append(ref)
    assert package.refs == (ref,)


@pytest.fixture
def stored(tmp_path):
    store = GroundRoboticsMarkupStore.at(tmp_path / "ground", session_id="session-a")
    package = _package([_row("first"), _row("second", 50)])
    path = store.root / store.persist_markup_refs(package).markup_refs_ref
    ref = package.refs[0]
    accepted = store.append_review_decision(GroundRoboticsReviewDecision(
        decision_id="accepted-first", source_id=package.source_id,
        markup_candidate_id=ref.markup_candidate_id,
        artifact_ref=ref.source_artifact_ref, decision="accepted",
    ))
    return store, package, path, accepted


@pytest.mark.parametrize("operation", ["read", "review", "prepare"])
def test_legacy_ambiguous_file_is_rejected_before_review_or_promotion(
    stored, monkeypatch, operation
):
    store, package, path, accepted = stored
    payload = package.to_dict()
    payload["refs"][1]["markup_candidate_id"] = accepted.markup_candidate_id
    path.write_text(json.dumps(payload), encoding="utf-8")
    before = _files(store.root)
    promotion = Mock(side_effect=AssertionError("ambiguous ID reached geometry builder"))
    monkeypatch.setattr(
        review_repository, "promote_ground_robotics_markup_ref_to_screen_element", promotion
    )
    with pytest.raises(ValueError, match=_DUPLICATE):
        if operation == "read":
            store.read_markup_refs(source_id="source-a")
        elif operation == "review":
            store.append_review_decision(replace(accepted, decision_id="new-review"))
        else:
            store.build_markup_promotion_patch(
                source_id="source-a", markup_candidate_id=accepted.markup_candidate_id
            )
    promotion.assert_not_called()
    assert store.list_review_decisions() == (accepted,)
    assert _files(store.root) == before


def test_unique_selection_preserves_exact_ref_and_review_at_promotion_boundary(
    stored, monkeypatch
):
    store, package, _, _ = stored
    chosen = package.refs[1]
    accepted = store.append_review_decision(GroundRoboticsReviewDecision(
        decision_id="accepted-second", source_id=package.source_id,
        markup_candidate_id=chosen.markup_candidate_id,
        artifact_ref=chosen.source_artifact_ref, decision="accepted",
    ))
    before = _files(store.root)

    class GeometryBoundaryReached(Exception):
        pass

    promotion = Mock(side_effect=GeometryBoundaryReached)
    monkeypatch.setattr(
        review_repository, "promote_ground_robotics_markup_ref_to_screen_element", promotion
    )
    reopened = GroundRoboticsMarkupStore.at(store.root, session_id=store.session_id)
    with pytest.raises(GeometryBoundaryReached):
        reopened.build_markup_promotion_patch(
            source_id="source-a", markup_candidate_id=chosen.markup_candidate_id
        )
    promotion.assert_called_once()
    assert promotion.call_args.args == (chosen, accepted)
    assert _files(store.root) == before
