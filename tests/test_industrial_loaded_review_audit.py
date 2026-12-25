"""A restored review must not borrow the persisted audit of another decision."""

from __future__ import annotations

import pytest

from screen_selector.cv.industrial.domain.actions import IndustrialAction, IndustrialActionStep
from screen_selector.cv.industrial.domain.markup import map_industrial_run_to_markup_refs
from screen_selector.cv.industrial.domain.plans import IndustrialCvPlan
from screen_selector.cv.industrial.domain.review import IndustrialReviewDecision
from screen_selector.cv.industrial.domain.runs import IndustrialCvRun
from screen_selector.cv.industrial.run_service import IndustrialStoreConfig, load_latest_industrial_run
from screen_selector.cv.industrial.store import IndustrialCvRunStore
from screen_selector.cv.industrial.store_artifacts import _write_json_atomic, _write_jsonl_atomic


@pytest.fixture
def saved_run(tmp_path):
    # Stored-boundary fixture, not a claim that a CV pipeline was executed.
    store = IndustrialCvRunStore.at(tmp_path, session_id="session")
    store.layout.ensure()
    plan = IndustrialCvPlan(plan_id="plan", actions=(IndustrialAction(
        action_id="count", action_type="count_parts", source_ref="frame",
        steps=(
            IndustrialActionStep("threshold", "threshold_mask", {"method": "fixed", "threshold": 127}),
            IndustrialActionStep("find", "find_contours", {"area_min": 1.0}),
            IndustrialActionStep("measure", "measure_contour", {"selection_policy": "all", "units": "px"}),
            IndustrialActionStep("emit", "emit_result"),
        ),
    ),))
    run = IndustrialCvRun(
        run_id="run", plan_id=plan.plan_id, status="completed",
        outputs={"count": {"data": {"industrial": {"measurements": [
            {"measurement_id": f"contour_{index}", "kind": "contour",
             "bbox_px": {"x": index * 3, "y": 0, "width": 2, "height": 2}}
            for index in range(2)
        ]}}}},
        artifact_refs={"markup_refs": "artifacts/markup_refs.json"},
    )
    package = map_industrial_run_to_markup_refs(run)
    run_ref = "runs/run/run.json"
    package_ref = "runs/run/artifacts/markup_refs.json"
    _write_json_atomic(tmp_path / "plans/plan.json", plan.to_dict())
    _write_json_atomic(tmp_path / run_ref, {**run.to_dict(), "plan_ref": "../../plans/plan.json"})
    _write_json_atomic(tmp_path / package_ref, package.to_dict())
    store.run._update_manifest(
        source_refs=(), plan_ref="plans/plan.json", run_ref=run_ref,
        markup_refs_ref=package_ref,
    )
    return store, package.refs, IndustrialStoreConfig.create(tmp_path, "session")


def _review(store, candidate, decision_id, outcome="accepted", *, audited=True):
    metadata = {"audit": {
        "confirmed": True, "confirmation_id": f"confirm-{decision_id}",
        "actor": "review-test", "confirmed_at": "2026-09-20T00:00:00+00:00",
        "context_revision": "revision", "markup_refs_ref": "artifacts/markup_refs.json",
    }} if audited else {}
    return store.append_review_decision(IndustrialReviewDecision(
        decision_id=decision_id, run_id="run", run_ref="runs/run/run.json",
        artifact_ref="artifacts/markup_refs.json", decision=outcome,
        markup_candidate_id=candidate.markup_candidate_id, metadata=metadata,
    ))


def _files(root):
    return {path.relative_to(root): path.read_bytes() for path in root.rglob("*") if path.is_file()}


@pytest.mark.parametrize("outcome", ["accepted", "rejected", "needs_rework"])
@pytest.mark.parametrize("candidate_index", [0, 1], ids=["same-candidate", "other-candidate"])
def test_latest_unaudited_review_does_not_inherit_old_audit(saved_run, outcome, candidate_index):
    store, candidates, config = saved_run
    _review(store, candidates[0], "first")
    latest = _review(store, candidates[candidate_index], "latest", outcome, audited=False)
    before = _files(config.root)

    loaded = load_latest_industrial_run(config)

    assert loaded.review == latest.to_dict()
    assert loaded.review_audit == {}
    assert [row.decision_id for row in store.list_review_decision_audits()] == ["first"]
    assert _files(config.root) == before


@pytest.mark.parametrize("reverse_audits", [False, True], ids=["append-order", "separate-audit-order"])
def test_loaded_audit_belongs_to_latest_decision(saved_run, reverse_audits):
    store, candidates, config = saved_run
    _review(store, candidates[0], "first")
    latest = _review(store, candidates[1], "latest", "rejected")
    audits = store.list_review_decision_audits()
    expected = audits[-1].to_dict()
    if reverse_audits:
        # Valid persisted rows in a different audit order; decisions stay unchanged.
        _write_jsonl_atomic(store.review._review_audits_path(), [row.to_dict() for row in reversed(audits)])
    before = _files(config.root)

    loaded = load_latest_industrial_run(config)

    assert loaded.review == latest.to_dict()
    assert loaded.review_audit == {
        **expected,
        "persistence": {"status": "persisted", "ref": f"review/audits.jsonl#{expected['audit_id']}"},
    }
    assert _files(config.root) == before


def test_run_without_reviews_has_no_review_audit(saved_run):
    store, _candidates, config = saved_run
    before = _files(config.root)
    loaded = load_latest_industrial_run(config)
    assert loaded.run["run_id"] == "run"
    assert loaded.review == {}
    assert loaded.review_audit == {}
    assert store.list_review_decisions() == ()
    assert _files(config.root) == before
