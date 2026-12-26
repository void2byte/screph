"""Confirm/resume and stop through real Qt workers and the Selector owner."""

import json
from threading import Event
from types import SimpleNamespace
from pathlib import Path

import pytest
from PySide6.QtCore import QCoreApplication, Qt, QTranslator
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from ai_agent.chat import llm_bridge
from ai_agent.chat.tool_session import ToolCallCancelled
from ai_agent.chat.workspace_store import AgentWorkspaceStore
from ai_agent.chat.workspace_state import AgentWorkspaceStateStore
from ai_agent.contracts import ActionResult
from ai_agent.conversations.store import ConversationStore
from ai_agent.ui.workspace import AgentWorkspaceWindow
from ai_agent.ui.chat_execution import AgentChatExecution
from ai_agent.chat.contracts import AgentChatRequest, AgentChatResult
from ai_agent.settings_tab import AIAgentSettingsTab
from ai_agent.settings_access import AIAgentSettingsAccess
from ai_agent.chat.request_builder import build_workspace_chat_request
from llm.core.contracts import LLMInvokeResponse, LLMUsage
from tests.test_ai_agent_element_commands import (
    commands as commands_fixture,
    _choice,
)
from tests.test_ai_agent_request_execution import provider as provider_fixture
from tests.test_ai_agent_chat_session_runtime import (
    _make_cv_panel_widget_snapshot_source,
)

commands = commands_fixture
provider = provider_fixture


def window_for(commands, tmp_path, qtbot):
    # This fixture exercises the Custom planner with a mocked LLM transport.
    # Its backend must not follow the product default for newly created chats.
    store = AgentWorkspaceStore(sessions_root=tmp_path / "sessions", session_id="lifecycle", mirror_project_history=False)
    ConversationStore(store).select("custom")
    window = AgentWorkspaceWindow(
        runtime=commands.runtime,
        context=commands.context,
        store=store,
        state_store=AgentWorkspaceStateStore(path=tmp_path / "workspace.json"),
    )
    qtbot.addWidget(window)
    return window


@pytest.mark.parametrize("empty_proposal_answer", [False, True])
def test_confirmation_resumes_goal_with_new_query_and_one_usage_budget(
    commands, provider, tmp_path, qtbot, monkeypatch, empty_proposal_answer
):
    window = window_for(commands, tmp_path, qtbot)
    mode = window.views.task_mode_combo
    mode.setCurrentIndex(mode.findData("manual"))
    calls = []
    queries = []
    proposal_answers = []
    record_result = window._record_chat_result

    def record_response(result, pending):
        if result.status == "awaiting_confirmation":
            proposal_answers.append(result.answer)
            if empty_proposal_answer:
                from dataclasses import replace
                result = replace(result, answer="")
        record_result(result, pending)

    monkeypatch.setattr(window, "_record_chat_result", record_response)

    def invoke(call):
        calls.append(call)
        payload = json.loads(call.user_prompt)
        if len(calls) == 1:
            text = _choice(
                "canvas.query_elements",
                {"conditions": [{"metric": "diagonal", "operator": "lt", "value": 10}]},
            )
        elif len(calls) == 2:
            query = payload["tool_conversation"][-1]["result"]["output"]["query_ref"]
            queries.append(query)
            text = _choice("canvas.delete_elements", {"query_ref": query})
        elif len(calls) == 3:
            memory = payload["task_context"]["task_memory"]
            assert memory["decisions"][0]["status"] == "applied"
            assert memory["usage"]["llm_calls"] == 2
            fact = memory["observations"][0]
            assert fact["source"] == "canvas.elements"
            assert fact["value"]["total_count"] == 1
            assert fact["freshness"] == "requires_refresh"
            assert fact["invalidation_reason"] == "action_applied"
            assert payload["task_context"]["task"] == commands.request.text
            text = _choice("canvas.query_elements", {})
        else:
            output = payload["tool_conversation"][-1]["result"]["output"]
            queries.append(output["query_ref"])
            assert output["total_count"] == 3
            text = json.dumps(
                {
                    "type": "answer",
                    "tool": "",
                    "arguments": "{}",
                    "answer": "Удалена одна рамка, осталось три.",
                }
            )
        return LLMInvokeResponse(
            text, call.profile_id, call.model_id, usage=LLMUsage(20, 10, 30)
        )

    provider[0].invoke = invoke
    window.submit_task_text(commands.request.text)
    qtbot.waitUntil(
        lambda: not window.is_chat_busy() and not window._pending_chat_turns,
        timeout=10000,
    )
    assert len(calls) == 2 and len(commands.canvas.elements_cache) == 4, window.store.load_messages(limit=1)
    assert window._task_state.phase == "awaiting_confirmation"
    proposal_message = window.store.load_messages(limit=1)[0]
    expected_proposal = window.tr(
        "Подготовлено предложение. Проверьте его в разделе «Действия» "
        "и подтвердите применение."
    ) if empty_proposal_answer else proposal_answers[0]
    assert proposal_message["content"] == expected_proposal
    assert proposal_message["metadata"]["chat_result_status"] == "awaiting_confirmation"
    assert not window.views.stop_btn.isHidden() and window.views.task_edit.isEnabled()
    records = window.store.load_actions(limit=30)
    prepared = next(
        row for row in records if row["metadata"].get("phase") == "proposed_action"
    )
    # A change to role preferences must not reroute an already confirmed task.
    monkeypatch.setattr(
        llm_bridge,
        "_ensure_llm_role",
        lambda *a, **kw: pytest.fail("Continuation reselected its model"),
    )
    window._approve_action_record(prepared)
    qtbot.waitUntil(
        lambda: window._task_state.phase in {"completed", "blocked", "failed"}
        and not window.is_chat_busy(),
        timeout=10000,
    )
    assert window._task_state.phase == "completed", window.store.load_messages(limit=1)
    assert window.store.load_messages(limit=1)[0]["content"] == "Удалена одна рамка, осталось три."
    assert len(calls) == 4 and queries[0] != queries[1]
    assert commands.history.stack.count() == 1
    assert window._task_state.usage["llm_calls"] == 4
    assert window._task_state.usage["total_tokens"] == 120
    messages = window.store.load_messages(limit=20)
    assert (
        sum(
            m["metadata"].get("total_tokens", 0)
            for m in messages
            if m["role"] == "assistant"
        )
        == 120
    )
    assert (
        len([m for m in window.store.load_messages(limit=20) if m["role"] == "user"])
        == 1
    )
    assert window.store.load_task_memory()["phase"] == "completed"
    facts = window.store.load_task_memory()["observations"]
    assert len(facts) == 2
    assert facts[0]["freshness"] == "requires_refresh"
    assert facts[1]["freshness"] == "observed"
    assert facts[1]["value"]["total_count"] == 3
    assert facts[0]["revision"] != facts[1]["revision"]
    assert "query_ref" not in json.dumps(facts)
    assert json.loads(window.views.context_view.toPlainText())["task_memory"]["observations"] == facts
    assert (
        window.store.load_task_memory()["goal_and_constraints"] == commands.request.text
    )
    # During application teardown a domain owner may already be gone. Closing
    # persists the explanatory snapshot without asking that owner for new state.
    monkeypatch.setattr(window, "_refresh_context_view", lambda: pytest.fail("Context read during close"))
    window.close()
    assert window.store.load_task_memory()["phase"] == "completed"


@pytest.mark.parametrize("decision", ["rejected", "blocked"])
def test_terminal_confirmation_restores_send_without_triggering_stop(
    commands, provider, tmp_path, qtbot, monkeypatch, decision
):
    window = window_for(commands, tmp_path, qtbot)
    mode = window.views.task_mode_combo
    mode.setCurrentIndex(mode.findData("manual"))
    calls = []

    def invoke(call):
        calls.append(call)
        if len(calls) == 1:
            text = _choice(
                "canvas.query_elements",
                {"conditions": [{"metric": "diagonal", "operator": "lt", "value": 10}]},
            )
        else:
            query = json.loads(call.user_prompt)["tool_conversation"][-1]["result"]["output"]["query_ref"]
            text = _choice("canvas.delete_elements", {"query_ref": query})
        return LLMInvokeResponse(
            text, call.profile_id, call.model_id, usage=LLMUsage(20, 10, 30)
        )

    provider[0].invoke = invoke
    try:
        window.submit_task_text(commands.request.text)
        qtbot.waitUntil(
            lambda: window._task_state.phase == "awaiting_confirmation"
            and not window.is_chat_busy()
            and not window._pending_chat_turns,
            timeout=10000,
        )
        assert not window.views.stop_btn.isHidden()
        prepared = next(
            row for row in window.store.load_actions(limit=30)
            if row["metadata"].get("phase") == "proposed_action"
        )
        if decision == "rejected":
            window._reject_action_record(prepared)
            assert window._task_state.phase == "cancelled"
        else:
            monkeypatch.setattr(
                commands.runtime,
                "apply_action",
                lambda request: ActionResult.blocked(
                    kind=request.kind,
                    competence="canvas",
                    code="test.blocked",
                    message="Blocked for test",
                ),
            )
            window._approve_action_record(prepared)
            assert window._task_state.phase == "blocked"

        assert window.views.stop_btn.isHidden()
        assert window.views.task_edit.isEnabled()
        assert not window.views.send_btn.isEnabled()
        window.views.send_btn.send_requested.disconnect(window.submit_task)
        sends = []
        stops = []
        window.views.send_btn.send_requested.connect(lambda: sends.append(True))
        window.views.stop_btn.stop_requested.connect(lambda: stops.append(True))
        window.views.task_edit.setPlainText("Следующий запрос")
        assert window.views.send_btn.isEnabled()
        QTest.keyClick(window.views.task_edit, Qt.Key.Key_Return)
        assert sends == [True]
        assert stops == []
    finally:
        window.close()


def test_stop_button_cancels_provider_and_preserves_partial_usage(
    commands, provider, tmp_path, qtbot
):
    window = window_for(commands, tmp_path, qtbot)
    entered = Event()

    def invoke(call):
        call.on_usage(LLMUsage(20, 10, 30))
        entered.set()
        pause = Event()
        while not call.cancel_requested():
            pause.wait(0.01)
        raise ToolCallCancelled("cancelled")

    provider[0].invoke = invoke
    window.submit_task_text("Объясни состояние")
    qtbot.waitUntil(entered.is_set, timeout=10000)
    assert window.views.stop_btn.isEnabled() and window.views.task_edit.isEnabled()
    window.show()
    QApplication.processEvents()
    qtbot.mouseClick(window.views.stop_btn, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(
        lambda: not window.is_chat_busy() and not window._pending_chat_turns,
        timeout=10000,
    )
    assert window.views.stop_btn.isHidden()
    assert window.views.task_edit.toPlainText() == "Объясни состояние"
    assert window.views.send_btn.isEnabled()
    result = window.store.load_messages(limit=10)[-1]
    assert result["metadata"]["chat_result_status"] == "cancelled"
    assert result["metadata"]["total_tokens"] == 30
    assert result["metadata"]["usage_complete"] is False
    assert commands.history.stack.count() == 0


def test_domain_catalog_switch_reads_cv_and_rechecks_opt_in(commands, qtbot):
    panel = _make_cv_panel_widget_snapshot_source()
    qtbot.addWidget(panel)
    commands.runtime.attach("cv", panel)
    session = commands.runtime.create_tool_session(commands.request, commands.context)
    assert "cv.explain_current_state" not in {item["name"] for item in session.catalog}
    switched = session.invoke("agent.use_competence", {"competence": "cv"})
    assert "cv.explain_current_state" in {item["name"] for item in switched.catalog}
    assert "canvas.delete_elements" not in {item["name"] for item in switched.catalog}
    state = session.invoke("cv.explain_current_state", {})
    assert (
        state.payload["status"] == "applied" and "cv_state" in state.payload["output"]
    )
    malformed = session.invoke("cv.explain_current_state", {"execute": True})
    assert malformed.payload["error_code"] == "agent.invalid_tool_arguments"
    commands.settings.values["ai_agent.competencies.cv.enabled"] = False
    blocked = session.invoke("cv.explain_current_state", {})
    assert blocked.payload["error_code"] == "agent.competence_disabled"
    assert commands.history.stack.count() == 0


def test_stop_wins_over_already_queued_provider_result(qtbot):
    request = AgentChatRequest("queued", "session", "task")
    result = AgentChatResult(
        "queued",
        "session",
        "awaiting_confirmation",
        proposed_actions=({"action_id": "late"},),
        usage={"total_tokens": 30},
    )
    execution = AgentChatExecution(
        SimpleNamespace(run_chat_request=lambda *a, **kw: result)
    )
    received = []
    execution.result.connect(received.append)
    execution.start(request, None)
    # Delay GUI delivery until after the worker has completed and queued its answer.
    assert execution._handles["queued"].finished.wait(2)
    execution.cancel()
    qtbot.waitUntil(lambda: bool(received) and not execution.busy)
    assert received[0].status == "cancelled" and not received[0].proposed_actions
    assert received[0].usage["total_tokens"] == 30


def test_task_request_has_no_budget_controls_and_controls_retranslate(
    commands, tmp_path, qtbot
):
    window = window_for(commands, tmp_path, qtbot)
    tab = AIAgentSettingsTab(commands.settings)
    qtbot.addWidget(tab)
    assert not hasattr(tab, "max_model_calls_control")
    assert not hasattr(tab, "max_total_tokens_control")
    request = build_workspace_chat_request(
        window.store,
        text="Тест",
        invocation_context={},
        context_snapshot={},
        settings=AIAgentSettingsAccess(commands.settings).load(),
    )
    assert "run_limits" not in request.metadata
    assert "max_model_calls_per_task" not in tab.get_settings()["ai_agent"]["llm"]
    assert "max_total_tokens_per_task" not in tab.get_settings()["ai_agent"]["llm"]
    app = QApplication.instance()
    for locale in ("en_US", "zh_CN"):
        translator = QTranslator()
        assert translator.load(
            str(Path(__file__).resolve().parents[1] / "i18n" / f"{locale}_auto.qm")
        )
        app.installTranslator(translator)
        try:
            window.views.set_chat_input_enabled(False, can_stop=True)
            window.retranslate_ui()
            tab.retranslate_ui()
            expected_stop = QCoreApplication.translate("AgentWorkspaceWindow", "Остановить")
            assert window.views.stop_btn.accessibleName() == expected_stop
            assert window.views.stop_btn.toolTip() == expected_stop
            assert tab.llm_group.title() == tab.tr("Назначения моделей")
        finally:
            app.removeTranslator(translator)
