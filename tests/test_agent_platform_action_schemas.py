"""Platform schemas and real owner proposal authority, without providers."""
from dataclasses import replace
from types import SimpleNamespace

import pytest
from jsonschema import Draft202012Validator, ValidationError

from ai_agent.action_registry import build_default_action_registry
from ai_agent.action_router import AgentActionRouter
from ai_agent.adapters.platform_action_schemas import platform_action_input_schemas
from ai_agent.contracts import ActionRequest, ActionStatus, AgentContextSnapshot
from ai_agent.permissions import AgentPolicy
from tests.test_ai_agent_automation_routes import _FakeSettingsManager, _write_automation_project


def test_all_platform_schemas_are_finite_and_registered():
    schemas = platform_action_input_schemas()
    registry = build_default_action_registry()
    assert len(schemas) == 72
    for name, schema in schemas.items():
        Draft202012Validator.check_schema(schema)
        spec = registry.get(name)
        assert spec is not None, name
        assert schema["additionalProperties"] is False, name
        assert set(spec.required_input_keys) <= set(schema.get("required", ())), name
        with pytest.raises(ValidationError):
            Draft202012Validator(schema).validate({"api_key": "must not be accepted"})


def test_actual_codegen_producers_match_finite_router_schema():
    from ai_agent.intents.codegen import _build_codegen_handoff_context, _build_codegen_review_payload_from_context
    from ai_agent.adapters.codegen import CodegenAgentAdapter
    context = AgentContextSnapshot(source="", competence="codegen", project_path="project.json",
        metadata={"chat_result": {"status": "completed", "request_id": "request-1",
            "diagnostics": {"runtime_backend": "codex"},
            "usage": {"total_tokens": 27, "prompt_tokens": 20, "completion_tokens": 7,
                      "provider_extra": "unused"}},
            "context_summary": {"artifact_ref_count": 2, "other_owner_data": {"unused": True}}})
    handoff = _build_codegen_handoff_context("Explain handoff", context)
    assert handoff["surface"] == handoff["subject_id"] == ""
    Draft202012Validator(platform_action_input_schemas()["codegen.explain_handoff"]).validate({"context": handoff})
    payload = _build_codegen_review_payload_from_context(context)
    assert payload["result"]["llm_metrics"] == {"usage": {"total_tokens": 27}}
    assert payload["result"]["context_summary"] == {"artifact_ref_count": 2}
    router = AgentActionRouter(adapters={"codegen": CodegenAgentAdapter()},
        policy=AgentPolicy(codegen_review_enabled=True))
    result = router.preview(ActionRequest(kind="codegen.review_result", input_payload=payload, context=context))
    assert result.status is ActionStatus.PREVIEW, result
    assert result.preview_token
    assert result.preview_payload["execution_verified"] is False
    # The direct Code result producer follows the same finite projection.
    direct = replace(context, metadata={"codegen_result": {"status": "completed",
        "text": "supplied result", "llm_metrics": {"usage": {"total_tokens": 3, "extra": 1}},
        "context_summary": {"artifact_ref_count": 1, "extra": "unused"}, "secret_key": "unused"}})
    direct_payload = _build_codegen_review_payload_from_context(direct)
    Draft202012Validator(platform_action_input_schemas()["codegen.review_result"]).validate(direct_payload)
    assert "secret_key" not in direct_payload["result"]


@pytest.mark.parametrize(("name", "gate"), [
    ("automation.test_input_device", "automation_execution"),
    ("automation.run_replay", "automation_execution"),
    ("automation.prepare_recorded_replay", "automation_execution"),
    ("codegen.review_result", "codegen_review"),
    ("support.prepare_diagnostics_bundle", "support_prepare_diagnostics"),
])
def test_disabled_policy_blocks_before_validation_and_owner(name, gate):
    class ForbiddenOwner:
        def preview(self, *_):
            raise AssertionError("A disabled policy reached its owner")
    registry = build_default_action_registry()
    spec = registry.get(name)
    assert spec.policy_gate == gate
    defaults = AgentPolicy()
    assert defaults.is_gate_enabled(gate)
    policy = replace(defaults, **{f"{gate}_enabled": False})
    router = AgentActionRouter(registry=registry, adapters={spec.adapter_key: ForbiddenOwner()}, policy=policy)
    result = router.preview(ActionRequest(kind=name))
    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.policy_disabled"


def test_codegen_tool_proposal_is_owned_one_use_and_not_execution(monkeypatch, tmp_path, qapp):
    from ai_agent.adapters import codegen
    from ai_agent.chat.contracts import AgentChatRequest
    from ai_agent.chat.tool_session import AgentToolSession
    from ai_agent.runtime import AIAgentRuntime
    opened = []
    backend = SimpleNamespace(is_enabled=lambda: True, open=lambda path: opened.append(path) or True)
    monkeypatch.setattr(codegen, "create_codegen_backend", lambda **_: backend)
    settings = _FakeSettingsManager({"ai_agent.enabled": True})
    runtime = AIAgentRuntime(settings_manager=settings)
    context = AgentContextSnapshot(source="codegen", competence="codegen")
    request = AgentChatRequest(request_id="platform-turn", session_id="platform-session", text="Open Code")
    session = AgentToolSession(runtime, request, context)
    execution = session.invoke("codegen.open_workspace", {"workspace": str(tmp_path)})
    assert execution.payload["status"] == "preview", execution.payload
    proposal, = execution.proposed_actions
    assert opened == []
    candidate = ActionRequest(kind=proposal["kind"], confirmed=True,
        input_payload=proposal["input_payload"], preview_token=proposal["preview_token"],
        request_id=proposal["action_id"])
    approved = runtime.take_tool_preview(proposal["preview_token"], candidate,
        turn_id=request.request_id, task_id=request.request_id, context=context)
    assert approved is not None
    result = runtime.apply_action(approved)
    assert result.status is ActionStatus.APPLIED, result
    assert result.output_payload["opened"] is True
    assert len(opened) == 1
    assert runtime.apply_action(approved).status is ActionStatus.BLOCKED
    assert len(opened) == 1
    session.cancel()


def _automation(tmp_path):
    from ai_agent.adapters.automation_runtime import AutomationRuntimeAgentAdapter
    project, script = _write_automation_project(tmp_path)
    owner = AutomationRuntimeAgentAdapter(settings_manager=_FakeSettingsManager(),
        project_validator=lambda _: (True, []))
    spec = build_default_action_registry().get("automation.create_script_draft")
    request = ActionRequest(kind=spec.kind, request_id="draft-1",
        input_payload={"project_path": str(project), "script_path": str(script)})
    return owner, spec, request, project


def test_script_draft_preview_no_write_then_exclusive_apply(tmp_path):
    owner, spec, request, project = _automation(tmp_path)
    before = set(tmp_path.rglob("*"))
    preview = owner.preview(request, spec)
    assert preview.status is ActionStatus.PREVIEW, preview
    assert preview.preview_token
    assert set(tmp_path.rglob("*")) == before
    approved = replace(request, confirmed=True, preview_token=preview.preview_token)
    result = owner.apply(approved, spec)
    assert result.status is ActionStatus.APPLIED, result
    draft = project.parent / ".screph_ai_assistant" / "automation_drafts" / f"{project.stem}_agent_main.py"
    assert draft.is_file()
    content = draft.read_bytes()
    assert owner.apply(approved, spec).status is ActionStatus.BLOCKED
    assert draft.read_bytes() == content


def test_script_draft_cannot_write_source_or_change_after_preview(tmp_path):
    owner, spec, request, project = _automation(tmp_path)
    source = tmp_path / "existing.py"
    source.write_text("original", encoding="utf-8")
    outside = replace(request, input_payload={**request.input_payload, "draft_path": str(source)})
    assert owner.preview(outside, spec).status is ActionStatus.BLOCKED
    assert source.read_text(encoding="utf-8") == "original"
    preview = owner.preview(request, spec)
    project.write_text(project.read_text() + "\n", encoding="utf-8")
    result = owner.apply(replace(request, confirmed=True, preview_token=preview.preview_token), spec)
    assert result.status is ActionStatus.BLOCKED
    assert not (tmp_path / ".screph_ai_assistant").exists()


def test_script_draft_honors_trusted_output_root_and_never_overwrites(tmp_path):
    owner, spec, request, _ = _automation(tmp_path)
    output = tmp_path / "approved"
    request = replace(request, context=AgentContextSnapshot(source="agent",
        metadata={"delegated_output_root": str(output)}),
        input_payload={**request.input_payload, "draft_path": str(output / "new.py")})
    preview = owner.preview(request, spec)
    assert preview.status is ActionStatus.PREVIEW, preview
    output.mkdir()
    destination = output / "new.py"
    destination.write_text("user file", encoding="utf-8")
    result = owner.apply(replace(request, confirmed=True, preview_token=preview.preview_token), spec)
    assert result.status is ActionStatus.BLOCKED
    assert destination.read_text() == "user file"


def test_llm_assignment_stale_selection_rejects_without_network(tmp_path):
    from tests.test_ai_agent_llm_diagnostics import _adapter
    owner = _adapter(tmp_path, with_key=True)
    spec = build_default_action_registry().get("llm.assign_role_model")
    request = ActionRequest(kind=spec.kind, request_id="role-1",
        input_payload={"role": "agent", "model_id": "approved-model"})
    preview = owner.preview(request, spec)
    assert preview.status is ActionStatus.PREVIEW, preview
    owner.profile_service.set_role_selection("agent", "assistant-main", "user-model")
    result = owner.apply(replace(request, confirmed=True, preview_token=preview.preview_token), spec)
    assert result.status is ActionStatus.BLOCKED
    assert owner.profile_service.get_role_selection("agent").model_id == "user-model"


def test_owner_failure_after_effect_is_unknown_and_cannot_repeat():
    from ai_agent.adapters.platform_action_previews import PlatformActionPreviewOwner
    from ai_agent.contracts import ActionResult
    class Owner(PlatformActionPreviewOwner):
        def __init__(self):
            self._init_action_previews()
            self.effects = 0
        def _preview_scope(self, request, spec):
            return {"owner": id(self)}
        def _preview_action(self, request, spec):
            return ActionResult(status=ActionStatus.PREVIEW, kind=spec.kind, competence=spec.competence)
        def _apply_action(self, request, spec):
            self.effects += 1
            raise RuntimeError("Failure after the owner effect")
    owner = Owner()
    spec = build_default_action_registry().get("codegen.open_workspace")
    request = ActionRequest(kind=spec.kind)
    preview = owner.preview(request, spec)
    request = replace(request, preview_token=preview.preview_token, confirmed=True)
    result = owner.apply(request, spec)
    assert result.status is ActionStatus.FAILED
    assert result.error_code == "agent.platform_execution_outcome_unknown"
    assert "Prepare it again" not in result.message
    assert owner.effects == 1
    assert owner.apply(request, spec).status is ActionStatus.BLOCKED
    assert owner.effects == 1
