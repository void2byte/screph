from __future__ import annotations

import json
import pytest
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtWidgets import QWidget
from PySide6.QtWidgets import QApplication

from ai_agent import (
    AIAgentRuntime,
    AgentAttachmentContext,
    AgentChatRequest,
    AgentChatSessionRuntime,
    AgentResponse,
    AgentWorkspaceStore,
    ProposedAction,
    ActionRiskLevel,
    build_default_action_registry,
    build_workspace_chat_request,
    compact_chat_request,
    proposed_actions_from_chat_result,
)
from ai_agent.chat import codegen_bridge as codegen_bridge_module
from ai_agent.chat import llm_bridge as llm_bridge_module
from ai_agent.history import AgentHistoryStore
from ai_agent.permissions import AgentPolicy
from ai_agent.redaction import RedactionPolicy
from ai_agent.ui import cv_integration as cv_ui


_APP = QApplication.instance() or QApplication([])


from tests.settings_test_double import MutableSettingsTestDouble

class _FakeSettingsManager(MutableSettingsTestDouble):
    def __init__(self, values=None):
        self.values = {"ai_agent.enabled": True, **dict(values or {})}

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value


class _FakeWorkspaceActionRuntime:
    def __init__(self):
        self.settings = SimpleNamespace(policy=SimpleNamespace())
        self.history_store = None


class _FakeProposedActionsRuntime(_FakeWorkspaceActionRuntime):
    def __init__(self):
        super().__init__()
        self.action_router = SimpleNamespace(
            registry=build_default_action_registry(),
            policy=AgentPolicy(),
        )

    def accept_user_task(self, text, *, source, context=None):
        del text, source, context
        return AgentResponse(
            answer="Нашел два возможных действия.",
            proposed_actions=(
                ProposedAction(
                    action_id="prop_confirm",
                    kind="canvas.rename_selected_element",
                    competence="canvas",
                    human_title="Переименовать элемент",
                    human_summary="Переименовать выбранный элемент.",
                    input_payload={"new_name": "Confirmed"},
                    preview_token="preview-token-confirmed",
                    risk_level=ActionRiskLevel.LOW,
                    permission_required=True,
                ),
                ProposedAction(
                    action_id="prop_direct",
                    kind="updates.open_settings",
                    competence="updates",
                    human_title="Открыть настройки обновлений",
                    human_summary="Открыть страницу настроек обновлений.",
                    input_payload={"page": "updates"},
                    preview_payload={
                        "artifact_refs": [
                            {
                                "id": "settings_preview",
                                "kind": "ui_state",
                                "label": "Settings preview",
                                "uri": "screph://settings/updates",
                                "metadata": {
                                    "description": "Preview route for settings handoff."
                                },
                            }
                        ]
                    },
                    risk_level=ActionRiskLevel.LOW,
                    can_apply_directly=True,
                ),
                ProposedAction(
                    action_id="prop_policy_disabled",
                    kind="codegen.review_result",
                    competence="codegen",
                    human_title="Проверить результат Screph Code",
                    human_summary="Review отключен в настройках ассистента.",
                    input_payload={"result_id": "demo"},
                    risk_level=ActionRiskLevel.LOW,
                    can_apply_directly=True,
                ),
            ),
        )


class _FakeCodegenBackend:
    backend_name = "openhands"

    def __init__(self, captured):
        self._captured = captured

    def execute_chat(self, *, request, on_progress=None, should_stop=None):
        del should_stop
        self._captured["request"] = request
        if on_progress is not None:
            on_progress("Builder: terminal")
        return {
            "success": True,
            "text": "ready from Screph Code",
            "timeline": [
                {
                    "kind": "task_update",
                    "tool_name": "task_tracker",
                    "tasks": [{"title": "Inspect", "status": "done", "notes": ""}],
                }
            ],
            "context_mode": "normal",
            "context_chips": ["current_file=main.py"],
            "prompt_chips": ["history=1"],
            "runtime_backend": "openhands",
            "llm_metrics": {
                "profile_id": "openai_direct",
                "profile_label": "OpenAI",
                "provider": "OpenAI",
                "model": "gpt-test",
                "model_canonical_name": "openai/gpt-test",
                "usage": {
                    "prompt_tokens": 12,
                    "completion_tokens": 5,
                    "total_tokens": 17,
                },
                "cost": {"usd": 0.031},
            },
        }


class _FakeAgentLLMProfileService:
    def __init__(self, settings_manager=None, **_kwargs):
        self.settings_manager = settings_manager

    def get_role_selection(self, role):
        return SimpleNamespace(
            role=role,
            profile_id=str(
                self.settings_manager.get_setting(f"llm.roles.{role}.profile_id", "")
                or ""
            ),
            model_id=str(
                self.settings_manager.get_setting(f"llm.roles.{role}.model_id", "")
                or ""
            ),
        )


class _FakeAgentLLMConnectionService:
    def __init__(self, profile_service=None, **_kwargs):
        self.profile_service = profile_service

    def ensure_role_profile(self, role):
        return self.profile_service.get_role_selection(role)


class _FakeAgentLLMLiteRuntime:
    captured_request = None

    def __init__(self, profile_service=None):
        self.profile_service = profile_service

    def invoke(self, request):
        from llm.core.contracts import LLMInvokeResponse, LLMUsage

        type(self).captured_request = request
        assert request.response_format["json_schema"]["name"] == "agent_tool_step"
        answer = {"type": "answer", "tool": "", "arguments": "{}", "answer": "LLM ответ готов."}
        if callable(request.on_stream_delta):
            request.on_stream_delta('{"type":"answer","tool":"","arguments":"{}","answer":"LLM ')
            request.on_stream_delta('ответ готов."}')
        return LLMInvokeResponse(
            text=json.dumps(answer, ensure_ascii=False),
            profile_id="assistant-main", model="openai/gpt-5-mini",
            usage=LLMUsage(prompt_tokens=101, completion_tokens=22, total_tokens=123),
            cost_usd=0.12, latency_ms=456, request_id="llm-req-1",
        )


class _FakeAgentLLMError(RuntimeError):
    def __init__(self, message="fake llm error", code="provider_error"):
        super().__init__(message)
        self.code = code


class _ComboBoxSpy:
    def __init__(self, data="", text=""):
        self._data = data
        self._text = text

    def currentData(self):
        return self._data

    def currentText(self):
        return self._text


class _MethodParamsEditorSpy:
    def __init__(self, mode="canny"):
        self._mode = mode

    def get_mode(self):
        return self._mode

    def export_values(self):
        return {"threshold1": 100, "threshold2": 200}


def _make_cv_panel_widget_snapshot_source():
    panel = QWidget()
    panel.mode_box = _ComboBoxSpy("single_method", "Single method")
    panel.single_method_box = _ComboBoxSpy("canny", "Canny")
    panel.method_params_editor = _MethodParamsEditorSpy("canny")
    panel._runtime_algo_mode_override = ""
    panel.current_project_path = "C:/project/demo.screph"
    panel.mw = SimpleNamespace(settings_manager=_FakeSettingsManager())
    return panel


def test_chat_session_runtime_routes_request_through_agent_runtime(tmp_path, monkeypatch):
    from runtime.agent_hosts.codex.account_profile import AccountProfile
    from runtime.agent_skills import SkillLibrary

    monkeypatch.setattr(SkillLibrary, "_profile", lambda self: AccountProfile(tmp_path / "account"))
    monkeypatch.setattr(SkillLibrary, "_catalog", lambda *_a, **_k: ([], [], [], "fixture"))
    runtime = AIAgentRuntime(
        settings_manager=_FakeSettingsManager(),
        history_store=AgentHistoryStore(
            history_path=tmp_path / "history.jsonl",
            mirror_project_history=False,
        ),
    )
    cv_panel = _make_cv_panel_widget_snapshot_source()
    project = tmp_path / "project.screph"
    project.write_text("{}", encoding="utf-8")
    cv_panel.current_project_path = str(project)
    runtime.attach("cv", cv_panel)
    import ai_agent.runtime as runtime_module
    from ai_agent.chat.contracts import AgentChatResult

    def bridge(request, **kwargs):
        return AgentChatResult(request.request_id, request.session_id, status="completed",
                                   answer="Frozen CV context", diagnostics={"code": "test.frozen_llm_bridge"})
    import ai_agent.chat.llm_bridge as llm_bridge
    monkeypatch.setattr(llm_bridge, "run_agent_llm_chat_request", bridge)
    monkeypatch.setattr(runtime_module, "route_user_task", lambda *a, **kw: pytest.fail("Live UI parser ran on chat path"))
    context = cv_ui.build_cv_agent_context(cv_panel)
    store = AgentWorkspaceStore(
        sessions_root=tmp_path / "sessions",
        session_id="chat_session_runtime",
    )
    snapshot = store.append_context_snapshot(
        {
            "source": context.source,
            "competence": context.competence,
            "subject_type": context.subject_type,
            "subject_id": context.subject_id,
            "project_path": context.project_path,
            "session_id": store.session_id,
            "metadata": dict(context.metadata or {}),
        }
    )
    request = build_workspace_chat_request(
        store,
        text="объясни текущее состояние CV",
        invocation_context={"surface": "cv", "competence": "cv"},
        context_snapshot=snapshot,
        settings=runtime.settings,
    )
    request_payload = request.as_dict()
    compact_request = compact_chat_request(request)

    result = AgentChatSessionRuntime(runtime).run(
        request,
        context_override=context,
    )

    assert request_payload["metadata"]["agent_role"]["key"] == "cv"
    assert request_payload["metadata"]["session_summary"]["session_id"] == (
        "chat_session_runtime"
    )
    assert compact_request["agent_role"]["key"] == "cv"
    assert compact_request["session_summary"]["session_id"] == "chat_session_runtime"
    assert result.status == "completed", result
    assert result.request_id == request.request_id
    assert result.diagnostics["code"] == "test.frozen_llm_bridge"
    assert result.answer == "Frozen CV context"


def test_chat_session_runtime_rehydrates_proposed_actions(tmp_path):
    runtime = _FakeProposedActionsRuntime()
    store = AgentWorkspaceStore(
        sessions_root=tmp_path / "sessions",
        session_id="chat_session_proposals",
    )
    snapshot = store.append_context_snapshot(
        {"source": "selector", "competence": "canvas"}
    )
    request = build_workspace_chat_request(
        store,
        text="предложи действия",
        invocation_context={"surface": "selector", "competence": "canvas"},
        context_snapshot=snapshot,
        settings=runtime.settings,
    )

    result = AgentChatSessionRuntime(runtime).run(request)
    actions = proposed_actions_from_chat_result(result)

    assert result.status == "completed"
    assert len(result.proposed_actions) == 3
    assert [action.kind for action in actions] == [
        "canvas.rename_selected_element",
        "updates.open_settings",
        "codegen.review_result",
    ]
    assert actions[0].permission_required is True
    assert actions[0].preview_token == "preview-token-confirmed"
    assert actions[1].can_apply_directly is True


def test_chat_session_runtime_routes_codegen_request_through_bridge(
    monkeypatch,
    tmp_path,
):
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    store = AgentWorkspaceStore(
        sessions_root=tmp_path / "sessions",
        session_id="chat_session_codegen",
    )
    project_dir = tmp_path / "codegen_project"
    project_dir.mkdir()
    project_json = project_dir / "demo_project.json"
    snapshot = store.append_context_snapshot(
        {
            "source": "screph_code",
            "competence": "codegen",
            "project_path": str(project_json),
            "metadata": {
                "current_file": {
                    "file_path": str(project_dir / "main.py"),
                    "language": "python",
                    "exists_on_disk": False,
                },
                "selection": {
                    "start": 4,
                    "end": 18,
                    "selected_text": "print('demo')",
                },
                "unsaved_buffer": {
                    "file_path": str(project_dir / "main.py"),
                    "dirty": True,
                    "current_text": "print('demo')\n",
                    "saved_text": "",
                },
                "attachment_contexts": [
                    {
                        "path": str(project_dir / "notes.md"),
                        "name": "notes.md",
                        "relative_path": "notes.md",
                        "is_text": True,
                        "preview_text": "# Notes",
                    }
                ],
            },
        },
        redaction_policy=RedactionPolicy(
            allowed_absolute_path_prefixes=(str(project_json), str(project_dir))
        ),
    )
    request = build_workspace_chat_request(
        store,
        text="исправь код и объясни, что меняешь",
        invocation_context={"surface": "screph_code", "competence": "codegen"},
        context_snapshot=snapshot,
        settings=runtime.settings,
    )
    progress = []
    captured = {}
    primitives = codegen_bridge_module._load_codegen_primitives()

    monkeypatch.setattr(
        codegen_bridge_module,
        "_load_codegen_primitives",
        lambda: (
            primitives[0],
            primitives[1],
            primitives[2],
            primitives[3],
            primitives[4],
            primitives[5],
            primitives[6],
            primitives[7],
            lambda: "SYSTEM",
            lambda **kwargs: _FakeCodegenBackend(captured),
            lambda **kwargs: SimpleNamespace(
                selected_backend="openhands",
                requested_backend="openhands",
                reasons=("openhands_ready",),
                missing_modules=(),
                import_error="",
            ),
            lambda payload: dict(payload),
        ),
    )

    result = AgentChatSessionRuntime(runtime).run(
        request,
        progress_callback=progress.append,
    )

    codegen_request = captured["request"]
    assert result.status == "completed"
    assert result.answer == "ready from Screph Code"
    assert result.diagnostics["code"] == "agent.codegen_chat_completed"
    assert result.metadata["context_mode"] == "normal"
    assert result.metadata["context_chips"] == ["current_file=main.py"]
    assert result.usage["total_tokens"] == 17
    assert codegen_request.system_prompt == "SYSTEM"
    assert codegen_request.project_json == project_json
    assert codegen_request.workspace_root == project_dir
    assert codegen_request.current_file.file_path == str(project_dir / "main.py")
    assert codegen_request.selection.selected_text == "print('demo')"
    assert codegen_request.unsaved_buffer.dirty is True
    assert codegen_request.current_code == "print('demo')\n"
    assert codegen_request.attachment_contexts[0].relative_path == "notes.md"
    assert "Screph Code готовит chat request." in progress
    assert "Builder: terminal" in progress


def test_chat_session_runtime_routes_generic_request_through_llm_bridge(
    monkeypatch,
    tmp_path,
):
    runtime = AIAgentRuntime(
        settings_manager=_FakeSettingsManager(
            {
                "llm.roles.agent.profile_id": "assistant-main",
                "llm.roles.agent.model_id": "openai/gpt-5-mini",
            }
        )
    )
    store = AgentWorkspaceStore(
        sessions_root=tmp_path / "sessions",
        session_id="chat_session_llm_bridge",
    )
    snapshot = store.append_context_snapshot(
        {
            "source": "selector",
            "competence": "canvas",
            "subject_id": "node_1",
            "metadata": {"note": "rename current element"},
        }
    )
    request = build_workspace_chat_request(
        store,
        text="предложи имя для текущего элемента",
        invocation_context={"surface": "selector", "competence": "canvas"},
        context_snapshot=snapshot,
        settings=runtime.settings,
    )
    progress = []
    monkeypatch.setattr(
        llm_bridge_module,
        "_load_llm_primitives",
        lambda: (
            _FakeAgentLLMConnectionService,
            _FakeAgentLLMError,
            __import__("llm.core.contracts", fromlist=["LLMInvokeRequest"]).LLMInvokeRequest,
            _FakeAgentLLMProfileService,
            _FakeAgentLLMLiteRuntime,
        ),
    )

    result = AgentChatSessionRuntime(runtime).run(
        request,
        progress_callback=progress.append,
    )

    invoke_request = _FakeAgentLLMLiteRuntime.captured_request
    assert result.status == "completed", result.as_dict()
    assert result.answer == "LLM ответ готов."
    assert result.diagnostics["code"] == "agent.tool_agent_completed"
    assert result.diagnostics["profile_id"] == "assistant-main"
    assert result.usage["total_tokens"] == 123
    assert result.proposed_actions == ()
    assert result.metadata["runtime"] == "AgentToolAgent"
    assert result.metadata["bridge"] == "LLMRuntimeRouter"
    assert invoke_request.response_format["json_schema"]["name"] == "agent_tool_step"
    assert "screph_skills" in invoke_request.response_format["json_schema"]["schema"]["properties"]["tool"]["enum"]
    assert "Skills are reusable task instructions" in invoke_request.system_prompt
    from ai_agent.chat.application_guidance import CV_AUTHORING_GUIDANCE
    assert CV_AUTHORING_GUIDANCE in invoke_request.system_prompt
    task_context = json.loads(invoke_request.user_prompt)["task_context"]
    assert task_context["task"] == request.text
    assert task_context["context_snapshot"] == snapshot
    assert "selected_skill_instructions" in task_context
    assert invoke_request.feature == "agent"
    assert invoke_request.stream is True
    assert invoke_request.response_format["type"] == "json_schema"
    assert "Агент выбирает следующий шаг (1)." in progress
    assert not any(item.startswith("LLM: ") for item in progress)


def test_agent_llm_response_format_uses_strict_json_string_payloads():
    response_format = llm_bridge_module._agent_response_format()
    schema = response_format["json_schema"]["schema"]
    action_schema = schema["properties"]["proposed_actions"]["items"]
    semantic_schema = schema["properties"]["semantic_intent"]["anyOf"][1]

    assert schema["additionalProperties"] is False
    assert action_schema["additionalProperties"] is False
    assert (
        action_schema["properties"]["input_payload"]["type"]
        == "string"
    )
    assert semantic_schema["additionalProperties"] is False
    assert (
        semantic_schema["properties"]["extracted_slots"]["type"]
        == "string"
    )


def test_chat_session_runtime_reports_missing_agent_llm_role(
    monkeypatch,
    tmp_path,
):
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    store = AgentWorkspaceStore(
        sessions_root=tmp_path / "sessions",
        session_id="chat_session_llm_missing_role",
    )
    snapshot = store.append_context_snapshot(
        {"source": "selector", "competence": "canvas"}
    )
    request = build_workspace_chat_request(
        store,
        text="помоги с текущим элементом",
        invocation_context={"surface": "selector", "competence": "canvas"},
        context_snapshot=snapshot,
        settings=runtime.settings,
    )
    monkeypatch.setattr(
        llm_bridge_module,
        "_load_llm_primitives",
        lambda: (
            _FakeAgentLLMConnectionService,
            _FakeAgentLLMError,
            __import__("llm.core.contracts", fromlist=["LLMInvokeRequest"]).LLMInvokeRequest,
            _FakeAgentLLMProfileService,
            _FakeAgentLLMLiteRuntime,
        ),
    )

    result = AgentChatSessionRuntime(runtime).run(request)

    assert result.status == "blocked"
    assert result.diagnostics["code"] == "agent.llm_role_not_configured"
    assert "LLM role 'agent' не настроена" in result.answer


def test_chat_session_runtime_enforces_llm_handoff_redaction(
    monkeypatch,
    tmp_path,
):
    runtime = AIAgentRuntime(
        settings_manager=_FakeSettingsManager(
            {
                "llm.roles.agent.profile_id": "assistant-main",
                "llm.roles.agent.model_id": "openai/gpt-5-mini",
            }
        )
    )
    project_path = tmp_path / "project.json"
    project_path.write_text("{}", encoding="utf-8")
    request = AgentChatRequest(
        request_id="chatreq_redaction_enforced",
        session_id="chat_session_llm_redaction",
        text="помоги с текущим элементом",
        invocation_context={"surface": "selector", "competence": "canvas"},
        context_snapshot={
            "id": "ctx_redaction",
            "payload": {
                "source": "selector",
                "competence": "canvas",
                "project_path": str(project_path),
                "metadata": {
                    "note": "token=super-secret-token-value",
                    "external_path": r"C:\outside\secret.txt",
                },
            },
        },
        attachment_context=AgentAttachmentContext(
            mode="text_only",
            artifact_refs=(
                {
                    "id": "artifact_1",
                    "label": "Secret artifact",
                    "path": r"C:\outside\artifact.png",
                },
            ),
            image_refs=(
                {
                    "id": "image_1",
                    "label": "Secret image",
                    "path": r"C:\outside\image.png",
                    "thumbnail_path": r"C:\outside\thumb.png",
                },
            ),
            allow_images=False,
            allow_artifacts=False,
            require_artifact_consent=True,
            artifact_consent_granted=False,
        ),
        recent_messages=(
            {
                "role": "user",
                "content": "api_key=sk-123456789012345678901234567890",
            },
        ),
        metadata={
            "agent_role": {"key": "agent", "title": "Agent"},
            "payload_mode": "text_only",
            "session_summary": {},
        },
    )
    monkeypatch.setattr(
        llm_bridge_module,
        "_load_llm_primitives",
        lambda: (
            _FakeAgentLLMConnectionService,
            _FakeAgentLLMError,
            __import__("llm.core.contracts", fromlist=["LLMInvokeRequest"]).LLMInvokeRequest,
            _FakeAgentLLMProfileService,
            _FakeAgentLLMLiteRuntime,
        ),
    )
    progress = []

    result = AgentChatSessionRuntime(runtime).run(
        request,
        progress_callback=progress.append,
    )

    invoke_request = _FakeAgentLLMLiteRuntime.captured_request
    user_prompt = str(invoke_request.user_prompt or "")
    prompt_json = json.loads(user_prompt)["task_context"]
    assert result.status == "completed", result.as_dict()
    assert result.diagnostics["code"] == "agent.tool_agent_completed"
    assert result.diagnostics["llm_handoff_redaction"]["has_redactions"] is True
    assert (
        result.diagnostics["llm_handoff_redaction"]["by_reason"][
            "artifact_requires_consent"
        ]
        >= 1
    )
    assert "super-secret-token-value" not in user_prompt
    assert r"C:\outside\secret.txt" not in user_prompt
    assert "sk-123456789012345678901234567890" not in user_prompt
    for private_path in (r"C:\outside\secret.txt", r"C:\outside\artifact.png",
                         r"C:\outside\image.png", r"C:\outside\thumb.png"):
        assert json.dumps(private_path)[1:-1] not in user_prompt
    assert prompt_json["context_snapshot"]["payload"]["metadata"]["external_path"] == (
        "[REDACTED_ABSOLUTE_PATH:secret.txt]"
    )
    assert prompt_json["task"] == request.text
    assert prompt_json["attachment_context"]["artifact_refs"]["redacted"] is True
    assert prompt_json["attachment_context"]["image_refs"]["redacted"] is True
    assert prompt_json["privacy_constraints"]["redaction_applied"] is True
    assert "Агент скрывает чувствительные поля перед отправкой модели." in progress


def test_chat_session_runtime_reports_codegen_runtime_unavailable(
    monkeypatch,
    tmp_path,
):
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    store = AgentWorkspaceStore(
        sessions_root=tmp_path / "sessions",
        session_id="chat_session_codegen_unavailable",
    )
    snapshot = store.append_context_snapshot(
        {
            "source": "screph_code",
            "competence": "codegen",
            "project_path": str(tmp_path / "missing_project.json"),
        }
    )
    request = build_workspace_chat_request(
        store,
        text="попробуй открыть Screph Code",
        invocation_context={"surface": "screph_code", "competence": "codegen"},
        context_snapshot=snapshot,
        settings=runtime.settings,
    )
    primitives = codegen_bridge_module._load_codegen_primitives()

    monkeypatch.setattr(
        codegen_bridge_module,
        "_load_codegen_primitives",
        lambda: (
            primitives[0],
            primitives[1],
            primitives[2],
            primitives[3],
            primitives[4],
            primitives[5],
            primitives[6],
            primitives[7],
            lambda: "SYSTEM",
            lambda **kwargs: None,
            lambda **kwargs: SimpleNamespace(
                selected_backend="unavailable",
                requested_backend="openhands",
                reasons=("missing_dependencies",),
                missing_modules=("openhands_sdk",),
                import_error="No module named 'openhands_sdk'",
            ),
            lambda payload: dict(payload),
        ),
    )

    result = AgentChatSessionRuntime(runtime).run(request)

    assert result.status == "blocked"
    assert result.diagnostics["code"] == "agent.codegen_runtime_unavailable"
    assert "Missing modules: openhands_sdk" in result.answer
    assert result.diagnostics["selected_backend"] == "unavailable"
    assert result.diagnostics["reasons"] == ["missing_dependencies"]
