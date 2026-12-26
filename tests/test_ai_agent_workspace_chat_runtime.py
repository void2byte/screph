from __future__ import annotations

import os
import time
from threading import Event
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEventLoop, Qt, QTimer
from PySide6.QtGui import QTextOption
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QSizePolicy

from ai_agent import (
    ActionRiskLevel,
    AgentChatResult,
    AgentChatWorker,
    AgentResponse,
    AgentWorkspaceStore,
    ProposedAction,
    build_default_action_registry,
    build_workspace_chat_request,
    create_agent_chat_worker,
)
from ai_agent.permissions import AgentPolicy
from ai_agent.settings_access import AIAgentSettingsAccess
from ai_agent.ui.workspace import AgentWorkspaceWindow
from tests.settings_test_double import MutableSettingsTestDouble


_APP = QApplication.instance() or QApplication([])


class _SettingsManager(MutableSettingsTestDouble):
    def __init__(self) -> None:
        self.values: dict[str, object] = {}

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        return expected_type(value) if expected_type is not None else value


def _wait_until(predicate, *, timeout_ms=5000, interval_ms=10):
    deadline = time.monotonic() + timeout_ms / 1000.0
    while time.monotonic() < deadline:
        _APP.processEvents()
        if predicate():
            return True
        _APP.processEvents()
        time.sleep(interval_ms / 1000.0)
    _APP.processEvents()
    return bool(predicate())


def _wait_for_workspace_idle(window):
    return _wait_until(
        lambda: not window.is_chat_busy()
        and not getattr(window, "_pending_chat_turns", {})
    )


def _build_context_snapshot_for_test(*, subject_id: str = "node_1"):
    from ai_agent.context_builder import build_context_snapshot

    return build_context_snapshot(
        source="selector",
        competence="canvas",
        subject_type="element" if subject_id else "",
        subject_id=subject_id,
        project_path="",
        metadata=None,
    )


class _FakeWorkspaceActionRuntime:
    def __init__(self):
        self.settings_manager = _SettingsManager()
        self.settings_access = AIAgentSettingsAccess(self.settings_manager)
        self._attachments = {}
        self.settings = SimpleNamespace(policy=SimpleNamespace())
        self.history_store = None
        self.action_router = SimpleNamespace(
            registry=build_default_action_registry(), policy=AgentPolicy(), adapters={}
        )


class _FakeProposedActionsRuntime(_FakeWorkspaceActionRuntime):
    def __init__(self):
        super().__init__()
        self.action_router = SimpleNamespace(
            registry=build_default_action_registry(),
            policy=AgentPolicy(),
            adapters={},
        )

    def accept_user_task(self, text, *, source, context=None):
        del text, source, context
        return AgentResponse(
            answer="Нашел два возможных действия.",
            proposed_actions=(
                ProposedAction(
                    action_id="prop_confirm",
                    kind="canvas.rename_selected_element",
                    competence="canvas",
                    human_title="Переименовать элемент",
                    human_summary="Переименовать выбранный элемент.",
                    input_payload={"new_name": "Confirmed"},
                    risk_level=ActionRiskLevel.LOW,
                    permission_required=True,
                ),
                ProposedAction(
                    action_id="prop_direct",
                    kind="updates.open_settings",
                    competence="updates",
                    human_title="Открыть настройки обновлений",
                    human_summary="Открыть страницу настроек обновлений.",
                    input_payload={"page": "updates"},
                    preview_payload={
                        "artifact_refs": [
                            {
                                "id": "settings_preview",
                                "kind": "ui_state",
                                "label": "Settings preview",
                                "uri": "screph://settings/updates",
                                "metadata": {
                                    "description": "Preview route for settings handoff."
                                },
                            }
                        ]
                    },
                    risk_level=ActionRiskLevel.LOW,
                    can_apply_directly=True,
                ),
                ProposedAction(
                    action_id="prop_policy_disabled",
                    kind="codegen.review_result",
                    competence="codegen",
                    human_title="Проверить результат Screph Code",
                    human_summary="Review отключен в настройках ассистента.",
                    input_payload={"result_id": "demo"},
                    risk_level=ActionRiskLevel.LOW,
                    can_apply_directly=True,
                ),
            ),
        )


class _FakeStreamingWorkspaceRuntime(_FakeWorkspaceActionRuntime):
    def __init__(self):
        super().__init__()
        self.settings_manager = _SettingsManager()
        # This fixture implements the Custom runtime, not a native SDK loop.
        self.settings_manager.values["ai_agent.agent.default_backend"] = "custom"
        self.finish_stream = Event()
        self.settings = SimpleNamespace(
            policy=AgentPolicy(),
            attachment_retention_mode="metadata_only",
        )
        self.history_store = None

    def run_chat_request(
        self,
        request,
        *,
        context_override=None,
        progress_callback=None,
        stream_delta_callback=None,
        usage_callback=None,
        should_stop=None,
    ):
        del context_override, should_stop
        if callable(progress_callback):
            progress_callback("Ассистент отправляет запрос в LLM.")
        if callable(stream_delta_callback):
            stream_delta_callback("Черновой")
            time.sleep(0.05)
            stream_delta_callback(" ответ")
        if callable(progress_callback):
            progress_callback("LLM: Черновой ответ")
        if callable(usage_callback):
            usage_callback({"total_tokens": 90, "prompt_tokens": 60, "completion_tokens": 30,
                            "scope": "turn", "usage_complete": True, "cost_usd": None})
        assert self.finish_stream.wait(10), "The test must release the observed stream"
        return AgentChatResult(
            request_id=request.request_id,
            session_id=request.session_id,
            status="completed",
            answer="Финальный ответ.",
            diagnostics={
                "code": "agent.llm_chat_completed",
                "profile_id": "assistant-main",
                "model": "openai/gpt-5-mini",
                "latency_ms": 456,
            },
            usage={
                "prompt_tokens": 101,
                "completion_tokens": 22,
                "total_tokens": 123,
                "cost_usd": 0.12,
            },
        )


def test_chat_worker_runs_request_and_emits_result(tmp_path):
    runtime = _FakeProposedActionsRuntime()
    store = AgentWorkspaceStore(
        sessions_root=tmp_path / "sessions",
        session_id="chat_worker_direct",
    )
    snapshot = store.append_context_snapshot(
        {"source": "selector", "competence": "canvas"}
    )
    request = build_workspace_chat_request(
        store,
        text="предложи действия",
        invocation_context={"surface": "selector", "competence": "canvas"},
        context_snapshot=snapshot,
        settings=runtime.settings,
    )
    worker = AgentChatWorker(runtime=runtime, request=request)
    started = []
    completed = []
    finished = []

    worker.started.connect(lambda payload: started.append(payload))
    worker.completed.connect(lambda payload: completed.append(payload))
    worker.finished.connect(lambda: finished.append(True))

    worker.run()

    assert started == [request]
    assert finished == [True]
    assert completed[0].status == "completed"
    assert completed[0].request_id == request.request_id
    assert len(completed[0].proposed_actions) == 3


def test_chat_worker_thread_handle_runs_request(tmp_path):
    runtime = _FakeProposedActionsRuntime()
    store = AgentWorkspaceStore(
        sessions_root=tmp_path / "sessions",
        session_id="chat_worker_threaded",
    )
    snapshot = store.append_context_snapshot(
        {"source": "selector", "competence": "canvas"}
    )
    request = build_workspace_chat_request(
        store,
        text="предложи действия",
        invocation_context={"surface": "selector", "competence": "canvas"},
        context_snapshot=snapshot,
        settings=runtime.settings,
    )
    handle = create_agent_chat_worker(runtime=runtime, request=request)
    loop = QEventLoop()
    completed = []
    failed = []
    cancelled = []
    timed_out = []

    handle.worker.completed.connect(lambda payload: completed.append(payload))
    handle.worker.failed.connect(lambda payload: failed.append(payload))
    handle.worker.cancelled.connect(lambda payload: cancelled.append(payload))
    handle.thread.finished.connect(loop.quit)
    QTimer.singleShot(5000, lambda: (timed_out.append(True), loop.quit()))

    handle.start()
    loop.exec()

    assert not timed_out
    assert not handle.is_running()
    assert not failed
    assert not cancelled
    assert completed[0].status == "completed"
    assert completed[0].request_id == request.request_id
    assert len(completed[0].proposed_actions) == 3


def test_chat_worker_cancel_before_run_emits_cancelled(tmp_path):
    runtime = _FakeProposedActionsRuntime()
    store = AgentWorkspaceStore(
        sessions_root=tmp_path / "sessions",
        session_id="chat_worker_cancelled",
    )
    snapshot = store.append_context_snapshot(
        {"source": "selector", "competence": "canvas"}
    )
    request = build_workspace_chat_request(
        store,
        text="предложи действия",
        invocation_context={"surface": "selector", "competence": "canvas"},
        context_snapshot=snapshot,
        settings=runtime.settings,
    )
    worker = AgentChatWorker(runtime=runtime, request=request)
    cancelled = []
    completed = []

    worker.cancelled.connect(lambda payload: cancelled.append(payload))
    worker.completed.connect(lambda payload: completed.append(payload))

    worker.cancel()
    worker.run()

    assert not completed
    assert cancelled[0].status == "cancelled"
    assert cancelled[0].diagnostics["code"] == "agent.chat_worker_cancelled"


def test_workspace_shows_streaming_transcript_and_provider_diagnostics(tmp_path):
    runtime = _FakeStreamingWorkspaceRuntime()
    store = AgentWorkspaceStore(
        sessions_root=tmp_path / "sessions",
        session_id="streaming_workspace_session",
    )
    window = AgentWorkspaceWindow(
        runtime=runtime,
        context=_build_context_snapshot_for_test(subject_id="node_1"),
        store=store,
    )

    window.submit_task_text("сделай потоковый ответ")

    try:
        assert _wait_until(
            lambda: "Черновой ответ" in window.views.transcript_view.toPlainText()
        )
        assert window._pending_stream_messages
    finally:
        runtime.finish_stream.set()
    assert _wait_for_workspace_idle(window)

    messages = store.load_messages(limit=10)
    timeline = store.load_timeline(limit=10)
    assert [message["role"] for message in messages] == ["user", "assistant"]
    assert messages[1]["content"] == "Финальный ответ."
    assert messages[1]["metadata"]["profile_id"] == "assistant-main"
    assert messages[1]["metadata"]["model"] == "openai/gpt-5-mini"
    assert messages[1]["metadata"]["total_tokens"] == 123
    assert messages[1]["metadata"]["cost_usd"] == 0.12
    assert timeline[1]["metadata"]["chat_result"]["provider"] == "assistant-main"
    assert timeline[1]["metadata"]["chat_result"]["model"] == "openai/gpt-5-mini"
    assert timeline[1]["metadata"]["chat_result"]["usage"]["total_tokens"] == 123
    from PySide6.QtCore import QUrl

    window.views.transcript_view.anchorClicked.emit(
        QUrl(f"screph-chat:toggle/{messages[1]['id']}")
    )
    final_text = window.views.transcript_view.toPlainText()
    assert "Финальный ответ." in final_text
    assert "profile_id=assistant-main" in final_text
    assert "model=openai/gpt-5-mini" in final_text
    assert "total_tokens=123" in final_text


def test_token_counter_restores_older_turns_beyond_timeline_preview(tmp_path, monkeypatch):
    from ai_agent.chat.workspace_state import AgentWorkspaceStateStore

    store = AgentWorkspaceStore(sessions_root=tmp_path / "sessions", mirror_project_history=False)
    monkeypatch.setattr(store, "_refresh_session_index_safe", lambda: None)
    for request_id, tokens in (("first", 40), ("last", 60)):
        store.append_timeline_event(kind="agent_response", metadata={"chat_result": {
            "request_id": request_id, "usage": {"source": "codex", "scope": "turn",
            "total_tokens": tokens, "usage_complete": True, "cost_usd": None}}})
        if request_id == "first":
            for _ in range(505):
                store.append_timeline_event(kind="action_status")
    window = AgentWorkspaceWindow(runtime=_FakeWorkspaceActionRuntime(), store=store,
        state_store=AgentWorkspaceStateStore(path=tmp_path / "ui.json"))
    try:
        assert window.views.usage_snapshot().total_tokens == 100
        window._reload_from_store()
        assert window.views.usage_snapshot().total_tokens == 100
    finally:
        window.close()


def test_workspace_chat_wraps_long_lines_without_width_growth(tmp_path):
    runtime = _FakeWorkspaceActionRuntime()
    store = AgentWorkspaceStore(
        sessions_root=tmp_path / "sessions",
        session_id="long_line_workspace_session",
    )
    window = AgentWorkspaceWindow(
        runtime=runtime,
        context=_build_context_snapshot_for_test(subject_id="node_1"),
        store=store,
    )
    window.resize(420, 320)
    _APP.processEvents()
    initial_size_hint = window.sizeHint().width()
    initial_minimum_hint = window.minimumSizeHint().width()

    assert window.views.transcript_view.lineWrapMode() == (
        window.views.transcript_view.LineWrapMode.WidgetWidth
    )
    assert window.views.task_edit.lineWrapMode() == window.views.task_edit.LineWrapMode.WidgetWidth
    assert window.views.transcript_view.wordWrapMode() == (
        QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere
    )
    assert window.views.task_edit.wordWrapMode() == (
        QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere
    )
    assert window.views.transcript_view.horizontalScrollBarPolicy() == (
        Qt.ScrollBarPolicy.ScrollBarAsNeeded
    )
    assert window.views.task_edit.horizontalScrollBarPolicy() == (
        Qt.ScrollBarPolicy.ScrollBarAsNeeded
    )
    assert window.views.transcript_view.sizePolicy().horizontalPolicy() == (
        QSizePolicy.Policy.Expanding
    )
    assert window.views.task_edit.sizePolicy().horizontalPolicy() == QSizePolicy.Policy.Expanding
    assert window.views.task_edit.parent() is window.views.composer_frame
    assert window.views.composer_frame.isAncestorOf(window.views.llm_model_selector)
    assert window.views.send_btn.parent() is window.views.composer_footer

    long_line = "x" * 10000
    store.append_message(role="user", content=long_line)
    window._refresh_transcript_view()
    window.views.task_edit.setPlainText(long_line)
    _APP.processEvents()

    assert window.sizeHint().width() == initial_size_hint
    assert window.minimumSizeHint().width() == initial_minimum_hint
    assert long_line in window.views.transcript_view.toPlainText()
    window.show()
    _APP.processEvents()
    frame = window.views.composer_frame
    assert frame.minimumSizeHint().width() <= 420
    assert window.width() == max(420, initial_minimum_hint)
    assert frame.width() <= window.views.tabs.width()
    send_rect = window.views.send_btn.geometry()
    tools_rect = window.views.composer_menu_button.geometry()
    assert frame.contentsRect().contains(
        window.views.send_btn.mapTo(frame, window.views.send_btn.rect().center())
    )
    assert not send_rect.intersects(tools_rect)
    assert abs(send_rect.center().y() - tools_rect.center().y()) <= 1
    assert window.views.clear_input_action in window.views.composer_menu.actions()
    window.views.clear_input_action.trigger()
    assert not window.views.task_edit.toPlainText()


def test_workspace_composer_enter_uses_send_button_and_shift_enter_keeps_newline(tmp_path):
    window = AgentWorkspaceWindow(
        runtime=_FakeWorkspaceActionRuntime(),
        store=AgentWorkspaceStore(sessions_root=tmp_path / "sessions"),
    )
    try:
        window.views.send_btn.send_requested.disconnect(window.submit_task)
        clicks = []
        window.views.send_btn.send_requested.connect(lambda: clicks.append(True))
        composer = window.views.task_edit
        assert not window.views.send_btn.isEnabled()
        composer.setPlainText("Задача")
        composer.moveCursor(composer.textCursor().MoveOperation.End)
        assert window.views.send_btn.isEnabled()

        QTest.keyClick(composer, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
        assert composer.toPlainText() == "Задача\n"
        assert clicks == []

        QTest.keyClick(composer, Qt.Key.Key_Return)
        assert clicks == [True]

        window.views.clear_input_action.trigger()
        assert composer.toPlainText() == ""
        composer.setPlainText("Следующий запрос")

        stops = []
        window.views.stop_btn.stop_requested.connect(lambda: stops.append(True))
        window.views.set_chat_input_enabled(False, can_stop=True)
        assert not window.views.stop_btn.isHidden() and window.views.stop_btn.isEnabled()
        assert composer.isEnabled() and window.views.clear_input_action.isEnabled()
        assert not window.views.conversation_controls.backend.isEnabled()
        assert not window.views.conversation_controls.options_menu.isEnabled()
        QTest.keyClick(composer, Qt.Key.Key_Return)
        assert clicks == [True, True] and not stops
    finally:
        window.close()
