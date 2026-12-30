"""Visible footer choices stay on one row, whether the actual field is in place or under More."""

from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QPushButton, QWidget

from ui_common.agent_chat.composer import ChatSubmitButton
from ui_common.agent_chat.controls import ChatChoiceCombo, ChatMenuButton
from ui_common.agent_chat.footer import ChatFooter


def assert_line(row, *controls):
    rects = []
    for field in controls:
        assert field.isVisible()
        bounds = field.rect().translated(field.mapTo(row, QPoint()))
        assert row.rect().contains(bounds), (field, bounds, row.rect())
        if rects:
            assert bounds.left() > rects[-1].right()
            assert abs(bounds.center().y() - rects[0].center().y()) <= 1
        rects.append(bounds)


def open_more(row, qtbot):
    assert row.more.isVisible() and row.more.accessibleName()
    popup = row.more.menu()
    popup.popup(row.more.mapToGlobal(QPoint()))
    qtbot.waitUntil(popup.isVisible)
    return popup


def test_overflow_preserves_controls_when_resizing_and_changing_their_value(qtbot):
    row = ChatFooter(None)
    qtbot.addWidget(row)
    attach, send = ChatMenuButton(row), ChatSubmitButton(row)
    row.add(attach, leading=True)
    mode, engine, model = (ChatChoiceCombo(row) for _ in range(3))
    for control, name, value in ((mode, "Permissions", "Full access"), (engine, "Engine", "My engine"),
                                 (model, "Model", "Model for this conversation")):
        control.setAccessibleName(name)
        control.addItems((value, value + " 2"))
    row.add(mode, leading=True, priority=3)
    row.add(engine, priority=1)
    row.add(model, priority=2)
    row.add(send)
    row.resize(row.sizeHint())
    row.show()
    qtbot.waitExposed(row)
    assert row.more.isHidden()
    assert_line(row, attach, mode, engine, model, send)
    full_width = row.width()
    height = row.height()

    row.resize(full_width - 1, height)
    qtbot.waitUntil(lambda: row.more.isVisible() and not engine.isVisible())
    assert_line(row, attach, mode, row.more, model, send)
    menu = open_more(row, qtbot)
    assert engine.isVisible() and menu.isAncestorOf(engine)
    menu.close()

    row.resize(row.minimumSizeHint().width(), height)
    qtbot.waitUntil(lambda: not mode.isVisible())
    assert_line(row, attach, row.more, send)
    popup = open_more(row, qtbot)
    for control in (model, engine, mode):
        assert control.isVisible()
        assert popup.rect().contains(control.rect().translated(control.mapTo(popup, QPoint())))
    mode.setFocus()
    with qtbot.waitSignal(mode.activated):
        qtbot.keyClick(mode, Qt.Key.Key_Down)
    assert mode.currentIndex() == 1
    popup.close()
    model.setEnabled(False)
    engine.hide()
    popup = open_more(row, qtbot)
    assert not engine.isVisible() and not model.isEnabled()
    popup.close()
    row.resize(full_width + mode.sizeHint().width(), height)
    qtbot.waitUntil(lambda: row.more.isHidden())
    assert_line(row, attach, mode, model, send)
    assert mode.currentIndex() == 1 and not engine.isVisible() and not model.isEnabled()


def test_connected_chat_stop_send_and_copy_phrase_while_the_agent_changes_state(qtbot):
    from ai_agent.ui.connected_agent_chat import ConnectedAgentChat

    chat = ConnectedAgentChat()
    qtbot.addWidget(chat)
    chat.show()
    row = chat.footer
    chat.stop_button.show()
    chat.phrase_button.show()
    chat.attach_button.show()
    chat.responder.hide()
    chat.resize(chat.minimumSizeHint().width(), chat.sizeHint().height())
    qtbot.waitExposed(chat)
    qtbot.waitUntil(row.more.isVisible)
    assert_line(row, chat.attach_button, row.more, chat.stop_button, chat.send_button)
    popup = open_more(row, qtbot)
    assert chat.phrase_button.isVisible() and popup.isAncestorOf(chat.phrase_button)
    chat.phrase_button.hide()
    qtbot.waitUntil(lambda: not popup.isVisible() and not row.more.isVisible())
    assert_line(row, chat.attach_button, chat.stop_button, chat.send_button)


def test_declared_visibility_and_active_stop_take_precedence_over_the_menu(qtbot):
    row = ChatFooter(None)
    qtbot.addWidget(row)
    stop, send = ChatSubmitButton(row), ChatSubmitButton(row)
    stop.set_busy(True)
    stop.hide()
    secondary = QPushButton("Copy the current request for the connected agent", row)
    row.add(secondary, priority=1)
    row.add(stop)
    row.add(send)
    row.resize(row.sizeHint())
    row.show()
    qtbot.waitExposed(row)
    assert row.more.isHidden()
    stop.show()
    qtbot.waitUntil(row.more.isVisible)
    assert_line(row, row.more, stop, send)
    menu = open_more(row, qtbot)
    assert secondary.isVisible()
    with qtbot.waitSignal(secondary.clicked):
        qtbot.mouseClick(secondary, Qt.MouseButton.LeftButton)
    menu.close()
    stop.hide()
    qtbot.waitUntil(row.more.isHidden)
    assert_line(row, secondary, send)


def test_the_row_gives_a_choice_the_width_of_its_new_text(qtbot):
    """The dialogue sets its executor with blocked signals; the row must not keep the width of the old one."""
    from types import SimpleNamespace

    from ai_agent.ui.conversation_controls import ConversationControls
    from ui_common.agent_chat.footer import ChatFooter

    window = QWidget()
    qtbot.addWidget(window)
    settings = SimpleNamespace(get_setting=lambda _name, default=None: default)
    controls = ConversationControls(settings, window)
    footer = ChatFooter(window)
    footer.add(controls.backend, priority=1)
    footer.resize(500, 32)
    controls.backend.setCurrentIndex(-1)
    window.show()
    qtbot.wait(20)
    access = SimpleNamespace(state="ready", account=False)
    controls.render({"backend_id": "openhands", "profile_id": "", "model_id": ""}, access)
    qtbot.waitUntil(lambda: controls.backend.width() >= controls.backend.sizeHint().width(), timeout=2000)


def test_a_control_added_later_stands_before_the_named_one(qtbot):
    footer = ChatFooter(None)
    qtbot.addWidget(footer)
    send, microphone, tools, choice = (QPushButton(name, footer) for name in ("send", "microphone", "tools", "choice"))
    footer.add(tools, leading=True)
    footer.add(choice, priority=1)
    footer.add(send)
    footer.add(microphone, before=send)
    footer.resize(600, 40)
    footer.show()
    for width in (600, 260, 600):  # the choice goes into the menu and comes back
        footer.resize(width, 40)
        qtbot.wait(20)
        assert tools.x() < microphone.x() < send.x()
    assert choice.mapTo(footer, QPoint()).x() < microphone.x()
