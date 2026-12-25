from types import SimpleNamespace

from ide_interaction.codegen.agent_core import CodegenChatRequest, normalize_chat_result
from ide_interaction.codegen.gui import workers as workers_module
from ide_interaction.codegen.gui.workers import CodegenChatWorker
from tests.agents_stop_test_support import stop  # noqa: F401


class _FakeBackend:
    backend_name = "openhands"

    def execute_chat(
        self,
        *,
        request,
        on_progress=None,
        on_token=None,
        should_stop=None,
    ):
        if on_progress is not None:
            on_progress("Builder: terminal")
        if on_token is not None:
            on_token("rea")
            on_token("dy")
        return {
            "success": True,
            "text": "ready",
            "timeline": [
                {
                    "kind": "task_update",
                    "tool_name": "task_tracker",
                    "command": "plan",
                    "tasks": [
                        {"title": "Inspect", "status": "done", "notes": ""},
                        {"title": "Patch", "status": "in_progress", "notes": "main.py"},
                    ],
                }
            ],
            "profile_id": "openai_direct",
            "profile_label": "OpenAI",
            "provider": "OpenAI",
            "model": "gpt-test",
            "model_canonical_name": "openai/gpt-test",
            "usage": {"prompt_tokens": 12, "completion_tokens": 5, "total_tokens": 17},
            "cost": {"usd": 0.031},
            "llm_metrics": {
                "profile_id": "openai_direct",
                "profile_label": "OpenAI",
                "provider": "OpenAI",
                "model": "gpt-test",
                "model_canonical_name": "openai/gpt-test",
                "usage": {"prompt_tokens": 12, "completion_tokens": 5, "total_tokens": 17},
                "cost": {"usd": 0.031},
            },
            "runtime_backend": "openhands",
            "request_id": "request-123",
            "workspace_changes": [
                {
                    "path": "main.py",
                    "before_text": "before",
                    "after_text": "after",
                    "change_status": "applied",
                }
            ],
            "recovery": {"checkpointed": True, "coverage": "screph_file"},
        }


def test_chat_worker_uses_backend_factory(monkeypatch, qapp):
    monkeypatch.setattr(
        workers_module,
        "inspect_agent_runtime_selection",
        lambda **kwargs: SimpleNamespace(
            selected_backend="openhands",
            requested=True,
            vendored_sdk_present=True,
            runtime_source="installed",
            runtime_ready=True,
            reasons=("openhands_ready",),
            missing_modules=(),
            import_error="",
        ),
    )
    monkeypatch.setattr(
        workers_module,
        "create_chat_backend",
        lambda **kwargs: _FakeBackend(),
    )

    results = {}
    tokens = []
    worker = CodegenChatWorker(
        request=CodegenChatRequest(system_prompt="sys", user_message="user", mode="agent"),
    )
    worker.finished_signal.connect(
        lambda result: results.update(result=result)
    )
    worker.token.connect(tokens.append)

    worker.run()

    assert results["result"].success is True
    payload = dict(results["result"].payload)
    assert payload["text"] == "ready"
    assert payload["runtime_backend"] == "openhands"
    assert payload["timeline"][0]["kind"] == "task_update"
    assert payload["timeline"][0]["tasks"][1]["title"] == "Patch"
    assert payload["llm_metrics"]["profile_label"] == "OpenAI"
    assert payload["llm_metrics"]["model_canonical_name"] == "openai/gpt-test"
    assert payload["llm_metrics"]["usage"]["total_tokens"] == 17
    assert payload["llm_metrics"]["cost"]["usd"] == 0.031
    assert payload["request_id"] == "request-123"
    assert payload["workspace_changes"][0]["change_status"] == "applied"
    assert payload["recovery"]["checkpointed"] is True
    assert tokens == ["rea", "dy"]


def test_the_stop_of_all_agents_ends_the_request_and_begins_no_other(monkeypatch, stop):  # noqa: F811
    asked = []

    class Backend:
        def execute_chat(self, *, should_stop, **_kwargs):
            asked.append(should_stop())
            stop.stop()
            asked.append(should_stop())
            return {"success": False, "details": "Отменено пользователем"}

    monkeypatch.setattr(workers_module, "inspect_agent_runtime_selection", lambda **_kwargs: SimpleNamespace(
        selected_backend="openhands", requested=True, vendored_sdk_present=True, runtime_source="installed",
        runtime_ready=True, reasons=(), missing_modules=(), import_error=""))
    monkeypatch.setattr(workers_module, "create_chat_backend", lambda **_kwargs: Backend())
    results = []
    for _request in range(2):
        worker = CodegenChatWorker(request=CodegenChatRequest(system_prompt="sys", user_message="user"))
        worker.finished_signal.connect(results.append)
        worker.run()
    assert asked == [False, True] and [result.error for result in results] == ["Отменено пользователем"] * 2


def test_normalize_chat_result_drops_legacy_patches_field():
    payload = normalize_chat_result(
        {"success": True, "text": "ready", "patches": [{"path": "main.py"}]}
    )

    assert payload["text"] == "ready"
    assert "patches" not in payload


def test_chat_worker_preserves_rollback_details_on_failure(monkeypatch, qapp):
    class _FailedBackend:
        backend_name = "openhands"

        def execute_chat(self, **_kwargs):
            return {
                "success": False,
                "details": "Отменено пользователем. Откат не завершён.",
                "request_id": "request-failed",
                "workspace_changes": [
                    {
                        "path": "main.py",
                        "change_status": "rollback_conflict",
                        "recovery_error": "external edit",
                    }
                ],
                "recovery": {
                    "success": False,
                    "conflicts": ["main.py"],
                    "errors": [],
                },
            }

    monkeypatch.setattr(
        workers_module,
        "inspect_agent_runtime_selection",
        lambda **kwargs: SimpleNamespace(
            selected_backend="openhands",
            requested=True,
            vendored_sdk_present=True,
            runtime_source="installed",
            runtime_ready=True,
            reasons=("openhands_ready",),
            missing_modules=(),
            import_error="",
        ),
    )
    monkeypatch.setattr(
        workers_module,
        "create_chat_backend",
        lambda **kwargs: _FailedBackend(),
    )
    result = {}
    worker = CodegenChatWorker(
        request=CodegenChatRequest(system_prompt="sys", user_message="user"),
    )
    worker.finished_signal.connect(
        lambda worker_result: result.update(result=worker_result)
    )

    worker.run()

    assert result["result"].success is False
    payload = dict(result["result"].payload)
    assert result["result"].error == "Отменено пользователем. Откат не завершён."
    assert payload["request_id"] == "request-failed"
    assert payload["workspace_changes"][0]["change_status"] == "rollback_conflict"
    assert payload["recovery"]["success"] is False
