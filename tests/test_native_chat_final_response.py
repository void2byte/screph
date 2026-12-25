"""Intermediate model messages are activity, not part of the final response."""
from queue import Queue
from types import SimpleNamespace

from ai_agent.backends.codex.backend import CodexBackend
from ide_interaction.codegen.agent_core.codex_backend import CodexCodegenChatBackend


def _events():
    events = Queue()
    for identity, phase, text in (("one", None, "Intermediate answer"),
                                   ("two", "commentary", "Checking work"),
                                   ("three", "final_answer", "Final answer")):
        events.put(("item/completed", {"threadId": "thread", "turnId": "turn", "item": {
            "id": identity, "type": "agentMessage", "phase": phase, "text": text}}))
    events.put(("turn/completed", {"threadId": "thread", "turn": {"id": "turn", "status": "completed"}}))
    return events


def test_native_assistant_returns_only_last_model_answer():
    execution = SimpleNamespace(thread_id="thread", turn_id="turn", ticket=None,
                                paused_seconds=0, review_requested=lambda: False)
    result = CodexBackend()._collect(None, SimpleNamespace(running=True), _events(),
        SimpleNamespace(proposals=()), None, execution, None, lambda: False, None, None)
    assert result["answer"] == "Final answer"


def test_native_code_chat_returns_only_last_model_answer():
    execution = SimpleNamespace(thread_id="thread", turn_id="turn", ticket=None,
                                paused_seconds=0, review_requested=lambda: False, cancelled=lambda: False)
    # Collector does not use backend instance state: exercise the native event path.
    result = CodexCodegenChatBackend._collect(SimpleNamespace(running=True), _events(),
                                             execution, None, None, None, None)
    assert result == "Final answer"
