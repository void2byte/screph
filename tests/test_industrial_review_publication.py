"""A failed decision/audit publication must not authorize a later prepare."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from pathlib import Path

import pytest

from screen_selector.cv.industrial import review_repository as repository_module
from screen_selector.cv.industrial.domain.manifests import IndustrialCvArtifactLayout
from screen_selector.cv.industrial.domain.markup import (
    IndustrialMarkupRefPackage,
    map_industrial_run_to_markup_refs,
)
from screen_selector.cv.industrial.domain.review import IndustrialReviewDecision
from screen_selector.cv.industrial.domain.runs import IndustrialCvRun
from screen_selector.cv.industrial.review_repository import IndustrialReviewRepository
from screen_selector.cv.industrial.store_artifacts import (
    _read_json_object,
    _write_json_atomic,
)


def _decision(candidate, *, decision_id="next", outcome="accepted", run_ref):
    return IndustrialReviewDecision(
        decision_id=decision_id,
        run_id=candidate.run_id,
        run_ref=run_ref,
        artifact_ref="artifacts/markup_refs.json",
        markup_candidate_id=candidate.markup_candidate_id,
        decision=outcome,
        metadata={"audit": {
            "confirmed": True,
            "confirmation_id": f"confirm-{decision_id}",
            "actor": "review-test",
            "confirmed_at": "2026-09-20T00:00:00+00:00",
            "context_revision": "context-1",
            "markup_refs_ref": "artifacts/markup_refs.json",
        }},
    )


@pytest.fixture
def persisted_review(tmp_path):
    # Boundary fixture: real codecs/files/repository; no CV computation here.
    repo = IndustrialReviewRepository(IndustrialCvArtifactLayout(tmp_path), "session")
    repo.layout.ensure()
    run_ref = "runs/run/run.json"
    run = IndustrialCvRun(
        run_id="run", plan_id="plan", status="completed",
        outputs={action: {"data": {"industrial": {"measurements": [{
            "measurement_id": "contour_001", "kind": "contour",
            "bbox_px": {"x": index, "y": 0, "width": 2, "height": 2},
        }]}}} for index, action in enumerate(("first", "second"))},
        artifact_refs={"markup_refs": "artifacts/markup_refs.json"},
    )
    package = map_industrial_run_to_markup_refs(run)
    package_ref = "runs/run/artifacts/markup_refs.json"
    _write_json_atomic(tmp_path / run_ref, run.to_dict())
    _write_json_atomic(tmp_path / package_ref, package.to_dict())
    repo._update_manifest(
        source_refs=(), plan_ref="plans/plan.json", run_ref=run_ref,
        markup_refs_ref=package_ref,
    )
    return repo, package, run_ref


def _journals(repo):
    return tuple(
        path.read_bytes() if path.exists() else None
        for path in (repo._review_decisions_path(), repo._review_audits_path())
    )


def _fail_replacement(monkeypatch, repo, filename):
    destination = repo.layout.review_dir / filename
    original = Path.replace
    attempts = []

    def replace_file(path, target):
        # Only fail the normal journal publication, not the rollback writer.
        if Path(target) == destination and path.name == f".{filename}.tmp":
            attempts.append(filename)
            raise OSError("injected journal replacement failure")
        return original(path, target)

    monkeypatch.setattr(Path, "replace", replace_file)
    return attempts


@pytest.mark.parametrize("filename", ["decisions.jsonl", "audits.jsonl"])
@pytest.mark.parametrize("existing", [False, True], ids=["new", "existing"])
@pytest.mark.parametrize("outcome", ["accepted", "rejected", "needs_rework"])
def test_review_publication_failure_restores_journals_and_allows_retry(
    persisted_review, monkeypatch, filename, existing, outcome,
):
    repo, package, run_ref = persisted_review
    candidate = package.refs[0]
    if existing:
        repo.append_review_decision(_decision(
            candidate, decision_id="previous", run_ref=run_ref,
        ))
    before = _journals(repo)
    history = repo.list_review_decisions()
    audits = repo.list_review_decision_audits()
    decision = _decision(candidate, outcome=outcome, run_ref=run_ref)
    original_decision = deepcopy(decision.to_dict())

    with monkeypatch.context() as fault:
        attempts = _fail_replacement(fault, repo, filename)
        with pytest.raises(OSError, match="injected journal replacement failure"):
            repo.append_review_decision(decision)
    assert attempts == [filename]

    reopened = IndustrialReviewRepository(repo.layout, repo.session_id)
    assert _journals(reopened) == before
    assert reopened.list_review_decisions() == history
    assert reopened.list_review_decision_audits() == audits
    assert decision.to_dict() == original_decision

    saved = reopened.append_review_decision(decision)
    assert reopened.list_review_decisions() == (*history, saved)
    saved_audits = reopened.list_review_decision_audits()
    assert saved_audits[:-1] == audits
    assert saved_audits[-1].decision_id == saved.decision_id
    assert saved_audits[-1].decision == outcome
    assert saved_audits[-1].markup_candidate_id == candidate.markup_candidate_id
    after = _journals(reopened)
    with pytest.raises(FileExistsError):
        reopened.append_review_decision(decision)
    assert _journals(reopened) == after


class _ReachedPromotion(RuntimeError):
    pass


def _capture_promotion(monkeypatch):
    received = []

    def stop_before_geometry(ref, decision, **kwargs):
        received.append((ref, decision))
        raise _ReachedPromotion("existing geometry boundary")

    monkeypatch.setattr(
        repository_module, "promote_industrial_markup_ref_to_canonical_markup",
        stop_before_geometry,
    )
    return received


def test_failed_acceptance_is_not_available_to_prepare(persisted_review, monkeypatch):
    repo, package, run_ref = persisted_review
    first, second = package.refs
    repo.append_review_decision(_decision(first, decision_id="other", run_ref=run_ref))
    decision = _decision(second, run_ref=run_ref)
    received = _capture_promotion(monkeypatch)
    with monkeypatch.context() as fault:
        _fail_replacement(fault, repo, "audits.jsonl")
        with pytest.raises(OSError, match="injected journal replacement failure"):
            repo.append_review_decision(decision)

    reopened = IndustrialReviewRepository(repo.layout, repo.session_id)
    with pytest.raises(ValueError, match="requires an accepted review"):
        reopened.build_markup_promotion_patch(
            run_id=package.run_id, markup_candidate_id=second.markup_candidate_id,
        )
    assert received == []
    saved = reopened.append_review_decision(decision)
    with pytest.raises(_ReachedPromotion):
        reopened.build_markup_promotion_patch(
            run_id=package.run_id, markup_candidate_id=second.markup_candidate_id,
        )
    assert received == [(second, saved)]
    assert [row.decision_id for row in reopened.list_review_decisions()] == ["other", "next"]


def test_review_without_audit_keeps_single_journal_path(persisted_review, monkeypatch):
    repo, package, run_ref = persisted_review
    decision = replace(_decision(package.refs[0], run_ref=run_ref), metadata={})
    original = Path.read_bytes

    def read_bytes(path):
        if path == repo._review_audits_path():
            pytest.fail("Unaudited review must not depend on the audit journal.")
        return original(path)

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    saved = repo.append_review_decision(decision)
    assert repo.list_review_decisions() == (saved,)
    assert not repo._review_audits_path().exists()


def test_invalid_audit_is_rejected_before_journal_writes(persisted_review, monkeypatch):
    repo, package, run_ref = persisted_review
    decision = _decision(package.refs[0], run_ref=run_ref)
    decision.metadata["audit"]["context_revision"] = ""
    before = _journals(repo)

    def unexpected_append(*args, **kwargs):
        pytest.fail("Invalid review reached a journal writer.")

    monkeypatch.setattr(repository_module, "_append_jsonl", unexpected_append)
    with pytest.raises(ValueError, match="context_revision is required"):
        repo.append_review_decision(decision)
    assert _journals(repo) == before


def test_runner_persist_review_retry_preserves_selected_action(tmp_path, monkeypatch):
    # Full project test: real runner and run store. No fabricated run output.
    import numpy as np

    from screen_selector.cv.industrial.domain.actions import IndustrialAction, IndustrialActionStep
    from screen_selector.cv.industrial.domain.inputs import IndustrialFrameInput, IndustrialInputBundle
    from screen_selector.cv.industrial.domain.plans import IndustrialCvPlan
    from screen_selector.cv.industrial.execution.runner import IndustrialCvPlanRunner
    from screen_selector.cv.industrial.store import IndustrialCvRunStore

    plan = IndustrialCvPlan(plan_id="plan", actions=tuple(
        IndustrialAction(
            action_id=action, action_type="measure_distance", source_ref=f"frame-{index}",
            steps=(
                IndustrialActionStep(id="measure", step_type="measure_distance", params={
                    "x1": 0.0, "y1": 0.0, "x2": float(index + 1), "y2": 0.0, "units": "px",
                }),
                IndustrialActionStep(id="emit", step_type="emit_result"),
            ),
        ) for index, action in enumerate(("first", "second"))
    ))
    inputs = IndustrialInputBundle(frames=tuple(
        IndustrialFrameInput(
            source_ref=action.source_ref, image=np.full((4, 4), index, dtype=np.uint8),
            metadata={"capture": {"sample": index}},
        ) for index, action in enumerate(plan.actions)
    ))
    result = IndustrialCvPlanRunner().run_plan(plan, inputs, run_id="run")
    assert result.run.status == "completed", result.run.diagnostics
    store = IndustrialCvRunStore.at(tmp_path, session_id="session")
    stored = store.persist(result)
    run_payload = _read_json_object(tmp_path / stored.run_ref)
    assert tuple(run_payload["outputs"]) == ("first", "second")
    for index, action in enumerate(("first", "second")):
        output = run_payload["outputs"][action]
        assert output["source"]["source_ref"] == f"frame-{index}"
        assert output["source"]["content_hash"] == inputs.frames[index].content_hash
        assert output["source"]["metadata"] == {"capture": {"sample": index}}
        assert output["artifacts"]["industrial_result"]["measurements"][0]["value"] == index + 1
    package = IndustrialMarkupRefPackage.from_dict(
        _read_json_object(tmp_path / stored.markup_refs_ref)
    )
    assert [ref.action_id for ref in package.refs] == ["first", "second"]
    candidate = package.refs[1]
    decision = _decision(candidate, run_ref=stored.run_ref)
    received = _capture_promotion(monkeypatch)
    with monkeypatch.context() as fault:
        _fail_replacement(fault, store.review, "audits.jsonl")
        with pytest.raises(OSError, match="injected journal replacement failure"):
            store.append_review_decision(decision)
    reopened = IndustrialCvRunStore.at(tmp_path, session_id="session")
    with pytest.raises(ValueError, match="requires an accepted review"):
        reopened.build_markup_promotion_patch(
            run_id="run", markup_candidate_id=candidate.markup_candidate_id,
        )
    assert received == []
    saved = reopened.append_review_decision(decision)
    with pytest.raises(_ReachedPromotion):
        reopened.build_markup_promotion_patch(
            run_id="run", markup_candidate_id=candidate.markup_candidate_id,
        )
    assert received == [(candidate, saved)]
    assert received[0][0].properties["value"] == 2.0
    assert _read_json_object(tmp_path / stored.run_ref) == run_payload
