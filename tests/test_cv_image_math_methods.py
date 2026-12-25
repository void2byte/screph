"""Image math operations: algorithms, method contract, chain, graph, agent and picker."""

from dataclasses import replace
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from screen_selector.cv.app_mode import AppMode
from screen_selector.cv.methods.core.registry import get_method
from screen_selector.cv.pipeline.registry import get_step_definitions_from_registry
from screen_selector.cv.methods.core.types import CVFrame, CVResultStatus
from screen_selector.cv.methods.image_math import IMAGE_MATH_CATEGORY, IMAGE_MATH_METHODS
from screen_selector.cv.pipeline.engine import run_pipeline_on_frame
from screen_selector.cv.pipeline.method_graph_ui.adapters import pipeline_spec_to_graph_spec
from screen_selector.cv.pipeline.method_graph_ui.catalog import get_graph_node_catalog
from screen_selector.cv.pipeline.method_graph_ui.lazy_runtime import run_lazy_method_flow_on_frame_traced
from screen_selector.cv.pipeline.method_graph_ui.models import deserialize_graph_spec_strict, serialize_graph_spec
from screen_selector.cv.pipeline.models import (
    PipelineSpec, StepSpec, deserialize_pipeline_spec_strict, serialize_pipeline_spec,
)
from vision.cv_algorithms.gradient_statistics import gradient_statistics
from vision.cv_algorithms.image_statistics import (
    high_frequency_energy, intensity_statistics, local_entropy, local_std,
)

METHOD_NAMES = [cls.name for cls in IMAGE_MATH_METHODS]
PREFIX = {
    "gradient_statistics": "gradient", "local_std": "local_std", "local_entropy": "entropy",
    "high_frequency_energy": "hf", "intensity_statistics": "intensity",
}


def _flat(value=20):
    image = np.full((60, 60, 3), value, np.uint8)
    image[::17, ::13] = 255  # isolated stars the median must remove
    return image


def _object():
    image = _flat()
    cv2.rectangle(image, (15, 15), (45, 45), (200, 200, 200), -1)
    cv2.putText(image, "A", (22, 40), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 0, 0), 2)
    return image


def test_gradient_statistics_separates_empty_space_from_objects():
    params = {"operator": "scharr", "median": 5, "statistic": "percentile", "percentile": 98}
    empty = gradient_statistics(_flat(), params)
    busy = gradient_statistics(_object(), params)
    assert empty["metrics"]["gradient.score"] == 0.0  # the median removed the stars
    assert busy["metrics"]["gradient.score"] > 500
    assert busy["metrics"]["gradient.score"] == busy["metrics"]["gradient.percentile"]
    assert busy["mask"].dtype == np.uint8 and busy["mask"].shape == (60, 60)
    assert 0 < busy["metrics"]["gradient.mask_ratio"] < 1
    sobel = gradient_statistics(_object(), {**params, "operator": "sobel", "statistic": "mean"})
    assert sobel["metrics"]["gradient.score"] == sobel["metrics"]["gradient.mean"]
    lap = gradient_statistics(_object(), {**params, "operator": "laplacian", "median": 0})
    assert lap["metrics"]["gradient.operator"] == "laplacian"


@pytest.mark.parametrize("function, prefix", [
    (local_std, "local_std"), (local_entropy, "entropy"),
    (high_frequency_energy, "hf"), (intensity_statistics, "intensity"),
])
def test_texture_features_rank_object_above_flat_background(function, prefix):
    flat = function(np.full((40, 40), 30, np.uint8), {})
    busy = function(_object(), {})
    assert flat["metrics"][f"{prefix}.score"] <= busy["metrics"][f"{prefix}.score"]
    assert busy["mask"].shape == (60, 60)
    for key in ("score", "mean", "std", "percentile", "max", "mask_ratio"):
        assert f"{prefix}.{key}" in busy["metrics"]


def test_entropy_and_spectrum_reference_values():
    halves = np.zeros((32, 32), np.uint8)
    halves[:, 16:] = 255
    assert local_entropy(halves, {"bins": 2})["metrics"]["entropy.global"] == pytest.approx(1.0)
    noise = np.random.default_rng(1).integers(0, 256, (64, 64), dtype=np.uint8)
    smooth = cv2.GaussianBlur(noise, (0, 0), 6)
    assert (high_frequency_energy(noise, {})["metrics"]["hf.spectral_ratio"]
            > high_frequency_energy(smooth, {})["metrics"]["hf.spectral_ratio"])


@pytest.mark.parametrize("name", METHOD_NAMES)
@pytest.mark.parametrize("mode", list(AppMode))
def test_registered_in_math_category_for_every_mode(name, mode):
    method = get_method(name, cv_mode=mode)
    assert method is not None and method.category == IMAGE_MATH_CATEGORY
    descriptor = method.get_descriptor()
    assert descriptor.supports_ui and descriptor.supports_pipeline and descriptor.supports_headless
    assert "mask" in [port.key for port in descriptor.outputs]
    assert get_graph_node_catalog(mode)[method.step_type].category == IMAGE_MATH_CATEGORY


@pytest.mark.parametrize("name", METHOD_NAMES)
def test_single_run_has_preview_and_empty_or_invalid_input_is_config_error(name, qapp):
    method = get_method(name)
    result = method.run(None, _object(), {})
    assert result.status in (None, CVResultStatus.OK)
    assert result.preview_qimg is not None and not result.preview_qimg.isNull()
    assert f"{PREFIX[method.step_type]}.score" in result.metrics
    for image, params in ((np.zeros((0, 0, 3), np.uint8), {}), (_object(), {"percentile": 150}),
                          (_object(), {"statistic": "median"})):
        failed = method.run(None, image, params)
        assert failed.status == CVResultStatus.USER_CONFIG_ERROR
        assert failed.mask is None and failed.issues


def test_gradient_rejects_unknown_operator_and_bad_median():
    method = get_method("Gradient-Statistics")
    for params in ({"operator": "roberts"}, {"median": -1}, {"median": 99}):
        assert method.run_as_step(_object(), params, {}).status == CVResultStatus.USER_CONFIG_ERROR


def test_chain_and_graph_match_single_run_after_round_trip():
    params = {"operator": "sobel", "median": 3, "statistic": "mean", "mask_threshold": 80.0}
    expected = gradient_statistics(_object(), params)
    spec = PipelineSpec(steps=[
        StepSpec("blur", "preprocess_median_blur", params={}),
        StepSpec("grad", "gradient_statistics", params=params),
    ])
    linear = deserialize_pipeline_spec_strict(serialize_pipeline_spec(spec))
    graph = deserialize_graph_spec_strict(serialize_graph_spec(pipeline_spec_to_graph_spec(linear)))
    single_spec = PipelineSpec(steps=[StepSpec("grad", "gradient_statistics", params=params)])
    alone = run_pipeline_on_frame(CVFrame.from_roi_image(_object()), single_spec)
    np.testing.assert_array_equal(alone.mask, expected["mask"])
    assert alone.metrics["gradient_statistics.gradient.score"] == pytest.approx(expected["metrics"]["gradient.score"])
    chain = run_pipeline_on_frame(CVFrame.from_roi_image(_object()), linear)
    flow, _ = run_lazy_method_flow_on_frame_traced(CVFrame.from_roi_image(_object()), graph)
    for frame in (chain, flow):
        assert frame.status == CVResultStatus.OK
        assert "gradient_statistics.gradient.score" in frame.metrics
        assert frame.mask.shape == (60, 60)
    np.testing.assert_array_equal(chain.mask, flow.mask)


@pytest.mark.parametrize("step_type", sorted(PREFIX))
def test_every_operation_runs_in_a_chain_headless(step_type):
    defaults = get_step_definitions_from_registry()[step_type].default_params
    frame = run_pipeline_on_frame(
        CVFrame.from_roi_image(_object()), PipelineSpec(steps=[StepSpec("s", step_type, params=defaults)]),
    )
    assert frame.status == CVResultStatus.OK
    assert f"{step_type}.{PREFIX[step_type]}.score" in frame.metrics


# --- agent (MCP) -----------------------------------------------------------

@pytest.fixture
def agent_cv(qtbot, tmp_path):
    from PySide6.QtWidgets import QComboBox, QWidget
    from ai_agent import AIAgentRuntime, AgentContextSnapshot
    from ai_agent.history import AgentHistoryStore
    from screen_selector.cv.methods.core.params_editor import MethodParamsEditor
    from tests.test_ai_agent_cv_param_patch_routes import _SettingsManager

    panel = QWidget()
    qtbot.addWidget(panel)
    panel.settings_manager = _SettingsManager({"ai_agent.enabled": True})
    panel.execution_context = SimpleNamespace(method_catalog_mode="general")
    panel._method_params_by_mode = {}
    panel.method_params_editor = MethodParamsEditor(panel, include_auto_tune=False)
    panel.method_params_editor.set_mode("Gradient-Statistics")
    panel.mode_box = QComboBox(panel)
    runtime = AIAgentRuntime(settings_manager=panel.settings_manager, history_store=AgentHistoryStore(
        history_path=tmp_path / "history.jsonl", mirror_project_history=False))
    runtime.attach("cv", panel)
    return SimpleNamespace(panel=panel, runtime=runtime,
                           context=AgentContextSnapshot(source="cv", competence="cv", session_id="math"))


def test_agent_reads_and_patches_gradient_parameters(agent_cv):
    from ai_agent import ActionRequest
    from ai_agent.contracts import ActionStatus

    read = agent_cv.runtime.apply_action(ActionRequest("cv.explain_method", context=agent_cv.context))
    assert read.status == ActionStatus.APPLIED, read
    state = read.output_payload["method_parameters"]
    properties = state["editable_patch_schema"]["properties"]
    assert set(properties["operator"]["enum"]) == {"scharr", "sobel", "laplacian"}
    assert {"median", "statistic", "percentile", "mask_threshold"} <= set(properties)
    request = ActionRequest("cv.apply_param_patch", context=agent_cv.context, input_payload={
        "patch": {"operator": "sobel", "percentile": 95.0}, "expected_revision": state["revision"]})
    preview = agent_cv.runtime.preview_action(request)
    assert preview.status == ActionStatus.PREVIEW, preview
    applied = agent_cv.runtime.apply_action(replace(request, confirmed=True, preview_token=preview.preview_token))
    assert applied.status == ActionStatus.APPLIED, applied
    params = agent_cv.panel.method_params_editor.get_params()
    assert params["operator"] == "sobel" and params["percentile"] == 95.0


@pytest.mark.parametrize("category,key", [("step", "gradient_statistics"), ("node", "local_entropy")])
def test_agent_describes_math_operations(agent_cv, category, key):
    from ai_agent import ActionRequest
    from ai_agent.contracts import ActionStatus

    result = agent_cv.runtime.apply_action(ActionRequest(
        "cv.describe_operation", {"category": category, "key": key}, context=agent_cv.context))
    assert result.status is ActionStatus.APPLIED, result
    assert result.output_payload["operation"]["step_type"] in PREFIX


# --- collapsible picker group ----------------------------------------------

def _picker(qtbot, selected=None):
    from screen_selector.cv.panel.constants import populate_single_method_box
    from screen_selector.cv.panel.method_picker import MethodPicker

    picker = MethodPicker()
    qtbot.addWidget(picker)
    entries = [("edges", "Edges (Canny)", "Edges"), ("color", "Color", "Color"),
               ("math", "Статистика градиента", "Gradient-Statistics"),
               ("math", "Локальная энтропия", "Local-Entropy")]
    populate_single_method_box(None, picker, selected, method_entries=entries)
    return picker


def _rows(picker):
    from screen_selector.cv.panel.constants import MODE_KEY_ROLE
    return {picker.itemData(row, MODE_KEY_ROLE): picker.view().isRowHidden(row)
            for row in range(picker.count()) if picker.itemData(row, MODE_KEY_ROLE)}


def _header_row(picker):
    from screen_selector.cv.panel.constants import GROUP_ROLE, HEADER_ROLE
    return next(row for row in range(picker.count())
                if picker.itemData(row, HEADER_ROLE) and picker.itemData(row, GROUP_ROLE) == "math")


def test_math_group_is_collapsed_and_header_click_toggles(qtbot):
    from PySide6.QtCore import QPoint, Qt

    picker = _picker(qtbot, "Edges")
    picker.show()
    picker.showPopup()
    qtbot.waitUntil(lambda: picker.view().window().isVisible())
    hidden = _rows(picker)
    assert hidden["Gradient-Statistics"] and hidden["Local-Entropy"] and not hidden["Edges"]
    header = _header_row(picker)
    assert picker.itemText(header).startswith("▸")
    view = picker.view()
    point = view.visualRect(picker.model().index(header, 0)).center()
    qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=point)
    assert not any(_rows(picker).values())
    assert picker.itemText(header).startswith("▾")
    point = view.visualRect(picker.model().index(header, 0)).center()
    qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=point)
    assert _rows(picker)["Local-Entropy"]
    picker.hidePopup()


def test_selected_operation_in_collapsed_group_stays_visible(qtbot):
    picker = _picker(qtbot, "Local-Entropy")
    picker.apply_group_visibility()
    rows = _rows(picker)
    assert not rows["Local-Entropy"] and rows["Gradient-Statistics"]


def test_plain_combo_shows_math_header_without_collapse(qtbot):
    from PySide6.QtWidgets import QComboBox
    from screen_selector.cv.panel.constants import populate_single_method_box

    combo = QComboBox()
    qtbot.addWidget(combo)
    populate_single_method_box(None, combo, None, method_entries=[("math", "Локальное СКО", "Local-Std")])
    assert [combo.itemText(row) for row in range(combo.count())] == ["— Математика изображения —", "Локальное СКО"]


def test_graph_quick_add_hides_math_until_search_or_category(qtbot):
    from screen_selector.cv.pipeline.method_graph_ui.quick_add_dialog import QuickAddNodeDialog

    dialog = QuickAddNodeDialog(list(get_graph_node_catalog(AppMode.GENERAL).items()))
    qtbot.addWidget(dialog)

    def listed():
        from PySide6.QtCore import Qt
        return {dialog.list_widget.item(i).data(Qt.ItemDataRole.UserRole)
                for i in range(dialog.list_widget.count())}

    assert "gradient_statistics" not in listed() and "canny" in listed()
    dialog.search_edit.setText("градиент")
    assert "gradient_statistics" in listed()
    dialog.search_edit.clear()
    dialog.category_box.setCurrentIndex(dialog.category_box.findData("math"))
    assert listed() >= set(PREFIX)


@pytest.mark.parametrize("locale, title, header", [
    ("en_US", "Gradient statistics", "Image math"), ("zh_CN", "梯度统计", "图像数学"),
])
def test_math_labels_are_translated_in_the_contexts_the_code_uses(qapp, qtbot, locale, title, header):
    from pathlib import Path
    from PySide6.QtCore import QTranslator
    from screen_selector.cv.panel.constants import GROUP_ROLE, HEADER_ROLE

    translator = QTranslator()
    assert translator.load(str(Path(__file__).resolve().parents[1] / "i18n" / f"{locale}_auto.qm"))
    qapp.installTranslator(translator)
    try:
        method = get_method("Gradient-Statistics")
        assert method.display_name == title
        labels = {p.name: p.label for p in method.get_params_schema(None)}
        assert labels["operator"] != "Оператор" and labels["median"] != "Медиана перед градиентом"
        picker = _picker(qtbot, "Edges")
        picker.apply_group_visibility()
        assert picker.itemText(_header_row(picker)) == f"▸ {header}"
    finally:
        qapp.removeTranslator(translator)
