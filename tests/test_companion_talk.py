"""The talk beside the character: a draft is not lost, the Canvas stays usable, the bubble does not jump."""

from dataclasses import replace
import os

import pytest
from PySide6.QtCore import QObject, QRect, Qt, Signal
from PySide6.QtWidgets import QMenu, QPushButton, QWidget

from screen_selector.selector.ui.canvas.companion_talk import CompanionTalk, TalkChoices, TalkFacts, fill_talk_menu

FACTS = TalkFacts("Claude Code", "работает · прочтёт при следующем обращении к Screph",
                  "Сдвинул **левый край** на 12 px.", "03:08", can_stop=True)


@pytest.fixture
def talk(qtbot):
    host = QWidget()
    qtbot.addWidget(host)
    host.resize(900, 600)
    host.canvas = QPushButton(host)
    host.canvas.setGeometry(0, 0, 120, 60)
    host.show()
    qtbot.waitExposed(host)
    talk = CompanionTalk(host, host)
    talk.host, talk.sent_texts, talk.closes = host, [], []
    talk.submitted.connect(talk.sent_texts.append)
    talk.closed.connect(lambda: talk.closes.append(True))
    talk.place(QRect(400, 260, 90, 150))
    return talk


def test_a_text_is_sent_once_and_a_refused_one_stays(talk, qtbot):
    talk.open("agent:1", FACTS)
    assert talk.is_open()
    qtbot.keyClick(talk.field, Qt.Key.Key_Return)
    assert not talk.sent_texts
    talk.field.insertPlainText("Сдвинь")  # QTest aborts the process on Cyrillic keys
    qtbot.keyClick(talk.field, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
    talk.field.insertPlainText("ещё")
    qtbot.keyClick(talk.field, Qt.Key.Key_Return)
    qtbot.keyClick(talk.field, Qt.Key.Key_Return)
    assert talk.sent_texts == ["Сдвинь\nещё"]
    talk.sent(False, "Агент ушёл.")
    assert talk.field.toPlainText() == "Сдвинь\nещё" and talk._problem.text() == "Агент ушёл."
    talk.update(FACTS)
    assert talk.field.toPlainText() == "Сдвинь\nещё"
    qtbot.keyClick(talk.field, Qt.Key.Key_Return)
    talk.sent(True)
    assert len(talk.sent_texts) == 2 and not talk.field.toPlainText() and talk._problem.isHidden()


def test_a_draft_belongs_to_its_agent_and_a_click_beside_closes(talk, qtbot):
    talk.open("agent:1", FACTS)
    talk.field.setPlainText("Для первого")
    qtbot.mouseClick(talk.field.viewport(), Qt.MouseButton.LeftButton)
    assert talk.is_open()
    clicked = []
    talk.host.canvas.clicked.connect(lambda: clicked.append(True))
    qtbot.mouseClick(talk.host.canvas, Qt.MouseButton.LeftButton)
    assert not talk.is_open() and talk.closes == [True] and clicked == [True]  # the click is not eaten
    talk.open("screph:2", TalkFacts(refusal="Агент остановлен."))
    assert not talk.field.toPlainText() and not talk.field.isEnabled() and not talk._problem.isHidden()
    talk.update()
    assert talk.field.isEnabled() and talk._problem.isHidden()  # it works again
    talk.open("agent:1")
    assert talk.field.toPlainText() == "Для первого" and talk.field.isEnabled()
    qtbot.keyClick(talk.field, Qt.Key.Key_Escape)
    assert not talk.is_open()


def test_the_bubble_keeps_its_side_and_covers_neither_the_figure_nor_the_target(talk):
    talk.open("agent:1", FACTS)
    figure = QRect(400, 260, 90, 150)
    first = talk.bubble.geometry()
    assert first.left() > figure.right() and talk.host.rect().contains(first)
    talk.place(figure, [first.adjusted(0, 0, -50, 0)])  # the target is there now
    left = talk.bubble.geometry()
    assert left.right() < figure.left()
    talk.place(figure.translated(6, 3))
    assert talk.bubble.geometry().right() < figure.left()  # the right side is free again, but this one is good
    for corner in (QRect(0, 0, 90, 150), QRect(810, 450, 90, 150)):
        talk.place(corner)
        assert talk.host.rect().contains(talk.bubble.geometry())
        assert not talk.bubble.geometry().intersects(corner)


class _Recorder(QObject):
    """Neither a microphone nor a service: only what ``MessageDictation`` asks of the Selector."""

    editor_activity_changed = Signal(bool)

    def __init__(self, ready):
        super().__init__()
        self.voice_annotation_handler, self.ready, self.asked = self, ready, []

    def can_dictate(self):
        return self.ready

    def dictate_message(self, dictation):
        self.asked.append(dictation)

    def forget_dictation(self, dictation):
        pass

    def auto_finalize_if_pending(self):
        pass

    def finish_out_of_sight(self):
        pass


def test_the_bubble_names_the_agent_and_its_buttons_work(talk, qtbot):
    voiced = CompanionTalk(talk.host, talk.host, recorder=_Recorder(True))
    sent, asked = [], []
    voiced.submitted.connect(sent.append)
    for signal, name in ((voiced.dialogue_requested, "chat"), (voiced.stop_requested, "stop"),
                         (voiced.connection_requested, "connect")):
        signal.connect(lambda name=name: asked.append(name))
    voiced.open("agent:1", FACTS)
    assert (voiced._name.text(), voiced._state.text()) == (FACTS.name, FACTS.state)
    assert voiced._answer.toPlainText() == "Сдвинул левый край на 12 px." and voiced._at.text() == "03:08"
    voiced.field.setPlainText("Сравни")
    voiced.dictation.recording = True
    voiced.dictation.recording_changed.emit(True)
    qtbot.keyClick(voiced.field, Qt.Key.Key_Return)
    assert not sent and not voiced._send.isEnabled()
    voiced.dictation.recording = False
    voiced.dictation.recording_changed.emit(False)
    for button in (voiced._send, voiced._dialogue, voiced._stop):
        qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    assert sent == ["Сравни"] and asked == ["chat", "stop"]
    voiced.forget_sent("agent:1", "Сравни")
    voiced.update(replace(FACTS, note="Отправлено"))
    assert voiced._note.isVisible() and voiced._answer.isVisible()  # the answer stays beside the news of the message
    voiced.update(TalkFacts("Claude Code", "спрашивает: Подвинуть? " * 20, "Подвинуть?", waits=True))
    assert voiced._note.isHidden() and voiced._stop.isHidden() and voiced._dialogue.text() == "Ответить в чате"
    assert len(voiced._state.text()) <= 100 < len(voiced._state.toolTip())
    voiced.update(TalkFacts("Claude Code", "ждёт вашего ответа", "Подвинуть?", asks=True, waits=True))
    assert voiced._dialogue.text() == "Открыть чат" and voiced.field.placeholderText() == "Ответить агенту"
    voiced.update(TalkFacts("Скреп", refusal="Писать пока некому.", nobody=True))
    assert voiced._composer.isHidden()
    qtbot.mouseClick(voiced._connect, Qt.MouseButton.LeftButton)
    assert asked[-1] == "connect"
    voiced.close()


def test_a_long_answer_scrolls_and_the_selection_takes_one_line(talk, qtbot):
    talk.open("agent:1", FACTS)
    short = talk.bubble.height()
    talk.update(TalkFacts("Claude Code", answer="Считаю маску. " * 200))
    bar = talk._answer.verticalScrollBar()
    qtbot.waitUntil(lambda: bar.maximum() > 0)
    assert talk.host.rect().contains(talk.bubble.geometry())
    talk.update(FACTS)
    qtbot.waitUntil(lambda: talk.bubble.height() == short)
    talk.set_selection(("Файл " * 80, "Рамка"))
    qtbot.waitUntil(lambda: talk.bubble.height() > short)
    assert talk._selection.text().endswith("…") and talk._selection.toolTip().endswith("Рамка")
    talk.set_selection(())
    qtbot.waitUntil(lambda: talk.bubble.height() == short)


@pytest.mark.parametrize("size", ((240, 600), (320, 260), (1800, 400)))
def test_the_bubble_stays_inside_a_narrow_and_a_wide_canvas(talk, size):
    talk.host.resize(*size)
    talk.open("agent:1", replace(FACTS, refusal="Агент ушёл. " * 6))
    for x in (0, size[0] // 2 - 45, size[0] - 90):
        talk.place(QRect(x, size[1] - 150, 90, 150))
        assert talk.host.rect().contains(talk.bubble.geometry())


def test_the_minimap_beside_the_figure_leaves_the_buttons_free(talk):
    talk.host.resize(541, 420)
    figure, minimap = QRect(450, 2, 20, 24), QRect(338, 33, 180, 120)
    talk.open("agent:1", FACTS)
    talk.place(figure, [minimap])
    assert not talk.bubble.geometry().intersects(minimap) and talk.host.rect().contains(talk.bubble.geometry())


def test_a_late_answer_finds_its_agent_and_forgetting_leaves_nothing(talk, qtbot):
    talk.open("agent:1")
    talk.field.setPlainText("Первому")
    qtbot.keyClick(talk.field, Qt.Key.Key_Return)
    talk.open("agent:2")
    talk.field.setPlainText("Второму")
    assert not talk.field.isReadOnly()
    talk.open("agent:1")
    assert talk.field.toPlainText() == "Первому" and talk.field.isReadOnly()  # still on its way
    talk.close()
    talk.forget_sent("agent:1", "Первому")
    talk.forget_sent("agent:2", "Другой текст")
    talk.open("agent:1")
    assert not talk.field.toPlainText() and not talk.field.isReadOnly()
    talk.open("agent:2")
    assert talk.field.toPlainText() == "Второму"
    talk.open("agent:1", FACTS)
    talk.set_selection(("Точка",))
    talk.forget()
    assert not talk.is_open() and not talk._selection.text() and not talk._selection.accessibleName()
    assert not talk._answer.toPlainText() and not talk._name.text()
    talk.open("agent:2")
    assert not talk.field.toPlainText()


def test_late_words_go_to_their_agent_and_nowhere_after_forgetting(talk):
    voiced = CompanionTalk(talk.host, talk.host, recorder=_Recorder(True))
    for forget in (False, True):
        voiced.open("agent:1", voice=True)
        voiced.dictation.recording = True
        voiced.open("agent:2")
        if forget:
            voiced.forget()
        voiced.dictation.recording = False
        voiced.dictation.insert("сказано первому")
        assert not voiced.field.toPlainText()
        voiced.open("agent:1")
        assert voiced.field.toPlainText() == ("" if forget else "сказано первому")
        voiced.field.clear()
        voiced.close()


@pytest.mark.parametrize("ready", (True, False))
def test_a_voice_talk_begins_with_a_recording_or_with_the_reason(talk, ready):
    recorder = _Recorder(ready)
    voiced = CompanionTalk(talk.host, talk.host, recorder=recorder)
    voiced.place(QRect(400, 260, 90, 150))
    voiced.open("agent:1", TalkFacts(refusal="Агент остановлен."), voice=True)
    assert not recorder.asked and not voiced.dictation.button.isEnabled()
    voiced.close()
    voiced.open("agent:1", voice=True)
    assert recorder.asked == ([voiced.dictation] if ready else [])
    assert voiced._problem.isHidden() == ready
    voiced.close()
    assert talk.dictation is None


def test_the_menu_tells_one_change(qtbot):
    host = QWidget()
    qtbot.addWidget(host)
    menu, told = QMenu(host), []
    fill_talk_menu(menu, TalkChoices(voice_refusal="Нет микрофона."), told.append)
    actions = {action.objectName(): action for action in menu.findChildren(type(menu.addAction("")))}
    assert not actions["companionTalkInput_voice"].isEnabled()
    actions["companionTalk_speak"].trigger()
    actions["companionTalk_memories"].trigger()
    assert told == [TalkChoices(speak=True, voice_refusal="Нет микрофона."),
                    TalkChoices(memories=False, voice_refusal="Нет микрофона.")]


def test_a_picture_for_a_look(talk, qtbot):
    folder = os.environ.get("SCREPH_TALK_PICTURES")
    if not folder:
        pytest.skip("only for a look at the drawing")
    talk.host.setStyleSheet("")
    voiced = CompanionTalk(talk.host, talk.host, recorder=_Recorder(True))
    voiced.place(QRect(400, 260, 90, 150))
    voiced.open("agent:1", FACTS)
    for name, selection in (("empty", ()), ("selected", ("Кнопка входа", "Логотип"))):
        voiced.set_selection(selection)
        qtbot.wait(100)
        assert voiced.bubble.grab().save(os.path.join(folder, name + ".png"))
    voiced.field.setPlainText("Левый край сдвинь ещё на два пикселя, нижний оставь как есть")
    qtbot.wait(100)
    assert talk.host.grab().save(os.path.join(folder, "talk.png"))
    voiced.close()
