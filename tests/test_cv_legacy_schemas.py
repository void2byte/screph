"""Retained CV tools keep finite arguments, owner authority and real proposals."""
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest
from jsonschema import Draft202012Validator

from ai_agent.adapters.cv import CVAgentAdapter
from ai_agent.adapters.cv_legacy_schemas import cv_legacy_input_schemas
from ai_agent.contracts import ActionRequest, ActionSpec, ActionStatus


def test_all_64_retained_cv_schemas_are_closed_and_valid():
    schemas = cv_legacy_input_schemas()
    assert len(schemas) == 64
    for kind, schema in schemas.items():
        Draft202012Validator.check_schema(schema)
        assert schema["type"] == "object", kind
        assert schema["additionalProperties"] is False, kind
        assert not Draft202012Validator(schema).is_valid({"owner_override": True}), kind
        if kind.count(".") == 2:
            assert not {"plan", "run", "review", "export", "workspace_context", "selection",
                        "inputs", "sensor_context", "mcap_writer_backend_available"}.intersection(
                            schema["properties"]), kind
    schemas["cv.save_snippet"]["properties"].clear()
    assert "snippet_id" in cv_legacy_input_schemas()["cv.save_snippet"]["properties"]


@pytest.mark.parametrize("kind,payload", [
    ("cv.explain_node_payload", {"node_id": []}),
    ("cv.compare_methods", {"methods": ["one"]}),
    ("cv.insert_snippet", {"snippet_id": "x", "target_anchor": [1, 2, 3]}),
    ("cv.uav.preflight_inputs", {"inputs": {"frames": []}}),
    ("cv.uav.create_plan_draft", {"draft_plan": {"cv_mode": "industrial", "plan_id": "p", "actions": []}}),
    ("cv.industrial.prepare_export_draft", {"export_draft": {
        "schema_version": "industrial-cv-export-manifest.v1", "session_id": "s", "run_id": "r",
        "run_ref": "r.json", "plan_ref": "p.json", "review_required": False}}),
])
def test_invalid_model_arguments_are_rejected(kind, payload):
    assert not Draft202012Validator(cv_legacy_input_schemas()[kind]).is_valid(payload)


def test_schemas_accept_actual_owner_serialized_drafts_and_optional_defaults():
    from tests.test_ai_agent_cv_uav_adapter import _plan, _review_draft_payload
    from tests.test_ai_agent_cv_adapter_live import _make_industrial_plan, _industrial_review_draft_payload
    from screen_selector.cv.ground_robotics.domain.plans import GroundRobotCvPlan
    from screen_selector.cv.ground_robotics.domain.actions import GroundRobotAction, GroundRobotActionStep
    from screen_selector.cv.mode_markup import ModeMarkupReviewDecision
    from screen_selector.cv.industrial.domain.review import IndustrialReviewDecision
    from screen_selector.cv.uav.domain.review import UavReviewDecision
    plans = {"industrial": _make_industrial_plan(metric=True), "uav": _plan(),
        "ground_robotics": GroundRobotCvPlan("p", (GroundRobotAction("a", "inspect",
            steps=(GroundRobotActionStep("s", "threshold_mask"),)),))}
    schemas = cv_legacy_input_schemas()
    for mode, plan in plans.items():
        Draft202012Validator(schemas[f"cv.{mode}.create_plan_draft"]).validate(
            {"draft_plan": plan.to_dict()})
    generic = ModeMarkupReviewDecision("d", "s", "rejected", "candidate", "general_image")
    Draft202012Validator(schemas["cv.general.create_review_draft"]).validate(
        {"review_draft": generic.to_dict()})
    for mode, review in (
        ("industrial", IndustrialReviewDecision.from_dict(_industrial_review_draft_payload())),
        ("uav", UavReviewDecision.from_dict(_review_draft_payload())),
    ):
        Draft202012Validator(schemas[f"cv.{mode}.create_review_draft"]).validate(
            {"review_draft": review.to_dict()})


def test_file_export_is_a_frozen_one_use_proposal(tmp_path):
    from tests.test_ai_agent_cv_save_snippet_routes import _runtime_with_cv_panel
    runtime, panel = _runtime_with_cv_panel()
    adapter = runtime.action_router.adapters["cv"]
    spec = ActionSpec("cv.save_snippet", "cv", "Save", permission_required=True)
    request = ActionRequest(kind=spec.kind, input_payload={
        "snippet_id": "Review This", "snippets_dir": str(tmp_path / "new"),
    })
    preview = adapter.preview(request, spec)
    assert preview.status is ActionStatus.PREVIEW
    assert preview.preview_token and preview.requires_confirmation
    destination = preview.preview_payload["destination_path"]
    assert destination in preview.message
    assert not (tmp_path / "new").exists()
    assert adapter.apply(replace(request, confirmed=True), spec).status is ActionStatus.BLOCKED
    # The reviewed graph package is retained even when the live graph changes.
    panel.pipeline_editor.set_graph_spec(None)
    applied = adapter.apply(replace(request, confirmed=True, preview_token=preview.preview_token), spec)
    assert applied.status is ActionStatus.APPLIED
    assert (tmp_path / "new" / "review_this.json").exists()
    assert adapter.apply(replace(request, confirmed=True, preview_token=preview.preview_token), spec).status is ActionStatus.BLOCKED


def _tool_session(runtime):
    from ai_agent.action_registry import AgentActionRegistry
    from ai_agent.chat.contracts import AgentChatRequest
    from ai_agent.chat.tool_session import AgentToolSession
    from ai_agent.contracts import AgentContextSnapshot
    registry = AgentActionRegistry()
    schemas = cv_legacy_input_schemas()
    for spec in runtime.action_router.registry.specs():
        registry.register(replace(spec, input_schema=schemas[spec.kind])
                          if spec.kind in schemas else spec)
    runtime.action_router.registry = registry
    session = AgentToolSession(runtime, AgentChatRequest("turn", "session", "Save the snippet"),
                               AgentContextSnapshot(source="cv", competence="cv"))
    session.invoke("agent.use_competence", {"competence": "cv"})
    return session


def test_tool_session_publishes_and_applies_actual_cv_file_proposal(tmp_path, qapp):
    from tests.test_ai_agent_cv_save_snippet_routes import _runtime_with_cv_panel
    runtime, _ = _runtime_with_cv_panel()
    session = _tool_session(runtime)
    result = session.invoke("cv.save_snippet", {"snippet_id": "reviewed", "snippets_dir": str(tmp_path)})
    assert len(result.proposed_actions) == 1, result
    proposal = result.proposed_actions[0]
    assert proposal["preview_token"]
    assert not (tmp_path / "reviewed.json").exists()
    applied = runtime.apply_action(ActionRequest(kind=proposal["kind"],
        input_payload=proposal["input_payload"], request_id=proposal["action_id"],
        context=session.context, preview_token=proposal["preview_token"], confirmed=True))
    assert applied.status is ActionStatus.APPLIED, applied
    assert (tmp_path / "reviewed.json").exists()


def test_tool_session_publishes_and_applies_actual_mode_review_proposal(qapp):
    from ai_agent import AIAgentRuntime
    from tests.test_ai_agent_cv_uav_adapter import _settings_with_policy
    runtime = AIAgentRuntime(settings_manager=_settings_with_policy(
        **{"ai_agent.policy.cv_mode_review_enabled": True}))
    panel = SimpleNamespace()
    runtime.attach("cv", panel)
    session = _tool_session(runtime)
    result = session.invoke("cv.general.create_review_draft", {"review_draft": _review()})
    assert len(result.proposed_actions) == 1, result
    proposal = result.proposed_actions[0]
    assert not hasattr(panel, "general_image_cv_review_draft")
    applied = runtime.apply_action(ActionRequest(kind=proposal["kind"],
        input_payload=proposal["input_payload"], request_id=proposal["action_id"],
        context=session.context, preview_token=proposal["preview_token"], confirmed=True))
    assert applied.status is ActionStatus.APPLIED, applied
    assert panel.general_image_cv_review_draft["decision_id"] == "d"


def _review():
    return {"schema_version": "cv-mode-markup-review-decision.v2", "decision_id": "d",
            "source_id": "source", "artifact_ref": "artifacts/a.json", "decision": "rejected",
            "markup_candidate_id": "candidate", "type_catalog_id": "general_image", "type_id": "OBJECT"}


def test_mode_review_roundtrip_captures_provider_revision_and_token():
    panel = SimpleNamespace()
    adapter = CVAgentAdapter(panel)
    spec = ActionSpec("cv.general.create_review_draft", "cv", "Review", permission_required=True)
    request = ActionRequest(kind=spec.kind, input_payload={"review_draft": _review()})
    preview = adapter.preview(request, spec)
    assert preview.status is ActionStatus.PREVIEW, preview
    assert preview.preview_token
    assert not hasattr(panel, "general_image_cv_review_draft")
    assert adapter.apply(replace(request, confirmed=True), spec).status is ActionStatus.BLOCKED
    applied = adapter.apply(replace(request, confirmed=True, preview_token=preview.preview_token), spec)
    assert applied.status is ActionStatus.APPLIED, applied
    assert panel.general_image_cv_review_draft["decision_id"] == "d"


def test_mode_proposal_rejects_changed_owner_context():
    panel = SimpleNamespace()
    adapter = CVAgentAdapter(panel)
    spec = ActionSpec("cv.general.create_review_draft", "cv", "Review", permission_required=True)
    request = ActionRequest(kind=spec.kind, input_payload={"review_draft": _review()})
    preview = adapter.preview(request, spec)
    # Published candidate context, including content revision, owns freshness.
    panel.general_image_cv_markup_refs = {"schema_version": "cv-mode-markup-refs.v1",
        "source_id": "other-source", "type_catalog_id": "general_image", "refs": []}
    applied = adapter.apply(replace(request, confirmed=True, preview_token=preview.preview_token), spec)
    assert applied.status is ActionStatus.FAILED
    assert applied.error_code == "agent.cv.context_stale"
    assert not hasattr(panel, "general_image_cv_review_draft")


def test_real_feature_promotion_stores_exact_reviewed_constructor_timestamps(qapp):
    from screen_selector.cv.mode_markup import (
        ModeMarkupRefPackage, ModeMarkupReviewDecision, make_mode_markup_ref,
    )
    from screen_selector.selector.domain.geometry import GeometryKind, GeometryV1
    ref = make_mode_markup_ref(source_id="source", catalog_id="general_image",
        type_value="REGION", evidence_kind="region", evidence_id="region",
        source_artifact_ref="artifacts/regions.json", geometry=GeometryV1(
            kind=GeometryKind.POLYGON, points=((1, 2), (4, 2), (4, 6), (1, 6)),
            coordinate_space="screenshot_raw_px", source_size=(20, 20),
            source_revision="source-r1").to_payload())
    package = ModeMarkupRefPackage("source", "general_image", (ref,))
    review = ModeMarkupReviewDecision("d", "source", "accepted", ref.markup_candidate_id,
        "general_image", type_id="REGION", artifact_ref="artifacts/regions.json",
        created_at="2026-10-23T10:00:00+00:00")
    from tests.test_general_image_promotion_freshness import _panel
    panel = _panel()
    panel.general_image_cv_markup_refs = package.to_dict()
    panel.general_image_cv_review_decision = review.to_dict()
    panel.general_image_cv_markup_refs_ref = "sources/source/markup_refs.json"
    adapter = CVAgentAdapter(panel)
    spec = ActionSpec("cv.general.prepare_markup_promotion_patch", "cv", "Promote", permission_required=True)
    request = ActionRequest(kind=spec.kind, input_payload={"target_ref": "region"})
    preview = adapter.preview(request, spec)
    assert preview.status is ActionStatus.PREVIEW, preview
    approved = preview.preview_payload["promotion_patch"]
    assert approved["operations"][0]["target_kind"] == "feature"
    applied = adapter.apply(replace(request, confirmed=True, preview_token=preview.preview_token), spec)
    assert applied.status is ActionStatus.APPLIED, applied
    assert panel.general_image_cv_markup_promotion_patch == approved
    assert applied.output_payload["promotion_patch"] == approved


def test_uav_preflight_receives_only_typed_owner_inputs():
    from ai_agent.adapters.cv_modes.context import _mode_command_payload
    from screen_selector.cv.uav.domain.sources import UavInputBundle
    from screen_selector.cv.uav.agent_provider import UavCvAgentProvider
    from screen_selector.cv.agent_contracts import CVModeAgentCommand
    inputs = UavInputBundle.from_frames({"f": np.zeros((2, 2, 3), dtype=np.uint8)})
    request = ActionRequest(kind="cv.uav.preflight_inputs", input_payload={})
    payload = _mode_command_payload(SimpleNamespace(uav_cv_input_bundle=inputs), request, cv_mode="uav")
    assert payload["inputs"] is inputs
    result = UavCvAgentProvider().preview(CVModeAgentCommand(kind=request.kind, payload=payload))
    assert result.payload["preflight_report"]["inputs"]["available"] is True
    missing = _mode_command_payload(SimpleNamespace(), replace(request, input_payload={"inputs": {}}), cv_mode="uav")
    result = UavCvAgentProvider().preview(CVModeAgentCommand(kind=request.kind, payload=missing))
    assert any(d["code"] == "uav_inputs_missing" for d in result.diagnostics)


def test_owner_still_rejects_invalid_review_and_default_off_policy():
    from tests.test_ai_agent_cv_uav_adapter import _settings_with_policy, _plan
    from ai_agent import AIAgentRuntime
    adapter = CVAgentAdapter(SimpleNamespace())
    spec = ActionSpec("cv.general.create_review_draft", "cv", "Review", permission_required=True)
    result = adapter.preview(ActionRequest(kind=spec.kind, input_payload={"review_draft": {}}), spec)
    assert result.status is ActionStatus.FAILED
    assert not result.preview_token
    runtime = AIAgentRuntime(settings_manager=_settings_with_policy())
    runtime.attach("cv", SimpleNamespace())
    result = runtime.preview_action(ActionRequest(kind="cv.uav.create_plan_draft",
        input_payload={"draft_plan": _plan().to_dict()}))
    assert result.status is ActionStatus.BLOCKED
    assert "policy" in result.error_code
