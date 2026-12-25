from __future__ import annotations

from types import SimpleNamespace

from ai_agent import AIAgentRuntime, ActionRequest, AgentContextSnapshot
from ai_agent.contracts import ActionStatus
from ai_agent.ui.selector_integration import (
    build_selector_context,
    ensure_selector_agent_runtime,
)
from screen_selector.selector.domain.graph import GraphManager
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.domain.selection_subject import SelectionSubject


from tests.settings_test_double import MutableSettingsTestDouble

class _FakeSettingsManager(MutableSettingsTestDouble):
    def __init__(self, values=None):
        self.values = dict(values or {})

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value


def _make_canvas_with_selected_element():
    graph = GraphManager()
    root = ScreenElement(10, 20, 110, 220, name="RootRegion")
    graph.add_element(root)
    signal = SimpleNamespace(emit=lambda: None)
    data_manager = SimpleNamespace(trigger_auto_save=lambda: None)
    main_window = SimpleNamespace(mark_dirty=lambda: None)
    canvas = SimpleNamespace(
        graph_manager=graph,
        elements_cache=graph.elements,
        features_cache={},
        elements_changed_signal=signal,
        data_manager=data_manager,
        main_window_logic=main_window,
        update_view=lambda: None,
        view=SimpleNamespace(
            set_agent_preview_overlay=lambda overlay: None,
            clear_agent_preview_overlay=lambda: None,
        ),
        current_project_file_path="C:/demo/project.json",
        selection_subject=SelectionSubject.element(root.id),
    )
    return canvas, root


def test_runtime_returns_explicit_unsupported_task_response():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    context = AgentContextSnapshot(source="workspace", competence="agent")

    response = runtime.accept_user_task(
        "совсем непонятная команда без маршрута",
        source="workspace",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.unsupported_task"
    assert response.diagnostics["source"] == "workspace"
    assert response.diagnostics["competence"] == "agent"
    assert "не распознал" in response.answer


def test_selector_integration_builds_context_and_attaches_canvas_runtime():
    canvas, root = _make_canvas_with_selected_element()
    selector_window = SimpleNamespace(
        settings_manager=_FakeSettingsManager(),
        canvas_controller=canvas,
    )

    context = build_selector_context(selector_window)
    runtime = ensure_selector_agent_runtime(selector_window)

    assert context.source == "selector"
    assert context.subject_id == root.id
    assert selector_window.ai_agent_runtime is runtime

    assert runtime.action_router.adapters["selector_commands"].canvas is canvas


def test_selector_context_is_metadata_only_and_does_not_read_pixels_or_capture():
    class UnreadableCapture:
        def __getattribute__(self, name):
            raise AssertionError(f"Initial context must not read Capture: {name}")

    canvas, root = _make_canvas_with_selected_element()
    selector_window = SimpleNamespace(
        settings_manager=_FakeSettingsManager(),
        canvas_controller=canvas,
        screen_capture_widget=UnreadableCapture(),
    )

    context = build_selector_context(selector_window)
    payload = vars(context)

    assert payload == {
        "source": "selector",
        "competence": "canvas",
        "subject_type": "element",
        "subject_id": root.id,
        "project_path": "C:/demo/project.json",
        "session_id": "",
        "metadata": {"selected_element_ids": [root.id], "subject_source": "selection"},
    }
    serialized = repr(payload)
    assert "RootRegion" not in serialized
    assert all(token not in serialized for token in ("geometry", "capture", "image", "pixels"))
