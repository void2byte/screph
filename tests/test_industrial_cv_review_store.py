import json

import pytest

from screen_selector.cv.industrial.domain.actions import (
    IndustrialAction,
    IndustrialActionStep,
)
from screen_selector.cv.industrial.domain.inputs import IndustrialInputBundle
from screen_selector.cv.industrial.domain.plans import IndustrialCvPlan
from screen_selector.cv.industrial.domain.review import IndustrialReviewDecision
from screen_selector.cv.industrial.execution.runner import IndustrialCvPlanRunner
from screen_selector.cv.industrial.store import IndustrialCvRunStore
from screen_selector.cv.region_correction import RegionCorrectionSession


def _image():
    import cv2
    import numpy as np

    image = np.zeros((48, 80, 3), dtype=np.uint8)
    cv2.rectangle(image, (10, 8), (38, 30), (255, 255, 255), -1)
    return image


def _plan() -> IndustrialCvPlan:
    return IndustrialCvPlan(
        plan_id="plan_review",
        actions=[
            IndustrialAction(
                action_id="action_review",
                action_type="measure_distance",
                source_ref="frame_1",
                steps=[
                    IndustrialActionStep(
                        id="threshold",
                        step_type="threshold_mask",
                        params={"method": "fixed", "threshold": 100},
                    ),
                    IndustrialActionStep(
                        id="contours",
                        step_type="find_contours",
                        params={"area_min": 10},
                    ),
                    IndustrialActionStep(id="emit", step_type="emit_result"),
                ],
            )
        ],
    )


def _run(*, run_id: str):
    inputs = IndustrialInputBundle.from_frames({"frame_1": _image()})
    return IndustrialCvPlanRunner().run_plan(_plan(), inputs, run_id=run_id)


def _store(tmp_path):
    return IndustrialCvRunStore.at(
        tmp_path / "industrial_cv",
        session_id="session_review",
    )


def _decision(*, decision_id: str, run_id: str, run_ref: str, artifact_ref: str):
    return IndustrialReviewDecision(
        decision_id=decision_id,
        run_id=run_id,
        run_ref=run_ref,
        artifact_ref=artifact_ref,
        decision="accepted",
        notes="checked",
        training_performed_by_screph=False,
    )


def test_industrial_review_append_is_available_as_candidate_evidence(tmp_path):
    store = _store(tmp_path)
    result = _run(run_id="run_review_blocked")
    stored = store.persist(result)
    run_payload = json.loads(
        (store.layout.root / stored.run_ref).read_text(encoding="utf-8")
    )
    artifact_ref = run_payload["artifact_refs"]["report"]

    resolved = store.append_review_decision(
        _decision(
            decision_id="review_evidence_000001",
            run_id="run_review_blocked",
            run_ref=stored.run_ref,
            artifact_ref=artifact_ref,
        )
    )

    assert resolved.metadata["workflow_bypass"] is False
    assert resolved.metadata["decision_scope"] == "candidate_evidence"
    assert (store.layout.root / "review" / "decisions.jsonl").exists()


def test_industrial_review_append_is_append_only_and_preserves_related_files(tmp_path):
    store = _store(tmp_path)
    result = _run(run_id="run_review")
    stored = store.persist(result)
    run_payload = json.loads(
        (store.layout.root / stored.run_ref).read_text(encoding="utf-8")
    )
    artifact_ref = run_payload["artifact_refs"]["report"]

    run_path = store.layout.root / stored.run_ref
    plan_path = store.layout.root / stored.plan_ref
    trace_path = store.layout.root / stored.trace_ref
    run_before = run_path.read_bytes()
    plan_before = plan_path.read_bytes()
    trace_before = trace_path.read_bytes()

    first = _decision(
        decision_id="review_000001",
        run_id="run_review",
        run_ref=stored.run_ref,
        artifact_ref=artifact_ref,
    )
    second = IndustrialReviewDecision(
        decision_id="review_000002",
        run_id="run_review",
        run_ref=stored.run_ref,
        artifact_ref=artifact_ref,
        decision="rejected",
        notes="second pass",
        training_performed_by_screph=False,
    )

    resolved_first = store.append_review_decision(first)
    resolved_second = store.append_review_decision(second)

    decisions_path = store.layout.root / "review" / "decisions.jsonl"
    lines = decisions_path.read_text(encoding="utf-8").splitlines()

    assert [json.loads(line)["decision_id"] for line in lines] == [
        "review_000001",
        "review_000002",
    ]
    assert resolved_first.metadata["review_target"]["target_kind"] == "artifact_ref"
    assert resolved_first.metadata["review_target"]["target_ref"] == artifact_ref
    assert resolved_first.metadata["review_target"]["run_ref"] == stored.run_ref
    assert resolved_first.metadata["workflow_bypass"] is False
    assert resolved_first.metadata["decision_scope"] == "candidate_evidence"
    assert resolved_first.metadata["workflow_status"]["workflow_ready"] is False
    assert resolved_first.metadata["workflow_status"]["blocked_reason"] == (
        "industrial_core_workflow_not_ready"
    )
    assert store.list_review_decisions() == (resolved_first, resolved_second)
    assert run_path.read_bytes() == run_before
    assert plan_path.read_bytes() == plan_before
    assert trace_path.read_bytes() == trace_before


def test_industrial_review_append_persists_confirmation_audit_from_metadata(
    tmp_path,
):
    store = _store(tmp_path)
    result = _run(run_id="run_review_audit")
    stored = store.persist(result)
    run_payload = json.loads(
        (store.layout.root / stored.run_ref).read_text(encoding="utf-8")
    )
    artifact_ref = run_payload["artifact_refs"]["report"]
    decision = IndustrialReviewDecision(
        decision_id="review_audit_000001",
        run_id="run_review_audit",
        run_ref=stored.run_ref,
        artifact_ref=artifact_ref,
        decision="accepted",
        notes="checked with confirmation",
        metadata={
            "audit": {
                "confirmed": True,
                "actor_id": "operator_1",
                "confirmed_at": "2026-07-08T12:00:00Z",
                "context_revision": "sha256:review_audit_context",
                "confirmation_id": "confirm_review_audit_000001",
                "plan_id": "plan_review",
                "artifact_ref": artifact_ref,
                "source": "test.review_confirmation",
            }
        },
        training_performed_by_screph=False,
    )

    resolved = store.append_review_decision(decision)
    audits = store.list_review_decision_audits()
    audit_path = store.layout.root / "review" / "audits.jsonl"

    assert resolved.metadata["workflow_bypass"] is False
    assert resolved.metadata["decision_scope"] == "candidate_evidence"
    assert audit_path.exists()
    assert len(audits) == 1
    assert audits[0].audit_id == (
        "review_audit_000001_confirm_review_audit_000001"
    )
    assert audits[0].decision_id == resolved.decision_id
    assert audits[0].run_ref == stored.run_ref
    assert audits[0].artifact_ref == artifact_ref
    assert audits[0].actor == "operator_1"
    assert audits[0].metadata["workflow_bypass"] is False
    assert json.loads(audit_path.read_text(encoding="utf-8").splitlines()[0])[
        "audit_id"
    ] == audits[0].audit_id


def test_industrial_review_append_rejects_mismatched_audit_artifact(tmp_path):
    store = _store(tmp_path)
    result = _run(run_id="run_review_audit_mismatch")
    stored = store.persist(result)
    run_payload = json.loads(
        (store.layout.root / stored.run_ref).read_text(encoding="utf-8")
    )
    artifact_ref = run_payload["artifact_refs"]["report"]
    decision = IndustrialReviewDecision(
        decision_id="review_audit_mismatch",
        run_id="run_review_audit_mismatch",
        run_ref=stored.run_ref,
        artifact_ref=artifact_ref,
        decision="accepted",
        metadata={
            "audit": {
                "confirmed": True,
                "actor_id": "operator_1",
                "confirmed_at": "2026-07-08T12:00:00Z",
                "context_revision": "sha256:review_audit_context",
                "confirmation_id": "confirm_review_audit_mismatch",
                "plan_id": "plan_review",
                "artifact_ref": "artifacts/missing.json",
                "source": "test.review_confirmation",
            }
        },
        training_performed_by_screph=False,
    )

    with pytest.raises(ValueError, match="artifact_ref"):
        store.append_review_decision(
            decision,
        )

    assert not (store.layout.root / "review" / "decisions.jsonl").exists()
    assert not (store.layout.root / "review" / "audits.jsonl").exists()


def test_industrial_review_rejects_unknown_run_ref_and_empty_decision_id(tmp_path):
    store = _store(tmp_path)
    stored = store.persist(_run(run_id="run_review"))
    run_payload = json.loads((store.layout.root / stored.run_ref).read_text(encoding="utf-8"))
    artifact_ref = run_payload["artifact_refs"]["report"]

    with pytest.raises(ValueError, match="unknown run_id"):
        store.append_review_decision(
            IndustrialReviewDecision(
                decision_id="review_000003",
                run_id="run_review",
                run_ref="runs/missing/run.json",
                artifact_ref=artifact_ref,
                decision="accepted",
                notes="",
                training_performed_by_screph=False,
            )
        )

    with pytest.raises(ValueError, match="decision_id"):
        store.append_review_decision(
            IndustrialReviewDecision(
                decision_id="",
                run_id="run_review",
                run_ref=stored.run_ref,
                artifact_ref=artifact_ref,
                decision="accepted",
                notes="",
                training_performed_by_screph=False,
            )
        )


def test_industrial_review_decision_to_dict_matches_contract():
    decision = IndustrialReviewDecision(
        decision_id="review_000004",
        run_id="run_review",
        run_ref="runs/run_review/run.json",
        artifact_ref="runs/run_review/artifacts/measurements.json",
        decision="accepted",
        notes="reviewed",
        training_performed_by_screph=False,
    )

    payload = decision.to_dict()

    assert payload["schema_version"] == "industrial-cv-review-decision.v2"
    assert payload["decision_id"] == "review_000004"
    assert payload["artifact_ref"] == "runs/run_review/artifacts/measurements.json"
    assert payload["decision"] == "accepted"
    assert payload["notes"] == "reviewed"
    assert payload["training_performed_by_screph"] is False
    assert payload["run_id"] == "run_review"
    assert payload["run_ref"] == "runs/run_review/run.json"


def test_industrial_corrected_review_uses_shared_artifact_and_atomic_owner(
    tmp_path,
):
    import numpy as np

    store = _store(tmp_path)
    stored = store.persist(_run(run_id="run_corrected_review"))
    run_payload = json.loads(
        (store.layout.root / stored.run_ref).read_text(encoding="utf-8")
    )
    artifact_ref = run_payload["artifact_refs"]["report"]
    mask = np.zeros((24, 32), np.uint8)
    mask[4:19, 7:25] = 255
    session = RegionCorrectionSession(
        mask,
        base_candidate_digest="a" * 64,
        source_token={
            "canonical_source_ref": "industrial-source",
            "source_revision": 3,
        },
        pane_id="primary",
        mode_revision="industrial:1",
    )
    correction, payload = session.build_artifact(
        corrected_artifact_ref="review/artifacts/industrial_corrected.png"
    )
    decision = IndustrialReviewDecision(
        decision_id="industrial_corrected_1",
        run_id="run_corrected_review",
        run_ref=stored.run_ref,
        artifact_ref=artifact_ref,
        decision="accepted",
        region_correction=correction,
    )

    with pytest.raises(ValueError, match="publish_corrected"):
        store.append_review_decision(decision)

    published = store.publish_corrected_review_decision(decision, payload)

    assert published.region_correction == correction
    assert store.list_review_decisions() == (published,)
    assert (
        store.layout.root / correction.corrected_artifact_ref
    ).read_bytes() == payload


def test_industrial_corrected_publish_rolls_back_artifact_on_decision_conflict(
    tmp_path,
):
    import numpy as np

    store = _store(tmp_path)
    stored = store.persist(_run(run_id="run_corrected_conflict"))
    run_payload = json.loads(
        (store.layout.root / stored.run_ref).read_text(encoding="utf-8")
    )
    artifact_ref = run_payload["artifact_refs"]["report"]
    existing = store.append_review_decision(
        _decision(
            decision_id="industrial_duplicate",
            run_id="run_corrected_conflict",
            run_ref=stored.run_ref,
            artifact_ref=artifact_ref,
        )
    )
    mask = np.zeros((12, 14), np.uint8)
    mask[2:10, 3:11] = 255
    session = RegionCorrectionSession(
        mask,
        base_candidate_digest="b" * 64,
        source_token={"canonical_source_ref": "industrial-source"},
        pane_id="primary",
        mode_revision="industrial:1",
    )
    correction, payload = session.build_artifact(
        corrected_artifact_ref="review/artifacts/conflicting_corrected.png"
    )
    conflicting = IndustrialReviewDecision(
        decision_id=existing.decision_id,
        run_id=existing.run_id,
        run_ref=existing.run_ref,
        artifact_ref=existing.artifact_ref,
        decision="accepted",
        region_correction=correction,
    )

    with pytest.raises(FileExistsError, match="already exists"):
        store.publish_corrected_review_decision(conflicting, payload)

    assert store.list_review_decisions() == (existing,)
    assert not (store.layout.root / correction.corrected_artifact_ref).exists()
