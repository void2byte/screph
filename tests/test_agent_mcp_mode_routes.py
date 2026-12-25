"""Source qualification of six CV dispatch variants, with real typed providers.

The panel surface is a synthetic owner. AgentToolSession, router, adapters,
provider validation and review guards are production code. No model, network,
equipment or visible window is used; these are not Desktop qualifications.
"""
from copy import deepcopy
from dataclasses import replace

import pytest

from ai_agent import AIAgentRuntime
from ai_agent.chat.contracts import AgentChatRequest
from ai_agent.contracts import ActionRequest, ActionStatus, AgentContextSnapshot
from ai_agent.history import AgentHistoryStore
from screen_selector.cv.mode_markup import ModeMarkupReviewDecision
from tests.test_ai_agent_cv_adapter_live import _make_cv_panel_snapshot_source
from tests.test_ai_agent_cv_uav_adapter import _FakeSettingsManager, _plan
from tests.test_general_image_agent_provider import _markup_package as general_package
from tests.test_gui_automation_agent_provider import _markup_package as gui_package
from tests.test_ground_robotics_agent_provider import _markup_package as ground_package


def _session(tmp_path, *, review=None):
    settings = _FakeSettingsManager({
        "ai_agent.policy.cv_mode_review_enabled": True,
        "cv.app_mode": "general", "selector.app_mode": "general",
    })
    panel = _make_cv_panel_snapshot_source()
    panel.mw.settings_manager = settings
    runtime = AIAgentRuntime(settings_manager=settings, history_store=AgentHistoryStore(
        history_path=tmp_path / "history.jsonl", mirror_project_history=False))
    runtime.attach("cv_panel", panel)
    context = AgentContextSnapshot(source="cv", competence="cv",
        metadata={"review": review.to_dict()} if review is not None else {})
    request = AgentChatRequest("mode-route-turn", "mode-route-task", "Inspect the synthetic typed CV owner.",
                               invocation_context={"surface": "cv", "competence": "cv"})
    return runtime, panel, runtime.create_tool_session(request, context), context


@pytest.mark.parametrize("kind,attribute,factory", [
    ("cv.general.explain_markup_links", "general_image_cv_markup_refs", general_package),
    ("cv.gui_automation.explain_markup_links", "gui_automation_cv_markup_refs", gui_package),
    ("cv.ground_robotics.explain_markup_links", "ground_robotics_cv_markup_refs", ground_package),
])
def test_tool_dispatch_reads_actual_typed_markup_links_without_mutation(qapp, tmp_path, kind, attribute, factory):
    runtime, panel, session, _context = _session(tmp_path)
    package = factory()
    setattr(panel, attribute, package)
    before = deepcopy(package.to_dict())
    try:
        execution = session.invoke(kind, {})
        assert execution.payload["status"] == "applied", execution.payload
        assert not execution.proposed_actions and not execution.images
        summary = execution.payload["output"]["markup_links"]
        assert summary["source_id"] == package.source_id
        assert summary["type_catalog_id"] == before["type_catalog_id"]
        assert summary["candidate_count"] == len(package.refs) == 1
        assert summary["by_evidence_kind"] == {package.refs[0].evidence_kind: 1}
        assert summary["candidates"][0]["markup_candidate_id"] == package.refs[0].markup_candidate_id
        assert summary["candidates"][0]["type_id"] == package.refs[0].type_id
        assert all("geometry" not in item for item in summary["candidates"])
        assert getattr(panel, attribute) is package and package.to_dict() == before
        assert not getattr(panel, "gui_automation_cv_review_draft", None)
    finally:
        session.cancel()


def test_gui_review_dispatch_proposes_typed_draft_and_requires_confirmation(qapp, tmp_path):
    package = gui_package()
    ref = package.refs[0]
    review = ModeMarkupReviewDecision(decision_id="qualification-review", source_id=package.source_id,
        decision="accepted", markup_candidate_id=ref.markup_candidate_id,
        type_catalog_id=ref.type_catalog_id, type_id=ref.type_id)
    runtime, panel, session, context = _session(tmp_path, review=review)
    panel.gui_automation_cv_markup_refs = package
    before = deepcopy(package.to_dict())
    reader = None
    try:
        inspected = session.invoke("cv.gui_automation.explain_context", {})
        assert inspected.payload["status"] == "applied", inspected.payload
        revision = inspected.payload["output"]["snapshot"]["context_revision"]
        arguments = {"review_draft": review.to_dict(), "expected_context_revision": revision}
        proposed = session.invoke("cv.gui_automation.create_review_draft", arguments)
        assert proposed.payload["status"] == "preview", proposed.payload
        proposal, = proposed.proposed_actions
        assert proposal["preview_payload"]["review_draft"] == review.to_dict()
        assert proposal["preview_token"] and proposal["permission_required"]
        assert not getattr(panel, "gui_automation_cv_review_draft", None)
        denied = runtime.apply_action(ActionRequest(proposal["kind"], arguments, context=context,
            request_id=proposal["action_id"], preview_token=proposal["preview_token"], confirmed=False))
        assert denied.status is ActionStatus.BLOCKED and denied.requires_confirmation
        assert not getattr(panel, "gui_automation_cv_review_draft", None)
        approved = ActionRequest(proposal["kind"], arguments, context=context,
            request_id=proposal["action_id"], preview_token=proposal["preview_token"], confirmed=True)
        applied = runtime.apply_action(approved)
        assert applied.status is ActionStatus.APPLIED, applied
        assert applied.output_payload["review_draft"] == review.to_dict()
        stored = panel.gui_automation_cv_review_draft
        assert ModeMarkupReviewDecision.from_dict(stored).to_dict() == review.to_dict()
        # Read from a fresh context with no injected review metadata: the
        # provider must now resolve the actual stored owner draft.
        reader = runtime.create_tool_session(
            AgentChatRequest("review-readback-turn", "mode-route-task", "Read the stored review."),
            AgentContextSnapshot(source="cv", competence="cv"))
        reread = reader.invoke("cv.gui_automation.explain_context", {})
        assert reread.payload["status"] == "applied", reread.payload
        observed = reread.payload["output"]["snapshot"]["gui_automation"]
        assert observed["review"] == stored and observed["review_state"] == "accepted"
        assert panel.gui_automation_cv_markup_refs is package and package.to_dict() == before
    finally:
        if reader is not None:
            reader.cancel()
        session.cancel()


def test_gui_review_dispatch_rejects_stale_context_before_draft_write(qapp, tmp_path):
    package = gui_package()
    ref = package.refs[0]
    review = ModeMarkupReviewDecision(decision_id="stale-review", source_id=package.source_id,
        decision="accepted", markup_candidate_id=ref.markup_candidate_id,
        type_catalog_id=ref.type_catalog_id, type_id=ref.type_id)
    runtime, panel, session, _context = _session(tmp_path, review=review)
    panel.gui_automation_cv_markup_refs = package
    try:
        rejected = session.invoke("cv.gui_automation.create_review_draft", {
            "review_draft": review.to_dict(), "expected_context_revision": "sha256:" + "0" * 64})
        assert rejected.payload["status"] == "failed", rejected.payload
        assert rejected.payload["error_code"] == "agent.cv.context_stale"
        assert not rejected.proposed_actions and not getattr(panel, "gui_automation_cv_review_draft", None)
    finally:
        session.cancel()


@pytest.mark.parametrize("kind", ["cv.uav.validate_source_bundle", "cv.uav.validate_geospatial_contract"])
@pytest.mark.parametrize("complete", [True, False], ids=["valid_contract", "intentional_missing_contract"])
def test_uav_validation_dispatch_uses_actual_plan_contract_and_never_executes(qapp, tmp_path, kind, complete):
    runtime, panel, session, _context = _session(tmp_path)
    plan = _plan()
    if not complete:
        source = replace(plan.source_bundle, source_id="") if kind.endswith("source_bundle") else replace(
            plan.source_bundle, telemetry_ref="", calibration_ref="", geo_transform_ref="")
        plan = replace(plan, source_bundle=source)
    panel.uav_cv_plan = plan
    before = deepcopy(plan.to_dict())
    try:
        result = session.invoke(kind, {})
        assert not result.proposed_actions and not result.images
        output = result.payload["output"]
        assert result.payload["status"] == ("applied" if complete else "blocked"), result.payload
        assert output["status"] == ("ok" if complete else "blocked")
        if kind.endswith("source_bundle"):
            assert output["source_bundle"]["source_id"] == plan.source_bundle.source_id
            assert output["source_bundle"]["source_kind"] == "image_file"
            assert output["source_bundle"]["has_frame_time_contract"] is True
            if not complete:
                assert output["diagnostics"][0]["code"] == "agent.cv.uav.source_bundle_invalid"
                assert output["diagnostics"][0]["details"]["missing_fields"] == ["source_id"]
        else:
            contract = output["geospatial_contract"]
            assert all(contract[key] is complete for key in ("telemetry_valid", "calibration_valid", "geo_transform_valid"))
            assert (not output["diagnostics"]) is complete
        assert panel.uav_cv_plan is plan and plan.to_dict() == before
        assert not getattr(panel, "uav_cv_run", None) and not getattr(panel, "uav_cv_review_draft", None)
    finally:
        session.cancel()
