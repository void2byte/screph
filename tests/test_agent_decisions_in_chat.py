"""A proposal is decided over the field of its chat, and «Не так…» sends the reason together with the refusal."""

import json
from types import SimpleNamespace

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QDockWidget, QMainWindow, QWidget

from ai_agent.chat.frame_read import AgentPlace, AgentRegion
from ai_agent.ui.chat_tab import install_selector_chat_tab
from ai_agent.ui.decision_panel import proposal_picture
from ai_agent.ui.workspace import shared_agent_workspace
from llm.core.contracts import LLMInvokeResponse, LLMUsage
from screen_selector.selector.ui.shell.info_dock_tabs import InfoDockTabs
from tests.test_agent_control_task_lifecycle import (  # noqa: F401
    AGENT, admit, broker, commands, connected, finished, rename, stop)
from tests.test_ai_agent_element_commands import _choice
from tests.test_ai_agent_request_execution import provider  # noqa: F401
from tests.test_ai_agent_task_lifecycle import window_for


def proposing(commands, provider, tmp_path, qtbot):
    """The window of the Screph agent with a deletion that waits for the person."""
    window, calls = window_for(commands, tmp_path, qtbot), []

    def invoke(call):
        calls.append(json.loads(call.user_prompt))
        if len(calls) == 1:
            text = _choice("canvas.query_elements",
                           {"conditions": [{"metric": "diagonal", "operator": "lt", "value": 10}]})
        elif len(calls) == 2:
            query = calls[-1]["tool_conversation"][-1]["result"]["output"]["query_ref"]
            text = _choice("canvas.delete_elements", {"query_ref": query})
        else:
            text = json.dumps({"type": "answer", "tool": "", "arguments": "{}", "answer": "Готово"})
        return LLMInvokeResponse(text, call.profile_id, call.model_id, usage=LLMUsage(20, 10, 30))

    provider[0].invoke = invoke
    mode = window.views.task_mode_combo
    mode.setCurrentIndex(mode.findData("manual"))
    window.submit_task_text(commands.request.text)
    qtbot.waitUntil(lambda: window._task_state.phase == "awaiting_confirmation" and not window.is_chat_busy(),
                    timeout=30_000)
    window.show()
    qtbot.waitUntil(lambda: window.views.decisions.isVisible(), timeout=5_000)
    return window, calls


def test_the_proposal_is_applied_in_the_chat(commands, provider, tmp_path, qtbot):  # noqa: F811
    window, calls = proposing(commands, provider, tmp_path, qtbot)
    views = window.views
    assert views.tabs.currentIndex() == 0 and views.composer_frame.isVisible()
    card, = views.decisions.cards._cards
    assert card.apply_btn.text() == "Применить" and card.reject_btn.isVisible() and not card.meta_label.isVisible()
    card.apply_btn.click()
    qtbot.waitUntil(lambda: window._task_state.phase == "completed" and not window.is_chat_busy(), timeout=30_000)
    qtbot.waitUntil(lambda: not views.decisions.isVisible(), timeout=5_000)
    assert len(commands.canvas.elements_cache) == 3 and len(calls) == 3


def test_not_so_sends_the_reason_and_begins_again(commands, provider, tmp_path, qtbot):  # noqa: F811
    window, calls = proposing(commands, provider, tmp_path, qtbot)
    panel, field = window.views.decisions, window.views.task_edit
    card, = panel.cards._cards
    card.explain_btn.click()
    assert panel.explain_row.isVisible() and window._task_state.phase == "awaiting_confirmation"
    panel.cancel_button.click()
    assert not panel.explain_row.isVisible() and panel.isVisible()

    card.explain_btn.click()
    field.setPlainText("Удали только самую маленькую")
    qtbot.keyClick(field, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: len(calls) == 3 and window._task_state.phase == "completed" and not window.is_chat_busy(),
                    timeout=30_000)
    assert "Удали только самую маленькую" in calls[2]["task_context"]["task"]
    assert len(commands.canvas.elements_cache) == 4 and not panel.isVisible() and not field.toPlainText()
    decisions = [row["metadata"].get("decision") for row in window.store.load_actions(limit=30)]
    assert "rejected" in decisions and "approved" not in decisions


def test_not_so_reaches_a_connected_agent_before_the_refusal(broker, commands, qtbot):  # noqa: F811
    commands.settings.set_setting("codex_agent.permission_mode", "full_access")
    main = QMainWindow()
    qtbot.addWidget(main)
    dock = QDockWidget(main)
    main.info_dock_tabs = InfoDockTabs(dock, QWidget())
    main.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, dock)
    main.settings_manager, main.ai_agent_runtime = commands.settings, commands.runtime
    tab = install_selector_chat_tab(main)
    chat = shared_agent_workspace(main, runtime=commands.runtime, context=commands.context)
    main.show()
    state = admit(broker, qtbot, "explained", execution="external")
    owner = broker._tasks[state["control_task_id"]].window
    connected(qtbot, owner)
    try:
        assert rename(broker, qtbot, state, "Wrong name")["status"] == "preview"
        qtbot.waitUntil(lambda: owner._task_state.phase == "awaiting_confirmation", timeout=20_000)
        assert tab.open_waiting()
        page = chat.views.connected_chat
        qtbot.waitUntil(lambda: page.recipient is not None, timeout=20_000)
        chat.views.decisions.cards.card_at(0).explain_btn.click()
        page.field.setPlainText("Назови её «Вход»")
        page.send_button.click()
        qtbot.waitUntil(lambda: owner._task_state.phase == "cancelled", timeout=20_000)
        events = broker._conversations.inbox(AGENT.client)["events"]
        assert [event["event"] for event in events if event["event"] in ("user_message", "message", "decision")][-1] \
            == "decision"
        assert "Назови её «Вход»" in json.dumps(events, ensure_ascii=False)
        assert chat.views.decisions.isHidden() and not commands.history.stack.count()
    finally:
        stop(broker, state)
        finished(broker, qtbot, state)
        chat.close()


def test_the_picture_shows_the_old_and_the_new_outline(qtbot):
    image = QImage(200, 100, QImage.Format.Format_RGB32)
    image.fill(Qt.GlobalColor.black)
    old, new = (AgentRegion("element:1", "Глаз", "rect", points, "proposed")
                for points in (((40, 40), (60, 60)), ((50, 40), (80, 60))))
    place = AgentPlace(operation_id="move", kind="canvas.move_objects", phase="proposed", source_size=(200, 100),
                       regions=(new,), before_regions=(old,))
    selector = SimpleNamespace(agent_places=SimpleNamespace(places=lambda: (place,)), canvas_controller=SimpleNamespace(
        image_source=SimpleNamespace(image=image)))
    task = SimpleNamespace(runtime=SimpleNamespace(selector_window=selector),
                           _task_state=SimpleNamespace(request=None))

    def record(action):
        return {"metadata": {"action_request": {"request_id": action}, "preview_payload": {}}}

    picture = proposal_picture(task, record("move")).toImage()
    colors = {picture.pixelColor(x, y).name() for x in range(picture.width()) for y in range(picture.height())}
    assert {"#ffbf69", "#d8d8d8"} <= colors and picture.width() <= 280 and picture.height() <= 130
    assert proposal_picture(task, record("other")) is None
    selector.canvas_controller.image_source.image = QImage(64, 64, QImage.Format.Format_RGB32)
    assert proposal_picture(task, record("move")) is None  # another picture is on Canvas
