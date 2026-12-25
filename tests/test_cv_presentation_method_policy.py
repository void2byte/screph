from pathlib import Path

from screen_selector.cv.methods.core.presentation_policy import (
    CVPresentationSupport, validate_presentation_method,
    validate_presentation_method_keys, validate_presentation_pipeline,
)
from screen_selector.cv.methods.core.types import (
    CVDataKind, CVInputPort, CVMethodDescriptor, CVOutputPort,
)


def _descriptor(key="safe", support="exact_image", inputs=None, outputs=None, **kwargs):
    return CVMethodDescriptor(
        name=key, display_name=key, step_type=key,
        inputs=inputs or (CVInputPort("image", CVDataKind.IMAGE),),
        outputs=outputs or (CVOutputPort("image", CVDataKind.IMAGE),),
        presentation_support=support, **kwargs,
    )


def test_default_is_fail_closed_and_unknown_is_not_allowed():
    assert "PySide6" not in Path(
        "screen_selector/cv/methods/core/presentation_policy.py"
    ).read_text(encoding="utf-8")
    default = _descriptor(support="none")
    assert validate_presentation_method(default, as_root=True).code == "method_not_allowed_for_presentation"
    assert validate_presentation_method_keys(["missing"], lambda _key: None).code == "method_not_registered"


def test_requirements_output_kind_and_geometry_are_explicit():
    requirement = _descriptor(presentation_requirements=("reference",))
    wrong_output = _descriptor(support="exact_mask")
    geometry = _descriptor(changes_geometry=True)
    assert validate_presentation_method(requirement).code == "presentation_requirement_not_supported"
    assert validate_presentation_method(wrong_output).code == "presentation_output_kind_mismatch"
    assert validate_presentation_method(geometry).code == "presentation_geometry_contract_missing"


def test_typed_linear_pipeline_rejects_whole_pipeline_at_forbidden_step():
    image = _descriptor("image")
    forbidden = _descriptor("forbidden", support="none")
    decision = validate_presentation_pipeline((image, forbidden))
    assert not decision.allowed
    assert decision.code == "method_not_allowed_for_presentation"
    assert decision.step_index == 1


def test_mask_support_is_output_capability_not_implicit_mask_to_image_cast():
    mask = _descriptor(
        "mask", support=CVPresentationSupport.EXACT_MASK,
        outputs=(CVOutputPort("mask", CVDataKind.MASK),),
    )
    mask_consumer = _descriptor(
        "mask-consumer", support=CVPresentationSupport.EXACT_MASK,
        inputs=(CVInputPort("mask", CVDataKind.MASK),),
        outputs=(CVOutputPort("mask", CVDataKind.MASK),),
    )
    assert validate_presentation_pipeline((mask, mask_consumer)).allowed
    assert validate_presentation_method(mask_consumer, as_root=True).code == "presentation_root_requires_exact_image"


def test_current_registry_has_deterministic_decision_and_audited_p0_subset():
    from screen_selector.cv.methods.core.registry import (
        get_all_descriptors, get_presentation_catalog_decisions,
    )
    descriptors = get_all_descriptors()
    decisions = get_presentation_catalog_decisions()
    assert set(decisions) == {item.step_type for item in descriptors}
    assert all(item.code for item in decisions.values())
    for step_type in (
        "preprocess_grayscale", "preprocess_brightness_contrast", "preprocess_gamma",
        "preprocess_gaussian_blur", "preprocess_median_blur", "preprocess_clahe",
        "canny", "hsv_mask", "kmeans_mask", "grabcut", "watershed",
        "superpixels", "yolo_seg", "omniparser", "text_ocr", "hough_lines",
        "hough_circles", "mser", "connected_components",
            "adaptive_threshold", "shape_analyze", "line_rect_layout",
            "ui_layout_parser_local", "mobile_sam", "fast_sam", "efficient_sam",
            "contours_detect",
    ):
        assert decisions[step_type].allowed, step_type
    for step_type in (
        "preprocess_resize", "template_match", "point_region_grow",
        "feature_match", "before_after_diff", "align_to_reference",
            "target_track_klt", "visual_reid",
    ):
        assert not decisions[step_type].allowed, step_type


def test_linear_and_graph_compatibility_presenters_share_reject_reason():
    from screen_selector.cv.pipeline.compatibility import analyze_presentation_pipeline_spec
    from screen_selector.cv.pipeline.models import PipelineSpec, StepSpec
    from screen_selector.cv.pipeline.method_graph_ui.models import GraphNodeSpec, GraphSpec
    from screen_selector.cv.pipeline.method_graph_ui.validation import analyze_presentation_graph_spec
    linear = analyze_presentation_pipeline_spec(
        PipelineSpec(steps=[StepSpec("template", "template_match")])
    )
    graph = analyze_presentation_graph_spec(
        GraphSpec(nodes=[GraphNodeSpec("template", "template_match", "Template")])
    )
    assert linear.code == graph.code == "method_not_allowed_for_presentation"
