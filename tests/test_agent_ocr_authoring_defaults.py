"""New Agent OCR intents use owner MRU; authored recipes remain explicit."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from ai_agent.contracts import ActionSpec
from ai_agent.adapters.cv import (
    _build_pipeline_draft_spec, _apply_pipeline_patch_operations,
    _build_graph_draft_spec, _apply_graph_patch_operations,
)
from screen_selector.cv.methods.core.params_store import save_method_params
from screen_selector.cv.pipeline.models import PipelineSpec, new_step
from screen_selector.cv.pipeline.method_graph_ui.catalog import build_graph_node
from screen_selector.cv.pipeline.method_graph_ui.models import GraphSpec
from tests.test_ocr_authoring_preference import DiskSettings


@pytest.fixture
def context(tmp_path):
    panel = SimpleNamespace(mw=SimpleNamespace(settings_manager=DiskSettings(tmp_path / "settings.json")),
                            _method_params_by_mode={})
    save_method_params(panel, "Text / OCR", {"backend": "rapidocr_ppocrv5_cyrillic", "psm": 11}, cv_mode="general")
    return panel


def _new_intent(kind, panel, explicit):
    if kind == "linear_draft":
        spec, _, error = _build_pipeline_draft_spec(
            [{"step_type": "text_ocr", "params": explicit}], panel=panel, current_spec=PipelineSpec(),
            spec=ActionSpec(kind="cv.create_pipeline_draft", competence="cv", title="create"), adapter_key="cv")
        assert error is None, error
        return spec.steps[0].params
    if kind == "linear_append":
        original = PipelineSpec(steps=[new_step("preprocess_grayscale")])
        spec, _, _, error = _apply_pipeline_patch_operations(
            [{"op": "append", "steps": [{"step_type": "text_ocr", "params": explicit}]}],
            panel=panel, current_spec=original,
            spec=ActionSpec(kind="cv.patch_pipeline_spec", competence="cv", title="patch"), adapter_key="cv")
        assert error is None, error
        assert len(original.steps) == 1
        return spec.steps[-1].params
    if kind == "graph_draft":
        spec, _, _, _, error = _build_graph_draft_spec(
            ["source_image", {"node_type": "text_ocr", "params": explicit}, "result_output"],
            panel=panel, auto_connect=True, cv_mode="general", execution_family="frame",
            spec=ActionSpec(kind="cv.create_graph_draft", competence="cv", title="create"), adapter_key="cv")
        assert error is None, error
        return next(node.params for node in spec.nodes if node.node_type == "text_ocr")
    original = GraphSpec(nodes=[build_graph_node("source_image")])
    spec, _, _, error = _apply_graph_patch_operations(
        [{"op": "add_node", "node_type": "text_ocr", "params": explicit}], panel=panel,
        current_graph_spec=original,
        spec=ActionSpec(kind="cv.patch_graph_spec", competence="cv", title="patch"), adapter_key="cv")
    assert error is None, error
    assert len(original.nodes) == 1
    return next(node.params for node in spec.nodes if node.node_type == "text_ocr")


@pytest.mark.parametrize("kind", ["linear_draft", "linear_append", "graph_draft", "graph_add"])
@pytest.mark.parametrize("explicit", [{}, {"backend": "tesseract", "preprocess": "otsu", "conf_min": 71}])
def test_agent_new_ocr_intents_seed_mru_and_keep_explicit_overrides(context, kind, explicit):
    before = deepcopy(context.mw.settings_manager.values)
    params = _new_intent(kind, context, explicit)
    assert params["backend"] == explicit.get("backend", "rapidocr_ppocrv5_cyrillic")
    assert params["conf_min"] == explicit.get("conf_min", 40)
    assert params["preprocess"] == explicit.get("preprocess", "none")
    assert params["psm"] == 6, "Only the backend preference is copied from ordinary OCR params"
    assert context.mw.settings_manager.values == before, "Draft construction must be read-only"


@pytest.mark.parametrize("kind", ["linear_draft", "linear_append", "graph_draft", "graph_add"])
def test_explicit_backend_bypasses_corrupt_mru(context, kind):
    save_method_params(context, "Text / OCR", {"backend": "removed-backend"}, cv_mode="general")
    assert _new_intent(kind, context, {"backend": "rapidocr_ppocrv6_tiny"})["backend"] == "rapidocr_ppocrv6_tiny"


def test_generic_and_structural_nodes_keep_catalog_defaults_and_explicit_values(context):
    from screen_selector.cv.methods.core.authoring import seed_new_operation_params
    from screen_selector.cv.pipeline.registry import get_step_definitions_from_registry
    defaults = get_step_definitions_from_registry()["canny"].default_params
    params = seed_new_operation_params(context, "canny", cv_mode="general", explicit_params={"threshold1": 73})
    assert params == {**defaults, "threshold1": 73}
    assert seed_new_operation_params(context, "source_image", cv_mode="general", explicit_params={}) == {}


def test_existing_agent_step_param_patch_does_not_reseed_backend(context):
    original = PipelineSpec(steps=[new_step("text_ocr", {"backend": "tesseract", "conf_min": 40})])
    step_id = original.steps[0].id
    patched, _, _, error = _apply_pipeline_patch_operations(
        [{"op": "update_step", "step_id": step_id, "params": {"conf_min": 75}}], panel=context,
        current_spec=original,
        spec=ActionSpec(kind="cv.patch_pipeline_spec", competence="cv", title="patch"), adapter_key="cv")
    assert error is None, error
    assert patched.steps[0].params["backend"] == "tesseract"
    assert patched.steps[0].params["conf_min"] == 75

def test_agent_payloads_with_params_field_absent_use_mru(context):
    linear, _, error = _build_pipeline_draft_spec(
        ["text_ocr"], panel=context, current_spec=PipelineSpec(),
        spec=ActionSpec(kind="cv.create_pipeline_draft", competence="cv", title="create"), adapter_key="cv")
    assert error is None and linear.steps[0].params["backend"] == "rapidocr_ppocrv5_cyrillic"
    graph, _, _, error = _apply_graph_patch_operations(
        [{"op": "add_node", "node_type": "text_ocr"}], panel=context,
        current_graph_spec=GraphSpec(nodes=[build_graph_node("source_image")]),
        spec=ActionSpec(kind="cv.patch_graph_spec", competence="cv", title="patch"), adapter_key="cv")
    assert error is None
    assert next(node for node in graph.nodes if node.node_type == "text_ocr").params["backend"] == "rapidocr_ppocrv5_cyrillic"
