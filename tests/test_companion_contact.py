"""A user can catch the companion without routing a Canvas gesture into the conversation."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, Qt, Signal
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication, QHBoxLayout, QWidget

from screen_selector.local_state_service import SelectorLocalStateService
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.selector.ui.canvas.companion import CanvasCompanion
from screen_selector.selector.ui.canvas.companion_contact import figure_rect, touches_robot
from screen_selector.selector.ui.canvas.companion_speech import CompanionSpeech
from tests.test_agent_remarks import commands, folder_manager, program, scene, selector
from tests.test_agent_messages_port import CLAUDE


class _Projection(QObject):
    anchors_changed = Signal()
    agent_chosen = Signal(str)

    def shown_key(self):
        return self.lines[0].place.agent_key


class _Canvas(QWidget):
    presses = 0

    def mousePressEvent(self, event):
        self.presses += 1
        event.accept()


@pytest.fixture
def companion(scene, commands, monkeypatch, tmp_path, qtbot):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    main = scene.main
    main.canvas_controller = commands.canvas
    main.resize(940, 620)
    pane = QWidget(main)
    main.setCentralWidget(pane)
    host = QWidget(pane)
    host.setGeometry(0, 26, 900, 590)
    pane.top_row = QWidget(pane)
    pane.top_row.setGeometry(0, 0, 900, 24)
    row = QHBoxLayout(pane.top_row)
    row.setContentsMargins(0, 0, 0, 0)
    pane.set_status_widget = row.addWidget
    canvas = _Canvas(host)
    canvas.setMouseTracking(True)  # CanvasWidgetView also delivers moves with no button down
    canvas.resize(900, 590)
    pane.canvas_view = canvas
    controls = QWidget(main)
    QHBoxLayout(controls)
    main.canvas_workspace = SimpleNamespace(controls_widget=controls, primary_pane=lambda: pane)
    main.canvas_map_layer = SimpleNamespace(minimap=None)
    main.capture_bridge = SimpleNamespace(pending_frame_publication=lambda: None)
    view = _Projection(main)
    view.lines = [SimpleNamespace(place=scene.place, text="кадр 3 · прочитан")]
    with qtbot.waitExposed(main, timeout=30000):
        main.show()
    owner = CanvasCompanion(main, agent_view=view, agent=scene.places.companion_agent(view))
    owner.button.setChecked(True)
    owner._timer.stop()
    owner.actor.place(QPointF(400, 300), base_scale=1.)
    owner.actor.advance_frame(.1)
    monkeypatch.setattr(owner.contact.speech, "say", Mock())
    monkeypatch.setattr(owner.contact.speech, "stop", Mock())
    yield owner
    owner.cleanup()


def _point(owner):
    actor = owner.actor
    center = actor.robot.mapToScene(QPointF(0, 0))
    return actor.viewport().mapToGlobal(actor.mapFromScene(center))


def test_hover_click_and_drawing_have_distinct_owners(companion, qtbot):
    contact, actor = companion.contact, companion.actor
    from screen_selector.selector.ui.canvas.companion_focus import WORK_SCALE
    companion.flight.go(QPointF(200, 200), WORK_SCALE)
    companion.flight.setCurrentTime(400)
    assert companion.flight.moving
    canvas = contact.canvas
    point = _point(companion)
    assert companion.pane.childAt(companion.pane.mapFromGlobal(point)) is canvas
    local = canvas.mapFromGlobal(point)
    assert touches_robot(actor, point)
    corner = figure_rect(actor).topLeft() + QPoint(2, 2)
    assert not touches_robot(actor, companion.pane.mapToGlobal(corner))
    qtbot.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=canvas.mapFrom(companion.pane, corner))
    assert canvas.presses == 1 and contact.talk is None
    move = QMouseEvent(QEvent.Type.MouseMove, QPointF(local), QPointF(point), Qt.MouseButton.NoButton,
                       Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(canvas, move)
    assert not contact._holding
    hover = QMouseEvent(QEvent.Type.MouseMove, QPointF(local), QPointF(point), Qt.MouseButton.NoButton,
                        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(canvas, hover)
    assert contact._holding and actor.gaze_target.identity == "person" and not companion.flight.moving
    qtbot.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=local)
    assert canvas.presses == 1 and contact.talk.is_open()
    assert contact.talk.bubble.isVisible()
    contact.talk.field.setPlainText("Сравни")
    companion._follow()
    assert companion.actor is actor and actor.gaze_target.identity == "person"
    qtbot.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=local)
    assert not contact.talk.is_open() and canvas.presses == 1
    qtbot.waitUntil(lambda: not contact._just_closed)
    qtbot.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=local)
    assert contact.talk.field.toPlainText() == "Сравни"
    companion.reset_agent()
    assert not contact.talk.is_open() and not contact.talk.field.toPlainText()


def test_only_selected_objects_are_shown_and_changes_keep_the_draft(companion, commands, qtbot):
    canvas = commands.canvas
    canvas.set_selection_subject(SelectionSubject.element("2"))
    contact = companion.contact
    contact._open(companion.actor)
    talk = contact.talk
    qtbot.waitUntil(lambda: talk._selection.text() == "Frame 2")
    talk.field.setPlainText("Сравни")
    canvas.set_selection_set(element_ids=["2", "3"])
    assert talk._selection.text() == "Frame 2 · Frame 3"
    canvas.elements_cache["2"].name = "Точка"
    canvas.elements_changed_signal.emit()
    assert talk._selection.text() == "Точка · Frame 3"
    canvas.clear_selection_set()
    canvas.set_selection_subject(SelectionSubject.none())
    assert talk._selection.isHidden() and not talk._selection.text()
    assert talk.field.toPlainText() == "Сравни"


def test_voice_only_for_answers_once_per_open_and_stop_on_close(companion, scene, program, qtbot):
    service, code = program.service, scene.code
    mid = service.send(code, "Посмотри")
    service.inbox(CLAUDE)
    service.reply(CLAUDE, key="q", outcome="question", message_id=mid, text="Вот эта граница?")
    contact = companion.contact
    assert not contact.choices.speak
    contact._menu()
    toggle = next(a for a in contact.menu.actions() if a.objectName() == "companionTalk_speak")
    toggle.trigger()
    assert SelectorLocalStateService().load_companion_conversation() == ("text", True, True)
    contact._open(companion.actor)
    qtbot.waitUntil(lambda: contact.speech.say.called, timeout=30000)
    contact._update()
    contact.speech.say.assert_called_once_with("Вот эта граница?")
    assert contact.talk._answer.isVisible() and contact.talk._answer.toPlainText() == "Вот эта граница?"
    assert contact.talk._name.text() == "Claude" and contact.talk._dialogue.text() == "Открыть чат"
    contact.talk.field.setPlainText("Да, вот эта")
    qtbot.keyClick(contact.talk.field, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: not contact.talk.field.toPlainText(), timeout=30000)
    assert len(service.state(code)["messages"]) == 2
    assert contact.talk._note.text() == "Отправлено"
    service.inbox(CLAUDE)
    qtbot.waitUntil(lambda: contact.talk._note.text() == "Ваше сообщение: передано", timeout=30000)
    contact.speech.say.assert_called_once()
    contact.speech.stop.reset_mock()
    contact._recording(True)
    contact.speech.stop.assert_called_once()
    contact.talk.close()
    assert contact.speech.stop.call_count == 2 and contact.chat.last_answer is None
    contact._open(companion.actor)
    qtbot.waitUntil(lambda: contact.chat.last_answer is not None, timeout=30000)
    contact.speech.say.assert_called_once()


def test_local_speech_is_lazy_interruptible_and_explicit_on_failure(qtbot, monkeypatch):
    speech = CompanionSpeech(None)
    error = []
    speech.unavailable.connect(error.append)
    monkeypatch.setattr(speech, "_create", lambda: None)
    speech.say("текст")
    assert len(error) == 1
    engine = Mock()
    engine.availableLocales.return_value = []
    monkeypatch.setattr(speech, "_create", lambda: engine)
    speech.say("Первый")
    speech.say("Второй")
    assert engine.say.call_count == 2
    engine.stop.assert_called_once()
    speech.stop()
    assert engine.stop.call_count == 2


def test_only_the_docked_figure_accepts_clicks(companion, qtbot):
    companion._dock(immediate=True)
    companion.actor.advance_frame(.05)
    perch = companion.perch
    point = perch.mapFromGlobal(_point(companion))
    assert perch.rect().contains(point)
    assert companion.pane.childAt(perch.mapTo(companion.pane, point)) is perch
    qtbot.mouseClick(perch, Qt.MouseButton.LeftButton, pos=QPoint(2, 10))
    assert companion.contact.talk is None
    qtbot.mouseClick(perch, Qt.MouseButton.LeftButton, pos=point)
    assert companion.contact.talk.is_open() and companion.button.isChecked()
    qtbot.mouseClick(perch, Qt.MouseButton.LeftButton, pos=point)
    assert not companion.contact.talk.is_open()
    companion.flight.go(QPointF(400, 300), .88)
    companion.flight.setCurrentTime(companion.flight.duration())
    qtbot.mouseClick(perch, Qt.MouseButton.LeftButton, pos=point)
    assert not companion.contact.talk.is_open()
    companion.button.click()
    assert companion.actor is None and not companion.button.isChecked()
