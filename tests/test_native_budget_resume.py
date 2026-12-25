"""Inference-free checks for bounded native budget review and continuation."""

from __future__ import annotations

import queue
import threading

import pytest

from llm.core.native_execution import NativeAgentExecution
from runtime.agent_hosts.codex.errors import CodexError
from runtime.agent_hosts.mcp_server import AuthenticatedLoopbackMcpServer, McpLeaseClosed


class _Ticket:
    def __init__(self, order, *, proceed=True):
        self.order = order
        self.proceed = proceed
        self.pending = True
        self.usage_rows = []

    def review_requested(self):
        return self.pending

    def suspend_for_review(self):
        self.order.append("suspend")

    def wait_for_review(self, cancel_requested=None):
        self.order.append("wait")
        self.pending = False
        return self.proceed

    def resume_after_review(self):
        self.order.append("resume")

    def cancelled(self):
        return False

    def mark_dispatched(self):
        pass

    def usage(self, value):
        self.usage_rows.append(dict(value))

    def delta(self, _text):
        pass


class _Client:
    running = True

    def __init__(self, order, events, *, terminal="interrupted"):
        self.order = order
        self.events = events
        self.terminal = terminal
        self.requests = []

    def request(self, method, params, **_kwargs):
        self.requests.append((method, dict(params)))
        self.order.append(method)
        if method == "turn/interrupt":
            self.events.put(("turn/completed", {
                "threadId": params["threadId"],
                "turn": {"id": params["turnId"], "status": self.terminal},
            }))
            self.order.append("interrupt_ack")
            return {}
        assert method == "turn/start"
        return {"turn": {"id": "turn-2", "status": "inProgress"}}


def _execution(ticket):
    execution = NativeAgentExecution(lambda: False, ticket=ticket)
    execution.thread_id = "thread-1"
    execution.dispatch()
    execution.bind_turn("turn-1")
    return execution


def _usage(turn, total, input_tokens, output_tokens, *, last=None):
    payload = {
        "threadId": "thread-1", "turnId": turn,
        "tokenUsage": {"total": {
            "totalTokens": total, "inputTokens": input_tokens,
            "outputTokens": output_tokens,
        }},
    }
    if last is not None:
        payload["tokenUsage"]["last"] = {
            "totalTokens": last[0], "inputTokens": last[1],
            "outputTokens": last[2],
        }
    return payload


def test_review_confirms_exact_interrupt_before_wait_and_continues_same_thread():
    order = []
    ticket = _Ticket(order)
    events = queue.Queue()
    client = _Client(order, events)
    execution = _execution(ticket)

    review = execution.pause_for_review(
        client, events,
        suspend_tools=lambda _timeout: order.append("tools_suspended") or True,
        resume_tools=lambda: order.append("tools_resumed"),
    )
    assert review.continue_required is True
    assert order == ["turn/interrupt", "interrupt_ack", "tools_suspended",
                     "suspend", "wait", "tools_resumed", "resume"]

    execution.start_continuation(client, model="fixture-model")
    method, params = client.requests[-1]
    assert method == "turn/start"
    assert params["threadId"] == "thread-1"
    assert params["model"] == "fixture-model"
    assert "Continue the unfinished task" in params["input"][0]["text"]
    assert execution.turn_id == "turn-2"


def test_continuation_reports_cumulative_usage_and_ignores_late_old_turn_usage():
    ticket = _Ticket([])
    events = queue.Queue()
    client = _Client(ticket.order, events)
    execution = _execution(ticket)
    execution.observe("thread/tokenUsage/updated", _usage("turn-1", 120, 100, 20))

    execution.pause_for_review(client, events)
    execution.start_continuation(client, model="fixture-model")
    execution.observe("thread/tokenUsage/updated", _usage("turn-1", 130, 108, 22))
    execution.observe("thread/tokenUsage/updated", _usage(
        "turn-2", 175, 148, 27, last=(45, 40, 5)))

    assert execution.latest_usage["total_tokens"] == 175
    assert execution.latest_usage["prompt_tokens"] == 148
    assert execution.latest_usage["completion_tokens"] == 27
    assert ticket.usage_rows[-1] == {
        "inputTokens": 148, "outputTokens": 27, "totalTokens": 175,
    }


def test_commit_serializes_late_reader_thread_usage_without_double_counting():
    ticket = _Ticket([])
    execution = _execution(ticket)
    execution.observe("thread/tokenUsage/updated", _usage("turn-1", 120, 100, 20))
    ticket.usage_rows.clear()
    commit_entered = threading.Event()
    allow_commit = threading.Event()

    class _PausingTotals(dict):
        paused = False

        def __setitem__(self, key, value):
            super().__setitem__(key, value)
            if not self.paused:
                self.paused = True
                commit_entered.set()
                assert allow_commit.wait(2)

    execution._committed_usage = _PausingTotals(execution._committed_usage)
    commit = threading.Thread(target=execution._commit_current_turn_usage)
    commit.start()
    assert commit_entered.wait(1)
    observed = threading.Event()

    def late_usage():
        execution.observe("thread/tokenUsage/updated", _usage("turn-1", 130, 108, 22))
        observed.set()

    reader = threading.Thread(target=late_usage)
    reader.start()
    assert not observed.wait(0.05)
    allow_commit.set()
    commit.join(1)
    reader.join(1)

    assert observed.is_set()
    assert execution.latest_usage["total_tokens"] == 130
    assert ticket.usage_rows == [{
        "inputTokens": 108, "outputTokens": 22, "totalTokens": 130,
    }]


def test_first_valid_late_usage_replaces_incomplete_committed_snapshot():
    ticket = _Ticket([])
    execution = _execution(ticket)
    execution.usage.has_history = True
    incomplete = _usage("turn-1", 120, 100, 20)
    execution.observe("thread/tokenUsage/updated", incomplete)
    assert execution.latest_usage["usage_complete"] is False
    execution._commit_current_turn_usage()

    execution.observe("thread/tokenUsage/updated", _usage(
        "turn-1", 120, 100, 20, last=(120, 100, 20)))

    assert execution.latest_usage["total_tokens"] == 120
    assert ticket.usage_rows[-1] == {
        "inputTokens": 100, "outputTokens": 20, "totalTokens": 120,
    }


def test_stop_decision_returns_budget_error_without_starting_continuation():
    order = []
    ticket = _Ticket(order, proceed=False)
    events = queue.Queue()
    client = _Client(order, events)
    execution = _execution(ticket)

    with pytest.raises(CodexError) as caught:
        execution.pause_for_review(client, events)

    assert caught.value.code == "budget_exceeded"
    assert [method for method, _params in client.requests] == ["turn/interrupt"]
    assert "resume" not in order


def test_review_never_becomes_quiescent_when_tool_drain_is_unconfirmed():
    order = []
    ticket = _Ticket(order)
    events = queue.Queue()
    client = _Client(order, events)
    execution = _execution(ticket)

    with pytest.raises(CodexError) as caught:
        execution.pause_for_review(
            client, events, suspend_tools=lambda _timeout: False)

    assert caught.value.code == "stop_unconfirmed"
    assert "suspend" not in order and "wait" not in order


def test_naturally_completed_turn_waits_for_decision_without_continuation():
    order = []
    ticket = _Ticket(order)
    events = queue.Queue()
    client = _Client(order, events, terminal="completed")
    execution = _execution(ticket)

    review = execution.pause_for_review(client, events)

    assert review.terminal_status == "completed"
    assert review.continue_required is False
    assert [method for method, _params in client.requests] == ["turn/interrupt"]


def test_mcp_lease_suspend_rejects_new_callbacks_drains_and_resumes():
    server = object.__new__(AuthenticatedLoopbackMcpServer)
    server._state = threading.Condition(threading.RLock())
    server._closed = server._closing = server._close_complete = False
    server._suspended = False
    server._active_callbacks = 0
    admitted = threading.Event()
    release = threading.Event()

    def active_callback():
        server._begin_callback()
        admitted.set()
        release.wait(2)
        server._end_callback()

    worker = threading.Thread(target=active_callback)
    worker.start()
    assert admitted.wait(1)
    assert server.suspend(0.01) is False
    with pytest.raises(McpLeaseClosed):
        server._begin_callback()
    release.set()
    worker.join(1)
    assert server.suspend(1) is True

    server.resume()
    server._begin_callback()
    server._end_callback()
