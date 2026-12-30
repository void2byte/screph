"""What a connected agent sees of the messages: tools, pictures, live objects, refusals and the mark."""

from __future__ import annotations

from base64 import b64decode
import json
from pathlib import Path
import re

import pytest

from ai_agent.conversations import message_log, service as service_module
from ai_agent.conversations.service import ConversationProject, ConversationService, MessageImage
from ai_agent.external import message_tools
from ai_agent.external.message_tools import (
    INBOX, MAX_PICTURE_BYTES, REPLY, RESOLVE, MessageTools, _REFUSALS, message_catalog, with_mark)
from ai_agent.external.refusals import ControlRefusal, explanation
from runtime.agent_hosts.mcp_server import McpCall, McpClient, McpToolResult
from ui_common.context_picker.contracts import TargetRef
from ui_common.context_picker.objects import ObjectFacts, ObjectOwners, message_object, object_address

CLAUDE = McpClient("claude-code", "a" * 32)
OTHER = McpClient("claude-code", "b" * 32)


def frame_target(native):
    return TargetRef("domain", "selector", json.dumps(["menu", "element", native], separators=(",", ":")),
                     project_id="menu")


class Frames:
    """The owner of the objects: frames of an open project by their key."""

    def __init__(self):
        self.frames, self.calls, self.visited = {}, 0, []

    def project_id(self):
        return "menu"

    def find(self, reference):
        return None

    def read(self, targets):
        self.calls += 1
        self.visited.extend(targets)
        names = [self.frames.get(json.loads(item.key)[2]) for item in targets]
        return [name and ObjectFacts("frame", f"Рамка «{name}»", {"name": name}) for name in names]

    def sent(self, *natives):
        return [message_object(frame_target(native), facts)
                for native, facts in zip(natives, self.read([frame_target(native) for native in natives]))]


@pytest.fixture
def frames(monkeypatch):
    owner, owners = Frames(), ObjectOwners()
    owners.register("selector", owner)
    monkeypatch.setattr(message_tools, "object_owners", lambda: owners)
    return owner


@pytest.fixture
def service(tmp_path):
    service = ConversationService(tmp_path, connected=lambda session: True)
    service.project = ConversationProject(path="C:/projects/menu/menu.json")
    return service


@pytest.fixture
def call(service):
    tools = MessageTools(service, lambda function: function())
    return lambda name, client=CLAUDE, **arguments: tools.call(name, arguments, McpCall(client))


def send(service, text="Поправь рамку", client=CLAUDE, **attached):
    code = next((row["conversation_id"] for row in service.conversations() if row["client_session"] == client.session),
                None) or service.create(session=client.session, agent=client.name)
    return service.send(code, text, **attached)


def refused(call, *args, **kwargs):
    with pytest.raises(ControlRefusal) as caught:
        call(*args, **kwargs)
    assert caught.value.details["message"] and caught.value.details["next"]
    return str(caught.value), caught.value.details


def picture(size=100, *objects):
    return MessageImage(b"\x89" * size, "image/jpeg", 640, 480, objects=objects)


def test_pictures_come_with_the_message_and_the_rest_by_number(service, call):
    message = send(service, images=[picture(10, 1), picture(MAX_PICTURE_BYTES, 2), *[picture(20)] * 4])
    answer = call(INBOX)
    assert isinstance(answer, McpToolResult)
    (event,) = json.loads(answer.content[0]["text"])["events"]
    assert [image["attached"] for image in event["images"]] == [True, False, True, True, True, False]
    assert "file" not in event["images"][0]
    names = [item["text"] for item in answer.content[1:] if item["type"] == "text"]
    assert names[0] == f"Picture 1 of message {message}, objects 1:" and len(names) == 4
    assert [len(b64decode(item["data"])) for item in answer.content if item["type"] == "image"] == [10, 20, 20, 20]

    large = call(RESOLVE, message_id=message, images=[2, 6])  # the first one however large it is
    assert [len(b64decode(item["data"])) for item in large.content if item["type"] == "image"] == [MAX_PICTURE_BYTES]
    assert json.loads(large.content[0]["text"])["objects"] == []
    assert refused(call, RESOLVE, message_id=message, images=[7])[0] == "agent.control.image_unknown"


def test_a_lost_picture_does_not_lose_the_message(service, call, tmp_path):
    send(service, images=[picture()])
    for path in tmp_path.rglob("message_*.jpg"):
        path.unlink()
    (event,) = call(INBOX)["events"]
    assert event["text"] == "Поправь рамку" and event["images"][0]["attached"] is False


def test_an_answer_is_saved_even_when_the_message_is_withdrawn(service, call):
    message = send(service)
    call(INBOX)
    assert call(REPLY, idempotency_key="1", outcome="working", message_id=message)["message_state"] == "received"
    service.withdraw(message.partition("-")[0], message)
    said = dict(idempotency_key="2", outcome="done", message_id=message, text="Готово")
    code, details = refused(call, REPLY, **said)
    assert code == "agent.control.message_withdrawn"
    assert refused(call, REPLY, **said)[1]["reply_id"] == details["reply_id"]
    rows = service.state(message.partition("-")[0])["rows"]
    assert [row["content"] for row in rows if row["id"] == details["reply_id"]] == ["Готово"]


def test_an_answer_names_only_real_addresses(service, call, frames):
    frames.frames = {"a": "Вход"}
    address = object_address(frame_target("a"))
    said = dict(outcome="done", text="Вот она")
    assert refused(call, REPLY, idempotency_key="1", objects=[{"address": "frame 3", "label": "Рамка"}],
                   **said)[0] == "agent.control.object_address_invalid"
    answer = call(REPLY, idempotency_key="1", objects=[{"address": address, "label": "Рамка"}], **said)
    assert answer["status"] == "completed" and answer["reply_id"].startswith(answer["conversation_id"])


def test_result_references_are_checked_before_saving_the_reply(service, call, frames):
    frames.frames = {"a": "Вход"}
    mid = send(service, objects=[{"number": 1, **frames.sent("a")[0]}])
    address = call(INBOX)["events"][0]["objects"][0]["address"]
    args = dict(outcome="done", text="Готово", idempotency_key="same", message_id=mid)
    for bad, code in ((7, "object_unknown"), ("7", "object_address_invalid"), ("x", "object_address_invalid")):
        assert refused(call, REPLY, results=[{"object": bad, "status": "done"}], **args)[0] == "agent.control." + code
    assert call(INBOX)["events"][0]["message_id"] == mid
    args["results"] = [{"object": ref, "status": "done"} for ref in (1, address)]
    saved = call(REPLY, **args)
    assert call(REPLY, **args) == saved


def test_objects_are_read_as_they_are_now(service, call, frames):
    frames.frames = {"a": "Вход", "b": "Выход"}
    objects = [{"number": number, **row} for number, row in enumerate(frames.sent("a", "b"), 1)]
    message = send(service, objects=objects)
    assert "target" not in json.dumps(call(INBOX))
    frames.frames = {"a": "Вход 2"}
    answer = call(RESOLVE, message_id=message)
    assert [(row["number"], row["state"]) for row in answer["objects"]] == [(1, "changed"), (2, "deleted")]
    assert answer["objects"][0]["facts"] == {"name": "Вход 2"} and "target" not in json.dumps(answer)
    assert [row["number"] for row in call(RESOLVE, message_id=message, objects=[2])["objects"]] == [2]
    code, details = refused(call, RESOLVE, message_id=message, objects=[2, 5])
    assert (code, details["numbers"]) == ("agent.control.object_unknown", [5])
    assert refused(call, RESOLVE)[0] == "agent.control.resolve_subject_required"


def test_a_large_set_is_read_in_parts_and_nothing_is_missing(service, call, frames):
    natives = [f"frame-{number}" for number in range(300)]
    frames.frames = {native: native * 20 for native in natives} | {"last": "Последняя" * 100}
    members, (last,) = frames.sent(*natives), frames.sent("last")
    message = send(service, objects=[
        {"number": 1, "kind": "set", "label": "Набор", "count": 300, "members": members}, {"number": 2, **last}])
    call(INBOX)
    first = call(RESOLVE, message_id=message)
    assert first["objects_left"] == [2] and "first_member" in first["next"]
    names, member, frames.calls = [], 1, 0
    frames.visited.clear()
    while member:
        packet = call(RESOLVE, message_id=message, objects=[1], first_member=member)
        (row,) = packet["objects"]
        assert row["state"] == "same" and len(json.dumps(packet, ensure_ascii=False)) <= 24_000
        names += [item["facts"]["name"] for item in row["members"]]
        member = row.get("next_member")
    assert names == [native * 20 for native in natives]
    assert len(frames.visited) == 300
    assert frames.calls < 20  # one read of the owner for an answer, not one for an object
    frames.frames[natives[-1]] = "Updated after the first page"
    last = call(RESOLVE, message_id=message, objects=[1], first_member=300)["objects"][0]
    assert last["state"] == "changed" and last["members"][0]["facts"]["name"] == frames.frames[natives[-1]]


def test_long_question_and_original_are_recoverable_without_duplicating_them(service, call):
    mid = send(service, "Ц" * 12000)
    call(INBOX)
    question = call(REPLY, message_id=mid, outcome="question", idempotency_key="q", text="Ы" * 12000)
    answer = service.send(question["conversation_id"], "Я" * 12000, answers=question["reply_id"])
    packet = call(INBOX)
    assert len(json.dumps(packet, ensure_ascii=False)) <= 24000
    event, = packet["events"]
    assert event["message_id"] == answer and event["text"] == "Я" * 12000
    for key, symbol in (("message_ref", "Ц"), ("question_ref", "Ы")):
        ref = event["reply_to"][key]
        assert call(RESOLVE, read_ref=ref)["text"] == symbol * 12000
        assert "conversation_in_use" in refused(call, RESOLVE, client=OTHER, read_ref=ref)[0]


def test_a_long_escaped_message_is_delivered_once_and_read_to_the_end(service, call):
    text = 'Я\n"\t' * 4000
    mid = send(service, text)
    ref = {"id": mid, "field": "text", "offset": 0}
    assert "message_unknown" in refused(call, RESOLVE, read_ref=ref)[0]
    packet = call(INBOX)
    assert len(json.dumps(packet, ensure_ascii=False)) <= 24000
    event, = packet["events"]
    result, ref = event["text"], event["text_ref"]
    while ref:
        page = call(RESOLVE, read_ref=ref)
        assert len(json.dumps(page, ensure_ascii=False)) <= 24000
        result += page["text"]
        ref = page.get("next_ref")
    assert result == text and not call(INBOX, cursor=packet["cursor"])["events"]
    service.project = ConversationProject(path="C:/other/project.json")
    assert "conversation_unknown" in refused(call, RESOLVE, read_ref=event["text_ref"])[0]


def test_objects_by_address(call, frames):
    frames.frames = {"a": "Вход"}
    addresses = [object_address(frame_target("a")), object_address(frame_target("gone")), "screph://object/1"]
    rows = call(RESOLVE, addresses=addresses)["objects"]
    assert [(row["address"], row["state"]) for row in rows] == list(zip(addresses, ("same", "deleted", "unavailable")))
    assert rows[0]["label"] == "Рамка «Вход»"


def test_the_answer_says_what_to_do_next(service, call):
    message = send(service)
    code = message.partition("-")[0]
    answer = call(INBOX)
    assert "outcome=working" in answer["next"]
    service.withdraw(code, message)
    withdrawn = call(INBOX, cursor=answer["cursor"])
    assert "withdrawn" in withdrawn["next"] and "outcome=working" not in withdrawn["next"]
    service.stop(code)
    assert "Continue" in call(INBOX, cursor=withdrawn["cursor"])["next"]


def test_the_mark_reaches_every_kind_of_answer():
    counts = {"new": 1, "working": 0, "events": 0}
    mark = {**counts, "tool": INBOX}
    assert with_mark({"status": "ready"}, {}) == {"status": "ready"}
    assert with_mark({"status": "ready"}, counts) == {"status": "ready", "pending": mark}
    image = {"type": "image", "data": "", "mimeType": "image/png"}
    marked = with_mark(McpToolResult([{"type": "text", "text": '{"a": "я"}'}, image], is_error=True), counts)
    assert json.loads(marked.content[0]["text"]) == {"a": "я", "pending": mark}
    assert marked.content[1] == image and marked.is_error
    marked = with_mark(McpToolResult.text("plain"), counts)
    assert marked.content[0]["text"] == "plain" and json.loads(marked.content[1]["text"]) == {"pending": mark}


def test_every_refusal_of_the_rules_is_explained():
    text = "".join(Path(module.__file__).read_text(encoding="utf-8") for module in (message_log, service_module))
    codes = set(re.findall(r'MessageRefused\(\s*"(\w+[^_"])"', text)) | {"message_answered", "message_withdrawn"}
    # Only the person's composer pins a draft to the current dialogue holder.
    for_the_person = {"question_unknown", "question_closed", "dialogue_changed"}
    shared = {code for code in codes if explanation("agent.control." + code)}
    assert codes - for_the_person - shared == set(_REFUSALS) - shared
    for code in shared:
        public = explanation("agent.control." + code)
        assert public["message"] and public["next"]


def test_tools_fit_what_clients_accept():
    for tool in message_catalog():
        assert len(tool.description) < 1000
        assert not {"oneOf", "anyOf", "allOf"} & tool.input_schema.keys()  # refused by the Claude API


def test_channel_reads_text_only_for_its_leader_without_delivery(service, call):
    message = send(service)
    code = message.split("-")[0]
    assert call(INBOX, notify=True) == {"notifications": [
        {"conversation_id": code, "message_id": message, "text": "Поправь рамку", "attachments": ""}]}
    assert call(INBOX, client=OTHER, notify=True, conversation_id=code) == {"notifications": []}
    assert call(INBOX, client=McpClient(), notify=True, conversation_id=code) == {"notifications": []}
    assert service.pending(CLAUDE)["new"] == 1
    assert call(INBOX, conversation_id=code)["events"][0]["message_id"] == message
    assert call(INBOX, notify=True) == {"notifications": []}


def test_codex_last_thread_per_instance_and_dialogue(tmp_path, monkeypatch):
    from ai_agent.external import codex_wake
    from runtime.agent_hosts.mcp_server import _client

    calls = []
    monkeypatch.setattr(codex_wake, "_queue", lambda settings, thread, notice, pictures: calls.append((thread, notice)))
    ids = ["f" * 8 + "-0012-4312-9abc-" + c * 12 for c in "abc"]
    headers = {"Mcp-Client-Name": "codex", "Screph-Client-Session": "a" * 32}
    a, b, c = [_client(headers, {"threadId": key}) for key in ids]
    assert a.codex_thread == ids[0] and b.codex_thread == ids[1]
    assert not _client(headers, {"threadId": "a session name"}).codex_thread
    assert not _client({"Mcp-Client-Name": "claude-code"}, {"threadId": ids[0]}).codex_thread
    assert not _client(headers, {"sessionId": ids[0]}).codex_thread
    left, right = [ConversationService(tmp_path / x, connected=lambda session: True) for x in ("L", "R")]
    for item in (left, right):
        item.project = ConversationProject(path="C:/projects/menu/menu.json")
    first = codex_wake.CodexWake(left, "left-instance", lambda: "", None)
    second = codex_wake.CodexWake(right, "right-instance", lambda: "", None)
    try:
        l1, l2, r = [svc.create(session=a.session, agent=a.name) for svc in (left, left, right)]
        for router, code, client in [(first, l1, a), (first, l2, c), (second, r, a)]:
            router.observe("screph_app_open_task", {}, client, {"conversation_id": code})
        first.observe("screph_app_task_tool", {"tool": "screph_finish"}, b, {"status": "completed"}, l1)
        first.observe("screph_app_status", {}, a, {"conversation_id": l1})
        first.observe(INBOX, {"notify": True}, a, {"notifications": []})
        first.observe("screph_app_task_tool", {}, c, {"status": "blocked"}, l1)
        msg = left.send(l1, "private text")
        first._worker.submit(lambda: None).result(5)
        assert len(calls) == 1 and calls[0][0] == ids[1] and "left-instance" in calls[0][1]
        assert msg in calls[0][1] and "private text" in calls[0][1]
        left.edit(l1, msg, "other text")
        left.send(l2, "for c")
        first._worker.submit(lambda: None).result(5)
        right.send(r, "only right")
        second._worker.submit(lambda: None).result(5)
        assert [x[0] for x in calls] == [ids[1], ids[2], ids[0]]
        assert "right-instance" in calls[-1][1] and "left-instance" not in calls[-1][1]
        first.work(l1, _client(headers), {})
        left.send(l1, "owner without an address")
        first._worker.submit(lambda: None).result(5)
        assert len(calls) == 3
    finally:
        first.close()
        second.close()
        left.close()
        right.close()


def test_codex_worker_rechecks_user_control_before_waking(service, monkeypatch):
    from ai_agent.external import codex_wake
    from threading import Event

    calls = []
    monkeypatch.setattr(codex_wake, "_queue", lambda *args: calls.append(args))
    owner = McpClient("codex", "d" * 32, codex_thread="62a59d93-d9b7-4547-bf0f-dc463080fbf5")
    router = codex_wake.CodexWake(service, "app", lambda: "", None)
    allow = Event()
    try:
        router._worker.submit(allow.wait, 5)
        for action in ("withdraw", "stop", "inbox", "handover"):
            code = service.create(session=owner.session, agent=owner.name)
            router.work(code, owner, {})
            msg = service.send(code, action)
            if action == "withdraw":
                service.withdraw(code, msg)
            elif action == "stop":
                service.stop(code)
            elif action == "inbox":
                service.inbox(owner, conversation_id=code)
            else:
                service.hand_over(code, session=OTHER.session, agent=OTHER.name)
        allow.set()
        router._worker.submit(lambda: None).result(5)
        assert not calls
    finally:
        allow.set()
        router.close()
