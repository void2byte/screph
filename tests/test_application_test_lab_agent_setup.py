"""A reused Agent workspace must finish its prior turn before a fresh Lab chat."""

from types import SimpleNamespace

import pytest

from application_test_lab.journeys import agent_setup


def test_prepare_agent_waits_for_prior_turn_and_uses_an_empty_new_session(monkeypatch):
    class _Store:
        session_id = "previous"

        def load_messages(self, *, limit):
            assert limit == 1
            return [{"role": "assistant"}] if self.session_id == "previous" else []

    class _Window:
        def __init__(self):
            self.store = _Store()
            self.busy = True
            self.new_clicks = 0
            self.views = SimpleNamespace(conversation_controls=SimpleNamespace(
                backend=SimpleNamespace(findData=lambda value: 0,
                                        setCurrentIndex=lambda value: None,
                                        activated=SimpleNamespace(emit=lambda value: None)),
            ), history_panel=SimpleNamespace(new_button=SimpleNamespace(click=self.new_conversation)))

        def is_chat_busy(self):
            return self.busy

        def new_conversation(self):
            self.new_clicks += 1
            if not self.busy:
                self.store.session_id = "fresh"

        def close(self):
            pass

    window = _Window()
    monkeypatch.setattr(agent_setup, "selected", lambda ex, role: (
        SimpleNamespace(settings_manager=None), SimpleNamespace(id="profile", kind="chatgpt"), "model"))
    def account_ready(*args, image):
        assert image is False
        return iter(())

    monkeypatch.setattr(agent_setup, "account_ready", account_ready)
    monkeypatch.setattr(
        "ai_agent.ui.selector_integration.open_selector_agent_workspace",
        lambda selector: window,
    )
    monkeypatch.setattr(
        "ai_agent.conversations.store.ConversationStore",
        lambda store: SimpleNamespace(read=lambda: {"backend_id": "custom", "native_thread_id": ""}),
    )

    class _Execution:
        parameters = {"backend": "custom"}
        selector = object()
        final_evidence = {}

        def preserve_setting(self, key, value):
            pass

        def defer(self, callback):
            pass

        def wait(self, predicate, label, seconds):
            return SimpleNamespace(predicate=predicate, label=label, seconds=seconds)

        def check(self, label, expected, actual, *, matches):
            assert matches, label

    flow = agent_setup.prepare_agent(_Execution())
    prior_turn = next(flow)
    assert not prior_turn.predicate()
    assert window.new_clicks == 0

    window.busy = False
    assert prior_turn.predicate()
    fresh_session = next(flow)
    assert window.new_clicks == 1
    assert window.store.session_id == "fresh"
    assert fresh_session.predicate()
    try:
        next(flow)
    except StopIteration as stop:
        assert stop.value is window
    else:
        raise AssertionError("Agent setup did not finish after the fresh-session check")


@pytest.mark.parametrize("present,cancel", [(False, False), (True, False), (True, True)])
def test_composer_journey_uses_native_menu_and_restores_cursor(qtbot, present, cancel):
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QTabWidget, QVBoxLayout, QWidget
    from application_test_lab.agent_composer import activate_composer_action
    from application_test_lab.journeys.agent_demo_presentation import DemoPresentation
    from ui_common.agent_chat.controls import ChatMenuButton

    window = QWidget()
    qtbot.addWidget(window)
    tabs = QTabWidget(window)
    QVBoxLayout(window).addWidget(tabs)
    page = QWidget()
    tabs.addTab(page, "Chat")
    button = ChatMenuButton(page)
    QVBoxLayout(page).addWidget(button)
    action = button.menu().addAction("Attach frame")
    action.setObjectName("attachFixture")
    calls = []
    action.triggered.connect(lambda: calls.append(True))
    window.views = SimpleNamespace(composer_menu_button=button, composer_menu=button.menu(), tabs=tabs)
    window.resize(500, 350)
    window.show()
    ex = SimpleNamespace(parameters={"reduced_motion": True}, cancel_requested=False, done=False,
                         defer=lambda *_args: None, settle=lambda _seconds: None,
                         wait=lambda predicate, _label, _timeout: predicate)
    ex.cancel = lambda: setattr(ex, "cancel_requested", True)
    presentation = DemoPresentation(ex, window) if present else None
    if presentation:
        ex.presentation = presentation
    flow = activate_composer_action(ex, window, action, present=present)
    pending, finished, errors = [None], [], []

    def advance():
        try:
            if cancel and button.menu().isVisible():
                ex.cancel_requested = True
            if pending[0] is None or pending[0]():
                pending[0] = next(flow)
            QTimer.singleShot(1, advance)
        except StopIteration:
            finished.append(True)
        except Exception as error:
            errors.append(error)
            button.menu().close()
            finished.append(True)

    QTimer.singleShot(0, advance)
    try:
        qtbot.waitUntil(lambda: bool(finished), timeout=5000)
        assert not errors, errors
        assert calls == ([] if cancel else [True])
        assert not button.menu().isVisible()
        if presentation:
            assert presentation.cursor.parentWidget() is window
    finally:
        flow.close()
        button.menu().close()
        if presentation:
            presentation.close()
