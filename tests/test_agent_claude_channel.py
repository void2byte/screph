"""Claude Code channel negotiation and notifications against a local test endpoint."""

import json
import threading

import pytest

from ai_agent.external import client, discovery
from ai_agent.external.workspace_router import WorkspaceRouter
from tests.test_agent_application_discovery import A, B, screph  # noqa: F401
from tests.test_agent_external_client import StdioClient, wait_until

INBOX = "screph_app_inbox"
CHANNEL = "notifications/claude/channel"
FIRST = {"conversation_id": "k7m2q9", "message_id": "k7m2q9-1"}
SECOND = {"conversation_id": "k7m2q9", "message_id": "k7m2q9-2"}


@pytest.fixture(autouse=True)
def fast_presence(monkeypatch):
    monkeypatch.setattr(client, "SIGNAL_SECONDS", 0.02)
    monkeypatch.setenv("SCREPH_CLAUDE_CHANNEL", "1")


def handshake(agent, name="claude-code"):
    agent.send("initialize", 1, protocolVersion="2025-11-25", clientInfo={"name": name, "version": "2"})
    return agent.answer(1)["result"]


def events(agent):
    return [message for message in agent.messages if message.get("method") == CHANNEL]


def notify_answer(application, responses):
    answer = application.answer

    def handle(handler, request):
        result = answer(handler, request)
        params = request.get("params", {})
        if params.get("name") == INBOX and params.get("arguments") == {"notify": True}:
            return responses()
        return result

    application.answer = handle


def payload(rows):
    return {"content": [{"type": "text", "text": json.dumps({"notifications": rows})}]}


@pytest.mark.parametrize("flag,name", [(None, "claude-code"), ("0", "claude-code"), ("true", "claude-code"),
                                        ("1", "codex-mcp-client"), ("1", "claude-code-fake")])
def test_presence_alone_never_reads_an_inbox(tmp_path, screph, monkeypatch, flag, name):
    if flag is None:
        monkeypatch.delenv("SCREPH_CLAUDE_CHANNEL")
    else:
        monkeypatch.setenv("SCREPH_CLAUDE_CHANNEL", flag)
    app = screph(A)
    agent = StdioClient(discovery.ApplicationRelay(tmp_path))
    try:
        hello = handshake(agent, name)
        assert hello["capabilities"] == {"tools": {"listChanged": True}}
        agent.send("notifications/initialized")
        wait_until(lambda: len(app.signals) >= 3)
        assert not app.named(INBOX) and not events(agent)
    finally:
        agent.close()


def test_notifications_follow_handshake_keep_session_and_send_searchable_text_once(tmp_path, screph):
    app = screph(A)
    rows = [FIRST, FIRST, None, {"conversation_id": "x", "message_id": "x-1"},
            {**FIRST, "message_id": "z7m2q9-1"}, {**FIRST, "message_id": "k7m2q9-1\nsecret"}]
    notify_answer(app, lambda: payload(rows))
    agent = StdioClient(discovery.ApplicationRelay(tmp_path))
    try:
        hello = handshake(agent)
        assert hello["capabilities"] == {"tools": {"listChanged": True}, "experimental": {"claude/channel": {}}}
        assert hello["instructions"] == "Rules of " + A
        wait_until(lambda: len(app.signals) >= 2)
        assert not app.named(INBOX)
        agent.send("notifications/initialized")
        wait_until(lambda: len(app.named(INBOX)) >= 3)
        event, = events(agent)
        assert set(event) == {"jsonrpc", "method", "params"} and event["jsonrpc"] == "2.0"
        assert event["params"]["meta"] == FIRST
        assert INBOX in event["params"]["content"] and FIRST["message_id"] in event["params"]["content"]
        rows.append({**SECOND, "text": "Круглая рамка\nвторая строка", "attachments": "#1 button",
                     "extra": "never sent"})
        wait_until(lambda: len(events(agent)) == 2)
        assert events(agent)[1]["params"]["meta"] == SECOND
        content = events(agent)[1]["params"]["content"]
        assert "Круглая рамка\nвторая строка" in content and "#1 button" in content
        assert "never sent" not in str(agent.messages)
        agent.tool(2, "screph_app_status")
        assert agent.payload(2)["instance_id"] == A
        session = app.named("screph_app_status")[-1].session
        assert session and all(call.session == session and call.arguments == {"notify": True}
                               for call in app.named(INBOX))
    finally:
        agent.close()
    assert app.signals[-1]["kind"] == "bye"


def test_invalid_answers_do_not_repeat_notices_or_stop_presence(screph):
    app = screph(A)
    replies = iter([payload([FIRST]), {"isError": True, **payload([SECOND])}, {"content": []},
                    {"content": [{"type": "text", "text": "invalid"}]}, payload(None), payload([]),
                    {"content": [{"type": "text", "text": "{}"}]}, payload([FIRST, SECOND])])
    notify_answer(app, lambda: next(replies, payload([FIRST, SECOND])))
    agent = StdioClient(client.ScrephClient(app.descriptor))
    try:
        handshake(agent)
        agent.send("notifications/initialized")
        wait_until(lambda: len(app.named(INBOX)) >= 10)
        assert [event["params"]["meta"] for event in events(agent)] == [FIRST, SECOND]
    finally:
        agent.close()


def test_delayed_response_from_another_application_is_dropped(tmp_path, screph):
    old, new = screph(A), screph(B)
    release = old.hold[INBOX] = threading.Event()
    notify_answer(old, lambda: payload([FIRST]))
    notify_answer(new, lambda: payload([SECOND]))
    agent = StdioClient(discovery.ApplicationRelay(tmp_path, instance_id=A))
    try:
        handshake(agent)
        agent.send("notifications/initialized")
        wait_until(lambda: old.named(INBOX))
        agent.tool(2, "screph_app_connect", instance_id=B)
        assert not agent.answer(2)["result"].get("isError")
        release.set()
        wait_until(lambda: len(new.named(INBOX)) >= 2)
        assert [event["params"]["meta"] for event in events(agent)] == [SECOND]
    finally:
        release.set()
        agent.close()


def test_workspace_requires_explicit_routes_and_does_not_offer_channel(tmp_path, monkeypatch):
    router = WorkspaceRouter(tmp_path, tmp_path / "catalog.json")
    monkeypatch.setattr(router, "_catalog", lambda: {"instructions": "Rules", "tools": []})
    agent = StdioClient(router)
    try:
        assert "experimental" not in handshake(agent)["capabilities"]
    finally:
        agent.close()


def test_modern_discovery_and_invalid_initialize_cannot_enable_the_channel(tmp_path, screph):
    app = screph(A)
    agent = StdioClient(discovery.ApplicationRelay(tmp_path))
    try:
        agent.send("server/discover", "discover",
                   _meta={client.CLIENT_INFO_META_KEY: {"name": "claude-code"}})
        assert "experimental" not in agent.answer("discover")["result"].get("capabilities", {})
        agent.send("notifications/initialized")
        wait_until(lambda: len(app.signals) >= 3)
        assert not app.named(INBOX)
        assert client._ClaudeChannel.offer(None, {"params": None}, {"error": {}}) is None
    finally:
        agent.close()
