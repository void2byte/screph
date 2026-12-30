from types import SimpleNamespace

import numpy as np
from PySide6.QtGui import QImage

from screen_selector.cv.methods.core.nodes import PromptSegmentationMethod
from screen_selector.cv.methods.core.sam_base import BaseSAMCVMethod
from screen_selector.cv.methods.core.types import CVFrame, CVIssue, CVResult, CVResultStatus
from screen_selector.cv.methods.text_ocr.settings_access import OCR_TESSERACT_PATH_KEY
from screen_selector.cv.history import integration as cv_history_integration
from screen_selector.cv.panel.apply_handler import (
    _build_apply_warning_details,
    _build_no_visible_result_label,
    _frame_has_meaningful_result,
    execute_apply,
    finalize_apply,
)
from screen_selector.cv.panel.constants import UI_MODE_SINGLE_METHOD
from screen_selector.cv.panel.constants import UI_MODE_PIPELINE_LINEAR
from screen_selector.cv.panel import params as cv_panel_params
from screen_selector.cv.panel.params import (
    mark_params_dirty,
    on_auto_recalculate_result_toggled,
    run_auto_recalculate_result,
)
from screen_selector.cv.processing.algorithms_runner import run_mode_frame
from screen_selector.cv.pipeline.facade import run_pipeline_frame
from screen_selector.cv.pipeline.method_graph_ui.adapters import pipeline_spec_to_graph_spec
from screen_selector.cv.pipeline.method_graph_ui.catalog import build_graph_node
from screen_selector.cv.pipeline.method_graph_ui.graph_runtime import MethodFlowRuntimeSupport
from screen_selector.cv.pipeline.method_graph_ui.graph_runtime import run_method_flow_on_frame_traced
from screen_selector.cv.pipeline.method_graph_ui.models import (
    GraphOutputBinding,
    GraphSpec,
    new_graph_edge,
)
from screen_selector.cv.pipeline.method_graph_ui.payload_inspector import (
    build_node_payload_text,
    get_node_image_payload_preview_pair,
)
from screen_selector.cv.pipeline.models import PipelineSpec, StepSpec


class _CheckStub:
    def __init__(self, checked: bool):
        self._checked = checked

    def isChecked(self) -> bool:
        return self._checked


class _ApplyNowButtonStub:
    def __init__(self):
        self.visible = None

    def setVisible(self, visible: bool) -> None:
        self.visible = bool(visible)


class _SettingsManagerStub:
    def set_setting(self, *_args, **_kwargs):
        return None

    def get_setting(self, *_args, **_kwargs):
        return {}


class _PanelDirtyStub:
    def __init__(self, *, auto_recalculate: bool, apply_to_full: bool):
        self._params_dirty = False
        self.auto_recalculate_result_chk = _CheckStub(auto_recalculate)
        self.apply_to_full_image_chk = _CheckStub(apply_to_full)
        self.apply_now_btn = _ApplyNowButtonStub()
        self.mw = SimpleNamespace(settings_manager=_SettingsManagerStub())
        self.calls = []

    def apply(self, *, force_save: bool, show_warning_dialogs=None, automatic=False):
        self.calls.append(force_save)


class _PipelinePanelStub:
    def __init__(self, *, graph_enabled: bool = False):
        self.pipeline_editor = SimpleNamespace(
            get_runtime_mode_key=lambda: "pipeline_graph" if graph_enabled else "pipeline_linear",
            is_advanced_runtime_selected=lambda: graph_enabled,
            get_runtime_graph_spec=lambda: GraphSpec(),
            get_spec=lambda: PipelineSpec(),
        )


class _TextPanelStub:
    def __init__(self, tesseract_path: str = ""):
        self.mw = SimpleNamespace(
            settings_manager=SimpleNamespace(
                get_setting=lambda key, default=None, expected_type=None: (
                    tesseract_path if key == OCR_TESSERACT_PATH_KEY else default
                )
            )
        )

    def tr(self, text: str) -> str:
        return text


class _LabelStub:
    def __init__(self):
        self.value = ""

    def setText(self, text: str) -> None:
        self.value = str(text)


class _PreviewStub:
    def __init__(self):
        self.cleared = False

    def clear(self) -> None:
        self.cleared = True

    def width(self) -> int:
        return 320

    def height(self) -> int:
        return 240

    def setPixmap(self, _pixmap) -> None:
        return None


class _SignalStub:
    def __init__(self):
        self.payloads = []

    def emit(self, *_args, **_kwargs) -> None:
        self.payloads.append((_args, _kwargs))


class _FinalizePanelStub(_TextPanelStub):
    def __init__(self, tesseract_path: str = ""):
        super().__init__(tesseract_path=tesseract_path)
        self.preview = _PreviewStub()
        self.metrics_label = _LabelStub()
        self.result_ready = _SignalStub()


class _ApplyExecutePanelStub(_FinalizePanelStub):
    def __init__(self):
        super().__init__()
        self.apply_to_full_image_chk = _CheckStub(False)
        self.mode_box = object()
        self._params_dirty = True


def test_mark_params_dirty_requests_auto_recalculation():
    panel = _PanelDirtyStub(auto_recalculate=True, apply_to_full=False)

    mark_params_dirty(panel)

    assert panel._params_dirty is True
    assert panel.calls == [False]


def test_enabling_auto_recalculation_refreshes_current_result():
    panel = _PanelDirtyStub(auto_recalculate=True, apply_to_full=False)
    panel._params_dirty = True

    on_auto_recalculate_result_toggled(panel, True)

    assert panel.calls == [False]
    assert panel.apply_now_btn.visible is None


def test_auto_recalculate_result_refreshes_without_saving():
    panel = _PanelDirtyStub(auto_recalculate=True, apply_to_full=False)

    assert run_auto_recalculate_result(panel) is True

    assert panel.calls == [False]


def test_auto_recalculate_result_can_be_disabled():
    panel = _PanelDirtyStub(auto_recalculate=False, apply_to_full=False)

    assert run_auto_recalculate_result(panel) is False

    assert panel.calls == []


def test_object_analysis_state_projection_never_triggers_parameter_preview():
    panel = _PanelDirtyStub(auto_recalculate=True, apply_to_full=False)
    panel._restoring_selection_analysis_state = True

    mark_params_dirty(panel)

    assert panel.calls == []
    assert panel._params_dirty is False


def test_object_analysis_sync_holds_projection_guard_for_the_whole_restore(monkeypatch):
    panel = SimpleNamespace(_restoring_selection_analysis_state=False)
    observed = []
    monkeypatch.setattr(
        cv_history_integration,
        "_sync_to_selected_element_analysis_state",
        lambda current, _element_id, *, stale_policy=None: observed.append(
            (current._restoring_selection_analysis_state, stale_policy)
        )
        or True,
    )

    restored = cv_history_integration.sync_to_selected_element(
        panel,
        "roi-2",
        stale_policy="clear",
    )

    assert restored is True
    assert observed == [(True, "clear")]
    assert panel._restoring_selection_analysis_state is False


def test_selecting_empty_linear_pipeline_does_not_start_auto_recalculation(monkeypatch):
    panel = _PanelDirtyStub(auto_recalculate=True, apply_to_full=False)
    panel.pipeline_editor = SimpleNamespace(get_spec=lambda: PipelineSpec())
    monkeypatch.setattr(
        cv_panel_params,
        "get_current_algo_ui_mode",
        lambda _panel: UI_MODE_PIPELINE_LINEAR,
    )

    mark_params_dirty(panel)

    assert panel.calls == []
    assert panel._params_dirty is False


def test_empty_linear_pipeline_is_reported_as_error():
    panel = _PipelinePanelStub(graph_enabled=False)

    frame = run_pipeline_frame(panel, roi_img=None, spec=PipelineSpec())

    assert frame.metrics["error"] == "Pipeline is empty"
    assert frame.metrics["runtime"] == "pipeline_linear"
    assert frame.normalized_status() == CVResultStatus.USER_CONFIG_ERROR
    assert frame.metrics["cv_status"] == CVResultStatus.USER_CONFIG_ERROR.value
    assert frame.issue_data()[0]["code"] == "empty_pipeline"


def test_execute_apply_blocks_empty_linear_pipeline_before_recipe_capture(
    monkeypatch,
):
    panel = _ApplyExecutePanelStub()
    panel.pipeline_editor = SimpleNamespace(
        get_runtime_mode_key=lambda: UI_MODE_PIPELINE_LINEAR,
        get_spec=lambda: PipelineSpec(),
    )
    panel.context_ports = SimpleNamespace()
    finalized = []
    monkeypatch.setattr(
        "screen_selector.cv.panel.apply_handler.get_current_algo_mode_key",
        lambda _panel: "Pipeline",
    )
    monkeypatch.setattr(
        "screen_selector.cv.panel.apply_handler.get_current_algo_ui_mode",
        lambda _panel: UI_MODE_PIPELINE_LINEAR,
    )
    monkeypatch.setattr(
        "screen_selector.cv.panel.apply_handler.capture_apply_request",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("empty pipeline must not capture an execution recipe")
        ),
    )
    monkeypatch.setattr(
        "screen_selector.cv.panel.apply_handler.finalize_apply",
        lambda *args, **kwargs: finalized.append((args, kwargs)),
    )

    execute_apply(panel, force_save=True, show_warning_dialogs=True)

    assert len(finalized) == 1
    frame = finalized[0][0][1]
    assert frame.normalized_status() == CVResultStatus.USER_CONFIG_ERROR
    assert frame.issue_data()[0]["code"] == "empty_pipeline"
    assert finalized[0][1]["show_warning_dialogs"] is False


def test_graph_runtime_does_not_auto_fallback_to_linear(monkeypatch):
    panel = _PipelinePanelStub(graph_enabled=True)
    called = {"linear_runtime": False}

    def _fake_analyze(_graph_spec, *, frame=None):
        return MethodFlowRuntimeSupport(
            compatible=True,
            executable=False,
            issues=["Graph requires unsupported runtime-only node"],
            warnings=["Try exporting explicitly if appropriate"],
        )

    def _fake_conversion(_graph_spec):
        return SimpleNamespace(
            compatible=True,
            spec=PipelineSpec(steps=[]),
            issues=[],
            warnings=[],
        )

    def _unexpected_linear_runtime(*_args, **_kwargs):
        called["linear_runtime"] = True
        raise AssertionError("linear runtime fallback must not be used automatically")

    monkeypatch.setattr(
        "screen_selector.cv.pipeline.method_graph_ui.graph_runtime.analyze_method_flow_runtime",
        _fake_analyze,
    )
    monkeypatch.setattr(
        "screen_selector.cv.pipeline.method_graph_ui.adapters.graph_spec_to_pipeline_spec",
        _fake_conversion,
    )
    monkeypatch.setattr(
        "screen_selector.cv.pipeline.facade.run_pipeline_on_frame_traced",
        _unexpected_linear_runtime,
    )

    frame = run_pipeline_frame(panel, roi_img=None)

    assert called["linear_runtime"] is False
    assert frame.metrics["error"] == "The processing graph cannot be executed directly."
    assert frame.metrics["runtime"] == "advanced_method_flow"
    assert frame.metrics["linear_export_available"] is True
    assert "unsupported runtime-only node" in "\n".join(frame.metrics.get("issues", []))
    assert frame.normalized_status() == CVResultStatus.USER_CONFIG_ERROR
    assert frame.metrics["cv_status"] == CVResultStatus.USER_CONFIG_ERROR.value
    assert frame.issue_data()[0]["code"] == "method_flow_not_executable"


def test_graph_runtime_does_not_run_dependent_method_on_base_image_after_error(
    monkeypatch,
):
    from screen_selector.cv.methods.core import registry as method_registry

    gamma_method = method_registry.get_method_by_step_type(
        "preprocess_gamma"
    )
    canny_method = method_registry.get_method_by_step_type("canny")
    assert gamma_method is not None
    assert canny_method is not None
    downstream_calls = []

    def fail_upstream(*_args, **_kwargs):
        raise RuntimeError("synthetic upstream failure")

    def record_downstream(*_args, **_kwargs):
        downstream_calls.append(True)
        raise AssertionError(
            "dependent method must not run on the base image"
        )

    monkeypatch.setattr(
        gamma_method,
        "run_node_result",
        fail_upstream,
    )
    monkeypatch.setattr(
        canny_method,
        "run_node_result",
        record_downstream,
    )
    graph = GraphSpec(
        output_binding=GraphOutputBinding(result_node_id="out"),
        nodes=[
            build_graph_node("source_image", node_id="src"),
            build_graph_node("preprocess_gamma", node_id="gamma"),
            build_graph_node("canny", node_id="edges"),
            build_graph_node("result_output", node_id="out"),
        ],
        edges=[
            new_graph_edge("src", "image", "gamma", "image"),
            new_graph_edge("gamma", "image", "edges", "image"),
            new_graph_edge("edges", "mask", "out", "mask"),
        ],
    )

    frame, trace = run_method_flow_on_frame_traced(
        CVFrame.from_roi_image(
            np.full((12, 12, 3), 100, dtype=np.uint8)
        ),
        graph,
    )

    assert downstream_calls == []
    trace_by_id = {entry["id"]: entry for entry in trace}
    assert trace_by_id["gamma"]["runtime_state"] == "error"
    assert trace_by_id["edges"]["runtime_state"] == "error"
    assert trace_by_id["edges"]["debug"]["missing_required_ports"] == [
        "image"
    ]
    assert {
        issue["code"] for issue in frame.issue_data()
    } >= {
        "method_flow_node_runtime_error",
        "method_flow_required_input_unavailable",
    }
    assert frame.normalized_status() == CVResultStatus.RUNTIME_ERROR


def test_graph_runtime_discards_payload_from_problem_result_before_downstream(
    monkeypatch,
):
    from screen_selector.cv.methods.core import registry as method_registry

    gamma_method = method_registry.get_method_by_step_type("preprocess_gamma")
    canny_method = method_registry.get_method_by_step_type("canny")
    assert gamma_method is not None
    assert canny_method is not None
    downstream_calls = []

    def fail_upstream_with_payload(frame, _params, *, context):
        return CVResult.failure(
            "synthetic upstream failure",
            status=CVResultStatus.RUNTIME_ERROR,
            code="synthetic_upstream_failure",
            source=context.step_type,
            image=frame.working_image,
        )

    def record_downstream(*_args, **_kwargs):
        downstream_calls.append(True)
        raise AssertionError("problem-result payload must not reach downstream")

    monkeypatch.setattr(gamma_method, "run_node_result", fail_upstream_with_payload)
    monkeypatch.setattr(canny_method, "run_node_result", record_downstream)
    graph = GraphSpec(
        output_binding=GraphOutputBinding(result_node_id="out"),
        nodes=[
            build_graph_node("source_image", node_id="src"),
            build_graph_node("preprocess_gamma", node_id="gamma"),
            build_graph_node("canny", node_id="edges"),
            build_graph_node("result_output", node_id="out"),
        ],
        edges=[
            new_graph_edge("src", "image", "gamma", "image"),
            new_graph_edge("gamma", "image", "edges", "image"),
            new_graph_edge("edges", "mask", "out", "mask"),
        ],
    )

    frame, trace = run_method_flow_on_frame_traced(
        CVFrame.from_roi_image(np.full((12, 12, 3), 100, dtype=np.uint8)),
        graph,
    )

    assert downstream_calls == []
    trace_by_id = {entry["id"]: entry for entry in trace}
    assert trace_by_id["gamma"]["runtime_state"] == "error"
    assert trace_by_id["gamma"]["output_payloads"]
    assert not any(
        payload["available"] for payload in trace_by_id["gamma"]["output_payloads"]
    )
    assert trace_by_id["gamma"]["qimg"] is None
    assert trace_by_id["edges"]["runtime_state"] == "error"
    assert trace_by_id["edges"]["debug"]["missing_required_ports"] == ["image"]
    assert {
        issue["code"] for issue in frame.issue_data()
    } >= {
        "synthetic_upstream_failure",
        "method_flow_required_input_unavailable",
    }
    assert frame.normalized_status() == CVResultStatus.RUNTIME_ERROR


def test_if_mask_does_not_use_opposite_branch_when_selected_branch_is_empty():
    graph = GraphSpec(
        output_binding=GraphOutputBinding(result_node_id="out"),
        nodes=[
            build_graph_node("source_image", node_id="src"),
            build_graph_node("const_bool", node_id="flag", params={"value": True}),
            build_graph_node("adaptive_threshold", node_id="masker"),
            build_graph_node("if_mask", node_id="gate"),
            build_graph_node("result_output", node_id="out"),
        ],
        edges=[
            new_graph_edge("src", "image", "masker", "image"),
            new_graph_edge("flag", "value", "gate", "condition"),
            new_graph_edge("masker", "mask", "gate", "false_mask"),
            new_graph_edge("gate", "mask", "out", "mask"),
        ],
    )

    frame, trace = run_method_flow_on_frame_traced(
        CVFrame.from_roi_image(np.zeros((8, 8, 3), dtype=np.uint8)),
        graph,
    )

    assert frame.mask is None
    warning_text = "\n".join(str(item or "") for item in frame.metrics.get("warnings", []))
    assert "Opposite branch was not used automatically" in warning_text
    control_entries = [
        entry
        for entry in trace
        if str(entry.get("trace_role") or "") == "control"
    ]
    assert control_entries
    assert control_entries[0]["runtime_state"] == "error"
    assert control_entries[0]["debug"]["used_fallback"] is False
    branch_entry = next(
        entry
        for entry in frame.artifacts["method_flow_edge_payloads"]
        if entry["target_node_id"] == "gate"
        and entry["target_port_key"] == "false_mask"
    )
    assert branch_entry["state"] == "rejected"
    assert branch_entry["active"] is False
    assert branch_entry["reason"] == "Branch was not selected by control node."


def test_method_flow_requires_explicit_result_output():
    graph = GraphSpec(
        nodes=[
            build_graph_node("source_image", node_id="src"),
            build_graph_node(
                "preprocess_gamma",
                node_id="gamma",
                params={"gamma": 0.5},
            ),
        ],
        edges=[
            new_graph_edge("src", "image", "gamma", "image"),
        ],
    )

    frame, trace = run_method_flow_on_frame_traced(
        CVFrame.from_roi_image(np.zeros((8, 8, 3), dtype=np.uint8)),
        graph,
    )

    assert trace == []
    assert frame.metrics["error"] == "Processing graph is not executable yet."
    assert "output binding has no result_node_id" in "\n".join(
        frame.metrics.get("issues", [])
    ).lower()
    assert frame.normalized_status() == CVResultStatus.USER_CONFIG_ERROR
    assert frame.metrics["cv_status"] == CVResultStatus.USER_CONFIG_ERROR.value
    assert frame.issue_data()[0]["code"] == "method_flow_not_executable"


def test_linear_pipeline_import_uses_explicit_apply_mask_adapter_at_runtime():
    graph = pipeline_spec_to_graph_spec(
        PipelineSpec(
            steps=[
                StepSpec(id="masker", type="adaptive_threshold", params={}),
                StepSpec(id="edges", type="canny", params={}),
            ]
        )
    )

    frame, trace = run_method_flow_on_frame_traced(
        CVFrame.from_roi_image(np.full((16, 16, 3), 255, dtype=np.uint8)),
        graph,
    )

    assert frame.metrics.get("error") in (None, "")
    assert any(entry.get("type") == "apply_mask_to_image" for entry in trace)
    assert not any(
        "linear_import_mask_fallback" in dict(entry.get("debug") or {})
        for entry in trace
    )


def test_image_to_image_trace_exposes_input_output_preview_pair():
    graph = GraphSpec(
        output_binding=GraphOutputBinding(result_node_id="out"),
        nodes=[
            build_graph_node("source_image", node_id="src"),
            build_graph_node(
                "preprocess_gamma",
                node_id="gamma",
                params={"gamma": 0.5},
            ),
            build_graph_node("result_output", node_id="out"),
        ],
        edges=[
            new_graph_edge("src", "image", "gamma", "image"),
            new_graph_edge("gamma", "image", "out", "image"),
        ],
    )
    image = np.zeros((8, 8, 3), dtype=np.uint8)
    image[:, :, 0] = np.arange(8, dtype=np.uint8)[None, :] * 20

    frame, trace = run_method_flow_on_frame_traced(
        CVFrame.from_roi_image(image),
        graph,
    )
    panel = SimpleNamespace(_pipeline_frame=frame, _pipeline_step_previews=trace)

    pair = get_node_image_payload_preview_pair(panel, "gamma")

    assert pair is not None
    assert pair.input_port_key == "image"
    assert pair.output_port_key == "image"
    assert pair.input_qimg.width() == 8
    assert pair.output_qimg.width() == 8
    assert pair.same_geometry is True
    assert "Image input/output preview" in build_node_payload_text(panel, "gamma")


def test_graph_runtime_preserves_spatial_state_for_connected_geometry_changed_image():
    graph = GraphSpec(
        output_binding=GraphOutputBinding(result_node_id="out"),
        nodes=[
            build_graph_node("source_image", node_id="src"),
            build_graph_node(
                "preprocess_resize",
                node_id="resize",
                params={"mode": "scale", "scale": 2.0},
            ),
            build_graph_node(
                "canny",
                node_id="edges",
                params={"threshold1": 20, "threshold2": 60, "blur": 1},
            ),
            build_graph_node("result_output", node_id="out"),
        ],
        edges=[
            new_graph_edge("src", "image", "resize", "image"),
            new_graph_edge("resize", "image", "edges", "image"),
            new_graph_edge("edges", "mask", "out", "mask"),
        ],
    )
    image = np.zeros((24, 24, 3), dtype=np.uint8)
    image[6:18, 6:18] = 255

    frame, trace = run_method_flow_on_frame_traced(
        CVFrame.from_roi_image(image),
        graph,
    )
    panel = SimpleNamespace(_pipeline_frame=frame, _pipeline_step_previews=trace)
    pair = get_node_image_payload_preview_pair(panel, "resize")

    assert frame.mask is not None
    assert frame.mask.shape == image.shape[:2]
    assert frame.metrics["spatial_payloads_remapped_to_base"] is True
    assert frame.metrics["spatial_current_shape"] == [48, 48, 3]
    assert pair is not None
    assert pair.input_qimg.width() == 24
    assert pair.output_qimg.width() == 48
    assert pair.same_geometry is False


def test_graph_runtime_maps_connected_point_prompt_after_geometry(monkeypatch):
    from screen_selector.cv.methods.core import registry as method_registry

    seen = {}

    class RecordingPromptMethod(PromptSegmentationMethod):
        name = "_RecordingMobileSam"
        display_name = "Recording Mobile SAM"
        step_type = "mobile_sam"

        def run_with_point(self, panel, current_img, point_xy, params):
            seen["mode"] = "point"
            seen["shape"] = tuple(int(item) for item in current_img.shape)
            seen["point_xy"] = tuple(point_xy)
            mask = np.ones(current_img.shape[:2], dtype=np.uint8) * 255
            return CVResult(mask=mask, contours=None, metrics={"ok": True}, preview_qimg=None)

        def run(self, panel, roi_img, params, *, force_save=False):
            raise AssertionError("connected point prompt should select point mode")

    original_get_method = method_registry.get_method_by_step_type

    def _get_method(step_type, *args, **kwargs):
        if step_type == "mobile_sam":
            return RecordingPromptMethod()
        return original_get_method(step_type, *args, **kwargs)

    monkeypatch.setattr(method_registry, "get_method_by_step_type", _get_method)
    graph = GraphSpec(
        output_binding=GraphOutputBinding(result_node_id="out"),
        nodes=[
            build_graph_node("source_image", node_id="src"),
            build_graph_node("source_point_prompt", node_id="prompt"),
            build_graph_node(
                "preprocess_resize",
                node_id="resize",
                params={"mode": "scale", "scale": 2.0},
            ),
            build_graph_node("mobile_sam", node_id="sam"),
            build_graph_node("result_output", node_id="out"),
        ],
        edges=[
            new_graph_edge("src", "image", "resize", "image"),
            new_graph_edge("resize", "image", "sam", "image"),
            new_graph_edge("prompt", "point", "sam", "point"),
            new_graph_edge("sam", "mask", "out", "mask"),
        ],
    )
    base_frame = CVFrame.from_roi_image(np.zeros((4, 5, 3), dtype=np.uint8))
    base_frame.set_point_prompt(2, 3)

    frame, _trace = run_method_flow_on_frame_traced(base_frame, graph)

    assert seen["mode"] == "point"
    assert seen["shape"] == (8, 10, 3)
    assert seen["point_xy"] == (4, 6)
    assert frame.mask is not None
    assert frame.mask.shape == (4, 5)
    assert frame.metrics["spatial_payloads_remapped_to_base"] is True


def test_graph_runtime_does_not_use_ambient_prompt_when_point_port_is_disconnected(monkeypatch):
    from screen_selector.cv.methods.core import registry as method_registry

    seen = {}

    class PipelineFallbackPromptMethod(PromptSegmentationMethod):
        name = "_PipelineFallbackMobileSam"
        display_name = "Pipeline Fallback Mobile SAM"
        step_type = "mobile_sam"

        def run_with_point(self, panel, current_img, point_xy, params):
            raise AssertionError("disconnected point port must not use ambient prompt")

        def run(self, panel, roi_img, params, *, force_save=False):
            seen["mode"] = "pipeline"
            seen["shape"] = tuple(int(item) for item in roi_img.shape)
            mask = np.ones(roi_img.shape[:2], dtype=np.uint8) * 255
            return CVResult(mask=mask, contours=None, metrics={"pipeline": True}, preview_qimg=None)

    original_get_method = method_registry.get_method_by_step_type

    def _get_method(step_type, *args, **kwargs):
        if step_type == "mobile_sam":
            return PipelineFallbackPromptMethod()
        return original_get_method(step_type, *args, **kwargs)

    monkeypatch.setattr(method_registry, "get_method_by_step_type", _get_method)
    graph = GraphSpec(
        output_binding=GraphOutputBinding(result_node_id="out"),
        nodes=[
            build_graph_node("source_image", node_id="src"),
            build_graph_node(
                "preprocess_resize",
                node_id="resize",
                params={"mode": "scale", "scale": 2.0},
            ),
            build_graph_node("mobile_sam", node_id="sam"),
            build_graph_node("result_output", node_id="out"),
        ],
        edges=[
            new_graph_edge("src", "image", "resize", "image"),
            new_graph_edge("resize", "image", "sam", "image"),
            new_graph_edge("sam", "mask", "out", "mask"),
        ],
    )
    base_frame = CVFrame.from_roi_image(np.zeros((4, 5, 3), dtype=np.uint8))
    base_frame.set_point_prompt(2, 3)

    frame, _trace = run_method_flow_on_frame_traced(base_frame, graph)

    assert seen["mode"] == "pipeline"
    assert seen["shape"] == (8, 10, 3)
    assert frame.mask is not None
    assert frame.mask.shape == (4, 5)


def test_ocr_tesseract_missing_is_not_treated_as_meaningful_result():
    frame = CVFrame(
        mask=np.zeros((16, 16), dtype=np.uint8),
        preview_qimg=QImage(16, 16, QImage.Format.Format_Grayscale8),
        metrics={"error": "Tesseract not found"},
    )

    assert _frame_has_meaningful_result(frame) is False


def test_ocr_tesseract_missing_builds_user_friendly_warning():
    panel = _TextPanelStub()
    frame = CVFrame(metrics={"error": "Tesseract not found"})

    label = _build_no_visible_result_label(panel, "Text / OCR", frame)
    details = _build_apply_warning_details(panel, "Text / OCR", frame)

    assert "Tesseract OCR не найден" in label
    assert "tesseract.exe" in label
    assert "Настройки компьютерного зрения -> OCR" in details


def test_no_visible_result_label_uses_structured_issue_without_error_metric():
    issue = CVIssue(
        "Result Output node is disconnected",
        status=CVResultStatus.USER_CONFIG_ERROR,
        code="method_flow_not_executable",
        source="method_flow",
    )
    frame = CVFrame(status=CVResultStatus.USER_CONFIG_ERROR, issues=(issue,))

    label = _build_no_visible_result_label(None, "Pipeline", frame)

    assert label == "Result Output node is disconnected"


def test_finalize_apply_ocr_tesseract_warning_offers_cv_settings_action(monkeypatch):
    panel = _FinalizePanelStub()
    frame = CVFrame(metrics={"error": "Tesseract not found"})
    captured = {}

    monkeypatch.setattr(
        "screen_selector.cv.panel.apply_handler._refresh_outputs_bar_safely",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(
        "screen_selector.cv.panel.apply_handler.clear_overlay",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(
        "screen_selector.cv.panel.apply_handler._show_apply_warning_dialog",
        lambda _panel, **kwargs: captured.update(kwargs),
    )

    finalize_apply(
        panel,
        frame,
        "Text / OCR",
        force_save=True,
        show_warning_dialogs=True,
    )

    assert captured["action_label"] == "Открыть настройки CV"
    assert callable(captured["action_callback"])


def test_set_last_frame_outputs_publishes_status_into_metrics():
    from screen_selector.cv.panel.apply_handler import _set_last_frame_outputs

    issue = CVIssue(
        "Backend failed",
        status=CVResultStatus.RUNTIME_ERROR,
        code="backend_failed",
        source="unit_test",
    )
    panel = SimpleNamespace()
    frame = CVFrame(metrics={"runtime": "unit"}, status=issue.status, issues=(issue,))

    _set_last_frame_outputs(panel, frame)

    assert panel.last_metrics["runtime"] == "unit"
    assert panel.last_metrics["cv_status"] == CVResultStatus.RUNTIME_ERROR.value
    assert panel.last_metrics["cv_issues"][0]["code"] == "backend_failed"


def test_sam_missing_backend_returns_runtime_error_status():
    class _MissingBackendSAM(BaseSAMCVMethod):
        name = "_MissingBackendSAM"
        display_name = "Missing Backend SAM"
        step_type = "_missing_backend_sam"
        backend_name = "_missing"

        def _acquire_backend(self, panel=None):
            raise ImportError("missing sam dependency")

    result = _MissingBackendSAM().run(
        None,
        np.zeros((8, 8, 3), dtype=np.uint8),
        {},
    )

    assert result.normalized_status() == CVResultStatus.RUNTIME_ERROR
    assert result.issue_data()[0]["code"] == "sam_backend_unavailable"
    assert "missing sam dependency" in result.metrics["error"]


def test_sam_empty_backend_result_is_ok_empty():
    class _EmptyBackend:
        provenance = {}
        def segment_auto(self, _img):
            return None, None, {}

    class _EmptySAM(BaseSAMCVMethod):
        name = "_EmptySAM"
        display_name = "Empty SAM"
        step_type = "_empty_sam"
        backend_name = "_empty"

        def _acquire_backend(self, panel=None):
            from contextlib import nullcontext
            return nullcontext(_EmptyBackend())

    result = _EmptySAM().run_as_step(
        np.zeros((8, 8, 3), dtype=np.uint8),
        {},
        {},
    )

    assert result.normalized_status() == CVResultStatus.OK_EMPTY
    assert result.metrics == {}


def test_omniparser_backend_error_returns_explicit_runtime_issue(monkeypatch):
    from screen_selector.cv.methods.omniparser.method import OmniParserCVMethod

    monkeypatch.setattr(
        "screen_selector.cv.methods.omniparser.method.run_omniparser_method",
        lambda *_args, **_kwargs: ([], None, {"error": "omni model missing", "count": 0}),
    )

    result = OmniParserCVMethod().run(
        None,
        np.zeros((8, 8, 3), dtype=np.uint8),
        {},
    )

    assert result.normalized_status() == CVResultStatus.RUNTIME_ERROR
    assert result.issue_data()[0]["code"] == "omniparser_runtime_error"
    assert result.metrics["error"] == "omni model missing"


def test_omniparser_settings_opener_materializes_cv_settings_page(monkeypatch):
    from PySide6.QtWidgets import QApplication, QWidget

    from screen_selector.cv.methods.omniparser.method import (
        _open_omniparser_models_tab,
    )

    app = QApplication.instance() or QApplication([])
    selected_pages = []
    selected_tabs = []

    class _CvSettingsTab:
        def select_settings_subpage(self, attr):
            selected_tabs.append(attr)

    class _FakeMainWindow(QWidget):
        def __init__(self):
            super().__init__()
            self.cv_settings_tab = None

        def _page_index_for_attr(self, attr):
            assert attr == "cv_settings_tab"
            return 7

        def _select_page_index(self, index):
            selected_pages.append(index)
            self.cv_settings_tab = _CvSettingsTab()

        def show(self):
            return None

        def raise_(self):
            return None

        def activateWindow(self):
            return None

    main_window = _FakeMainWindow()
    monkeypatch.setattr("gui.main_window.MainWindow", _FakeMainWindow)

    _open_omniparser_models_tab(None)

    assert app is QApplication.instance()
    assert selected_pages == [7]
    assert selected_tabs == ["omniparser_tab"]
    main_window.close()


def test_text_ocr_tesseract_error_returns_explicit_user_config_issue(monkeypatch):
    from screen_selector.cv.methods.text_ocr.method import TextOCRCVMethod

    monkeypatch.setattr(
        "screen_selector.cv.methods.text_ocr.method.run_text_ocr",
        lambda *_args, **_kwargs: (
            np.zeros((8, 8), dtype=np.uint8),
            [],
            {"error": "Tesseract not found"},
            None,
        ),
    )

    result = TextOCRCVMethod().run_as_step(
        np.zeros((8, 8, 3), dtype=np.uint8),
        {},
        {},
    )

    assert result.normalized_status() == CVResultStatus.USER_CONFIG_ERROR
    assert result.issue_data()[0]["code"] == "ocr_tesseract_unavailable"
    assert result.metrics["error"] == "Tesseract not found"


def test_text_ocr_no_words_is_ok_empty(monkeypatch):
    from screen_selector.cv.methods.text_ocr.method import TextOCRCVMethod

    monkeypatch.setattr(
        "screen_selector.cv.methods.text_ocr.method.run_text_ocr",
        lambda *_args, **_kwargs: (
            np.zeros((8, 8), dtype=np.uint8),
            [],
            {"words_count": 0, "ocr_text": "", "ocr_data": [], "ocr_lines": []},
            None,
        ),
    )

    result = TextOCRCVMethod().run_as_step(
        np.zeros((8, 8, 3), dtype=np.uint8),
        {},
        {},
    )

    assert result.normalized_status() == CVResultStatus.OK_EMPTY
    assert result.issue_data() == []


def test_yolo_backend_error_returns_explicit_runtime_issue(monkeypatch):
    from screen_selector.cv.methods.seg_yolo.method import YoloSegCVMethod

    monkeypatch.setattr(
        "screen_selector.cv.methods.seg_yolo.method.run_yolo_segmentation",
        lambda *_args, **_kwargs: (None, {"error": "yolo load failed"}),
    )

    result = YoloSegCVMethod().run_as_step(
        np.zeros((8, 8, 3), dtype=np.uint8),
        {"model_path": "missing.pt"},
        {},
    )

    assert result.normalized_status() == CVResultStatus.RUNTIME_ERROR
    assert result.issue_data()[0]["code"] == "yolo_runtime_error"
    assert result.metrics["error"] == "yolo load failed"


def test_superpixels_missing_backend_is_not_an_empty_success(monkeypatch):
    from vision.cv_algorithms import segmentation
    from screen_selector.cv.methods.seg_superpixels.method import SuperpixelsCVMethod

    monkeypatch.setattr(segmentation.cv2, "ximgproc", None, raising=False)
    result = SuperpixelsCVMethod().run(None, np.zeros((8, 8, 3), dtype=np.uint8), {})
    assert result.normalized_status() == CVResultStatus.RUNTIME_ERROR
    assert result.issue_data()[0]["code"] == "superpixels_runtime_error"
    assert result.mask is None
    assert "unavailable" in result.metrics["error"]


def test_run_mode_frame_reports_method_exception_details(monkeypatch):
    class _BrokenMethod:
        def run_node(self, *_args, **_kwargs):
            raise RuntimeError("broken CV method")

    panel = SimpleNamespace(
        method_params_editor=None,
        mw=SimpleNamespace(
            settings_manager=SimpleNamespace(
                get_setting=lambda key, default=None, expected_type=None: (
                    "general" if key == "cv.app_mode" else default
                )
            )
        ),
    )

    monkeypatch.setattr(
        "screen_selector.cv.processing.algorithms_runner.get_current_algo_mode_key",
        lambda _panel: "Seg-GrabCut",
    )
    monkeypatch.setattr(
        "screen_selector.cv.processing.algorithms_runner.get_current_algo_ui_mode",
        lambda _panel: UI_MODE_SINGLE_METHOD,
    )
    monkeypatch.setattr(
        "screen_selector.cv.methods.core.registry.get_method",
        lambda _mode, *, cv_mode: _BrokenMethod(),
    )

    frame = run_mode_frame(panel, np.zeros((12, 12, 3), dtype=np.uint8), force_save=True)

    assert "broken CV method" in frame.metrics["error"]
    assert frame.metrics["exception_type"] == "RuntimeError"
    assert frame.metrics["failed_stage"] == "method.run_node"


def test_run_mode_frame_resolves_method_from_current_app_mode(monkeypatch):
    from screen_selector.cv.app_mode import AppMode

    captured = []
    panel = SimpleNamespace(
        method_params_editor=None,
        mw=SimpleNamespace(
            settings_manager=SimpleNamespace(
                get_setting=lambda key, default=None, expected_type=None: (
                    "industrial" if key == "cv.app_mode" else default
                )
            )
        ),
    )
    monkeypatch.setattr(
        "screen_selector.cv.processing.algorithms_runner.get_current_algo_mode_key",
        lambda _panel: "Industrial-Only",
    )
    monkeypatch.setattr(
        "screen_selector.cv.processing.algorithms_runner.get_current_algo_ui_mode",
        lambda _panel: UI_MODE_SINGLE_METHOD,
    )
    monkeypatch.setattr(
        "screen_selector.cv.methods.core.registry.get_method",
        lambda name, *, cv_mode: captured.append((name, cv_mode)) or None,
    )

    run_mode_frame(panel, np.zeros((4, 4, 3), dtype=np.uint8))

    assert captured == [("Industrial-Only", AppMode.INDUSTRIAL)]


def test_execute_apply_surfaces_processing_exception_details(monkeypatch):
    panel = _ApplyExecutePanelStub()
    panel.context_ports = SimpleNamespace(
        input=SimpleNamespace(
            capture_selected_roi=lambda _panel: (
                _ for _ in ()
            ).throw(ValueError("ROI unavailable"))
        )
    )
    captured = {}

    monkeypatch.setattr(
        "screen_selector.cv.panel.apply_handler.get_current_algo_mode_key",
        lambda _panel: "Seg-GrabCut",
    )
    monkeypatch.setattr(
        "screen_selector.cv.panel.apply_handler.get_current_algo_ui_mode",
        lambda _panel: UI_MODE_SINGLE_METHOD,
    )
    monkeypatch.setattr(
        "screen_selector.cv.panel.apply_handler._refresh_outputs_bar_safely",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(
        "screen_selector.cv.panel.apply_handler.clear_overlay",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(
        "screen_selector.cv.panel.apply_handler._show_apply_warning_dialog",
        lambda _panel, **kwargs: captured.update(kwargs),
    )

    execute_apply(panel, force_save=True, show_warning_dialogs=True)

    assert "ROI unavailable" in panel.metrics_label.value
    assert "processing: ValueError: ROI unavailable" in captured["details"]
