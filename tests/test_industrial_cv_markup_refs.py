import json
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from screen_selector.cv.industrial.agent_provider import IndustrialCvAgentProvider
from screen_selector.cv.industrial.domain.actions import (
    IndustrialAction,
    IndustrialActionStep,
)
from screen_selector.cv.industrial.domain.inputs import IndustrialInputBundle
from screen_selector.cv.industrial.domain.markup import map_industrial_run_to_markup_refs
from screen_selector.cv.industrial.domain.plans import IndustrialCvPlan
from screen_selector.cv.industrial.domain.promotion import (
    promote_industrial_markup_ref_to_canonical_markup,
)
from screen_selector.cv.industrial.domain.promotion_audit import (
    IndustrialPromotionApplyAudit,
)
from screen_selector.cv.industrial.domain.review import IndustrialReviewDecision
from screen_selector.cv.industrial.execution.runner import IndustrialCvPlanRunner
from screen_selector.cv.panel.industrial_workspace import (
    industrial_workspace_snapshot,
    prepare_industrial_cv_markup_promotion_patch,
)
from screen_selector.cv.industrial.store import IndustrialCvRunStore


class _SettingsManager:
    def __init__(self, values):
        self.values = dict(values)

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value


def _industrial_program_settings():
    return _SettingsManager(
        {
            "cv.app_mode": "industrial",
            "selector.app_mode": "industrial",
        }
    )


def _image() -> np.ndarray:
    image = np.zeros((64, 96, 3), dtype=np.uint8)
    cv2.rectangle(image, (12, 10), (42, 34), (255, 255, 255), -1)
    return image


def _plan() -> IndustrialCvPlan:
    return IndustrialCvPlan(
        plan_id="industrial_markup_plan",
        actions=[
            IndustrialAction(
                action_id="action_markup",
                action_type="measure_component",
                source_ref="frame_1",
                steps=[
                    IndustrialActionStep(
                        id="threshold",
                        step_type="threshold_mask",
                        params={"method": "fixed", "threshold": 100},
                    ),
                    IndustrialActionStep(
                        id="components",
                        step_type="connected_components",
                        params={"area_min": 10},
                    ),
                    IndustrialActionStep(
                        id="contours",
                        step_type="find_contours",
                        params={"area_min": 10},
                    ),
                    IndustrialActionStep(
                        id="measure",
                        step_type="measure_contour",
                        params={"selection_policy": "largest"},
                    ),
                    IndustrialActionStep(
                        id="tolerance",
                        step_type="check_tolerance",
                        params={
                            "measurement": "width",
                            "units": "px",
                            "nominal": 10.0,
                            "tolerance_minus": 0.5,
                            "tolerance_plus": 0.5,
                        },
                    ),
                ],
            )
        ],
    )


def _run(*, run_id: str):
    return IndustrialCvPlanRunner().run_plan(
        _plan(),
        IndustrialInputBundle.from_frames({"frame_1": _image()}),
        run_id=run_id,
    )


def test_industrial_run_maps_evidence_to_markup_candidates():
    result = _run(run_id="run_industrial_markup")

    package = map_industrial_run_to_markup_refs(
        result.run,
        artifact_refs={
            "components": "artifacts/components.jsonl",
            "measurements": "artifacts/measurements.jsonl",
            "decisions": "artifacts/decisions.jsonl",
        },
    )
    payload = package.to_dict()

    assert payload["schema_version"] == "industrial-markup-refs.v1"
    assert payload["cv_mode"] == "industrial"
    assert payload["type_catalog_id"] == "industrial"
    assert payload["summary"]["by_evidence_kind"] == {
        "component": 1,
        "measurement": 1,
        "decision": 1,
    }
    component = next(item for item in payload["refs"] if item["evidence_kind"] == "component")
    decision = next(item for item in payload["refs"] if item["evidence_kind"] == "decision")
    assert component["type_namespace"] == "screph.industrial"
    assert component["type_id"] == "PART"
    assert component["source_artifact_ref"] == "artifacts/components.jsonl"
    assert decision["type_id"] == "DEFECT"


def test_industrial_store_persists_markup_refs_as_mode_package_artifact(tmp_path):
    result = _run(run_id="run_industrial_markup_store")
    store = IndustrialCvRunStore.at(tmp_path / "industrial_cv", session_id="session_markup")

    stored = store.persist(result)

    run_payload = store.list_runs()[0]
    report = json.loads((store.layout.root / stored.report_ref).read_text(encoding="utf-8"))
    markup_payload = json.loads(
        (store.layout.root / stored.markup_refs_ref).read_text(encoding="utf-8")
    )
    manifest = store.read_manifest()

    assert stored.markup_refs_ref == "runs/run_industrial_markup_store/artifacts/markup_refs.json"
    assert run_payload["artifact_refs"]["markup_refs"] == "artifacts/markup_refs.json"
    assert report["markup_refs_ref"] == "artifacts/markup_refs.json"
    assert markup_payload["summary"]["candidate_count"] == 3
    assert manifest.metadata["type_catalog_id"] == "industrial"
    assert manifest.metadata["markup_refs_by_run"] == {
        "runs/run_industrial_markup_store/run.json": stored.markup_refs_ref,
    }


def test_industrial_assistant_snapshot_includes_markup_catalog_and_summary():
    result = _run(run_id="run_industrial_markup_assistant")
    provider = IndustrialCvAgentProvider()

    snapshot = provider.build_snapshot(plan=_plan(), run=result.run)

    assert snapshot["markup_type_catalog"]["catalog_id"] == "industrial"
    assert snapshot["workflow"]["maturity"] == "foundation"
    assert snapshot["workflow"]["workflow_ready"] is False
    assert snapshot["workflow"]["blocked_reason"] == (
        "industrial_core_workflow_not_ready"
    )
    assert "industrial_core_workflow_not_ready" in snapshot["warnings"]
    assert snapshot["industrial"]["markup"]["type_catalog_id"] == "industrial"
    assert snapshot["industrial"]["markup"]["candidate_count"] == 3
    assert snapshot["industrial"]["markup"]["by_evidence_kind"] == {
        "component": 1,
        "measurement": 1,
        "decision": 1,
    }


def test_industrial_workspace_snapshot_exposes_review_target_and_export_readiness():
    result = _run(run_id="run_industrial_workspace_readiness")
    run_payload = result.run.to_dict()
    run_payload["artifact_refs"] = {
        "markup_refs": "artifacts/markup_refs.json",
        "report": "artifacts/report.json",
        "trace": "trace.json",
        "diagnostics": "diagnostics.jsonl",
    }
    run_payload["diagnostics"] = [
        {
            "code": "missing_world_transform",
            "message": "Calibration is required for millimeter units.",
            "severity": "error",
            "plan_id": "industrial_markup_plan",
            "run_id": "run_industrial_workspace_readiness",
            "action_id": "action_measure",
            "step_id": "measure",
            "step_type": "measure_contour",
            "required": {
                "spatial_contract": "mm_per_pixel or world_transform",
            },
            "found": {
                "mm_per_pixel": 0.0,
                "world_transform": False,
            },
            "safe_action": "Configure and verify calibration before rerunning.",
        }
    ]
    package = map_industrial_run_to_markup_refs(
        result.run,
        artifact_refs=run_payload["artifact_refs"],
    ).to_dict()
    component_ref = next(
        item for item in package["refs"] if item["evidence_kind"] == "component"
    )
    panel = SimpleNamespace(
        settings_manager=_industrial_program_settings(),
        industrial_cv_plan=_plan().to_dict(),
        industrial_cv_run=run_payload,
        industrial_cv_markup_refs=package,
        industrial_cv_markup_refs_ref="artifacts/markup_refs.json",
        industrial_cv_review_decision={
            "schema_version": "industrial-cv-review-decision.v2",
            "decision_id": "review_industrial_workspace_readiness",
            "run_id": "run_industrial_workspace_readiness",
            "run_ref": "runs/run_industrial_workspace_readiness/run.json",
            "artifact_ref": "artifacts/markup_refs.json",
            "markup_candidate_id": component_ref["markup_candidate_id"],
            "decision": "accepted",
            "metadata": {
                "workflow_bypass": True,
                "workflow_status": {
                    "workflow_ready": False,
                    "blocked_reason": "industrial_core_workflow_not_ready",
                },
            },
        },
        industrial_cv_export_draft={
            "schema_version": "industrial-cv-export-manifest.v1",
            "session_id": "session_industrial_workspace_readiness",
            "run_id": "run_industrial_workspace_readiness",
            "run_ref": "runs/run_industrial_workspace_readiness/run.json",
            "plan_ref": "plans/industrial_markup_plan.json",
            "source_refs": ["frame_1"],
            "artifacts": [
                {
                    "artifact_key": "markup_refs",
                    "artifact_ref": "artifacts/markup_refs.json",
                    "artifact_role": "industrial_markup_refs",
                    "format": "json",
                    "media_type": "application/json",
                }
            ],
            "review_required": True,
            "review_decision_refs": [
                "review/decisions.jsonl#review_industrial_workspace_readiness"
            ],
            "markup_refs_ref": "artifacts/markup_refs.json",
            "type_catalog_id": "industrial",
            "metadata": {
                "workflow_bypass": True,
                "workflow_status": {
                    "workflow_ready": False,
                    "blocked_reason": "industrial_core_workflow_not_ready",
                },
            },
        },
        industrial_cv_collection_manifest={
            "schema_version": "industrial-cv-collection.v1",
            "session_id": "session_industrial_workspace_readiness",
            "samples": [
                {
                    "sample_id": "sample-run_industrial_workspace_readiness-s1",
                    "run_id": "run_industrial_workspace_readiness",
                    "label_trust": "reviewed",
                    "usable_for_ml": True,
                    "training_performed_by_screph": False,
                }
            ],
            "training_performed_by_screph": False,
            "metadata": {
                "collection_scope": "collection_only",
                "workflow_bypass": True,
                "workflow_status": {
                    "workflow_ready": False,
                    "blocked_reason": "industrial_core_workflow_not_ready",
                },
            },
        },
    )

    snapshot = industrial_workspace_snapshot(panel)

    assert snapshot["workflow"]["workflow_ready"] is False
    assert snapshot["program_runtime"] == {
        "schema_version": "program-mode-runtime.v1",
        "program_mode": "industrial",
        "cv_mode": "industrial",
        "selector_mode": "industrial",
        "aligned": True,
        "mode_runtime_ready": False,
        "ready": False,
        "primary_blocking_code": "industrial_core_workflow_not_ready",
        "blocking_reasons": 2,
    }
    assert snapshot["diagnostics"] == {
        "available": True,
        "count": 1,
        "errors": 1,
        "warnings": 0,
        "info": 0,
        "codes": ["missing_world_transform"],
        "contract_missing": 0,
        "rows": [
            {
                "code": "missing_world_transform",
                "message": "Calibration is required for millimeter units.",
                "severity": "error",
                "plan_id": "industrial_markup_plan",
                "run_id": "run_industrial_workspace_readiness",
                "action_id": "action_measure",
                "step_id": "measure",
                "step_type": "measure_contour",
                "required": {
                    "spatial_contract": "mm_per_pixel or world_transform",
                },
                "found": {
                    "mm_per_pixel": 0.0,
                    "world_transform": False,
                },
                "safe_action": (
                    "Configure and verify calibration before rerunning."
                ),
                "contract_complete": True,
            }
        ],
        "primary": {
            "code": "missing_world_transform",
            "message": "Calibration is required for millimeter units.",
            "severity": "error",
            "plan_id": "industrial_markup_plan",
            "run_id": "run_industrial_workspace_readiness",
            "action_id": "action_measure",
            "step_id": "measure",
            "step_type": "measure_contour",
            "required": {
                "spatial_contract": "mm_per_pixel or world_transform",
            },
            "found": {
                "mm_per_pixel": 0.0,
                "world_transform": False,
            },
            "safe_action": "Configure and verify calibration before rerunning.",
        },
    }
    assert snapshot["markup_refs"]["markup_refs_ref"] == "artifacts/markup_refs.json"
    assert snapshot["markup_refs"]["candidate_count"] == 3
    assert snapshot["review_draft"]["state"] == "decision"
    assert snapshot["review_draft"]["review_target"] == {
        "target_kind": "markup_candidate_ref",
        "target_ref": component_ref["markup_candidate_id"],
        "target_priority": 1,
        "artifact_ref": "artifacts/markup_refs.json",
        "run_ref": "runs/run_industrial_workspace_readiness/run.json",
    }
    assert snapshot["review_draft"]["workflow_bypass"] is True
    assert snapshot["review_draft"]["workflow_ready"] is False
    assert snapshot["review_draft"]["workflow_reason"] == (
        "industrial_core_workflow_not_ready"
    )
    assert snapshot["export_draft"]["type_catalog_id"] == "industrial"
    assert snapshot["export_draft"]["markup_refs_ref"] == "artifacts/markup_refs.json"
    assert snapshot["export_draft"]["workflow_bypass"] is True
    assert snapshot["export_draft"]["workflow_ready"] is False
    assert snapshot["export_draft"]["workflow_reason"] == (
        "industrial_core_workflow_not_ready"
    )
    assert snapshot["export_readiness"] == {
        "state": "blocked",
        "ready": False,
        "terminal_export_types": ["json"],
        "reasons": [
            "review_workflow_bypass",
            "export_workflow_bypass",
            "workflow_not_ready",
        ],
        "canonical_evidence_available": False,
        "canonical_evidence_health": "unknown",
        "canonical_evidence_health_reason": "unknown",
        "canonical_evidence_issue_total": 0,
    }
    assert snapshot["collection_manifest"] == {
        "available": True,
        "state": "restricted",
        "session_id": "session_industrial_workspace_readiness",
        "samples": 1,
        "reviewed_samples": 1,
        "usable_for_ml_samples": 1,
        "collection_scope": "collection_only",
        "training_performed_by_screph": False,
        "workflow_bypass": True,
        "workflow_ready": False,
        "workflow_reason": "industrial_core_workflow_not_ready",
        "safety_reasons": [
            "reviewed_workflow_bypass",
            "usable_for_ml_workflow_not_ready",
        ],
    }


def test_industrial_workspace_snapshot_blocks_invalid_review_target():
    panel = SimpleNamespace(
        industrial_cv_review_decision={
            "schema_version": "industrial-cv-review-decision.v2",
            "decision_id": "review_invalid_target",
            "run_id": "run_invalid_target",
            "artifact_ref": "artifacts/markup_refs.json",
            "decision": "accepted",
            "metadata": {
                "review_target": {
                    "target_kind": "artifact_ref",
                    "target_ref": "",
                    "target_priority": 2,
                }
            },
        },
        industrial_cv_export_draft={
            "schema_version": "industrial-cv-export-manifest.v1",
            "session_id": "session_invalid_target",
            "run_id": "run_invalid_target",
            "run_ref": "runs/run_invalid_target/run.json",
            "plan_ref": "plans/plan_invalid_target.json",
            "source_refs": ["frame_1"],
            "artifacts": [
                {
                    "artifact_key": "markup_refs",
                    "artifact_ref": "artifacts/markup_refs.json",
                    "artifact_role": "industrial_markup_refs",
                    "format": "json",
                    "media_type": "application/json",
                }
            ],
            "review_required": True,
            "review_decision_refs": ["review/decisions.jsonl#review_invalid_target"],
            "markup_refs_ref": "artifacts/markup_refs.json",
            "type_catalog_id": "industrial",
        },
    )

    snapshot = industrial_workspace_snapshot(panel)

    assert "target_ref is required" in snapshot["review_draft"]["review_target"]["error"]
    assert snapshot["export_readiness"]["ready"] is False
    assert "review_target_invalid" in snapshot["export_readiness"]["reasons"]


def test_industrial_workspace_snapshot_marks_training_collection_contract_invalid():
    panel = SimpleNamespace(
        industrial_cv_collection_manifest={
            "schema_version": "industrial-cv-collection.v1",
            "session_id": "session_invalid_collection",
            "samples": [
                {
                    "sample_id": "sample-invalid-collection-s1",
                    "label_trust": "reviewed",
                    "usable_for_ml": True,
                    "training_performed_by_screph": True,
                }
            ],
            "training_performed_by_screph": True,
            "metadata": {"collection_scope": "production_training"},
        }
    )

    collection = industrial_workspace_snapshot(panel)["collection_manifest"]

    assert collection["state"] == "invalid"
    assert collection["training_performed_by_screph"] is True
    assert collection["safety_reasons"] == [
        "collection_scope_invalid",
        "training_scope_violation",
        "usable_for_ml_workflow_not_ready",
        "workflow_status_missing",
    ]


def test_industrial_workspace_snapshot_exposes_incomplete_diagnostic_contract():
    panel = SimpleNamespace(
        industrial_cv_run={
            "schema_version": "industrial-cv-run.v1",
            "run_id": "run_incomplete_diagnostic",
            "status": "failed",
            "diagnostics": [
                {
                    "code": "legacy_runtime_error",
                    "message": "Legacy diagnostic without user guidance.",
                }
            ],
        }
    )

    diagnostics = industrial_workspace_snapshot(panel)["diagnostics"]

    assert diagnostics["errors"] == 1
    assert diagnostics["contract_missing"] == 1
    assert diagnostics["rows"][0]["contract_complete"] is False
    assert diagnostics["primary"]["safe_action"] == ""


def test_industrial_workspace_snapshot_exposes_persistence_diagnostic_without_run():
    panel = SimpleNamespace(
        industrial_cv_persistence_diagnostics=[
            {
                "code": "trace_write_failed",
                "message": "Industrial run trace could not be persisted.",
                "severity": "error",
                "plan_id": "plan_store",
                "run_id": "run_trace_write_failed",
                "required": {
                    "trace_artifact": "complete JSON trace before run persistence",
                },
                "found": {
                    "trace_ref": "runs/run_trace_write_failed/trace.json",
                    "error_type": "OSError",
                    "error": "trace storage is unavailable",
                },
                "safe_action": (
                    "Do not review or export this run. Correct trace serialization "
                    "or storage access, then rerun the Industrial plan."
                ),
                "diagnostic_source": "persistence",
            }
        ]
    )

    snapshot = industrial_workspace_snapshot(panel)

    assert snapshot["run"]["available"] is False
    assert snapshot["diagnostics"]["available"] is True
    assert snapshot["diagnostics"]["errors"] == 1
    assert snapshot["diagnostics"]["contract_missing"] == 0
    assert snapshot["diagnostics"]["primary"]["code"] == "trace_write_failed"
    assert snapshot["diagnostics"]["rows"][0]["diagnostic_source"] == "persistence"
    assert snapshot["diagnostics"]["rows"][0]["contract_complete"] is True


def test_industrial_markup_promotion_creates_screen_element_from_accepted_candidate():
    result = _run(run_id="run_industrial_markup_promote")
    package = map_industrial_run_to_markup_refs(
        result.run,
        artifact_refs={"components": "artifacts/components.jsonl"},
    )
    ref = next(item for item in package.refs if item.evidence_kind == "component")
    decision = IndustrialReviewDecision(
        decision_id="review_industrial_promote",
        run_id="run_industrial_markup_promote",
        artifact_ref=ref.source_artifact_ref,
        markup_candidate_id=ref.markup_candidate_id,
        decision="accepted",
        notes="Confirmed part.",
    )

    promotion = promote_industrial_markup_ref_to_canonical_markup(ref, decision)
    element = promotion.element
    patch = promotion.to_project_patch()

    assert element.id.startswith(
        "industrial_industrial_run_industrial_markup_promote_action_markup"
    )
    assert element.x1 == 12
    assert element.y1 == 10
    assert element.width == 31
    assert element.height == 25
    assert element.description_human == "Confirmed part."
    assert element.type_namespace == "screph.industrial"
    assert element.type_catalog_id == "industrial"
    assert element.type_id == "PART"
    assert element.properties["source"] == "industrial_markup_promotion"
    assert element.properties["markup_candidate_id"] == ref.markup_candidate_id
    assert element.properties["review"]["decision_id"] == "review_industrial_promote"
    assert patch["schema_version"] == "industrial-markup-promotion.v2"
    assert patch["target_kind"] == "element"
    assert patch["operations"][0]["payload"]["type_catalog_id"] == "industrial"
    assert patch["operations"][0]["payload"]["type_id"] == "PART"


def test_industrial_markup_promotion_rejects_candidate_mismatch():
    result = _run(run_id="run_industrial_markup_promote_mismatch")
    ref = next(
        item
        for item in map_industrial_run_to_markup_refs(result.run).refs
        if item.evidence_kind == "component"
    )
    decision = IndustrialReviewDecision(
        decision_id="review_industrial_promote_mismatch",
        run_id="run_industrial_markup_promote_mismatch",
        artifact_ref=ref.source_artifact_ref or "artifacts/components.jsonl",
        markup_candidate_id="industrial:other:candidate",
        decision="accepted",
    )

    with pytest.raises(ValueError, match="markup_candidate_id does not match"):
        promote_industrial_markup_ref_to_canonical_markup(ref, decision)


def test_industrial_store_builds_markup_promotion_patch_after_accepted_review(tmp_path):
    result = _run(run_id="run_industrial_markup_store_promote")
    store = IndustrialCvRunStore.at(
        tmp_path / "industrial_cv",
        session_id="session_markup_promote",
    )
    stored = store.persist(result)
    run_payload = store.list_runs()[0]
    markup_payload = json.loads(
        (store.layout.root / stored.markup_refs_ref).read_text(encoding="utf-8")
    )
    markup_ref = next(
        item for item in markup_payload["refs"] if item["evidence_kind"] == "component"
    )

    with pytest.raises(ValueError, match="requires an accepted review decision"):
        store.build_markup_promotion_patch(
            run_id="run_industrial_markup_store_promote",
            markup_candidate_id=markup_ref["markup_candidate_id"],
        )

    store.append_review_decision(
        IndustrialReviewDecision(
            decision_id="review_industrial_store_promote",
            run_id="run_industrial_markup_store_promote",
            artifact_ref=run_payload["artifact_refs"]["markup_refs"],
            markup_candidate_id=markup_ref["markup_candidate_id"],
            decision="accepted",
            notes="Promote this part.",
        ),
    )

    patch = store.build_markup_promotion_patch(
        run_id="run_industrial_markup_store_promote",
        markup_candidate_id=markup_ref["markup_candidate_id"],
        target_ref="part_promoted",
    )

    assert patch["schema_version"] == "industrial-markup-promotion.v2"
    assert patch["markup_refs_ref"] == (
        "runs/run_industrial_markup_store_promote/artifacts/markup_refs.json"
    )
    assert patch["element_id"] == "part_promoted"
    assert patch["markup_candidate_id"] == markup_ref["markup_candidate_id"]
    assert patch["decision_id"] == "review_industrial_store_promote"
    target = patch["operations"][0]["payload"]
    assert target["id"] == "part_promoted"
    assert target["description_human"] == "Promote this part."
    assert target["type_catalog_id"] == "industrial"
    assert target["properties"]["markup_refs_ref"] == patch["markup_refs_ref"]
    assert target["properties"]["mode_package_ref"] == patch["markup_refs_ref"]


def test_industrial_store_appends_promotion_apply_audit_append_only(tmp_path):
    result = _run(run_id="run_industrial_markup_store_apply_audit")
    store = IndustrialCvRunStore.at(
        tmp_path / "industrial_cv",
        session_id="session_markup_apply_audit",
    )
    stored = store.persist(result)
    run_payload = store.list_runs()[0]
    markup_payload = json.loads(
        (store.layout.root / stored.markup_refs_ref).read_text(encoding="utf-8")
    )
    markup_ref = next(
        item for item in markup_payload["refs"] if item["evidence_kind"] == "component"
    )
    decision = store.append_review_decision(
        IndustrialReviewDecision(
            decision_id="review_industrial_store_apply_audit",
            run_id="run_industrial_markup_store_apply_audit",
            run_ref=stored.run_ref,
            artifact_ref=run_payload["artifact_refs"]["markup_refs"],
            markup_candidate_id=markup_ref["markup_candidate_id"],
            decision="accepted",
            notes="Promote this part.",
            metadata={
                "audit": {
                    "plan_id": "industrial_markup_plan",
                    "markup_refs_ref": stored.markup_refs_ref,
                    "context_revision": "sha256:ctx_apply_audit",
                }
            },
        ),
    )
    audit = IndustrialPromotionApplyAudit.from_dict(
        {
            "schema_version": "industrial-markup-promotion-audit.v2",
            "audit_id": "applied_confirm_apply_audit",
            "status": "applied",
            "run_id": "run_industrial_markup_store_apply_audit",
            "run_ref": stored.run_ref,
            "plan_id": "industrial_markup_plan",
            "markup_refs_ref": stored.markup_refs_ref,
            "evidence_ref": (
                markup_ref.get("source_artifact_ref") or stored.markup_refs_ref
            ),
            "target_kind": "element",
            "target_ref": "part_promoted",
            "element_id": "part_promoted",
            "candidate_id": markup_ref["markup_candidate_id"],
            "decision_id": decision.decision_id,
            "patch_revision": "sha256:patch_apply_audit",
            "context_revision": "sha256:ctx_apply_audit",
            "confirmation_id": "confirm_apply_audit",
            "actor": "operator_1",
            "confirmed_at": "2026-07-08T12:00:00Z",
            "applied_at": "2026-07-08T12:00:01Z",
            "repair_note": "Manual repair required; automatic revert is not supported.",
            "revert_supported": False,
        }
    )

    persisted = store.append_promotion_apply_audit(
        audit,
    )
    rows = store.list_promotion_apply_audits()
    audit_path = store.layout.root / "promotion" / "apply_audits.jsonl"

    assert audit_path.exists()
    assert persisted.audit_id == "applied_confirm_apply_audit"
    assert persisted.run_ref == stored.run_ref
    assert persisted.metadata["workflow_bypass"] is False
    assert persisted.metadata["audit_scope"] == (
        "canonical_markup_apply_evidence"
    )
    assert rows == (persisted,)
    assert json.loads(audit_path.read_text(encoding="utf-8").splitlines()[0])[
        "audit_id"
    ] == "applied_confirm_apply_audit"
    with pytest.raises(FileExistsError, match="already exists"):
        store.append_promotion_apply_audit(
            audit,
        )


def test_industrial_store_rejects_promotion_apply_audit_without_accepted_review(
    tmp_path,
):
    result = _run(run_id="run_industrial_markup_store_apply_audit_reject")
    store = IndustrialCvRunStore.at(
        tmp_path / "industrial_cv",
        session_id="session_markup_apply_audit_reject",
    )
    stored = store.persist(result)
    markup_payload = json.loads(
        (store.layout.root / stored.markup_refs_ref).read_text(encoding="utf-8")
    )
    markup_ref = next(
        item for item in markup_payload["refs"] if item["evidence_kind"] == "component"
    )
    audit = IndustrialPromotionApplyAudit.from_dict(
        {
            "schema_version": "industrial-markup-promotion-audit.v2",
            "audit_id": "applied_confirm_without_review",
            "status": "applied",
            "run_id": "run_industrial_markup_store_apply_audit_reject",
            "run_ref": stored.run_ref,
            "plan_id": "industrial_markup_plan",
            "markup_refs_ref": stored.markup_refs_ref,
            "evidence_ref": (
                markup_ref.get("source_artifact_ref") or stored.markup_refs_ref
            ),
            "target_kind": "element",
            "target_ref": "part_promoted",
            "element_id": "part_promoted",
            "candidate_id": markup_ref["markup_candidate_id"],
            "decision_id": "review_missing",
            "patch_revision": "sha256:patch_without_review",
            "context_revision": "sha256:ctx_without_review",
            "confirmation_id": "confirm_without_review",
            "actor": "operator_1",
            "confirmed_at": "2026-07-08T12:00:00Z",
            "applied_at": "2026-07-08T12:00:01Z",
            "repair_note": "Manual repair required; automatic revert is not supported.",
        }
    )

    with pytest.raises(ValueError, match="requires an accepted review decision"):
        store.append_promotion_apply_audit(
            audit,
        )

    assert not (store.layout.root / "promotion" / "apply_audits.jsonl").exists()


def test_industrial_workspace_prepares_promotion_from_persisted_store(tmp_path):
    result = _run(run_id="run_industrial_workspace_persisted_promote")
    store = IndustrialCvRunStore.at(
        tmp_path / "industrial_cv",
        session_id="session_workspace_persisted",
    )
    stored = store.persist(result)
    run_payload = store.list_runs()[0]
    markup_payload = json.loads(
        (store.layout.root / stored.markup_refs_ref).read_text(encoding="utf-8")
    )
    markup_ref = next(
        item for item in markup_payload["refs"] if item["evidence_kind"] == "component"
    )
    store.append_review_decision(
        IndustrialReviewDecision(
            decision_id="review_industrial_workspace_persisted",
            run_id="run_industrial_workspace_persisted_promote",
            run_ref=stored.run_ref,
            artifact_ref=run_payload["artifact_refs"]["markup_refs"],
            markup_candidate_id=markup_ref["markup_candidate_id"],
            decision="accepted",
            notes="Promote persisted part.",
        ),
    )
    panel = SimpleNamespace(
        industrial_cv_store_root=tmp_path / "industrial_cv",
        industrial_cv_session_id="session_workspace_persisted",
    )

    patch = prepare_industrial_cv_markup_promotion_patch(panel)

    assert patch["markup_candidate_id"] == markup_ref["markup_candidate_id"]
    assert panel.industrial_cv_markup_promotion_patch == patch
    assert panel.industrial_cv_markup_refs_ref == stored.markup_refs_ref
    assert panel.industrial_cv_review_decision["decision"] == "accepted"


def test_industrial_store_export_accepts_markup_candidate_review_for_markup_refs(tmp_path):
    result = _run(run_id="run_industrial_markup_review_export")
    store = IndustrialCvRunStore.at(
        tmp_path / "industrial_cv",
        session_id="session_industrial_markup_review_export",
    )
    stored = store.persist(result)
    markup_payload = json.loads(
        (store.layout.root / stored.markup_refs_ref).read_text(encoding="utf-8")
    )
    markup_ref = next(
        item for item in markup_payload["refs"] if item["evidence_kind"] == "component"
    )
    run_payload = store.list_runs()[0]

    with pytest.raises(ValueError, match="requires review"):
        store.write_export_manifest(
            run_id="run_industrial_markup_review_export",
            artifact_keys=("markup_refs",),
            require_review=True,
        )

    decision = store.append_review_decision(
        IndustrialReviewDecision(
            decision_id="review_industrial_markup_export",
            run_id="run_industrial_markup_review_export",
            artifact_ref=run_payload["artifact_refs"]["report"],
            markup_candidate_id=markup_ref["markup_candidate_id"],
            decision="accepted",
        ),
    )

    export_ref = store.write_export_manifest(
        run_id="run_industrial_markup_review_export",
        artifact_keys=("markup_refs",),
        require_review=True,
        allow_workflow_not_ready=True,
    )
    export = store.read_export_manifest()

    assert decision.metadata["review_target"]["target_kind"] == (
        "markup_candidate_ref"
    )
    assert decision.metadata["workflow_bypass"] is False
    assert decision.metadata["decision_scope"] == "candidate_evidence"
    assert decision.metadata["workflow_status"]["blocked_reason"] == (
        "industrial_core_workflow_not_ready"
    )
    assert export_ref == "exports/export_manifest.json"
    assert export.review_decision_refs == ("review_industrial_markup_export",)
    assert export.metadata["workflow_bypass"] is True
    assert export.metadata["workflow_status"]["blocked_reason"] == (
        "industrial_core_workflow_not_ready"
    )
    assert export.artifacts[0]["artifact_key"] == "markup_refs"
