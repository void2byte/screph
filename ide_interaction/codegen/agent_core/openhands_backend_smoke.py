from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path

from .contracts import (
    CodegenActiveDocument,
    CodegenAttachmentContext,
    CodegenChatHistoryMessage,
    CodegenChatRequest,
    CodegenCurrentFileContext,
    CodegenSelection,
    CodegenUnsavedBufferContext,
)
from .openhands_backend import OpenHandsCodegenChatBackend


class _SmokeSettingsManager:
    """Small explicit host double; smoke code must not use global settings."""

    def __init__(self) -> None:
        self._values = {
            "llm.profiles": {
                "openhands-smoke": {
                    "label": "OpenHands smoke",
                    "kind": "direct",
                    "model": "openai/smoke-model",
                    "enabled": True,
                }
            },
            "llm.roles.codegen.profile_id": "openhands-smoke",
            "llm.roles.codegen.model_id": "openai/smoke-model",
        }

    def get_setting(self, key, default=None, expected_type=None):
        del expected_type
        return self._values.get(str(key), default)

    def set_setting(self, key, value):
        self._values[str(key)] = value
        return True


@dataclass(frozen=True)
class OpenHandsBackendExecuteSmokeResult:
    success: bool
    text: str
    details: str
    runtime_backend: str
    progress_events: tuple[str, ...]
    step_count: int
    conversation_closed: bool
    conversation_paused: bool
    request_context_source: str
    message_preview: str

    def as_dict(self) -> dict[str, object]:
        return asdict(self)


class _SmokeActionEvent:
    def __init__(self, tool_name: str, summary: str):
        self.source = "agent"
        self.tool_name = tool_name
        self.summary = summary


class _SmokeAgentErrorEvent:
    def __init__(self, text: str):
        self.text = text


class _SmokeConversation:
    def __init__(self, callbacks):
        self._callbacks = list(callbacks)
        self.state = type("State", (), {"events": []})()
        self.sent_messages: list[str] = []
        self.closed = False
        self.paused = False

    def send_message(self, text: str) -> None:
        self.sent_messages.append(text)

    def pause(self) -> None:
        self.paused = True

    def run(self) -> None:
        self.state.events.append({"type": "message", "text": "openhands backend smoke ok"})
        for callback in self._callbacks:
            callback(_SmokeActionEvent("screph_command", "screph_command"))

    def close(self) -> None:
        self.closed = True


class _DeterministicSmokeBackend(OpenHandsCodegenChatBackend):
    def __init__(self) -> None:
        super().__init__(
            project_json=None,
            output_dir=None,
            settings_manager=_SmokeSettingsManager(),
        )
        self.last_conversation: _SmokeConversation | None = None

    def _load_runtime_primitives(self) -> dict[str, object]:
        return {
            "ActionEvent": _SmokeActionEvent,
            "AgentErrorEvent": _SmokeAgentErrorEvent,
            "get_agent_final_response": lambda events: "openhands backend smoke ok",
        }

    def _load_codegen_status(self) -> dict[str, object]:
        return {
            "available": True,
            "provider": "offline-smoke",
            "profile_id": "openhands-smoke",
            "profile_label": "OpenHands smoke",
            "model": "openai/smoke-model",
            "model_canonical_name": "openai/smoke-model",
            "timeout_seconds": 30,
            "retry_count": 0,
        }

    def _configure_conversation_security(
        self,
        *,
        conversation,
        primitives,
        request,
    ) -> None:
        del conversation, primitives, request

    @staticmethod
    def _pending_native_confirmation_actions(*, conversation, primitives):
        del conversation, primitives
        return ()

    def _build_runtime_paths(self, request: CodegenChatRequest):
        workspace_root = Path.cwd() / "openhands_backend_smoke"
        staging_root = workspace_root / ".screph_openhands" / "staged"
        staging_root.mkdir(parents=True, exist_ok=True)
        return type(
            "Paths",
            (),
            {
                "workspace_root": workspace_root,
                "staging_root": staging_root,
            },
        )()

    def _runtime_environment(self, runtime_paths):
        class _NullContext:
            def __enter__(self_inner):
                return runtime_paths

            def __exit__(self_inner, exc_type, exc, tb):
                return False

        return _NullContext()

    def _build_llm(self, primitives: dict[str, object], status: dict[str, object]):
        return object()

    def _create_agent(
        self,
        *,
        primitives: dict[str, object],
        llm: object,
        request,
        runtime_paths,
    ):
        return object()

    def _create_conversation(
        self,
        *,
        primitives: dict[str, object],
        agent: object,
        request,
        runtime_paths: object,
        callbacks: list[object],
        token_callbacks: list[object],
    ):
        del request, token_callbacks
        self.last_conversation = _SmokeConversation(callbacks)
        return self.last_conversation


def run_openhands_backend_execute_smoke(
    *,
    cancel_on_event: bool = False,
) -> OpenHandsBackendExecuteSmokeResult:
    backend = _DeterministicSmokeBackend()
    progress_events: list[str] = []

    def should_stop() -> bool:
        # Setup polls this too; the stop must arrive with the conversation's own event.
        conversation = backend.last_conversation
        return cancel_on_event and conversation is not None and bool(conversation.state.events)

    request = CodegenChatRequest(
        system_prompt="system",
        user_message="user",
        mode="agent",
        workspace_root=Path.cwd(),
        current_folder=str(Path.cwd()),
        history_messages=(
            CodegenChatHistoryMessage(role="user", content="older user"),
            CodegenChatHistoryMessage(role="assistant", content="older agent"),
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
    )

    result = backend.execute_chat(
        request=request,
        on_progress=progress_events.append,
        should_stop=should_stop,
    )
    conversation = backend.last_conversation
    preview = ""
    if conversation is not None and conversation.sent_messages:
        preview = str(conversation.sent_messages[0])[:2400]
    steps = result.get("steps") if isinstance(result.get("steps"), list) else []
    return OpenHandsBackendExecuteSmokeResult(
        success=bool(result.get("success")),
        text=str(result.get("text") or ""),
        details=str(result.get("details") or ""),
        runtime_backend=str(result.get("runtime_backend") or ""),
        progress_events=tuple(progress_events),
        step_count=len(steps),
        conversation_closed=bool(getattr(conversation, "closed", False)),
        conversation_paused=bool(getattr(conversation, "paused", False)),
        request_context_source=request.context_source,
        message_preview=preview,
    )
