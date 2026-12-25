from dataclasses import replace

import numpy as np
import pytest

from screen_selector.cv.methods.core.types import CVFrame, is_problem_status
from screen_selector.cv.pipeline.compiler import compile_pipeline_spec
from screen_selector.cv.pipeline.engine import run_pipeline_on_frame
from screen_selector.cv.pipeline.models import (
    deserialize_pipeline_spec,
    serialize_pipeline_spec,
)
from screen_selector.cv.pipeline.spec_identity import (
    CVCatalogBindingState,
    catalog_provenance_from_metadata,
)
from screen_selector.cv.task_catalog.builtins import build_builtin_task_catalog
from screen_selector.cv.task_catalog.loader import (
    catalog_document,
    load_catalog_document,
)
from screen_selector.cv.task_catalog.parameters import (
    RecipeParameter,
    RecipeParameterBinding,
)
from screen_selector.cv.task_catalog.service import TaskCatalogService


@pytest.fixture
def service():
    return TaskCatalogService(build_builtin_task_catalog())


def test_one_control_changes_two_steps_and_preserves_native_roundtrip(service):
    draft = service.create_native_draft(
        "cv.segment_by_color", parameter_values={"cleanup_kernel": 5, "h_max": 0}
    )
    steps = {step.id: step for step in draft.steps}
    assert steps["hsv_mask"].params["open_k"] == 5
    assert steps["morph"].params["close_k"] == 5
    assert steps["hsv_mask"].params["h_max"] == 0
    restored = deserialize_pipeline_spec(serialize_pipeline_spec(draft))
    assert service.parameters_for_draft(restored)["cleanup_kernel"] == 5
    assert (
        compile_pipeline_spec(restored).catalog_binding.state
        is CVCatalogBindingState.RESOLVED
    )
    provenance = catalog_provenance_from_metadata(
        restored.metadata,
        authored_steps={step.id: step.params for step in restored.steps},
    )
    assert provenance["parameter_values"]["h_max"] == 0
    # Factory calls never mutate the canonical recipe or another user's draft.
    independent = service.create_native_draft("cv.segment_by_color")
    assert independent.steps[0].params["open_k"] == 0
    assert independent.spec_id != draft.spec_id


@pytest.mark.parametrize("graph", [False, True])
def test_compiler_rejects_common_values_that_disagree_with_native_steps(service, graph):
    import hashlib
    import json
    from screen_selector.cv.pipeline.method_graph_ui.compiler import compile_graph_spec

    draft = service.create_native_draft(
        "cv.extract_text" if graph else "cv.segment_by_color",
        recipe_id="cv.recipe.extract_text.ocr_cleanup_graph" if graph else None,
    )
    metadata = draft.metadata["task_catalog"]
    metadata["parameter_values"]["gamma" if graph else "h_max"] = 0.7 if graph else 70
    metadata["parameter_values_digest"] = hashlib.sha256(
        json.dumps(
            metadata["parameter_values"],
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    compiled = (compile_graph_spec if graph else compile_pipeline_spec)(draft)
    assert compiled.catalog_binding.state is CVCatalogBindingState.UNRESOLVED
    assert "catalog_parameter_values_mismatch" in compiled.catalog_binding.issues


def test_manual_edit_is_not_overwritten_by_restoring_common_settings(service):
    draft = service.create_native_draft("cv.segment_by_color")
    draft.steps[0].params["h_max"] = 70
    before = serialize_pipeline_spec(draft)
    with pytest.raises(ValueError, match="edited independently"):
        service.parameters_for_draft(draft)
    assert serialize_pipeline_spec(draft) == before
    assert (
        compile_pipeline_spec(draft).catalog_binding.state
        is CVCatalogBindingState.UNRESOLVED
    )


@pytest.mark.parametrize(
    "values",
    [
        {"cleanup_kernel": 2},
        {"h_min": 90, "h_max": 20},
        {"h_max": True},
        {"unknown": 1},
        {"v_min": float("nan")},
    ],
)
def test_invalid_shared_values_fail_before_native_draft_creation(service, values):
    with pytest.raises(ValueError):
        service.create_native_draft("cv.segment_by_color", parameter_values=values)


def test_duplicate_target_and_unknown_operation_parameter_are_rejected(service):
    recipe = service.registry.recipe("cv.recipe.segment_by_color.hsv")
    with pytest.raises(ValueError, match="same step parameter"):
        replace(
            recipe,
            parameters=(
                recipe.parameters[0],
                replace(recipe.parameters[0], key="duplicate"),
            ),
        )
    from screen_selector.cv.task_catalog.lowering import lower_linear_pipeline_recipe

    invalid = replace(
        recipe,
        parameters=(
            RecipeParameter(
                "broken",
                "Broken",
                "int",
                1,
                (RecipeParameterBinding("hsv_mask", "typo"),),
            ),
        ),
    )
    with pytest.raises(ValueError, match="Unknown recipe target"):
        lower_linear_pipeline_recipe(
            service.registry.task("cv.segment_by_color"), invalid
        )


def test_parameterized_catalog_manifest_roundtrip_and_unknown_fields(service):
    document = catalog_document(service.registry)
    restored = load_catalog_document(document)
    assert (
        restored.recipe("cv.recipe.segment_by_color.hsv").digest
        == service.registry.recipe("cv.recipe.segment_by_color.hsv").digest
    )
    recipe = next(item for item in document["recipes"] if item["parameters"])
    recipe["parameters"][0]["expression"] = "unsafe"
    with pytest.raises(ValueError):
        load_catalog_document(document)


def test_count_recipe_uses_cleaned_threshold_mask_and_preserves_zero_c(service):
    image = np.full((80, 100, 3), 255, dtype=np.uint8)
    image[20:26, 20:26] = 0
    image[40:46, 60:66] = 0
    draft = service.create_native_draft(
        "cv.find_components",
        parameter_values={
            "block_size": 21,
            "c_value": 2,
            "area_min": 1,
            "cleanup_kernel": 0,
        },
    )
    frame = run_pipeline_on_frame(CVFrame.from_roi_image(image), draft)
    assert not is_problem_status(frame.status), frame.issues
    assert frame.metrics["connected_components.components"] == 2
    assert frame.metrics["connected_components.input_mode"] == "mask"
    assert frame.mask[22, 22] == 255
    assert frame.mask[0, 0] == 0
    zero = service.create_native_draft(
        "cv.find_components", parameter_values={"c_value": 0}
    )
    zero_frame = run_pipeline_on_frame(CVFrame.from_roi_image(image), zero)
    assert zero_frame.metrics["adaptive_threshold.c_value"] == 0


def test_color_recipe_hue_zero_is_not_replaced_with_full_range(service):
    image = np.zeros((24, 48, 3), dtype=np.uint8)
    image[:, :24] = (0, 0, 255)
    image[:, 24:] = (0, 255, 0)
    draft = service.create_native_draft(
        "cv.segment_by_color",
        parameter_values={
            "h_max": 0,
            "s_min": 100,
            "v_min": 100,
            "area_min": 0,
        },
    )
    frame = run_pipeline_on_frame(CVFrame.from_roi_image(image), draft)
    assert not is_problem_status(frame.status), frame.issues
    assert frame.mask[12, 12] == 255
    assert frame.mask[12, 36] == 0


def test_ocr_controls_materialize_into_existing_graph_without_running_ocr(service):
    draft = service.create_native_draft(
        "cv.extract_text",
        recipe_id="cv.recipe.extract_text.ocr_cleanup_graph",
        parameter_values={"gamma": 0.75, "contrast": 3.0},
    )
    by_type = {node.node_type: node for node in draft.nodes}
    assert by_type["preprocess_gamma"].params["gamma"] == 0.75
    assert by_type["preprocess_clahe"].params["clip_limit"] == 3.0
    assert service.parameters_for_draft(draft) == {"gamma": 0.75, "contrast": 3.0}
