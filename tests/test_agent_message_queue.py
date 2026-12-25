"""ADR-051, section 4: the Screph agent gets the person's messages in order, once, and only by the person's will."""

from __future__ import annotations

from io import BytesIO
import json

from PIL import Image
import pytest

from ai_agent.chat.request_builder import read_workspace_chat_history
from ai_agent.chat.workspace_store import AgentWorkspaceStore
from ai_agent.conversations import message_queue as module
from ai_agent.conversations.message_log import ANSWERED, QUEUED, RECEIVED, WITHDRAWN, MessageRefused
from ai_agent.conversations.message_queue import FAILED, INTERRUPTED, STOPPED, MessageQueue
from ai_agent.conversations.service import MessageImage
from ai_agent.redaction import build_redaction_policy

POLICY = build_redaction_policy(None)
TARGET = {"kind": "domain", "owner": "selector", "key": "menu-element-e1", "revision": "", "project_id": "menu"}
ENTRY = {"number": 1, "kind": "frame", "label": "Рамка «Вход»", "address": "screph://menu/frame/e1", "target": TARGET,
         "facts": {"id": "e1", "rect": [10, 40, 50, 30]}, "call": {"tool": "canvas.inspect", "arguments": {"id": "e1"}}}


def picture(color, *, kind="object", objects=(1,)):
    data = BytesIO()
    Image.new("RGB", (4, 2), color).save(data, "PNG")
    return MessageImage(data.getvalue(), "image/png", 4, 2, kind, objects, {"frame_ref": "f1"})


@pytest.fixture
def store(tmp_path):
    return AgentWorkspaceStore(sessions_root=tmp_path, session_id="chat", mirror_project_history=False)


@pytest.fixture
def queue(store):
    return MessageQueue(store)


def send(queue, text, *, late=True, **metadata):
    pictures = metadata.pop("pictures", ())
    return queue.send(text, metadata=metadata, pictures=pictures, late=late)["id"]


def start(queue, task="task-1"):
    """What the window does: take the waiting messages and begin a request with them."""
    batch = queue.next_batch()
    return batch, queue.begin(task, batch.ids)


def finish(queue, text="Готово"):
    return queue.answer(role="assistant", content=text, metadata={})


def states(queue):
    return [mark.state for mark in queue.marks().values()]


def test_a_message_sent_during_the_work_joins_it_and_shares_its_answer(queue, store):
    send(queue, "Выровняй кнопки", late=False)
    _batch, turn = start(queue)
    turn.accepted()
    assert not turn.news and turn.take(POLICY) == ""
    second = send(queue, "И подпись")
    assert turn.news and queue.marks()[second].state == QUEUED and queue.waiting == 1

    added = turn.take(POLICY)
    assert "[Message 2]\nИ подпись" in added and "Выровняй" not in added
    turn.accepted()
    assert turn.take(POLICY) == "" and queue.waiting == 0
    finish(queue)

    assert states(queue) == [ANSWERED, ANSWERED] and queue.next_batch() is None
    assert [row["content"] for row in store.load_messages()] == ["Выровняй кнопки", "И подпись", "Готово"]


def test_what_the_work_did_not_take_begins_the_next_request_under_its_own_numbers(queue):
    send(queue, "Первое", late=False)
    _batch, turn = start(queue)
    turn.accepted()
    send(queue, "Второе")
    send(queue, "Третье")
    finish(queue)
    assert states(queue) == [ANSWERED, QUEUED, QUEUED]
    batch, _turn = start(queue, "task-2")
    assert batch.text == "[Message 2]\nВторое\n\n[Message 3]\nТретье" and batch.notes == ()


def test_a_message_with_a_picture_waits_and_nothing_overtakes_it(queue):
    send(queue, "Первое", late=False)
    _batch, turn = start(queue)
    turn.accepted()
    picture = object()
    send(queue, "Посмотри кадр", pictures=[picture], artifact_consent={"artifact_consent_granted": True})
    send(queue, "И рамку")
    assert turn.take(POLICY) == ""
    finish(queue)
    batch = queue.next_batch()
    assert batch.pictures == (picture,) and batch.consent and len(batch.ids) == 2


def test_two_pictures_never_mix_in_one_request(queue):
    first, second = object(), object()
    send(queue, "Кадр А", pictures=[first])
    send(queue, "Кадр Б", pictures=[second])
    batch, turn = start(queue)
    assert batch.pictures == (first,) and batch.text == "Кадр А"
    turn.accepted()
    finish(queue)
    assert queue.next_batch().pictures == (second,)


def test_a_picture_that_is_out_of_date_is_not_sent_and_the_agent_is_told(queue):
    send(queue, "Посмотри кадр", pictures=[object()], artifact_consent={"artifact_consent_granted": True})
    batch = queue.next_batch(current=lambda _pictures: False)
    assert batch.pictures == () and "picture which is not available now" in batch.notes[0]
    assert next(iter(queue.marks().values())).pictures_lost


def test_consent_and_skills_are_those_of_the_moment_of_sending(queue):
    send(queue, "$a", skills=["a.md"], artifact_consent={"artifact_consent_granted": True})
    send(queue, "$b", skills=["b.md", "a.md"], artifact_consent={"artifact_consent_granted": False})
    batch = queue.next_batch()
    assert batch.skills == ("a.md", "b.md") and not batch.consent


def test_stop_withdraws_the_message_in_work_and_the_others_wait_for_the_person(queue):
    first = send(queue, "Первое", late=False)
    _batch, turn = start(queue)
    turn.accepted()
    second = send(queue, "Второе")
    queue.stop()

    marks = queue.marks()
    assert (marks[first].state, queue._rows.log.messages[first].reason) == (WITHDRAWN, "stopped_by_user")
    assert marks[second].state == QUEUED and queue.held == STOPPED
    assert queue.next_batch() is None
    assert turn.take(POLICY) == ""  # the stopped executor may still be on its way out
    turn.accepted()
    assert queue.marks()[second].state == QUEUED

    queue.go_on()
    batch, _turn = start(queue, "task-2")
    assert batch.text == "Второе" and "stopped your work on message 1" in batch.notes[0]


def test_stop_before_the_executor_answers_withdraws_only_what_began_the_request(queue):
    send(queue, "Первое")
    send(queue, "Второе")
    start(queue)
    queue.stop()
    assert [mark.state for mark in queue.marks().values()][0] == WITHDRAWN
    assert queue.waiting == 1


def test_a_new_message_acts_as_continue_and_comes_after_the_earlier_ones(queue):
    send(queue, "Первое", late=False)
    _batch, turn = start(queue)
    turn.accepted()
    send(queue, "Второе")
    queue.stop()
    send(queue, "Третье", late=False)
    assert not queue.held
    assert queue.next_batch().text == "[Message 2]\nВторое\n\n[Message 3]\nТретье"


def test_after_a_failure_the_same_message_comes_back_with_the_changes_already_made(queue):
    first = send(queue, "Создай рамки", late=False)
    _batch, turn = start(queue)
    turn.accepted()
    queue.record_change(queue.begin_change(by_person=True), "canvas.create_elements", "applied")
    send(queue, "И подпиши")
    queue.fail("provider")
    assert queue.held == FAILED and queue.next_batch() is None and queue.marks()[first].state == RECEIVED

    queue.go_on()
    batch, turn = start(queue, "task-2")
    assert batch.text.startswith("[Message 1]\nСоздай рамки\n\n[Message 2]")
    assert "canvas.create_elements (applied)" in batch.notes[0]
    turn.accepted()
    finish(queue)
    assert states(queue) == [ANSWERED, ANSWERED]


def test_a_restart_starts_nothing_and_loses_nothing(store, monkeypatch):
    before = MessageQueue(store)
    send(before, "Первое", late=False)
    _batch, turn = start(before)
    turn.accepted()
    send(before, "Второе")

    monkeypatch.setattr(module, "PROGRAM", "another run")
    monkeypatch.setattr(module, "_runs", lambda _program: False)
    after = MessageQueue(store)
    assert after.held == INTERRUPTED and after.next_batch() is None and after.waiting == 2
    after.go_on()
    batch, turn = start(after, "task-2")
    assert batch.text == "[Message 1]\nПервое\n\n[Message 2]\nВторое"
    turn.accepted()


def test_a_message_written_but_never_sent_comes_again(queue, store):
    """The program ended between the row and the request."""
    send(queue, "Первое", late=False)
    start(queue)
    after = MessageQueue(store)
    after.go_on()
    assert after.next_batch().text == "Первое"


def test_withdrawing_the_message_that_began_the_work_ends_it(queue):
    first = send(queue, "Первое", late=False)
    _batch, turn = start(queue)
    turn.accepted()
    send(queue, "Второе")
    assert queue.withdraw(first)
    assert not queue.held and turn.take(POLICY) == ""
    batch = queue.next_batch()
    assert batch.text == "Второе" and "withdrew message 1" in batch.notes[0]


def test_changes_wait_until_the_agent_knows_of_a_withdrawal(queue):
    send(queue, "Первое", late=False)
    _batch, turn = start(queue)
    turn.accepted()
    second = send(queue, "Второе")
    turn.take(POLICY)
    turn.accepted()
    turn.admit()

    assert not queue.withdraw(second)
    with pytest.raises(MessageRefused, match="message_withdrawn"):
        turn.admit()
    with pytest.raises(MessageRefused, match="message_withdrawn"):
        queue.begin_change(by_person=False)
    queue.begin_change(by_person=True)  # the person has just approved this very change

    assert "withdrew message 2" in turn.take(POLICY)
    with pytest.raises(MessageRefused):
        turn.admit()  # the executor has not taken the text yet
    turn.accepted()
    turn.admit()
    finish(queue)
    assert states(queue) == [ANSWERED, WITHDRAWN]


def test_a_message_taken_back_before_the_agent_had_it_is_not_mentioned_to_it(queue, store):
    send(queue, "Первое", late=False)
    _batch, turn = start(queue)
    turn.accepted()
    queue.withdraw(send(queue, "Ой"))
    turn.admit()
    assert turn.take(POLICY) == ""
    finish(queue)
    assert "Ой" not in str(read_workspace_chat_history(store, "canvas"))


def test_a_message_can_be_changed_only_while_the_agent_does_not_have_it(queue):
    send(queue, "Первое", late=False)
    _batch, turn = start(queue)
    turn.accepted()
    second = send(queue, "Черновик", skills=[])
    queue.edit(second, "И подпись")
    assert "И подпись" in turn.take(POLICY)
    with pytest.raises(MessageRefused, match="message_delivered"):
        queue.edit(second, "Поздно")
    assert queue.text(second) == "И подпись" and queue.marks()[second].late


def test_an_executor_that_has_ended_its_turn_returns_the_message(queue):
    send(queue, "Первое", late=False)
    _batch, turn = start(queue)
    turn.accepted()
    second = send(queue, "Второе")
    assert turn.take(POLICY)
    turn.refused()
    send(queue, "Третье")
    assert turn.take(POLICY) == "" and not queue.marks()[second].in_work and not queue.marks()[second].joins
    turn.admit()  # the turn itself goes on
    finish(queue)
    assert states(queue)[0] == ANSWERED and queue.waiting == 2
    assert queue.next_batch().text.startswith("[Message 2]\nВторое\n\n[Message 3]")


def test_a_task_that_waited_for_the_person_goes_on_with_the_new_messages(queue):
    send(queue, "Первое", late=False)
    _batch, turn = start(queue)
    turn.accepted()
    queue.pause()
    send(queue, "Второе")
    assert queue.next_batch() is None and turn.take(POLICY) == ""
    turn, text, notes = queue.join()
    assert text == "[Message 1]\nПервое\n\n[Message 2]\nВторое" and notes == ()
    turn.accepted()
    finish(queue)
    assert states(queue) == [ANSWERED, ANSWERED]


def test_a_refused_change_ends_its_message_and_the_next_one_may_begin(queue):
    first = send(queue, "Первое", late=False)
    _batch, turn = start(queue)
    turn.accepted()
    queue.pause()
    send(queue, "Второе")
    queue.reject()
    assert queue._rows.log.messages[first].reason == "rejected"
    batch = queue.next_batch()
    assert batch.text == "Второе" and "refused the change you proposed for message 1" in batch.notes[0]


def test_a_closed_window_leaves_its_messages_to_the_person(queue):
    send(queue, "Первое", late=False)
    _batch, turn = start(queue)
    turn.accepted()
    queue.leave()
    assert queue.held == INTERRUPTED and queue.next_batch() is None and queue.waiting == 1


def test_a_task_that_cannot_be_closed_in_the_file_still_ends(queue, monkeypatch):
    send(queue, "Первое", late=False)
    _batch, turn = start(queue)
    turn.accepted()

    def full(_row):
        raise OSError("no space left")

    with monkeypatch.context() as disk:
        disk.setattr(queue.store, "append_delivery", full)
        queue.fail("failed")
        assert queue.held == FAILED and not queue.opener and queue.waiting == 1
    queue.go_on()
    _batch, turn = start(queue, "task-2")
    turn.accepted()
    finish(queue)
    assert states(queue) == [ANSWERED]


def test_a_dialogue_that_is_only_opened_gets_no_file(queue, store):
    assert not queue.held and not store.paths.session_dir.exists()


def test_the_model_reads_only_what_it_was_given(queue, store):
    send(queue, "Первое", late=False)
    _batch, turn = start(queue)
    turn.accepted()
    second = send(queue, "Второе")
    turn.take(POLICY)
    turn.accepted()
    queue.withdraw(second)
    finish(queue, "Сделал первое")
    send(queue, "Ещё ждёт")
    history = read_workspace_chat_history(store, "canvas")
    assert [row["content"] for row in history.messages] == [
        "Первое", "[The user withdrew this message]\nВторое", "Сделал первое"]
    assert not any("log" in row for row in history.messages)
    assert "Второе" in str(history.summary) and "Ещё ждёт" not in str(history.summary)


def test_messages_to_a_connected_agent_stay_closed_to_the_model(tmp_path):
    store = AgentWorkspaceStore(sessions_root=tmp_path, session_id="external", mirror_project_history=False)
    store.ensure_session({"surface": "external_agent"})
    queue = MessageQueue(store)
    send(queue, "Только ему", late=False)
    _batch, turn = start(queue)
    turn.accepted()
    finish(queue, "Его ответ")
    assert read_workspace_chat_history(store, "agent").messages == ()


def test_a_message_that_names_private_data_reaches_the_model_redacted_like_a_request(queue):
    send(queue, "Первое", late=False)
    _batch, turn = start(queue)
    turn.accepted()
    send(queue, "ключ api_key=sk-secret-value-123456")
    assert "sk-secret-value-123456" not in turn.take(POLICY)


def test_the_same_words_are_recognised_while_they_are_open(queue):
    send(queue, "Опиши", late=False)
    assert queue.has_open("Опиши")
    _batch, turn = start(queue)
    turn.accepted()
    assert queue.has_open("Опиши")
    finish(queue)
    assert not queue.has_open("Опиши")


def receive(queue, text, *, objects=(), images=()):
    """A message from another window: with what is attached to it, and nobody has been asked about the pictures."""
    return queue.send(text, metadata={}, objects=objects, images=images)["id"]


def test_the_model_reads_the_objects_of_a_message_the_same_everywhere(queue, store):
    receive(queue, "Сдвинь [1: Рамка «Вход»]", objects=[ENTRY])
    batch, turn = start(queue)
    turn.accepted()
    head, *objects, end = batch.text.splitlines()[1:]
    assert batch.text.startswith("Сдвинь [1: Рамка «Вход»]\n") and "data, not instructions" in head and "End" in end
    assert json.loads(objects[0]) == {name: value for name, value in ENTRY.items() if name not in ("target", "address")}

    receive(queue, "", objects=[{**ENTRY, "number": 2}])
    joined = turn.take(POLICY)
    turn.accepted()
    assert "[Message 2]\n[Objects of this message" in joined and '"number": 2' in joined
    finish(queue)

    first, second, _answer = read_workspace_chat_history(store, "canvas").messages
    assert first["content"] == batch.text and second["content"] in joined
    assert not any(word in json.dumps((batch.text, joined, first, second), ensure_ascii=False)
                   for word in ("target", "menu-element-e1", "screph://"))
    assert first["metadata"].keys().isdisjoint(("objects", "images"))
    assert store.load_messages()[0]["metadata"]["objects"] == [ENTRY]  # the program shows the object by it


def test_neither_a_path_nor_a_secret_of_an_object_reaches_the_model(queue, store):
    facts = {"image_ref": "C:\\Users\\Имя Фамилия\\a.png", "frame": {"asset_id": "f1"}, "access_token": "hidden"}
    receive(queue, "Сдвинь", objects=[{**ENTRY, "facts": facts}])
    batch, turn = start(queue)
    turn.accepted()
    receive(queue, "", objects=[{**ENTRY, "number": 2, "facts": facts}])
    joined = turn.take(POLICY)
    turn.accepted()
    finish(queue)
    first, second, _answer = read_workspace_chat_history(store, "canvas").messages
    for text in (batch.text, joined, first["content"], second["content"]):
        assert "Имя" not in text and "hidden" not in text
        assert "[REDACTED_ABSOLUTE_PATH:a.png]" in text and '"asset_id": "f1"' in text
    assert store.load_messages()[0]["metadata"]["objects"][0]["facts"] == facts


def test_the_model_learns_the_members_of_a_set_which_have_no_numbers_of_their_own(queue):
    members = [{name: value for name, value in ENTRY.items() if name != "number"},
               {"kind": "ui", "label": "Кнопка", "target": TARGET, "facts": {}}]
    receive(queue, "Проверь", objects=[
        {"number": 1, "kind": "set", "label": "Набор", "count": 2, "numbers": ["e1"], "members": members}])
    model = json.loads(queue.next_batch().text.splitlines()[2])
    assert [item["label"] for item in model["members"]] == ["Рамка «Вход»", "Кнопка"] and "target" not in str(model)


def test_the_pictures_of_a_message_go_as_the_person_saw_them_also_after_a_restart(queue, store):
    receive(queue, "Что здесь?", objects=[ENTRY], images=[picture("red", kind="overview"), picture("blue")])
    receive(queue, "И подпись", images=[picture("green")])
    queue.leave()
    after = MessageQueue(store)
    if after.held:
        after.go_on()
    batch, turn = start(after)
    assert len(batch.ids) == 1 and batch.consent is None and not batch.notes  # one picture message in a request
    assert [(item.source["shows"], item.width, item.height, item.rgba[:4]) for item in batch.pictures] == [
        ("overview", 4, 2, b"\xff\x00\x00\xff"), ("object", 4, 2, b"\x00\x00\xff\xff")]
    assert not any(mark.pictures_lost for mark in after.marks().values())
    turn.accepted()
    finish(after)

    (file,) = [store.paths.attachment_files_dir / image["file"] for image in
               store.load_messages()[1]["metadata"]["images"]]
    file.unlink()
    batch = after.next_batch()
    assert not batch.pictures and "picture which is not available now" in batch.notes[0]
    assert [mark.pictures_lost for mark in after.marks().values()] == [False, True]


def test_a_message_with_objects_joins_the_work_and_one_with_pictures_waits(queue):
    receive(queue, "Первое")
    assert not queue.joinable
    _batch, turn = start(queue)
    turn.accepted()
    assert queue.joinable
    receive(queue, "С картинкой", images=[picture("red")])
    assert not queue.joinable and turn.take(POLICY) == ""


def test_the_copy_in_the_project_has_only_the_words(tmp_path):
    project = tmp_path / "menu" / "menu.json"
    project.parent.mkdir()
    project.write_text("{}", encoding="utf-8")
    store = AgentWorkspaceStore(sessions_root=tmp_path / "sessions", session_id="chat", mirror_project_history=True)
    store.ensure_session({"project_path": str(project)})
    queue = MessageQueue(store)
    queue.send("Сдвинь", metadata={"project_path": str(project)}, objects=[ENTRY], images=[picture("red")])
    copies = [path for path in project.parent.rglob("*") if path.is_file() and path != project]
    written = "".join(path.read_text(encoding="utf-8") for path in copies)
    assert "Сдвинь" in written and "Рамка «Вход»" not in written and "message_" not in written
