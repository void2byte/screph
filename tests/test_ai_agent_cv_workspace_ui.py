from __future__ import annotations

import json
import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEventLoop, QThread, QTimer
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget

from ai_agent import AIAgentRuntime
from ai_agent.history import AgentHistoryStore
from ai_agent.chat.workspace_state import AgentWorkspaceStateStore
from ai_agent.ui import cv_integration as cv_ui
from ai_agent.ui.cv_workspace import CVAgentWorkspaceWindow
from ai_agent.ui.workspace import AgentWorkspaceStore, AgentWorkspaceWindow
from llm.core.contracts import LLMInvokeResponse, LLMUsage
from tests.test_ai_agent_request_execution import provider as provider_fixture

provider = provider_fixture


_APP = QApplication.instance() or QApplication([])


from tests.settings_test_double import MutableSettingsTestDouble

class _SettingsManager(MutableSettingsTestDouble):
    def __init__(self, values=None) -> None:
        self.values = dict(values or {})

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value


class _Combo:
    def __init__(self, data: str, text: str | None = None) -> None:
        self._data = data
        self._text = text or data

    def currentData(self):
        return self._data

    def currentText(self) -> str:
        return self._text


class _MethodParamsEditor:
    def __init__(self, mode: str = "Edges", params=None) -> None:
        self._mode = mode
        self._params = dict(params or {})

    def get_mode(self):
        return self._mode

    def get_params(self):
        return dict(self._params)


class _PipelineEditor:
    def get_runtime_mode_key(self):
        return "pipeline_graph"

    def get_spec(self):
        from screen_selector.cv.pipeline.models import PipelineSpec, StepSpec

        return PipelineSpec(
            steps=[
                StepSpec(id="step_1", type="edges", enabled=True, params={}),
                StepSpec(id="step_2", type="contours", enabled=False, params={}),
            ]
        )

    def get_graph_spec(self):
        from screen_selector.cv.pipeline.method_graph_ui.catalog import build_graph_node
        from screen_selector.cv.pipeline.method_graph_ui.edit_ops import connect_graph_nodes
        from screen_selector.cv.pipeline.method_graph_ui.models import GraphSpec

        source = build_graph_node("source_image")
        sink = build_graph_node("result_output")
        spec = GraphSpec(nodes=[source, sink], edges=[])
        connect_graph_nodes(
            spec,
            source_node_id=source.id,
            source_port_key="image",
            target_node_id=sink.id,
            target_port_key="image",
        )
        return spec


class _Rect:
    def __init__(self, x, y, width, height) -> None:
        self._x = int(x)
        self._y = int(y)
        self._width = int(width)
        self._height = int(height)

    def x(self):
        return self._x

    def y(self):
        return self._y

    def width(self):
        return self._width

    def height(self):
        return self._height


class _ArrayShape:
    def __init__(self, shape) -> None:
        self.shape = tuple(shape)


def _wait_until(predicate, timeout_ms: int = 5000, interval_ms: int = 25) -> bool:
    if predicate():
        return True
    loop = QEventLoop()
    state = {"ok": False}
    timer = QTimer()
    timer.setInterval(interval_ms)

    def check():
        if predicate():
            state["ok"] = True
            timer.stop()
            loop.quit()

    timer.timeout.connect(check)
    timer.start()
    QTimer.singleShot(timeout_ms, loop.quit)
    loop.exec()
    timer.stop()
    return bool(state["ok"] or predicate())


def _wait_for_workspace_idle(window) -> bool:
    return _wait_until(
        lambda: not window.is_chat_busy()
        and not getattr(window, "_pending_chat_turns", {})
    )


def _make_cv_panel_widget(*, settings_values=None) -> QWidget:
    panel = QWidget()
    panel.mode_box = _Combo("pipeline_graph", "Граф")
    panel.single_method_box = _Combo("Edges", "Edges")
    panel.method_params_editor = _MethodParamsEditor(
        "Edges",
        {"threshold1": 10, "threshold2": 120},
    )
    panel.pipeline_editor = _PipelineEditor()
    panel.last_roi = _ArrayShape((32, 64, 3))
    panel.last_roi_rect = _Rect(5, 7, 64, 32)
    panel.last_roi_error = {}
    panel.last_mask = object()
    panel.last_contours = [object(), object()]
    panel.last_detections = [{"label": "button"}]
    panel.last_elements = []
    panel.last_text = ""
    panel.last_metrics = {"status": "ok", "contours": 2}
    panel.mw = SimpleNamespace(settings_manager=_SettingsManager(settings_values))
    return panel


def test_workspace_submit_cv_explain_task_records_chat_turn(tmp_path, provider, qtbot):
    runtime = AIAgentRuntime(
        # The shared provider fixture replaces only the custom LLM bridge.
        settings_manager=_SettingsManager({
            "ai_agent.enabled": True,
            "ai_agent.agent.default_backend": "custom",
        }),
        history_store=AgentHistoryStore(
            history_path=tmp_path / "history.jsonl",
            mirror_project_history=False,
        ),
    )
    cv_panel = _make_cv_panel_widget()
    qtbot.addWidget(cv_panel)
    runtime.attach("cv", cv_panel)
    calls = []

    def invoke(request):
        assert QThread.currentThread() != _APP.thread()
        calls.append(request)
        if len(calls) == 1:
            response = {
                "type": "tool", "tool": "cv.explain_current_state",
                "arguments": "{}", "answer": "",
            }
        else:
            tool_result = json.loads(request.user_prompt)["tool_conversation"][-1]
            assert tool_result["tool"] == "cv.explain_current_state"
            assert tool_result["result"]["status"] == "applied"
            assert "cv_state" in tool_result["result"]["output"]
            response = {
                "type": "answer", "tool": "", "arguments": "{}",
                "answer": "Текущее состояние CV: " + tool_result["result"]["message"],
            }
        return LLMInvokeResponse(
            json.dumps(response), request.profile_id, request.model_id,
            usage=LLMUsage(20, 10, 30),
        )

    provider[0].invoke = invoke
    store = AgentWorkspaceStore(
        sessions_root=tmp_path / "sessions",
        session_id="cv_workspace_session",
    )
    window = AgentWorkspaceWindow(
        runtime=runtime,
        context=cv_ui.build_cv_agent_context(cv_panel),
        store=store,
        state_store=AgentWorkspaceStateStore(path=tmp_path / "workspace.json"),
    )
    qtbot.addWidget(window)

    window.submit_task_text("объясни текущее состояние CV")
    assert _wait_for_workspace_idle(window)

    messages = store.load_messages(limit=10)
    timeline = store.load_timeline(limit=10)
    actions = store.load_actions(limit=10)
    assert [message["role"] for message in messages] == ["user", "assistant"]
    assert "Текущее состояние CV" in messages[1]["content"]
    assert messages[0]["metadata"]["agent_role"]["key"] == "cv"
    assert messages[1]["metadata"]["agent_role"]["key"] == "cv"
    assert len(calls) == 2
    assert messages[1]["metadata"]["code"] == "agent.tool_agent_completed"
    assert messages[1]["metadata"]["total_tokens"] == 60
    assert messages[1]["metadata"]["chat_result_status"] == "completed"
    assert timeline[0]["kind"] == "user_message"
    assert timeline[1]["kind"] == "agent_response"
    assert [event["kind"] for event in timeline] == ["user_message", "agent_response"]
    assert timeline[0]["role_used"] == "cv"
    assert timeline[1]["role_used"] == "cv"
    snapshots = store.load_context_snapshots(limit=10)
    assert snapshots[-1]["reason"] == "user_message"
    # The snapshot is saved before the images are admitted and the message exists,
    # so the event of the turn links them.
    assert timeline[0]["message_id"] == messages[0]["id"]
    assert timeline[0]["metadata"]["context_snapshot_id"] == snapshots[-1]["id"]
    assert timeline[1]["metadata"]["context_snapshot_id"] == snapshots[-1]["id"]
    assert timeline[0]["metadata"]["chat_request"]["context_snapshot_id"] == (
        snapshots[-1]["id"]
    )
    assert timeline[0]["metadata"]["chat_request"]["request_id"].startswith(
        "chatreq_"
    )
    assert messages[1]["metadata"]["chat_request_id"] == (
        timeline[0]["metadata"]["chat_request"]["request_id"]
    )
    assert timeline[1]["metadata"]["chat_result"]["request_id"] == (
        messages[1]["metadata"]["chat_request_id"]
    )
    assert timeline[1]["metadata"]["chat_result"]["status"] == "completed"
    assert (
        timeline[1]["metadata"]["diagnostics"]["code"]
        == "agent.tool_agent_completed"
    )
    trace = timeline[1]["metadata"]["diagnostics"]["tool_trace"]
    assert len(trace) == 1
    assert trace[0]["kind"] == "cv.explain_current_state"
    assert trace[0]["status"] == "applied"
    assert actions == []  # Read tools have a trace and require no action card.
    turn_records = store.load_turn_process_records(limit=10)
    assert len(turn_records) == 1
    assert turn_records[0]["status"] == "completed"
    assert turn_records[0]["message_id"] == messages[1]["id"]
    assert turn_records[0]["action_id"] == ""
    assert turn_records[0]["metadata"]["phase"] == "chat_turn"
    session_summary = store.load_session_summary()
    assert session_summary["dominant_role"] == "cv"
    assert session_summary["turn_count"] == 1
    assert "объясни текущее состояние CV" in session_summary["last_user_message"]
    assert window.views.actions_list.card_count() == 0


def test_cv_assistant_bridge_installs_panel_and_attaches_runtime():
    host = QWidget()
    layout = QVBoxLayout(host)
    cv_panel = _make_cv_panel_widget()

    assistant_panel = cv_ui.install_cv_agent_panel(cv_panel, layout)
    same_panel = cv_ui.install_cv_agent_panel(cv_panel, layout)

    assert same_panel is assistant_panel
    assert layout.indexOf(assistant_panel) >= 0
    assert isinstance(cv_panel.mw.ai_agent_runtime, AIAgentRuntime)
    assert assistant_panel.runtime is cv_panel.mw.ai_agent_runtime
    assert "CV state snapshot:" in assistant_panel.status_label.text()
    state_text = assistant_panel.state_view.toPlainText()
    assert '"threshold1": 10' in state_text
    assert '"graph_nodes": 2' in state_text
    assert assistant_panel.context.source == "cv"
    assert assistant_panel.context.competence == "cv"
    assert assistant_panel.context.subject_id == "Edges"


def test_cv_assistant_bridge_opens_workspace(monkeypatch):
    captured = {}

    def _fake_open(
        parent,
        *,
        runtime,
        initial_task="",
        context=None,
        submit_initial_task=False,
    ):
        captured["parent"] = parent
        captured["runtime"] = runtime
        captured["initial_task"] = initial_task
        captured["context"] = context
        captured["submit_initial_task"] = submit_initial_task

    monkeypatch.setattr(cv_ui, "open_cv_agent_workspace_window", _fake_open)
    cv_panel = _make_cv_panel_widget()
    assistant_panel = cv_ui.install_cv_agent_panel(cv_panel)

    assistant_panel.open_workspace()

    assert captured["parent"] is cv_panel.mw
    assert captured["runtime"] is cv_panel.mw.ai_agent_runtime
    assert captured["context"].source == "cv"
    assert "CV" in captured["initial_task"]
    assert captured["submit_initial_task"] is False


def test_cv_assistant_bridge_explain_auto_submits_workspace(monkeypatch):
    captured = {}

    def _fake_open(
        parent,
        *,
        runtime,
        initial_task="",
        context=None,
        submit_initial_task=False,
    ):
        captured["parent"] = parent
        captured["runtime"] = runtime
        captured["initial_task"] = initial_task
        captured["context"] = context
        captured["submit_initial_task"] = submit_initial_task

    monkeypatch.setattr(cv_ui, "open_cv_agent_workspace_window", _fake_open)
    cv_panel = _make_cv_panel_widget()
    assistant_panel = cv_ui.install_cv_agent_panel(cv_panel)

    assistant_panel.explain_in_workspace()

    assert captured["parent"] is cv_panel.mw
    assert captured["runtime"] is cv_panel.mw.ai_agent_runtime
    assert captured["context"].source == "cv"
    assert "CV" in captured["initial_task"]
    assert captured["submit_initial_task"] is True


def test_cv_assistant_launcher_installs_and_opens_workspace(monkeypatch):
    captured = {}

    def _fake_open(parent, **kwargs):
        captured["parent"] = parent
        captured["kwargs"] = kwargs
        return "workspace"

    from ai_agent.ui import cv_workspace
    from screen_selector.cv.auto_tune import roi_chat
    target = object()
    monkeypatch.setattr(roi_chat, "ROIChatTarget", lambda panel: target)
    monkeypatch.setattr(cv_workspace, "open_roi_agent_workspace", _fake_open)
    cv_panel = _make_cv_panel_widget(
        settings_values={"ai_agent.enabled": True}
    )

    assert cv_ui.cv_agent_refusal(cv_panel) == ""
    cv_ui.open_cv_agent_workspace(cv_panel)

    assert captured["parent"] is cv_panel.mw
    assert captured["kwargs"]["target"] is target
    assert captured["kwargs"]["submit"] is False


def test_cv_agent_workspace_adds_cv_context_tab(tmp_path):
    cv_panel = _make_cv_panel_widget()
    runtime = AIAgentRuntime(settings_manager=cv_panel.mw.settings_manager)
    runtime.attach("cv", cv_panel)
    context = cv_ui.build_cv_agent_context(cv_panel)
    store = AgentWorkspaceStore(
        sessions_root=tmp_path / "sessions",
        session_id="cv_expanded_workspace",
    )

    window = CVAgentWorkspaceWindow(
        runtime=runtime,
        context=context,
        store=store,
    )

    assert window.views.tabs.tabText(window.views.tabs.count() - 1) == "CV"
    text = window.cv_preview_view.toPlainText()
    assert '"source": "cv"' in text
    assert '"status": "preview"' in text
    assert "cv_state" in text
    assert "threshold1" in text
