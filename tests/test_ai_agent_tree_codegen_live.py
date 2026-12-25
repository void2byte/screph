from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from ai_agent import AIAgentRuntime, ActionRequest, AgentContextSnapshot, codegen_requests
from ai_agent.adapters import codegen as codegen_adapter_module
from ai_agent.adapters import tree_modules as tree_modules_adapter_module
from ai_agent.contracts import ActionStatus
from ai_agent.event_normalizer import normalize_event


from tests.platform_action_helpers import apply_previewed
from tests.settings_test_double import MutableSettingsTestDouble

class _FakeSettingsManager(MutableSettingsTestDouble):
    def __init__(self, values=None):
        self.values = {
            "ai_agent.enabled": True,
            "ai_agent.workspace.enabled": True,
            "agent_handoff.ask_project_file_policy": False,
            **dict(values or {}),
        }

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value


class _FakeCodegenHandoffBackend:
    mode = "codegen"
    display_name = "Screph Code"

    def __init__(self, *, enabled=True, open_result=True, request_path=None):
        self.enabled = enabled
        self.open_result = open_result
        self.request_path = request_path
        self.open_calls = []
        self.send_calls = []

    def is_enabled(self):
        return self.enabled

    def open(self, workspace=None):
        self.open_calls.append(workspace)
        return self.open_result

    def send_context(self, workspace, project_json_path, guide_path, *, project_file_policy=None):
        assert project_file_policy == {"copy_categories": []}
        self.send_calls.append((workspace, project_json_path, guide_path))
        return self.request_path


class _FakeTreeModuleCodegenBackend:
    mode = "codegen"
    display_name = "Screph Code"

    def __init__(self):
        self.open_calls = []
        self.send_calls = []

    def is_enabled(self):
        return True

    def open(self, workspace):
        self.open_calls.append(workspace)
        return True

    def send_context(self, workspace, project_json_path, guide_path, *, project_file_policy=None):
        assert project_file_policy == {"copy_categories": []}
        self.send_calls.append((workspace, project_json_path, guide_path))
        return Path(workspace) / ".screph_codegen" / "request.json"


def _make_tree_module_canvas(tmp_path):
    root = SimpleNamespace(id="root_login")
    project_dir = tmp_path / "tree_module_project"
    project_dir.mkdir(parents=True, exist_ok=True)
    project_json = project_dir / "tree_module_project.json"
    project_json.write_text('{"json_role":"canonical_project"}', encoding="utf-8")
    module_dir = project_dir / "artifacts" / "modules" / "login_form"
    module_dir.mkdir(parents=True, exist_ok=True)
    module_json = module_dir / "module.json"
    module_json.write_text('{"json_role":"tree_module"}', encoding="utf-8")
    class_file = module_dir / "LoginForm.py"
    class_file.write_text("class LoginForm:\n    pass\n", encoding="utf-8")
    canvas = SimpleNamespace(
        current_project_file_path=str(project_json),
        data_manager=object(),
        main_window=object(),
        tree_modules_registry=[
            {
                "module_id": "module_login_form",
                "root_element_id": root.id,
                "module_slug": "login_form",
                "name": "Login Form",
                "class_name": "LoginForm",
                "freshness": "stale",
                "asset_mode": "refs_only",
                "module_json_ref": "artifacts/modules/login_form/module.json",
                "class_file_ref": "artifacts/modules/login_form/LoginForm.py",
                "module_dir": "artifacts/modules/login_form",
            }
        ],
    )
    return canvas, root, project_json, module_json, class_file


def test_runtime_attaches_tree_module_adapter_and_previews_screph_code_handoff(
    monkeypatch,
    tmp_path,
):
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    canvas, root, project_json, module_json, class_file = _make_tree_module_canvas(tmp_path)

    class _FakeTreeModuleService:
        def __init__(self, *, main_window, canvas_controller, data_manager):
            self.canvas_controller = canvas_controller

        def agent_context_prompt(self, entry):
            return f"module_id={entry['module_id']}\nmodule_json={module_json}"

    backend = _FakeTreeModuleCodegenBackend()
    monkeypatch.setattr(
        tree_modules_adapter_module,
        "create_codegen_backend",
        lambda settings_manager=None: backend,
    )
    monkeypatch.setattr(
        "screen_selector.selector.application.tree_module_service.TreeModuleService",
        _FakeTreeModuleService,
    )
    runtime.attach("canvas", canvas)

    result = runtime.preview_action(
        ActionRequest(
            kind="tree_module.send_to_screph_code",
            input_payload={"module_id": "module_login_form"},
        )
    )

    assert result.status is ActionStatus.PREVIEW
    assert "tree module" in result.message.lower()
    assert result.preview_payload["context_summary"]["root_element_id"] == root.id
    assert result.preview_payload["context_summary"]["project_json_path"] == str(project_json)
    assert result.preview_payload["context_summary"]["module_json_path"] == str(
        module_json.resolve()
    )
    assert result.preview_payload["context_summary"]["class_file_path"] == str(
        class_file.resolve()
    )
    assert result.preview_payload["capability"]["available"] is True
    assert "module_id=module_login_form" in result.preview_payload["context_prompt"]


def test_tree_module_send_to_screph_code_apply_uses_codegen_backend(
    monkeypatch,
    tmp_path,
):
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    canvas, root, project_json, module_json, _class_file = _make_tree_module_canvas(tmp_path)
    agent_task_path = module_json.parent / "agent_task.md"
    backend = _FakeTreeModuleCodegenBackend()

    class _FakeTreeModuleService:
        def __init__(self, *, main_window, canvas_controller, data_manager):
            self.canvas_controller = canvas_controller

        def agent_context_prompt(self, entry):
            return f"module_id={entry['module_id']}"

        def create_agent_task(self, root_element_id):
            assert root_element_id == root.id
            agent_task_path.write_text("# task", encoding="utf-8")
            return SimpleNamespace(
                ok=True,
                agent_task_path=str(agent_task_path),
                agent_task_ref="artifacts/modules/login_form/agent_task.md",
                registry_entry=dict(self.canvas_controller.tree_modules_registry[0]),
            )

    monkeypatch.setattr(
        tree_modules_adapter_module,
        "create_codegen_backend",
        lambda settings_manager=None: backend,
    )
    monkeypatch.setattr(
        "screen_selector.selector.application.tree_module_service.TreeModuleService",
        _FakeTreeModuleService,
    )
    runtime.attach("canvas", canvas)

    result = apply_previewed(runtime,
        ActionRequest(
            kind="tree_module.send_to_screph_code",
            input_payload={"module_id": "module_login_form"},
            confirmed=True,
        )
    )

    assert result.status is ActionStatus.APPLIED
    assert result.output_payload["request_path"].endswith("request.json")
    assert backend.open_calls == [project_json.parent.resolve()]
    assert backend.send_calls == [
        (
            project_json.parent.resolve(),
            project_json.resolve(),
            agent_task_path.resolve(),
        )
    ]
    assert result.output_payload["context_summary"]["module_json_path"] == str(
        module_json.resolve()
    )


def test_runtime_routes_tree_module_send_to_screph_code_to_proposed_action(tmp_path):
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    canvas, _root, _project_json, _module_json, _class_file = _make_tree_module_canvas(
        tmp_path
    )
    runtime.attach("selector_canvas", canvas)
    context = AgentContextSnapshot(
        source="tree_module",
        competence="tree_modules",
        subject_type="tree_module",
        subject_id="module_login_form",
        project_path=str(Path(canvas.current_project_file_path)),
        metadata={"module_id": "module_login_form"},
    )

    response = runtime.accept_user_task(
        "отправь tree module в screph code",
        source="tree_module",
        context=context,
    )

    assert (
        response.diagnostics["code"]
        == "agent.tree_module.send_to_screph_code_suggested"
    )
    assert response.diagnostics["status"] == "preview"
    assert len(response.proposed_actions) == 1
    assert response.proposed_actions[0].kind == "tree_module.send_to_screph_code"
    assert response.proposed_actions[0].input_payload == {"module_id": "module_login_form"}


def test_runtime_routes_codegen_review_result_from_chat_result_metadata():
    runtime = AIAgentRuntime(
        settings_manager=_FakeSettingsManager(
            {"ai_agent.policy.codegen_review_enabled": True}
        )
    )
    context = AgentContextSnapshot(
        source="codegen",
        competence="codegen",
        metadata={
            "request_path": "C:/tmp/request.json",
            "chat_result": {
                "request_id": "chatreq_1",
                "status": "completed",
                "diagnostics": {
                    "runtime_backend": "openhands",
                    "selected_backend": "openhands",
                },
                "usage": {"total_tokens": 123},
            },
        },
    )

    response = runtime.accept_user_task(
        "проверь result codegen",
        source="codegen",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.codegen.review_result_suggested"
    assert response.diagnostics["status"] == "preview"
    assert len(response.proposed_actions) == 1
    action = response.proposed_actions[0]
    assert action.kind == "codegen.review_result"
    assert action.input_payload["result"]["result_id"] == "chatreq_1"
    assert action.input_payload["result"]["request_path"] == "C:/tmp/request.json"


def test_runtime_routes_codegen_review_result_without_review_payload():
    runtime = AIAgentRuntime(
        settings_manager=_FakeSettingsManager(
            {"ai_agent.policy.codegen_review_enabled": True}
        )
    )
    context = AgentContextSnapshot(
        source="codegen",
        competence="codegen",
        metadata={},
    )

    response = runtime.accept_user_task(
        "сделай review результата screph code",
        source="codegen",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.codegen.review_result_suggested"
    assert response.diagnostics["status"] == "failed"
    assert response.diagnostics["error_code"] == "agent.codegen.review_context_missing"
    assert "Screph Code" in response.answer
    assert response.proposed_actions == ()


def test_runtime_runs_a_confirmed_action_requested_by_screph_code(monkeypatch):
    replies = []
    monkeypatch.setattr(
        codegen_requests,
        "resolve_codegen_action_request",
        lambda **kwargs: replies.append(kwargs) or {"status": "resolved"},
    )
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    event = normalize_event(
        codegen_requests.CODEGEN_ACTION_REQUEST_EVENT,
        "codegen.agent",
        {
            "request": {
                "request_id": "request_action",
                "session_id": "session_1",
                "target": "screph",
                "kind": "action",
                "action_kind": "codegen.review_result",
                "payload": {"result": {"status": "completed", "text": "print('ok')"}},
            }
        },
        event_id="request_action",
    )
    action = codegen_requests.build_codegen_request_hint_response(
        event,
        registry=runtime.action_router.registry,
        policy=runtime.action_router.policy,
    ).proposed_actions[0]

    result = apply_previewed(
        runtime,
        ActionRequest(kind=action.kind, input_payload=action.input_payload, confirmed=True),
    )

    assert result.status is ActionStatus.APPLIED
    assert [reply["request_id"] for reply in replies] == ["request_action"]
    assert replies[0]["payload"]["action_result"]["status"] == "applied"


def test_a_model_cannot_answer_a_screph_code_request_through_a_tool_call(monkeypatch, qapp):
    from ai_agent.chat.contracts import AgentChatRequest
    from ai_agent.chat.tool_session import AgentToolSession

    replies = []
    monkeypatch.setattr(
        codegen_requests,
        "resolve_codegen_action_request",
        lambda **kwargs: replies.append(kwargs) or {"status": "resolved"},
    )
    session = AgentToolSession(
        AIAgentRuntime(settings_manager=_FakeSettingsManager()),
        AgentChatRequest(request_id="turn", session_id="session", text="List sessions"),
        AgentContextSnapshot(source="codegen", competence="codegen"),
    )

    execution = session.invoke(
        "codegen.list_sessions",
        {
            codegen_requests.CODEGEN_ACTION_REQUEST_MARKER: {
                "request_id": "request_action",
                "session_id": "session_1",
                "target": "screph",
                "action_kind": "codegen.list_sessions",
            }
        },
    )

    assert execution.payload["status"] == "blocked"
    assert execution.payload["error_code"] == "agent.invalid_tool_arguments"
    assert replies == []


def test_runtime_routes_codegen_send_context_preview_and_apply(monkeypatch, tmp_path):
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    project_dir = tmp_path / "codegen_project"
    project_dir.mkdir()
    project_json = project_dir / "demo_project.json"
    guide_path = project_dir / "GUIDE.md"
    request_path = project_dir / "requests" / "ctx_request.json"
    backend = _FakeCodegenHandoffBackend(request_path=request_path)
    monkeypatch.setattr(
        codegen_adapter_module,
        "create_codegen_backend",
        lambda settings_manager=None: backend,
    )
    context = AgentContextSnapshot(
        source="selector",
        competence="codegen",
        subject_type="selection_area",
        subject_id="node_1",
        project_path=str(project_json),
    )
    action_request = ActionRequest(
        kind="codegen.send_context",
        input_payload={
            "context": {
                "project_json_path": str(project_json),
                "workspace": str(project_dir),
                "guide_path": str(guide_path),
                "message": "Передай текущую область в Screph Code",
                "surface": "selector",
                "subject_id": "node_1",
                "artifact_refs": [{"id": "art_1"}],
            }
        },
        context=context,
        confirmed=True,
    )

    preview = runtime.preview_action(action_request)
    applied = runtime.apply_action(replace(action_request, preview_token=preview.preview_token))

    assert preview.status is ActionStatus.PREVIEW
    assert preview.preview_payload["backend_display_name"] == "Screph Code"
    assert preview.preview_payload["context_summary"]["artifact_ref_count"] == 1
    assert preview.requires_confirmation is True
    assert applied.status is ActionStatus.APPLIED
    assert applied.output_payload["request_path"] == str(request_path)
    assert applied.output_payload["context_summary"]["workspace"] == str(project_dir)
    assert backend.open_calls == [project_dir]
    assert backend.send_calls == [(project_dir, project_json, guide_path)]


def test_runtime_blocks_codegen_send_context_when_capability_missing(monkeypatch, tmp_path):
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    project_json = tmp_path / "missing_project.json"
    monkeypatch.setattr(
        codegen_adapter_module,
        "create_codegen_backend",
        lambda settings_manager=None: None,
    )

    result = runtime.preview_action(
        ActionRequest(
            kind="codegen.send_context",
            input_payload={"context": {"project_json_path": str(project_json)}},
            context=AgentContextSnapshot(
                source="selector",
                competence="codegen",
                project_path=str(project_json),
            ),
        )
    )

    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.codegen.capability_missing"


def test_runtime_reports_codegen_open_failure_explicitly(monkeypatch, tmp_path):
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    project_dir = tmp_path / "codegen_project"
    project_dir.mkdir()
    project_json = project_dir / "demo_project.json"
    backend = _FakeCodegenHandoffBackend(open_result=False)
    monkeypatch.setattr(
        codegen_adapter_module,
        "create_codegen_backend",
        lambda settings_manager=None: backend,
    )

    result = apply_previewed(runtime,
        ActionRequest(
            kind="codegen.send_context",
            input_payload={"context": {"project_json_path": str(project_json)}},
            context=AgentContextSnapshot(
                source="selector",
                competence="codegen",
                project_path=str(project_json),
            ),
            confirmed=True,
        )
    )

    assert result.status is ActionStatus.FAILED
    assert result.error_code == "agent.codegen.open_failed"
    assert "Screph Code" in result.message


def test_runtime_reviews_codegen_result_when_policy_enabled():
    runtime = AIAgentRuntime(
        settings_manager=_FakeSettingsManager(
            {"ai_agent.policy.codegen_review_enabled": True}
        )
    )

    preview = runtime.preview_action(
        ActionRequest(
            kind="codegen.review_result",
            input_payload={
                "result": {
                    "status": "completed",
                    "text": "Вот правка:\n```python\nprint('ok')\n```",
                    "runtime_backend": "openhands",
                    "request_path": "C:/tmp/request.json",
                    "context_summary": {"artifact_ref_count": 1},
                    "llm_metrics": {"usage": {"total_tokens": 42}},
                }
            },
        )
    )
    applied = apply_previewed(runtime,
        ActionRequest(
            kind="codegen.review_result",
            input_payload={
                "result": {
                    "status": "failed",
                    "details": "Traceback: boom",
                    "runtime_backend": "openhands",
                    "request_path": "C:/tmp/request.json",
                    "context_summary": {"artifact_ref_count": 2},
                }
            },
        )
    )

    assert preview.status is ActionStatus.PREVIEW
    assert preview.preview_payload["review"]["outcome"] == "success"
    assert "code_blocks=1" in preview.preview_payload["signals"]
    assert "total_tokens=42" in preview.preview_payload["signals"]
    assert preview.preview_payload["follow_up_hints"]
    assert applied.status is ActionStatus.APPLIED
    assert applied.output_payload["review"]["outcome"] == "failure"
    assert "request_path_recorded" in applied.output_payload["signals"]
    assert "повторить send_context" in " ".join(
        applied.output_payload["follow_up_hints"]
    )


def test_runtime_explains_and_prepares_codegen_handoff(monkeypatch, tmp_path):
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    project_dir = tmp_path / "codegen_project"
    project_dir.mkdir()
    project_json = project_dir / "demo_project.json"
    guide_path = project_dir / "GUIDE.md"
    backend = _FakeCodegenHandoffBackend()
    monkeypatch.setattr(
        codegen_adapter_module,
        "create_codegen_backend",
        lambda settings_manager=None: backend,
    )
    context_payload = {
        "project_json_path": str(project_json),
        "workspace": str(project_dir),
        "guide_path": str(guide_path),
        "message": "Подготовь handoff",
        "surface": "selector",
        "subject_id": "node_1",
        "artifact_refs": [{"id": "art_1"}, {"id": "art_2"}],
    }

    explain = runtime.preview_action(
        ActionRequest(
            kind="codegen.explain_handoff",
            input_payload={"context": context_payload},
        )
    )
    prepared = apply_previewed(runtime,
        ActionRequest(
            kind="codegen.prepare_context",
            input_payload={"context": context_payload},
        )
    )

    assert explain.status is ActionStatus.PREVIEW
    assert explain.preview_payload["capability"]["available"] is True
    assert explain.preview_payload["context_summary"]["artifact_ref_count"] == 2
    assert explain.preview_payload["handoff_explanation"]["steps"]
    assert prepared.status is ActionStatus.APPLIED
    assert prepared.output_payload["prepared_context"]["workspace"] == str(project_dir)
    assert prepared.output_payload["prepared_context"]["artifact_ref_count"] == 2
    assert prepared.output_payload["capability"]["backend_display_name"] == "Screph Code"


def test_runtime_explain_codegen_handoff_reports_unavailable_capability(
    monkeypatch,
    tmp_path,
):
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    project_json = tmp_path / "demo_project.json"
    monkeypatch.setattr(
        codegen_adapter_module,
        "create_codegen_backend",
        lambda settings_manager=None: None,
    )

    explain = runtime.preview_action(
        ActionRequest(
            kind="codegen.explain_handoff",
            input_payload={"context": {"project_json_path": str(project_json)}},
        )
    )

    assert explain.status is ActionStatus.PREVIEW
    assert explain.preview_payload["capability"]["available"] is False
    assert explain.preview_payload["capability"]["status_code"] == (
        "agent.codegen.capability_missing"
    )
    assert "недоступен" in explain.message
