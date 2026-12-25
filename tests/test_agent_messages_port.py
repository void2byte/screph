"""Windows write to agents through one port and see when each will read the message."""

import time
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QApplication

from ai_agent.conversations.service import ConversationProject, ConversationService
from ai_agent.external import activity as module
from ai_agent.external.activity import CONNECTED_SECONDS, RECENT_CALL_SECONDS, ExternalAgentActivity
from ai_agent.ui.agent_messages import AgentMessages
from runtime.agent_hosts.mcp_server import McpClient

CLAUDE, CODEX = McpClient("claude-code", "1" * 32), McpClient("codex-mcp-client", "2" * 32)


@pytest.fixture
def program(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    activity = ExternalAgentActivity()
    activity.clock = 1000.0
    monkeypatch.setattr(module, "time", type("Clock", (), {"monotonic": staticmethod(lambda: activity.clock)}))
    service = ConversationService(tmp_path, connected=activity.connected)
    service.project = ConversationProject(path="C:/projects/menu/menu.json")
    messages = AgentMessages(service, activity)
    answers = {}
    messages.done.connect(answers.__setitem__)
    messages.refused.connect(answers.__setitem__)

    def until(condition):
        deadline = time.monotonic() + 120
        while not condition():
            assert time.monotonic() < deadline
            app.processEvents()
            time.sleep(0.005)

    def rows():
        messages.refresh()
        until(lambda: not messages._reading)
        return messages.rows

    def answer(ticket):
        assert ticket not in answers  # the window has to know its ticket first
        until(lambda: ticket in answers)
        return answers[ticket]

    yield SimpleNamespace(messages=messages, service=service, activity=activity, rows=rows, answer=answer, until=until)
    service.close()


def test_the_first_message_to_a_connection_begins_its_dialogue(program):
    assert program.rows() == ()
    program.activity.client_signal(CLAUDE, "alive")
    program.activity.record_call("screph_app_status", CODEX)
    codex, claude = program.rows()
    assert (codex.agent, claude.agent, claude.conversation_id) == ("Codex", "Claude Code", "")
    assert not codex.asleep and claude.asleep and "продолжите чат в Claude Code" in claude.hint

    assert "16000 знаков" in program.answer(program.messages.send(claude, "x" * 20_000))
    assert not program.service.conversations()  # a refused message begins nothing
    sent = program.answer(program.messages.send(claude, "Поправь рамку", images=[
        {"data": b"crop", "mime_type": "image/png", "width": 4, "height": 2, "objects": (1,)}]))
    code = sent.recipient.conversation_id
    assert sent.number == 1 and sent.phrase == f"Прочитай в Screph сообщение № 1 диалога {code} и выполни его"
    (event,) = program.service.inbox(CLAUDE)["events"]
    assert event["text"] == "Поправь рамку"
    assert program.service.image(CLAUDE, sent.message_id, 1) == ("image/png", b"crop")
    again = program.answer(program.messages.send(claude, "Ещё одно"))  # the row of the connection is old by now
    assert again.recipient.conversation_id == code
    assert [(row.agent, row.title) for row in program.rows()] == [("Claude Code", "Поправь рамку"), ("Codex", codex.title)]


def test_the_hint_follows_the_agent(program):
    service, activity = program.service, program.activity
    code = service.create(session=CLAUDE.session, agent=CLAUDE.name)
    assert "не на связи, " in program.rows()[0].hint  # not seen since the program started
    activity.record_call("screph_app_status", CLAUDE)
    assert "при следующем обращении" in program.rows()[0].hint
    activity.clock += RECENT_CALL_SECONDS + 1
    activity.client_signal(CLAUDE, "alive")
    assert program.rows()[0].asleep
    message = service.send(code, "Поправь")
    service.inbox(CLAUDE)
    service.open_task(CLAUDE, "t1", message_id=message)
    assert "при следующем обращении" in program.rows()[0].hint  # it thinks for long, its task is open
    activity.clock += CONNECTED_SECONDS + 1
    assert "не на связи с " in program.rows()[0].hint


def test_a_window_reads_a_dialogue_and_commands_it(program):
    messages, service = program.messages, program.service
    written = []
    messages.written.connect(written.append)
    code = service.create(session=CLAUDE.session, agent=CLAUDE.name)
    first, second = service.send(code, "Поправь рамку"), service.send(code, "И ещё одну")
    program.until(lambda: written)
    assert set(written) == {code}

    program.answer(messages.edit(code, second, "И соседнюю"))
    service.inbox(CLAUDE)
    assert "новым сообщением" in program.answer(messages.edit(code, first, "Другую"))
    service.open_task(CLAUDE, "t1", message_id=first)
    service.begin_change("t1")
    service.record_change("t1", "elements.update", "applied")
    asked = service.reply(CLAUDE, key="1", outcome="question", message_id=second, text="Какую?")["reply_id"]
    program.answer(messages.dismiss_question(code, asked))
    state = program.answer(messages.read(code))
    assert (state["title"], state["recipient"].agent) == ("Поправь рамку", "Claude Code")
    assert [row["content"] for row in state["rows"]] == ["Поправь рамку", "И соседнюю", "Какую?"]
    assert state["messages"][first]["changes"] == [("elements.update", "applied")]
    assert not state["messages"][second]["changes"] and not state["questions"][asked]

    ticket = messages.stop(code)
    assert service.change_refusal("t1").code == "agent_stopped"  # before anything is written
    assert program.answer(ticket) == "t1"
    assert program.answer(messages.read(code))["stopped"]
    program.answer(messages.resume(code))
    assert "отозвано" in program.answer(messages.withdraw(code, first))  # the stop has done it
    assert "больше нет" in program.answer(messages.withdraw("nobody", first))
