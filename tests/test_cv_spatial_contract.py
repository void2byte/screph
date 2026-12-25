from __future__ import annotations

import numpy as np

import screen_selector.cv.pipeline.engine as pipeline_engine
from screen_selector.cv.methods.core.registry import get_method_by_step_type
from screen_selector.cv.methods.core.spatial import (
    CVSpatialState,
    CVSpatialUpdate,
    SPATIAL_STATE_DATA_KEY,
    ensure_spatial_state,
    remap_detection_items,
    remap_ocr_items,
)
from screen_selector.cv.methods.core.nodes import ImageToImageStep, PromptSegmentationMethod
from screen_selector.cv.methods.core.types import (
    CVExecutionContext,
    CVExecutionMode,
    CVFrame,
    CVIssue,
    CVResult,
    CVResultStatus,
)
from screen_selector.cv.pipeline.engine import run_pipeline_on_frame_traced
from screen_selector.cv.pipeline.models import PipelineSpec, StepSpec


def test_frame_from_roi_image_initializes_identity_spatial_state() -> None:
    image = np.zeros((12, 16, 3), dtype=np.uint8)

    frame = CVFrame.from_roi_image(image)
    spatial = ensure_spatial_state(frame.data, base_image=frame.base_image, current_image=frame.image)

    assert SPATIAL_STATE_DATA_KEY in frame.data
    assert spatial.base_shape == (12, 16, 3)
    assert spatial.current_shape == (12, 16, 3)
    assert spatial.spatial_generation == 0
    assert spatial.content_generation == 0
    np.testing.assert_allclose(spatial.base_to_current_matrix(), np.eye(3))
    np.testing.assert_allclose(spatial.current_to_base_matrix(), np.eye(3))


def test_pipeline_state_roundtrip_preserves_spatial_state() -> None:
    image = np.zeros((10, 10, 3), dtype=np.uint8)
    frame = CVFrame.from_roi_image(image)
    state = frame.to_pipeline_state()

    restored = CVFrame.from_pipeline_state(state)
    spatial = ensure_spatial_state(restored.data, base_image=restored.base_image, current_image=restored.image)

    assert restored.image is image
    assert spatial.to_data() == frame.data[SPATIAL_STATE_DATA_KEY]


def test_pipeline_state_roundtrip_preserves_result_status_and_issues() -> None:
    frame = CVFrame.from_roi_image(np.zeros((10, 10, 3), dtype=np.uint8))
    issue = CVIssue(
        "Bad threshold range",
        status=CVResultStatus.USER_CONFIG_ERROR,
        code="bad_params",
        source="test_step",
    )

    out = frame.apply_result(
        CVResult(
            metrics={"error": issue.message},
            status=issue.normalized_status(),
            issues=(issue,),
        )
    )
    restored = CVFrame.from_pipeline_state(out.to_pipeline_state())

    assert restored.normalized_status() == CVResultStatus.USER_CONFIG_ERROR
    assert restored.issue_data() == [issue.to_data()]


def test_cvresult_failure_and_empty_helpers_set_explicit_status() -> None:
    failure = CVResult.failure(
        "Backend failed",
        code="backend_failed",
        source="unit_test",
    )
    empty = CVResult.empty()

    assert failure.normalized_status() == CVResultStatus.RUNTIME_ERROR
    assert failure.metrics["error"] == "Backend failed"
    assert failure.issue_data()[0]["code"] == "backend_failed"
    assert failure.issue_data()[0]["source"] == "unit_test"
    assert empty.normalized_status() == CVResultStatus.OK_EMPTY


def test_empty_primary_payloads_infer_ok_empty_not_success() -> None:
    assert CVResult(mask=np.zeros((4, 4), dtype=np.uint8)).normalized_status() == CVResultStatus.OK_EMPTY
    assert CVResult(contours=[]).normalized_status() == CVResultStatus.OK_EMPTY
    assert (
        CVResult(detections={"objects": 0, "classes": 0}).normalized_status()
        == CVResultStatus.OK_EMPTY
    )


def test_frame_apply_result_preserves_latest_non_problem_status() -> None:
    frame = CVFrame.from_roi_image(np.zeros((4, 4, 3), dtype=np.uint8))

    empty_frame = frame.apply_result(CVResult.empty())
    restored_frame = empty_frame.apply_result(CVResult(mask=np.ones((4, 4), dtype=np.uint8)))

    assert empty_frame.normalized_status() == CVResultStatus.OK_EMPTY
    assert restored_frame.normalized_status() == CVResultStatus.OK


def test_frame_apply_result_keeps_problem_status_over_later_success() -> None:
    frame = CVFrame.from_roi_image(np.zeros((4, 4, 3), dtype=np.uint8))

    failed_frame = frame.apply_result(
        CVResult.failure(
            "Backend failed",
            status=CVResultStatus.RUNTIME_ERROR,
            code="backend_failed",
        )
    )
    restored_frame = failed_frame.apply_result(CVResult(mask=np.ones((4, 4), dtype=np.uint8)))

    assert restored_frame.normalized_status() == CVResultStatus.RUNTIME_ERROR


def test_preview_without_primary_payload_infers_preview_only() -> None:
    from PySide6.QtGui import QImage

    result = CVResult(preview_qimg=QImage(4, 4, QImage.Format.Format_RGB888))

    assert result.normalized_status() == CVResultStatus.PREVIEW_ONLY


def test_spatial_update_composes_base_to_current_and_invalidates_derived_payloads() -> None:
    image = np.zeros((8, 8, 3), dtype=np.uint8)
    mask = np.ones((8, 8), dtype=np.uint8)
    frame = CVFrame.from_roi_image(image)
    frame.mask = mask
    frame.contours = ["old-contours"]
    update = CVSpatialUpdate.from_matrix(
        [[2.0, 0.0, 0.0], [0.0, 2.0, 0.0], [0.0, 0.0, 1.0]],
        output_shape=(16, 16, 3),
        reason="resize",
    )

    out = frame.apply_result(
        CVResult(
            image=np.zeros((16, 16, 3), dtype=np.uint8),
            spatial_update=update,
        )
    )
    spatial = CVSpatialState.from_data(out.data[SPATIAL_STATE_DATA_KEY])

    np.testing.assert_allclose(
        spatial.base_to_current_matrix(),
        np.array([[2.0, 0.0, 0.0], [0.0, 2.0, 0.0], [0.0, 0.0, 1.0]]),
    )
    np.testing.assert_allclose(
        spatial.current_to_base_matrix(),
        np.array([[0.5, 0.0, 0.0], [0.0, 0.5, 0.0], [0.0, 0.0, 1.0]]),
    )
    assert spatial.current_shape == (16, 16, 3)
    assert spatial.spatial_generation == 1
    assert spatial.content_generation == 1
    assert out.mask is None
    assert out.contours is None


def test_image_replacement_without_spatial_update_only_bumps_content_generation() -> None:
    frame = CVFrame.from_roi_image(np.zeros((8, 8, 3), dtype=np.uint8))

    out = frame.apply_result(CVResult(image=np.ones((8, 8, 3), dtype=np.uint8)))
    spatial = CVSpatialState.from_data(out.data[SPATIAL_STATE_DATA_KEY])

    np.testing.assert_allclose(spatial.base_to_current_matrix(), np.eye(3))
    assert spatial.spatial_generation == 0
    assert spatial.content_generation == 1


def test_same_working_image_does_not_bump_content_generation() -> None:
    image = np.zeros((8, 8, 3), dtype=np.uint8)
    frame = CVFrame.from_roi_image(image)

    out = frame.with_working_image(image)
    spatial = CVSpatialState.from_data(out.data[SPATIAL_STATE_DATA_KEY])

    assert spatial.spatial_generation == 0
    assert spatial.content_generation == 0

    frame.image = None
    fallback_out = frame.with_working_image(None)
    fallback_spatial = CVSpatialState.from_data(
        fallback_out.data[SPATIAL_STATE_DATA_KEY]
    )
    assert fallback_spatial.content_generation == 0


def test_spatial_helpers_remap_current_payloads_back_to_base_space() -> None:
    frame = CVFrame.from_roi_image(np.zeros((2, 2, 3), dtype=np.uint8))
    update = CVSpatialUpdate.from_matrix(
        [[2.0, 0.0, 0.0], [0.0, 2.0, 0.0], [0.0, 0.0, 1.0]],
        output_shape=(4, 4, 3),
        reason="resize",
    )
    out = frame.apply_result(
        CVResult(
            image=np.zeros((4, 4, 3), dtype=np.uint8),
            spatial_update=update,
        )
    )
    spatial = CVSpatialState.from_data(out.data[SPATIAL_STATE_DATA_KEY])

    np.testing.assert_allclose(spatial.map_points_current_to_base([[4.0, 6.0]]), [[2.0, 3.0]])
    assert spatial.remap_box_xyxy_current_to_base([2, 4, 6, 8]) == [1.0, 2.0, 3.0, 4.0]
    assert spatial.remap_box_xywh_current_to_base([2, 4, 4, 4]) == [1.0, 2.0, 2.0, 2.0]

    contour = np.array([[[2, 2]], [[4, 2]], [[4, 4]]], dtype=np.int32)
    mapped_contours = spatial.remap_contours_current_to_base([contour])
    assert mapped_contours is not None
    assert mapped_contours[0].dtype == np.int32
    np.testing.assert_array_equal(
        mapped_contours[0],
        np.array([[[1, 1]], [[2, 1]], [[2, 2]]], dtype=np.int32),
    )

    mask = np.zeros((4, 4), dtype=np.uint8)
    mask[2, 2] = 255
    mapped_mask = spatial.remap_mask_current_to_base(mask)
    assert mapped_mask is not None
    assert mapped_mask.shape == (2, 2)
    assert mapped_mask[1, 1] == 255


def test_spatial_helpers_remap_structured_detection_and_ocr_boxes_without_mutation() -> None:
    matrix = [[2.0, 0.0, 1.0], [0.0, 2.0, 3.0], [0.0, 0.0, 1.0]]
    detections = [{"label": "button", "bbox": [1, 2, 3, 4]}]
    xywh_detections = [{"label": "field", "bbox": [1, 2, 2, 3], "bbox_format": "xywh"}]
    ocr_payload = {"ocr_data": [{"text": "OK", "box": [1, 2, 2, 3], "conf": 91.0}]}

    mapped_detections = remap_detection_items(detections, matrix)
    mapped_xywh = remap_detection_items(xywh_detections, matrix)
    mapped_ocr = remap_ocr_items(ocr_payload, matrix)

    assert mapped_detections[0]["bbox"] == [3.0, 7.0, 7.0, 11.0]
    assert mapped_xywh[0]["bbox"] == [3.0, 7.0, 4.0, 6.0]
    assert mapped_ocr["ocr_data"][0]["box"] == [3, 7, 4, 6]
    assert detections[0]["bbox"] == [1, 2, 3, 4]
    assert xywh_detections[0]["bbox"] == [1, 2, 2, 3]
    assert ocr_payload["ocr_data"][0]["box"] == [1, 2, 2, 3]


def test_result_data_spatial_update_fallback_is_supported() -> None:
    frame = CVFrame.from_roi_image(np.zeros((2, 2, 3), dtype=np.uint8))

    out = frame.apply_result(
        CVResult(
            image=np.zeros((4, 4, 3), dtype=np.uint8),
            data={
                "spatial_update": {
                    "current_to_next": [[2, 0, 0], [0, 2, 0], [0, 0, 1]],
                    "output_shape": [4, 4, 3],
                    "reason": "legacy-data-update",
                }
            },
        )
    )
    spatial = CVSpatialState.from_data(out.data[SPATIAL_STATE_DATA_KEY])

    np.testing.assert_allclose(
        spatial.base_to_current_matrix(),
        np.array([[2.0, 0.0, 0.0], [0.0, 2.0, 0.0], [0.0, 0.0, 1.0]]),
    )
    assert spatial.current_shape == (4, 4, 3)


def test_image_geometry_change_without_spatial_update_is_rejected() -> None:
    frame = CVFrame.from_roi_image(np.zeros((2, 2, 3), dtype=np.uint8))

    try:
        frame.apply_result(CVResult(image=np.zeros((4, 4, 3), dtype=np.uint8)))
    except ValueError as exc:
        assert "spatial_update" in str(exc)
    else:
        raise AssertionError("expected geometry-changing image result to require spatial_update")


def test_result_data_cannot_clobber_canonical_spatial_state() -> None:
    frame = CVFrame.from_roi_image(np.zeros((2, 2, 3), dtype=np.uint8))
    stale = CVSpatialState.identity(image_shape_value=(99, 99, 3)).to_data()

    out = frame.apply_result(
        CVResult(
            image=np.zeros((4, 4, 3), dtype=np.uint8),
            spatial_update=CVSpatialUpdate.from_matrix(
                [[2.0, 0.0, 0.0], [0.0, 2.0, 0.0], [0.0, 0.0, 1.0]],
                output_shape=(4, 4, 3),
                reason="resize",
            ),
            data={SPATIAL_STATE_DATA_KEY: stale},
        )
    )
    spatial = CVSpatialState.from_data(out.data[SPATIAL_STATE_DATA_KEY])

    assert spatial.base_shape == (2, 2, 3)
    assert spatial.current_shape == (4, 4, 3)
    assert spatial.spatial_generation == 1


def test_pipeline_state_serializes_point_prompt_as_json_safe_dict() -> None:
    frame = CVFrame.from_roi_image(np.zeros((4, 5, 3), dtype=np.uint8))
    frame.set_point_prompt(1.25, 2.5, label=1)

    state = frame.to_pipeline_state()

    assert state["prompt"]["point"] == {
        "x": 1.25,
        "y": 2.5,
        "label": 1,
        "space": "base_roi",
        "id": "",
    }


def test_geometry_changing_method_descriptor_metadata_is_explicit() -> None:
    class ResizeLikeStep(ImageToImageStep):
        name = "_ResizeLike"
        display_name = "Resize Like"
        step_type = "preprocess_resize_like"
        changes_geometry = True

    method = ResizeLikeStep()
    descriptor = method.get_descriptor()
    step_definition = method.get_step_definition()

    assert descriptor.changes_geometry is True
    assert step_definition is not None
    assert step_definition.changes_geometry is True


def test_registered_resize_method_applies_spatial_update() -> None:
    method = get_method_by_step_type("preprocess_resize")
    frame = CVFrame.from_roi_image(np.zeros((4, 5, 3), dtype=np.uint8))

    assert method is not None
    out = method.run_node(
        frame,
        {"mode": "scale", "scale": 2.0},
        context=CVExecutionContext(
            mode=CVExecutionMode.PIPELINE,
            step_type="preprocess_resize",
        ),
    )
    spatial = CVSpatialState.from_data(out.data[SPATIAL_STATE_DATA_KEY])

    assert out.image is not None
    assert out.image.shape == (8, 10, 3)
    assert spatial.current_shape == (8, 10, 3)
    assert spatial.spatial_generation == 1
    np.testing.assert_allclose(
        spatial.base_to_current_matrix(),
        np.array([[2.0, 0.0, 0.0], [0.0, 2.0, 0.0], [0.0, 0.0, 1.0]]),
    )


def test_registered_deskew_skip_does_not_emit_spatial_update() -> None:
    method = get_method_by_step_type("preprocess_deskew")
    frame = CVFrame.from_roi_image(np.full((64, 64, 3), 255, dtype=np.uint8))

    assert method is not None
    out = method.run_node(
        frame,
        {},
        context=CVExecutionContext(
            mode=CVExecutionMode.PIPELINE,
            step_type="preprocess_deskew",
        ),
    )
    spatial = CVSpatialState.from_data(out.data[SPATIAL_STATE_DATA_KEY])

    assert out.metrics["status"] == "skipped"
    assert out.metrics["changes_geometry"] is False
    assert spatial.spatial_generation == 0
    assert spatial.current_shape == (64, 64, 3)
    np.testing.assert_allclose(spatial.base_to_current_matrix(), np.eye(3))


def test_linear_pipeline_remaps_geometry_changed_mask_to_base_roi_space(tmp_path) -> None:
    image = np.zeros((32, 32, 3), dtype=np.uint8)
    image[8:24, 8:24] = 255
    spec = PipelineSpec(
        steps=[
            StepSpec(
                id="resize",
                type="preprocess_resize",
                params={"mode": "scale", "scale": 2.0},
            ),
            StepSpec(
                id="edges",
                type="canny",
                params={"threshold1": 20, "threshold2": 60, "blur": 1},
            ),
        ]
    )

    source_identity = {
        "canonical_source_ref": "test://linear-spatial",
        "source_revision": 4,
        "context_revision": 2,
    }
    final_frame, trace = run_pipeline_on_frame_traced(
        CVFrame.from_roi_image(image, source_identity=source_identity),
        spec,
    )

    assert final_frame.mask is not None
    assert final_frame.mask.shape == image.shape[:2]
    assert final_frame.metrics["spatial_payloads_remapped_to_base"] is True
    assert final_frame.metrics["spatial_payload_space"] == "base_roi"
    assert final_frame.data["payload_space"] == "base_roi"
    assert final_frame.metrics["spatial_base_shape"] == list(image.shape)
    assert final_frame.metrics["spatial_current_shape"] == [64, 64, 3]
    from project_core.storage import ArtifactStore
    ArtifactStore(tmp_path).write_json("metrics.json", final_frame.metrics, producer="cv_test")
    assert final_frame.metrics["pipeline_source_identity"] == source_identity
    assert [
        (
            item["spatial_generation_before"],
            item["spatial_generation_after"],
            item["content_generation_before"],
            item["content_generation_after"],
            item["source_identity_stable"],
        )
        for item in final_frame.metrics["pipeline_steps"]
    ] == [
        (0, 1, 0, 1, True),
        (1, 1, 1, 2, True),
    ]
    assert trace[0]["changes_geometry"] is True
    assert [
        (
            item["spatial_generation_before"],
            item["spatial_generation_after"],
            item["content_generation_before"],
            item["content_generation_after"],
            item["source_identity_stable"],
        )
        for item in trace
    ] == [
        (0, 1, 0, 1, True),
        (1, 1, 1, 2, True),
    ]


def test_linear_final_remap_reports_mixed_payload_failure(monkeypatch) -> None:
    base_image = np.zeros((4, 4, 3), dtype=np.uint8)
    frame = CVFrame.from_roi_image(base_image).apply_result(
        CVResult(
            image=np.zeros((8, 8, 3), dtype=np.uint8),
            spatial_update=CVSpatialUpdate.from_matrix(
                [[2.0, 0.0, 0.0], [0.0, 2.0, 0.0], [0.0, 0.0, 1.0]],
                output_shape=(8, 8, 3),
                reason="test_resize",
            ),
        )
    )
    frame.mask = np.ones((8, 8), dtype=np.uint8) * 255
    frame.detections = [
        {"label": "object", "bbox": [2, 2, 6, 6]}
    ]
    frame.data["payload_space"] = "base_roi"
    frame.data["payload_spaces"] = {"detections": "base_roi"}

    def _fail_detection_remap(*args, **kwargs):
        raise ValueError("synthetic detection remap failure")

    monkeypatch.setattr(
        pipeline_engine,
        "remap_detection_items",
        _fail_detection_remap,
    )
    metrics = {
        "spatial_payloads_remapped_to_base": True,
        "spatial_payload_space": "base_roi",
        "spatial_payload_spaces": {"detections": "base_roi"},
    }

    remapped = pipeline_engine._remap_final_payloads_to_base(frame, metrics)

    assert remapped.mask.shape == base_image.shape[:2]
    assert remapped.detections == frame.detections
    assert remapped.normalized_status() == CVResultStatus.RUNTIME_ERROR
    assert remapped.issue_data()[0]["code"] == "spatial_payload_remap_failed"
    assert remapped.issue_data()[0]["source"] == "cv_pipeline"
    assert metrics["spatial_payloads_remapped_to_base"] is False
    assert metrics["spatial_payload_space"] == "mixed"
    assert metrics["spatial_payload_spaces"] == {
        "detections": "current",
        "mask": "base_roi",
    }
    assert metrics["spatial_payload_remap_failures"] == ["detections"]
    assert remapped.data["payload_space"] == "mixed"


def test_point_prompt_is_stored_in_base_space_and_resolved_for_current_image() -> None:
    seen: dict[str, object] = {}

    class RecordingPromptMethod(PromptSegmentationMethod):
        name = "_RecordingPrompt"
        display_name = "Recording Prompt"
        step_type = "recording_prompt"

        def run_with_point(self, panel, full_img, point_xy, params):
            seen["shape"] = tuple(int(item) for item in full_img.shape)
            seen["point_xy"] = tuple(point_xy)
            mask = np.ones(full_img.shape[:2], dtype=np.uint8) * 255
            return CVResult(mask=mask, contours=None, metrics={"ok": True}, preview_qimg=None)

    frame = CVFrame.from_roi_image(np.zeros((4, 5, 3), dtype=np.uint8))
    frame.set_point_prompt(2, 3)
    resized = frame.apply_result(
        CVResult(
            image=np.zeros((8, 10, 3), dtype=np.uint8),
            spatial_update=CVSpatialUpdate.from_matrix(
                [[2.0, 0.0, 0.0], [0.0, 2.0, 0.0], [0.0, 0.0, 1.0]],
                output_shape=(8, 10, 3),
                reason="resize",
            ),
        )
    )

    result = RecordingPromptMethod().run_node_result(
        resized,
        {},
        context=CVExecutionContext(mode=CVExecutionMode.POINT_PROMPT),
    )

    assert seen["shape"] == (8, 10, 3)
    assert seen["point_xy"] == (4, 6)
    assert resized.get_point_prompt().space == "base_roi"
    assert result.metrics["prompt_space_from"] == "base_roi"
    assert result.metrics["prompt_space_to"] == "current"
    assert result.metrics["prompt_base_xy"] == [2.0, 3.0]
    assert result.metrics["prompt_current_xy"] == [4.0, 6.0]


def test_point_prompt_outside_current_image_returns_explicit_error() -> None:
    class EmptyPromptMethod(PromptSegmentationMethod):
        name = "_EmptyPrompt"
        display_name = "Empty Prompt"
        step_type = "empty_prompt"

        def run_with_point(self, panel, full_img, point_xy, params):
            raise AssertionError("out-of-bounds prompt should not call method")

    frame = CVFrame.from_roi_image(np.zeros((4, 5, 3), dtype=np.uint8))
    frame.set_point_prompt(4, 2)
    cropped = frame.apply_result(
        CVResult(
            image=np.zeros((4, 4, 3), dtype=np.uint8),
            spatial_update=CVSpatialUpdate.from_matrix(
                [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]],
                output_shape=(4, 4, 3),
                reason="crop-right",
            ),
        )
    )

    result = EmptyPromptMethod().run_node_result(
        cropped,
        {},
        context=CVExecutionContext(mode=CVExecutionMode.POINT_PROMPT),
    )

    assert "outside the current working image" in result.metrics["error"]
    assert result.metrics["prompt_valid"] is False
    assert result.metrics["prompt_current_xy"] == [4.0, 2.0]


def test_point_prompt_valid_float_coordinate_is_clamped_before_backend_call() -> None:
    seen: dict[str, object] = {}

    class RecordingPromptMethod(PromptSegmentationMethod):
        name = "_RecordingFloatPrompt"
        display_name = "Recording Float Prompt"
        step_type = "recording_float_prompt"

        def run_with_point(self, panel, current_img, point_xy, params):
            seen["point_xy"] = tuple(point_xy)
            mask = np.ones(current_img.shape[:2], dtype=np.uint8) * 255
            return CVResult(mask=mask, contours=None, metrics={}, preview_qimg=None)

    frame = CVFrame.from_roi_image(np.zeros((8, 10, 3), dtype=np.uint8))
    frame.set_point_prompt(9.6, 7.6, space="current")

    result = RecordingPromptMethod().run_node_result(
        frame,
        {},
        context=CVExecutionContext(mode=CVExecutionMode.POINT_PROMPT),
    )

    assert result.metrics["prompt_valid"] is True
    assert result.metrics["prompt_current_xy"] == [9.6, 7.6]
    assert seen["point_xy"] == (9, 7)
