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
from ai_agent.external.refusals import ControlRefusal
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
        self.frames, self.calls = {}, 0

    def project_id(self):
        return "menu"

    def find(self, reference):
        return None

    def read(self, targets):
        self.calls += 1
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
    while member:
        (row,) = call(RESOLVE, message_id=message, objects=[1], first_member=member)["objects"]
        assert row["state"] == "same" and len(json.dumps(row, ensure_ascii=False)) < 25_000
        names += [item["facts"]["name"] for item in row["members"]]
        member = row.get("next_member")
    assert names == [native * 20 for native in natives]
    assert frames.calls < 20  # one read of the owner for an answer, not one for an object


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
    for_the_person = {"question_unknown", "question_closed"}
    assert codes - for_the_person == set(_REFUSALS)


def test_tools_fit_what_clients_accept():
    for tool in message_catalog():
        assert len(tool.description) < 1000
        assert not {"oneOf", "anyOf", "allOf"} & tool.input_schema.keys()  # refused by the Claude API
