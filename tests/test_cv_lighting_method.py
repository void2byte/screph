import numpy as np
import pytest

from screen_selector.cv.app_mode import AppMode
from screen_selector.cv.methods.core.registry import get_method
from screen_selector.cv.methods.core.types import (
    CVExecutionContext, CVExecutionMode, CVFrame, CVResultStatus,
)
from screen_selector.cv.pipeline.engine import run_pipeline_on_frame
from screen_selector.cv.pipeline.method_graph_ui.adapters import pipeline_spec_to_graph_spec
from screen_selector.cv.pipeline.method_graph_ui.lazy_runtime import run_lazy_method_flow_on_frame_traced
from screen_selector.cv.pipeline.method_graph_ui.models import (
    deserialize_graph_spec_strict, serialize_graph_spec,
)
from screen_selector.cv.pipeline.models import (
    PipelineSpec, StepSpec, deserialize_pipeline_spec_strict, serialize_pipeline_spec,
)
from vision.cv_algorithms.lighting import LIGHTING_DEFAULTS, apply_lighting


@pytest.mark.parametrize("mode", list(AppMode))
def test_lighting_available_as_single_method_and_image_step(mode):
    method = get_method("Lighting", cv_mode=mode)
    assert method is not None
    descriptor = method.get_descriptor()
    assert descriptor.supports_ui and descriptor.supports_pipeline
    assert not descriptor.changes_geometry
    assert descriptor.outputs[0].key == "image"
    assert method.get_default_params(None) == LIGHTING_DEFAULTS


def test_lighting_same_pixels_in_single_chain_and_graph_after_round_trip():
    source = np.arange(32 * 24 * 3, dtype=np.uint8).reshape(24, 32, 3)
    original = source.copy()
    params = {**LIGHTING_DEFAULTS, "brightness": -12, "gamma": 0.8123, "clahe_strength": 0.3}
    expected, _ = apply_lighting(source, **params)
    method = get_method("Lighting")
    single = method.run_node(CVFrame.from_roi_image(source), params,
                             context=CVExecutionContext(mode=CVExecutionMode.UI))
    spec = PipelineSpec(steps=[StepSpec(id="light", type="image_lighting", params=params)])
    restored = deserialize_pipeline_spec_strict(serialize_pipeline_spec(spec))
    assert restored.steps[0].params == params
    linear = run_pipeline_on_frame(CVFrame.from_roi_image(source), restored)
    graph, _ = run_lazy_method_flow_on_frame_traced(
        CVFrame.from_roi_image(source), pipeline_spec_to_graph_spec(restored),
    )
    for frame in (single, linear, graph):
        assert frame.status == CVResultStatus.OK
        np.testing.assert_array_equal(frame.image, expected)
        assert frame.image.shape == source.shape
    np.testing.assert_array_equal(source, original)


def test_lighting_invalid_input_is_config_error_without_success_image():
    method = get_method("Lighting")
    source = np.full((16, 20, 3), 100, np.uint8)
    for image, params in ((source, {"black_point": 220, "white_point": 100}),
                          (source.astype(np.float32), {})):
        result = method.run(None, image, params)
        assert result.status == CVResultStatus.USER_CONFIG_ERROR
        assert result.image is None
        assert result.issues[0].code == "invalid_lighting_input_or_params"


def test_lighting_composes_with_neighbors_and_keeps_each_steps_own_params():
    from vision.cv_algorithms.preprocess import adjust_brightness_contrast, to_grayscale_image
    source = np.random.default_rng(7).integers(0, 256, (60, 80, 3), dtype=np.uint8)
    original = source.copy()
    first = {**LIGHTING_DEFAULTS, "gamma": .8234, "clahe_strength": .35}
    second = {**LIGHTING_DEFAULTS, "brightness": -10, "sharpen": .2}
    spec = PipelineSpec(steps=[
        StepSpec("before", "preprocess_brightness_contrast", params={"alpha": .8, "beta": 12}),
        StepSpec("light-a", "image_lighting", params=first),
        StepSpec("gray", "preprocess_grayscale", params={"keep_channels": False}),
        StepSpec("ignored", "image_lighting", enabled=False, params={"brightness": 100}),
        StepSpec("light-b", "image_lighting", params=second),
    ])
    expected, _ = adjust_brightness_contrast(source, alpha=.8, beta=12)
    expected, _ = apply_lighting(expected, **first)
    expected, _ = to_grayscale_image(expected, keep_channels=False)
    expected, _ = apply_lighting(expected, **second)
    linear = deserialize_pipeline_spec_strict(serialize_pipeline_spec(spec))
    graph = deserialize_graph_spec_strict(serialize_graph_spec(pipeline_spec_to_graph_spec(linear)))
    outputs = [run_pipeline_on_frame(CVFrame.from_roi_image(source), linear)]
    outputs.append(run_lazy_method_flow_on_frame_traced(CVFrame.from_roi_image(source), graph)[0])
    for output in outputs:
        assert output.status == CVResultStatus.OK
        np.testing.assert_array_equal(output.image, expected)
    assert linear.steps[1].params == first and linear.steps[-1].params == second
    np.testing.assert_array_equal(source, original)


def test_lighting_parameters_have_the_same_precision_in_chain_and_graph_forms(qtbot):
    from PySide6.QtWidgets import QWidget
    from screen_selector.cv.pipeline.ui.step_settings_dialog import StepSettingsDialog
    from screen_selector.cv.pipeline.method_graph_ui.node_settings_dialog import AdvancedMethodNodeSettingsDialog
    from screen_selector.cv.pipeline.method_graph_ui.models import GraphNodeSpec

    params = {**LIGHTING_DEFAULTS, "gamma": .8234, "clahe_strength": .3456, "clip_limit": 2.1234}
    step = StepSpec("light", "image_lighting", params=dict(params))
    editor = QWidget()
    qtbot.addWidget(editor)
    editor._get_step_by_id = lambda identity: step if identity == step.id else None
    editor.get_spec = lambda: PipelineSpec(steps=[step])
    editor._on_step_param_changed = lambda identity, key, value: step.params.update({key: value})
    chain_form = StepSettingsDialog(editor, step)
    qtbot.addWidget(chain_form)
    node = GraphNodeSpec("light", "image_lighting", "Lighting", params=dict(params))
    graph_form = AdvancedMethodNodeSettingsDialog(node)
    qtbot.addWidget(graph_form)
    assert chain_form._collect_widget_params() == graph_form.get_result()[2] == params
    # The forms edit their own step/node; changing a draft does not share state.
    graph_form._param_widgets["gamma"].set_value(.9123)
    assert graph_form.get_result()[2]["gamma"] == .9123
    assert chain_form._collect_widget_params()["gamma"] == params["gamma"]
    assert node.params == step.params == params


@pytest.mark.parametrize("grayscale", [False, True])
def test_single_lighting_result_contains_owned_visible_preview(grayscale):
    from screen_selector.cv.utils.roi import qimage_to_numpy_bgr
    source = np.arange(24 * 32 * 3, dtype=np.uint8).reshape(24, 32, 3)
    if grayscale:
        source = source[:, :, 0].copy()
    result = get_method("Lighting").run(None, source, {"gamma": .85})
    assert result.preview_qimg is not None and not result.preview_qimg.isNull()
    expected = (np.repeat(result.image[:, :, None], 3, axis=2)
                if grayscale else result.image.copy())
    result.image[:] = 0
    np.testing.assert_array_equal(qimage_to_numpy_bgr(result.preview_qimg), expected)
