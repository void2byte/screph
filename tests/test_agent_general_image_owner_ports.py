"""Agent drafts must reach the real General workspace and its provenance checks."""
from copy import deepcopy
from dataclasses import replace
import json

import pytest

from ai_agent import AIAgentRuntime, ActionRequest
from ai_agent.contracts import ActionStatus
from screen_selector.cv.panel.general_image_workspace import (
    apply_general_image_cv_markup_promotion_patch,
    general_image_workspace_snapshot,
    prepare_general_image_cv_markup_promotion_patch,
)
from tests.test_ai_agent_cv_save_snippet_routes import _SettingsManager
from tests.test_general_image_promotion_freshness import _panel


def _runtime(panel):
    runtime = AIAgentRuntime(settings_manager=_SettingsManager())
    runtime.attach("cv", panel)
    return runtime


def _prepare_agent(runtime):
    request = ActionRequest(kind="cv.general.prepare_markup_promotion_patch",
        input_payload={"target_ref": "agent_target", "name": "Confirmed Agent target"})
    preview = runtime.preview_action(request)
    assert preview.status is ActionStatus.PREVIEW, preview
    return request, preview


def _apply_agent(runtime, request, preview):
    return runtime.apply_action(replace(request, confirmed=True, preview_token=preview.preview_token))


def test_agent_promotion_reaches_real_owner_receipt_and_ui_apply(qapp):
    panel = _panel()
    runtime = _runtime(panel)
    request, preview = _prepare_agent(runtime)
    assert not hasattr(panel, "general_image_cv_markup_promotion_patch")
    applied = _apply_agent(runtime, request, preview)
    assert applied.status is ActionStatus.APPLIED, applied
    approved = preview.preview_payload["promotion_patch"]
    assert approved["markup_refs_ref"] == panel.general_image_cv_markup_refs_ref
    properties = approved["operations"][0]["payload"]["properties"]
    assert properties["markup_refs_ref"] == panel.general_image_cv_markup_refs_ref
    assert properties["mode_package_ref"] == panel.general_image_cv_markup_refs_ref
    assert panel.general_image_cv_markup_promotion_patch == approved
    receipt = panel.general_image_cv_markup_promotion_patch_outcome
    assert receipt["payload"]["promotion_patch"] == approved
    assert receipt["owner_binding"][1:] == ("project_A", 1)
    assert general_image_workspace_snapshot(panel)["promotion_patch"]["available"] is True
    result = apply_general_image_cv_markup_promotion_patch(panel)
    assert result["applied"] is True
    target = panel.canvas_controller.elements_cache["agent_target"]
    assert target.name == "Confirmed Agent target"
    assert target.uuid_val == approved["operations"][0]["payload"]["uuid_val"]
    assert not hasattr(panel, "general_cv_markup_promotion_patch")


def test_agent_review_draft_reaches_real_workspace_snapshot(qapp):
    panel = _panel()
    draft = deepcopy(panel.general_image_cv_review_decision)
    draft["decision"] = "rejected"
    del panel.general_image_cv_review_decision
    runtime = _runtime(panel)
    request = ActionRequest(kind="cv.general.create_review_draft", input_payload={"review_draft": draft})
    preview = runtime.preview_action(request)
    assert preview.status is ActionStatus.PREVIEW
    applied = _apply_agent(runtime, request, preview)
    assert applied.status is ActionStatus.APPLIED
    assert panel.general_image_cv_review_draft["decision"] == "rejected"
    assert general_image_workspace_snapshot(panel)["review"]["decision"] == "rejected"
    assert not hasattr(panel, "general_cv_review_draft")


@pytest.mark.parametrize("change", ["project", "generation", "current_draft"])
def test_agent_stage_rejects_changed_preview_owner_before_any_write(qapp, change):
    panel = _panel()
    runtime = _runtime(panel)
    request, preview = _prepare_agent(runtime)
    if change == "project":
        panel.canvas_controller.data_manager.current_project_id = "project_B"
    elif change == "generation":
        panel.canvas_controller._project_generation += 1
    else:
        prepare_general_image_cv_markup_promotion_patch(panel)
    before = deepcopy(vars(panel))
    result = _apply_agent(runtime, request, preview)
    assert result.status is ActionStatus.BLOCKED, result
    assert getattr(panel, "general_image_cv_markup_promotion_patch", None) == before.get("general_image_cv_markup_promotion_patch")
    assert getattr(panel, "general_image_cv_markup_promotion_patch_outcome", None) == before.get("general_image_cv_markup_promotion_patch_outcome")
    assert panel.canvas_controller.elements_cache == {}


def test_agent_revert_restores_original_owner_receipt_after_json_roundtrip(qapp):
    panel = _panel()
    previous = deepcopy(prepare_general_image_cv_markup_promotion_patch(panel))
    previous_receipt = deepcopy(panel.general_image_cv_markup_promotion_patch_outcome)
    runtime = _runtime(panel)
    request, preview = _prepare_agent(runtime)
    applied = _apply_agent(runtime, request, preview)
    assert applied.status is ActionStatus.APPLIED, applied
    token = json.loads(json.dumps(applied.output_payload["revert_token"]))
    reverted = runtime.revert_action(token)
    assert reverted.status is ActionStatus.APPLIED, reverted
    assert panel.general_image_cv_markup_promotion_patch == previous
    assert json.dumps(panel.general_image_cv_markup_promotion_patch_outcome, sort_keys=True) == json.dumps(previous_receipt, sort_keys=True)
    assert apply_general_image_cv_markup_promotion_patch(panel)["applied"] is True


def test_agent_revert_cannot_restore_prior_receipt_after_source_change(qapp):
    panel = _panel()
    prepare_general_image_cv_markup_promotion_patch(panel)
    runtime = _runtime(panel)
    request, preview = _prepare_agent(runtime)
    applied = _apply_agent(runtime, request, preview)
    assert applied.status is ActionStatus.APPLIED, applied
    panel.general_image_cv_markup_refs["refs"][0]["properties"]["confidence"] = 0.1
    patch = deepcopy(panel.general_image_cv_markup_promotion_patch)
    receipt = deepcopy(panel.general_image_cv_markup_promotion_patch_outcome)
    result = runtime.revert_action(json.loads(json.dumps(applied.output_payload["revert_token"])))
    assert result.status is ActionStatus.BLOCKED
    assert panel.general_image_cv_markup_promotion_patch == patch
    assert panel.general_image_cv_markup_promotion_patch_outcome == receipt
    assert panel.canvas_controller.elements_cache == {}


@pytest.mark.parametrize("change", ["project", "draft", "receipt"])
def test_agent_revert_rejects_changed_owner_or_current_state_without_write(qapp, change):
    panel = _panel()
    runtime = _runtime(panel)
    request, preview = _prepare_agent(runtime)
    applied = _apply_agent(runtime, request, preview)
    assert applied.status is ActionStatus.APPLIED, applied
    if change == "project":
        panel.canvas_controller.data_manager.current_project_id = "project_B"
    elif change == "draft":
        panel.general_image_cv_markup_promotion_patch["target_ref"] = "other"
    else:
        panel.general_image_cv_markup_promotion_patch_outcome["payload"]["context_revision"] = "changed"
    patch = deepcopy(panel.general_image_cv_markup_promotion_patch)
    receipt = deepcopy(panel.general_image_cv_markup_promotion_patch_outcome)
    result = runtime.revert_action(json.loads(json.dumps(applied.output_payload["revert_token"])))
    assert result.status is ActionStatus.BLOCKED
    assert panel.general_image_cv_markup_promotion_patch == patch
    assert panel.general_image_cv_markup_promotion_patch_outcome == receipt
    assert panel.canvas_controller.elements_cache == {}
