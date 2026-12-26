"""From «Контекст интерфейса» a person writes to any agent and loses nothing on the way."""

import json
import time
from dataclasses import replace
from types import SimpleNamespace
from uuid import uuid4

import pytest
from PySide6.QtCore import QObject, QPoint, QRect, Qt, Signal
from PySide6.QtGui import QColor, QImage, QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMenu, QPushButton, QToolButton, QVBoxLayout, QWidget

from ai_agent.conversations.service import MessageImage
from ai_agent.ui.agent_messages import MessageRecipient, SentMessage
from feedback.store import FeedbackStore
from feedback.text_references import link_text, observation_url
from gui.feedback.message_action import add_message_action
from gui.feedback.workspace import FeedbackWorkspace
from ui_common.context_picker.contracts import Observation, Rect, TargetRef
from ui_common.context_picker.objects import ObjectFacts, ObjectOwners, ObjectPicture
from ui_common.context_picker.providers import OwnerCandidate


def frame(native, identity=""):
    return Observation(identity or f"seen-{native}", TargetRef("domain", "selector", json.dumps(["menu", "element", native, ""]),
                                                   project_id="menu"),
                       "selector:test", "2026-12-24T10:00:00Z", "Рамка", Rect(1, 2, 30, 40),
                       '{"entity_kind":"element","schema":"selector-feedback.v1"}', level="domain")


def agent(title, *, conversation="", session="s1", name="Claude Code", hint="прочтёт сразу", asleep=False):
    return MessageRecipient(conversation, session, name, title, hint, asleep)


def screph(title="новый диалог", *, conversation="", hint="прочтёт сразу", pictures=True):
    return MessageRecipient(conversation, "", "Агент Screph", title, hint, False, own=True, takes_pictures=pictures)


class Messages(QObject):
    """The port to the dialogues with agents; a test answers in its place."""

    changed = Signal()
    done = Signal(int, object)
    refused = Signal(int, str)

    def __init__(self):
        super().__init__()
        self.rows, self.ready, self.sent, self.shown, self.refreshed = (screph(),), True, [], [], 0

    def refresh(self):
        self.refreshed += 1

    def show(self, *rows):
        self.rows = rows
        self.changed.emit()

    def send(self, recipient, text, *, channel="text", objects=(), images=()):
        self.sent.append(SimpleNamespace(recipient=recipient, text=text, objects=list(objects), images=list(images)))
        return len(self.sent)

    def show_own(self, recipient):
        self.shown.append(recipient.conversation_id)

    def save(self, number=1, **changed):
        """The answer to the last ``send``."""
        self.done.emit(len(self.sent), SentMessage(replace(self.sent[-1].recipient, **changed), f"m-{number}", number))


class Selector:
    """The open project: a window with the selected frames, and their names by their key."""

    def __init__(self, widget):
        self.widget, self.names, self.selection, self.bounds = widget, {}, (), {}

    def current_targets(self, surface_id):
        return tuple(self.named_target({"id": native}, surface_id) for native in self.selection)

    def named_target(self, reference, surface_id):
        native = reference["id"]
        if native not in self.names:
            raise ValueError("No such frame")
        bounds = QRect(self.widget.mapToGlobal(QPoint()), self.widget.size())
        return OwnerCandidate(f"frame:{native}", surface_id, "Рамка", bounds, frame(native).target,
                              lambda: frame(native, uuid4().hex))

    def targets_at(self, _point, _surface_id, _widget):
        return ()

    def project_id(self):
        return "menu"

    def read(self, targets):
        natives = [json.loads(target.key)[2] for target in targets]
        return [ObjectFacts("frame", f"Рамка «{self.names[native]}»", {"id": native}) if native in self.names else None
                for native in natives]

    def pictures(self, targets):
        natives = [json.loads(target.key)[2] for target in targets]
        return [ObjectPicture(self.image.copy(), self.bounds[native], {"frame_ref": "f1"}) if native in self.bounds else None
                for native in natives]


@pytest.fixture
def desk(tmp_path):
    app = QApplication.instance() or QApplication([])
    main = QWidget()
    QVBoxLayout(main).addWidget(QPushButton("Canvas"))
    main.show()
    workspace = FeedbackWorkspace(SimpleNamespace(get_setting=lambda _name, default=None, **_: default),
                                  store=FeedbackStore(tmp_path / "draft.json"))
    selector = Selector(main)
    workspace.owners = ObjectOwners()
    workspace.owners.register("selector", selector)
    messages, opened = Messages(), []
    workspace.agent_delivery.use(messages)
    workspace.configure_agent_setup(lambda: opened.append("screph"), lambda: opened.append("connect"))
    workspace.register_surface(main, "selector:test")
    workspace.picker.register_provider(main, selector)
    workspace.show_review(main)

    def until(condition):
        deadline = time.monotonic() + 120
        while not condition():
            assert time.monotonic() < deadline
            app.processEvents()
            time.sleep(0.002)

    def attach(**names):
        selector.names.update(names)
        workspace.draft.add_observations(tuple(frame(native) for native in names))

    yield SimpleNamespace(app=app, main=main, workspace=workspace, draft=workspace.draft, selector=selector,
                          messages=messages, opened=opened,
                          window=workspace._dialog, until=until, attach=attach)
    workspace.cleanup()
    main.close()


def listed(desk):
    view = desk.window.local.attached.list
    return [view.item(row).text() for row in range(view.count())]


def test_the_list_names_the_objects_and_keeps_their_numbers(desk):
    desk.attach(a="Вход", b="Выход", c="Меню")
    assert listed(desk) == ["1: Рамка «Вход»", "2: Рамка «Выход»", "3: Рамка «Меню»"]
    desk.window.insert_context_references(("seen-a", "seen-b"))
    assert desk.window.editor.toPlainText() == "1: Рамка 2: Рамка"

    view = desk.window.local.attached
    view.list.item(1).setSelected(True)
    view.remove_button.click()
    desk.attach(d="Шапка")
    assert listed(desk) == ["1: Рамка «Вход»", "3: Рамка «Меню»", "4: Рамка «Шапка»"]
    assert desk.window.editor.toPlainText().strip() == "1: Рамка"

    del desk.selector.names["c"]
    desk.selector.names["a"] = "Окно"
    view.refresh()
    assert listed(desk) == ["1: Рамка «Окно»", "3: Рамка — уже нет в проекте", "4: Рамка «Шапка»"]


def test_a_selection_of_frames_is_attached_as_one_set(desk):
    desk.selector.names = {str(index): f"Поле {index}" for index in range(100)}
    desk.selector.selection = tuple(desk.selector.names)
    assert desk.workspace.attach_current(desk.main)
    assert listed(desk) == ["1: Набор: 100 рамок"] and desk.window.editor.toPlainText() == "1: Набор: 100 рамок"
    desk.selector.selection = ("5",)
    assert desk.workspace.attach_current(desk.main)
    assert listed(desk) == ["1: Набор: 100 рамок", "2: Рамка «Поле 5»"]


def test_a_few_frames_selected_together_can_be_explained_one_by_one(desk):
    desk.selector.names = {"a": "Вход", "b": "Выход"}
    desk.selector.selection = ("a", "b")
    assert desk.workspace.attach_current(desk.main)
    assert listed(desk) == ["1: Рамка «Вход»", "2: Рамка «Выход»"]
    assert desk.window.editor.toPlainText() == "1: Рамка 2: Рамка"


def test_what_was_prepared_for_an_agent_is_kept_for_support(desk):
    names = {str(index): f"Поле {index}" for index in range(30)}
    desk.attach(**names)
    text = "".join(link_text(item.label, observation_url(item.id)) for item in desk.draft.objects) + "а" * 5000
    desk.window.editor.set_message_text(text)
    desk.window.editor.textChanged.emit()
    assert desk.draft.text == text
    desk.window.set_recipient("support")
    hint = desk.window.hint_label
    longer = f"Текст — до 4000 знаков, сократите его на {len(text) - 4000}."
    assert hint.isVisible() and hint.text() == (
        "Поддержка принимает до 16 объектов, сейчас 30. Удалите из текста ссылки на лишние 14. " + longer)
    assert desk.draft.text == text and len(desk.draft.objects) == 30
    choose(desk, "Агент Screph")
    assert hint.text() == "прочтёт сразу"
    desk.window.task_kind.setCurrentIndex(1)
    assert hint.text() == "Screph Code принимает до 16 объектов, сейчас 30. Уберите из списка лишние 14. " + longer
    desk.window.set_recipient("support")
    for item in desk.draft.objects[16:]:
        desk.draft.remove(item.id)
    assert hint.text() == f"Поддержка принимает до 4000 знаков. Сократите текст на {len(desk.draft.text) - 4000}."
    desk.draft.set_text("Не выделяются " + link_text("1: Рамка", observation_url("seen-0")))
    assert not hint.isVisible()


def test_support_is_told_of_a_set_only_when_there_is_one(desk):
    desk.selector.names = {str(index): f"Поле {index}" for index in range(30)}
    desk.selector.selection = tuple(desk.selector.names)
    desk.workspace.attach_current(desk.main)
    desk.window.set_recipient("support")
    hint = desk.window.hint_label
    about_sets = "Рамки набора считаются по одной: уберите набор или вложите меньше рамок."
    assert hint.text() == "Поддержка принимает до 16 объектов, сейчас 30. " + about_sets
    desk.draft.remove(desk.draft.objects[0].id)
    desk.selector.selection = desk.selector.selection[:15]
    desk.workspace.attach_current(desk.main)
    assert not hint.isVisible()
    desk.attach(a="Вход", b="Выход")
    desk.window.insert_context_references(("seen-a", "seen-b"))
    assert hint.text() == "Поддержка принимает до 16 объектов, сейчас 17. " + about_sets


def test_screph_code_gets_the_whole_list(desk):
    desk.window.task_kind.setCurrentIndex(1)
    names = {str(index): f"Поле {index}" for index in range(17)}
    desk.attach(**names)
    write(desk, "Сдвинь ")
    desk.window.insert_context_references(("seen-0",))
    hint = desk.window.hint_label
    assert hint.isVisible() and "сейчас 17. Уберите из списка лишние 1." in hint.text()
    desk.window.open_task.click()
    assert desk.window.status_label.text() == hint.text() and not desk.workspace.agent_handoff.busy
    desk.draft.remove("seen-16")
    assert not hint.isVisible() and not desk.window.status_label.isVisible()  # it was about the former draft
    assert desk.window.review.details_for("seen-1")["observation"]["id"] == "seen-1"


def recipients(desk):
    box = desk.window.recipient
    return [box.itemText(index) for index in range(box.count())]


def choose(desk, name):
    """By hand, from the list."""
    box = desk.window.recipient
    box.setCurrentIndex(next(index for index, text in enumerate(recipients(desk)) if text.startswith(name)))


def visible(desk):
    """Include actual, reachable actions under More when the translated buttons do not fit."""
    from ui_common.agent_chat.footer import ChatFooter

    window = desk.window
    footer = window.findChild(ChatFooter)
    if footer.more.isVisible():
        footer.popup.popup(footer.more.mapToGlobal(QPoint()))
    try:
        return {name for name in ("send_button", "open_task", "setup_button", "connect_button", "phrase_button")
                if getattr(window, name).isVisible()}
    finally:
        footer.popup.close()


def write(desk, text):
    desk.window.editor.setPlainText(text)
    desk.window.editor.moveCursor(QTextCursor.MoveOperation.End)


def test_the_chosen_agent_stays_chosen(desk):
    window, messages = desk.window, desk.messages
    assert messages.refreshed and window.recipient.currentText() == "Агент Screph · новый диалог"
    assert visible(desk) == {"send_button"} and window.task_kind.isVisible()
    messages.show(agent("на связи с 14:02"), agent("разметка меню", conversation="c2", session="s2", name="Codex"),
                  screph())
    assert recipients(desk) == ["Claude Code · на связи с 14:02", "Codex · разметка меню",
                                "Агент Screph · новый диалог", "Поддержка"]
    assert window.recipient.currentIndex() == 0 and window.hint_label.text() == "прочтёт сразу"
    assert visible(desk) == {"send_button"} and not window.task_kind.isVisible()

    codex = agent("разметка меню", conversation="c2", session="s2", name="Codex")
    messages.show(codex, agent("Сдвинь рамку", conversation="c1", hint="прочтёт при следующем обращении к Screph"))
    assert window.recipient.currentText() == "Claude Code · Сдвинь рамку"  # its first message began a dialogue
    assert window.hint_label.text() == "прочтёт при следующем обращении к Screph"
    messages.show(codex, agent("Сдвинь рамку", conversation="c1", session="s9"))
    assert window.recipient.currentIndex() == 1  # the dialogue goes on in another chat of the agent
    window._timer.timeout.emit()  # some seconds later
    messages.show(codex, agent("другой диалог", conversation="c3", session="s9"))
    assert window.recipient.currentText() == "Claude Code · Сдвинь рамку" and "не на связи" in window.hint_label.text()
    window.close()
    messages.show(codex)
    desk.workspace.show_review(desk.main)
    assert window.recipient.currentText() == "Codex · разметка меню"  # nobody had chosen the one that is gone
    window.set_recipient("support")
    messages.show(codex)
    assert window.recipient.currentText() == "Поддержка" and len(recipients(desk)) == 2


def choose_objects(desk, meanwhile):
    """The person goes for more objects and comes back without them."""
    assert desk.workspace.begin(desk.main) and not desk.window.isVisible()
    meanwhile()
    desk.workspace.picker.cancel()
    assert desk.window.isVisible()


def reopen(desk):
    desk.window.close()
    desk.workspace.show_review(desk.main)


@pytest.mark.parametrize("rows, kind, begun, button", (
    ((screph(),), 0, "Агент Screph · новый диалог", "send_button"),
    ((), 1, "Агентов нет", "open_task")))  # Screph Code has its own agent
def test_a_begun_message_stays_with_its_recipient(desk, rows, kind, begun, button):
    window, messages = desk.window, desk.messages
    claude, codex = agent("на связи с 14:02"), agent("на связи с 14:05", session="s2", name="Codex")
    messages.show(*rows)
    window.task_kind.setCurrentIndex(kind)
    write(desk, "Для агента Screph")
    choose_objects(desk, lambda: messages.show(claude, *rows))
    assert window.recipient.currentText() == begun and visible(desk) == {button}
    reopen(desk)
    assert window.recipient.currentText() == begun
    desk.draft.clear()
    reopen(desk)
    assert window.recipient.currentText() == "Claude Code · на связи с 14:02"

    write(desk, "Claude, сдвинь рамку")
    choose_objects(desk, lambda: messages.show(codex))
    for again in (window.refresh, lambda: reopen(desk)):
        assert window.recipient.currentText() == "Claude Code · на связи с 14:02"
        assert "не на связи" in window.hint_label.text()
        again()
    window.close()
    desk.draft.clear()
    desk.attach(a="Вход")  # the next message begins with its objects, before the window opens
    desk.workspace.show_review(desk.main)
    assert window.recipient.currentText() == "Codex · на связи с 14:05"


def test_a_message_goes_to_the_agent_and_the_draft_waits_for_the_answer(desk):
    window, messages = desk.window, desk.messages
    messages.show(agent("разметка меню", conversation="c1"), screph())
    desk.attach(a="Вход", b="Выход")
    write(desk, "Сдвинь ")
    window.insert_context_references(("seen-a",))
    kept = desk.draft.to_dict()
    window.send_button.click()
    (sent,) = messages.sent
    assert (sent.recipient.conversation_id, sent.text) == ("c1", "Сдвинь [1: Рамка «Вход»]")
    assert [item["label"] for item in sent.objects] == ["Рамка «Вход»", "Рамка «Выход»"]
    assert not window.editor.isEnabled() and not window.send_button.isEnabled() and not window.recipient.isEnabled()
    assert window.status_label.text() == "Сохраняю сообщение…"

    messages.done.emit(77, None)  # an answer to the window of a dialogue
    messages.refused.emit(78, "Чужое")
    assert not window.send_button.isEnabled()
    messages.refused.emit(1, "Этого диалога больше нет. Выберите другого получателя.")
    assert "больше нет" in window.status_label.text() and desk.draft.to_dict() == kept
    assert window.editor.isEnabled() and window.send_button.isEnabled()

    window.editor.append("и выровняй")
    window.send_button.click()
    assert messages.sent[1].text == "Сдвинь [1: Рамка «Вход»]\nи выровняй"
    messages.save(3, hint="не работает; прочтёт, когда вы продолжите чат в Claude Code", asleep=True)
    assert not desk.draft.objects and not window.editor.toPlainText()
    assert window.status_label.text() == (
        "Сообщение № 3 сохранено. Claude Code не работает; прочтёт, когда вы продолжите чат в Claude Code.")
    assert "phrase_button" in visible(desk)
    window.phrase_button.click()
    assert QApplication.clipboard().text() == "Прочитай в Screph сообщение № 3 диалога c1 и выполни его"
    assert "скопирована" in window.status_label.text()
    choose(desk, "Агент Screph")
    assert "phrase_button" not in visible(desk)
    window.choose_agent()
    write(desk, "Ещё")
    assert "phrase_button" in visible(desk) and not window.status_label.isVisible()
    window.send_button.click()
    assert "phrase_button" not in visible(desk)
    messages.save(4, asleep=False)
    assert "№ 4" in window.status_label.text() and "phrase_button" not in visible(desk)
    choose(desk, "Агент Screph")
    assert not window.status_label.isVisible()


def message_action(desk, *natives):
    """The command which the menu of these frames gets."""
    desk.main._feedback_binding = SimpleNamespace(workspace=desk.workspace)
    menu = QMenu(desk.main)
    add_message_action(menu, desk.main.findChild(QPushButton), [{"id": native} for native in natives])
    (action,) = menu.actions()
    return action


def test_a_menu_adds_its_objects_to_the_begun_message(desk):
    window, draft = desk.window, desk.draft
    desk.messages.show(agent("разметка меню"))
    desk.selector.names = {str(index): f"Поле {index}" for index in range(9)}
    desk.selector.selection = ("7", "8")
    window.close()
    message_action(desk, "0", "1", "2", "3", "4").trigger()
    assert window.isVisible() and window.focusWidget() is window.editor
    assert listed(desk) == ["1: Набор: 5 рамок"] and window.editor.toPlainText() == "1: Набор: 5 рамок"
    write(desk, "Сдвинь ")
    window.close()
    message_action(desk, "5").trigger()
    assert window.isVisible() and draft.text.startswith("Сдвинь ")
    assert listed(desk)[1:] == ["2: Рамка «Поле 5»"] and window.editor.toPlainText() == "Сдвинь 2: Рамка"
    kept = draft.to_dict()
    del desk.selector.names["6"]
    message_action(desk, "4", "6").trigger()  # one of them has been deleted while the menu was open
    assert draft.to_dict() == kept and "Не удалось приложить" in window.status_label.text()


def test_the_command_of_a_menu_names_who_gets_the_message(desk):
    window, messages = desk.window, desk.messages
    desk.selector.names = {"1": "Вход"}
    window.close()
    assert message_action(desk, "1").text() == "Сообщить агенту Screph…"
    messages.show()  # the agent of Screph is off, and the connected ones are not known yet
    asked = messages.refreshed
    action = message_action(desk, "1")
    assert action.text() == "Сообщить агенту…" and messages.refreshed == asked + 1
    codex = agent("разметка меню", session="s2", name="Codex")
    messages.show(agent("на связи с 14:02", name="Q&A"), codex)  # the list comes while the menu is open
    assert action.text() == "Сообщить Q&&A…"
    action.trigger()
    assert window.recipient.currentText() == "Q&A · на связи с 14:02"

    window.recipient.setCurrentIndex(1)
    write(desk, "Codex, сдвинь ")
    window.close()
    action = message_action(desk, "1")
    assert action.text() == "Сообщить Codex…"  # the begun message is for it
    action.trigger()
    assert window.recipient.currentText() == "Codex · разметка меню"
    window.set_recipient("support")
    assert message_action(desk, "1").text() == "Сообщить в поддержку…"


def test_a_menu_adds_nothing_to_a_message_that_is_leaving(desk):
    window, messages = desk.window, desk.messages
    messages.show(agent("разметка меню"))
    desk.attach(a="Вход")
    write(desk, "Сдвинь")
    window.send_button.click()
    assert len(messages.sent) == 1 and desk.workspace.agent_delivery.busy
    desk.selector.names["b"] = "Выход"
    kept = desk.draft.to_dict()
    message_action(desk, "b").trigger()
    assert desk.draft.to_dict() == kept and "ещё отправляется" in window.status_label.text()
    messages.save()
    assert not desk.draft.objects and "№ 1" in window.status_label.text()  # nothing is left to be sent twice
    message_action(desk, "b").trigger()
    assert listed(desk) == ["1: Рамка «Выход»"]


def test_a_window_without_objects_has_no_such_command(desk):
    alone, menu = QWidget(), QMenu(desk.main)
    add_message_action(menu, alone, [{"id": "1"}])
    alone._feedback_binding = SimpleNamespace(workspace=desk.workspace)
    add_message_action(menu, alone, [{"id": "1"}])
    assert menu.isEmpty()


def test_a_deleted_object_holds_the_message_back(desk):
    desk.messages.show(agent("разметка меню"))
    desk.attach(a="Вход", b="Выход")
    write(desk, "Сдвинь")
    del desk.selector.names["b"]
    desk.window.send_button.click()
    assert not desk.messages.sent and desk.window.status_label.text() == (
        "Уже нет в проекте: № 2. Нажмите «Убрать удалённые» над списком и отправьте снова.")
    desk.window.local.attached.gone_button.click()
    assert listed(desk) == ["1: Рамка «Вход»"]
    write(desk, "Сдвинь " + link_text("2: Рамка", observation_url("seen-b")))
    desk.window.send_button.click()
    assert not desk.messages.sent and desk.window.status_label.text() == (
        "В тексте осталась ссылка на убранный объект «2: Рамка». Удалите её из текста.")


def test_deleted_frames_are_taken_out_of_their_set(desk):
    desk.messages.show(agent("разметка меню"))
    desk.selector.names = {str(index): f"Поле {index}" for index in range(30)}
    desk.selector.selection = tuple(desk.selector.names)
    desk.workspace.attach_current(desk.main)
    button = desk.window.local.attached.gone_button
    assert not button.isVisible()
    del desk.selector.names["0"]
    desk.window.send_button.click()
    assert not desk.messages.sent and "№ 1 (1 из 30)" in desk.window.status_label.text()
    assert button.isVisible()
    button.click()
    assert listed(desk) == ["1: Набор: 29 рамок"] and desk.window.editor.toPlainText() == "1: Набор: 29 рамок"
    assert not button.isVisible() and not desk.window.status_label.isVisible()
    desk.window.send_button.click()
    assert desk.messages.sent[0].text == "[1: Набор: 29 рамок]" and desk.messages.sent[0].objects[0]["count"] == 29
    desk.messages.refused.emit(1, "Не удалось сохранить изменение. Повторите.")

    desk.selector.names = {"5": "Поле 5"}
    desk.window.refresh()
    button.click()
    assert listed(desk) == ["1: Рамка «Поле 5»"] and desk.window.editor.toPlainText() == "1: Рамка"


def test_a_model_problem_leads_to_connections_and_keeps_the_draft(desk):
    desk.messages.show(replace(screph(hint="Нужен ключ"), configure_model=lambda: desk.opened.append("models")))
    write(desk, "Разметь меню")
    assert desk.window.hint_label.text() == "Нужен ключ" and visible(desk) == {"send_button", "setup_button"}
    desk.window.setup_button.click()
    assert desk.opened == ["models"] and desk.draft.text == "Разметь меню"
    desk.messages.show(screph())
    assert visible(desk) == {"send_button"} and desk.draft.text == "Разметь меню"


def test_without_agents_the_window_leads_to_their_setup(desk):
    desk.messages.show()
    write(desk, "Разметь меню")
    desk.messages.ready = False
    desk.window.refresh()
    assert not visible(desk)  # who is there is not known yet
    desk.messages.ready = True
    desk.window.refresh()
    assert visible(desk) == {"setup_button", "connect_button"} and "Текст" in desk.window.hint_label.text()
    desk.window.setup_button.click()
    desk.window.connect_button.click()
    assert desk.opened == ["screph", "connect"]
    desk.window.task_kind.setCurrentIndex(1)
    assert visible(desk) == {"open_task"}  # Screph Code has its own agent
    desk.window.task_kind.setCurrentIndex(0)
    desk.messages.show(agent("на связи с 14:02"))
    assert visible(desk) == {"send_button"} and desk.draft.text == "Разметь меню"
    desk.messages.show(screph("разметка меню", conversation="d1"), agent("на связи с 14:02"), screph())
    choose(desk, "Агент Screph · разметка меню")
    desk.messages.show()  # switched off
    assert visible(desk) == {"setup_button", "connect_button"} and desk.draft.text == "Разметь меню"


def test_an_agent_that_comes_later_does_not_take_the_message_over(desk):
    write(desk, "Для агента Screph")
    desk.window._timer.timeout.emit()  # some seconds later
    desk.messages.show(agent("на связи с 14:02"), screph())
    assert desk.window.recipient.currentText() == "Агент Screph · новый диалог"


def test_the_message_goes_to_the_agent_the_person_saw(desk):
    window, messages = desk.window, desk.messages
    messages.show(agent("разметка меню"), agent("вёрстка", session="s2", name="Codex"))
    write(desk, "Claude, сдвинь")
    messages.show(agent("вёрстка", session="s2", name="Codex"))  # the first agent has gone meanwhile
    assert window.recipient.currentText().startswith("Claude Code")

    messages.show(agent("разметка меню"), agent("вёрстка", session="s2", name="Codex"))
    window.recipient.setCurrentIndex(1)
    desk.attach(a="Вход")
    show_on_frame(desk, a=(10, 40, 50, 30))
    window.send_button.click()
    window.choose_agent()  # a command of another window while the pictures are being checked
    desk.until(lambda: messages.sent)
    assert messages.sent[0].recipient.agent == "Codex"


def test_the_agent_of_screph_takes_a_message_as_the_others_do(desk):
    window, messages = desk.window, desk.messages
    menu = screph("разметка меню", conversation="d1", hint="прочтёт на ближайшем шаге")
    messages.show(menu, screph())
    desk.attach(**{str(index): f"Поле {index}" for index in range(20)})
    show_on_frame(desk, **{"3": (10, 40, 50, 30)})
    write(desk, "Сдвинь")
    assert window.hint_label.text() == "прочтёт на ближайшем шаге" and not window.task_kind.isVisible()
    assert visible(desk) == {"send_button"} and window.pictures.summary.text() == "2, получит Агент Screph"
    window.send_button.click()
    desk.until(lambda: messages.sent)
    (sent,) = messages.sent
    assert (sent.recipient.conversation_id, len(sent.objects), len(sent.images)) == ("d1", 20, 2)
    messages.save(4)
    assert window.status_label.text() == "Сообщение № 4 сохранено. Агент Screph прочтёт на ближайшем шаге."
    window.dialogue_button.click()  # its window needs no Selector
    assert messages.shown == ["d1"]

    choose(desk, "Агент Screph · новый диалог")
    write(desk, "Проверь имена")
    assert window.task_kind.isVisible() and not window.dialogue_button.isVisible()
    window.send_button.click()
    messages.save(1, conversation_id="d2", title="Проверь имена")
    assert window.recipient.currentText() == "Агент Screph · Проверь имена" and not window.task_kind.isVisible()
    names = screph("Проверь имена", conversation="d2")
    messages.show(names, menu, screph())
    assert window.recipient.currentIndex() == 0 and window.dialogue_button.isVisible()

    write(desk, "И подписи")
    messages.show(menu, screph())  # the person has closed its window
    assert window.recipient.currentText() == "Агент Screph · Проверь имена" and "недоступен" in window.hint_label.text()
    assert "phrase_button" not in visible(desk)
    messages.show(names, menu, screph())
    assert window.hint_label.text() == "прочтёт сразу"


def test_a_new_message_goes_first_to_the_one_written_to_last(desk):
    claude, menu = agent("разметка меню", conversation="c1"), screph("разметка меню", conversation="d1")
    desk.messages.show(claude, menu)
    choose(desk, "Агент Screph")
    write(desk, "Сдвинь")
    reopen(desk)
    assert desk.window.recipient.currentIndex() == 1
    desk.window.send_button.click()
    desk.messages.save(1)
    desk.messages.show(menu, claude)
    assert desk.window.recipient.currentIndex() == 0
    desk.messages.show(claude, menu)  # written to from the window of its dialogue
    assert desk.window.recipient.currentIndex() == 1
    reopen(desk)
    assert desk.window.recipient.currentIndex() == 0


def test_the_answer_comes_after_the_window_is_closed(desk):
    window, messages = desk.window, desk.messages
    messages.show(agent("разметка меню"))
    write(desk, "Первое")
    window.send_button.click()
    window.close()
    messages.save(1)
    assert not desk.draft.text and not window.isVisible()
    desk.workspace.show_review(desk.main)
    assert "№ 1" in window.status_label.text() and window.editor.isEnabled()

    write(desk, "Второе")
    window.send_button.click()
    desk.attach(a="Вход")  # from another window
    messages.save(2)
    assert desk.draft.text == "Второе" and "№ 2" in window.status_label.text() and "изменился" in window.status_label.text()

    window.send_button.click()
    desk.workspace.cleanup()
    messages.save(3)
    assert desk.draft.text == "Второе"


def test_a_message_that_did_not_leave_brings_its_window_back(desk):
    window, messages = desk.window, desk.messages
    messages.show(agent("разметка меню"))
    write(desk, "Сдвинь")
    window.send_button.click()
    window.close()
    messages.refused.emit(1, "Сообщение длиннее 16000 знаков. Сократите текст.")
    assert window.isVisible() and "длиннее" in window.status_label.text() and window.editor.isEnabled()

    window.send_button.click()
    window.close()
    assert desk.workspace.begin(desk.main)  # the person is choosing objects when the answer comes
    messages.refused.emit(2, "Не удалось сохранить изменение. Повторите.")
    assert not window.isVisible()
    desk.workspace.picker.cancel()
    desk.until(window.isVisible)
    assert "Повторите" in window.status_label.text()

    window.send_button.click()
    window.close()
    chat, taken = QWidget(), []  # objects are chosen for the support chat of another window
    assert desk.workspace.begin(desk.main, origin_chat=chat, return_to_origin=lambda ids: taken.append(ids) or True)
    messages.refused.emit(3, "Не удалось сохранить изменение. Повторите.")
    desk.workspace.picker.cancel()
    desk.until(window.isVisible)
    assert taken == [()]

    window.send_button.click()
    window.close()
    desk.workspace.cleanup()
    messages.refused.emit(4, "Не удалось сохранить изменение. Повторите.")
    assert not window.isVisible()


def test_the_message_is_written_and_sent_from_the_keyboard(desk):
    window, editor = desk.window, desk.window.editor
    desk.messages.show(agent("разметка меню"), screph())
    desk.attach(a="Вход")
    show_on_frame(desk, a=(10, 40, 50, 30))
    write(desk, "Сдвинь")
    editor.setFocus()
    QTest.keyClick(editor, Qt.Key.Key_Tab)
    assert desk.draft.text == "Сдвинь" and window.local.pick_button.hasFocus()
    order, item = [], window.pictures.switch
    while item is not window.close_button:
        item = item.nextInFocusChain()
        order.append(item)
    assert [item for item in order if isinstance(item, QToolButton) and window.pictures.isAncestorOf(item)] == [
        button for thumbnail in thumbnails(desk) for button in thumbnail.parentWidget().findChildren(QToolButton)]

    window.pictures.switch.click()
    for key in (Qt.Key.Key_Return, Qt.Key.Key_Return, Qt.Key.Key_Enter):
        QTest.keyClick(editor, key, Qt.KeyboardModifier.ControlModifier)
    assert len(desk.messages.sent) == 1  # the others came while it was being saved
    assert "Ctrl+Enter" in editor.placeholderText()
    desk.messages.refused.emit(1, "Не удалось сохранить изменение. Повторите.")
    choose(desk, "Агент Screph")
    window.task_kind.setCurrentIndex(1)
    staged = []
    desk.workspace.agent_handoff.stage = lambda: staged.append("code")
    QTest.keyClick(editor, Qt.Key.Key_Enter, Qt.KeyboardModifier.ControlModifier)
    assert len(staged) == 1 and len(desk.messages.sent) == 1


def test_enter_outside_the_field_presses_no_button(desk):
    desk.messages.show(agent("разметка меню"))
    desk.attach(a="Вход")
    write(desk, "Сдвинь")
    names = desk.window.local.attached.list
    names.item(0).setSelected(True)
    QTest.keyClick(names, Qt.Key.Key_Return)
    QTest.keyClick(desk.window.recipient, Qt.Key.Key_Return)
    assert len(desk.draft.objects) == 1 and not desk.messages.sent and desk.window.isVisible()


def test_the_person_sees_what_the_agent_will(desk):
    desk.messages.show(agent("разметка меню"))
    desk.selector.names = {"a": "Вход", "b": "Выход", **{str(index): f"Поле {index}" for index in range(3)}}
    desk.selector.selection = tuple(desk.selector.names)
    desk.workspace.attach_current(desk.main)
    details = desk.window.review.details_for(desk.draft.objects[0].id)
    assert details["count"] == 5 and [item["label"] for item in details["members"]][:2] == ["Рамка «Вход»", "Рамка «Выход»"]
    assert "target" not in json.dumps(details)
    assert desk.draft.context.runtime is not None and desk.window.review.computer_text() == ""  # it stays here
    desk.window.set_recipient("support")
    assert "Вход" not in json.dumps(desk.window.review.details_for(desk.draft.objects[0].id), ensure_ascii=False)
    desk.window.insert_context_references((desk.draft.objects[0].id,))
    assert desk.window.review.computer_text().startswith("О компьютере: ")


def show_on_frame(desk, **bounds):
    """The attached frames lie on one image. The owner gives a new copy of it on every call."""
    desk.selector.image = QImage(400, 300, QImage.Format.Format_RGB32)
    desk.selector.image.fill(QColor("#808080"))
    desk.selector.bounds = bounds
    desk.window.refresh()
    until_ready(desk)


def until_ready(desk):
    desk.until(lambda: not desk.window.pictures.preparing)
    desk.app.processEvents()  # Qt shows what has been added to a layout in the next turn


def thumbnails(desk):
    return [button for button in desk.window.pictures.findChildren(QToolButton, "feedbackMessagePicture")
            if button.isVisible()]


def remove_picture(desk, index):
    [button for button in desk.window.pictures.findChildren(QToolButton, "feedbackRemovePicture")
     if button.isVisible()][index].click()
    until_ready(desk)


def test_exactly_the_shown_pictures_are_sent(desk):
    pictures, messages = desk.window.pictures, desk.messages
    messages.show(agent("разметка меню"), screph())
    choose(desk, "Агент Screph")
    desk.window.task_kind.setCurrentIndex(1)
    desk.attach(a="Вход", b="Выход")
    show_on_frame(desk, a=(10, 40, 50, 30), b=(200, 40, 50, 30))
    assert not pictures.isVisible()  # Screph Code does not take them this way
    desk.window.choose_agent()
    until_ready(desk)
    assert len(thumbnails(desk)) == 3 and pictures.summary.text() == "3, получит Claude Code"
    remove_picture(desk, 2)
    assert len(thumbnails(desk)) == 2 and pictures.summary.text() == "2, получит Claude Code, убрано: 1"
    pictures.return_button.click()
    until_ready(desk)
    assert len(thumbnails(desk)) == 3 and not pictures.return_button.isVisible()
    remove_picture(desk, 2)

    write(desk, "Сдвинь")
    desk.window.send_button.click()
    desk.until(lambda: messages.sent)
    assert [(item["kind"], item["objects"], item["frame"]) for item in messages.sent[0].images] == [
        ("overview", (1, 2), {"frame_ref": "f1"}), ("object", (1,), {"frame_ref": "f1"})]
    assert [item["data"] for item in messages.sent[0].images] == [item.data for item in pictures.shown]
    assert MessageImage(**messages.sent[0].images[0]).kind == "overview"  # so the port reads them
    messages.save(1)
    assert not pictures.isVisible() and not pictures.shown

    desk.attach(a="Вход", b="Выход")  # the next message starts with all its pictures
    until_ready(desk)
    assert len(thumbnails(desk)) == 3
    pictures.switch.click()
    assert not thumbnails(desk) and pictures.summary.text() == "не уйдут"
    desk.window.send_button.click()
    assert messages.sent[1].images == []
    messages.refused.emit(2, "Не удалось сохранить изменение. Повторите.")
    pictures.switch.click()
    until_ready(desk)
    assert len(thumbnails(desk)) == 3
    show_on_frame(desk, a=(10, 40, 60, 30))
    pictures.switch.click()
    pictures.switch.click()
    pictures.switch.click()  # off again while they are being made
    desk.window.send_button.click()
    assert len(messages.sent) == 3 and messages.sent[2].images == []


def test_the_person_knows_beforehand_that_pictures_are_not_allowed(desk):
    window, pictures = desk.window, desk.window.pictures
    desk.messages.show(screph("разметка меню", conversation="d1", pictures=False), agent("на связи с 14:02"))
    write(desk, "Сдвинь")
    assert window.send_button.text() == "Отправить" and not pictures.isVisible()
    desk.attach(a="Вход")
    show_on_frame(desk, a=(10, 40, 50, 30))
    assert pictures.isVisible() and not thumbnails(desk) and not pictures.switch.isEnabled()
    assert pictures.summary.text() == "не уйдут: картинки не разрешены в настройках агента Screph"
    assert window.send_button.text() == "Отправить без картинок"
    choose(desk, "Claude Code")
    until_ready(desk)
    assert len(thumbnails(desk)) == 2 and pictures.switch.isEnabled() and window.send_button.text() == "Отправить"
    choose(desk, "Агент Screph")
    assert not thumbnails(desk)
    window.send_button.click()
    (sent,) = desk.messages.sent
    assert len(sent.objects) == 1 and sent.images == []


def test_pictures_stay_refused_until_the_next_message(desk):
    pictures = desk.window.pictures
    desk.messages.show(agent("разметка меню"))
    desk.attach(a="Вход", b="Выход")
    show_on_frame(desk, a=(10, 40, 50, 30), b=(200, 40, 50, 30))
    for left in (2, 1, 0):
        remove_picture(desk, 0)
        assert len(thumbnails(desk)) == left
    assert pictures.summary.text() == "не уйдут" and not pictures.switch.isChecked()
    for item in desk.draft.objects:
        desk.draft.remove(item.id)
    desk.attach(a="Вход")
    until_ready(desk)
    assert not thumbnails(desk) and not pictures.switch.isChecked()  # the person has not said otherwise
    pictures.switch.click()
    until_ready(desk)
    assert len(thumbnails(desk)) == 2


def test_a_file_for_support_stays_with_the_draft(desk):
    desk.messages.show(agent("разметка меню"))
    desk.draft.set_image_file_path("C:/снимок.png")
    write(desk, "Сдвинь рамку")
    assert desk.window.hint_label.text() == "прочтёт сразу\nФайл для поддержки агенту не уйдёт."
    desk.window.send_button.click()
    desk.messages.save(1)
    assert "№ 1" in desk.window.status_label.text()
    assert not desk.draft.text and desk.draft.image_file_path == "C:/снимок.png"


def test_the_window_of_selector_gives_the_dialogue_and_the_microphone(desk, monkeypatch):
    window, opened = desk.window, []
    monkeypatch.setattr("ui_common.agent_ui_hooks.agent_ui_hooks",
                        lambda: SimpleNamespace(open_agent_conversation=lambda *place: opened.append(place)))
    desk.messages.show(agent("разметка меню", conversation="c1"))
    write(desk, "Сдвинь")
    window.send_button.click()
    desk.messages.save(1)
    assert not window.dialogue_button.isVisible() and window.local.dictation is None
    desk.main.ui_manager = recorder = Recorder()
    desk.workspace.use_selector(desk.main)
    window.refresh()
    window.dialogue_button.click()
    assert opened == [(desk.main, "c1")]

    dictation = window.local.dictation
    dictation.button.click()
    recorder.say(dictation, True)
    write(desk, "Сдвинь")
    QTest.keyClick(window.editor, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
    assert not window.send_button.isEnabled() and len(desk.messages.sent) == 1  # the words are still to come
    dictation.insert("рамку")
    recorder.say(None, False)
    assert window.send_button.isEnabled() and "рамку" in desk.draft.text
    desk.main.hide()
    window.refresh()
    assert window.local.dictation is None and not window.dialogue_button.isVisible()


class Recorder(QObject):
    """The recorder of a Selector window, as far as a message field needs it."""

    editor_activity_changed = Signal(bool)

    def __init__(self):
        super().__init__()
        self.voice_annotation_handler, self.current_request = self, None

    def can_dictate(self):
        return True

    def dictate_message(self, _dictation):
        pass

    def forget_dictation(self, _dictation):
        pass

    def say(self, dictation, active):
        self.current_request = SimpleNamespace(consumer_context=dictation)
        self.editor_activity_changed.emit(active)


def test_the_hidden_page_does_not_widen_the_shown_one(desk):
    stack, wide = desk.window.stack, QWidget()
    narrow = stack.minimumSizeHint().width()
    wide.setMinimumWidth(narrow + 500)
    desk.window.support_layout.addWidget(wide)
    desk.window.set_recipient("support")
    desk.app.processEvents()
    assert stack.minimumSizeHint().width() >= narrow + 500
    choose(desk, "Агент Screph")
    assert stack.minimumSizeHint().width() == narrow


def test_a_changed_picture_waits_until_the_person_sees_it(desk):
    pictures, messages, window = desk.window.pictures, desk.messages, desk.window
    messages.show(agent("разметка меню"))
    desk.attach(a="Вход")
    show_on_frame(desk, a=(10, 40, 50, 30))
    write(desk, "Сдвинь")
    desk.selector.image.fill(QColor("#ff0000"))
    seen = pictures.shown
    window.send_button.click()
    assert not window.editor.isEnabled() and not window.send_button.isEnabled()
    assert window.status_label.text() == "Проверяю картинки…"
    window.close()
    until_ready(desk)
    assert not messages.sent and pictures.shown != seen and "обновились" in window.status_label.text()
    assert window.isVisible() and window.editor.isEnabled() and window.send_button.isEnabled()
    window.send_button.click()
    desk.until(lambda: messages.sent)
    assert [item["data"] for item in messages.sent[0].images] == [item.data for item in pictures.shown]


def test_the_message_leaves_though_the_window_is_closed_meanwhile(desk):
    desk.messages.show(agent("разметка меню"))
    desk.attach(a="Вход")
    show_on_frame(desk, a=(10, 40, 50, 30))
    write(desk, "Сдвинь")
    desk.window.send_button.click()
    desk.window.close()
    desk.until(lambda: desk.messages.sent)
    assert len(desk.messages.sent[0].images) == 2
    desk.messages.save(1)
    assert not desk.draft.objects

    desk.workspace.show_review(desk.main)
    desk.attach(a="Вход")
    desk.window.send_button.click()  # while its first pictures are being made
    desk.workspace.cleanup()
    for _ in range(50):
        desk.app.processEvents()
        time.sleep(0.01)
    assert len(desk.messages.sent) == 1


def test_a_picture_opens_as_it_will_be_sent(desk):
    desk.messages.show(agent("разметка меню"))
    desk.attach(a="Вход")
    show_on_frame(desk, a=(10, 40, 50, 30))
    thumbnails(desk)[1].click()
    preview = desk.window.pictures.preview
    assert preview.isVisible() and preview._canvas.image == QImage.fromData(desk.window.pictures.shown[1].data)
    desk.window.close()
    assert not preview.isVisible()
