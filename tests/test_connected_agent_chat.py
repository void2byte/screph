"""The window of a connected agent's dialogue shows what becomes of each message and loses no text."""

import time
from types import SimpleNamespace
from urllib.parse import quote

import pytest
from PySide6.QtCore import QUrl
from PySide6.QtWidgets import QApplication, QMenu

from ai_agent.conversations.message_log import MessageRefused
from ai_agent.conversations.service import ConversationProject, ConversationService
from ai_agent.external.activity import ExternalAgentActivity
from ai_agent.ui import message_links
from ai_agent.ui.agent_messages import AgentMessages
from ai_agent.ui.connected_agent_chat import ConnectedAgentChat
from runtime.agent_hosts.mcp_server import McpClient
from ui_common.context_picker.contracts import TargetRef
from ui_common.context_picker.objects import ObjectFacts, ObjectOwners, message_object, object_address

AGENT = McpClient("claude-code", "1" * 32)
FRAME = TargetRef("domain", "selector", '["element","a"]', project_id="menu")


class Owner:
    def __init__(self):
        self.there, self.shown = True, []

    def project_id(self):
        return "menu"

    def read(self, targets):
        return [ObjectFacts("frame", "Рамка «Вход»", {}) if self.there else None for _target in targets]

    def reveal(self, target):
        self.shown.append(target)


@pytest.fixture
def window(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    activity = ExternalAgentActivity()
    service = ConversationService(tmp_path, connected=activity.connected)
    service.project = ConversationProject(path="C:/projects/menu/menu.json")
    owner, owners = Owner(), ObjectOwners()
    owners.register("selector", owner)
    monkeypatch.setattr(message_links, "object_owners", lambda: owners)
    chat = ConnectedAgentChat(messages=AgentMessages(service, activity))
    chat.resize(420, 640)

    def until(condition):
        deadline = time.monotonic() + 120
        while not condition():
            assert time.monotonic() < deadline
            app.processEvents()
            time.sleep(0.005)

    def shown():
        """The rows after everything asked for so far has been done."""
        chat._read()
        until(lambda: not (chat._reading or chat._stale or chat._sending or chat._commands))
        return {item.id: item for item in chat.transcript._messages}

    def click(message_id, label):
        item = shown()[message_id]
        name = next(name for text, name in (*item.objects, *item.actions) if text == label)
        chat.transcript._activate_link(QUrl(f"screph-chat:do/{message_id}/{quote(name, safe='')}"))

    code = service.create(session=AGENT.session, agent=AGENT.name)
    chat.show_conversation(code)
    chat.show()
    yield SimpleNamespace(chat=chat, service=service, activity=activity, owner=owner, code=code, until=until,
                          shown=shown, click=click)
    chat.close()
    service.close()


def label(window, message_id):
    return window.shown()[message_id].label.split(" · ", 1)[1]


def visible(window, name):
    return getattr(window.chat, name).isVisible()


def test_switch_removes_old_name_and_controls_before_the_new_agent_is_read(window):
    chat = window.chat
    window.shown()
    chat.field.setPlainText("Первый вопрос")
    chat.send_button.click()
    window.shown()
    assert chat.phrase_button.isVisible()
    second = window.service.create(session="2" * 32, agent="Codex")
    chat.show_conversation(second)
    assert chat.recipient is None and not chat.send_button.isEnabled()
    assert not chat.phrase_button.isVisible() and not chat.stop_button.isVisible()
    assert chat.recipient_label.text() == "Открываем диалог…" and not chat.hint_label.text()
    window.shown()
    assert "Codex" in chat.recipient_label.text()


def test_failure_from_previous_agent_does_not_replace_the_new_chat_notice(window):
    chat = window.chat
    window.shown()
    second = window.service.create(session="2" * 32, agent="Codex")
    chat._read()
    first_ticket = chat._reading
    assert first_ticket
    chat.show_conversation(second)
    chat._refused(first_ticket, "Не удалось открыть предыдущий диалог")
    window.shown()
    assert "Codex" in chat.recipient_label.text()
    assert not chat.notice_label.isVisible()


def test_a_message_shows_what_becomes_of_it(window):
    chat, service, code = window.chat, window.service, window.code
    window.shown()
    chat.field.setPlainText("Сдвинь рамку")
    chat.send_button.click()
    (message,) = window.shown()
    assert not chat.field.toPlainText() and label(window, message) == "№ 1 · в очереди"
    assert visible(window, "phrase_button") and not visible(window, "stop_button")  # the agent is not there
    chat.phrase_button.click()
    assert QApplication.clipboard().text() == f"Прочитай в Screph сообщение № 1 диалога {code} и выполни его"

    window.click(message, "Изменить")
    chat.field.setPlainText("Сдвинь рамку влево")
    chat.send_button.click()
    assert window.shown()[message].content == "Сдвинь рамку влево"
    service.inbox(AGENT)
    assert label(window, message) == "№ 1 · выдано" and visible(window, "stop_button")
    service.open_task(AGENT, "t1", message_id=message)
    assert label(window, message).startswith("№ 1 · в работе с ") and "обращение" not in label(window, message)
    window.activity.record_call("screph_app_view", AGENT)
    assert ", последнее обращение " in label(window, message)
    service.begin_change("t1")
    service.record_change("t1", "elements.update", "applied")
    reply = service.reply(AGENT, key="1", outcome="done", message_id=message, text="Готово")["reply_id"]
    assert label(window, message) == "№ 1 · отвечено · применено 1"
    assert window.shown()[reply].label.startswith("Claude Code, ") and not window.shown()[message].actions

    chat.stop_button.click()
    window.shown()
    assert visible(window, "stopped_row") and not visible(window, "stop_button")
    chat.resume_button.click()
    window.shown()
    assert not visible(window, "stopped_row")


def test_a_question_is_answered_or_dismissed(window):
    chat, service = window.chat, window.service
    message = service.send(window.code, "Разметь меню")
    service.inbox(AGENT)
    first = service.reply(AGENT, key="1", outcome="question", message_id=message, text="Какой кадр?",
                          needs=["кадр с меню", "рамка кнопки"])["reply_id"]
    assert label(window, first) == "ждёт ответа"
    chat.field.setPlainText("Кадр 12")
    window.click(first, "Ответить")
    assert chat.field.toPlainText() == "Кадр 12" and "Какой кадр?" in chat.mode_label.text()
    chat.send_button.click()
    *_rest, answer = window.shown()
    assert "ответ на вопрос" in label(window, answer) and not visible(window, "mode_row")
    assert window.shown()[first].content.endswith("Нужно: кадр с меню; рамка кнопки")

    second = service.reply(AGENT, key="2", outcome="question", text="Ещё один?")["reply_id"]
    chat.field.setPlainText("Черновик")
    window.click(second, "Ответить")
    window.click(second, "Не отвечать")
    assert not window.shown()[second].actions and not visible(window, "mode_row")
    assert chat.field.toPlainText() == "Черновик" and "Вопрос уже закрыт" in chat.notice_label.text()


def test_objects_open_their_place(window):
    chat, service = window.chat, window.service
    owner = window.owner
    frame = {"number": 1, **message_object(FRAME, ObjectFacts("frame", "Рамка «Вход»", {}))}
    message = service.send(window.code, "Поправь [1: Рамка «Вход»]", objects=[frame])
    service.inbox(AGENT)
    reply = service.reply(AGENT, key="1", outcome="done", message_id=message, text="Готово", results=[
        {"object": 1, "status": "skipped", "reason": "закрыта", "frames": [3, 4]}], objects=[
        {"address": object_address(FRAME), "label": "Та же рамка"}])["reply_id"]
    window.click(message, "1: Рамка «Вход»")
    window.click(reply, "1: Рамка «Вход» — пропущено: закрыта (кадры: 3, 4)")
    window.click(reply, "Та же рамка")
    assert owner.shown == [FRAME] * 3 and not visible(window, "notice_label")
    chat._carry_out(reply, "address:screph://object/made-up")
    assert "показать этот объект нельзя" in chat.notice_label.text()
    owner.there = False
    window.click(message, "1: Рамка «Вход»")
    assert "больше нет" in chat.notice_label.text() and len(owner.shown) == 3


def test_result_links_and_owner_outcomes_are_distinct(window):
    service, code = window.service, window.code
    frame = {"number": 1, **message_object(FRAME, ObjectFacts("frame", "Вход", {}))}
    message = service.send(code, "Сдвинь", objects=[frame])
    service.inbox(AGENT)
    service.open_task(AGENT, "t1", message_id=message)
    for status in ("applied", "blocked", "failed", "unknown"):
        service.begin_change("t1")
        service.record_change("t1", "canvas.move_objects", status)
    reply = service.reply(AGENT, key="1", outcome="done", message_id=message, text="Готово", results=[
        {"object": object_address(FRAME), "status": "done"}, {"object": 1, "status": "done"}])["reply_id"]
    row = window.shown()[reply]
    assert len(row.objects) == 1 and row.objects[0][1].startswith("address:")
    assert "Готово" in row.content and "Screph" in row.content
    for badge in ("применено 1", "заблокировано 1", "с ошибкой 1", "исход неизвестен 1"):
        assert badge in row.content
    assert "Вход" in row.objects[0][0] and "агента" in row.objects[0][0]
    window.click(reply, row.objects[0][0])
    assert window.owner.shown == [FRAME]
    window.chat._carry_out(reply, "object:99")
    assert visible(window, "notice_label") and window.owner.shown == [FRAME]
    consultation = service.send(code, "Объясни")
    service.inbox(AGENT)
    explanation = service.reply(AGENT, key="2", outcome="done", message_id=consultation, text="Ответ")
    assert window.shown()[explanation["reply_id"]].content == "Ответ"


def test_question_reports_attachment_and_actual_delivery_only(window):
    service, code = window.service, window.code
    question = service.reply(AGENT, key="q", outcome="question", text="Покажите", needs=["узел графа"])["reply_id"]
    frame = {"number": 1, **message_object(FRAME, ObjectFacts("frame", "Вход", {}))}
    answer = service.send(code, "Вот рамка", answers=question, objects=[frame])
    text = window.shown()[question].content
    assert "узел графа" in text and "1 из 1" not in text
    assert "Приложено объектов — 1" in text and "в очереди" in text
    service.withdraw(code, answer)
    assert "отозвано" in window.shown()[question].content


def test_set_navigation_lets_the_person_choose_a_member(window):
    second = TargetRef("domain", "selector", '["element","b"]', project_id="menu")
    members = [message_object(target, ObjectFacts("frame", title, {}))
               for target, title in ((FRAME, "Вход"), (second, "Выход"))]
    message = window.service.send(window.code, "", objects=[
        {"number": 1, "kind": "set", "label": "Меню", "members": members, "count": 2}])
    window.click(message, "1: Меню")
    menu = QApplication.activePopupWidget()
    assert isinstance(menu, QMenu) and not window.owner.shown
    menu.actions()[1].trigger()
    menu.close()
    assert window.owner.shown == [second]


def test_no_text_is_lost(window):
    chat, service = window.chat, window.service
    message = service.send(window.code, "Первое")
    window.shown()
    chat.field.setPlainText("Черновик")
    window.click(message, "Изменить")
    assert chat.field.toPlainText() == "Первое"
    chat.mode_cancel_button.click()
    assert chat.field.toPlainText() == "Черновик"

    window.click(message, "Изменить")
    chat.field.setPlainText("Первое, точнее")
    service.inbox(AGENT)  # the agent takes it meanwhile
    window.shown()
    assert chat.field.toPlainText() == "Черновик\n\nПервое, точнее" and "новым сообщением" in chat.notice_label.text()

    chat.field.setPlainText("x" * 20_000)
    chat.send_button.click()
    window.shown()
    assert len(chat.field.toPlainText()) == 20_000 and "16000 знаков" in chat.notice_label.text()
    assert not chat.field.isReadOnly() and chat.send_button.isEnabled()

    chat.field.setPlainText("Черновик")
    other = service.create(session="2" * 32, agent="codex-mcp-client")
    chat.show_conversation(other)
    assert not window.shown() and not chat.field.toPlainText() and "Codex" in chat.recipient_label.text()
    chat.show_conversation(window.code)
    window.shown()
    assert chat.field.toPlainText() == "Черновик"


def test_words_of_a_new_message_do_not_join_the_edited_one(window):
    chat, left = window.chat, []
    chat.dictation = SimpleNamespace(leave=left.append, recording=False)
    message = window.service.send(window.code, "Первое")
    window.shown()
    chat.field.setPlainText("Черновик")
    window.click(message, "Изменить")
    left.pop()("и слова")  # recognized when the field shows the older message
    assert chat.field.toPlainText() == "Первое"
    chat.mode_cancel_button.click()
    assert chat.field.toPlainText() == "Черновик\n\nи слова"


def test_the_dialogue_passes_to_a_new_process_of_the_agent(window):
    chat, activity, service = window.chat, window.activity, window.service
    second, third = McpClient(AGENT.name, "2" * 32), McpClient(AGENT.name, "3" * 32)
    activity.client_signal(AGENT, "alive")
    activity.client_signal(second, "alive")
    window.shown()
    assert not visible(window, "successor_row")  # the agent of the dialogue is there
    activity.client_signal(AGENT, "bye")
    window.shown()
    assert visible(window, "successor_row") and "подключился заново" in chat.successor_label.text()
    chat.keep_button.click()
    window.shown()
    assert not visible(window, "successor_row")

    activity.client_signal(McpClient("codex-mcp-client", "4" * 32), "alive")
    window.shown()
    assert not visible(window, "successor_row")  # another agent
    activity.client_signal(third, "alive")
    window.shown()
    chat.hand_over_button.click()
    window.shown()
    assert not visible(window, "successor_row") and service.holder(window.code)["session"] == third.session

    activity.client_signal(AGENT, "alive")
    activity.client_signal(second, "alive")
    with pytest.raises(MessageRefused):
        service.inbox(second, conversation_id=window.code)
    window.shown()
    assert not visible(window, "successor_row")  # the person has already refused this one
    fourth = McpClient(AGENT.name, "5" * 32)
    activity.client_signal(fourth, "alive")
    with pytest.raises(MessageRefused):
        service.inbox(fourth, conversation_id=window.code)
    window.shown()
    assert "просит этот диалог" in chat.successor_label.text()


def test_the_rows_of_a_task_belong_to_the_agent(window):
    service = window.service
    _code, store = service.open_task(AGENT, "t1", conversation_id=window.code)
    aim = store.append_message(role="user", content="Разметить меню", metadata={"input_channel": "control"})["id"]
    done = store.append_message(role="assistant", content="Рамка создана")["id"]
    rows = window.shown()
    assert rows[aim].role == "assistant" and rows[aim].label.endswith("начал задачу")
    assert rows[done].label.startswith("Claude Code, ")


def test_the_page_of_actions_hears_of_work_while_it_covers_the_chat(window):
    heard = []
    window.chat.changed.connect(lambda: heard.append(True))
    window.chat.hide()
    window.service.open_task(AGENT, "t1")
    window.service.begin_change("t1")
    window.service.record_change("t1", "capture.seek_frame", "applied")
    window.until(lambda: len(heard) >= 2)
