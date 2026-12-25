from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from ai_agent import (
    AIAgentRuntime,
    ActionRequest,
    AgentChatRequest,
    AgentChatResult,
    AgentWorkspaceStore,
    RedactionPolicy,
    build_default_action_registry,
    compact_session_summary,
    redact_context_payload,
    resolve_agent_role,
    write_workspace_session_summary,
)
from ai_agent.action_registry import AgentActionRegistry
from ai_agent.action_router import AgentActionRouter
from ai_agent.contracts import ActionResult, ActionSpec, ActionStatus
from ai_agent.permissions import AgentPolicy


from tests.settings_test_double import MutableSettingsTestDouble

class _FakeSettingsManager(MutableSettingsTestDouble):
    def __init__(self, values=None):
        self.values = dict(values or {})

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value


def test_action_router_reports_unknown_action():
    router = AgentActionRouter(settings_manager=_FakeSettingsManager())

    result = router.preview(ActionRequest(kind="missing.action"))

    assert result.status is ActionStatus.FAILED
    assert result.error_code == "agent.action_unknown"


def test_redaction_removes_secret_artifact_and_path_context():
    result = redact_context_payload(
        {
            "source": "selector",
            "project_path": r"C:\project\demo.screph",
            "metadata": {
                "api_key": "sk-123456789012345678901234",
                "note": "Authorization: Bearer abcdefghijklmnop",
                "artifact_refs": [
                    {"label": "raw frame", "path": r"C:\tmp\frame.png"}
                ],
                "debug_path": r"C:\Users\demo\secret.txt",
            },
        },
        policy=RedactionPolicy(
            allow_artifacts=False,
            allowed_absolute_path_prefixes=(r"C:\project",),
        ),
    )

    payload = result.payload
    report = result.report
    assert payload["metadata"]["api_key"] == "[REDACTED_SECRET]"
    assert "Bearer [REDACTED_TOKEN]" in payload["metadata"]["note"]
    assert payload["metadata"]["artifact_refs"]["redacted"] is True
    assert payload["metadata"]["debug_path"] == "[REDACTED_ABSOLUTE_PATH:secret.txt]"
    assert report["has_redactions"] is True
    reasons = report["summary"]["by_reason"]
    assert reasons["secret_key"] == 1
    assert reasons["secret_like_text"] == 1
    assert reasons["artifact_requires_consent"] == 1
    assert reasons["absolute_path_outside_allowed_roots"] == 1


def test_generic_chat_request_and_result_contracts_are_codegen_independent():
    request = AgentChatRequest(
        request_id="chatreq_demo",
        session_id="session_demo",
        user_message_id="msg_user",
        context_snapshot_id="ctx_demo",
        text="объясни состояние",
        invocation_context={"surface": "cv_panel", "competence": "cv"},
        context_snapshot={"id": "ctx_demo", "payload": {"source": "cv"}},
        recent_messages=({"role": "user", "content": "hi"},),
    )
    result = AgentChatResult(
        request_id=request.request_id,
        session_id=request.session_id,
        status="completed",
        answer="Готово.",
        proposed_actions=({"kind": "cv.explain_current_state"},),
    )

    request_payload = request.as_dict()
    result_payload = result.as_dict()
    assert request_payload["request_id"] == "chatreq_demo"
    assert request_payload["attachment_context"]["mode"] == "text_only"
    assert request_payload["invocation_context"]["competence"] == "cv"
    assert "preferred_backend" not in request_payload
    assert "current_code" not in request_payload
    assert result_payload["status"] == "completed"
    assert result_payload["proposed_actions"][0]["kind"] == "cv.explain_current_state"


def test_agent_role_resolver_maps_competence_and_overrides():
    from ai_agent.chat.roles import llm_feature_for_role
    from ai_agent.settings_access import AIAgentSettingsAccess
    role = resolve_agent_role(
        {
            "surface": "cv_panel",
            "competence": "cv",
            "role_hint": "cv",
            "project_bound": True,
        }
    )

    assert role.key == "cv"
    assert role.competence == "cv"
    assert role.surface == "cv_panel"
    assert role.can_prepare_actions is True
    assert role.can_execute_actions is False

    override = resolve_agent_role(
        {"surface": "cv_panel", "competence": "cv"},
        settings=AIAgentSettingsAccess(_FakeSettingsManager({"ai_agent.llm.competence_roles.cv": "agent"})).load(),
    )

    assert override.key == "agent"
    assert override.metadata["override_used"] is True
    assert llm_feature_for_role(override.key, override.competence) == "agent"


def test_workspace_session_summary_builds_and_writes_files(tmp_path):
    project_path = tmp_path / "project" / "demo.screph"
    project_path.parent.mkdir()
    store = AgentWorkspaceStore(
        sessions_root=tmp_path / "sessions",
        session_id="summary_session",
    )
    store.ensure_session(
        {"surface": "selector", "competence": "canvas", "project_path": str(project_path)}
    )
    message = store.append_message(
        role="user",
        content="раздели область на четыре части",
        metadata={
            "project_path": str(project_path),
            "agent_role": {"key": "canvas"},
        },
    )
    store.append_timeline_event(
        kind="user_message",
        surface="selector",
        competence="canvas",
        role_used="canvas",
        message_id=message["id"],
        metadata={"project_path": str(project_path)},
    )
    store.append_message(
        role="assistant",
        content="Подготовил действие разделения.",
        metadata={
            "project_path": str(project_path),
            "agent_role": {"key": "canvas"},
        },
    )
    store.append_action_record(
        {
            "action_kind": "canvas.split_element_grid",
            "status": "preview",
            "surface": "selector",
            "competence": "canvas",
            "summary": "Preview: 4 cells",
            "message_id": message["id"],
            "metadata": {"project_path": str(project_path)},
        }
    )

    summary = write_workspace_session_summary(store)
    compact = compact_session_summary(summary)
    rows = store.list_sessions(limit=10)

    assert store.paths.session_summary_json.exists()
    assert store.paths.session_summary_md.exists()
    assert summary.dominant_role == "canvas"
    assert summary.project_path == str(project_path)
    assert summary.turn_count == 1
    assert summary.action_count == 1
    assert "раздели область" in summary.title
    assert compact["dominant_role"] == "canvas"
    assert rows[0]["session_summary"]["dominant_role"] == "canvas"
    assert store.search_sessions("Preview 4 cells", limit=10)[0]["session_id"] == "summary_session"


def test_action_router_requires_payload_before_adapter_dispatch():
    router = AgentActionRouter(settings_manager=_FakeSettingsManager())

    result = router.preview(ActionRequest(kind="canvas.split_element_grid"))

    assert result.status is ActionStatus.FAILED
    assert result.error_code == "agent.invalid_tool_arguments"


def test_action_router_registers_canvas_rename_and_selection_area_actions():
    registry = build_default_action_registry()

    rename_spec = registry.get("canvas.rename_elements")
    mark_spec = registry.get("canvas.create_selection_area")
    codegen_explain_spec = registry.get("codegen.explain_handoff")
    codegen_prepare_spec = registry.get("codegen.prepare_context")
    result = AgentActionRouter(
        settings_manager=_FakeSettingsManager()
    ).preview(
        ActionRequest(kind="canvas.rename_elements")
    )

    assert rename_spec is not None
    assert rename_spec.input_schema["required"] == ["query_ref", "mode", "text"]
    assert mark_spec is not None
    assert mark_spec.permission_required is True
    assert codegen_explain_spec is not None
    assert codegen_explain_spec.required_input_keys == ("context",)
    assert codegen_prepare_spec is not None
    assert codegen_prepare_spec.required_input_keys == ("context",)
    assert result.status is ActionStatus.FAILED
    assert result.error_code == "agent.invalid_tool_arguments"


def test_action_router_reports_missing_host_attachment_for_cv():
    router = AgentActionRouter(settings_manager=_FakeSettingsManager())

    result = router.preview(ActionRequest(kind="cv.explain_current_state"))

    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.host_attachment_missing"
    assert result.output_payload["required_attachment"] == "cv"


def test_action_router_reports_missing_host_attachment_for_capture():
    router = AgentActionRouter(settings_manager=_FakeSettingsManager())

    result = router.preview(ActionRequest(kind="capture.explain_state"))

    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.host_attachment_missing"
    assert result.output_payload["required_attachment"] == "capture"


def test_action_router_blocks_policy_disabled_actions():
    router = AgentActionRouter(
        settings_manager=_FakeSettingsManager(),
        policy=AgentPolicy(automation_execution_enabled=False)
    )

    result = router.preview(
        ActionRequest(
            kind="automation.run_replay",
            input_payload={"project_path": "demo.screph"},
        )
    )

    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.policy_disabled"


def test_action_router_requires_confirmation_before_apply():
    router = AgentActionRouter(
        settings_manager=_FakeSettingsManager(),
        policy=AgentPolicy(automation_execution_enabled=True)
    )

    result = router.apply(
        ActionRequest(
            kind="automation.run_replay",
            input_payload={"project_path": "demo.screph"},
            confirmed=False,
        )
    )

    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.confirmation_required"
    assert result.requires_confirmation is True


def test_action_router_returns_explicit_owner_error_for_an_unusable_target():
    router = AgentActionRouter(
        settings_manager=_FakeSettingsManager(),
        policy=AgentPolicy(automation_execution_enabled=True)
    )

    request = ActionRequest(
        kind="automation.run_replay",
        input_payload={"project_path": "demo.screph"},
        confirmed=True,
    )
    result = router.preview(request)
    unprepared = router.apply(request)

    assert result.status is ActionStatus.FAILED
    assert result.error_code == "agent.automation.replay_prepare_failed"
    assert "demo.screph" in result.message
    assert unprepared.status is ActionStatus.BLOCKED
    assert unprepared.error_code == "agent.platform_preview_missing_or_changed"


def test_runtime_requires_injected_settings_manager_and_routes_actions():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager({"ai_agent.enabled": True}))

    result = runtime.preview_action(
        ActionRequest(
            kind="canvas.split_element_grid",
            input_payload={"query_ref": "a" * 32, "rows": 2, "columns": 2},
        )
    )

    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.host_attachment_missing"
    assert result.output_payload["required_attachment"] == "selector_canvas"
    assert build_default_action_registry().get("tree_module.send_to_screph_code")


def test_action_router_reports_failed_status_for_missing_adapter_slot():
    registry = AgentActionRegistry()
    registry.register(
        ActionSpec(
            kind="demo.missing_adapter",
            competence="demo",
            adapter_key="missing_adapter",
            title="Missing adapter demo",
        )
    )
    router = AgentActionRouter(registry=registry, adapters={})

    result = router.preview(ActionRequest(kind="demo.missing_adapter"))

    assert result.status is ActionStatus.FAILED
    assert result.error_code == "agent.adapter_not_implemented"
    assert result.output_payload["adapter_key"] == "missing_adapter"
    assert result.output_payload["failure_reason"] == "adapter_not_implemented"


def test_action_result_unsupported_action_is_failed_contract_error():
    result = ActionResult.unsupported_action(
        kind="demo.unsupported",
        competence="demo",
        adapter_key="demo",
    )

    assert result.status is ActionStatus.FAILED
    assert result.error_code == "agent.unsupported_action"
    assert result.output_payload["adapter_key"] == "demo"
    assert result.output_payload["failure_reason"] == "unsupported_action"


def test_runtime_revert_reports_failed_status_for_non_revertable_adapter():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.action_router.adapters["demo"] = SimpleNamespace(
        key="demo",
        competence="demo",
        revert=None,
    )

    result = runtime.revert_action(
        {
            "kind": "demo.change",
            "adapter_key": "demo",
            "competence": "demo",
        }
    )

    assert result.status is ActionStatus.FAILED
    assert result.error_code == "agent.revert_not_implemented"
    assert result.output_payload["adapter_key"] == "demo"
    assert result.output_payload["failure_reason"] == "revert_not_implemented"
