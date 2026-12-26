"""Conversations with connected agents: what is on disk, who may read it and what an answer holds."""

from __future__ import annotations

from itertools import count
import json
import threading
import time

import pytest

from ai_agent.chat import workspace_store
from ai_agent.chat.workspace_store import AgentWorkspaceStore
from ai_agent.conversations import service as module
from ai_agent.conversations.message_log import DONE, MessageRefused, QUESTION
from ai_agent.conversations.service import ConversationProject, ConversationService, MessageImage
from ai_agent.conversations.store import ConversationStore
from runtime.agent_hosts.mcp_server import McpClient

PROJECT = ConversationProject(path="C:/projects/menu/menu.json")
CLAUDE = McpClient("claude-code", "a" * 32)
OTHER = McpClient("claude-code", "b" * 32)
UNKNOWN = McpClient("some-client")


@pytest.fixture
def online():
    return {CLAUDE.session, OTHER.session}


def start(root, connected=lambda session: True):
    service = ConversationService(root, connected=connected)
    service.project = PROJECT
    return service


@pytest.fixture
def service(tmp_path, online):
    return start(tmp_path, lambda session: session in online)


def refusal(call, *args, **kwargs):
    with pytest.raises(MessageRefused) as refused:
        call(*args, **kwargs)
    return refused.value.code


def begin(service, client=CLAUDE, text="Поправь рамку"):
    code = service.create(session=client.session, agent=client.name)
    return code, service.send(code, text)


def test_a_message_survives_a_restart_and_a_lost_answer(service, tmp_path):
    code, message = begin(service)
    first = service.inbox(CLAUDE)
    assert first["conversation_id"] == code and message == f"{code}-1" and first["events"][0]["author"] == "user"
    assert [(event["text"], "previously_delivered" in event) for event in first["events"]] == [("Поправь рамку", False)]

    restarted = start(tmp_path)
    again = restarted.inbox(CLAUDE)
    assert again["events"][0]["previously_delivered"] and again["events"][0]["tasks"] == []
    assert restarted.inbox(CLAUDE, cursor=again["cursor"])["events"] == []
    assert restarted.pending(CLAUDE) == {"new": 1, "working": 0, "events": 0}


def test_two_programs_write_one_conversation(service, tmp_path):
    code, _message = begin(service)
    other = start(tmp_path)
    second = other.send(code, "И подпись")
    third = service.send(code, "И цвет")
    assert (second, third) == (f"{code}-2", f"{code}-3")
    assert [event["number"] for event in other.inbox(CLAUDE)["events"]] == [1, 2, 3]


def test_history_shows_messages_and_not_their_delivery(service, tmp_path):
    code, message = begin(service, text="Черновик")
    service.edit(code, message, "Поправь рамку 3")
    service.inbox(CLAUDE)
    service.reply(CLAUDE, key="1", outcome=DONE, message_id=message, text="Готово")

    (folder,) = tmp_path.glob("external_*")
    store = AgentWorkspaceStore(sessions_root=tmp_path, session_id=folder.name, mirror_project_history=False)
    assert [(row["role"], row["content"]) for row in store.load_messages()] == [
        ("user", "Поправь рамку 3"), ("assistant", "Готово")]
    assert store.refresh_session_index()["message_count"] == 2
    # Files of the task show this folder to every client, so it must not name the conversation.
    assert code not in folder.name
    with pytest.raises(ValueError):
        ConversationStore(store).select("openhands")


def test_a_torn_row_of_another_program_is_read_when_it_is_complete(service, tmp_path):
    code, _message = begin(service)
    service.inbox(CLAUDE)
    path = next(tmp_path.glob("external_*/messages.jsonl"))
    whole = path.read_bytes()
    start(tmp_path).send(code, "Ещё одно")
    added = path.read_bytes()[len(whole):]
    path.write_bytes(whole + added[:20])
    assert service.pending(CLAUDE)["new"] == 1
    with path.open("ab") as stream:
        stream.write(added[20:])
    assert service.pending(CLAUDE)["new"] == 2


def test_two_sessions_of_one_client_do_not_see_each_other(service):
    begin(service)
    assert service.inbox(OTHER) == {"conversation_id": "", "events": [], "cursor": "", "has_more": False}
    assert service.pending(OTHER) == {}


def test_a_conversation_passes_to_a_session_that_names_it_only_when_its_holder_is_gone(service, online):
    code, message = begin(service)
    assert refusal(service.inbox, OTHER, conversation_id=code) == "conversation_in_use"
    online.discard(CLAUDE.session)
    assert service.inbox(OTHER, conversation_id=code)["events"][0]["message_id"] == message
    online.add(CLAUDE.session)
    assert refusal(service.reply, CLAUDE, key="1", outcome=DONE, message_id=message,
                   text="Готово") == "conversation_in_use"
    assert service.pending(OTHER)["new"] == 1
    assert refusal(service.inbox, OTHER, conversation_id="zzzzzz") == "conversation_unknown"


def test_the_person_decides_about_a_client_that_was_refused(service, online):
    code, message = begin(service)
    heard = []
    service.subscribe(heard.append)
    for _attempt in range(2):
        assert refusal(service.inbox, OTHER, conversation_id=code) == "conversation_in_use"
    assert service.state(code)["claims"] == {OTHER.session: OTHER.name} and heard == [code]
    service.keep(code, OTHER.session)
    assert refusal(service.inbox, OTHER, conversation_id=code) == "conversation_in_use"
    assert service.state(code)["claims"] == {OTHER.session: None} and heard == [code]

    service.hand_over(code, session=OTHER.session, agent=OTHER.name)
    assert service.inbox(OTHER)["events"][0]["message_id"] == message
    assert refusal(service.inbox, CLAUDE, conversation_id=code) == "conversation_in_use"
    assert service.state(code)["claims"] == {}  # the person has just taken it from this one


def test_a_client_without_the_wrapper_names_the_conversation(service, online):
    code, _message = begin(service)
    assert refusal(service.inbox, UNKNOWN) == "conversation_required"
    online.clear()
    assert len(service.inbox(UNKNOWN, conversation_id=code)["events"]) == 1


def test_a_second_conversation_in_the_project_has_to_be_named(service):
    first, _message = begin(service)
    second, _message = begin(service, text="Другое")
    with pytest.raises(MessageRefused) as refused:
        service.inbox(CLAUDE)
    assert refused.value.code == "conversation_required"
    assert {item["conversation_id"]: item["title"] for item in refused.value.details["conversations"]} == {
        first: "Поправь рамку", second: "Другое"}


def test_messages_of_another_project_are_only_counted(service):
    begin(service)
    service.project = ConversationProject(path="C:/projects/other/other.json")
    answer = service.inbox(CLAUDE)
    assert answer["events"] == [] and answer["other_projects"] == [{"project": "menu", "messages": 1}]
    assert service.pending(CLAUDE) == {}


def test_unsaved_projects_are_told_apart(service):
    service.project = ConversationProject(document="run:1")
    begin(service)
    assert service.inbox(CLAUDE)["events"]
    service.project = ConversationProject(document="run:2")
    assert not service.inbox(CLAUDE)["events"]


def test_the_mark_of_an_answer_does_not_wait_for_a_busy_conversation(service):
    begin(service)
    held, free = threading.Event(), threading.Event()

    def hold():
        with service._changed:
            held.set()
            free.wait(10)
    holder = threading.Thread(target=hold, daemon=True)
    holder.start()
    assert held.wait(5)
    began = time.monotonic()
    try:
        assert service.pending(CLAUDE) == {} and time.monotonic() - began < 5
    finally:
        free.set()
        holder.join(10)
    assert service.pending(CLAUDE)["new"] == 1


def test_an_agent_takes_the_conversation_of_one_that_is_gone_with_its_tasks(service, online):
    code, message = begin(service)
    service.inbox(CLAUDE)
    service.open_task(CLAUDE, "t1", message_id=message)
    assert refusal(service.use, OTHER, code) == "conversation_in_use"
    online.discard(CLAUDE.session)
    service.use(OTHER, code)
    assert service.holder(code)["session"] == OTHER.session and service.task_open("t1")
    online.add(CLAUDE.session)
    assert refusal(service.use, CLAUDE, code) == "conversation_in_use"


def test_an_agent_may_speak_first(service):
    said = service.reply(CLAUDE, key="1", outcome=QUESTION, text="Какой кадр взять?")
    assert service.reply(CLAUDE, key="1", outcome=QUESTION, text="Какой кадр взять?") == said
    assert refusal(service.reply, CLAUDE, key="1", outcome=QUESTION, text="Другое") == "idempotency_conflict"

    service.send(said["conversation_id"], "Этот", answers=said["reply_id"])
    (event,) = service.inbox(CLAUDE)["events"]
    assert event["reply_to"] == {"question_id": said["reply_id"], "question": "Какой кадр взять?"}


def test_a_task_belongs_to_the_conversation(service, tmp_path):
    code, message = begin(service)
    service.inbox(CLAUDE)
    service.project = ConversationProject(path="C:/projects/other/other.json")
    assert refusal(service.open_task, CLAUDE, "t0", message_id=message) == "other_project"
    service.project = PROJECT

    named, store = service.open_task(CLAUDE, "t1", message_id=message)
    assert named == code and store.paths.session_dir.parent == tmp_path
    assert service.change_refusal("t1") is None and service.task_open("t1") and not service.task_open("t0")
    assert refusal(service.use, OTHER, code) == "conversation_in_use"
    service.use(UNKNOWN, code)  # it was told the number
    service.begin_change("t1")
    assert service.withdraw(code, message) == "t1" and not service.task_open("t1")
    assert service.change_refusal("t1").code == "message_withdrawn"
    assert refusal(service.begin_change, "t1") == "message_withdrawn"
    assert service.inbox(CLAUDE)["events"] == [
        {"event": "withdrawn", "reason": "user", "closed_task_id": "t1", "message_ids": [message]}]
    service.end_task("t1", "finished")
    assert service.change_refusal("t1").code == "task_closed"


def test_a_stop_holds_even_when_its_row_cannot_be_written(service, monkeypatch):
    """A full disk must not turn «stop» into «go on»; a withdrawal which was not written changes nothing."""
    code, message = begin(service)
    service.inbox(CLAUDE)
    service.open_task(CLAUDE, "t1", message_id=message)

    def full(*_args, **_kwargs):
        raise OSError("No space left on device")

    def after_failing(halt):
        with pytest.raises(OSError):
            halt.result(20)
        refused = service.change_refusal("t1")
        return refused and refused.code

    with monkeypatch.context() as broken:
        broken.setattr(AgentWorkspaceStore, "append_delivery", full)
        assert after_failing(service.post_withdrawal(code, message)) is None
        assert after_failing(service.post_stop(code)) == "agent_stopped"
    assert service.state(code)["stopped"] and service.inbox(CLAUDE)["stopped"]
    assert refusal(service.open_task, CLAUDE, "t2", conversation_id=code) == "agent_stopped"
    service.resume(code)
    assert service.change_refusal("t1") is None and not service.state(code)["stopped"]
    assert service.stop(code) == "t1" and service.change_refusal("t1").code == "agent_stopped"


def test_a_task_of_a_closed_program_ends_and_its_changes_are_named(service, tmp_path, monkeypatch):
    _code, message = begin(service)
    service.inbox(CLAUDE)
    monkeypatch.setattr(module, "PROGRAM", "1-0.0")
    service.open_task(CLAUDE, "t1", message_id=message)
    service.begin_change("t1")
    monkeypatch.undo()

    after = start(tmp_path).inbox(CLAUDE)
    assert after["task_id"] == ""
    assert [event["event"] for event in after["events"]] == ["message", "task_ended"]
    assert after["events"][0]["tasks"] == [
        {"task_id": "t1", "open": False, "ended": "program_closed", "changes": [], "result_unknown": True}]


def test_a_previous_receipt_does_not_confirm_a_new_change_on_the_same_message(service):
    _code, message = begin(service)
    service.inbox(CLAUDE)
    service.open_task(CLAUDE, "t1", message_id=message)
    service.begin_change("t1")
    service.record_change("t1", "canvas.move_objects", "applied")
    service.begin_change("t1")
    task, = service.inbox(CLAUDE)["events"][0]["tasks"]
    assert task["changes"] == [{"action": "canvas.move_objects", "status": "applied", "count": 1}]
    assert task["result_unknown"]
    service.record_change("t1", "canvas.move_objects", "failed")
    task, = service.inbox(CLAUDE)["events"][0]["tasks"]
    assert "result_unknown" not in task and len(task["changes"]) == 2


def test_changes_belong_to_the_message_named_at_the_start_of_the_action(service):
    code, first = begin(service)
    second = service.send(code, "Второе")
    service.inbox(CLAUDE)
    service.open_task(CLAUDE, "t1", message_id=first)
    service.begin_change("t1")
    service.reply(CLAUDE, key="2", outcome="working", message_id=second, task_id="t1")
    service.record_change("t1", "canvas.move_objects", "applied")
    left, right = service.inbox(CLAUDE)["events"]
    assert left["tasks"][0]["changes"] == [{"action": "canvas.move_objects", "status": "applied", "count": 1}]
    assert right["tasks"][0]["changes"] == [] and right["tasks"][0]["other_work_after_delivery"]
    service.begin_change("t1")
    service.record_change("t1", "canvas.remove", "blocked")
    left, right = service.inbox(CLAUDE)["events"]
    assert left["tasks"][0]["other_work_after_delivery"] and len(left["tasks"][0]["changes"]) == 1
    assert right["tasks"][0]["changes"] == [{"action": "canvas.remove", "status": "blocked", "count": 1}]
    assert service.state(code)["messages"][second]["changes"] == [("canvas.remove", "blocked")]


def test_a_large_message_gives_its_text_and_first_objects(service, monkeypatch):
    monkeypatch.setattr(module, "MAX_ANSWER_CHARS", 2_000)
    code, _message = begin(service, text="Коротко")
    objects = [{"number": number, "label": "рамка " * 10, "members": ["…"] * 100} for number in range(1, 101)]
    service.send(code, "Подробно", objects=objects)
    first = service.inbox(CLAUDE)
    assert [event["number"] for event in first["events"]] == [1] and first["has_more"]
    second = service.inbox(CLAUDE, cursor=first["cursor"])
    (event,) = second["events"]
    assert len(service.message(CLAUDE, event["message_id"])["objects"]) == 100
    assert event["text"] == "Подробно" and event["objects_total"] == 100 and 0 < len(event["objects"]) < 100
    assert len(json.dumps(second, ensure_ascii=False)) < 2_300 and not second["has_more"]


def test_pictures_are_read_by_number_and_only_by_the_agent_of_the_message(service, tmp_path):
    code = service.create(session=CLAUDE.session, agent=CLAUDE.name)
    message = service.send(code, "Поправь", images=[
        MessageImage(b"whole", "image/jpeg", 640, 360, kind="overview", objects=(1, 2)),
        MessageImage(b"crop", "image/png", 40, 20, objects=(1,))])
    service.edit(code, message, "Поправь левый край")
    assert refusal(service.image, CLAUDE, message, 1) == "message_unknown"  # not given yet
    (event,) = service.inbox(CLAUDE)["events"]
    assert event["text"] == "Поправь левый край"
    assert event["images"] == service.message(CLAUDE, message)["images"] == [
        {"image": 1, "kind": "overview", "objects": [1, 2], "width": 640, "height": 360},
        {"image": 2, "kind": "object", "objects": [1], "width": 40, "height": 20}]
    assert service.image(CLAUDE, message, 2) == ("image/png", b"crop")
    assert refusal(service.image, CLAUDE, message, 3) == "image_unknown"
    assert refusal(service.image, OTHER, message, 2) == "conversation_in_use"
    (crop,) = tmp_path.glob("external_*/attachments/files/*.png")
    crop.rename(crop.with_suffix(".jpg"))  # ageing has made it smaller
    assert service.image(CLAUDE, message, 2) == ("image/jpeg", b"crop")


def waiting(service, client=CLAUDE, **kwargs):
    answers = []
    thread = threading.Thread(target=lambda: answers.append(
        service.inbox(client, timeout_seconds=20, **kwargs)), daemon=True)
    thread.start()
    deadline = time.monotonic() + 5
    while not service._waiting and time.monotonic() < deadline:
        time.sleep(0.005)

    def answer():
        thread.join(10)
        return answers[0]
    return answer


def test_a_waiting_agent_gets_the_first_message_of_a_new_conversation(service):
    answer = waiting(service)
    code, _message = begin(service)
    assert answer()["conversation_id"] == code and answer()["events"][0]["number"] == 1
    assert not service._waiting and not service._waiting_calls


@pytest.mark.parametrize("receiver_is_connected", (True, False))
def test_a_new_wait_ends_the_former_and_a_hand_over_ends_both(service, online, receiver_is_connected):
    if not receiver_is_connected:
        online.discard(OTHER.session)  # the former agent must not take the conversation back
    code = service.create(session=CLAUDE.session, agent=CLAUDE.name)
    first = waiting(service)
    token = service._waiting[code]
    second = waiting(service)
    assert first()["superseded"]
    while service._waiting.get(code) in (None, token):
        time.sleep(0.005)
    service.hand_over(code, session=OTHER.session, agent=OTHER.name)
    assert second()["events"] == [{"event": "conversation_taken"}]
    assert refusal(service.inbox, CLAUDE, conversation_id=code) == "conversation_in_use"
    assert service.holder(code)["session"] == OTHER.session


def test_a_cancelled_wait_and_a_closing_program_return_at_once(service):
    service.create(session=CLAUDE.session, agent=CLAUDE.name)
    cancelled = threading.Event()
    answer = waiting(service, cancelled=cancelled)
    cancelled.set()
    assert answer()["events"] == []
    answer = waiting(service)
    service.close()
    assert answer()["events"] == []


def test_nobody_waits_for_the_writes_of_a_closed_service(service):
    service.close()
    waiting_for_writes = threading.Thread(target=service.flush, daemon=True)
    waiting_for_writes.start()
    waiting_for_writes.join(20)
    assert not waiting_for_writes.is_alive()


def test_a_stop_from_a_window_holds_before_it_is_written(service):
    code, message = begin(service)
    service.inbox(CLAUDE)
    service.open_task(CLAUDE, "t1", message_id=message)
    free = threading.Event()
    service.post(free.wait, 10)  # the worker is busy with an earlier command
    stopping = service.post_stop(code)
    assert service.change_refusal("t1").code == "agent_stopped"
    assert refusal(service.begin_change, "t1") == "agent_stopped"
    free.set()
    assert stopping.result(10) == "t1"
    assert service.inbox(CLAUDE)["stopped"]


def test_withdrawing_an_unread_message_does_not_disturb_the_task(service):
    code, message = begin(service)
    service.inbox(CLAUDE)
    service.open_task(CLAUDE, "t1", message_id=message)
    unread = service.send(code, "Ещё одно")
    free = threading.Event()
    service.post(free.wait, 10)
    withdrawing = service.post_withdrawal(code, unread)
    assert service.change_refusal("t1") is None
    free.set()
    assert withdrawing.result(10) == ""
    assert service.change_refusal("t1") is None


def embedded(root, name, **metadata):
    store = AgentWorkspaceStore(sessions_root=root, session_id=name, mirror_project_history=False)
    store.ensure_session({"competence": "agent", **metadata})
    return store


def test_dialogues_follow_their_unsaved_project_to_its_first_file(service, tmp_path):
    first, second = (ConversationProject(document=f"run:{number}") for number in (1, 2))
    service.project = second
    stranger, _message = begin(service)
    service.project = first
    code, message = begin(service)
    service.inbox(CLAUDE)
    service.reply(CLAUDE, key="1", outcome=DONE, message_id=message, text="Готово")
    mine = embedded(tmp_path, "mine", project_path="", document="run:1")
    foreign = embedded(tmp_path, "foreign", project_path="", document="run:2")

    service.project_saved(first, PROJECT.path, whole=True)
    assert service.project == PROJECT
    assert [row["conversation_id"] for row in service.conversations()] == [code]
    assert mine.load_session_metadata() == {"competence": "agent", "project_path": PROJECT.path}
    assert foreign.load_session_metadata()["document"] == "run:2"
    service.project = second
    assert [row["conversation_id"] for row in service.conversations()] == [stranger]


def test_a_copy_of_the_project_takes_only_what_is_unfinished(service, tmp_path):
    finished, message = begin(service)
    service.inbox(CLAUDE)
    service.reply(CLAUDE, key="1", outcome=DONE, message_id=message, text="Готово")
    unfinished, _message = begin(service, OTHER)
    kept = embedded(tmp_path, "kept", project_path=PROJECT.path)

    service.project_saved(PROJECT, "C:/projects/copy/copy.json", whole=False)
    assert [row["conversation_id"] for row in service.conversations()] == [unfinished]
    service.project = PROJECT
    assert [row["conversation_id"] for row in service.conversations()] == [finished]
    assert kept.load_session_metadata()["project_path"] == PROJECT.path


def test_the_next_message_goes_where_the_person_wrote_last(service, monkeypatch):
    seconds = count(10)  # the rows keep the time to a second
    monkeypatch.setattr(workspace_store, "_now_iso", lambda: f"2026-12-24T10:00:{next(seconds)}+00:00")
    first, message = begin(service)
    second, _message = begin(service, OTHER)
    service.inbox(CLAUDE)
    service.reply(CLAUDE, key="1", outcome=DONE, message_id=message, text="Готово")
    assert [row["conversation_id"] for row in service.conversations()] == [second, first]
    service.send(first, "И ещё одно")
    assert [row["conversation_id"] for row in service.conversations()] == [first, second]


def test_a_project_is_saved_before_there_is_any_dialogue(tmp_path):
    service = start(tmp_path / "sessions")
    service.project_saved(service.project, "C:/projects/copy/copy.json", whole=True)
    assert service.project == ConversationProject(path="C:/projects/copy/copy.json")


def test_a_late_save_does_not_replace_a_project_opened_since(service):
    code, _message = begin(service)
    opened = service.project = ConversationProject(path="C:/projects/other/other.json")
    service.project_saved(PROJECT, "C:/projects/copy/copy.json", whole=False)
    assert service.project == opened
    service.project = ConversationProject(path="C:/projects/copy/copy.json")
    assert [row["conversation_id"] for row in service.conversations()] == [code]


def test_a_returned_agent_and_the_window_learn_what_was_done(service):
    code, message = begin(service)
    service.inbox(CLAUDE)
    service.open_task(CLAUDE, "t1", message_id=message)
    for _ in range(2):
        service.begin_change("t1")
        service.record_change("t1", "elements.update", "applied")
    task = service.inbox(CLAUDE)["events"][0]["tasks"][0]
    assert task["changes"] == [{"action": "elements.update", "status": "applied", "count": 2}]

    state = service.state(code)
    assert state["task_id"] == "t1" and state["messages"][message]["state"] == "received"
    assert state["messages"][message]["delivered_at"] <= state["messages"][message]["taken_at"]
