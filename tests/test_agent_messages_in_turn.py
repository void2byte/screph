"""What the person writes while the Screph agent works reaches each executor inside its turn (ADR-051, section 4)."""

from __future__ import annotations

from dataclasses import replace
import json
from queue import Queue
from types import SimpleNamespace

import pytest

from ai_agent.backends.codex.backend import CodexBackend
from ai_agent.backends.openhands.backend import OpenHandsBackend
from ai_agent.chat.contracts import AgentChatRequest
from ai_agent.chat.llm_handoff import build_llm_handoff_payload
from ai_agent.chat.request_builder import build_workspace_chat_request
from ai_agent.chat.tool_agent import run_tool_agent
from ai_agent.chat.tool_session import ToolExecution
from ai_agent.chat.workspace_store import AgentWorkspaceStore
from ai_agent.conversations.message_log import ANSWERED, DELIVERED, QUEUED, WITHDRAWN, MessageRefused
from ai_agent.conversations.message_queue import MessageQueue
from ai_agent.conversations.store import ConversationStore
from ai_agent.redaction import RedactionPolicy
from llm.core.native_execution import NativeAgentExecution
from runtime.agent_hosts.codex.client import CodexClient
from test_ai_agent_openhands_backend import call, completions, message, session  # noqa: F401
from test_codex_shared_host import host_factory  # noqa: F401


def begin(store, request, text="Первое"):
    """The request as the window sends it, and the queue of its dialogue."""
    queue = MessageQueue(store)
    queue.send(text, metadata={}, late=False)
    batch = queue.next_batch()
    return queue, replace(request, messages=queue.begin(request.request_id, batch.ids))


def write(queue, text):
    return queue.send(text, metadata={}, late=True)["id"]


def states(queue):
    return [mark.state for mark in queue.marks().values()]


def finish(queue, result):
    assert result.status == "completed", result
    queue.answer(role="assistant", content=result.answer, metadata={})


class Model:
    """Answers of the own loop; a step may be a function that acts as the person meanwhile."""

    def __init__(self, *steps):
        self.steps, self.prompts = list(steps), []

    def invoke(self, request, **_):
        self.prompts.append(json.loads(request.user_prompt))
        step = self.steps.pop(0)
        step = step() if callable(step) else step
        reply = {"type": "answer", "tool": "", "arguments": "{}", "answer": step} if isinstance(step, str) else {
            "type": "tool", "tool": step[0], "arguments": json.dumps(step[1]), "answer": ""}
        return SimpleNamespace(text=json.dumps(reply), error_code="", model="fixture", warnings=(), usage={},
                               latency_ms=1, profile_id="p", request_id="r")


def loop(request, model, invoke=lambda name, arguments: ToolExecution({"status": "read"})):
    from llm.core.contracts import LLMInvokeRequest

    dispatcher = SimpleNamespace(invoke=invoke, validate_images=lambda: None, catalog=[
        {"name": name, "title": name, "description": "", "input_schema": {"type": "object"}, "risk": risk}
        for name, risk in (("canvas.read", "read_only"), ("canvas.rename", "medium"))])
    return run_tool_agent(request, llm_runtime=model, handoff=build_llm_handoff_payload(request), dispatcher=dispatcher,
                          invoke_request=LLMInvokeRequest(profile_id="p", model_id="m", feature="agent",
                                                          system_prompt="", user_prompt=""), progress=lambda _text: None)


@pytest.fixture
def own(tmp_path):
    store = AgentWorkspaceStore(sessions_root=tmp_path, session_id="chat", mirror_project_history=False)
    return begin(store, AgentChatRequest("request", "chat", "Первое"))


def test_own_loop_passes_a_message_on_before_the_next_request_to_the_model(own):
    queue, request = own

    def read():
        assert states(queue) == [DELIVERED]  # the model has it and has not answered yet
        return "canvas.read", {}

    def invoke(name, arguments):
        write(queue, "И подпись")
        return ToolExecution({"status": "read"})

    model = Model(read, "Готово")
    finish(queue, loop(request, model, invoke))
    entries = model.prompts[1]["tool_conversation"]
    assert [sorted(entry) for entry in entries] == [["arguments", "result", "tool"], ["user_message"]]
    assert "[Message 2]\nИ подпись" in entries[1]["user_message"]
    assert states(queue) == [ANSWERED, ANSWERED]


def test_own_loop_looks_once_more_before_an_answer_becomes_final(own):
    queue, request = own

    def answer():
        write(queue, "И подпись")
        return "Сделал первое"

    model = Model(answer, "Сделал оба")
    result = loop(request, model)
    finish(queue, result)
    assert result.answer == "Сделал оба" and states(queue) == [ANSWERED, ANSWERED]
    assert model.prompts[1]["tool_conversation"][0] == {"unsent_answer": "Сделал первое"}


def test_own_loop_refuses_a_change_until_the_model_knows_of_the_withdrawal(own):
    from ai_agent.chat.session_worker import _admission

    queue, request = own
    second, calls = write(queue, "И удали рамку"), []
    session = SimpleNamespace(catalog=[{"name": "canvas.read", "risk": "read_only"},
                                       {"name": "canvas.rename", "risk": "medium"}])
    admit = _admission(session, request)

    def invoke(name, arguments):
        admit(name)
        calls.append(name)
        return ToolExecution({"status": "applied"})

    def changed_mind():
        queue.withdraw(second)
        return "canvas.rename", {}

    model = Model(changed_mind, lambda: ("canvas.read", {}), lambda: ("canvas.rename", {}), "Готово")
    finish(queue, loop(request, model, invoke))
    refused, told = model.prompts[1]["tool_conversation"][-2:]
    assert refused["result"]["error_code"] == "agent.message_withdrawn"
    assert "withdrew message 2" in told["user_message"]
    assert calls == ["canvas.read", "canvas.rename"] and states(queue) == [ANSWERED, WITHDRAWN]


def test_a_failed_step_of_the_own_loop_leaves_the_message_without_an_answer(own):
    queue, request = own
    model = SimpleNamespace(invoke=lambda *_args, **_kwargs: SimpleNamespace(
        text="", error_code="provider_down", model="fixture", warnings=(), usage={}))
    assert loop(request, model).status == "failed"
    queue.fail("failed")
    assert states(queue) == [DELIVERED] and queue.waiting == 1


@pytest.fixture
def codex(host_factory, tmp_path, monkeypatch):  # noqa: F811
    import ai_agent.backends.codex.backend as backend
    import llm.core.chatgpt as accounts
    from runtime.agent_hosts.codex.account_profile import AccountProfile
    from runtime.agent_skills import SkillLibrary

    monkeypatch.setattr(SkillLibrary, "_profile", lambda self: AccountProfile(tmp_path / "skill-home"))
    monkeypatch.setattr(SkillLibrary, "_catalog", lambda *args, **kwargs: ([], [], [], "codex"))
    host, home = host_factory[0](), tmp_path / "native"
    (home / "work").mkdir(parents=True)
    model = SimpleNamespace(id="fixture", default=True, modalities=("text",))
    account = SimpleNamespace(home=home, executable="fixture", inherit_user_config=False, require_account=lambda **_:
                              SimpleNamespace(email="fixture@example.invalid", models=(model,)))
    monkeypatch.setattr(accounts, "get_chatgpt_service", lambda _: account)
    monkeypatch.setattr(backend, "connect", lambda **kwargs: CodexClient(host, kwargs["role"]))
    store = AgentWorkspaceStore(sessions_root=tmp_path / "sessions", mirror_project_history=False)
    ConversationStore(store).select("codex", "fixture")

    def run(task, person):
        request = build_workspace_chat_request(store, text=task, invocation_context={}, context_snapshot={})
        queue, request = begin(store, request, task)
        bind = NativeAgentExecution.bind_turn

        def bound(execution, turn):
            bind(execution, turn)
            person(queue)

        monkeypatch.setattr(NativeAgentExecution, "bind_turn", bound)
        runtime = SimpleNamespace(settings_manager=SimpleNamespace(get_setting=lambda _key, default=None, **_: default))
        result = CodexBackend().run(request, runtime=runtime)
        sent = [row for row in host.rpc.request("fixture/inspect")["requests"] if row["method"] == "turn/steer"]
        return queue, result, [row["params"] for row in sent]

    return run


def test_codex_gets_a_message_into_the_running_turn(codex):
    queue, result, sent = codex("wait for a message", lambda queue: write(queue, "И подпись"))
    finish(queue, result)
    assert set(sent[0]) == {"threadId", "expectedTurnId", "input"}
    assert sent[0]["expectedTurnId"] == result.metadata["native_turn_id"]
    assert "[Message 2]\nИ подпись" in sent[0]["input"][0]["text"]
    assert result.answer.startswith("Answer to: ") and states(queue) == [ANSWERED, ANSWERED]


def test_a_codex_turn_that_has_just_ended_returns_the_message_to_the_queue(codex):
    queue, result, sent = codex("Explain", lambda queue: write(queue, "И подпись"))
    finish(queue, result)
    assert len(sent) == 1 and result.answer == "Native answer"
    assert states(queue) == [ANSWERED, DELIVERED] and queue.next_batch().text == "И подпись"


class Turn:
    """The events of a Codex turn; ``steered`` follow the text which the person adds to it."""

    running = True

    def __init__(self, turn, *steered):
        self.turn, self.steered, self.events = turn, steered, Queue()
        self.add("turn/started", turn={"id": "u"})

    def add(self, method, **payload):
        self.events.put((method, {"threadId": "t", "turnId": "u", **payload}))

    def request(self, _method, params, **_):
        for step in self.steered:
            if callable(step):
                step()
            else:
                self.add("item/completed", item={**step, "content": params["input"]})
        self.add("turn/completed", turn={"id": "u", "status": "completed"})

    def run(self):
        execution = SimpleNamespace(thread_id="t", turn_id="u", ticket=None, paused_seconds=0,
                                    review_requested=lambda: False, should_stop=None)
        return CodexBackend()._collect(
            SimpleNamespace(messages=self.turn), self, self.events, SimpleNamespace(proposals=(), policy=RedactionPolicy()),
            None, execution, "fixture", lambda: False, None, None)


OLD = {"id": "a", "type": "agentMessage", "text": "Ответ на первое"}
ADDED, NEW = {"id": "b", "type": "userMessage"}, {"id": "c", "type": "agentMessage", "text": "Ответ на оба"}


@pytest.mark.parametrize("steered, answer, left", [
    ((OLD,), "Ответ на первое", 1), ((OLD, ADDED), "Ответ на первое", 1), ((OLD, ADDED, NEW), "Ответ на оба", 0)])
def test_codex_answers_only_what_its_model_has_read(tmp_path, steered, answer, left):
    queue, turn = codex_turn(tmp_path)
    write(queue, "И подпись")
    result = Turn(turn, *steered).run()
    queue.answer(role="assistant", content=result["answer"], metadata={})
    assert result["answer"] == answer and queue.waiting == left


def test_codex_changes_nothing_until_its_model_has_read_of_the_withdrawal(tmp_path):
    queue, turn = codex_turn(tmp_path)
    second = write(queue, "И удали рамку")
    turn.take(RedactionPolicy())
    turn.accepted()
    queue.withdraw(second)
    refused = []

    def change():
        try:
            turn.admit()
        except MessageRefused as refusal:
            refused.append(refusal.code)
        else:
            refused.append("")
    Turn(turn, change, ADDED).run()
    change()
    assert refused == ["message_withdrawn", ""]


def codex_turn(tmp_path):
    queue = MessageQueue(AgentWorkspaceStore(sessions_root=tmp_path, session_id="chat", mirror_project_history=False))
    queue.send("Первое", metadata={})
    turn = queue.begin("task", queue.next_batch().ids)
    turn.accepted()
    return queue, turn


def test_openhands_gets_a_message_between_its_steps(session, completions):  # noqa: F811
    calls, replies = completions
    queue, request = begin(session.store, session.request, "Inspect the canvas")

    def read(name, arguments):
        write(queue, "И подпись")
        return ToolExecution({"status": "read", "value": "state"})

    dispatcher = SimpleNamespace(catalog=[{"name": "canvas.read", "input_schema": {"type": "object"}}], invoke=read)

    def late_answer():
        write(queue, "И цвет")
        return message("Сделал два")

    replies.extend([call(("screph_call", {"name": "canvas.read", "arguments": {}})), late_answer, message("Сделал всё")])
    result = OpenHandsBackend().run(request, runtime=session.runtime, tool_dispatcher=dispatcher)
    finish(queue, result)
    assert result.answer == "Сделал всё" and not replies
    second, third = (json.dumps([m.model_dump() for m in row["messages"]], ensure_ascii=False) for row in calls[1:])
    assert "И подпись" in second and "И цвет" not in second and "И цвет" in third
    assert states(queue) == [ANSWERED] * 3


def test_openhands_keeps_what_was_written_after_its_proposal(session, completions):  # noqa: F811
    _calls, replies = completions
    queue, request = begin(session.store, session.request, "Inspect the canvas")

    def prepare(name, arguments):
        write(queue, "И подпись")
        return ToolExecution({"message": "Review", "status": "preview"}, proposed_actions=({"action_id": "one"},))

    dispatcher = SimpleNamespace(catalog=[{"name": "canvas.rename", "input_schema": {"type": "object"}}], invoke=prepare)
    replies.append(call(("screph_call", {"name": "canvas.rename", "arguments": {}})))
    result = OpenHandsBackend().run(request, runtime=session.runtime, tool_dispatcher=dispatcher)
    assert result.status == "awaiting_confirmation" and states(queue)[1] == QUEUED
