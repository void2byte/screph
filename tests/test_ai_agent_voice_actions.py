from __future__ import annotations

from tests.platform_action_helpers import apply_previewed

from types import SimpleNamespace

from ai_agent.action_registry import build_default_action_registry
from ai_agent.adapters.voice import VoiceAgentAdapter
from ai_agent.contracts import ActionRequest, ActionStatus, AgentContextSnapshot
from ai_agent.runtime import AIAgentRuntime


from tests.settings_test_double import MutableSettingsTestDouble

class _Settings(MutableSettingsTestDouble):
    def __init__(self, values=None):
        self.values = {"ai_agent.enabled": True, **dict(values or {})}

    def get_setting(self, key, default=None, **_kwargs):
        return self.values.get(key, default)


class _Host:
    def __init__(self):
        self.llm_open_calls = 0
        self.workspace_open_calls = []
        self.voice_recognition_settings = object()
        self.voice_recognition_test = object()
        self._start_agent_voice_task_safe = lambda: None

    def open_llm_settings(self):
        self.llm_open_calls += 1

    def open_agent_workspace(self, text=""):
        self.workspace_open_calls.append(text)


def _settings():
    return _Settings(
        {
            "voice_recognition.recognizer_type": "openai",
            "voice_recognition.streaming.target_chunk_ms": 250,
            "voice_annotation.auto_recognition": True,
            "voice_annotation.audio_quality": "high",
        }
    )


def test_voice_explain_state_reads_safe_settings_only():
    adapter = VoiceAgentAdapter(settings_manager=_settings(), host_main_window=_Host())
    spec = build_default_action_registry().get("voice.explain_state")

    result = adapter.preview(ActionRequest(kind=spec.kind), spec)

    assert result.status is ActionStatus.PREVIEW
    summary = result.preview_payload["settings"]["summary"]
    assert summary["recognizer_type"] == "openai"
    assert summary["streaming_target_chunk_ms"] == 250
    assert result.preview_payload["settings"]["secret_values_included"] is False
    assert result.preview_payload["host"]["agent_task_supported"] is True


def test_voice_open_llm_settings_apply_uses_host_method():
    host = _Host()
    adapter = VoiceAgentAdapter(settings_manager=_settings(), host_main_window=host)
    spec = build_default_action_registry().get("voice.open_llm_settings")

    result = apply_previewed(adapter, ActionRequest(kind=spec.kind, confirmed=True), spec)

    assert result.status is ActionStatus.APPLIED
    assert host.llm_open_calls == 1


def test_runtime_routes_voice_llm_settings_to_proposed_action():
    runtime = AIAgentRuntime(settings_manager=_settings())
    host = _Host()
    runtime.attach("settings_main_window", host)

    response = runtime.accept_user_task(
        "открой voice llm settings",
        source="voice",
        context=AgentContextSnapshot(source="voice", competence="voice"),
    )

    assert response.proposed_actions[0].kind == "voice.open_llm_settings"
    assert response.proposed_actions[0].can_apply_directly is True
    assert host.llm_open_calls == 0
