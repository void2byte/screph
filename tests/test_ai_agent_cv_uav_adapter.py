from __future__ import annotations

from ai_agent.contracts import AgentContextSnapshot

from types import SimpleNamespace

import numpy as np

from ai_agent import AIAgentRuntime, ActionRequest
from screen_selector.cv.uav.agent_provider import UavCvAgentProvider
from screen_selector.cv.uav.domain.actions import UavActionStep, UavMissionAction
from screen_selector.cv.uav.domain.plans import UavCvPlan
from screen_selector.cv.uav.domain.sources import UavInputBundle, UavSourceBundle


from tests.settings_test_double import MutableSettingsTestDouble

class _FakeSettingsManager(MutableSettingsTestDouble):
    def __init__(self, values=None):
        self.values = {"ai_agent.enabled": True, **dict(values or {})}

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value


def _settings_with_policy(**overrides):
    values = {
        "ai_agent.policy.cv_mode_plan_mutation_enabled": False,
        "ai_agent.policy.cv_mode_review_enabled": False,
        "ai_agent.policy.cv_mode_export_enabled": False,
    }
    values.update(overrides)
    return _FakeSettingsManager(values)


def _plan() -> UavCvPlan:
    return UavCvPlan(
        plan_id="uav-assistant-plan",
        mission_id="mission-assistant",
        source_bundle=UavSourceBundle(
            source_id="uav-source",
            source_kind="image_file",
            frame_index_ref="inputs/frame_index.json",
            telemetry_ref="telemetry/mission.json",
            calibration_ref="calibration/camera.json",
            geo_transform_ref="calibration/pixel_to_wgs84.json",
        ),
        actions=(
            UavMissionAction(
                action_id="action-detect",
                action_type="detect",
                source_ref="frame",
                steps=(
                    UavActionStep(id="detect", step_type="detect_objects"),
                ),
            ),
        ),
    )


def _run_payload() -> dict:
    return {
        "schema_version": "uav-cv-run.v1",
        "run_id": "run-uav-assistant",
        "plan_id": "uav-assistant-plan",
        "status": "completed",
        "artifact_refs": {
            "report": "artifacts/report.json",
            "geo_observations": "artifacts/geo_observations.jsonl",
        },
        "outputs": {
            "action-detect": {
                "data": {
                    "uav": {
                        "detections": [
                            {
                                "detection_id": "det_000001",
                                "class_label": "vehicle",
                            }
                        ],
                        "tracks": [{"track_id": "track_000001"}],
                        "geo_observations": [
                            {
                                "observation_id": "geo_obs_000001",
                                "detection_id": "det_000001",
                                "geometry": {
                                    "type": "Point",
                                    "coordinates": [10.0, 50.0],
                                },
                            }
                        ],
                        "quality": [{"code": "geo_precision_low", "passed": False}],
                    },
                },
                "artifacts": {
                    "geojson_observations": {
                        "path": "artifacts/action__geojson_observations.geojson",
                        "artifact_role": "uav_geojson",
                        "format": "geojson",
                        "media_type": "application/geo+json",
                    }
                },
            }
        },
        "diagnostics": [],
    }


def _inputs() -> UavInputBundle:
    return UavInputBundle.from_frames(
        {"frame": np.zeros((8, 8, 3), dtype=np.uint8)},
        timestamps_ms={"frame": 1000.0},
    )


def _review_draft_payload() -> dict:
    return {
        "schema_version": "uav-cv-review-decision.v2",
        "decision_id": "uav-review-000001",
        "run_id": "run-uav-assistant",
        "run_ref": "runs/run-uav-assistant/run.json",
        "artifact_ref": "artifacts/action__geojson_observations.geojson",
        "target_ref": "geo_obs_000001",
        "decision": "accepted",
        "notes": "checked",
    }


def _export_draft_payload() -> dict:
    return {
        "schema_version": "uav-cv-export-manifest.v1",
        "session_id": "session-uav-assistant",
        "run_id": "run-uav-assistant",
        "run_ref": "runs/run-uav-assistant/run.json",
        "plan_ref": "plans/uav-assistant-plan.json",
        "source_refs": ["frame"],
        "artifacts": [
            {
                "artifact_key": "geojson_observations",
                "artifact_ref": "artifacts/action__geojson_observations.geojson",
                "artifact_role": "uav_geojson",
                "format": "geojson",
                "media_type": "application/geo+json",
            }
        ],
        "review_required": True,
        "review_decision_refs": ["review/decisions.jsonl#uav-review-000001"],
    }


def test_cv_adapter_previews_applies_and_reverts_uav_create_plan_draft():
    plan = _plan()
    panel = SimpleNamespace()
    runtime = AIAgentRuntime(
        settings_manager=_settings_with_policy(
            **{"ai_agent.policy.cv_mode_plan_mutation_enabled": True}
        )
    )
    panel.settings_manager = _FakeSettingsManager({"cv.app_mode": "uav", "selector.app_mode": "uav"})
    runtime.attach("cv_panel", panel)

    preview = runtime.preview_action(
        ActionRequest(
            kind="cv.uav.create_plan_draft",
            input_payload={"draft_plan": plan.to_dict()},
        )
    )
    blocked = runtime.apply_action(
        ActionRequest(
            kind="cv.uav.create_plan_draft",
            input_payload={"draft_plan": plan.to_dict()},
            preview_token=preview.preview_token,
        )
    )
    reviewed_preview = runtime.preview_action(ActionRequest(
            kind="cv.uav.create_plan_draft",
            input_payload={
                "draft_plan": plan.to_dict(),
                "expected_context_revision": preview.preview_payload["context_revision"],
            },
            confirmed=False,
        ))
    applied = runtime.apply_action(
        ActionRequest(
            kind="cv.uav.create_plan_draft",
            input_payload={
                "draft_plan": plan.to_dict(),
                "expected_context_revision": preview.preview_payload["context_revision"],
            },
            confirmed=True,
            preview_token=reviewed_preview.preview_token,
        )
    )

    assert preview.status.value == "preview"
    assert preview.requires_confirmation is True
    assert preview.preview_payload["cv_mode"] == "uav"
    assert blocked.status.value == "blocked"
    assert applied.status.value == "applied"
    assert panel.uav_cv_plan.to_dict() == plan.to_dict()
    assert applied.output_payload["revert_token"]["previous_plan"] is None

    reverted = runtime.revert_action(applied.output_payload["revert_token"])

    assert reverted.status.value == "applied"
    assert getattr(panel, "uav_cv_plan", None) is None


def test_cv_adapter_previews_and_applies_uav_preset_draft_after_dry_run():
    image = np.zeros((64, 96, 3), dtype=np.uint8)
    image[18:34, 22:46] = 255
    panel = SimpleNamespace(
        uav_cv_input_bundle=UavInputBundle.from_frames({"frame": image})
    )
    runtime = AIAgentRuntime(
        settings_manager=_settings_with_policy(
            **{"ai_agent.policy.cv_mode_plan_mutation_enabled": True}
        )
    )
    panel.settings_manager = _FakeSettingsManager({"cv.app_mode": "uav", "selector.app_mode": "uav"})
    runtime.attach("cv_panel", panel)
    payload = {
        "natural_language_task": "Find the vehicle in the selected frame.",
        "task_card": {
            "task_id": "uav_detect_preset",
            "source_ref": "frame",
            "goal": "Inspect the selected frame.",
            "target_type": "VEHICLE",
            "roi": {
                "space": "frame_px",
                "x": 20,
                "y": 15,
                "width": 32,
                "height": 24,
            },
        },
    }

    preview = runtime.preview_action(
        ActionRequest(
            kind="cv.uav.create_preset_plan_draft",
            input_payload=payload,
        )
    )

    assert preview.status.value == "preview"
    assert preview.preview_payload["dry_run"]["state"] == "ready"
    assert preview.preview_payload["dry_run"]["candidate_count"] == 1
    assert getattr(panel, "uav_cv_plan", None) is None

    reviewed_preview = runtime.preview_action(ActionRequest(
            kind="cv.uav.create_preset_plan_draft",
            input_payload={
                **payload,
                "expected_context_revision": preview.preview_payload[
                    "context_revision"
                ],
            },
            confirmed=False,
        ))
    applied = runtime.apply_action(
        ActionRequest(
            kind="cv.uav.create_preset_plan_draft",
            input_payload={
                **payload,
                "expected_context_revision": preview.preview_payload[
                    "context_revision"
                ],
            },
            confirmed=True,
            preview_token=reviewed_preview.preview_token,
        )
    )

    assert applied.status.value == "applied"
    assert panel.uav_cv_plan.metadata["preset_id"] == "detect_objects_in_frame"
    assert getattr(panel, "uav_cv_plan_dry_run_preview", None) is None


def test_cv_adapter_rejects_uav_patch_plan_draft_with_stale_revision():
    original = _plan()
    replacement_payload = original.to_dict()
    replacement_payload["plan_id"] = "uav-assistant-plan-v2"
    panel = SimpleNamespace(uav_cv_plan=original)
    runtime = AIAgentRuntime(
        settings_manager=_settings_with_policy(
            **{"ai_agent.policy.cv_mode_plan_mutation_enabled": True}
        )
    )
    panel.settings_manager = _FakeSettingsManager({"cv.app_mode": "uav", "selector.app_mode": "uav"})
    runtime.attach("cv_panel", panel)

    result = runtime.apply_action(
        ActionRequest(
            kind="cv.uav.patch_plan_draft",
            input_payload={
                "draft_plan": replacement_payload,
                "expected_context_revision": "sha256:" + "0" * 64,
            },
            confirmed=True,
        )
    )

    assert result.status.value == "failed"
    assert result.error_code == "agent.cv.uav.context_stale"
    assert panel.uav_cv_plan.to_dict() == original.to_dict()


def test_cv_adapter_previews_and_applies_focused_uav_review_draft():
    plan = _plan()
    run = _run_payload()
    panel = SimpleNamespace(uav_cv_plan=plan, uav_cv_run=run)
    runtime = AIAgentRuntime(
        settings_manager=_settings_with_policy(
            **{"ai_agent.policy.cv_mode_review_enabled": True}
        )
    )
    panel.settings_manager = _FakeSettingsManager({"cv.app_mode": "uav", "selector.app_mode": "uav"})
    runtime.attach("cv_panel", panel)
    context = runtime.preview_action(ActionRequest(kind="cv.uav.explain_context"))
    revision = context.preview_payload["snapshot"]["context_revision"]
    draft = _review_draft_payload()

    assert "detections=1" in context.message
    assert "tracks=1" in context.message
    assert "geo_observations=1" in context.message
    assert "quality=1" in context.message
    assert "review_state=needs_review" in context.message
    assert "export_state=exported" in context.message
    assert "coordinates" not in context.message

    preview = runtime.preview_action(
        ActionRequest(
            kind="cv.uav.create_review_draft",
            input_payload={
                "review_draft": draft,
                "expected_context_revision": revision,
            },
        )
    )
    applied = runtime.apply_action(
        ActionRequest(
            kind="cv.uav.create_review_draft",
            input_payload={
                "review_draft": draft,
                "expected_context_revision": revision,
            },
            confirmed=True,
            preview_token=preview.preview_token,
        )
    )

    assert preview.status.value == "preview"
    assert preview.error_code == ""
    assert applied.status.value == "applied"
    assert applied.error_code == ""
    assert panel.uav_cv_review_draft.decision_id == draft["decision_id"]


def test_cv_adapter_previews_uav_review_draft_with_markup_target():
    plan = _plan()
    run = _run_payload()
    run["artifact_refs"]["markup_refs"] = "artifacts/markup_refs.json"
    panel = SimpleNamespace(uav_cv_plan=plan, uav_cv_run=run)
    runtime = AIAgentRuntime(
        settings_manager=_settings_with_policy(
            **{"ai_agent.policy.cv_mode_review_enabled": True}
        )
    )
    panel.settings_manager = _FakeSettingsManager({"cv.app_mode": "uav", "selector.app_mode": "uav"})
    runtime.attach("cv_panel", panel)
    context = runtime.preview_action(ActionRequest(kind="cv.uav.explain_context"))
    revision = context.preview_payload["snapshot"]["context_revision"]
    candidate_id = "uav:run-uav-assistant:action-detect:detection:det_000001"
    draft = _review_draft_payload()
    draft["artifact_ref"] = "artifacts/report.json"
    draft["target_ref"] = ""
    draft["markup_candidate_id"] = candidate_id
    draft["type_catalog_id"] = "uav"

    preview = runtime.preview_action(
        ActionRequest(
            kind="cv.uav.create_review_draft",
            input_payload={
                "review_draft": draft,
                "expected_context_revision": revision,
            },
        )
    )

    assert preview.status.value == "preview"
    assert preview.error_code == ""
    assert getattr(panel, "uav_cv_review_draft", None) is None


def test_cv_adapter_previews_and_applies_uav_canonical_markup_patch_draft():
    plan = _plan()
    run = _run_payload()
    run["artifact_refs"]["detections"] = "artifacts/detections.jsonl"
    run["artifact_refs"]["markup_refs"] = "artifacts/markup_refs.json"
    run["outputs"]["action-detect"]["data"]["uav"]["detections"][0].update(
        {
            "frame_id": "frame",
            "bbox": {
                "x": 1,
                "y": 2,
                "width": 10,
                "height": 8,
                "space": "frame_px",
            },
        }
    )
    candidate_id = "uav:run-uav-assistant:action-detect:detection:det_000001"
    draft = _review_draft_payload()
    draft["artifact_ref"] = "artifacts/detections.jsonl"
    draft["target_ref"] = candidate_id
    draft["markup_candidate_id"] = candidate_id
    draft["type_catalog_id"] = "uav"
    panel = SimpleNamespace(uav_cv_plan=plan, uav_cv_run=run)
    runtime = AIAgentRuntime(
        settings_manager=_settings_with_policy(
            **{"ai_agent.policy.cv_mode_review_enabled": True}
        )
    )
    panel.settings_manager = _FakeSettingsManager({"cv.app_mode": "uav", "selector.app_mode": "uav"})
    runtime.attach("cv_panel", panel)
    revision = UavCvAgentProvider().build_snapshot(
        plan=plan,
        run=run,
        review=draft,
    )["context_revision"]
    request_payload = {
        "markup_candidate_id": candidate_id,
        "target_ref": "uav_vehicle_adapter",
        "expected_context_revision": revision,
    }
    panel.uav_cv_review_decision = draft

    preview = runtime.preview_action(
        ActionRequest(
            kind="cv.uav.prepare_markup_promotion_patch",
            input_payload=request_payload,
        )
    )
    applied = runtime.apply_action(
        ActionRequest(
            kind="cv.uav.prepare_markup_promotion_patch",
            input_payload=request_payload,
            confirmed=True,
            preview_token=preview.preview_token,
        )
    )

    assert preview.status.value == "preview"
    assert preview.error_code == ""
    assert applied.status.value == "applied"
    assert applied.error_code == ""
    assert panel.uav_cv_markup_promotion_patch["target_ref"] == (
        "uav_vehicle_adapter"
    )
    assert applied.output_payload["promotion_patch"] == preview.preview_payload["promotion_patch"]
    assert panel.uav_cv_markup_promotion_patch["apply_contract_schema_version"] == (
        "screph-canonical-markup-apply-plan.v2"
    )


def test_cv_adapter_does_not_call_uav_action_apply_method_as_draft_setter():
    plan = _plan()
    run = _run_payload()
    run["artifact_refs"]["markup_refs"] = "artifacts/markup_refs.json"
    run["outputs"]["action-detect"]["data"]["uav"]["detections"][0].update(
        {
            "bbox": {
                "x": 1,
                "y": 2,
                "width": 3,
                "height": 4,
                "space": "frame_px",
            },
        }
    )
    candidate_id = "uav:run-uav-assistant:action-detect:detection:det_000001"
    review = _review_draft_payload()
    review["artifact_ref"] = "artifacts/detections.jsonl"
    review["target_ref"] = candidate_id
    review["markup_candidate_id"] = candidate_id
    review["type_catalog_id"] = "uav"
    panel = SimpleNamespace(uav_cv_plan=plan, uav_cv_run=run)

    def _action_apply_without_args():
        raise AssertionError("action-style apply method must not be used as setter")

    panel.apply_uav_markup_promotion_patch = _action_apply_without_args
    runtime = AIAgentRuntime(
        settings_manager=_settings_with_policy(
            **{"ai_agent.policy.cv_mode_review_enabled": True}
        )
    )
    panel.settings_manager = _FakeSettingsManager({"cv.app_mode": "uav", "selector.app_mode": "uav"})
    runtime.attach("cv_panel", panel)
    revision = UavCvAgentProvider().build_snapshot(
        plan=plan,
        run=run,
        review=review,
    )["context_revision"]

    reviewed_preview = runtime.preview_action(ActionRequest(
            kind="cv.uav.prepare_markup_promotion_patch",
            input_payload={'markup_candidate_id': candidate_id, 'target_ref': 'uav_vehicle_adapter_no_setter', 'expected_context_revision': revision}, context=AgentContextSnapshot(source="cv", metadata={'review': review}),
            confirmed=False,
        ))
    applied = runtime.apply_action(
        ActionRequest(
            kind="cv.uav.prepare_markup_promotion_patch",
            input_payload={'markup_candidate_id': candidate_id, 'target_ref': 'uav_vehicle_adapter_no_setter', 'expected_context_revision': revision}, context=AgentContextSnapshot(source="cv", metadata={'review': review}),
            confirmed=True,
            preview_token=reviewed_preview.preview_token,
        )
    )

    assert applied.status.value == "applied"
    assert applied.error_code == ""
    assert panel.uav_cv_markup_promotion_patch["target_ref"] == (
        "uav_vehicle_adapter_no_setter"
    )


def test_cv_adapter_blocks_uav_export_draft_while_workflow_is_not_ready():
    plan = _plan()
    run = _run_payload()
    run["artifact_refs"]["markup_refs"] = "artifacts/markup_refs.json"
    panel = SimpleNamespace(uav_cv_plan=plan, uav_cv_run=run)
    runtime = AIAgentRuntime(
        settings_manager=_settings_with_policy(
            **{"ai_agent.policy.cv_mode_export_enabled": True}
        )
    )
    panel.settings_manager = _FakeSettingsManager({"cv.app_mode": "uav", "selector.app_mode": "uav"})
    runtime.attach("cv_panel", panel)
    context = runtime.preview_action(ActionRequest(kind="cv.uav.explain_context"))
    revision = context.preview_payload["snapshot"]["context_revision"]
    draft = _export_draft_payload()
    draft["markup_refs_ref"] = "artifacts/markup_refs.json"
    draft["type_catalog_id"] = "uav"

    preview = runtime.preview_action(
        ActionRequest(
            kind="cv.uav.prepare_export_draft",
            input_payload={
                "export_draft": draft,
                "expected_context_revision": revision,
            },
        )
    )
    applied = runtime.apply_action(
        ActionRequest(
            kind="cv.uav.prepare_export_draft",
            input_payload={
                "export_draft": draft,
                "expected_context_revision": revision,
            },
            confirmed=True,
        )
    )

    assert preview.status.value == "blocked"
    assert preview.error_code == "agent.cv.uav.workflow_not_ready"
    assert applied.status.value == "blocked"
    assert applied.error_code == "agent.cv.uav.workflow_not_ready"
    assert getattr(panel, "uav_cv_export_draft", None) is None


def test_cv_adapter_explain_context_uses_uav_review_and_export_context():
    plan = _plan()
    run = _run_payload()
    run["artifact_refs"] = {}
    run["outputs"]["action-detect"]["artifacts"] = {}
    panel = SimpleNamespace(
        uav_cv_plan=plan,
        uav_cv_run=run,
        uav_cv_review_decision=_review_draft_payload(),
        uav_cv_export_manifest=_export_draft_payload(),
    )
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    panel.settings_manager = _FakeSettingsManager({"cv.app_mode": "uav", "selector.app_mode": "uav"})
    runtime.attach("cv_panel", panel)

    result = runtime.preview_action(ActionRequest(kind="cv.uav.explain_context"))

    assert result.status.value == "preview"
    assert "review_state=reviewed" in result.message
    assert "export_state=exported" in result.message
    uav = result.preview_payload["snapshot"]["uav"]
    assert uav["review_context"]["decision"] == "accepted"
    assert uav["export_context"]["artifact_count"] == 1
    assert uav["export_context"]["review_ref_count"] == 1

    summary = runtime.preview_action(ActionRequest(kind="cv.uav.summarize_run"))

    assert summary.status.value == "preview"
    assert "review_state=reviewed" in summary.message
    assert "export_state=exported" in summary.message
    assert summary.preview_payload["run_summary"]["review_state"] == "reviewed"
    assert summary.preview_payload["run_summary"]["export_state"] == "exported"


def test_cv_adapter_rejects_uav_review_draft_with_stale_revision():
    plan = _plan()
    panel = SimpleNamespace(uav_cv_plan=plan, uav_cv_run=_run_payload())
    runtime = AIAgentRuntime(
        settings_manager=_settings_with_policy(
            **{"ai_agent.policy.cv_mode_review_enabled": True}
        )
    )
    panel.settings_manager = _FakeSettingsManager({"cv.app_mode": "uav", "selector.app_mode": "uav"})
    runtime.attach("cv_panel", panel)

    result = runtime.apply_action(
        ActionRequest(
            kind="cv.uav.create_review_draft",
            input_payload={
                "review_draft": _review_draft_payload(),
                "expected_context_revision": "sha256:" + "0" * 64,
            },
            confirmed=True,
        )
    )

    assert result.status.value == "failed"
    assert result.error_code == "agent.cv.uav.context_stale"
    assert getattr(panel, "uav_cv_review_draft", None) is None


def test_cv_adapter_rejects_uav_review_draft_after_review_context_changes():
    plan = _plan()
    panel = SimpleNamespace(uav_cv_plan=plan, uav_cv_run=_run_payload())
    runtime = AIAgentRuntime(
        settings_manager=_settings_with_policy(
            **{"ai_agent.policy.cv_mode_review_enabled": True}
        )
    )
    panel.settings_manager = _FakeSettingsManager({"cv.app_mode": "uav", "selector.app_mode": "uav"})
    runtime.attach("cv_panel", panel)
    context = runtime.preview_action(ActionRequest(kind="cv.uav.explain_context"))
    revision = context.preview_payload["snapshot"]["context_revision"]
    panel.uav_cv_review_decision = _review_draft_payload()

    result = runtime.apply_action(
        ActionRequest(
            kind="cv.uav.create_review_draft",
            input_payload={
                "review_draft": _review_draft_payload(),
                "expected_context_revision": revision,
            },
            confirmed=True,
        )
    )

    assert result.status.value == "failed"
    assert result.error_code == "agent.cv.uav.context_stale"
    assert getattr(panel, "uav_cv_review_draft", None) is None


def test_cv_adapter_blocks_uav_export_draft_with_stale_revision_while_workflow_is_not_ready():
    plan = _plan()
    panel = SimpleNamespace(uav_cv_plan=plan, uav_cv_run=_run_payload())
    runtime = AIAgentRuntime(
        settings_manager=_settings_with_policy(
            **{"ai_agent.policy.cv_mode_export_enabled": True}
        )
    )
    panel.settings_manager = _FakeSettingsManager({"cv.app_mode": "uav", "selector.app_mode": "uav"})
    runtime.attach("cv_panel", panel)

    result = runtime.apply_action(
        ActionRequest(
            kind="cv.uav.prepare_export_draft",
            input_payload={
                "export_draft": _export_draft_payload(),
                "expected_context_revision": "sha256:" + "0" * 64,
            },
            confirmed=True,
        )
    )

    assert result.status.value == "blocked"
    assert result.error_code == "agent.cv.uav.workflow_not_ready"
    assert getattr(panel, "uav_cv_export_draft", None) is None


def test_cv_adapter_blocks_uav_export_draft_after_export_context_changes_while_workflow_is_not_ready():
    plan = _plan()
    panel = SimpleNamespace(uav_cv_plan=plan, uav_cv_run=_run_payload())
    runtime = AIAgentRuntime(
        settings_manager=_settings_with_policy(
            **{"ai_agent.policy.cv_mode_export_enabled": True}
        )
    )
    panel.settings_manager = _FakeSettingsManager({"cv.app_mode": "uav", "selector.app_mode": "uav"})
    runtime.attach("cv_panel", panel)
    context = runtime.preview_action(ActionRequest(kind="cv.uav.explain_context"))
    revision = context.preview_payload["snapshot"]["context_revision"]
    panel.uav_cv_export_manifest = _export_draft_payload()

    result = runtime.apply_action(
        ActionRequest(
            kind="cv.uav.prepare_export_draft",
            input_payload={
                "export_draft": _export_draft_payload(),
                "expected_context_revision": revision,
            },
            confirmed=True,
        )
    )

    assert result.status.value == "blocked"
    assert result.error_code == "agent.cv.uav.workflow_not_ready"
    assert getattr(panel, "uav_cv_export_draft", None) is None


def test_cv_adapter_summarize_uav_run_preserves_evidence_refs():
    artifact_refs = {
        "source_bundle": "../../sources/uav-source.json",
        "source_inputs": "../../inputs/run-uav_source_inputs.jsonl",
        "telemetry": "../../telemetry/run-uav_telemetry.json",
        "calibration": "../../calibration/run-uav_calibration.json",
        "frame_index": "frame_index.jsonl",
        "detections": "artifacts/detections.jsonl",
        "tracks": "artifacts/tracks.jsonl",
        "geo_observations": "artifacts/geo_observations.jsonl",
        "quality_metrics": "artifacts/quality_metrics.jsonl",
        "report": "artifacts/report.json",
    }
    panel = SimpleNamespace(
        uav_cv_run={
            "schema_version": "uav-cv-run.v1",
            "run_id": "run-uav",
            "plan_id": "uav-assistant-plan",
            "status": "completed",
            "artifact_refs": artifact_refs,
            "outputs": {
                "action-detect": {
                    "data": {
                        "uav": {
                            "detections": [{"detection_id": "det-001"}],
                            "tracks": [{"track_id": "track-001"}],
                            "geo_observations": [{"observation_id": "geo-001"}],
                            "quality": [{"code": "telemetry_gap", "passed": False}],
                        }
                    }
                }
            },
            "diagnostics": [],
        }
    )
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    panel.settings_manager = _FakeSettingsManager({"cv.app_mode": "uav", "selector.app_mode": "uav"})
    runtime.attach("cv_panel", panel)

    result = runtime.preview_action(ActionRequest(kind="cv.uav.summarize_run"))

    assert result.status.value == "preview"
    assert result.preview_payload["run_summary"]["evidence_refs"] == artifact_refs
    assert "detections=1" in result.message
    assert "tracks=1" in result.message
    assert "geo_observations=1" in result.message
    assert "quality=1" in result.message
    assert "quality_failed=1" in result.message
    assert "evidence_refs=10" in result.message


def test_cv_adapter_explains_uav_detection_track_and_change_messages():
    panel = SimpleNamespace(uav_cv_run=_run_payload())
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    panel.settings_manager = _FakeSettingsManager({"cv.app_mode": "uav", "selector.app_mode": "uav"})
    runtime.attach("cv_panel", panel)

    detection = runtime.preview_action(
        ActionRequest(kind="cv.uav.explain_detection_or_track")
    )
    change = runtime.preview_action(ActionRequest(kind="cv.uav.explain_change_result"))

    assert detection.status.value == "preview"
    assert "detections=1" in detection.message
    assert "tracks=1" in detection.message
    assert change.status.value == "preview"
    assert "geo_observations=1" in change.message
    assert "quality=1" in change.message
    assert "quality_failed=1" in change.message


def test_cv_adapter_explains_uav_markup_links():
    run = _run_payload()
    run["artifact_refs"]["detections"] = "artifacts/detections.jsonl"
    run["outputs"]["action-detect"]["data"]["uav"]["detections"][0].update(
        {
            "detection_id": "det_000001",
            "frame_id": "frame",
            "class_label": "vehicle",
            "bbox": {
                "x": 1,
                "y": 2,
                "width": 3,
                "height": 4,
            },
        }
    )
    panel = SimpleNamespace(uav_cv_run=run)
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    panel.settings_manager = _FakeSettingsManager({"cv.app_mode": "uav", "selector.app_mode": "uav"})
    runtime.attach("cv_panel", panel)

    result = runtime.preview_action(ActionRequest(kind="cv.uav.explain_markup_links"))

    assert result.status.value == "preview"
    # A single-frame pseudo-track remains runtime evidence, but cannot be
    # promoted to a canonical TRACK_GROUP without an actual temporal series.
    assert result.preview_payload["candidate_count"] == 3
    assert result.preview_payload["by_evidence_kind"]["detection"] == 1
    assert "track" not in result.preview_payload["by_evidence_kind"]
    assert result.preview_payload["links"][0]["type_id"] == "VEHICLE"
    assert "bbox" not in result.message
    assert "coordinates" not in result.message


def test_cv_adapter_previews_uav_preflight_inputs():
    panel = SimpleNamespace(uav_cv_plan=_plan(), uav_cv_input_bundle=_inputs())
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    panel.settings_manager = _FakeSettingsManager({"cv.app_mode": "uav", "selector.app_mode": "uav"})
    runtime.attach("cv_panel", panel)

    result = runtime.preview_action(
        ActionRequest(
            kind="cv.uav.preflight_inputs",
            input_payload={},
        )
    )

    assert result.status.value == "preview"
    assert result.requires_confirmation is False
    assert result.preview_payload["preflight_report"]["status"] == "ok"
    assert result.preview_payload["preflight_report"]["inputs"]["source_refs"] == ["frame"]
