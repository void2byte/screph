import json

import cv2
import numpy as np
import pytest

from screen_selector.cv.artifacts_2d import FrameTransform2D
from screen_selector.cv.industrial.domain.actions import (
    IndustrialAction,
    IndustrialActionStep,
)
from screen_selector.cv.industrial.domain.inputs import IndustrialInputBundle
from screen_selector.cv.industrial.domain.plans import IndustrialCvPlan
from screen_selector.cv.industrial.execution.runner import IndustrialCvPlanRunner
from screen_selector.cv.industrial.execution_recipe import (
    industrial_codegen_recipe_ir,
)
from screen_selector.cv.industrial.planning.presets import (
    IndustrialPresetRequest,
    build_industrial_preset,
)
from screen_selector.cv.industrial.planning.validator import (
    IndustrialPlanValidationError,
    validate_industrial_plan,
)
from screen_selector.cv.industrial.runtime_resources import (
    INDUSTRIAL_RUNTIME_RESOURCES_KEY,
    IndustrialRuntimeResources,
)
from screen_selector.cv.industrial.steps.primitives import NormalizeLightingStep
from screen_selector.cv.industrial.steps.reference import (
    AlignReferenceEccStep,
    ReferenceDiffStep,
)
from screen_selector.cv.industrial.store import IndustrialCvRunStore
from screen_selector.cv.methods.core.types import CVFrame, CVResultStatus
from tests.cv_fixtures.affine_sequences import (
    make_affine_fixture,
    make_low_texture_image,
)


def _state(current, reference, *, reference_ref="golden"):
    bundle = IndustrialInputBundle.from_frames(
        {"current": current, reference_ref: reference}
    )
    frame = CVFrame.from_roi_image(current)
    frame.data[INDUSTRIAL_RUNTIME_RESOURCES_KEY] = (
        IndustrialRuntimeResources.from_bundle(bundle)
    )
    frame.data["industrial"] = {
        "action_id": "registration-action",
        "source": bundle.get("current").provenance(),
    }
    return frame, bundle


def _params(**updates):
    values = AlignReferenceEccStep().get_default_params(None)
    values.update({"reference_ref": "golden", **updates})
    return values


def test_industrial_ecc_step_publishes_typed_transform_overlap_and_reference_hash():
    fixture = make_affine_fixture(model="translation", tx=5.0, ty=-3.0)
    frame, bundle = _state(fixture.target_image, fixture.source_image)

    result = AlignReferenceEccStep().run_as_step(
        fixture.target_image,
        _params(max_translation_px=12.0),
        frame.to_pipeline_state(),
    )

    assert result.normalized_status() is CVResultStatus.OK
    assert result.image is not None
    assert result.mask is not None
    registration = result.data["industrial"]["registration"]
    transform = FrameTransform2D.from_data(result.data["frame_transform_2d"])
    assert transform.valid
    assert transform.direction == "source_to_target"
    assert transform.source_frame_ref["source_ref"] == "current"
    assert transform.target_frame_ref["source_ref"] == "golden"
    assert registration["reference_hash"] == bundle.get("golden").content_hash
    assert registration["mask_role"] == "registration_valid_overlap"
    assert registration["transformed_source_polygon"]
    np.testing.assert_allclose(
        transform.normalized_matrix()[:2, 2],
        (-5.0, 3.0),
        atol=0.35,
    )


def test_transform_only_target_is_an_explicit_structured_result():
    from screen_selector.cv.pipeline.method_graph_ui.catalog import build_graph_node
    from screen_selector.cv.pipeline.method_graph_ui.graph_runtime import run_method_flow_on_frame_traced
    from screen_selector.cv.pipeline.method_graph_ui.models import GraphSpec, new_graph_edge
    from screen_selector.cv.pipeline.method_graph_ui.target_execution import build_target_graph
    from screen_selector.cv.results.cv_saver import _frame_result_payloads, _pipeline_result_kinds
    from screen_selector.cv.result_store.package_writer import build_returned_data_projection

    fixture = make_affine_fixture(model="translation", tx=5.0, ty=-3.0)
    frame, _ = _state(fixture.target_image, fixture.source_image)
    graph = GraphSpec(cv_mode="industrial", nodes=[
        build_graph_node("source_image", node_id="source", cv_mode="industrial"),
        build_graph_node("align_reference_ecc", node_id="align", cv_mode="industrial",
                         params=_params(max_translation_px=12.0)),
    ], edges=[new_graph_edge("source", "image", "align", "image")])
    target, plan = build_target_graph(graph, "align", "transform")
    result, _ = run_method_flow_on_frame_traced(frame, target, compiled_plan=plan)
    assert result.normalized_status() == CVResultStatus.OK, result.issue_data()
    assert result.metrics["compiled_result_outcome"]["state"] == "present"
    assert _pipeline_result_kinds(result, "Pipeline") == ["transform"]
    returned = build_returned_data_projection(result_payloads=_frame_result_payloads(result),
                                              metrics_payload={}, mask=None, contours=None)
    assert returned["transform"] == result.artifacts["compiled_result_values"]["result:transform"]
    transform = FrameTransform2D.from_data(returned["transform"])
    np.testing.assert_allclose(transform.normalized_matrix()[:2, 2], (-5.0, 3.0), atol=0.35)


def test_reference_diff_consumes_only_role_marked_registration_overlap():
    fixture = make_affine_fixture(model="translation", tx=7.0, ty=-4.0)
    frame, _bundle = _state(fixture.target_image, fixture.source_image)
    aligned_result = AlignReferenceEccStep().run_as_step(
        fixture.target_image,
        _params(max_translation_px=16.0),
        frame.to_pipeline_state(),
    )
    aligned_frame = frame.apply_result(aligned_result)
    diff = ReferenceDiffStep().run_as_step(
        aligned_frame.working_image,
        {
            "reference_ref": "golden",
            "alignment": "none",
            "diff_threshold": 24,
            "max_changed_area_px2": 100,
        },
        aligned_frame.to_pipeline_state(),
    )

    assert diff.normalized_status() is CVResultStatus.OK
    evidence = diff.data["industrial"]["reference_diff"]
    assert evidence["registration_overlap_applied"] is True
    assert evidence["registration_transform"]["direction"] == "source_to_target"
    assert evidence["changed_area_px2"] < 100

    foreign_frame = aligned_frame.clone()
    foreign_frame.data["industrial"] = {}
    foreign_frame.mask = np.zeros_like(aligned_frame.mask)
    foreign = ReferenceDiffStep().run_as_step(
        aligned_frame.working_image,
        {
            "reference_ref": "golden",
            "alignment": "none",
            "diff_threshold": 24,
            "max_changed_area_px2": 100,
        },
        foreign_frame.to_pipeline_state(),
    )
    assert foreign.data["industrial"]["reference_diff"].get(
        "registration_overlap_applied"
    ) is not True


def test_industrial_ecc_rejects_low_texture_without_identity_success():
    low_texture = make_low_texture_image()
    frame, _bundle = _state(low_texture, low_texture)

    result = AlignReferenceEccStep().run_as_step(
        low_texture,
        _params(),
        frame.to_pipeline_state(),
    )

    assert result.normalized_status() is CVResultStatus.USER_CONFIG_ERROR
    assert result.normalized_issues()[0].code == "registration_low_texture"
    assert result.image is None
    assert result.mask is None
    assert result.data["industrial"]["registration"]["status"] == "rejected"
    assert result.data["frame_transform_2d"]["valid"] is False


def test_registered_reference_preset_runs_and_preserves_old_preset_contract(
    tmp_path,
):
    fixture = make_affine_fixture(model="translation", tx=4.0, ty=-2.0)
    normalized_reference = NormalizeLightingStep().run_as_step(
        fixture.source_image,
        {"method": "clahe", "clip_limit": 2.0, "tile_grid_size": 8},
        {},
    ).image
    assert normalized_reference is not None
    request = IndustrialPresetRequest(
        preset_id="registered_reference_check",
        plan_id="registered-plan",
        action_id="registered-action",
        source_ref="current",
        roi={
            "space": "image_px",
            "x": 0,
            "y": 0,
            "w": fixture.size[0],
            "h": fixture.size[1],
        },
        reference_ref="golden",
        params={
            "reference_diff": {
                "diff_threshold": 24,
                "max_changed_area_px2": 500,
            }
        },
    )
    plan = build_industrial_preset(request)
    assert [step.step_type for step in plan.actions[0].steps] == [
        "roi_extract",
        "normalize_lighting",
        "align_reference_ecc",
        "reference_diff",
        "connected_components",
        "stop_on_fail",
        "emit_result",
    ]
    assert plan.actions[0].steps[3].params["alignment"] == "none"

    execution = IndustrialCvPlanRunner().run_plan(
        plan,
        IndustrialInputBundle.from_frames(
            {"current": fixture.target_image, "golden": normalized_reference}
        ),
    )
    run = execution.run
    assert run.status == "completed", run.to_dict()
    registration = run.outputs["registered-action"]["data"]["industrial"][
        "registration"
    ]
    assert registration["reference_ref"] == "golden"
    assert registration["frame_transform_2d"]["valid"] is True

    recipe = run.execution_recipes["registered-action"]
    recipe_steps = recipe["nodes"][-1]["steps"]
    assert [step["method_key"] for step in recipe_steps] == [
        "roi_extract",
        "normalize_lighting",
        "align_reference_ecc",
        "reference_diff",
        "connected_components",
        "stop_on_fail",
        "emit_result",
    ]
    align_recipe = recipe_steps[2]
    assert align_recipe["params"]["epsilon"] == 1e-6
    assert align_recipe["params"]["max_translation_px"] == 64.0
    assert align_recipe["params"]["max_rotation_deg"] == 10.0
    assert align_recipe["params"]["reference_ref"] == "golden"
    assert align_recipe["resources"][0]["content_hash"] == run.inputs[1][
        "content_hash"
    ]
    assert recipe["declared_output_contract"]["registration"] == {
        "producer_step": "align_reference_ecc",
        "transform_kind": "transform_2d",
        "direction": "source_to_target",
        "motion_model": "translation",
        "valid_overlap_role": "registration_valid_overlap",
    }
    assert recipe["implementation_provenance"]["registration_backend"] == (
        "opencv.findTransformECC"
    )
    codegen_ir = industrial_codegen_recipe_ir(
        run.to_dict(), action_id="registered-action"
    )
    assert codegen_ir.recipe_hash == recipe["recipe_hash"]
    assert [step.method_key for step in codegen_ir.nodes[-1].steps] == [
        step["method_key"] for step in recipe_steps
    ]

    stored = IndustrialCvRunStore.at(
        tmp_path, session_id="registration-session"
    ).persist(execution)
    stored_payload = json.loads(
        (tmp_path / stored.run_ref).read_text(encoding="utf-8")
    )
    stored_registration = stored_payload["outputs"]["registered-action"]["data"][
        "industrial"
    ]["registration"]
    aligned_ref = stored_registration["aligned_artifact_ref"]
    aligned_path = tmp_path / "runs" / run.run_id / aligned_ref
    assert aligned_path.is_file()
    persisted_aligned = cv2.imread(str(aligned_path), cv2.IMREAD_UNCHANGED)
    np.testing.assert_array_equal(
        persisted_aligned,
        execution.evidence_materials["registered-action"]["aligned_image"],
    )
    assert stored_payload["artifact_refs"][
        "registration_aligned:registered-action"
    ] == aligned_ref
    assert "_industrial_registration_material" not in json.dumps(stored_payload)
    recipe_ref = stored_payload["execution_recipe_refs"]["registered-action"]
    persisted_recipe = json.loads(
        (tmp_path / "runs" / run.run_id / recipe_ref).read_text(encoding="utf-8")
    )
    assert persisted_recipe == run.execution_recipes["registered-action"]
    assert stored_payload["execution_recipe_hashes"]["registered-action"] == (
        persisted_recipe["recipe_hash"]
    )
    persisted_codegen_ir = industrial_codegen_recipe_ir(
        stored_payload, action_id="registered-action"
    )
    assert persisted_codegen_ir.recipe_hash == persisted_recipe["recipe_hash"]
    assert persisted_codegen_ir.nodes[-1].steps[2].resources[0]["content_hash"] == (
        registration["reference_hash"]
    )

    # A later mutable draft cannot rewrite the accepted or persisted run recipe.
    plan.actions[0].steps[2].params["epsilon"] = 0.05
    assert run.execution_recipes["registered-action"]["nodes"][-1]["steps"][2][
        "params"
    ]["epsilon"] == 1e-6
    assert json.loads(
        (tmp_path / "runs" / run.run_id / recipe_ref).read_text(encoding="utf-8")
    )["nodes"][-1]["steps"][2]["params"]["epsilon"] == 1e-6

    old = build_industrial_preset(
        IndustrialPresetRequest(
            preset_id="reference_check",
            plan_id="old-plan",
            action_id="old-action",
            source_ref="current",
            roi={"space": "image_px", "x": 0, "y": 0, "w": 10, "h": 10},
            reference_ref="golden",
        )
    )
    assert [step.step_type for step in old.actions[0].steps] == [
        "roi_extract",
        "reference_diff",
        "stop_on_fail",
        "emit_result",
    ]
    assert old.actions[0].steps[1].params["alignment"] == "none"


def test_registered_plan_without_golden_reports_reference_missing():
    fixture = make_affine_fixture(model="translation", tx=4.0, ty=-2.0)
    plan = IndustrialCvPlan(
        plan_id="missing-golden",
        actions=(
            IndustrialAction(
                action_id="action",
                action_type="registered_reference_check",
                source_ref="current",
                steps=(
                    IndustrialActionStep(
                        "align", "align_reference_ecc", {"reference_ref": "golden"}
                    ),
                    IndustrialActionStep(
                        "diff", "reference_diff", {"reference_ref": "golden"}
                    ),
                ),
            ),
        ),
    )

    run = IndustrialCvPlanRunner().run_plan(
        plan, IndustrialInputBundle.from_frames({"current": fixture.target_image})
    ).run

    assert run.status == "failed"
    assert [item.code for item in run.diagnostics] == ["reference_missing"]
    assert run.diagnostics[0].step_type == "align_reference_ecc"
    assert run.outputs["action"]["status"] == "user_config_error"
    assert run.execution_recipes == {}


def test_validator_rejects_ecc_followed_by_translation_alignment():
    plan = IndustrialCvPlan(
        plan_id="double-align",
        actions=(
            IndustrialAction(
                action_id="action",
                action_type="registered_reference_check",
                source_ref="current",
                steps=(
                    IndustrialActionStep(
                        "align",
                        "align_reference_ecc",
                        {"reference_ref": "golden"},
                    ),
                    IndustrialActionStep(
                        "diff",
                        "reference_diff",
                        {
                            "reference_ref": "golden",
                            "alignment": "translation_only",
                        },
                    ),
                ),
            ),
        ),
    )

    with pytest.raises(IndustrialPlanValidationError) as caught:
        validate_industrial_plan(plan)
    assert any(
        item.code == "industrial_double_alignment"
        for item in caught.value.diagnostics
    )
