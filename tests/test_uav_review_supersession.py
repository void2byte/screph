"""New persisted promotion must not reuse an acceptance later revoked by review."""

from __future__ import annotations

from dataclasses import replace
import json
from pathlib import Path

import pytest

from screen_selector.cv.uav.domain.manifests import UavCvSessionManifest
from screen_selector.cv.uav.domain.markup import UavMarkupRef, UavMarkupRefPackage
from screen_selector.cv.uav.domain.review import UavReviewDecision
from screen_selector.cv.uav.domain.runs import UavCvRun
from screen_selector.cv.uav import store as store_module
from screen_selector.cv.uav.store import UavCvRunStore, _latest_accepted_review_for_candidate


RUN_ID = "run_1"
RUN_REF = "runs/run_1/run.json"
CANDIDATE_ID = "candidate-a"
ARTIFACT_REF = "artifacts/markup_refs.json"


def _decision(decision_id: str, state: str, **changes) -> UavReviewDecision:
    fields = {
        "decision_id": decision_id,
        "decision": state,
        "run_id": RUN_ID,
        "run_ref": RUN_REF,
        "artifact_ref": ARTIFACT_REF,
        "markup_candidate_id": CANDIDATE_ID,
        "created_at": "2026-09-20T00:00:00+00:00",
    }
    fields.update(changes)
    return UavReviewDecision(**fields)


def _resolve(rows: tuple[UavReviewDecision, ...]) -> UavReviewDecision | None:
    return _latest_accepted_review_for_candidate(
        rows, run_id=RUN_ID, run_ref=RUN_REF,
        markup_candidate_id=f" {CANDIDATE_ID} ",
    )


@pytest.mark.parametrize("state", ["rejected", "needs_rework"])
@pytest.mark.parametrize("run_ref", [RUN_REF, ""])
def test_latest_matching_refusal_revokes_acceptance(state, run_ref):
    rows = (
        _decision("accepted-before", "accepted"),
        _decision("revoked", state, run_ref=run_ref),
    )
    before = [row.to_dict() for row in rows]
    assert _resolve(rows) is None
    assert [row.to_dict() for row in rows] == before


@pytest.mark.parametrize("changes", [
    {"run_id": "run_2"},
    {"run_ref": "runs/another/run.json"},
    {"markup_candidate_id": "candidate-b"},
    {"markup_candidate_id": "CANDIDATE-A"},
    {"markup_candidate_id": "", "target_ref": "artifact-only"},
])
def test_other_identity_does_not_change_matching_decision(changes):
    accepted = _decision("a", "accepted")
    assert _resolve((accepted, _decision("other", "rejected", **changes))) is accepted
    revoked = _decision("b", "needs_rework")
    assert _resolve((accepted, revoked, _decision("other", "accepted", **changes))) is None


@pytest.mark.parametrize("state", ["rejected", "needs_rework"])
def test_reacceptance_returns_new_decision_and_its_edited_geometry(state):
    latest = _decision(
        "new-acceptance", "accepted",
        edited_geometry={"space": "frame_px", "bbox": {"x": 3, "y": 4, "width": 5, "height": 6}},
    )
    assert _resolve((_decision("old", "accepted"), _decision("no", state), latest)) is latest


def test_append_order_not_timestamps_defines_current_decision():
    later_timestamp = _decision("old", "accepted", created_at="2030-01-01T00:00:00Z")
    last_append = _decision("new", "rejected", created_at="2000-01-01T00:00:00Z")
    assert _resolve((later_timestamp, last_append)) is None
    assert _resolve((last_append, later_timestamp)) is later_timestamp


def test_no_matching_acceptance():
    assert _resolve(()) is None
    assert _resolve((_decision("no", "rejected"),)) is None
    assert _resolve((_decision("other", "accepted", run_id="run_2"),)) is None


@pytest.fixture
def persisted_store(tmp_path: Path) -> UavCvRunStore:
    """Write a typed run/package fixture; actual CV runner/persist is not exercised."""
    store = UavCvRunStore.at(tmp_path / "uav", session_id="review-session")
    store.layout.ensure()
    refs = []
    for run_id in (RUN_ID, "run_2"):
        run_ref = f"runs/{run_id}/run.json"
        refs.append(run_ref)
        run_path = store.layout.root / run_ref
        package_path = run_path.parent / ARTIFACT_REF
        package_path.parent.mkdir(parents=True)
        package = UavMarkupRefPackage(
            run_id=run_id, plan_id="plan_1",
            refs=tuple(
                UavMarkupRef(
                    markup_candidate_id=candidate_id,
                    evidence_kind="detection", evidence_id=candidate_id,
                    run_id=run_id, action_id="detect", type_id="OBJECT_CANDIDATE",
                    frame_id="frame_1", source_artifact_ref=ARTIFACT_REF,
                    geometry={"space": "frame_px", "bbox": {"x": 1, "y": 2, "width": 3, "height": 4}},
                )
                for candidate_id in (CANDIDATE_ID, "candidate-b")
            ),
        )
        package_path.write_text(json.dumps(package.to_dict()), encoding="utf-8")
        run = UavCvRun(
            run_id=run_id, plan_id="plan_1", status="completed",
            artifact_refs={"markup_refs": ARTIFACT_REF},
        )
        run_path.write_text(json.dumps(run.to_dict()), encoding="utf-8")
    manifest = UavCvSessionManifest(session_id=store.session_id, run_refs=tuple(refs))
    store.layout.manifest_path.write_text(json.dumps(manifest.to_dict()), encoding="utf-8")
    return store


class _PromotionBoundaryReached(RuntimeError):
    """Stop before geometry construction; never return a fake successful patch."""


@pytest.fixture
def promotion_boundary(monkeypatch):
    calls = []

    def stop(ref, decision, **kwargs):
        calls.append((ref, decision, kwargs))
        raise _PromotionBoundaryReached

    monkeypatch.setattr(store_module, "promote_uav_markup_ref_to_canonical_markup", stop)
    return calls


def _file_bytes(store: UavCvRunStore) -> dict[str, bytes]:
    return {
        p.relative_to(store.layout.root).as_posix(): p.read_bytes()
        for p in store.layout.root.rglob("*") if p.is_file()
    }


@pytest.mark.parametrize("state", ["rejected", "needs_rework"])
@pytest.mark.parametrize("operation", ["create", "update"])
def test_persisted_refusal_blocks_new_promotion_before_geometry(
    persisted_store, promotion_boundary, state, operation,
):
    store = persisted_store
    store.append_review_decision(_decision("a", "accepted"))
    kwargs = {
        "run_id": RUN_ID, "markup_candidate_id": CANDIDATE_ID,
        "operation": operation, "target_ref": "canonical-target",
        "expected_target_revision": "sha256:" + "a" * 64 if operation == "update" else "",
    }
    # Positive control: the same real store path reaches the geometry boundary.
    with pytest.raises(_PromotionBoundaryReached):
        store.build_markup_promotion_patch(**kwargs)
    assert promotion_boundary[-1][1].decision_id == "a"
    promotion_boundary.clear()
    store.append_review_decision(_decision("b", state))
    before = _file_bytes(store)
    reopened = UavCvRunStore.at(store.layout.root, session_id=store.session_id)
    with pytest.raises(ValueError, match="requires an accepted review decision"):
        reopened.build_markup_promotion_patch(**kwargs)
    assert promotion_boundary == []
    assert [row.decision_id for row in reopened.list_review_decisions()] == ["a", "b"]
    assert _file_bytes(store) == before


@pytest.mark.parametrize("state", ["rejected", "needs_rework"])
def test_persisted_reacceptance_and_unrelated_reviews_select_current_candidate(
    persisted_store, promotion_boundary, state,
):
    store = persisted_store
    for decision in (_decision("a", "accepted"), _decision("b", state)):
        store.append_review_decision(decision)
    newest = _decision("c", "accepted", edited_geometry={"bbox": {"x": 9, "y": 8, "width": 7, "height": 6}})
    resolved = store.append_review_decision(newest)
    store.append_review_decision(_decision("other-candidate", "rejected", markup_candidate_id="candidate-b"))
    store.append_review_decision(_decision("other-run", "rejected", run_id="run_2", run_ref="runs/run_2/run.json"))
    before = _file_bytes(store)
    reopened = UavCvRunStore.at(store.layout.root, session_id=store.session_id)
    with pytest.raises(_PromotionBoundaryReached):
        reopened.build_markup_promotion_patch(run_id=RUN_ID, markup_candidate_id=CANDIDATE_ID)
    ref, decision, _ = promotion_boundary[-1]
    assert ref.markup_candidate_id == CANDIDATE_ID
    assert decision.to_dict() == resolved.to_dict()
    assert decision.edited_geometry == newest.edited_geometry
    assert _file_bytes(store) == before


def test_failed_duplicate_append_does_not_revoke_acceptance(persisted_store, promotion_boundary):
    store = persisted_store
    accepted = store.append_review_decision(_decision("same-id", "accepted"))
    before = _file_bytes(store)
    with pytest.raises(FileExistsError):
        store.append_review_decision(replace(accepted, decision="rejected"))
    assert _file_bytes(store) == before
    with pytest.raises(_PromotionBoundaryReached):
        store.build_markup_promotion_patch(run_id=RUN_ID, markup_candidate_id=CANDIDATE_ID)
    assert promotion_boundary[-1][1].decision == "accepted"
