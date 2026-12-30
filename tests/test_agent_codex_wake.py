"""Native queue admission and privacy at the transport boundary."""
from base64 import b64decode
from pathlib import Path
from unittest.mock import Mock

import pytest

from ai_agent.conversations.service import MessageImage
from ai_agent.external.codex_wake import _queue
from runtime.agent_hosts.codex.errors import CodexError
from tests.test_agent_message_tools import service, send, CLAUDE, frames


def test_searchable_copy_with_bounded_pictures(service, frames):
    frames.frames["2"] = "object"
    small = MessageImage(b"small", "image/png", 16, 16)
    huge = MessageImage(b"big", "image/png", 1920, 1080)
    large = MessageImage(b"x" * 140000, "image/png", 64, 64)
    msg = send(service, "Проверь рамку", objects=frames.sent("2"), images=[small, huge, large])
    code = msg.split("-")[0]
    channel, = service.notifications(CLAUDE.session)
    assert "pictures" not in channel and "file" not in channel and "target" not in channel
    copy, = service.notifications(CLAUDE.session, code, message_id=msg)
    assert copy["text"] == "Проверь рамку"
    assert "#1 " in copy["attachments"] and "1920×1080" in copy["attachments"]
    encoded, = copy["pictures"]
    assert encoded.startswith("data:image/png;base64,") and b64decode(encoded.split(",")[1]) == b"small"
    assert service.pending(CLAUDE)["new"] == 1


@pytest.mark.parametrize("daemon", [True, False])
def test_native_queue_uses_exact_thread_and_no_user_text_in_process_arguments(daemon, tmp_path, monkeypatch):
    proxy, local = Mock(), Mock()
    target = proxy if daemon else local
    if not daemon:
        proxy.request.side_effect = CodexError("not running")
    target.request.side_effect = lambda method, params, **kw: {"queuedSubmission": params}
    make = Mock(side_effect=[proxy, local])
    monkeypatch.setattr("runtime.agent_hosts.codex.rpc.CodexRpcClient", make)
    monkeypatch.setattr("runtime.agent_hosts.chats.codex_executable", lambda _: Path("codex"))
    monkeypatch.setattr("runtime.agent_hosts.codex.account_profile.existing_account_home", lambda: tmp_path)
    _queue(None, "thread-id", "проверка переписки", ["data:image/png;base64,AAAA"])
    assert "проверка переписки" not in repr(make.call_args_list)
    assert proxy.close.called and (daemon or local.close.called)
    methods = [arg.args[0] for arg in target.request.call_args_list]
    assert methods == ["initialize"] + (["thread/resume"] if daemon else []) + ["thread/queue/add"]
    data = target.request.call_args.args[1]
    assert data["threadId"] == "thread-id" and data["input"] == [
        {"type": "text", "text": "проверка переписки"}, {"type": "image", "url": "data:image/png;base64,AAAA"}]
    assert data["clientUserMessageId"]


def test_queue_unknown_effect_is_never_retried(tmp_path, monkeypatch):
    proxy = Mock()
    proxy.request.side_effect = [{}, {}, CodexError("lost reply")]
    make = Mock(return_value=proxy)
    monkeypatch.setattr("runtime.agent_hosts.codex.rpc.CodexRpcClient", make)
    monkeypatch.setattr("runtime.agent_hosts.chats.codex_executable", lambda _: Path("codex"))
    monkeypatch.setattr("runtime.agent_hosts.codex.account_profile.existing_account_home", lambda: tmp_path)
    with pytest.raises(CodexError):
        _queue(None, "thread-id", "request", [])
    assert make.call_count == 1 and proxy.close.called


def test_new_dialogue_uses_only_the_selected_session_and_originating_instance(service, monkeypatch):
    from ai_agent.external import codex_wake
    from ai_agent.conversations.service import ConversationService
    from runtime.agent_hosts.mcp_server import McpClient

    peer = ConversationService(service.root, connected=lambda session: True)
    peer.project = service.project
    first = McpClient("codex", "b"*32, codex_thread="6091d818-f545-431f-9d98-7753df85a208")
    second = McpClient("codex", "c"*32, codex_thread="56be1474-31aa-40df-a333-77db8d07d2d3")
    sent = []
    monkeypatch.setattr(codex_wake, "_queue", lambda settings, thread, notice, pictures: sent.append(thread))
    router = codex_wake.CodexWake(service, "app", lambda: "", None)
    try:
        for client in (first, second):
            router.observe("screph_app_inspect_document", {}, client, {"dirty": False})
        code = service.create(session=first.session, agent="codex")
        msg = service.send(code, "from selected session")
        router._worker.submit(lambda: None).result(5)
        assert sent == [first.codex_thread]
        assert service.notifications(first.session)[0]["message_id"] == msg
        assert peer.notifications(first.session) == []
        assert peer.pending(first)["new"] == 1
        service.withdraw(code, msg)
        assert msg not in service._submitted_here
    finally:
        router.close()
        peer.close()
