"""Offline native-Codex Codegen lifecycle tests using the shared scripted host."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from ide_interaction.codegen.agent_core.codex_backend import CodexCodegenChatBackend
from ide_interaction.codegen.agent_core.contracts import CodegenChatHistoryMessage, CodegenChatRequest
from runtime.agent_hosts.codex.client import CodexClient
from runtime.agent_hosts.codex.errors import CodexError
from test_codex_shared_host import host_factory


def _request(workspace: Path, *, message="codex-fixture-mutate", conversation_id=None, history_messages=()):
    return CodegenChatRequest(
        system_prompt="Use the Codegen MCP tools.",
        user_message=message,
        workspace_root=workspace,
        current_folder=str(workspace),
        tool_policy="edit",
        history_messages=history_messages,
        persistence_dir=workspace / ".state",
        conversation_id=conversation_id or str(uuid4()),
    )


def _route(tmp_path, *, identity="fixture@example.invalid", source="chatgpt"):
    return SimpleNamespace(
        home=tmp_path / "native-home",
        identity=identity,
        model=SimpleNamespace(id="fixture", modalities=("text",)),
        source=source,
        model_provider="openai",
        connect_arguments={"executable": "fixture", "home": tmp_path / "native-home"},
    )


def _available_status(*, kind="chatgpt"):
    return {
        "available": True,
        "kind": kind,
        "details": "",
        "error_code": "",
        "profile_id": "codegen-profile",
        "profile_label": "Codegen fixture",
        "provider": "ChatGPT" if kind == "chatgpt" else "OpenCodex",
        "model": "fixture",
    }


def test_explicit_native_capture_matches_transport_without_credentials(backend_runtime, tmp_path):
    backend, host, _events = backend_runtime
    captured = []
    request = replace(_request(tmp_path), native_capture_sink=captured.append)
    result = backend.execute_chat(request=request)
    assert result["success"] and len(captured) == 1
    calls = host.rpc.request("fixture/inspect")["requests"]
    thread = next(item["params"] for item in calls if item["method"] == "thread/start")
    turn = next(item["params"] for item in calls if item["method"] == "turn/start")
    native = captured[0]
    assert native["system_instructions"] == thread["baseInstructions"]
    assert native["prompt"] == turn["input"][0]["text"]
    assert native["native_inputs"] == turn["input"][1:]
    assert native["request_id"] == turn["clientUserMessageId"]
    assert native["composer_prompt"] == request.user_message
    assert native["model"] == turn["model"] and native["has_native_history"] is False
    assert not {"config", "mcp_servers", "connect_arguments", "credentials", "home"} & set(native)


def test_failing_explicit_recorder_prevents_native_dispatch(backend_runtime, tmp_path):
    backend, host, _events = backend_runtime
    def reject(_native):
        raise ValueError("recording unavailable")
    result = backend.execute_chat(request=replace(_request(tmp_path), native_capture_sink=reject))
    assert result["success"] is False and "recording unavailable" in result["details"]
    calls = host.rpc.request("fixture/inspect")["requests"]
    assert not any(item["method"] == "turn/start" for item in calls)


def test_explicit_native_recording_rejects_terminal_policy_before_dispatch(backend_runtime, tmp_path):
    backend, host, _events = backend_runtime
    captured = []
    request = replace(_request(tmp_path), native_capture_sink=captured.append,
                      tool_policy="full", terminal_access_approved=True)
    result = backend.execute_chat(request=request)
    assert result["success"] is False and "file-only edit policy" in result["details"]
    assert captured == []
    assert not any(item["method"] == "turn/start" for item in host.rpc.request("fixture/inspect")["requests"])


@pytest.fixture
def backend_runtime(host_factory, tmp_path, monkeypatch):
    import ide_interaction.codegen.agent_core.codex_backend as backend_module
    from runtime.agent_hosts.codex.account_profile import AccountProfile
    from runtime.agent_skills import SkillLibrary

    # Native lifecycle fixtures must not inspect the user's installed skills.
    monkeypatch.setattr(SkillLibrary, "_profile", lambda self: AccountProfile(tmp_path / "skill-home"))
    monkeypatch.setattr(SkillLibrary, "_catalog", lambda *args, **kwargs: ([], [], [], "codex"))

    host = host_factory[0]()
    usage_events = []

    class UsageStore:
        def append(self, event):
            usage_events.append(event)

    monkeypatch.setattr(backend_module, "get_codegen_status", lambda **_: _available_status())
    monkeypatch.setattr(backend_module, "resolve_route", lambda *_args, **_kwargs: _route(tmp_path))
    monkeypatch.setattr(
        backend_module,
        "connect",
        lambda **kwargs: CodexClient(host, kwargs["role"]),
    )
    monkeypatch.setattr(backend_module, "LLMUsageStore", UsageStore)
    return CodexCodegenChatBackend(project_json=None, output_dir=None, settings_manager=SimpleNamespace(get_setting=lambda _key, default=None, **_: default)), host, usage_events


def test_code_backend_executes_real_mcp_mutation_records_usage_and_resumes(backend_runtime, tmp_path):
    backend, host, usage_events = backend_runtime
    request = _request(
        tmp_path,
        history_messages=(CodegenChatHistoryMessage("user", "foreign UI transcript must not replay"),),
    )

    first = backend.execute_chat(request=request)
    second = backend.execute_chat(request=replace(request, turn_id=uuid4().hex))

    assert first["success"] is second["success"] is True
    assert first["runtime_backend"] == second["runtime_backend"] == "codex"
    assert first["text"] == second["text"] == "Native answer"
    assert (tmp_path / "generated_by_fixture_1.py").read_text(encoding="utf-8") == (
        'print("written by scripted Codex")\n'
    )
    assert (tmp_path / "generated_by_fixture_2.py").exists()
    assert first["workspace_changes"][0]["change_kind"] == "created"
    assert first["usage"] == {
        "prompt_tokens": 100,
        "completion_tokens": 20,
        "total_tokens": 120,
        "cache_read_tokens": None,
        "native_session_total_tokens": 120,
        "source": "codex",
        "scope": "turn",
        "cost_usd": None,
        "usage_complete": True,
    }
    assert [event.total_tokens for event in usage_events] == [120, 120]
    assert first["recovery"]["native_thread_id"] == second["recovery"]["native_thread_id"]
    assert first["recovery"]["native_turn_id"] != second["recovery"]["native_turn_id"]
    methods = [entry["method"] for entry in host.rpc.request("fixture/inspect")["requests"]]
    assert methods.count("thread/start") == 1
    assert methods.count("thread/resume") == 1
    inputs = [
        entry["params"]["input"][0]["text"]
        for entry in host.rpc.request("fixture/inspect")["requests"]
        if entry["method"] == "turn/start"
    ]
    assert all("foreign UI transcript must not replay" not in item for item in inputs)


def test_code_backend_executes_admitted_terminal_via_real_mcp(backend_runtime, tmp_path):
    backend, host, _ = backend_runtime
    request = replace(_request(tmp_path, message="codex-fixture-terminal"),
                      tool_policy="full", terminal_access_approved=True)
    result = backend.execute_chat(request=request)
    assert result["success"], result["details"]
    assert "terminal-tool-ok" in result["text"]
    assert "exit_code: 0" in result["text"]
    assert (tmp_path / "terminal-sentinel.txt").read_text(encoding="utf-8").strip() == "tool-ok"
    # Native shell remains off: the turn must use the explicitly leased tool.
    starts = [entry["params"] for entry in host.rpc.request("fixture/inspect")["requests"]
              if entry["method"] == "thread/start"]
    assert starts[0]["config"]["features.shell_tool"] is False


@pytest.mark.parametrize("mismatch", ["account", "workspace"])
def test_code_backend_rejects_persisted_thread_for_other_account_or_workspace(
    backend_runtime, tmp_path, monkeypatch, mismatch
):
    import ide_interaction.codegen.agent_core.codex_backend as backend_module

    backend, host, _usage_events = backend_runtime
    request = _request(tmp_path)
    assert backend.execute_chat(request=request)["success"] is True
    before = [
        entry for entry in host.rpc.request("fixture/inspect")["requests"]
        if entry["method"] != "fixture/inspect"
    ]

    if mismatch == "account":
        monkeypatch.setattr(
            backend_module,
            "resolve_route",
            lambda *_args, **_kwargs: _route(tmp_path, identity="other@example.invalid"),
        )
        rejected = backend.execute_chat(request=replace(request, turn_id=uuid4().hex))
    else:
        other_workspace = tmp_path / "other-workspace"
        other_workspace.mkdir()
        rejected = backend.execute_chat(
            request=replace(request, workspace_root=other_workspace, current_folder=str(other_workspace), turn_id=uuid4().hex)
        )

    assert rejected["success"] is False
    assert rejected["recovery"]["native_thread_id"] == ""
    assert "belongs to another account or workspace" in rejected["details"]
    after = [
        entry for entry in host.rpc.request("fixture/inspect")["requests"]
        if entry["method"] != "fixture/inspect"
    ]
    assert after == before


def test_failed_or_cancelled_native_turn_rolls_back_real_mcp_file_mutation(backend_runtime, tmp_path):
    backend, _host, _usage_events = backend_runtime

    failed = backend.execute_chat(request=_request(tmp_path, message="codex-fixture-mutate-fail"))

    assert failed["success"] is False
    assert "Codex turn did not complete" in failed["details"]
    assert not (tmp_path / "generated_by_fixture_1.py").exists()
    assert failed["workspace_changes"][0]["change_status"] == "rolled_back"

    stopped = []
    cancelled = backend.execute_chat(
        request=_request(tmp_path, message="codex-fixture-mutate"),
        on_progress=lambda _summary: stopped.append(True),
        should_stop=lambda: bool(stopped),
    )

    assert cancelled["success"] is False
    assert cancelled["details"] == "Отменено пользователем"
    assert not (tmp_path / "generated_by_fixture_1.py").exists()
    assert cancelled["workspace_changes"][0]["change_status"] == "rolled_back"


def test_verification_failure_retains_native_terminal_answer(backend_runtime, tmp_path, monkeypatch):
    from ide_interaction.agent_handoff_v2.errors import InvalidContractError

    backend, _host, _usage_events = backend_runtime

    def missing_target(_request):
        raise InvalidContractError("verification target does not exist: main.py")

    monkeypatch.setattr(backend, "_run_handoff_verification", missing_target)
    result = backend.execute_chat(request=_request(tmp_path))

    assert result["success"] is False
    assert result["text"] == "Native answer"
    assert result["details"] == "verification target does not exist: main.py"
    assert result["recovery"]["native_thread_id"]
    assert result["recovery"]["native_turn_id"]
    assert result["llm_metrics"]["usage"]["usage_complete"] is True
    assert not (tmp_path / "generated_by_fixture_1.py").exists()


def test_opencodex_route_failure_propagates_without_chatgpt_fallback(tmp_path, monkeypatch):
    import ide_interaction.codegen.agent_core.codex_backend as backend_module

    route_sources = []

    def failing_route(_settings, *, source, **_kwargs):
        route_sources.append(source)
        raise CodexError("OpenCodex route is unavailable", code="route_unavailable")

    monkeypatch.setattr(
        backend_module,
        "get_codegen_status",
        lambda **_: _available_status(kind="opencodex"),
    )
    monkeypatch.setattr(backend_module, "resolve_route", failing_route)
    monkeypatch.setattr(backend_module, "connect", lambda **_: pytest.fail("route failure reached ChatGPT connect"))
    backend = CodexCodegenChatBackend(project_json=None, output_dir=None, settings_manager=SimpleNamespace(get_setting=lambda _key, default=None, **_: default))

    result = backend.execute_chat(request=_request(tmp_path))

    assert result["success"] is False
    assert route_sources == ["opencodex"]
    assert "OpenCodex route is unavailable" in result["details"]
