from __future__ import annotations

from copy import deepcopy

import pytest
from jsonschema import Draft202012Validator, ValidationError

from ai_agent import ActionRequest
from ai_agent.contracts import ActionStatus
from ai_agent.adapters.cv_pipeline_authoring import PROTECTED_CODE_PARAMS
from ai_agent.adapters.cv_workflow_schemas import cv_workflow_input_schemas
from screen_selector.cv.programmable.contracts import validate_published_source
from tests.agent_test_doubles import apply_previewed_action
from tests.test_ai_agent_cv_pipeline_mutation_apply import _pipeline_runtime

SOURCE = "def process(inputs):\n    return {'image': inputs['image']}\n"
CONTRACT = {"version": 1, "inputs": [{"key": "image", "kind": "image"}],
            "outputs": [{"key": "detections", "kind": "detections"}]}


def _code_runtime():
    runtime, panel = _pipeline_runtime()
    result = apply_previewed_action(runtime, ActionRequest(kind="cv.create_pipeline_draft",
        input_payload={"steps": ["python_code", "python_code"]}))
    assert result.status is ActionStatus.APPLIED
    return runtime, panel


def _publish(runtime, panel, **overrides):
    step = panel.pipeline_editor.get_spec().steps[1]
    operation = {"op": "publish_code", "step_id": step.id, "source": SOURCE,
                 "expected_source_revision": step.params["revision"], **overrides}
    request = ActionRequest(kind="cv.patch_pipeline_spec", input_payload={"operations": [operation]})
    return request, runtime.preview_action(request)


def _apply(runtime, request, preview):
    return runtime.apply_action(ActionRequest(kind=request.kind, input_payload=request.input_payload,
                                             confirmed=True, preview_token=preview.preview_token))


def test_typed_pipeline_steps_apply_owner_parameters_and_preserve_linear_spec():
    runtime, panel = _pipeline_runtime()
    result = apply_previewed_action(runtime, ActionRequest(kind="cv.create_pipeline_draft",
        input_payload={"steps": [{"step_type": "canny", "params": {"threshold1": 31, "threshold2": 92}},
                                 {"step_type": "python_code", "enabled": False}]}))
    assert result.status is ActionStatus.APPLIED
    current = panel.pipeline_editor.get_spec()
    assert current.spec_kind == "linear_pipeline"
    assert current.steps[0].params["threshold1"] == 31
    assert current.steps[1].params["trusted_code"] is False
    assert current.steps[1].enabled is False


def test_reviewed_pipeline_edit_does_not_dispatch_automatic_cv(monkeypatch, qtbot):
    from types import SimpleNamespace
    from PySide6.QtWidgets import QCheckBox
    from screen_selector.cv.panel.params import request_auto_recalculate_result

    runtime, panel = _pipeline_runtime()
    automatic = []
    panel.auto_recalculate_result_chk = QCheckBox()
    qtbot.addWidget(panel.auto_recalculate_result_chk)
    panel.auto_recalculate_result_chk.setChecked(True)
    panel.automatic_compute = SimpleNamespace(invalidate=lambda: None,
        clear_pending=lambda: None, request=lambda **kwargs: automatic.append(kwargs))
    transition = panel.pipeline_editor.apply_spec_transition

    def changed(*args, **kwargs):
        result = transition(*args, **kwargs)
        request_auto_recalculate_result(panel)
        return result

    monkeypatch.setattr(panel.pipeline_editor, 'apply_spec_transition', changed)
    result = apply_previewed_action(runtime, ActionRequest(kind="cv.create_pipeline_draft",
        input_payload={"steps": ["canny"]}))
    assert result.status is ActionStatus.APPLIED
    assert not automatic
    assert panel.auto_recalculate_result_chk.isChecked()
    assert not panel._restoring_selection_analysis_state
    assert request_auto_recalculate_result(panel)
    assert automatic == [{"force_save": False}]


def test_update_step_targets_exact_id_and_preserves_other_step_and_pipeline_identity():
    runtime, panel = _code_runtime()
    before = deepcopy(panel.pipeline_editor.get_spec())
    result = apply_previewed_action(runtime, ActionRequest(kind="cv.patch_pipeline_spec",
        input_payload={"operations": [{"op": "update_step", "step_id": before.steps[1].id,
                                       "params": {"timeout_seconds": 5}}]}))
    assert result.status is ActionStatus.APPLIED
    after = panel.pipeline_editor.get_spec()
    assert after.spec_id == before.spec_id
    assert after.spec_kind == "linear_pipeline"
    assert after.steps[0] == before.steps[0]
    assert after.steps[1].id == before.steps[1].id
    assert after.steps[1].params["timeout_seconds"] == 5


def test_publish_code_uses_owner_digests_and_stays_untrusted():
    runtime, panel = _code_runtime()
    before = deepcopy(panel.pipeline_editor.get_spec())
    request, preview = _publish(runtime, panel, contract=CONTRACT)
    assert preview.status is ActionStatus.PREVIEW
    published = preview.preview_payload["code_publications"][0]
    assert published["revision"] == 1
    assert published["trusted_code"] is False
    result = _apply(runtime, request, preview)
    assert result.status is ActionStatus.APPLIED
    after = panel.pipeline_editor.get_spec()
    assert after.steps[0] == before.steps[0]
    params = after.steps[1].params
    assert params["trusted_code"] is False
    assert validate_published_source(params) == SOURCE
    from screen_selector.cv.programmable.contracts import resolve_contract
    assert resolve_contract(params, "python_code").outputs[0].kind == "detections"


@pytest.mark.parametrize("overrides", [
    {"source": "broken python"}, {"source": "async def process(inputs):\n    return {}"},
    {"source": "def process():\n    return {}"}, {"source": "#" + "я" * 40000},
    {"expected_source_revision": 99},
    {"contract": {**CONTRACT, "outputs": [{"key": "bad", "kind": "unknown"}]}},
    {"trusted_code": True}, {"source_digest": "0" * 64},
])
def test_malformed_code_publication_does_not_mutate_owner(overrides):
    runtime, panel = _code_runtime()
    before = deepcopy(panel.pipeline_editor.get_spec())
    _request, preview = _publish(runtime, panel, **overrides)
    assert preview.status is ActionStatus.FAILED
    assert panel.pipeline_editor.get_spec() == before


def test_code_review_binds_exact_source_and_stale_preview_cannot_enable_trust():
    runtime, panel = _code_runtime()
    request, preview = _publish(runtime, panel)
    assert _apply(runtime, request, preview).status is ActionStatus.APPLIED
    step = panel.pipeline_editor.get_spec().steps[1]
    review_request = ActionRequest(kind="cv.review_pipeline_code", input_payload={
        "step_id": step.id, "source_digest": step.params["source_digest"],
        "source_contract_digest": step.params["source_contract_digest"]})
    review = runtime.preview_action(review_request)
    assert review.preview_payload["source"] == SOURCE
    assert review.requires_confirmation is True
    new_request, new_preview = _publish(runtime, panel, source=SOURCE + "# changed\n")
    assert _apply(runtime, new_request, new_preview).status is ActionStatus.APPLIED
    result = _apply(runtime, review_request, review)
    assert result.status is ActionStatus.FAILED
    assert result.error_code == "agent.cv.code_review_stale"
    assert panel.pipeline_editor.get_spec().steps[1].params["trusted_code"] is False


def test_human_review_then_source_or_settings_change_resets_trust():
    runtime, panel = _code_runtime()
    request, preview = _publish(runtime, panel)
    assert _apply(runtime, request, preview).status is ActionStatus.APPLIED
    step = panel.pipeline_editor.get_spec().steps[1]
    review = apply_previewed_action(runtime, ActionRequest(kind="cv.review_pipeline_code", input_payload={
        "step_id": step.id, "source_digest": step.params["source_digest"],
        "source_contract_digest": step.params["source_contract_digest"]}))
    assert review.status is ActionStatus.APPLIED
    assert review.output_payload["review_receipt"]["reviewed"] is True
    assert panel.pipeline_editor.get_spec().steps[1].params["trusted_code"] is True
    request, preview = _publish(runtime, panel, contract=CONTRACT)
    assert _apply(runtime, request, preview).status is ActionStatus.APPLIED
    assert panel.pipeline_editor.get_spec().steps[1].params["trusted_code"] is False


@pytest.mark.parametrize("protected", sorted(PROTECTED_CODE_PARAMS))
def test_typed_create_and_update_do_not_inject_code_authority(protected):
    runtime, panel = _code_runtime()
    value = True if protected == "trusted_code" else "forged"
    create = runtime.preview_action(ActionRequest(kind="cv.create_pipeline_draft", input_payload={
        "steps": [{"step_type": "python_code", "params": {protected: value}}]}))
    assert create.status is ActionStatus.FAILED
    update = runtime.preview_action(ActionRequest(kind="cv.patch_pipeline_spec", input_payload={
        "operations": [{"op": "update_step", "step_id": panel.pipeline_editor.get_spec().steps[1].id,
                        "params": {protected: value}}]}))
    assert update.status is ActionStatus.FAILED


def test_pipeline_schema_admits_new_authoring_and_refuses_unbounded_source():
    schema = cv_workflow_input_schemas()["cv.patch_pipeline_spec"]
    validator = Draft202012Validator(schema)
    validator.validate({"operations": [{"op": "publish_code", "step_id": "code1", "source": SOURCE,
                                        "expected_source_revision": 0, "contract": CONTRACT}]})
    with pytest.raises(ValidationError):
        validator.validate({"operations": [{"op": "publish_code", "step_id": "code1", "source": "x" * 65537,
                                            "expected_source_revision": 0}]})


def test_explain_pipeline_exposes_step_identity_without_source():
    runtime, panel = _code_runtime()
    request, preview = _publish(runtime, panel)
    assert _apply(runtime, request, preview).status is ActionStatus.APPLIED
    result = runtime.preview_action(ActionRequest(kind="cv.explain_pipeline"))
    item = result.preview_payload["linear_step_parameters"][1]
    assert item["step_id"] == panel.pipeline_editor.get_spec().steps[1].id
    assert item["params"]["revision"] == 1
    assert "source" not in item["params"]
    assert "trusted_code" not in item["editable_patch_schema"]["properties"]


@pytest.mark.parametrize("available", [False, True])
def test_explain_pipeline_reports_selected_cv_runtime_without_disclosing_path(available):
    import sys
    from types import SimpleNamespace

    class Settings:
        def get_setting(self, key, default=None, expected_type=None):
            assert key == "runtime_dependencies.components"
            return {"cv.runtime": {"selected_source": "custom", "custom_path": sys.executable}
                    if available else {"selected_source": "skip"}}

    runtime, panel = _code_runtime()
    panel.mw = SimpleNamespace(settings_manager=Settings())
    result = runtime.preview_action(ActionRequest(kind="cv.explain_pipeline"))
    state = result.preview_payload["execution_runtime"]
    assert state["available"] is available
    assert state["runtime_id"] == "cv.runtime"
    assert "python_executable" not in state and sys.executable not in str(state)
    if available:
        assert state["issue_code"] == ""
    else:
        assert state["issue_code"] == "runtime_unavailable"


def test_single_method_and_graph_parameter_patches_cannot_bypass_review():
    from ai_agent.adapters.cv_parameter_schema import method_parameter_contract
    from ai_agent.adapters.cv import _validate_structured_graph_params
    from types import SimpleNamespace
    panel = SimpleNamespace(execution_context=SimpleNamespace(method_catalog_mode="general"))
    _mode, _params, _defaults, schema = method_parameter_contract(panel, "PythonCode")
    assert not set(schema["properties"]) & PROTECTED_CODE_PARAMS
    for protected in PROTECTED_CODE_PARAMS:
        with pytest.raises(ValueError):
            _validate_structured_graph_params("python_code", {protected: True})


def test_code_review_retains_owner_review_contract():
    from ai_agent.action_registry import build_default_action_registry
    assert build_default_action_registry().get("cv.review_pipeline_code").permission_required
