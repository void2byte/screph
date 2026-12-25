"""An agent that waits in a window out of sight is announced by the tray, once and without focus."""
from types import SimpleNamespace

import pytest
from PySide6.QtGui import QWindow
from PySide6.QtWidgets import QApplication, QWidget

from ai_agent.adapters.user_input import REQUEST_USER_INPUT_ACTION
from ai_agent.contracts import ActionRequest, ActionResult, ActionStatus
from tests.test_ai_agent_compact_chat import surface
from tests.test_tray_window_ownership import tray
from ui_common.notifications import announce_away

QUESTION = {"id": "reply", "action_kind": REQUEST_USER_INPUT_ACTION, "metadata": {"preview_payload": {
    "questions": [{"id": "choice", "question": "Какую рамку выбрать?", "options": []}]}}}


@pytest.fixture
def beeps(monkeypatch):
    sounds = []
    monkeypatch.setattr(QApplication, "beep", lambda: sounds.append(True))
    return sounds


def _titles(tray):
    return [call.args[0] for call in tray.tray_icon.showMessage.call_args_list]


def _ask(window):
    window._pending_preview_tokens["reply"] = ("question-token", "user_input")
    window._task_interaction.present(QUESTION)


def _await_review(window, *actions):
    window._task_state.phase = "awaiting_confirmation"
    window._task_state.pending_action_ids = set(actions)
    window._task_interaction.notify_review()


def _finish_review(window):
    window._task_state.pending_action_ids = set()
    window._task_state.phase = "completed"


def test_question_of_a_minimized_program_is_announced_once_and_the_click_opens_it(surface, tray, beeps):
    owner, _target, window, _runtime = surface
    window._compact_chat.compact_manually()
    owner.showMinimized()
    _ask(window)
    assert _titles(tray) == ["Агент ждёт ответа"]
    assert not window.isVisible() and owner.isMinimized() and not beeps
    dialog = window._task_interaction._dialog
    assert dialog is None or not dialog.isVisible()
    window._task_interaction.present(QUESTION)
    assert len(_titles(tray)) == 1

    tray.tray_icon.messageClicked.emit()
    assert window.isVisible() and not owner.isMinimized()
    assert window._task_interaction._dialog.isVisible() and not beeps

    window._task_interaction.clear()
    window._pending_preview_tokens.clear()
    window.hide()
    tray.tray_icon.messageClicked.emit()
    assert not window.isVisible() and not window._task_interaction._dialog.isVisible()
    assert len(_titles(tray)) == 1


def test_review_of_a_hidden_program_waits_on_the_actions_page_without_a_second_notice(surface, tray, beeps, qtbot):
    owner, _target, window, _runtime = surface
    window._compact_chat.compact_manually()
    owner.hide()
    _await_review(window, "first")
    _await_review(window, "first")
    assert _titles(tray) == ["Агент ждёт проверки"]
    assert not window.isVisible()
    owner.show()
    qtbot.waitUntil(lambda: window.isVisible() and window.views.tabs.currentIndex() == 2)
    assert window._task_interaction._review_popup is None and not beeps
    _finish_review(window)

    _await_review(window, "second")
    assert len(_titles(tray)) == 1 and beeps == [True]
    assert window._task_interaction._review_popup.isVisible()
    _finish_review(window)


@pytest.mark.parametrize("minimized", ["before the change", "after it"])
def test_chat_does_not_come_up_over_other_programs(surface, tray, beeps, qtbot, minimized):
    """The chat has made way for a change on the Canvas; its return waits for the program."""
    owner, _target, window, _runtime = surface
    if minimized == "before the change":
        owner.showMinimized()
    window._action_presentation.execute(
        ActionRequest("canvas.rename_elements"),
        lambda: ActionResult(ActionStatus.APPLIED, "canvas.rename_elements", "canvas"))
    qtbot.waitUntil(lambda: window._compact_chat.compact)
    owner.showMinimized()
    qtbot.waitUntil(lambda: not window._action_presentation.active)
    qtbot.wait(50)
    assert not window.isVisible() and not window._compact_chat.overlay.isVisible()
    _ask(window)
    assert _titles(tray) == ["Агент ждёт ответа"] and window._task_interaction._dialog is None and not beeps

    owner.showNormal()
    qtbot.waitUntil(lambda: window.isVisible() and window._task_interaction._dialog is not None)
    assert window._task_interaction._dialog.isVisible() and len(_titles(tray)) == 1
    window._task_interaction.clear()
    window._pending_preview_tokens.clear()


@pytest.mark.parametrize("minimized", [False, True])
def test_question_of_a_window_nobody_opened_follows_the_main_window(tray, qtbot, minimized):
    """The windows of subagents and of external tasks have no owner and are not shown by themselves."""
    main, task, opened = QWidget(), QWidget(), []
    qtbot.addWidget(main)
    qtbot.addWidget(task)
    tray.selector_window = main
    with qtbot.waitExposed(main):
        main.show()
    if minimized:
        main.showMinimized()
    assert announce_away(task, "Агент ждёт ответа", key="task", waiting=lambda: not opened,
                         present=lambda: opened.append(True)) == minimized
    assert len(_titles(tray)) == int(minimized)
    main.showNormal()
    qtbot.waitUntil(lambda: opened == [True] * minimized)
    tray.selector_window = None


def test_plain_notification_does_not_swallow_the_click(tray, qtbot):
    window, opened = QWidget(), []
    qtbot.addWidget(window)
    assert announce_away(window, "Агент ждёт ответа", key="A", waiting=lambda: not opened,
                         present=lambda: opened.append("A"))
    assert tray.show_notification("Проект сохранён", "menu.json", force=True)
    tray.tray_icon.messageClicked.emit()
    assert opened == ["A"] and window.isVisible()
    window.hide()
    tray.tray_icon.messageClicked.emit()
    assert opened == ["A"] and not window.isVisible()


def test_window_the_system_hid_with_its_minimized_owner_is_out_of_sight(surface, tray, beeps, monkeypatch):
    """Windows removes it from the screen while QWidget.isVisible() stays true."""
    owner, _target, window, _runtime = surface
    native = window.winId()
    monkeypatch.setattr(QWindow, "isExposed", lambda handle: handle.winId() != native)
    owner.showMinimized()
    assert window.isVisible() and not window.isMinimized()
    _await_review(window, "action")
    assert _titles(tray) == ["Агент ждёт проверки"] and not beeps
    _finish_review(window)


def test_request_of_screph_code_is_announced_once_for_all_its_windows(tmp_path, tray, qtbot, monkeypatch, beeps):
    from ide_interaction.codegen.agent_ide import AgentIdeActionRequest, AgentIdeActionRequestStore
    from ide_interaction.codegen.gui import action_requests_panel as ui
    monkeypatch.setattr(ui, "ensure_current_process_codegen_session", lambda: SimpleNamespace(
        action_requests_dir=tmp_path / "requests", session_id="session"))
    panels, opened = [], []
    for number in range(2):
        panels.append(ui.AgentIdeActionRequestsPanel())
        qtbot.addWidget(panels[-1])
        panels[-1].attention_requested.connect(lambda number=number: opened.append(number))
    for looking in (panels[:1], panels[1:] + panels):  # The second request comes between two looks.
        AgentIdeActionRequestStore(tmp_path / "requests").submit(AgentIdeActionRequest.create(
            session_id="session", conversation_id="conversation", target="user", kind="question",
            title="Какой файл изменить?", prompt="Выберите файл"))
        for panel in looking:
            panel.refresh()
    assert _titles(tray) == ["Агент ждёт ответа"] * 2 and not beeps
    tray.tray_icon.messageClicked.emit()
    assert opened == [1] and [panel.isVisible() for panel in panels] == [False, True] and not beeps


def test_codex_permission_in_a_minimized_window_is_announced(tray, qtbot, monkeypatch):
    import translation_manager
    from ide_interaction.codex_session_ui import CodexSessionDialog
    monkeypatch.setattr(translation_manager, "get_translation_manager",
                        lambda _: SimpleNamespace(register_widget=lambda _: None))
    approval = {"request_id": 1, "thread_id": "thread", "turn_id": "turn", "command": "pytest"}
    state = {"model": "fixture", "status": "waiting_approval", "usage": None, "result": "", "message": "",
             "approval": approval}
    dialog = CodexSessionDialog(SimpleNamespace(settings=None, done=False, stop=lambda: None,
                                                snapshot=lambda: dict(state)))
    qtbot.addWidget(dialog)
    dialog.timer.setInterval(3_600_000)  # The test itself plays the timer.
    with qtbot.waitExposed(dialog):
        dialog.show()
    dialog.timer.timeout.emit()
    assert _titles(tray) == []
    state["approval"] = {**approval, "request_id": 2}
    dialog.showMinimized()
    dialog.timer.timeout.emit()
    dialog.timer.timeout.emit()
    assert _titles(tray) == ["Агент ждёт разрешения"]
    tray.tray_icon.messageClicked.emit()
    assert dialog.isVisible() and not dialog.isMinimized()


def test_click_reaches_the_window_that_still_waits(tray, qtbot):
    """The system keeps old notifications and does not say which one was clicked."""
    waits, opened, windows = {"A": True, "B": True}, [], {}
    for name in waits:
        windows[name] = QWidget()
        qtbot.addWidget(windows[name])
        windows[name].setWindowTitle(name)
        assert announce_away(windows[name], "Агент ждёт ответа", key=name, waiting=lambda name=name: waits[name],
                             present=lambda name=name: opened.append(name))
    waits["B"] = False
    tray.tray_icon.messageClicked.emit()
    assert opened == ["A"] and windows["A"].isVisible() and not windows["B"].isVisible()
    waits["A"] = False
    windows["A"].hide()
    tray.tray_icon.messageClicked.emit()
    assert opened == ["A"] and not windows["A"].isVisible()
    tray.cleanup()
    assert not announce_away(windows["B"], "Агент ждёт ответа", key="C", waiting=lambda: True,
                             present=lambda: opened.append("C"))
