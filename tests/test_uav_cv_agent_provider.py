from __future__ import annotations

from collections.abc import Iterable

import numpy as np

from screen_selector.cv.agent_contracts import CVModeAgentCommand
from screen_selector.cv.uav.agent_provider import UavCvAgentProvider
from screen_selector.cv.uav.domain.actions import UavActionStep, UavMissionAction
from screen_selector.cv.uav.domain.exports import UavExportManifest
from screen_selector.cv.uav.domain.plans import UavCvPlan
from screen_selector.cv.uav.domain.sources import UavInputBundle, UavSourceBundle


def _catalog_kinds(catalog: object) -> set[str]:
    if isinstance(catalog, dict):
        return {str(key) for key in catalog}
    if isinstance(catalog, Iterable) and not isinstance(catalog, (str, bytes)):
        kinds: set[str] = set()
        for item in catalog:
            if isinstance(item, dict):
                kinds.add(str(item.get("kind", "")))
            else:
                kinds.add(str(getattr(item, "kind", item)))
        return kinds
    return {str(catalog)}


def _plan() -> UavCvPlan:
    return UavCvPlan(
        plan_id="uav-plan-001",
        mission_id="mission-001",
        source_bundle=UavSourceBundle(
            source_id="source-001",
            source_kind="image_file",
            frame_index_ref="frames/index.json",
            telemetry_ref="telemetry/ref.json",
            calibration_ref="calibration/ref.json",
            geo_transform_ref="geo/transform.json",
        ),
        actions=(
            UavMissionAction(
                action_id="mission-action-001",
                action_type="inspect",
                source_ref="frame-001",
                steps=(
                    UavActionStep(id="step-001", step_type="detect_objects"),
                ),
            ),
        ),
    )


def _inputs() -> UavInputBundle:
    return UavInputBundle.from_frames(
        {"frame-001": np.zeros((8, 8, 3), dtype=np.uint8)},
        timestamps_ms={"frame-001": 1000.0},
    )


def _review_draft_payload() -> dict:
    return {
        "schema_version": "uav-cv-review-decision.v2",
        "decision_id": "uav-review-000001",
        "run_id": "run-001",
        "run_ref": "runs/run-001/run.json",
        "artifact_ref": "runs/run-001/artifacts/export.geojson",
        "target_ref": "geo_obs_000001",
        "decision": "accepted",
        "notes": "checked",
    }


def _run_with_markup_candidate() -> dict:
    return {
        "schema_version": "uav-cv-run.v1",
        "run_id": "run-001",
        "plan_id": "uav-plan-001",
        "status": "completed",
        "artifact_refs": {
            "detections": "artifacts/detections.jsonl",
            "markup_refs": "artifacts/markup_refs.json",
        },
        "outputs": {
            "mission-action-001": {
                "data": {
                    "uav": {
                        "detections": [
                            {
                                "detection_id": "det-001",
                                "frame_id": "frame-001",
                                "class_label": "vehicle",
                                "bbox": {
                                    "x": 1,
                                    "y": 2,
                                    "width": 3,
                                    "height": 4,
                                },
                            }
                        ]
                    }
                }
            }
        },
        "diagnostics": [],
    }


def _export_draft_payload() -> dict:
    return {
        "schema_version": "uav-cv-export-manifest.v1",
        "session_id": "session-001",
        "run_id": "run-001",
        "run_ref": "runs/run-001/run.json",
        "plan_ref": "plans/plan-001.json",
        "source_refs": ["frame-001"],
        "artifacts": [
            {
                "artifact_key": "geojson_export",
                "artifact_ref": "runs/run-001/artifacts/export.geojson",
                "format": "geojson",
                "media_type": "application/geo+json",
            },
        ],
        "review_required": True,
        "review_decision_refs": ["review/decisions.jsonl#uav-review-000001"],
    }


def _assert_uav_workflow_blocked(outcome, kind: str) -> None:
    assert outcome.status == "blocked"
    assert outcome.payload["kind"] == kind
    assert outcome.payload["blocked_reason"] == "uav_core_workflow_not_ready"
    assert outcome.diagnostics[0]["code"] == "agent.cv.uav.workflow_not_ready"


def test_uav_provider_action_catalog_includes_plan_and_export_drafts_and_forbids_flight_control():
    provider = UavCvAgentProvider()

    catalog_kinds = _catalog_kinds(provider.action_catalog)
    catalog = {item["kind"]: item for item in provider.action_catalog}

    assert "cv.uav.create_plan_draft" in catalog_kinds
    assert "cv.uav.create_preset_plan_draft" in catalog_kinds
    assert "cv.uav.list_presets" in catalog_kinds
    assert "cv.uav.recommend_preset" in catalog_kinds
    assert "cv.uav.preflight_inputs" in catalog_kinds
    assert "cv.uav.explain_markup_links" in catalog_kinds
    assert "cv.uav.prepare_markup_promotion_patch" in catalog_kinds
    assert "cv.uav.prepare_export_draft" in catalog_kinds
    assert catalog["cv.uav.create_review_draft"]["workflow_ready_required"] is False
    assert (
        catalog["cv.uav.prepare_markup_promotion_patch"]["workflow_ready_required"]
        is False
    )
    assert catalog["cv.uav.prepare_export_draft"]["workflow_ready_required"] is True
    assert {
        "cv.uav.flight_control",
        "cv.uav.upload_mission",
        "cv.uav.arm",
        "cv.uav.takeoff",
        "cv.uav.land",
        "cv.uav.goto",
    }.issubset(set(provider.forbidden_actions))


def test_uav_provider_recommends_and_builds_single_frame_preset_draft():
    provider = UavCvAgentProvider()
    task_card = {
        "task_id": "uav_detect_from_text",
        "source_ref": "frame",
        "goal": "Inspect the selected frame.",
        "target_type": "VEHICLE",
        "roi": {
            "space": "frame_px",
            "x": 1,
            "y": 2,
            "width": 20,
            "height": 16,
        },
    }

    recommendation = provider.preview(
        CVModeAgentCommand(
            kind="cv.uav.recommend_preset",
            payload={
                "task_card": task_card,
                "natural_language_task": "Найти машину на кадре",
            },
        )
    )
    draft = provider.preview(
        CVModeAgentCommand(
            kind="cv.uav.create_preset_plan_draft",
            payload={
                "task_card": task_card,
                "natural_language_task": "Найти машину на кадре",
            },
        )
    )

    assert recommendation.status == "preview"
    assert recommendation.payload["preset_selection"][
        "selected_preset_id"
    ] == "detect_objects_in_frame"
    assert draft.status == "preview"
    assert draft.payload["validation"]["status"] == "ok"
    assert draft.payload["draft_plan"]["metadata"]["task_card_hash"].startswith(
        "sha256:"
    )
    assert draft.payload["preset_selection"]["query_source"] == (
        "natural_language_task"
    )
    assert draft.payload["pipeline_specs"][0]["pipeline_spec"]["cv_mode"] == (
        "uav"
    )


def test_uav_provider_rejects_track_task_without_temporal_series_contract():
    provider = UavCvAgentProvider()

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.uav.create_preset_plan_draft",
            payload={
                "task_card": {
                    "task_id": "uav_track",
                    "source_ref": "frame",
                    "goal": "Track objects across frames.",
                    "target_type": "TRACK_GROUP",
                }
            },
        )
    )

    assert outcome.status == "failed"
    assert outcome.diagnostics[0]["code"] == "agent.cv.uav.task_card_invalid"


def test_uav_provider_rejects_legacy_track_series_contract():
    provider = UavCvAgentProvider()

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.uav.create_preset_plan_draft",
            payload={
                "task_card": {
                    "task_id": "uav_track",
                    "source_ref": "frame_3",
                    "goal": "Track objects across frames.",
                    "target_type": "TRACK_GROUP",
                    "source_bundle": {
                        "source_id": "series",
                        "source_kind": "frame_sequence",
                        "media_refs": ["frame_1", "frame_2", "frame_3"],
                    },
                    "temporal_frame_series": {
                        "frame_refs": ["frame_1", "frame_2", "frame_3"],
                        "timestamps_ms": [1000.0, 1100.0, 1200.0],
                    },
                }
            },
        )
    )

    assert outcome.status == "failed"
    assert outcome.diagnostics[0]["code"] == (
        "agent.cv.uav.task_card_invalid"
    )
    assert "Video CV" in outcome.diagnostics[0]["message"]


def test_uav_provider_drafts_change_preset_only_with_explicit_frame_pair():
    provider = UavCvAgentProvider()

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.uav.create_preset_plan_draft",
            payload={
                "task_card": {
                    "task_id": "uav_change",
                    "source_ref": "current",
                    "goal": "Find changed regions between frames.",
                    "target_type": "CHANGE_REGION",
                    "source_bundle": {
                        "source_id": "pair",
                        "source_kind": "frame_sequence",
                        "media_refs": ["reference", "current"],
                    },
                    "temporal_frame_pair": {
                        "reference_frame_ref": "reference",
                        "current_frame_ref": "current",
                        "reference_timestamp_ms": 1000.0,
                        "current_timestamp_ms": 1250.0,
                    },
                }
            },
        )
    )

    assert outcome.status == "preview"
    assert outcome.payload["preset_selection"]["selected_preset_id"] == (
        "detect_change_region_pair"
    )
    plan = outcome.payload["draft_plan"]
    assert plan["metadata"]["temporal_frame_pair"]["delta_ms"] == 250.0
    assert plan["actions"][0]["preconditions"] == [
        "frame_sequence_available",
        "frame_time_required",
    ]


def test_uav_provider_create_plan_draft_preview_returns_draft_plan_and_validation():
    provider = UavCvAgentProvider()
    plan = _plan()

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.uav.create_plan_draft",
            payload={"draft_plan": plan.to_dict()},
        )
    )

    assert outcome.status == "preview"
    assert outcome.payload["draft_plan"]["plan_id"] == "uav-plan-001"
    assert outcome.payload["validation"]["status"] == "ok"
    assert outcome.payload["context_revision"].startswith("sha256:")


def test_uav_provider_create_plan_draft_requires_apply_revision():
    provider = UavCvAgentProvider()
    plan = _plan()
    actual_revision = provider.build_snapshot()["context_revision"]

    outcome = provider.apply(
        CVModeAgentCommand(
            kind="cv.uav.create_plan_draft",
            payload={"draft_plan": plan.to_dict()},
        )
    )

    assert outcome.status == "failed"
    assert outcome.diagnostics[0]["code"] == "agent.cv.uav.context_stale"
    assert outcome.diagnostics[0]["details"]["actual_context_revision"] == actual_revision


def test_uav_provider_create_plan_draft_rejects_stale_apply_revision():
    provider = UavCvAgentProvider()
    plan = _plan()
    actual_revision = provider.build_snapshot()["context_revision"]

    outcome = provider.apply(
        CVModeAgentCommand(
            kind="cv.uav.create_plan_draft",
            payload={"draft_plan": plan.to_dict()},
            expected_context_revision="sha256:stale",
        )
    )

    assert outcome.status == "failed"
    assert outcome.diagnostics[0]["code"] == "agent.cv.uav.context_stale"
    assert outcome.diagnostics[0]["details"]["expected_context_revision"] == "sha256:stale"
    assert outcome.diagnostics[0]["details"]["actual_context_revision"] == actual_revision


def test_uav_provider_preflight_inputs_blocks_without_explicit_input_bundle():
    provider = UavCvAgentProvider()

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.uav.preflight_inputs",
            payload={"plan": _plan().to_dict()},
        )
    )

    assert outcome.status == "blocked"
    assert outcome.diagnostics[0]["code"] == "uav_inputs_missing"
    assert outcome.payload["preflight_report"]["status"] == "blocked"


def test_uav_provider_preflight_inputs_returns_report_for_explicit_input_bundle():
    provider = UavCvAgentProvider()

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.uav.preflight_inputs",
            payload={"plan": _plan().to_dict(), "inputs": _inputs()},
        )
    )

    report = outcome.payload["preflight_report"]
    assert outcome.status == "preview"
    assert outcome.diagnostics == ()
    assert report["status"] == "ok"
    assert report["inputs"]["source_refs"] == ["frame-001"]


def test_uav_provider_create_review_draft_is_available_as_focused_capability():
    provider = UavCvAgentProvider()

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.uav.create_review_draft",
            payload={"review_draft": _review_draft_payload()},
        )
    )

    assert outcome.status == "preview"
    assert outcome.diagnostics == ()


def test_uav_provider_create_review_draft_with_markup_candidate_is_available():
    provider = UavCvAgentProvider()
    draft = {
        **_review_draft_payload(),
        "artifact_ref": "artifacts/markup_refs.json",
        "target_ref": "",
        "markup_candidate_id": "uav:run-001:mission-action-001:detection:det-001",
        "type_catalog_id": "uav",
        "type_id": "VEHICLE",
    }

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.uav.create_review_draft",
            payload={
                "run": _run_with_markup_candidate(),
                "review_draft": draft,
            },
        )
    )

    assert outcome.status == "preview"
    assert outcome.payload["review_draft"]["type_id"] == "VEHICLE"


def test_uav_provider_create_review_draft_rejects_type_mismatch():
    provider = UavCvAgentProvider()
    draft = {
        **_review_draft_payload(),
        "artifact_ref": "artifacts/markup_refs.json",
        "target_ref": "",
        "markup_candidate_id": "uav:run-001:mission-action-001:detection:det-001",
        "type_catalog_id": "uav",
        "type_id": "BUILDING",
    }

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.uav.create_review_draft",
            payload={
                "run": _run_with_markup_candidate(),
                "review_draft": draft,
            },
        )
    )

    assert outcome.status == "failed"
    assert outcome.diagnostics


def test_uav_provider_create_review_draft_enriches_candidate_type():
    provider = UavCvAgentProvider()
    draft = {
        **_review_draft_payload(),
        "artifact_ref": "artifacts/markup_refs.json",
        "target_ref": "",
        "markup_candidate_id": "uav:run-001:mission-action-001:detection:det-001",
    }

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.uav.create_review_draft",
            payload={
                "run": _run_with_markup_candidate(),
                "review_draft": draft,
            },
        )
    )

    assert outcome.status == "preview"
    assert outcome.payload["review_draft"]["type_id"] == "VEHICLE"


def test_uav_provider_create_review_draft_rejects_unknown_markup_candidate():
    provider = UavCvAgentProvider()
    draft = {
        **_review_draft_payload(),
        "artifact_ref": "artifacts/markup_refs.json",
        "target_ref": "",
        "markup_candidate_id": "uav:run-001:mission-action-001:detection:missing",
    }

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.uav.create_review_draft",
            payload={
                "run": _run_with_markup_candidate(),
                "review_draft": draft,
            },
        )
    )

    assert outcome.status == "failed"
    assert outcome.diagnostics


def test_uav_provider_create_review_draft_rejects_run_id_mismatch():
    provider = UavCvAgentProvider()
    draft = {
        **_review_draft_payload(),
        "run_id": "other-run",
        "artifact_ref": "artifacts/markup_refs.json",
        "target_ref": "",
        "markup_candidate_id": "uav:run-001:mission-action-001:detection:det-001",
    }

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.uav.create_review_draft",
            payload={
                "run": _run_with_markup_candidate(),
                "review_draft": draft,
            },
        )
    )

    assert outcome.status == "failed"
    assert outcome.diagnostics


def test_uav_provider_create_review_draft_rejects_invalid_payload():
    provider = UavCvAgentProvider()

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.uav.create_review_draft",
            payload={"review_draft": {"schema_version": "uav-cv-review-decision.v2"}},
        )
    )

    assert outcome.status == "failed"
    assert outcome.diagnostics[0]["code"] == "agent.cv.uav.review_invalid"


def test_uav_provider_prepare_markup_promotion_patch_returns_project_patch():
    provider = UavCvAgentProvider()
    run = _run_with_markup_candidate()
    candidate_id = (
        "uav:run-001:mission-action-001:detection:det-001"
    )
    review = {
        "schema_version": "uav-cv-review-decision.v2",
        "decision_id": "review-promote-001",
        "run_id": "run-001",
        "artifact_ref": "artifacts/detections.jsonl",
        "markup_candidate_id": candidate_id,
        "type_catalog_id": "uav",
        "type_id": "VEHICLE",
        "decision": "accepted",
        "notes": "Promote vehicle.",
    }
    revision = provider.build_snapshot(run=run, review=review)["context_revision"]

    outcome = provider.apply(
        CVModeAgentCommand(
            kind="cv.uav.prepare_markup_promotion_patch",
            expected_context_revision=revision,
            payload={
                "run": run,
                "review_decision": review,
                "element_id": "uav_vehicle_001",
            },
        )
    )

    assert outcome.status == "applied"
    patch = outcome.payload["promotion_patch"]
    assert patch["apply_contract_schema_version"] == "screph-canonical-markup-apply-plan.v2"
    assert patch["target_kind"] == "element"
    assert patch["target_ref"] == "uav_vehicle_001"
    assert patch["operation"] == "create"
    assert patch["operations"][0]["payload"]["type_id"] == "VEHICLE"


def test_uav_provider_prepare_markup_promotion_patch_rejects_unaccepted_review():
    provider = UavCvAgentProvider()
    run = _run_with_markup_candidate()
    candidate_id = (
        "uav:run-001:mission-action-001:detection:det-001"
    )
    review = {
        "schema_version": "uav-cv-review-decision.v2",
        "decision_id": "review-promote-rejected",
        "run_id": "run-001",
        "artifact_ref": "artifacts/detections.jsonl",
        "markup_candidate_id": candidate_id,
        "type_catalog_id": "uav",
        "type_id": "VEHICLE",
        "decision": "rejected",
    }
    revision = provider.build_snapshot(run=run, review=review)["context_revision"]

    outcome = provider.apply(
        CVModeAgentCommand(
            kind="cv.uav.prepare_markup_promotion_patch",
            expected_context_revision=revision,
            payload={
                "run": run,
                "review_decision": review,
            },
        )
    )

    assert outcome.status == "failed"
    assert "accepted review decision" in outcome.diagnostics[0]["message"]


def test_uav_provider_prepare_export_draft_blocks_without_review_refs_when_review_required():
    provider = UavCvAgentProvider()
    export_draft = UavExportManifest(
        session_id="session-001",
        run_id="run-001",
        run_ref="runs/run-001/run.json",
        plan_ref="plans/plan-001.json",
        source_refs=("frame-001",),
        artifacts=(
            {
                "artifact_key": "geojson_export",
                "artifact_ref": "runs/run-001/artifacts/export.geojson",
                "format": "geojson",
                "media_type": "application/geo+json",
            },
        ),
        review_required=True,
    )

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.uav.prepare_export_draft",
            payload={"export_draft": export_draft.to_dict()},
        )
    )

    _assert_uav_workflow_blocked(outcome, "cv.uav.prepare_export_draft")


def test_uav_provider_prepare_export_draft_returns_typed_payload_with_review_refs():
    provider = UavCvAgentProvider()

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.uav.prepare_export_draft",
            payload={"export_draft": _export_draft_payload()},
        )
    )

    _assert_uav_workflow_blocked(outcome, "cv.uav.prepare_export_draft")


def test_uav_provider_prepare_export_draft_accepts_current_markup_refs():
    provider = UavCvAgentProvider()
    export_draft = _export_draft_payload()
    export_draft["markup_refs_ref"] = "artifacts/markup_refs.json"
    export_draft["type_catalog_id"] = "uav"

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.uav.prepare_export_draft",
            payload={
                "run": _run_with_markup_candidate(),
                "export_draft": export_draft,
            },
        )
    )

    _assert_uav_workflow_blocked(outcome, "cv.uav.prepare_export_draft")


def test_uav_provider_prepare_export_draft_rejects_stale_markup_refs():
    provider = UavCvAgentProvider()
    export_draft = _export_draft_payload()
    export_draft["markup_refs_ref"] = "artifacts/stale_markup_refs.json"
    export_draft["type_catalog_id"] = "uav"

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.uav.prepare_export_draft",
            payload={
                "run": _run_with_markup_candidate(),
                "export_draft": export_draft,
            },
        )
    )

    _assert_uav_workflow_blocked(outcome, "cv.uav.prepare_export_draft")


def test_uav_provider_snapshot_uses_review_and_export_context():
    provider = UavCvAgentProvider()
    run_payload = {
        "schema_version": "uav-cv-run.v1",
        "run_id": "run-reviewed-exported",
        "plan_id": "uav-plan-001",
        "status": "completed",
        "outputs": {},
        "artifact_refs": {},
        "diagnostics": [],
    }

    snapshot = provider.build_snapshot(
        plan=_plan(),
        run=run_payload,
        review=_review_draft_payload(),
        export=_export_draft_payload(),
    )
    summary = provider.summarize_run(
        run_payload,
        review=_review_draft_payload(),
        export=_export_draft_payload(),
    )

    assert snapshot["uav"]["review_state"] == "reviewed"
    assert snapshot["uav"]["export_state"] == "exported"
    assert snapshot["uav"]["review_context"]["decision"] == "accepted"
    assert snapshot["uav"]["export_context"]["artifact_count"] == 1
    assert summary["review_state"] == "reviewed"
    assert summary["export_state"] == "exported"


def test_uav_provider_create_review_draft_rejects_stale_apply_revision():
    provider = UavCvAgentProvider()
    plan = _plan()
    actual_revision = provider.build_snapshot(plan=plan)["context_revision"]

    outcome = provider.apply(
        CVModeAgentCommand(
            kind="cv.uav.create_review_draft",
            payload={"plan": plan, "review_draft": _review_draft_payload()},
            expected_context_revision="sha256:stale",
        )
    )

    assert outcome.status == "failed"
    assert outcome.diagnostics[0]["code"] == "agent.cv.uav.context_stale"


def test_uav_provider_create_review_draft_rejects_revision_stale_after_review_context_change():
    provider = UavCvAgentProvider()
    plan = _plan()
    run_payload = {
        "schema_version": "uav-cv-run.v1",
        "run_id": "run-review-context-change",
        "plan_id": "uav-plan-001",
        "status": "completed",
        "outputs": {},
        "artifact_refs": {},
        "diagnostics": [],
    }
    previous_revision = provider.build_snapshot(plan=plan, run=run_payload)["context_revision"]
    current_revision = provider.build_snapshot(
        plan=plan,
        run=run_payload,
        review=_review_draft_payload(),
    )["context_revision"]

    outcome = provider.apply(
        CVModeAgentCommand(
            kind="cv.uav.create_review_draft",
            payload={
                "plan": plan,
                "run": run_payload,
                "review": _review_draft_payload(),
                "review_draft": _review_draft_payload(),
            },
            expected_context_revision=previous_revision,
        )
    )

    assert previous_revision != current_revision
    assert outcome.status == "failed"
    assert outcome.diagnostics[0]["code"] == "agent.cv.uav.context_stale"


def test_uav_provider_create_review_draft_requires_apply_revision():
    provider = UavCvAgentProvider()
    plan = _plan()
    actual_revision = provider.build_snapshot(plan=plan)["context_revision"]

    outcome = provider.apply(
        CVModeAgentCommand(
            kind="cv.uav.create_review_draft",
            payload={"plan": plan, "review_draft": _review_draft_payload()},
        )
    )

    assert outcome.status == "failed"
    assert outcome.diagnostics[0]["code"] == "agent.cv.uav.context_stale"


def test_uav_provider_prepare_export_draft_rejects_stale_apply_revision():
    provider = UavCvAgentProvider()
    plan = _plan()
    actual_revision = provider.build_snapshot(plan=plan)["context_revision"]

    outcome = provider.apply(
        CVModeAgentCommand(
            kind="cv.uav.prepare_export_draft",
            payload={"plan": plan, "export_draft": _export_draft_payload()},
            expected_context_revision="sha256:stale",
        )
    )

    _assert_uav_workflow_blocked(outcome, "cv.uav.prepare_export_draft")


def test_uav_provider_prepare_export_draft_rejects_revision_stale_after_export_context_change():
    provider = UavCvAgentProvider()
    plan = _plan()
    run_payload = {
        "schema_version": "uav-cv-run.v1",
        "run_id": "run-export-context-change",
        "plan_id": "uav-plan-001",
        "status": "completed",
        "outputs": {},
        "artifact_refs": {},
        "diagnostics": [],
    }
    previous_revision = provider.build_snapshot(plan=plan, run=run_payload)["context_revision"]
    current_revision = provider.build_snapshot(
        plan=plan,
        run=run_payload,
        export=_export_draft_payload(),
    )["context_revision"]

    outcome = provider.apply(
        CVModeAgentCommand(
            kind="cv.uav.prepare_export_draft",
            payload={
                "plan": plan,
                "run": run_payload,
                "export": _export_draft_payload(),
                "export_draft": _export_draft_payload(),
            },
            expected_context_revision=previous_revision,
        )
    )

    assert previous_revision != current_revision
    _assert_uav_workflow_blocked(outcome, "cv.uav.prepare_export_draft")


def test_uav_provider_prepare_export_draft_requires_apply_revision():
    provider = UavCvAgentProvider()
    plan = _plan()
    actual_revision = provider.build_snapshot(plan=plan)["context_revision"]

    outcome = provider.apply(
        CVModeAgentCommand(
            kind="cv.uav.prepare_export_draft",
            payload={"plan": plan, "export_draft": _export_draft_payload()},
        )
    )

    _assert_uav_workflow_blocked(outcome, "cv.uav.prepare_export_draft")


def test_uav_provider_prepare_export_draft_blocks_whitespace_review_refs():
    provider = UavCvAgentProvider()
    export_draft = {
        "schema_version": "uav-cv-export-manifest.v1",
        "session_id": "session-001",
        "run_id": "run-001",
        "run_ref": "runs/run-001/run.json",
        "plan_ref": "plans/plan-001.json",
        "source_refs": ["frame-001"],
        "artifacts": [
            {
                "artifact_key": "geojson_export",
                "artifact_ref": "runs/run-001/artifacts/export.geojson",
                "format": "geojson",
                "media_type": "application/geo+json",
            },
        ],
        "review_required": True,
        "review_decision_refs": ["   "],
    }

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.uav.prepare_export_draft",
            payload={"export_draft": export_draft},
        )
    )

    _assert_uav_workflow_blocked(outcome, "cv.uav.prepare_export_draft")


def test_uav_provider_prepare_export_draft_rejects_empty_artifact_ref():
    provider = UavCvAgentProvider()
    export_draft = {
        "schema_version": "uav-cv-export-manifest.v1",
        "session_id": "session-001",
        "run_id": "run-001",
        "run_ref": "runs/run-001/run.json",
        "plan_ref": "plans/plan-001.json",
        "source_refs": ["frame-001"],
        "artifacts": [
            {
                "artifact_key": "geojson_export",
                "artifact_ref": "",
                "format": "geojson",
                "media_type": "application/geo+json",
            },
        ],
        "review_required": False,
    }

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.uav.prepare_export_draft",
            payload={"export_draft": export_draft},
        )
    )

    _assert_uav_workflow_blocked(outcome, "cv.uav.prepare_export_draft")


def test_uav_provider_summarizes_persisted_run_artifact_refs():
    provider = UavCvAgentProvider()
    run_payload = {
        "schema_version": "uav-cv-run.v1",
        "run_id": "run-001",
        "plan_id": "uav-plan-001",
        "status": "completed",
        "artifact_refs": {
            "source_bundle": "../../sources/source-001.json",
            "source_inputs": "../../inputs/run-001_source_inputs.jsonl",
            "telemetry": "../../telemetry/run-001_telemetry.json",
            "calibration": "../../calibration/run-001_calibration.json",
            "frame_index": "frame_index.jsonl",
            "detections": "artifacts/detections.jsonl",
            "tracks": "artifacts/tracks.jsonl",
            "geo_observations": "artifacts/geo_observations.jsonl",
            "quality_metrics": "artifacts/quality_metrics.jsonl",
            "report": "artifacts/report.json",
        },
        "outputs": {
            "action-001": {
                "data": {
                    "uav": {
                        "detections": [
                            {
                                "detection_id": "det-001",
                                "class_label": "vehicle",
                            }
                        ],
                        "segments": [
                            {
                                "segment_id": "seg-001",
                                "area_px2": 384.0,
                            }
                        ],
                    },
                },
            },
        },
        "diagnostics": [],
    }

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.uav.summarize_run",
            payload={"run": run_payload},
        )
    )
    snapshot = provider.build_snapshot(plan=_plan(), run=run_payload)

    evidence_refs = outcome.payload["run_summary"]["evidence_refs"]
    assert outcome.status == "preview"
    assert evidence_refs["telemetry"] == "../../telemetry/run-001_telemetry.json"
    assert evidence_refs["calibration"] == "../../calibration/run-001_calibration.json"
    assert evidence_refs["detections"] == "artifacts/detections.jsonl"
    assert outcome.payload["run_summary"]["segment_summary"] == {"count": 1}
    assert snapshot["uav"]["evidence_refs"] == evidence_refs


def test_uav_provider_snapshot_includes_redacted_markup_candidates():
    provider = UavCvAgentProvider()

    snapshot = provider.build_snapshot(plan=_plan(), run=_run_with_markup_candidate())
    markup = snapshot["uav"]["markup"]
    serialized = str(markup)

    assert markup["candidate_count"] == 1
    assert markup["candidates_truncated"] is False
    assert markup["candidates"] == [
        {
            "markup_candidate_id": "uav:run-001:mission-action-001:detection:det-001",
            "type_id": "VEHICLE",
            "type_catalog_id": "uav",
            "evidence_kind": "detection",
            "evidence_id": "det-001",
            "action_id": "mission-action-001",
            "frame_id": "frame-001",
            "source_artifact_key": "detections",
            "source_artifact_ref": "artifacts/detections.jsonl",
        }
    ]
    assert "geometry" not in serialized
    assert "bbox" not in serialized
    assert "centroid" not in serialized


def test_uav_provider_explains_markup_links_without_geometry():
    provider = UavCvAgentProvider()

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.uav.explain_markup_links",
            payload={"run": _run_with_markup_candidate()},
        )
    )
    serialized = str(outcome.payload)

    assert outcome.status == "preview"
    assert outcome.payload["status"] == "ok"
    assert outcome.payload["type_catalog_id"] == "uav"
    assert outcome.payload["candidate_count"] == 1
    assert outcome.payload["by_evidence_kind"] == {"detection": 1}
    assert outcome.payload["links"] == [
        {
            "markup_candidate_id": "uav:run-001:mission-action-001:detection:det-001",
            "type_id": "VEHICLE",
            "type_catalog_id": "uav",
            "evidence_kind": "detection",
            "evidence_id": "det-001",
            "action_id": "mission-action-001",
            "frame_id": "frame-001",
            "source_artifact_key": "detections",
            "source_artifact_ref": "artifacts/detections.jsonl",
        }
    ]
    assert "geometry" not in serialized
    assert "bbox" not in serialized


def test_uav_provider_snapshot_uses_redacted_rich_run_context():
    provider = UavCvAgentProvider()
    run_payload = {
        "schema_version": "uav-cv-run.v1",
        "run_id": "run-rich",
        "plan_id": "uav-plan-001",
        "status": "completed",
        "artifact_refs": {
            "detections": "artifacts/detections.jsonl",
            "tracks": "artifacts/tracks.jsonl",
            "geojson_export": "exports/observations.geojson",
            "review_decisions": "review/decisions.jsonl",
        },
        "outputs": {
            "action-rich": {
                "data": {
                    "uav": {
                        "detections": [
                            {
                                "detection_id": "det-001",
                                "class_label": "vehicle",
                                "frame_uri": "file:///raw/frame-001.png",
                            }
                        ],
                        "tracks": [{"track_id": "track-001"}],
                        "geo_observations": [
                            {
                                "observation_id": "geo-001",
                                "lat": 52.5,
                                "lon": 13.4,
                            }
                        ],
                        "quality": [
                            {
                                "code": "geo_precision_low",
                                "passed": False,
                                "lat": 52.5,
                            }
                        ],
                        "artifacts": {
                            "geojson_export": {
                                "path": "exports/observations.geojson",
                                "format": "geojson",
                            }
                        },
                    }
                },
            }
        },
        "diagnostics": [],
    }

    snapshot = provider.build_snapshot(plan=_plan(), run=run_payload)
    serialized = str(snapshot)

    assert snapshot["uav"]["detection_count"] == 1
    assert snapshot["uav"]["track_count"] == 1
    assert snapshot["uav"]["geo_observation_count"] == 1
    assert snapshot["uav"]["quality_count"] == 1
    assert snapshot["uav"]["quality_codes"] == ["geo_precision_low"]
    assert snapshot["uav"]["artifact_refs"] == run_payload["artifact_refs"]
    assert snapshot["uav"]["review_state"] == "reviewed"
    assert snapshot["uav"]["export_state"] == "exported"
    assert "file:///raw/frame-001.png" not in serialized
    assert "'lat': 52.5" not in serialized
    assert "'lon': 13.4" not in serialized


def test_uav_provider_summarizes_preflight_contract_diagnostic_codes():
    provider = UavCvAgentProvider()
    run_payload = {
        "schema_version": "uav-cv-run.v1",
        "run_id": "run-bad-sync",
        "plan_id": "uav-plan-bad-sync",
        "status": "failed",
        "outputs": {},
        "diagnostics": [
            {
                "code": "telemetry_sync_invalid",
                "message": "UAV preflight could not sync frame timestamps.",
                "severity": "error",
                "run_id": "run-bad-sync",
            }
        ],
    }

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.uav.summarize_run",
            payload={"run": run_payload},
        )
    )
    snapshot = provider.build_snapshot(plan=_plan(), run=run_payload)

    assert outcome.status == "preview"
    assert outcome.payload["run_summary"]["status"] == "failed"
    assert outcome.payload["run_summary"]["diagnostic_codes"] == [
        "telemetry_sync_invalid"
    ]
    assert snapshot["runtime"]["diagnostic_codes"] == ["telemetry_sync_invalid"]
    assert "run_status_failed" in snapshot["warnings"]


def test_uav_provider_explains_change_results_from_run_summary():
    provider = UavCvAgentProvider()
    run_payload = {
        "schema_version": "uav-cv-run.v1",
        "run_id": "run-changes",
        "plan_id": "uav-plan-changes",
        "status": "completed",
        "outputs": {
            "action-changes": {
                "data": {
                    "uav": {
                        "change_results": [
                            {
                                "frame_id": "frame_2",
                                "neighbor_frame_id": "frame_1",
                                "changed": True,
                                "score": 2.5,
                            }
                        ],
                    },
                },
            },
        },
        "diagnostics": [],
    }

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.uav.explain_change_result",
            payload={"run": run_payload},
        )
    )

    assert outcome.status == "preview"
    assert outcome.payload["change_summary"] == {
        "count": 1,
        "changed": 1,
        "frame_ids": ["frame_2"],
    }
    assert outcome.payload["diagnostic_codes"] == []


def test_uav_provider_snapshot_lists_all_planned_terminal_export_types():
    provider = UavCvAgentProvider()
    plan = UavCvPlan(
        plan_id="uav-plan-exports",
        mission_id="mission-exports",
        source_bundle=UavSourceBundle(
            source_id="source-exports",
            source_kind="image_file",
            frame_index_ref="frames/index.json",
            telemetry_ref="telemetry/ref.json",
            calibration_ref="calibration/ref.json",
            geo_transform_ref="geo/transform.json",
        ),
        actions=(
            UavMissionAction(
                action_id="mission-action-exports",
                action_type="export",
                source_ref="frame-001",
                steps=(
                    UavActionStep(id="geojson", step_type="export_geojson"),
                    UavActionStep(id="kml", step_type="export_kml"),
                    UavActionStep(id="geotiff", step_type="export_geotiff_raster"),
                    UavActionStep(id="cog", step_type="export_cog_raster"),
                    UavActionStep(id="stac", step_type="export_stac_static_catalog"),
                    UavActionStep(id="stac_labels", step_type="export_stac_label_catalog"),
                    UavActionStep(id="ml_aoi", step_type="export_ml_aoi_catalog"),
                    UavActionStep(id="csv", step_type="export_csv_tables"),
                    UavActionStep(id="coco", step_type="export_coco_dataset"),
                    UavActionStep(id="mot", step_type="export_motchallenge_tracks"),
                    UavActionStep(id="dota", step_type="export_dota_obb"),
                    UavActionStep(id="quality", step_type="export_quality_report"),
                    UavActionStep(id="manifest", step_type="export_run_manifest"),
                    UavActionStep(id="report", step_type="export_terminal_report"),
                    UavActionStep(id="visdrone_det", step_type="export_visdrone_det"),
                    UavActionStep(id="visdrone_mot", step_type="export_visdrone_mot"),
                ),
            ),
        ),
    )

    snapshot = provider.build_snapshot(plan=plan)

    assert snapshot["uav"]["terminal_export_types"] == [
        "coco",
        "cog_raster",
        "csv",
        "dota_obb",
        "geojson",
        "geotiff_raster",
        "kml",
        "ml_aoi_catalog",
        "motchallenge",
        "quality_report",
        "run_manifest",
        "stac_label_catalog",
        "stac_static_catalog",
        "terminal_report",
        "visdrone_det",
        "visdrone_mot",
    ]
