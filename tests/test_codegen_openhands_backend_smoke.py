from contextlib import nullcontext
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
import shutil
import uuid

import pytest

from ide_interaction.agent_handoff_v2 import prepare_agent_handoff
from ide_interaction.agent_handoff_v2.control_store import ControlStore
from ide_interaction.agent_handoff_v2.errors import InvalidContractError
from ide_interaction.codegen.agent_core import (
    CodegenActiveDocument,
    CodegenAttachmentContext,
    CodegenChatHistoryMessage,
    CodegenChatRequest,
    CodegenDiagnosticsBundleContext,
    CodegenOpenDocumentContext,
    CodegenCurrentFileContext,
    CodegenRuntimeDebugContext,
    CodegenSelection,
    CodegenUnsavedBufferContext,
)
from ide_interaction.codegen.agent_core.openhands_backend import OpenHandsCodegenChatBackend
from ide_interaction.codegen.agent_ide import (
    AgentIdeActionRequestStore,
    AgentIdeActionResolution,
)

class _SettingsManager:
    def get_setting(self, _key, default=None, **_kwargs):
        return default


_SETTINGS_MANAGER = _SettingsManager()


class _FakeActionEvent:
    def __init__(self, tool_name: str, summary: str):
        self.source = "agent"
        self.tool_name = tool_name
        self.summary = summary


class _FakeAgentErrorEvent:
    def __init__(self, text: str):
        self.text = text


class _FakeObservationEvent:
    def __init__(self, tool_name: str, observation):
        self.source = "environment"
        self.tool_name = tool_name
        self.observation = observation


class _FakeConversation:
    def __init__(self, callbacks, token_callbacks=()):
        self._callbacks = list(callbacks)
        self._token_callbacks = list(token_callbacks)
        self.state = type("State", (), {"events": []})()
        self.sent_messages = []
        self.closed = False
        self.paused = False
        self.conversation_stats = SimpleNamespace(
            get_combined_metrics=lambda: SimpleNamespace(
                accumulated_token_usage=SimpleNamespace(
                    prompt_tokens=11,
                    completion_tokens=7,
                    cache_read_tokens=2,
                    cache_write_tokens=1,
                    reasoning_tokens=0,
                ),
                accumulated_cost=0.125,
                max_budget_per_task=None,
                response_latencies=(
                    SimpleNamespace(latency=0.4),
                    SimpleNamespace(latency=0.2),
                ),
            )
        )

    def send_message(self, text: str) -> None:
        self.sent_messages.append(text)

    def pause(self) -> None:
        self.paused = True

    def run(self) -> None:
        self.state.events.append({"type": "message", "text": "openhands backend ok"})
        chunk = SimpleNamespace(
            choices=[SimpleNamespace(delta=SimpleNamespace(content="live"))]
        )
        for callback in self._token_callbacks:
            callback(chunk)
        for callback in self._callbacks:
            callback(_FakeActionEvent("screph_command", "screph_command"))

    def close(self) -> None:
        self.closed = True


class _DeterministicOpenHandsBackend(OpenHandsCodegenChatBackend):
    def __init__(self):
        super().__init__(
            project_json=None,
            output_dir=None,
            settings_manager=_SETTINGS_MANAGER,
        )
        self.last_conversation = None

    def _load_runtime_primitives(self):
        return {
            "ActionEvent": _FakeActionEvent,
            "AgentErrorEvent": _FakeAgentErrorEvent,
            "get_agent_final_response": lambda events: "openhands backend ok",
        }

    def _configure_conversation_security(
        self,
        *,
        conversation,
        primitives,
        request,
    ):
        del conversation, primitives, request

    @staticmethod
    def _pending_native_confirmation_actions(*, conversation, primitives):
        del conversation, primitives
        return ()

    def _build_runtime_paths(self, request):
        workspace_root = Path.cwd() / "openhands_backend_smoke"
        attachments_root = workspace_root / ".screph_openhands" / "attachments"
        attachments_root.mkdir(parents=True, exist_ok=True)
        return type(
            "Paths",
            (),
            {"workspace_root": workspace_root, "attachments_root": attachments_root},
        )()

    def _runtime_environment(self, runtime_paths):
        return nullcontext()

    def _build_llm(self, primitives, status):
        return object()

    def _create_agent(self, *, primitives, llm, request, runtime_paths):
        return object()

    def _create_conversation(
        self,
        *,
        primitives,
        agent,
        request,
        runtime_paths,
        callbacks,
        token_callbacks,
    ):
        del request
        self.last_conversation = _FakeConversation(callbacks, token_callbacks)
        self.last_token_callbacks = list(token_callbacks)
        return self.last_conversation


class _PendingCommandAction:
    def model_dump(self, *, mode):
        assert mode == "json"
        return {"command": "Remove-Item -Recurse .tmp/cache", "cwd": "."}


class _PendingCommandEvent(_FakeActionEvent):
    def __init__(self):
        super().__init__("screph_command", "remove temporary cache")
        self.id = "pending-action-1"
        self.tool_call_id = "pending-tool-call-1"
        self.security_risk = SimpleNamespace(value="high")
        self.action = _PendingCommandAction()


class _PendingConfirmationConversation(_FakeConversation):
    def __init__(self, callbacks, token_callbacks=()):
        super().__init__(callbacks, token_callbacks)
        self.state.execution_status = "idle"
        self.pending_actions = ()
        self.confirmation_issued = False
        self.rejection_reason = ""
        self.run_calls = 0

    def run(self) -> None:
        self.run_calls += 1
        if self.state.execution_status == "waiting_for_confirmation":
            self.pending_actions = ()
            self.state.execution_status = "finished"
            self.state.events.append(
                {"type": "message", "text": "approved action completed"}
            )
            return
        if not self.confirmation_issued:
            self.confirmation_issued = True
            event = _PendingCommandEvent()
            self.pending_actions = (event,)
            self.state.execution_status = "waiting_for_confirmation"
            self.state.events.append(event)
            for callback in self._callbacks:
                callback(event)
            return
        self.state.execution_status = "finished"
        self.state.events.append(
            {"type": "message", "text": "openhands backend ok"}
        )

    def reject_pending_actions(self, reason):
        self.rejection_reason = str(reason)
        self.pending_actions = ()
        self.state.execution_status = "idle"


class _PendingConfirmationBackend(_DeterministicOpenHandsBackend):
    def _create_conversation(
        self,
        *,
        primitives,
        agent,
        request,
        runtime_paths,
        callbacks,
        token_callbacks,
    ):
        del primitives, agent, request, runtime_paths
        if self.last_conversation is None:
            self.last_conversation = _PendingConfirmationConversation(
                callbacks,
                token_callbacks,
            )
        else:
            self.last_conversation._callbacks = list(callbacks)
            self.last_conversation._token_callbacks = list(token_callbacks)
        return self.last_conversation

    @staticmethod
    def _pending_native_confirmation_actions(*, conversation, primitives):
        del primitives
        if conversation.state.execution_status != "waiting_for_confirmation":
            return ()
        return tuple(conversation.pending_actions)


def _available_status(_reader, *, settings_manager, preferred_backend=None):
    assert settings_manager is _SETTINGS_MANAGER
    assert preferred_backend == "openhands"
    return {
        "available": True,
        "provider": "OpenAI",
        "profile_id": "openai_direct",
        "profile_label": "OpenAI",
        "model": "gpt-test",
        "model_label": "gpt-test",
        "model_canonical_name": "openai/gpt-test",
        "timeout_seconds": 60,
        "retry_count": 2,
    }


def _workspace_temp_dir(prefix: str) -> Path:
    root = Path.cwd() / ".tmp" / f"{prefix}_{uuid.uuid4().hex}"
    root.mkdir(parents=True, exist_ok=True)
    return root


def test_openhands_backend_execute_chat_maps_events_and_closes(monkeypatch):
    backend = _DeterministicOpenHandsBackend()
    progress = []
    tokens = []
    workspace_root = Path.cwd()

    monkeypatch.setattr(
        "ide_interaction.codegen.agent_core.openhands_backend.build_codegen_secret_reader",
        lambda reader: object(),
    )
    monkeypatch.setattr(
        "ide_interaction.codegen.agent_core.openhands_backend.get_codegen_status",
        _available_status,
    )

    result = backend.execute_chat(
        request=CodegenChatRequest(
            system_prompt="sys",
            user_message="user",
            mode="agent",
            workspace_root=workspace_root,
            current_folder=str(workspace_root),
            history_messages=(
                CodegenChatHistoryMessage(role="user", content="older user"),
                CodegenChatHistoryMessage(role="assistant", content="older assistant"),
            ),
            active_document=CodegenActiveDocument(
                file_path="main.py",
                uri="file:///main.py",
                language="python",
                dirty=True,
            ),
            current_file=CodegenCurrentFileContext(
                file_path="main.py",
                uri="file:///main.py",
                language="python",
                exists_on_disk=False,
            ),
            selection=CodegenSelection(start=0, end=5, selected_text="print"),
            unsaved_buffer=CodegenUnsavedBufferContext(
                document_id="doc-1",
                file_path="main.py",
                dirty=True,
                current_text="print('changed')\n",
                saved_text="print('saved')\n",
            ),
            runtime_debug=CodegenRuntimeDebugContext(
                runner_id="python_runner",
                display_name="Python",
                script_path="main.py",
                log_path="runtime.log",
                is_running=False,
                state="error",
                current_step="step-1",
                last_warning="warn",
                last_error="boom",
                error_count=2,
                duration_s=8.2,
                log_tail="tail body",
            ),
            diagnostics_bundle=CodegenDiagnosticsBundleContext(
                bundle_dir="bundle",
                bundle_name="bundle",
                created_at="2026-04-22T10:00:00Z",
                script_path="main.py",
                log_path="runtime.log",
                state="error",
                current_step="step-1",
                last_error="boom",
                summary_text="summary body",
                files=("report.json", "summary.txt"),
            ),
            attachment_paths=(Path("note.txt"),),
            attachment_contexts=(
                CodegenAttachmentContext(
                    path="note.txt",
                    name="note.txt",
                    relative_path="note.txt",
                    exists_on_disk=True,
                    is_text=True,
                    size_bytes=5,
                    stale=False,
                    preview_text="hello from note",
                ),
            ),
            context_source="structured_openhands",
            preferred_backend="openhands",
        ),
        on_progress=progress.append,
        on_token=tokens.append,
    )

    assert result["success"] is True
    assert result["runtime_backend"] == "openhands"
    assert result["text"] == "openhands backend ok"
    assert result["steps"] == [
        {
            "kind": "action",
            "tool_name": "screph_command",
            "summary": "screph_command",
        }
    ]
    assert result["timeline"] == [
        {
            "kind": "tool_call",
            "tool_name": "screph_command",
            "summary": "screph_command",
        }
    ]
    assert result["profile_id"] == "openai_direct"
    assert result["profile_label"] == "OpenAI"
    assert result["model_canonical_name"] == "openai/gpt-test"
    assert result["usage"]["prompt_tokens"] == 11
    assert result["usage"]["completion_tokens"] == 7
    assert result["usage"]["total_tokens"] == 18
    assert result["cost"]["usd"] == 0.125
    assert progress == ["Builder: screph_command"]
    assert tokens == ["live"]
    assert backend.last_conversation is not None
    assert backend.last_conversation.closed is True
    sent = backend.last_conversation.sent_messages[0]
    assert "Structured context:" in sent
    assert "workspace_root:" in sent
    assert "current_folder:" in sent
    assert "Screph context tool:" in sent
    assert "available_tools: screph_workspace, screph_search, screph_context" in sent
    assert "workspace_mutation_tool: screph_file" in sent
    assert "terminal_tool: unavailable" in sent
    assert "active_file: main.py" in sent
    assert "active_language: python" in sent
    assert "selection_chars: 5" in sent
    assert "unsaved_buffer_dirty: true" in sent
    assert "unsaved_buffer_chars: 17" in sent
    assert "runtime_runner: python_runner" in sent
    assert "runtime_state: error" in sent
    assert "diagnostics_bundle: bundle" in sent
    assert "diagnostics_files: report.json, summary.txt" in sent
    assert "attachments_count: 1" in sent
    assert "attachment: name=note.txt" in sent
    assert "attachment_paths: note.txt" in sent
    assert "History:" in sent
    assert "assistant:\nolder assistant" in sent
    assert "Current file:" not in sent
    assert "Editor selection:" not in sent
    assert "Unsaved buffer:" not in sent
    assert "Runtime execution:" not in sent
    assert "Diagnostics bundle:" not in sent
    assert "Attachments:" not in sent
    assert "current_text:\nprint('changed')" not in sent
    assert "preview_text:\nhello from note" not in sent
    assert "Контекст:" not in sent
    assert "Diagnostics summary:" not in sent
    assert "Хвост runtime-лога:" not in sent


def test_openhands_backend_pauses_and_resumes_sdk_native_confirmation(
    monkeypatch,
    tmp_path,
):
    backend = _PendingConfirmationBackend()
    monkeypatch.setattr(
        "ide_interaction.codegen.agent_core.openhands_backend.build_codegen_secret_reader",
        lambda reader: object(),
    )
    monkeypatch.setattr(
        "ide_interaction.codegen.agent_core.openhands_backend.get_codegen_status",
        _available_status,
    )

    def request(message, turn_id):
        return CodegenChatRequest(
            system_prompt="sys",
            user_message=message,
            workspace_root=tmp_path,
            tool_policy="full",
            terminal_access_approved=True,
            session_id="session-1",
            conversation_id="conversation-1",
            action_request_store_path=tmp_path / "action_requests",
            turn_id=turn_id,
        )

    pending_result = backend.execute_chat(
        request=request("remove cache", "turn-1")
    )

    assert pending_result["success"] is False
    assert pending_result["details"].startswith("confirmation_required:")
    assert pending_result["recovery"]["native_confirmation"] == "pending"
    assert len(pending_result["pending_action_requests"]) == 1
    record_payload = pending_result["pending_action_requests"][0]
    action_request_id = record_payload["request"]["request_id"]
    assert record_payload["request"]["payload"]["actions"][0]["tool_name"] == (
        "screph_command"
    )

    store = AgentIdeActionRequestStore(tmp_path / "action_requests")
    store.resolve(
        AgentIdeActionResolution.create(
            request_id=action_request_id,
            status="resolved",
            responder="user",
            message="Разрешаю удаление временного кэша.",
        )
    )

    resumed_result = backend.execute_chat(
        request=request("continue", "turn-2")
    )

    assert resumed_result["success"] is True
    assert resumed_result["pending_action_requests"] == []
    assert backend.last_conversation.run_calls == 3
    assert backend.last_conversation.rejection_reason == ""


def test_openhands_backend_stop_rolls_back_observed_file_write(
    monkeypatch,
    tmp_path,
):
    path = tmp_path / "main.py"
    path.write_bytes(b"before\n")
    backend = _DeterministicOpenHandsBackend()

    class _RollbackConversation(_FakeConversation):
        def run(self):
            path.write_bytes(b"after\n")
            event = _FakeObservationEvent(
                "screph_file",
                SimpleNamespace(
                    command="str_replace",
                    path="main.py",
                    prev_exist=True,
                    old_content="before\n",
                    new_content="after\n",
                    is_error=False,
                    mutation_applied=True,
                ),
            )
            self.state.events.append(event)
            for callback in self._callbacks:
                callback(event)

    backend._load_runtime_primitives = lambda: {
        "ActionEvent": _FakeActionEvent,
        "ObservationEvent": _FakeObservationEvent,
        "AgentErrorEvent": _FakeAgentErrorEvent,
        "get_agent_final_response": lambda events: "",
    }

    def create_conversation(**kwargs):
        backend.last_conversation = _RollbackConversation(kwargs["callbacks"])
        return backend.last_conversation

    backend._create_conversation = create_conversation
    monkeypatch.setattr(
        "ide_interaction.codegen.agent_core.openhands_backend.build_codegen_secret_reader",
        lambda reader: object(),
    )
    monkeypatch.setattr(
        "ide_interaction.codegen.agent_core.openhands_backend.get_codegen_status",
        _available_status,
    )
    def should_stop():
        # Stop after the observed write, independent of earlier readiness probes.
        return path.read_text(encoding="utf-8") == "after\n"

    result = backend.execute_chat(
        request=CodegenChatRequest(
            system_prompt="sys",
            user_message="edit",
            workspace_root=tmp_path,
        ),
        should_stop=should_stop,
    )

    assert result["success"] is False
    assert result["workspace_changes"][0]["change_status"] == "rolled_back", (
        result["workspace_changes"], result["recovery"]
    )
    assert result["recovery"]["success"] is True
    assert path.read_text(encoding="utf-8") == "before\n"


def test_openhands_backend_stages_external_attachment_into_workspace(monkeypatch, tmp_path):
    backend = _DeterministicOpenHandsBackend()
    external_file = tmp_path / "external.txt"
    external_file.write_text("hello attachment", encoding="utf-8")
    workspace_root = tmp_path / "workspace"
    staging_root = workspace_root / ".screph_openhands" / "staged"
    staging_root.mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr(
        "ide_interaction.codegen.agent_core.openhands_backend.build_codegen_secret_reader",
        lambda reader: object(),
    )
    monkeypatch.setattr(
        "ide_interaction.codegen.agent_core.openhands_backend.get_codegen_status",
        _available_status,
    )
    backend._build_runtime_paths = lambda request: SimpleNamespace(
        workspace_root=workspace_root,
        staging_root=staging_root,
    )

    result = backend.execute_chat(
        request=CodegenChatRequest(
            system_prompt="sys",
            user_message="user",
            mode="agent",
            workspace_root=workspace_root,
            attachment_paths=(external_file,),
            attachment_contexts=(
                CodegenAttachmentContext(
                    path=str(external_file),
                    name="external.txt",
                    relative_path=None,
                    exists_on_disk=True,
                    is_text=True,
                    size_bytes=len("hello attachment"),
                    stale=False,
                    preview_text="hello attachment",
                ),
            ),
            context_source="structured_openhands",
            preferred_backend="openhands",
        ),
    )

    assert result["success"] is True
    sent = backend.last_conversation.sent_messages[0]
    assert f"attachment_paths: {external_file}" not in sent
    assert "attachment_paths:" in sent
    assert ".screph_openhands" in sent
    assert "01_external.txt" in sent
    assert "access_mode=staged_copy" in sent
    assert "workspace_access_path=.screph_openhands/staged/" in sent
    assert "/attachments/01_external.txt" in sent
    assert "preview_text:\nhello attachment" not in sent
    staged_copy = next(staging_root.rglob("01_external.txt"))
    assert staged_copy.exists()
    assert staged_copy.read_text(encoding="utf-8") == "hello attachment"


def test_openhands_backend_formats_workspace_attachment_paths_relatively(monkeypatch, tmp_path):
    backend = _DeterministicOpenHandsBackend()
    workspace_root = tmp_path / "workspace"
    workspace_root.mkdir(parents=True, exist_ok=True)
    inside_file = workspace_root / "docs" / "note.txt"
    inside_file.parent.mkdir(parents=True, exist_ok=True)
    inside_file.write_text("hello", encoding="utf-8")

    monkeypatch.setattr(
        "ide_interaction.codegen.agent_core.openhands_backend.build_codegen_secret_reader",
        lambda reader: object(),
    )
    monkeypatch.setattr(
        "ide_interaction.codegen.agent_core.openhands_backend.get_codegen_status",
        _available_status,
    )
    backend._build_runtime_paths = lambda request: SimpleNamespace(
        workspace_root=workspace_root,
        attachments_root=workspace_root / ".screph_openhands" / "attachments",
    )

    result = backend.execute_chat(
        request=CodegenChatRequest(
            system_prompt="sys",
            user_message="user",
            mode="agent",
            workspace_root=workspace_root,
            attachment_paths=(inside_file,),
            attachment_contexts=(
                CodegenAttachmentContext(
                    path=str(inside_file),
                    name="note.txt",
                    relative_path="docs/note.txt",
                    exists_on_disk=True,
                    is_text=True,
                    size_bytes=5,
                    stale=False,
                    preview_text="hello",
                ),
            ),
            context_source="structured_openhands",
            preferred_backend="openhands",
        ),
    )

    assert result["success"] is True
    sent = backend.last_conversation.sent_messages[0]
    assert "attachment_paths: docs/note.txt" in sent
    assert f"attachment_paths: {inside_file}" not in sent


def test_openhands_backend_execute_chat_cancels_on_event(monkeypatch):
    backend = _DeterministicOpenHandsBackend()

    monkeypatch.setattr(
        "ide_interaction.codegen.agent_core.openhands_backend.build_codegen_secret_reader",
        lambda reader: object(),
    )
    monkeypatch.setattr(
        "ide_interaction.codegen.agent_core.openhands_backend.get_codegen_status",
        _available_status,
    )

    def should_stop():
        conversation = backend.last_conversation
        return conversation is not None and bool(conversation.state.events)

    result = backend.execute_chat(
        request=CodegenChatRequest(
            system_prompt="sys",
            user_message="user",
            preferred_backend="openhands",
        ),
        should_stop=should_stop,
    )

    assert result["success"] is False
    assert result["details"] == "Отменено пользователем"
    assert backend.last_conversation is not None
    assert backend.last_conversation.paused is True
    assert backend.last_conversation.closed is True


def test_openhands_stop_while_reading_skills_is_a_cancellation(monkeypatch):
    backend = _DeterministicOpenHandsBackend()
    usage = []
    stopped = []

    monkeypatch.setattr(
        "ide_interaction.codegen.agent_core.openhands_backend.build_codegen_secret_reader",
        lambda reader: object(),
    )
    monkeypatch.setattr(
        "ide_interaction.codegen.agent_core.openhands_backend.get_codegen_status",
        _available_status,
    )
    monkeypatch.setattr(backend, "_append_usage_event", lambda **event: usage.append(event))

    def catalog(library, _force_reload, should_stop, _scope):
        stopped.append(True)
        library._check_cancelled(should_stop)

    monkeypatch.setattr("runtime.agent_skills.library.SkillLibrary._catalog", catalog)

    result = backend.execute_chat(
        request=CodegenChatRequest(
            system_prompt="sys",
            user_message="user",
            preferred_backend="openhands",
        ),
        should_stop=lambda: bool(stopped),
    )

    assert result["success"] is False
    # The chat recognises a stopped turn by this source text; anything else is shown as an error.
    assert result["details"] == "Отменено пользователем"
    assert usage == []
    assert backend.last_conversation is None


def test_openhands_backend_execute_chat_returns_error_when_conversation_factory_fails(monkeypatch):
    class _FailingBackend(_DeterministicOpenHandsBackend):
        def _create_conversation(
            self,
            *,
            primitives,
            agent,
            request,
            runtime_paths,
            callbacks,
            token_callbacks,
        ):
            del primitives, agent, request, runtime_paths, callbacks, token_callbacks
            raise RuntimeError("boom")

    backend = _FailingBackend()

    monkeypatch.setattr(
        "ide_interaction.codegen.agent_core.openhands_backend.build_codegen_secret_reader",
        lambda reader: object(),
    )
    monkeypatch.setattr(
        "ide_interaction.codegen.agent_core.openhands_backend.get_codegen_status",
        _available_status,
    )

    result = backend.execute_chat(
        request=CodegenChatRequest(
            system_prompt="sys",
            user_message="user",
            preferred_backend="openhands",
        )
    )

    assert result["success"] is False
    assert "boom" in result["details"]
    assert result["runtime_backend"] == "openhands"


def test_openhands_backend_policy_rejects_uninstrumented_restored_agent(monkeypatch):
    """The old loop-wide policy guard is replaced by a concrete LLM gate."""
    from application_test_lab.model_budget import ModelBudget, ModelLimits
    from llm.core.execution_policy import install_execution_policy, remove_execution_policy

    backend = _DeterministicOpenHandsBackend()
    monkeypatch.setattr(
        "ide_interaction.codegen.agent_core.openhands_backend.build_codegen_secret_reader",
        lambda reader: object(),
    )
    monkeypatch.setattr(
        "ide_interaction.codegen.agent_core.openhands_backend.get_codegen_status",
        _available_status,
    )
    budget = ModelBudget()
    budget.begin("openhands-plain-agent", ModelLimits(total_tokens=10_000))
    install_execution_policy(budget)
    try:
        result = backend.execute_chat(
            request=CodegenChatRequest(
                system_prompt="sys", user_message="user", preferred_backend="openhands",
            )
        )
    finally:
        remove_execution_policy(budget)
        budget.end()

    assert result["success"] is False
    assert "not instrumented" in result["details"]
    assert backend.last_conversation is None
    assert budget.snapshot()["requests"] == 0


def test_openhands_backend_build_llm_passes_proxy_prefix_and_canonical_name():
    backend = OpenHandsCodegenChatBackend(
        project_json=None,
        output_dir=None,
        settings_manager=_SETTINGS_MANAGER,
    )
    captured = {}

    class _LLM:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    backend._read_secret = lambda key, default="": "sk-test"
    status = {
        "profile_id": "main-proxy",
        "kind": "proxy",
        "model": "proxy-alias",
        "api_base": "http://127.0.0.1:4000",
        "timeout_seconds": 91,
        "retry_count": 4,
        "model_canonical_name": "anthropic/claude-sonnet-4-5",
    }

    backend._build_llm({"LLM": _LLM}, status)

    assert captured["model"] == "litellm_proxy/proxy-alias"
    assert captured["model_canonical_name"] == "anthropic/claude-sonnet-4-5"
    assert captured["base_url"] == "http://127.0.0.1:4000"
    assert captured["usage_id"] == "screph-codegen"
    assert captured["timeout"] == 91
    assert captured["num_retries"] == 4
    assert captured["stream"] is True


def test_openhands_backend_build_tools_includes_screph_context_payload(
    monkeypatch,
    tmp_path,
):
    backend = OpenHandsCodegenChatBackend(
        project_json=None,
        output_dir=None,
        settings_manager=_SETTINGS_MANAGER,
    )
    workspace_root = tmp_path

    class _ToolSpec:
        def __init__(self, name, params=None):
            self.name = name
            self.params = dict(params or {})

    primitives = {
        "Tool": _ToolSpec,
        "TaskTrackerTool": type("TaskTrackerTool", (), {"name": "task_tracker"})(),
        "TaskToolSet": type("TaskToolSet", (), {"name": "task_tool_set"})(),
    }

    request = CodegenChatRequest(
        system_prompt="sys",
        user_message="user",
        workspace_root=workspace_root,
        current_folder=str(workspace_root),
        current_file=CodegenCurrentFileContext(
            file_path="main.py",
            uri="file:///main.py",
            language="python",
            exists_on_disk=True,
        ),
        unsaved_buffer=CodegenUnsavedBufferContext(
            document_id="doc-1",
            file_path="main.py",
            dirty=True,
            current_text="print('changed')\n",
            saved_text="print('saved')\n",
        ),
        open_documents=(
            CodegenOpenDocumentContext(
                document_id="doc-1",
                file_path="main.py",
                uri="file:///main.py",
                language="python",
                dirty=True,
                active=True,
                current_text="print('changed')\n",
                saved_text="print('saved')\n",
            ),
        ),
        attachment_contexts=(
            CodegenAttachmentContext(
                path="note.txt",
                name="note.txt",
                workspace_access_path=".screph_openhands/attachments/01_note.txt",
                access_mode="staged_copy",
                preview_text="hello",
            ),
        ),
        preferred_backend="openhands",
    )

    backend._load_screph_context_tool_name = lambda: "screph_context"
    backend._load_screph_native_tool_names = lambda: {
        "workspace": "screph_workspace",
        "search": "screph_search",
        "file": "screph_file",
        "command": "screph_command",
    }
    tool_specs = backend._build_tools(
        primitives=primitives,
        request=request,
        runtime_paths=SimpleNamespace(
            workspace_root=workspace_root,
            attachments_root=workspace_root / ".screph_openhands" / "attachments",
        ),
    )

    assert [tool.name for tool in tool_specs] == [
        "screph_workspace",
        "screph_search",
        "screph_file",
        "screph_context",
        "task_tracker",
        "screph_skills",
    ]
    file_tool = next(tool for tool in tool_specs if tool.name == "screph_file")
    assert file_tool.params["dirty_buffer_guards"] == [
        {
            "workspace_path": "main.py",
            "document_id": "doc-1",
            "staged_snapshot_path": "",
        }
    ]
    screph_tool = next(tool for tool in tool_specs if tool.name == "screph_context")
    assert screph_tool.params["context"]["current_file"]["file_path"] == "main.py"
    assert screph_tool.params["context"]["unsaved_buffer"]["current_text"] == "print('changed')\n"
    assert screph_tool.params["context"]["open_documents"][0]["document_id"] == "doc-1"
    assert (
        screph_tool.params["context"]["attachments"][0]["workspace_access_path"]
        == ".screph_openhands/attachments/01_note.txt"
    )

    opted_in = backend._build_tools(
        primitives=primitives,
        request=CodegenChatRequest(
            system_prompt="sys",
            user_message="user",
            workspace_root=workspace_root,
            tool_policy="full",
            terminal_access_approved=True,
        ),
        runtime_paths=SimpleNamespace(
            workspace_root=workspace_root,
            attachments_root=workspace_root / ".screph_openhands" / "attachments",
        ),
    )
    assert "screph_command" in [tool.name for tool in opted_in]
    assert "task_tool_set" in [tool.name for tool in opted_in]

    backend._openhands_workspace_configuration = lambda: SimpleNamespace(
        mode="remote_shared"
    )
    remote_full = backend._build_tools(
        primitives=primitives,
        request=CodegenChatRequest(
            system_prompt="sys",
            user_message="user",
            workspace_root=workspace_root,
            tool_policy="full",
            terminal_access_approved=True,
        ),
        runtime_paths=SimpleNamespace(
            workspace_root=workspace_root,
            attachments_root=workspace_root / ".screph_openhands" / "attachments",
        ),
    )
    assert "task_tool_set" not in [tool.name for tool in remote_full]
    assert "screph_skills" not in [tool.name for tool in remote_full]
    backend._openhands_workspace_configuration = lambda: SimpleNamespace(mode="local")

    read_only = backend._build_tools(
        primitives=primitives,
        request=CodegenChatRequest(
            system_prompt="sys",
            user_message="user",
            workspace_root=workspace_root,
            tool_policy="read_only",
        ),
        runtime_paths=SimpleNamespace(
            workspace_root=workspace_root,
            attachments_root=workspace_root / ".screph_openhands" / "attachments",
        ),
    )
    read_only_names = [tool.name for tool in read_only]
    assert "screph_file" not in read_only_names
    assert "screph_command" not in read_only_names

    with pytest.raises(
        ValueError,
        match="requires explicit terminal_access_approved",
    ):
        backend._build_tools(
            primitives=primitives,
            request=CodegenChatRequest(
                system_prompt="sys",
                user_message="user",
                workspace_root=workspace_root,
                tool_policy="full",
            ),
            runtime_paths=SimpleNamespace(
                workspace_root=workspace_root,
                attachments_root=(
                    workspace_root / ".screph_openhands" / "attachments"
                ),
            ),
        )

    with pytest.raises(ValueError, match="dirty Monaco buffer"):
        backend._build_tools(
            primitives=primitives,
            request=CodegenChatRequest(
                system_prompt="sys",
                user_message="user",
                workspace_root=workspace_root,
                tool_policy="full",
                terminal_access_approved=True,
                unsaved_buffer=CodegenUnsavedBufferContext(
                    file_path="main.py",
                    dirty=True,
                    current_text="print('dirty')\n",
                ),
            ),
            runtime_paths=SimpleNamespace(
                workspace_root=workspace_root,
                attachments_root=(
                    workspace_root / ".screph_openhands" / "attachments"
                ),
            ),
        )

    project = workspace_root / "project.json"
    project.write_text(
        json.dumps(
            {
                "$schema": (
                    "https://screph.local/schemas/"
                    "screph-project-0.3.0.schema.json"
                ),
                "json_role": "canonical_project",
                "schema_version": "0.3.0",
                "project_info": {
                    "project_id": str(uuid.uuid4()),
                    "name": "OpenHands boundary",
                    "version": "2.0.0",
                    "annotation_timestamp": "2026-07-25T00:00:00Z",
                },
                "artifact_root": "project_artifacts",
                "coordinate_contract": {
                    "space": "screenshot_raw_px",
                    "units": "px",
                    "origin": "top_left",
                },
                "canvas_object_state": {
                    "hidden_ids": {
                        "element": [],
                        "feature": [],
                        "edge": [],
                    },
                    "locked_objects": [],
                },
                "canvas_layer_state": {
                    "layers": [
                        {"id": "base", "visible": True, "opacity": 1.0},
                        {"id": "cv", "visible": True, "opacity": 1.0},
                        {
                            "id": "annotations",
                            "visible": True,
                            "opacity": 1.0,
                        },
                        {
                            "id": "features",
                            "visible": True,
                            "opacity": 1.0,
                        },
                        {
                            "id": "agent",
                            "visible": True,
                            "opacity": 1.0,
                        },
                        {
                            "id": "measurements",
                            "visible": True,
                            "opacity": 1.0,
                        },
                    ]
                },
                "gui_elements": [],
                "image_features": [],
                "markup_groups": [],
                "edges": [],
            }
        ),
        encoding="utf-8",
    )
    control_store = ControlStore(workspace_root / "control.sqlite3")
    preparation = prepare_agent_handoff(
        workspace=workspace_root,
        canonical_project_path=project,
        adapter_profile_id="screph_code",
        objective="Update main.py.",
        control_store=control_store,
    )
    v2_write_policy = preparation.intent.task.to_dict()["write_policy"]
    v2_request = CodegenChatRequest(
        system_prompt="sys",
        user_message="user",
        workspace_root=workspace_root,
        tool_policy="edit",
        project_handoff={
            "schema": "screph.agent_handoff.v2",
            "schema_version": "2.0.0",
            "task": preparation.intent.task.to_dict(),
            "transport": preparation.bundle.transport,
            "transport_path": str(preparation.bundle.transport_path),
        },
        handoff_control_store_path=control_store.path,
    )
    v2_tools = backend._build_tools(
        primitives=primitives,
        request=v2_request,
        runtime_paths=SimpleNamespace(
            workspace_root=workspace_root,
            attachments_root=workspace_root / ".screph_openhands" / "attachments",
        ),
    )

    assert "screph_command" not in [tool.name for tool in v2_tools]
    v2_file_tool = next(tool for tool in v2_tools if tool.name == "screph_file")
    assert v2_file_tool.params["write_policy"] == v2_write_policy

    tampered_task = preparation.intent.task.to_dict()
    tampered_task["write_policy"]["allow"].append(".git/**")
    malformed_request = CodegenChatRequest(
        system_prompt="sys",
        user_message="user",
        workspace_root=workspace_root,
        tool_policy="edit",
        project_handoff={
            "schema": "screph.agent_handoff.v2",
            "schema_version": "2.0.0",
            "task": tampered_task,
            "transport": preparation.bundle.transport,
            "transport_path": str(preparation.bundle.transport_path),
        },
        handoff_control_store_path=control_store.path,
    )
    with pytest.raises(
        InvalidContractError,
        match="mailbox and disk task documents differ",
    ):
        backend._build_tools(
            primitives=primitives,
            request=malformed_request,
            runtime_paths=SimpleNamespace(
                workspace_root=workspace_root,
                attachments_root=(
                    workspace_root / ".screph_openhands" / "attachments"
                ),
            ),
        )

    tampered_task_path = preparation.bundle.task_path
    tampered_transport_path = preparation.bundle.transport_path
    tampered_task["write_policy"]["allow"] = [
        "main.py",
        "src/**",
        "tests/**",
        ".git/**",
    ]
    tampered_task_bytes = (
        json.dumps(
            tampered_task,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        + "\n"
    ).encode("utf-8")
    tampered_task_path.write_bytes(tampered_task_bytes)
    tampered_transport = dict(preparation.bundle.transport)
    tampered_transport["task_sha256_bytes"] = (
        "sha256:" + hashlib.sha256(tampered_task_bytes).hexdigest()
    )
    tampered_transport_path.write_text(
        json.dumps(
            tampered_transport,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
    jointly_tampered_request = CodegenChatRequest(
        system_prompt="sys",
        user_message="user",
        workspace_root=workspace_root,
        project_handoff={
            "schema": "screph.agent_handoff.v2",
            "schema_version": "2.0.0",
            "task": tampered_task,
            "transport": tampered_transport,
            "transport_path": str(tampered_transport_path),
        },
        handoff_control_store_path=control_store.path,
    )
    # Current delivery validation rejects the stale readable projection before
    # reaching the control-plane comparison. The jointly tampered task must fail.
    with pytest.raises(InvalidContractError, match="human-readable document differs"):
        backend._build_tools(
            primitives=primitives,
            request=jointly_tampered_request,
            runtime_paths=SimpleNamespace(
                workspace_root=workspace_root,
                attachments_root=(
                    workspace_root / ".screph_openhands" / "attachments"
                ),
            ),
        )

def test_openhands_backend_context_payload_stages_external_diagnostics_bundle():
    backend = OpenHandsCodegenChatBackend(
        project_json=None,
        output_dir=None,
        settings_manager=_SETTINGS_MANAGER,
    )
    root = _workspace_temp_dir("test_codegen_openhands_diagnostics")
    try:
        workspace_root = root / "workspace"
        workspace_root.mkdir(parents=True, exist_ok=True)
        external_bundle = root / "external_bundle"
        external_bundle.mkdir(parents=True, exist_ok=True)
        (external_bundle / "report.json").write_text('{"ok": true}', encoding="utf-8")
        (external_bundle / "summary.txt").write_text("summary", encoding="utf-8")

        payload = backend._build_screph_context_payload(
            CodegenChatRequest(
                system_prompt="sys",
                user_message="user",
                workspace_root=workspace_root,
                diagnostics_bundle=CodegenDiagnosticsBundleContext(
                    bundle_dir=str(external_bundle),
                    bundle_name="bundle",
                    summary_text="summary",
                    files=("report.json", "summary.txt"),
                ),
                preferred_backend="openhands",
            ),
            SimpleNamespace(
                workspace_root=workspace_root,
                attachments_root=workspace_root / ".screph_openhands" / "attachments",
            ),
        )

        diagnostics = payload["diagnostics_bundle"]
        assert diagnostics["access_mode"] == "staged_copy"
        assert diagnostics["workspace_bundle_dir"].startswith(
            ".screph_openhands/staged/"
        )
        assert diagnostics["workspace_bundle_dir"].endswith(
            "/diagnostics/bundle"
        )
        assert {
            Path(item["workspace_access_path"]).name
            for item in diagnostics["workspace_files"]
        } == {
            "report.json",
            "summary.txt",
        }
        staged_report = next(
            (workspace_root / ".screph_openhands" / "staged").rglob(
                "report.json"
            )
        )
        assert staged_report.read_text(encoding="utf-8") == '{"ok": true}'
    finally:
        shutil.rmtree(root, ignore_errors=True)
