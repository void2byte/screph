from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from ai_agent import AIAgentRuntime, AgentContextSnapshot


from tests.settings_test_double import MutableSettingsTestDouble

class _FakeSettingsManager(MutableSettingsTestDouble):
    def __init__(self, values=None):
        self.values = {"ai_agent.enabled": True, **dict(values or {})}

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
    def get_pipeline_authority_generation(self):
        return 0

    def apply_spec_transition(self, *args, **kwargs):
        raise AssertionError("A preview must not mutate the pipeline")

    def get_runtime_mode_key(self):
        return "pipeline_graph"

    def get_spec(self):
        from screen_selector.cv.pipeline.models import PipelineSpec, StepSpec

        return PipelineSpec(
            steps=[
                StepSpec(id="step_1", type="hsv_mask", enabled=True, params={}),
                StepSpec(id="step_2", type="contours_detect", enabled=False, params={}),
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


def _make_cv_panel():
    from types import SimpleNamespace

    panel = SimpleNamespace()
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
    panel.mw = SimpleNamespace(settings_manager=_FakeSettingsManager())
    return panel


def _voice_to_cv_context() -> AgentContextSnapshot:
    return AgentContextSnapshot(
        source="voice",
        competence="voice",
        metadata={
            "target_competence": "cv",
            "target_source": "cv",
        },
    )


def test_runtime_routes_voice_cv_task_via_target_competence_metadata():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.attach("cv", _make_cv_panel())

    response = runtime.accept_user_task(
        "объясни текущее состояние CV",
        source="voice",
        context=_voice_to_cv_context(),
    )

    assert response.diagnostics["code"] == "agent.cv.explain_current_state"
    assert response.diagnostics["status"] == "preview"
    assert "Текущее состояние CV" in response.answer


def test_runtime_routes_voice_cv_pipeline_draft_via_target_competence_metadata():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.attach("cv", _make_cv_panel())

    response = runtime.accept_user_task(
        "create cv pipeline canny -> contours",
        source="voice",
        context=_voice_to_cv_context(),
    )

    assert response.diagnostics["code"] == "agent.cv.create_pipeline_draft_suggested"
    assert response.diagnostics["source"] == "cv"
    assert response.diagnostics["status"] == "preview"
    assert len(response.proposed_actions) == 1
    assert response.proposed_actions[0].kind == "cv.create_pipeline_draft"
    semantic = response.diagnostics["semantic_intent"]
    assert semantic["raw_text"] == "create cv pipeline canny -> contours"
    assert semantic["source"] == "cv"
    assert semantic["target_feature"] == "cv"
    assert semantic["candidate_action_kind"] == "cv.create_pipeline_draft"
    assert semantic["extracted_slots"]["steps"] == ["canny", "contours"]
    assert semantic["requires_confirmation"] is True
    assert response.proposed_actions[0].preview_payload["semantic_intent"] == semantic
