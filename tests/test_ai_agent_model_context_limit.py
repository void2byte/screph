"""Model capacity failures survive the transport and native event boundary."""

from queue import Queue
from types import SimpleNamespace

import pytest

from ai_agent.backends.codex.backend import CodexBackend
from ai_agent.backends.codex.messages import error_answer
from llm.core.chatgpt_runtime import _turn_error
from llm.core.lite_runtime import _map_litellm_exception
from runtime.agent_hosts.codex.errors import CodexError


@pytest.mark.parametrize("info", ["contextWindowExceeded", {"contextWindowExceeded": {}}])
def test_chatgpt_capacity_failure_preserves_typed_code(info):
    error = _turn_error({"codexErrorInfo": info, "message": "private provider data"})
    assert error.code == "context_window_exceeded"
    assert "private provider data" not in str(error)


@pytest.mark.parametrize("typed_exception", [True, False])
def test_litellm_capacity_failure_preserves_typed_code(typed_exception):
    if typed_exception:
        error = type("ContextWindowExceededError", (Exception,), {})("private provider data")
    else:
        error = Exception("private provider data")
        error.code = "context_length_exceeded"
    mapped = _map_litellm_exception(error)
    assert mapped.code == "context_window_exceeded"
    assert "private provider data" not in str(mapped)


@pytest.mark.parametrize("status,code", [("failed", "context_window_exceeded"), ("interrupted", "cancelled")])
def test_native_capacity_failure_survives_terminal_event(status, code):
    events = Queue()
    events.put(("turn/completed", {
        "threadId": "thread-1", "turnId": "turn-1",
        "turn": {"id": "turn-1", "status": status,
                 "error": {"codexErrorInfo": "contextWindowExceeded"}},
    }))
    execution = SimpleNamespace(
        ticket=None, thread_id="thread-1", turn_id="turn-1", paused_seconds=0,
        review_requested=lambda: False,
    )
    with pytest.raises(CodexError) as raised:
        CodexBackend()._collect(
            None, SimpleNamespace(running=True), events, SimpleNamespace(proposals=()),
            None, execution, None, lambda: False, None, None,
        )
    assert raised.value.code == code
    if status == "failed":
        assert "новый чат" in error_answer(code)
