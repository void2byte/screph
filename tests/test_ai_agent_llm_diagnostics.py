from __future__ import annotations

from tests.platform_action_helpers import apply_previewed

import threading
import time

from ai_agent.action_registry import build_default_action_registry
from ai_agent.adapters.llm_diagnostics import LLMDiagnosticsAgentAdapter
from ai_agent.contracts import ActionRequest, ActionStatus
from llm.core.profiles import LLMProfileService
from llm.core.usage import LLMUsageEvent
from llm.core.access import LLMAccessStatus
from ai_agent.runtime import AIAgentRuntime
from settings_core.stores import set_nested
from tests.settings_test_double import SettingsPatchTestDouble


class _Settings(SettingsPatchTestDouble):
    def __init__(self, values):
        self.values = {"ai_agent.enabled": True, **dict(values)}

    def get_setting(self, key, default=None, **_kwargs):
        return self.values.get(key, default)

    def set_setting(self, key, value, **_kwargs):
        self.values[key] = value
        set_nested(self.values, key, value)
        return True


def _adapter(tmp_path, *, with_key: bool) -> LLMDiagnosticsAgentAdapter:
    settings = _Settings(
        {
            "llm.profiles": {
                "assistant-main": {
                    "label": "Assistant Main",
                    "kind": "direct",
                    "model": "openai/gpt-5-mini",
                    "api_base": "",
                    "enabled": True,
                }
            },
            "llm.roles.agent.profile_id": "assistant-main",
            "llm.roles.agent.model_id": "",
        }
    )
    service = LLMProfileService(
        settings_manager=settings,
        read_secret=lambda _key, default: "configured" if with_key else default,
    )
    return LLMDiagnosticsAgentAdapter(
        settings_manager=settings,
        usage_path=tmp_path / "usage.jsonl",
        profile_service=service,
    )


def test_readiness_reports_missing_key_without_network_probe(tmp_path):
    adapter = _adapter(tmp_path, with_key=False)
    spec = build_default_action_registry().get("llm.check_agent_readiness")

    result = adapter.preview(ActionRequest(kind=spec.kind), spec)

    assert result.status is ActionStatus.PREVIEW
    assert result.preview_payload["ready"] is False
    assert result.preview_payload["reason"] == "API key is not configured"
    assert result.preview_payload["network_probe_performed"] is False


def test_readiness_reports_configured_role_without_exposing_key(tmp_path):
    adapter = _adapter(tmp_path, with_key=True)
    spec = build_default_action_registry().get("llm.explain_selected_profile")

    result = adapter.preview(ActionRequest(kind=spec.kind), spec)

    assert result.preview_payload["ready"] is True
    assert result.preview_payload["selection"]["has_api_key"] is True
    assert "api_key" not in result.preview_payload["selection"]["profile"]


def test_readiness_checks_account_snapshot_without_reading_keys_or_refreshing(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from llm.core.chatgpt import ChatGPTModel, ChatGPTState
    from llm.core.contracts import LLMProfile

    adapter = _adapter(tmp_path, with_key=False)
    profiles = adapter.profile_service
    profiles.save_profile(LLMProfile("chatgpt_account", "ChatGPT", "chatgpt", "chosen"))
    profiles.set_role_selection("agent", "chatgpt_account", "chosen")
    account = SimpleNamespace(snapshot=ChatGPTState())
    monkeypatch.setattr("llm.core.chatgpt.get_chatgpt_service", lambda _: account)

    def forbidden(*_):
        raise AssertionError("Account diagnostics should not read API keys")

    monkeypatch.setattr(profiles, "profile_has_api_key", forbidden)
    assert not adapter._role_row("agent")["ready"]
    account.snapshot = ChatGPTState("ready", models=(ChatGPTModel("other", "Other", ("text",)),))
    assert not adapter._role_row("agent")["ready"]
    account.snapshot = ChatGPTState("ready", models=(ChatGPTModel("chosen", "Chosen", ("text",)),))
    assert adapter._role_row("agent")["ready"]
    profiles.set_role_selection("cv", "chatgpt_account", "chosen")
    assert not adapter._role_row("cv")["ready"]


def test_usage_summary_uses_local_store_filters(tmp_path):
    adapter = _adapter(tmp_path, with_key=True)
    adapter.usage_store.append(
        LLMUsageEvent(
            timestamp=1.0,
            feature="agent",
            profile_id="assistant-main",
            model="openai/gpt-5-mini",
            prompt_tokens=10,
            completion_tokens=5,
            total_tokens=15,
            cost_usd=0.01,
            latency_ms=100,
            status="ok",
        )
    )
    spec = build_default_action_registry().get("llm.summarize_usage")

    result = adapter.preview(
        ActionRequest(kind=spec.kind, input_payload={"role": "agent"}),
        spec,
    )

    assert result.preview_payload["summary"]["event_count"] == 1
    assert result.preview_payload["summary"]["total_tokens"] == 15


def test_invalid_role_is_explicit_failure(tmp_path):
    adapter = _adapter(tmp_path, with_key=True)
    spec = build_default_action_registry().get("llm.explain_role_selection")

    result = adapter.preview(
        ActionRequest(kind=spec.kind, input_payload={"role": "unknown"}),
        spec,
    )

    assert result.status is ActionStatus.FAILED
    assert result.error_code == "agent.llm.invalid_role"


def test_runtime_routes_llm_readiness_without_external_llm_call():
    settings = _Settings(
        {
            "llm.profiles": {},
            "llm.roles.agent.profile_id": "",
            "llm.roles.agent.model_id": "",
        }
    )
    runtime = AIAgentRuntime(settings_manager=settings)

    response = runtime.accept_user_task(
        "проверь готовность llm",
        source="workspace",
    )

    assert response.diagnostics["action_kind"] == "llm.check_agent_readiness"
    assert "не готова" in response.answer


class _LLMSettingsTab:
    def __init__(self):
        self.focus_calls = []

    def focus_agent_section(self, section, *, role="agent"):
        self.focus_calls.append((section, role))
        return True


class _LLMSettingsHost:
    def __init__(self):
        self.llm_settings_tab = _LLMSettingsTab()
        self.open_calls = 0

    def open_llm_settings(self):
        self.open_calls += 1


def test_navigation_preview_has_no_gui_side_effect(tmp_path):
    adapter = _adapter(tmp_path, with_key=True)
    host = _LLMSettingsHost()
    adapter.attach_host_main_window(host)
    spec = build_default_action_registry().get("llm.open_role_selector")

    result = adapter.preview(
        ActionRequest(kind=spec.kind, input_payload={"role": "cv"}),
        spec,
    )

    assert result.status is ActionStatus.PREVIEW
    assert host.open_calls == 0
    assert host.llm_settings_tab.focus_calls == []


def test_navigation_apply_opens_and_focuses_requested_section(tmp_path):
    adapter = _adapter(tmp_path, with_key=True)
    host = _LLMSettingsHost()
    adapter.attach_host_main_window(host)
    spec = build_default_action_registry().get("llm.open_usage_panel")

    result = apply_previewed(adapter, ActionRequest(kind=spec.kind, confirmed=True), spec)

    assert result.status is ActionStatus.APPLIED
    assert host.open_calls == 1
    assert host.llm_settings_tab.focus_calls == [("usage", "agent")]


def test_runtime_proposes_llm_navigation_without_opening_window():
    settings = _Settings({})
    runtime = AIAgentRuntime(settings_manager=settings)
    host = _LLMSettingsHost()
    runtime.attach("settings_main_window", host)

    response = runtime.accept_user_task(
        "открой роли llm role=cv",
        source="workspace",
    )

    assert response.proposed_actions[0].kind == "llm.open_role_selector"
    assert response.proposed_actions[0].input_payload["role"] == "cv"
    assert host.open_calls == 0


class _BlockingAccessService:
    def __init__(self):
        self.started = threading.Event()
        self.release = threading.Event()

    def check_role(self, role):
        self.started.set()
        self.release.wait(timeout=2.0)
        return LLMAccessStatus(
            configured=True,
            authenticated=True,
            profile_id="assistant-main",
            model="openai/gpt-5-mini",
            details=f"checked:{role}",
        )


def test_access_check_runs_in_background_and_can_be_polled(tmp_path):
    adapter = _adapter(tmp_path, with_key=True)
    access = _BlockingAccessService()
    adapter.access_service = access
    registry = build_default_action_registry()
    start_spec = registry.get("llm.start_access_check")
    get_spec = registry.get("llm.get_access_check")

    preview = adapter.preview(
        ActionRequest(kind=start_spec.kind, input_payload={"role": "agent"}),
        start_spec,
    )
    assert preview.requires_confirmation is True
    assert access.started.is_set() is False

    started = apply_previewed(adapter,
        ActionRequest(
            kind=start_spec.kind,
            input_payload={"role": "agent"},
            confirmed=True,
        ),
        start_spec,
    )
    job_id = started.output_payload["job_id"]
    assert access.started.wait(timeout=0.5)

    running = adapter.preview(
        ActionRequest(kind=get_spec.kind, input_payload={"job_id": job_id}),
        get_spec,
    )
    assert running.preview_payload["status"] == "running"

    access.release.set()
    deadline = time.monotonic() + 1.0
    completed = running
    while time.monotonic() < deadline:
        completed = adapter.preview(
            ActionRequest(kind=get_spec.kind, input_payload={"job_id": job_id}),
            get_spec,
        )
        if completed.preview_payload.get("status") == "completed":
            break
        time.sleep(0.01)

    assert completed.preview_payload["status"] == "completed"
    assert completed.preview_payload["result"]["authenticated"] is True


def test_runtime_proposes_network_access_check_without_starting_it():
    runtime = AIAgentRuntime(settings_manager=_Settings({}))

    response = runtime.accept_user_task(
        "проверь доступ llm role=cv",
        source="workspace",
    )

    action = response.proposed_actions[0]
    assert action.kind == "llm.start_access_check"
    assert action.input_payload["role"] == "cv"
    assert action.permission_required is True


def test_assign_role_profile_preview_requires_confirmation_without_writing(tmp_path):
    adapter = _adapter(tmp_path, with_key=True)
    spec = build_default_action_registry().get("llm.assign_role_profile")

    result = adapter.preview(
        ActionRequest(
            kind=spec.kind,
            input_payload={"role": "agent", "profile_id": "assistant-main"},
        ),
        spec,
    )

    assert result.status is ActionStatus.PREVIEW
    assert result.requires_confirmation is True
    assert result.preview_payload["before"] == {
        "profile_id": "assistant-main",
        "model_id": "",
    }


def test_assign_role_model_apply_writes_selection_and_can_revert(tmp_path):
    settings = _Settings(
        {
            "llm.profiles": {
                "assistant-main": {
                    "label": "Assistant Main",
                    "kind": "direct",
                    "model": "openai/gpt-5-mini",
                    "api_base": "",
                    "enabled": True,
                }
            },
            "llm.roles.agent.profile_id": "assistant-main",
            "llm.roles.agent.model_id": "openai/gpt-5-mini",
        }
    )
    service = LLMProfileService(
        settings_manager=settings,
        read_secret=lambda _key, default: "configured",
    )
    adapter = LLMDiagnosticsAgentAdapter(
        settings_manager=settings,
        usage_path=tmp_path / "usage.jsonl",
        profile_service=service,
    )
    spec = build_default_action_registry().get("llm.assign_role_model")

    applied = apply_previewed(adapter,
        ActionRequest(
            kind=spec.kind,
            input_payload={"role": "agent", "model_id": "openai/gpt-5"},
            confirmed=True,
        ),
        spec,
    )

    assert applied.status is ActionStatus.APPLIED
    assert settings.get_setting("llm.roles.agent.profile_id") == "assistant-main"
    assert settings.get_setting("llm.roles.agent.model_id") == "openai/gpt-5"

    reverted = adapter.revert(applied.output_payload["revert_token"])

    assert reverted.status is ActionStatus.APPLIED
    assert settings.get_setting("llm.roles.agent.profile_id") == "assistant-main"
    assert settings.get_setting("llm.roles.agent.model_id") == "openai/gpt-5-mini"
