from __future__ import annotations

from types import SimpleNamespace

from ai_agent import AIAgentRuntime, ActionRequest, AgentContextSnapshot
from ai_agent.adapters.voice import VoiceAgentAdapter
from ai_agent.contracts import ActionResult, ActionStatus


from tests.settings_test_double import MutableSettingsTestDouble

class _FakeSettingsManager(MutableSettingsTestDouble):
    def __init__(self, values=None):
        self.values = {
            "ai_agent.enabled": True,
            **dict(values or {}),
        }

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value


class _FakeVoiceHost:
    def __init__(self):
        self.workspace_calls = []
        self.llm_settings_calls = 0
        self._start_agent_voice_task_safe = lambda: None

    def open_agent_workspace(self, initial_text=""):
        self.workspace_calls.append(str(initial_text or ""))

    def open_llm_settings(self):
        self.llm_settings_calls += 1


class _PreviewOnlyCvAdapter:
    key = "cv"
    competence = "cv"

    def preview(self, request: ActionRequest, spec):
        if spec.kind == "cv.explain_current_state":
            return ActionResult(
                status=ActionStatus.PREVIEW,
                kind=spec.kind,
                competence=spec.competence,
                message="Текущее состояние CV: preview.",
                preview_payload={
                    "cv_state": {
                        "mode": {"method": "Edges"},
                        "method_params": {"count": 2},
                        "roi": {"available": True, "shape": [32, 64, 3]},
                        "pipeline": {
                            "available": True,
                            "runtime_mode": "pipeline_graph",
                            "linear_steps": 2,
                            "graph_nodes": 2,
                        },
                        "outputs": {"mask": True},
                        "metrics": {"status": "ok"},
                    }
                },
            )
        payload = dict(request.input_payload or {})
        payload.setdefault("context_summary", {"draft_kind": "pipeline"})
        return ActionResult(
            status=ActionStatus.PREVIEW,
            kind=spec.kind,
            competence=spec.competence,
            message=f"Preview for {spec.kind}",
            preview_payload=payload,
            requires_confirmation=True,
        )

    def apply(self, request: ActionRequest, spec):
        return ActionResult(
            status=ActionStatus.APPLIED,
            kind=spec.kind,
            competence=spec.competence,
            message=f"Applied {spec.kind}",
            output_payload=dict(request.input_payload or {}),
        )

    def revert(self, revert_token, *, context=None):
        return ActionResult.not_implemented(
            kind=str(revert_token.get("kind") or "cv.revert"),
            competence=self.competence,
            adapter_key=self.key,
        )


def _runtime_with_voice_adapter(values=None) -> tuple[AIAgentRuntime, _FakeVoiceHost]:
    host = _FakeVoiceHost()
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager(values))
    runtime.action_router.adapters["voice"] = VoiceAgentAdapter(
        settings_manager=runtime.settings_manager,
        host_main_window=host,
        agent_workspace_opener=host.open_agent_workspace,
    )
    return runtime, host


def test_runtime_routes_voice_helper_diagnostics_without_llm():
    runtime, _host = _runtime_with_voice_adapter(
        {
            "voice_recognition.recognizer_type": "vosk",
            "voice_recognition.streaming.target_chunk_ms": 240,
            "voice_annotation.auto_recognition": True,
            "voice_annotation.audio_quality": "high",
        }
    )
    context = AgentContextSnapshot(
        source="voice",
        competence="voice",
        metadata={"recognized_text": "раздели выбранную область на 2x2"},
    )

    state = runtime.accept_user_task(
        "voice state",
        source="voice",
        context=context,
    )
    assert state.diagnostics["code"] == "agent.voice.explain_state"
    assert state.diagnostics["status"] == "preview"
    assert "recognizer=vosk" in state.answer


def test_runtime_routes_voice_open_actions_to_proposed_actions():
    runtime, _host = _runtime_with_voice_adapter()
    context = AgentContextSnapshot(source="voice", competence="voice")

    workspace = runtime.accept_user_task(
        "open voice assistant workspace",
        source="voice",
        context=context,
    )
    llm_settings = runtime.accept_user_task(
        "open voice llm settings",
        source="voice",
        context=context,
    )

    assert workspace.diagnostics["code"] == "agent.voice.open_agent_workspace_suggested"
    assert workspace.proposed_actions[0].kind == "voice.open_agent_workspace"
    assert workspace.proposed_actions[0].input_payload["text"] == "open voice assistant workspace"
    assert llm_settings.diagnostics["code"] == "agent.voice.open_llm_settings_suggested"
    assert llm_settings.proposed_actions[0].kind == "voice.open_llm_settings"


def test_runtime_preview_and_apply_voice_open_actions():
    runtime, host = _runtime_with_voice_adapter()

    workspace_preview = runtime.preview_action(
        ActionRequest(
            kind="voice.open_agent_workspace",
            input_payload={"text": "preview voice task"},
        )
    )
    assert workspace_preview.status is ActionStatus.PREVIEW, workspace_preview
    assert not host.workspace_calls
    workspace_applied = runtime.apply_action(
        ActionRequest(
            kind="voice.open_agent_workspace",
            input_payload={"text": "preview voice task"},
            preview_token=workspace_preview.preview_token,
        )
    )
    llm_preview = runtime.preview_action(ActionRequest(kind="voice.open_llm_settings"))
    assert llm_preview.status is ActionStatus.PREVIEW, llm_preview
    assert host.llm_settings_calls == 0
    llm_applied = runtime.apply_action(ActionRequest(kind="voice.open_llm_settings",
        preview_token=llm_preview.preview_token))

    assert workspace_preview.status is ActionStatus.PREVIEW
    assert workspace_preview.preview_payload["initial_text"] == "preview voice task"
    assert workspace_applied.status is ActionStatus.APPLIED
    assert host.workspace_calls == ["preview voice task"]
    assert llm_preview.status is ActionStatus.PREVIEW
    assert llm_preview.preview_payload["role"] == "agent"
    assert llm_applied.status is ActionStatus.APPLIED
    assert host.llm_settings_calls == 1


def test_runtime_routes_voice_cv_task_via_target_competence_metadata():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.action_router.adapters["cv"] = _PreviewOnlyCvAdapter()
    context = AgentContextSnapshot(
        source="voice",
        competence="voice",
        metadata={
            "target_competence": "cv",
            "target_source": "cv",
        },
    )

    response = runtime.accept_user_task(
        "объясни текущее состояние CV",
        source="voice",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.cv.explain_current_state"
    assert response.diagnostics["status"] == "preview"
    assert "Текущее состояние CV" in response.answer


def test_runtime_routes_voice_cv_pipeline_draft_via_target_competence_metadata():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager({"ai_agent.enabled": True}))
    runtime.action_router.adapters["cv"] = _PreviewOnlyCvAdapter()
    context = AgentContextSnapshot(
        source="voice",
        competence="voice",
        metadata={
            "target_competence": "cv",
            "target_source": "cv",
        },
    )

    response = runtime.accept_user_task(
        "create cv pipeline canny -> contours",
        source="voice",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.cv.create_pipeline_draft_suggested"
    assert response.diagnostics["source"] == "cv"
    assert response.diagnostics["status"] == "preview"
    assert len(response.proposed_actions) == 1
    assert response.proposed_actions[0].kind == "cv.create_pipeline_draft"
    semantic = response.diagnostics["semantic_intent"]
    assert semantic["raw_text"] == "create cv pipeline canny -> contours"
    assert semantic["source"] == "cv"
    assert semantic["target_feature"] == "cv"
    assert semantic["candidate_action_kind"] == "cv.create_pipeline_draft"
    assert semantic["extracted_slots"]["steps"] == ["canny", "contours"]
    assert semantic["requires_confirmation"] is True
    assert response.proposed_actions[0].preview_payload["semantic_intent"] == semantic
