from __future__ import annotations

from collections.abc import Iterable

import cv2
import numpy as np

from screen_selector.cv.industrial.domain.actions import (
    IndustrialAction,
    IndustrialActionStep,
)
from screen_selector.cv.agent_contracts import (
    CVModeAgentCommand,
    CVModeAgentSnapshotRequest,
)
from screen_selector.cv.industrial.domain.inputs import IndustrialInputBundle
from screen_selector.cv.industrial.domain.markup import map_industrial_run_to_markup_refs
from screen_selector.cv.industrial.domain.coordinates import SpatialContract
from screen_selector.cv.industrial.domain.plans import IndustrialCvPlan
from screen_selector.cv.industrial.execution.runner import (
    IndustrialCvPlanRunner,
    IndustrialCvPlanRunnerConfig,
)
from screen_selector.cv.industrial.agent_provider import (
    IndustrialCvAgentProvider,
)


def _industrial_image() -> np.ndarray:
    image = np.zeros((96, 128, 3), dtype=np.uint8)
    cv2.rectangle(image, (18, 20), (64, 60), (255, 255, 255), -1)
    cv2.circle(image, (86, 44), 10, (255, 255, 255), -1)
    return image


def _plan(*, spatial: SpatialContract | None = None) -> IndustrialCvPlan:
    return IndustrialCvPlan(
        plan_id="industrial-plan",
        spatial=spatial or SpatialContract(),
        actions=(
            IndustrialAction(
                action_id="ia-measure",
                action_type="measure_distance",
                source_ref="frame",
                steps=(
                    IndustrialActionStep(
                        id="threshold",
                        step_type="threshold_mask",
                        params={"method": "fixed", "threshold": 100},
                    ),
                    IndustrialActionStep(id="contours", step_type="find_contours"),
                    IndustrialActionStep(
                        id="measure",
                        step_type="measure_contour",
                        params={"units": "mm"},
                    ),
                    IndustrialActionStep(
                        id="tolerance",
                        step_type="check_tolerance",
                        params={
                            "measurement": "width",
                            "units": "mm",
                            "nominal": 23.0,
                            "tolerance_minus": 0.5,
                            "tolerance_plus": 0.5,
                        },
                    ),
                    IndustrialActionStep(id="emit", step_type="emit_result"),
                ),
            ),
        ),
    )


def _runner_run(plan: IndustrialCvPlan):
    inputs = plan.actions[0].source_ref
    return IndustrialCvPlanRunner(
        IndustrialCvPlanRunnerConfig(allow_side_effect_steps=True)
    ).run_plan(
        plan,
        IndustrialInputBundle.from_frames({inputs: _industrial_image()}),
    )


def _valid_measurement_plan() -> IndustrialCvPlan:
    return _plan(
        spatial=SpatialContract(
            mm_per_pixel=0.5,
        )
    )


def _component_markup_plan() -> IndustrialCvPlan:
    return IndustrialCvPlan(
        plan_id="industrial-markup-plan",
        spatial=SpatialContract(mm_per_pixel=0.5),
        actions=(
            IndustrialAction(
                action_id="ia-markup",
                action_type="measure_component",
                source_ref="frame",
                steps=(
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
                ),
            ),
        ),
    )


def _flatten_values(value):
    if isinstance(value, dict):
        for item in value.values():
            yield from _flatten_values(item)
    elif isinstance(value, (list, tuple, set)):
        for item in value:
            yield from _flatten_values(item)
    else:
        yield value


def test_provider_exposes_industrial_mode_and_readonly_snapshot_shape():
    provider = IndustrialCvAgentProvider()
    plan = _plan()

    snapshot = provider.build_snapshot(plan=plan)

    assert provider.cv_mode == "industrial"
    assert snapshot["cv_mode"] == "industrial"
    assert snapshot["workflow"]["surface"] == "industrial_cv_workspace"
    assert snapshot["workflow"]["maturity"] == "foundation"
    assert snapshot["workflow"]["workflow_ready"] is False
    assert snapshot["workflow"]["blocked_reason"] == (
        "industrial_core_workflow_not_ready"
    )
    assert snapshot["industrial"]["workflow"] == snapshot["workflow"]
    assert "industrial_core_workflow_not_ready" in snapshot["warnings"]
    assert snapshot["industrial"]["action_count"] == 1
    assert snapshot["industrial"]["source_refs"] == ["frame"]
    assert snapshot["foundation_capabilities"] == [
        "cv.industrial.explain_context",
        "cv.industrial.validate_plan",
        "cv.industrial.explain_spatial_contract",
        "cv.industrial.explain_measurement",
        "cv.industrial.explain_tolerance_result",
        "cv.industrial.summarize_run",
        "cv.industrial.list_presets",
        "cv.industrial.recommend_preset",
        "cv.industrial.create_plan_draft",
        "cv.industrial.create_preset_plan_draft",
        "cv.industrial.patch_plan_draft",
        "cv.industrial.create_review_draft",
        "cv.industrial.prepare_markup_promotion_patch",
    ]
    assert snapshot["workflow_gated_capabilities"] == [
        "cv.industrial.prepare_export_draft",
    ]
    assert "spatial_contract" in snapshot["industrial"]
    assert "terminal_export_types" in snapshot["industrial"]
    assert "diagnostic_codes" in snapshot["industrial"]
    assert "raw_image" not in snapshot
    assert "raw_mask" not in snapshot
    assert "image" not in snapshot["industrial"]
    assert "mask" not in snapshot["industrial"]
    assert not any(isinstance(item, np.ndarray) for item in _flatten_values(snapshot))


def test_provider_snapshot_includes_redacted_workspace_canonical_evidence():
    provider = IndustrialCvAgentProvider()
    plan = _plan()

    snapshot = provider.build_snapshot(
        CVModeAgentSnapshotRequest(
            plan=plan,
            workspace_context={
                "canonical_evidence": {
                    "available": True,
                    "state": "linked",
                    "target_kind": "element",
                    "target_ref": "industrial_assistant_element",
                    "element_id": "industrial_assistant_element",
                    "feature_id": "",
                    "selection_source": "selection",
                    "type_catalog_id": "industrial",
                    "type_id": "MEASUREMENT_ZONE",
                    "cv_mode": "industrial",
                    "run_id": "run_assistant_industrial",
                    "plan_id": "industrial-plan",
                    "hash_context_state": "ready",
                    "task_card_hash": "sha256:" + "a" * 64,
                    "pipeline_spec_hash": "sha256:" + "b" * 64,
                    "pipeline_spec_hash_schema": (
                        "industrial-pipeline-spec-hash.v1"
                    ),
                    "markup_candidate_id": "candidate_assistant",
                    "markup_refs_ref": (
                        "runs/run_assistant/artifacts/markup_refs.json"
                    ),
                    "source_artifact_ref": (
                        "C:/private/run_assistant/artifacts/source.png"
                    ),
                    "evidence_ref_count": 1,
                    "artifact_count": 2,
                    "artifact_present_count": 2,
                    "artifact_preview_error_count": 1,
                    "artifact_health": "C:/private/not-a-health",
                    "artifact_health_reason": "C:/private/not-a-reason",
                    "artifact_issue_counts": {
                        "C:/private/run_assistant/artifacts/source.json": 7,
                        "invalid_ref": 1,
                        "preview_error": 1,
                    },
                    "artifact_preview_kind_counts": {
                        "C:/private/run_assistant/artifacts/source.json": 9,
                        "image": 1,
                        "json_error": 1,
                    },
                    "artifact_statuses": [
                        {
                            "kind": "source_artifact",
                            "artifact_ref": (
                                "runs/run_assistant/artifacts/source.json"
                            ),
                            "resolved_path": (
                                "C:/private/run_assistant/artifacts/source.json"
                            ),
                            "status": "present",
                            "exists": True,
                            "metadata": {
                                "suffix": ".json",
                                "preview_kind": "json_error",
                                "preview_error": (
                                    "C:/private/run_assistant/artifacts/source.json"
                                ),
                            },
                        },
                        {
                            "kind": "source_image",
                            "artifact_ref": (
                                "C:/private/run_assistant/artifacts/source.png"
                            ),
                            "resolved_path": (
                                "C:/private/run_assistant/artifacts/source.png"
                            ),
                            "status": "present",
                            "exists": True,
                            "metadata": {
                                "suffix": ".png",
                                "preview_kind": "image",
                                "image_format": "png",
                                "image_width": 8,
                                "image_height": 6,
                            },
                        },
                    ],
                },
                "export_readiness": {
                    "available": True,
                    "state": "blocked",
                    "ready": False,
                    "terminal_export_types": [
                        "svg",
                        "C:/private/export/toolpath.dxf",
                    ],
                    "reasons": [
                        "canonical_evidence_artifact_health_blocked",
                        "workflow_not_ready",
                        "C:/private/export/toolpath.dxf",
                    ],
                    "canonical_evidence_available": True,
                    "canonical_evidence_health": "blocked",
                    "canonical_evidence_health_reason": "invalid_ref",
                    "canonical_evidence_issue_total": 2,
                }
            },
        )
    )

    evidence = snapshot["industrial"]["canonical_evidence"]
    artifact = evidence["artifact_statuses"][0]
    assert evidence["state"] == "linked"
    assert evidence["target_kind"] == "element"
    assert evidence["target_ref"] == "industrial_assistant_element"
    assert evidence["hash_context_state"] == "ready"
    assert evidence["task_card_hash"] == "sha256:" + "a" * 64
    assert evidence["pipeline_spec_hash"] == "sha256:" + "b" * 64
    assert evidence["source_artifact_ref"] == "invalid_ref"
    assert evidence["artifact_status_counts"] == {"present": 2}
    assert evidence["artifact_issue_counts"] == {
        "invalid_ref": 1,
        "preview_error": 1,
    }
    assert evidence["artifact_issue_total"] == 2
    assert evidence["artifact_health"] == "blocked"
    assert evidence["artifact_health_reason"] == "invalid_ref"
    assert evidence["artifact_invalid_ref_count"] == 1
    assert evidence["artifact_preview_error_count"] == 1
    assert evidence["artifact_preview_kinds"] == ["image", "json_error"]
    assert evidence["artifact_preview_kind_counts"] == {
        "image": 1,
        "json_error": 1,
    }
    assert "resolved_path" not in artifact
    assert artifact["metadata"]["preview_error"] is True
    image_artifact = evidence["artifact_statuses"][1]
    assert "resolved_path" not in image_artifact
    assert image_artifact["artifact_ref"] == "invalid_ref"
    assert image_artifact["metadata"]["preview_kind"] == "image"
    assert image_artifact["metadata"]["image_format"] == "png"
    assert image_artifact["metadata"]["image_width"] == 8
    assert image_artifact["metadata"]["image_height"] == 6
    assert "C:/private" not in repr(evidence)
    assert "canonical_evidence_artifact_health_blocked" in snapshot["warnings"]
    assert "canonical_evidence_preview_errors" in snapshot["warnings"]
    assert "canonical_evidence_invalid_artifact_refs" in snapshot["warnings"]
    export_readiness = snapshot["industrial"]["export_readiness"]
    assert export_readiness == {
        "available": True,
        "state": "blocked",
        "ready": False,
        "terminal_export_types": ["svg"],
        "reasons": [
            "canonical_evidence_artifact_health_blocked",
            "workflow_not_ready",
        ],
        "canonical_evidence_available": True,
        "canonical_evidence_health": "blocked",
        "canonical_evidence_health_reason": "invalid_ref",
        "canonical_evidence_issue_total": 2,
    }
    assert "export_readiness_blocked" in snapshot["warnings"]
    assert "export_readiness_not_ready" in snapshot["warnings"]
    assert (
        "export_readiness_canonical_evidence_artifact_health_blocked"
        in snapshot["warnings"]
    )
    assert "export_readiness_workflow_not_ready" in snapshot["warnings"]
    assert "C:/private" not in repr(export_readiness)


def test_provider_snapshot_includes_redacted_workspace_apply_preview():
    provider = IndustrialCvAgentProvider()

    snapshot = provider.build_snapshot(
        CVModeAgentSnapshotRequest(
            plan=_plan(),
            workspace_context={
                "promotion_patch": {
                    "available": True,
                    "apply_preview": {
                        "available": True,
                        "state": "invalid",
                        "operation": "Industrial canonical markup apply",
                        "target_kind": "feature",
                        "target_ref": "industrial_feature",
                        "blockers": [
                            "unsupported_canonical_target_kind",
                            "C:/private/apply",
                        ],
                        "duplicate_locations": [
                            "canvas.elements_cache",
                            "C:/private/canvas",
                        ],
                        "feature_id": "industrial_feature",
                        "markup_candidate_id": "candidate_apply",
                        "decision_id": "decision_apply",
                        "cv_mode": "industrial",
                        "type_namespace": "screph.industrial",
                        "type_catalog_id": "industrial",
                        "type_id": "MEASUREMENT_ZONE",
                        "create_elements": 0,
                        "create_features": 1,
                        "update_elements": 0,
                        "update_features": 2,
                        "delete_elements": 0,
                        "delete_features": 3,
                        "evidence_ref_count": 4,
                        "unsupported_canonical_target_kind": "region_id",
                        "artifact_check_state": "checked",
                        "artifact_health": "blocked",
                        "artifact_health_reason": "missing",
                        "artifact_issue_counts": {
                            "missing": 1,
                            "C:/private/apply": 9,
                        },
                        "artifact_status_counts": {
                            "missing": 1,
                            "C:/private/apply": 9,
                        },
                        "evidence_refs": [
                            {"artifact_ref": "C:/private/source.png"},
                        ],
                        "diff": {
                            "create_elements": [
                                {"id": "industrial_element", "raw": "payload"}
                            ],
                        },
                        "error": "C:/private/apply failed",
                    },
                }
            },
        )
    )

    apply_preview = snapshot["industrial"]["apply_preview"]
    assert apply_preview == {
        "available": True,
        "state": "invalid",
        "operation": "Industrial canonical markup apply",
        "target_kind": "feature",
        "target_ref": "industrial_feature",
        "element_id": "",
        "feature_id": "industrial_feature",
        "markup_candidate_id": "candidate_apply",
        "decision_id": "decision_apply",
        "cv_mode": "industrial",
        "type_namespace": "screph.industrial",
        "type_catalog_id": "industrial",
        "type_id": "MEASUREMENT_ZONE",
        "create_elements": 0,
        "create_features": 1,
        "update_elements": 0,
        "update_features": 2,
        "delete_elements": 0,
        "delete_features": 3,
        "evidence_ref_count": 4,
        "blockers": ["unsupported_canonical_target_kind"],
        "duplicate_locations": ["canvas.elements_cache"],
        "unsupported_canonical_target_kind": "region_id",
        "artifact_check_state": "checked",
        "artifact_health": "blocked",
        "artifact_health_reason": "missing",
        "artifact_issue_total": 1,
        "artifact_issue_counts": {"missing": 1},
        "artifact_status_counts": {"missing": 1},
        "error_present": True,
    }
    assert "apply_preview_invalid" in snapshot["warnings"]
    assert "apply_preview_unsupported_canonical_target_kind" in snapshot["warnings"]
    assert "apply_preview_artifact_health_blocked" in snapshot["warnings"]
    assert "apply_preview_error" in snapshot["warnings"]
    assert "C:/private" not in repr(apply_preview)


def test_provider_snapshot_accepts_redacted_top_level_apply_preview():
    provider = IndustrialCvAgentProvider()

    snapshot = provider.build_snapshot(
        CVModeAgentSnapshotRequest(
            plan=_plan(),
            workspace_context={
                "apply_preview": {
                    "available": True,
                    "state": "invalid",
                    "operation": "C:/private/apply",
                    "target_kind": "feature",
                    "target_ref": "C:/private/target",
                    "blockers": [
                        "unsupported_canonical_target_kind",
                        "C:/private/apply",
                    ],
                    "duplicate_locations": [
                        "canvas.elements_cache",
                        "C:/private/canvas",
                    ],
                    "element_id": "C:/private/element",
                    "feature_id": "C:/private/feature",
                    "markup_candidate_id": "candidate_apply",
                    "decision_id": "C:/private/decision",
                    "cv_mode": "industrial",
                    "type_namespace": "C:/private/type_namespace",
                    "type_catalog_id": "industrial",
                    "type_id": "MEASUREMENT_ZONE",
                    "unsupported_canonical_target_kind": "region_id",
                    "artifact_health": "warning",
                    "artifact_health_reason": "preview_error",
                    "artifact_issue_counts": {"preview_error": 1},
                    "artifact_status_counts": {"present": 1},
                    "error_present": True,
                },
            },
        )
    )

    apply_preview = snapshot["industrial"]["apply_preview"]
    assert apply_preview == {
        "available": True,
        "state": "invalid",
        "operation": "",
        "target_kind": "feature",
        "target_ref": "",
        "element_id": "",
        "feature_id": "",
        "markup_candidate_id": "candidate_apply",
        "decision_id": "",
        "cv_mode": "industrial",
        "type_namespace": "",
        "type_catalog_id": "industrial",
        "type_id": "MEASUREMENT_ZONE",
        "create_elements": 0,
        "create_features": 0,
        "update_elements": 0,
        "update_features": 0,
        "delete_elements": 0,
        "delete_features": 0,
        "evidence_ref_count": 0,
        "blockers": ["unsupported_canonical_target_kind"],
        "duplicate_locations": ["canvas.elements_cache"],
        "unsupported_canonical_target_kind": "region_id",
        "artifact_check_state": "",
        "artifact_health": "warning",
        "artifact_health_reason": "preview_error",
        "artifact_issue_total": 1,
        "artifact_issue_counts": {"preview_error": 1},
        "artifact_status_counts": {"present": 1},
        "error_present": True,
    }
    assert "apply_preview_invalid" in snapshot["warnings"]
    assert "apply_preview_unsupported_canonical_target_kind" in snapshot["warnings"]
    assert "apply_preview_artifact_health_warning" in snapshot["warnings"]
    assert "apply_preview_error" in snapshot["warnings"]
    assert "C:/private" not in repr(apply_preview)


def test_provider_snapshot_warns_from_canonical_evidence_artifact_counts():
    provider = IndustrialCvAgentProvider()

    snapshot = provider.build_snapshot(
        CVModeAgentSnapshotRequest(
            plan=_plan(),
            workspace_context={
                "canonical_evidence": {
                    "available": True,
                    "state": "degraded",
                    "artifact_count": 2,
                    "artifact_present_count": 1,
                    "artifact_missing_count": 1,
                    "artifact_statuses": [
                        {
                            "kind": "markup_refs",
                            "artifact_ref": (
                                "runs/run_assistant/artifacts/markup_refs.json"
                            ),
                            "status": "present",
                            "exists": True,
                        },
                        {
                            "kind": "source_artifact",
                            "artifact_ref": (
                                "runs/run_assistant/artifacts/missing.json"
                            ),
                            "status": "missing",
                            "exists": False,
                        },
                    ],
                }
            },
        )
    )

    evidence = snapshot["industrial"]["canonical_evidence"]
    assert evidence["artifact_status_counts"] == {
        "missing": 1,
        "present": 1,
    }
    assert evidence["artifact_issue_counts"] == {"missing": 1}
    assert evidence["artifact_issue_total"] == 1
    assert evidence["artifact_health"] == "blocked"
    assert evidence["artifact_health_reason"] == "missing"
    assert "canonical_evidence_degraded" in snapshot["warnings"]
    assert "canonical_evidence_artifact_health_blocked" in snapshot["warnings"]
    assert "canonical_evidence_missing_artifacts" in snapshot["warnings"]


def test_provider_snapshot_warns_for_preview_only_evidence_health():
    provider = IndustrialCvAgentProvider()

    snapshot = provider.build_snapshot(
        CVModeAgentSnapshotRequest(
            plan=_plan(),
            workspace_context={
                "canonical_evidence": {
                    "available": True,
                    "state": "linked",
                    "artifact_count": 1,
                    "artifact_present_count": 1,
                    "artifact_preview_error_count": 1,
                    "artifact_issue_counts": {"preview_error": 1},
                    "artifact_statuses": [
                        {
                            "kind": "diagnostics",
                            "artifact_ref": (
                                "runs/run_assistant/artifacts/diagnostics.json"
                            ),
                            "status": "present",
                            "exists": True,
                            "metadata": {
                                "suffix": ".json",
                                "preview_kind": "json_error",
                                "preview_error": "broken json",
                            },
                        },
                    ],
                }
            },
        )
    )

    evidence = snapshot["industrial"]["canonical_evidence"]
    assert evidence["artifact_health"] == "warning"
    assert evidence["artifact_health_reason"] == "preview_error"
    assert evidence["artifact_issue_counts"] == {"preview_error": 1}
    assert "canonical_evidence_artifact_health_warning" in snapshot["warnings"]
    assert "canonical_evidence_artifact_health_blocked" not in snapshot["warnings"]
    assert "canonical_evidence_preview_errors" in snapshot["warnings"]


def test_provider_validate_plan_reports_missing_world_transform():
    provider = IndustrialCvAgentProvider()
    plan = _plan()

    diagnostics = provider.validate_plan(plan)

    assert diagnostics["status"] == "invalid"
    assert any(
        item["code"] == "missing_world_transform"
        for item in diagnostics["diagnostics"]
    )


def test_provider_summarize_run_counts_measurements_decisions_artifacts_and_tolerance_status():
    provider = IndustrialCvAgentProvider()
    plan = _valid_measurement_plan()
    run = _runner_run(plan).run
    industrial = run.outputs["ia-measure"]["data"]["industrial"]
    industrial["measurements"] = [
        {
            "measurement_id": "m-1",
            "kind": "width",
            "status": "PASS",
        }
    ]
    industrial["decisions"] = [
        {
            "decision_id": "d-1",
            "kind": "nominal_tolerance",
            "status": "PASS",
            "passed": True,
        }
    ]
    industrial["artifacts"] = [
        {"type": "vector_export", "path": "artifacts/vector.svg"},
        {"type": "diagnostic_bundle", "path": "artifacts/diagnostics.json"},
    ]

    summary = provider.summarize_run(run)

    assert summary["measurement_summary"]["count"] == 1
    assert summary["tolerance_summary"]["count"] == 1
    assert len(summary["artifacts"]) >= 2
    assert summary["tolerance_summary"]["statuses"] == ["PASS"]
    assert summary["tolerance_summary"]["passed"] == 1
    assert summary["tolerance_summary"]["failed"] == 0


def test_provider_action_catalog_allows_plan_drafts_but_excludes_control_actions():
    provider = IndustrialCvAgentProvider()
    catalog = provider.action_catalog

    forbidden = {
        "cv.industrial.terminal_start",
        "cv.industrial.terminal_stop",
        "cv.industrial.emit_api",
        "cv.industrial.emit_plc",
        "cv.industrial.emit_gcode",
        "cv.industrial.control_action",
    }

    if isinstance(catalog, dict):
        catalog_items = set(catalog)
    elif isinstance(catalog, Iterable) and not isinstance(catalog, (str, bytes)):
        catalog_items = {
            item.get("kind", "") if isinstance(item, dict) else getattr(item, "kind", getattr(item, "action", str(item)))
            for item in catalog
        }
    else:
        catalog_items = {str(catalog)}

    assert "cv.industrial.create_plan_draft" in catalog_items
    assert "cv.industrial.create_preset_plan_draft" in catalog_items
    assert "cv.industrial.patch_plan_draft" in catalog_items
    assert "cv.industrial.create_review_draft" in catalog_items
    assert "cv.industrial.prepare_markup_promotion_patch" in catalog_items
    assert "cv.industrial.prepare_export_draft" in catalog_items
    assert forbidden.isdisjoint(catalog_items)
    gated = {
        item["kind"]
        for item in catalog
        if isinstance(item, dict) and item.get("workflow_ready_required")
    }
    assert gated == {
        "cv.industrial.prepare_export_draft",
    }


def test_provider_create_plan_draft_validates_and_returns_typed_plan_payload():
    provider = IndustrialCvAgentProvider()
    plan = _valid_measurement_plan()

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.industrial.create_plan_draft",
            payload={"draft_plan": plan.to_dict()},
        )
    )

    assert outcome.status == "preview"
    assert outcome.payload["draft_plan"]["plan_id"] == "industrial-plan"
    assert outcome.payload["validation"]["status"] == "ok"
    assert outcome.payload["context_revision"].startswith("sha256:")


def test_provider_create_plan_draft_apply_requires_context_revision():
    provider = IndustrialCvAgentProvider()
    plan = _valid_measurement_plan()

    outcome = provider.apply(
        CVModeAgentCommand(
            kind="cv.industrial.create_plan_draft",
            payload={"draft_plan": plan.to_dict()},
        )
    )

    assert outcome.status == "failed"
    assert outcome.diagnostics[0]["code"] == "agent.cv.context_stale"


def test_provider_create_plan_draft_normalizes_industrial_task_card():
    provider = IndustrialCvAgentProvider()
    plan = _valid_measurement_plan()

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.industrial.create_plan_draft",
            payload={
                "draft_plan": plan.to_dict(),
                "task_card": {
                    "task_id": "inspect_width",
                    "source_image_ref": "frame",
                    "task_goal": "Inspect the largest part width.",
                    "expected_target_type": "defect",
                    "selection_roi": {
                        "x": 1,
                        "y": 2,
                        "width": 30,
                        "height": 20,
                    },
                    "constraints": ["Do not control equipment."],
                    "units": "mm",
                    "spatial_contract": {"mm_per_pixel": 0.5},
                },
            },
        )
    )

    assert outcome.status == "preview"
    task_card = outcome.payload["task_card"]
    assert task_card["schema_version"] == "industrial-cv-task-card.v1"
    assert task_card["cv_mode"] == "industrial"
    assert task_card["type_catalog_id"] == "industrial"
    assert task_card["type_namespace"] == "screph.industrial"
    assert task_card["target_type"] == "DEFECT"
    assert task_card["source_ref"] == "frame"
    assert task_card["measurement_units"] == "mm"
    assert task_card["spatial"]["mm_per_pixel"] == 0.5
    assert not [
        item for item in outcome.diagnostics if item.get("severity") == "error"
    ]


def test_provider_create_plan_draft_rejects_cross_mode_task_card():
    provider = IndustrialCvAgentProvider()
    plan = _valid_measurement_plan()

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.industrial.create_plan_draft",
            payload={
                "draft_plan": plan.to_dict(),
                "task_card": {
                    "task_id": "gui_task",
                    "source_ref": "frame",
                    "goal": "Click a button.",
                    "target_type": "BUTTON",
                    "type_catalog_id": "gui_automation",
                },
            },
        )
    )

    assert outcome.status == "failed"
    assert outcome.diagnostics[0]["code"] == (
        "agent.cv.industrial.task_card_invalid"
    )
    assert "type_catalog_id" in outcome.diagnostics[0]["message"]


def test_provider_create_plan_draft_warns_when_task_intent_and_plan_diverge():
    provider = IndustrialCvAgentProvider()
    plan = _plan()

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.industrial.create_plan_draft",
            payload={
                "draft_plan": plan.to_dict(),
                "task_card": {
                    "task_id": "measure_gap",
                    "source_ref": "other_frame",
                    "goal": "Measure the part gap.",
                    "target_type": "MEASUREMENT_ZONE",
                    "measurement_units": "mm",
                },
            },
        )
    )

    assert outcome.status == "preview"
    diagnostic_codes = {item["code"] for item in outcome.diagnostics}
    assert (
        "agent.cv.industrial.task_card_plan_source_mismatch"
        in diagnostic_codes
    )
    assert (
        "agent.cv.industrial.task_card_metric_spatial_contract_missing"
        in diagnostic_codes
    )


def test_provider_lists_presets_with_target_and_safety_contracts():
    provider = IndustrialCvAgentProvider()

    outcome = provider.preview(
        CVModeAgentCommand(kind="cv.industrial.list_presets")
    )

    assert outcome.status == "preview"
    presets = {
        item["preset_id"]: item for item in outcome.payload["presets"]
    }
    assert presets["count_parts"]["target_type_ids"] == ["PART"]
    assert presets["count_parts"]["agent_draft_available"] is True
    assert presets["vector_from_contour"]["has_side_effects"] is True
    assert presets["vector_from_contour"]["agent_draft_available"] is False


def test_provider_recommends_safe_preset_without_creating_a_plan():
    provider = IndustrialCvAgentProvider()

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.industrial.recommend_preset",
            payload={
                "natural_language_task": "Посчитать детали в области",
                "task_card": {
                    "task_id": "count_parts",
                    "source_ref": "frame",
                    "goal": "Inspect parts.",
                    "target_type": "PART",
                },
            },
        )
    )

    assert outcome.status == "preview"
    selection = outcome.payload["preset_selection"]
    assert selection["selected_preset_id"] == "count_parts"
    assert selection["confidence"] == "high"
    assert selection["query_source"] == "natural_language_task"
    assert "draft_plan" not in outcome.payload


def test_provider_blocks_ambiguous_automatic_preset_draft():
    provider = IndustrialCvAgentProvider()

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.industrial.create_preset_plan_draft",
            payload={
                "task_card": {
                    "task_id": "inspect_part",
                    "source_ref": "frame",
                    "goal": "Inspect the selected region.",
                    "target_type": "PART",
                },
            },
        )
    )

    assert outcome.status == "blocked"
    assert outcome.payload["preset_selection"]["state"] == "ambiguous"
    assert outcome.diagnostics[0]["code"] == (
        "agent.cv.industrial.preset_selection_ambiguous"
    )


def test_provider_builds_preset_draft_from_unambiguous_text_intent():
    provider = IndustrialCvAgentProvider()

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.industrial.create_preset_plan_draft",
            payload={
                "natural_language_task": "Count the parts in this area.",
                "task_card": {
                    "task_id": "count_parts_from_text",
                    "source_ref": "frame",
                    "goal": "Inspect the selected parts.",
                    "target_type": "PART",
                    "roi": {
                        "space": "image_px",
                        "x": 2,
                        "y": 3,
                        "width": 24,
                        "height": 20,
                    },
                },
            },
        )
    )

    assert outcome.status == "preview"
    selection = outcome.payload["preset_selection"]
    assert selection["state"] == "selected"
    assert selection["selected_preset_id"] == "count_parts"
    assert selection["query_source"] == "natural_language_task"
    assert outcome.payload["draft_plan"]["metadata"][
        "preset_selection"
    ] == selection


def test_provider_builds_safe_preset_plan_and_canonical_pipeline_draft():
    provider = IndustrialCvAgentProvider()

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.industrial.create_preset_plan_draft",
            payload={
                "preset_id": "count_parts",
                "task_card": {
                    "task_id": "count_parts_in_roi",
                    "source_ref": "frame",
                    "goal": "Find and count parts in the selected area.",
                    "target_type": "PART",
                    "roi": {
                        "space": "image_px",
                        "x": 16,
                        "y": 12,
                        "width": 48,
                        "height": 56,
                    },
                },
            },
        )
    )

    assert outcome.status == "preview"
    assert outcome.payload["validation"]["status"] == "ok"
    assert outcome.payload["draft_plan"]["metadata"]["preset_id"] == (
        "count_parts"
    )
    assert outcome.payload["preset_selection"]["state"] == "explicit"
    assert outcome.payload["draft_plan"]["metadata"]["task_card"] == (
        outcome.payload["task_card"]
    )
    assert outcome.payload["draft_plan"]["metadata"][
        "task_card_hash"
    ].startswith("sha256:")
    assert outcome.payload["draft_plan"]["metadata"][
        "pipeline_spec_hash_schema"
    ] == "industrial-pipeline-spec-hash.v1"
    pipeline_hash = outcome.payload["draft_plan"]["metadata"][
        "pipeline_spec_hashes"
    ]["count_parts_in_roi-action"]
    assert pipeline_hash.startswith("sha256:")
    assert outcome.payload["task_card"]["target_type"] == "PART"
    pipeline = outcome.payload["pipeline_specs"][0]
    assert pipeline["action_id"] == "count_parts_in_roi-action"
    assert pipeline["bindings"] == [
        {
            "step_id": "roi_extract",
            "source": "action.roi",
            "space": "image_px",
            "geometry": {"x": 16, "y": 12, "width": 48, "height": 56},
        }
    ]
    spec = pipeline["pipeline_spec"]
    assert spec["json_role"] == "cv_linear_pipeline_spec"
    assert spec["cv_mode"] == "industrial"
    assert spec["metadata"]["pipeline_spec_hashes"][
        "count_parts_in_roi-action"
    ] == pipeline_hash
    assert [step["type"] for step in spec["steps"]] == [
        "roi_extract",
        "threshold_mask",
        "morphology",
        "find_contours",
        "measure_contour",
        "emit_result",
    ]
    assert spec["steps"][0]["params"] == {
        "x": 16,
        "y": 12,
        "width": 48,
        "height": 56,
    }


def test_provider_rejects_preset_that_cannot_produce_task_target_type():
    provider = IndustrialCvAgentProvider()

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.industrial.create_preset_plan_draft",
            payload={
                "preset_id": "count_parts",
                "task_card": {
                    "task_id": "find_defects",
                    "source_ref": "frame",
                    "goal": "Find defects in the selected area.",
                    "target_type": "DEFECT",
                    "roi": {
                        "space": "image_px",
                        "x": 0,
                        "y": 0,
                        "width": 32,
                        "height": 32,
                    },
                },
            },
        )
    )

    assert outcome.status == "failed"
    assert outcome.diagnostics[0]["code"] == (
        "agent.cv.industrial.preset_target_type_mismatch"
    )


def test_provider_rejects_side_effect_preset_for_agent_draft():
    provider = IndustrialCvAgentProvider()

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.industrial.create_preset_plan_draft",
            payload={
                "preset_id": "vector_from_contour",
                "task_card": {
                    "task_id": "vectorize_part",
                    "source_ref": "frame",
                    "goal": "Create a vector outline as evidence.",
                    "target_type": "TOOLPATH_ZONE",
                    "roi": {
                        "space": "image_px",
                        "x": 0,
                        "y": 0,
                        "width": 32,
                        "height": 32,
                    },
                },
            },
        )
    )

    assert outcome.status == "failed"
    assert outcome.diagnostics[0]["code"] == (
        "agent.cv.industrial.preset_side_effect_not_allowed"
    )


def test_provider_patch_plan_draft_rejects_stale_revision():
    provider = IndustrialCvAgentProvider()
    plan = _valid_measurement_plan()

    outcome = provider.apply(
        CVModeAgentCommand(
            kind="cv.industrial.patch_plan_draft",
            payload={
                "plan": plan,
                "replacement_plan": plan.to_dict(),
            },
            expected_context_revision="sha256:stale",
        )
    )

    assert outcome.status == "failed"
    assert outcome.diagnostics[0]["code"] == "agent.cv.context_stale"


def test_provider_create_review_draft_returns_typed_payload():
    provider = IndustrialCvAgentProvider()
    review_draft = {
        "schema_version": "industrial-cv-review-decision.v2",
        "decision_id": "review_000001",
        "run_id": "run_000001",
        "run_ref": "runs/run_000001/run.json",
        "artifact_ref": "runs/run_000001/report.json",
        "decision": "accepted",
        "notes": "checked",
        "training_performed_by_screph": False,
    }

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.industrial.create_review_draft",
            payload={"review_draft": review_draft},
        )
    )

    assert outcome.status == "preview"
    assert outcome.payload["review_draft"]["decision_id"] == "review_000001"
    assert outcome.payload["review_draft"]["decision"] == "accepted"


def test_provider_create_review_draft_rejects_invalid_payload():
    provider = IndustrialCvAgentProvider()

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.industrial.create_review_draft",
            payload={"review_draft": {"schema_version": "industrial-cv-review-decision.v2"}},
        )
    )

    assert outcome.status == "failed"
    assert outcome.diagnostics[0]["code"] == (
        "agent.cv.industrial.review_invalid"
    )


def test_provider_prepare_markup_promotion_patch_returns_project_patch():
    provider = IndustrialCvAgentProvider()
    run = _runner_run(_component_markup_plan()).run
    ref = next(
        item
        for item in map_industrial_run_to_markup_refs(run).refs
        if item.evidence_kind == "component"
    )
    review = {
        "schema_version": "industrial-cv-review-decision.v2",
        "decision_id": "review_promote_001",
        "run_id": run.run_id,
        "artifact_ref": "artifacts/measurements.json",
        "markup_candidate_id": ref.markup_candidate_id,
        "decision": "accepted",
        "notes": "Promote measurement zone.",
    }
    revision = provider.build_snapshot(run=run)["context_revision"]

    outcome = provider.apply(
        CVModeAgentCommand(
            kind="cv.industrial.prepare_markup_promotion_patch",
            expected_context_revision=revision,
            payload={
                "run": run,
                "markup_refs_ref": "artifacts/markup_refs.json",
                "review_decision": review,
                    "target_ref": "industrial_measurement_001",
            },
        )
    )

    assert outcome.status == "applied"
    patch = outcome.payload["promotion_patch"]
    assert patch["schema_version"] == "industrial-markup-promotion.v2"
    assert patch["apply_contract_schema_version"] == (
        "screph-canonical-markup-apply-plan.v2"
    )
    assert patch["target_kind"] == "element"
    assert patch["target_ref"] == "industrial_measurement_001"
    assert patch["operation"] == "create"
    assert patch["element_id"] == "industrial_measurement_001"
    assert patch["markup_candidate_id"] == ref.markup_candidate_id
    assert patch["markup_refs_ref"] == "artifacts/markup_refs.json"

    update_outcome = provider.apply(
        CVModeAgentCommand(
            kind="cv.industrial.prepare_markup_promotion_patch",
            expected_context_revision=revision,
            payload={
                "run": run,
                "markup_refs_ref": "artifacts/markup_refs.json",
                "review_decision": review,
                "target_ref": "industrial_measurement_001",
                "operation": "update",
                "expected_target_revision": "sha256:live-target-revision",
            },
        )
    )

    update_patch = update_outcome.payload["promotion_patch"]
    assert update_patch["operation"] == "update"
    assert update_patch["expected_target_revision"] == (
        "sha256:live-target-revision"
    )
    assert update_patch["operations"][0]["operation"] == "update"


def test_provider_prepare_markup_promotion_patch_rejects_unaccepted_review():
    provider = IndustrialCvAgentProvider()
    run = _runner_run(_component_markup_plan()).run
    ref = next(
        item
        for item in map_industrial_run_to_markup_refs(run).refs
        if item.evidence_kind == "component"
    )
    review = {
        "schema_version": "industrial-cv-review-decision.v2",
        "decision_id": "review_promote_rejected",
        "run_id": run.run_id,
        "artifact_ref": "artifacts/measurements.json",
        "markup_candidate_id": ref.markup_candidate_id,
        "decision": "rejected",
    }
    revision = provider.build_snapshot(run=run)["context_revision"]

    outcome = provider.apply(
        CVModeAgentCommand(
            kind="cv.industrial.prepare_markup_promotion_patch",
            expected_context_revision=revision,
            payload={"run": run, "review_decision": review},
        )
    )

    assert outcome.status == "failed"
    assert outcome.diagnostics[0]["code"] == (
        "agent.cv.industrial.markup_promotion_invalid"
    )


def test_provider_prepare_export_draft_blocks_until_workflow_is_ready():
    provider = IndustrialCvAgentProvider()
    export_draft = {
        "schema_version": "industrial-cv-export-manifest.v1",
        "session_id": "session_000001",
        "run_id": "run_000001",
        "run_ref": "runs/run_000001/run.json",
        "plan_ref": "plans/plan_000001.json",
        "source_refs": ["frame"],
        "artifacts": [
            {
                "artifact_key": "gcode_export",
                "artifact_ref": "runs/run_000001/artifacts/export.gcode",
                "format": "gcode",
                "media_type": "text/plain",
            }
        ],
        "review_required": True,
    }

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.industrial.prepare_export_draft",
            payload={"export_draft": export_draft},
        )
    )

    assert outcome.status == "blocked"
    assert outcome.diagnostics[0]["code"] == (
        "agent.cv.industrial.workflow_not_ready"
    )
    assert outcome.payload["blocked_reason"] == "industrial_core_workflow_not_ready"


def test_provider_prepare_export_draft_blocks_even_with_review_refs_until_workflow_is_ready():
    provider = IndustrialCvAgentProvider()
    export_draft = {
        "schema_version": "industrial-cv-export-manifest.v1",
        "session_id": "session_000001",
        "run_id": "run_000001",
        "run_ref": "runs/run_000001/run.json",
        "plan_ref": "plans/plan_000001.json",
        "source_refs": ["frame"],
        "artifacts": [
            {
                "artifact_key": "vector_export",
                "artifact_ref": "runs/run_000001/artifacts/export.svg",
                "format": "svg",
                "media_type": "image/svg+xml",
            }
        ],
        "review_required": True,
        "review_decision_refs": ["review/decisions.jsonl#review_000001"],
    }

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.industrial.prepare_export_draft",
            payload={"export_draft": export_draft},
        )
    )

    assert outcome.status == "blocked"
    assert outcome.diagnostics[0]["code"] == (
        "agent.cv.industrial.workflow_not_ready"
    )
