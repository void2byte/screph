"""A review's explicit run_ref must identify its run_id before publication."""

from __future__ import annotations

from dataclasses import replace

import pytest

from screen_selector.cv.industrial.domain.actions import IndustrialAction, IndustrialActionStep
from screen_selector.cv.industrial.domain.markup import map_industrial_run_to_markup_refs
from screen_selector.cv.industrial.domain.plans import IndustrialCvPlan
from screen_selector.cv.industrial.domain.review import IndustrialReviewDecision
from screen_selector.cv.industrial.domain.runs import IndustrialCvRun
from screen_selector.cv.industrial.run_service import IndustrialStoreConfig, load_latest_industrial_run
from screen_selector.cv.industrial.store import IndustrialCvRunStore
from screen_selector.cv.industrial.store_artifacts import _write_json_atomic


@pytest.fixture
def two_runs(tmp_path):
    # Stored-boundary fixture: CV execution and store.persist are not simulated.
    store = IndustrialCvRunStore.at(tmp_path, session_id="session")
    store.layout.ensure()
    plan = IndustrialCvPlan(plan_id="plan", actions=(IndustrialAction(
        action_id="count", action_type="count_parts", source_ref="frame",
        steps=(
            IndustrialActionStep("threshold", "threshold_mask", {"threshold": 127}),
            IndustrialActionStep("find", "find_contours", {"area_min": 1.0}),
            IndustrialActionStep("measure", "measure_contour", {"selection_policy": "all"}),
            IndustrialActionStep("emit", "emit_result"),
        ),
    ),))
    _write_json_atomic(tmp_path / "plans/plan.json", plan.to_dict())
    candidates = {}
    for run_id in ("first", "second"):
        run = IndustrialCvRun(
            run_id=run_id, plan_id="plan", status="completed",
            outputs={"count": {"data": {"industrial": {"measurements": [{
                "measurement_id": "contour_001", "kind": "contour",
                "bbox_px": {"x": 1, "y": 1, "width": 2, "height": 2},
            }]}}}},
            artifact_refs={"markup_refs": "artifacts/markup_refs.json"},
        )
        package = map_industrial_run_to_markup_refs(run)
        run_ref = f"runs/{run_id}/run.json"
        package_ref = f"runs/{run_id}/artifacts/markup_refs.json"
        _write_json_atomic(tmp_path / run_ref, {**run.to_dict(), "plan_ref": "../../plans/plan.json"})
        _write_json_atomic(tmp_path / package_ref, package.to_dict())
        store.run._update_manifest(
            source_refs=(), plan_ref="plans/plan.json", run_ref=run_ref,
            markup_refs_ref=package_ref,
        )
        candidates[run_id] = package.refs[0].markup_candidate_id
    return store, candidates, IndustrialStoreConfig.create(tmp_path, "session")


def _files(root):
    return {path.relative_to(root): path.read_bytes() for path in root.rglob("*") if path.is_file()}


@pytest.mark.parametrize("wrong_run_id", ["first", "unknown"])
@pytest.mark.parametrize("outcome", ["accepted", "rejected", "needs_rework"])
def test_explicit_ref_cannot_redirect_review_and_corrected_retry_works(two_runs, wrong_run_id, outcome):
    store, candidates, config = two_runs
    previous = store.append_review_decision(IndustrialReviewDecision(
        decision_id="previous", run_id="first", artifact_ref="artifacts/markup_refs.json",
        decision="accepted", markup_candidate_id=candidates["first"],
    ))
    invalid = IndustrialReviewDecision(
        decision_id="next", run_id=wrong_run_id, run_ref="runs/second/run.json",
        artifact_ref="artifacts/markup_refs.json", decision=outcome,
        markup_candidate_id=candidates["second"],
    )
    before = _files(config.root)

    with pytest.raises(ValueError, match="run_id"):
        store.append_review_decision(invalid)

    assert _files(config.root) == before
    assert store.list_review_decisions() == (previous,)
    assert store.list_review_decision_audits() == ()
    # The failed attempt must not consume decision_id or require manual cleanup.
    saved = store.append_review_decision(replace(invalid, run_id="second"))
    assert saved.run_ref == "runs/second/run.json"
    assert saved.decision == outcome
    assert store.list_review_decisions() == (previous, saved)
    loaded = load_latest_industrial_run(config)
    assert loaded.review == saved.to_dict()
    assert loaded.review_audit == {}


@pytest.mark.parametrize("explicit_ref", [False, True])
@pytest.mark.parametrize("audited", [False, True])
def test_matching_run_binding_preserves_explicit_and_inferred_paths(two_runs, explicit_ref, audited):
    store, candidates, config = two_runs
    metadata = {"audit": {
        "confirmed": True, "confirmation_id": "confirmation",
        "actor": "review-test", "confirmed_at": "2026-09-20T00:00:00+00:00",
        "context_revision": "revision", "markup_refs_ref": "artifacts/markup_refs.json",
    }} if audited else {}
    saved = store.append_review_decision(IndustrialReviewDecision(
        decision_id="valid", run_id="second",
        run_ref="runs/second/run.json" if explicit_ref else "",
        artifact_ref="artifacts/markup_refs.json", decision="accepted",
        markup_candidate_id=candidates["second"], metadata=metadata,
    ))

    assert saved.run_ref == "runs/second/run.json"
    loaded = load_latest_industrial_run(config)
    assert loaded.run["run_id"] == "second"
    assert loaded.review == saved.to_dict()
    if audited:
        assert loaded.review_audit["decision_id"] == saved.decision_id
        assert loaded.review_audit["run_ref"] == saved.run_ref
        assert loaded.review_audit["persistence"]["status"] == "persisted"
    else:
        assert loaded.review_audit == {}
