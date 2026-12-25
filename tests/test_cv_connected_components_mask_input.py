from __future__ import annotations

import numpy as np

from screen_selector.cv.methods.connected_components.method import (
    ConnectedComponentsCVMethod,
)
from screen_selector.cv.methods.core.types import (
    CVExecutionContext,
    CVExecutionMode,
    CVFrame,
    CVResultStatus,
)


def _image_with_one_object() -> np.ndarray:
    image = np.zeros((64, 80, 3), dtype=np.uint8)
    image[8:28, 8:28] = 255
    return image


def _params(**overrides) -> dict[str, object]:
    return {
        "thresh_method": "otsu",
        "area_min": 1,
        "area_max": 10_000,
        **overrides,
    }


def test_connected_components_uses_supplied_mask_instead_of_rethresholding() -> None:
    image = _image_with_one_object()
    mask = np.zeros(image.shape[:2], dtype=np.uint8)
    mask[5:17, 5:17] = 255
    mask[38:52, 50:64] = 255

    result = ConnectedComponentsCVMethod().run_as_step(
        image,
        _params(),
        {"mask": mask},
    )

    assert result.metrics["components"] == 2.0
    assert result.metrics["input_mode"] == "mask"
    assert np.count_nonzero(result.mask) == np.count_nonzero(mask)


def test_connected_components_reports_empty_for_blank_supplied_mask() -> None:
    image = _image_with_one_object()
    mask = np.zeros(image.shape[:2], dtype=np.uint8)

    result = ConnectedComponentsCVMethod().run_as_step(
        image,
        _params(),
        {"mask": mask},
    )

    assert result.metrics["components"] == 0.0
    assert result.normalized_status() == CVResultStatus.OK_EMPTY
    assert result.mask is not None
    assert not np.any(result.mask)


def test_pixel_area_filter_does_not_filter_accepted_contours_a_second_time() -> None:
    image = _image_with_one_object()
    mask = np.zeros(image.shape[:2], dtype=np.uint8)
    mask[10:16, 10:16] = 255
    result = ConnectedComponentsCVMethod().run_as_step(
        image, _params(area_min=30, area_max=40), {"mask": mask},
    )
    assert result.metrics["components"] == 1
    assert np.count_nonzero(result.mask) == 36
    assert len(result.contours) == 1


def test_connected_components_rejects_supplied_mask_with_wrong_geometry() -> None:
    image = _image_with_one_object()
    mask = np.zeros((image.shape[0] - 1, image.shape[1]), dtype=np.uint8)

    result = ConnectedComponentsCVMethod().run_as_step(
        image,
        _params(),
        {"mask": mask},
    )

    assert result.normalized_status() == CVResultStatus.USER_CONFIG_ERROR
    assert result.issues[0].code == "component_mask_geometry_mismatch"
    assert "dimensions must match" in result.issues[0].message


def test_connected_components_rejects_non_binary_mask_type() -> None:
    image = _image_with_one_object()
    mask = np.zeros(image.shape[:2], dtype=np.float32)

    result = ConnectedComponentsCVMethod().run_as_step(
        image,
        _params(),
        {"mask": mask},
    )

    assert result.normalized_status() == CVResultStatus.USER_CONFIG_ERROR
    assert result.issues[0].code == "invalid_component_mask"
    assert "uint8" in result.issues[0].message


def test_connected_components_does_not_rethreshold_an_empty_connected_mask() -> None:
    image = _image_with_one_object()
    method = ConnectedComponentsCVMethod()
    frame = CVFrame.from_roi_image(image)

    result = method.run_node_result(
        frame,
        _params(),
        context=CVExecutionContext(
            mode=CVExecutionMode.PIPELINE,
            connected_inputs={"mask": None},
        ),
    )

    assert result.normalized_status() == CVResultStatus.USER_CONFIG_ERROR
    assert result.issues[0].code == "empty_component_mask_input"


def test_connected_components_without_mask_keeps_source_threshold_behavior() -> None:
    image = _image_with_one_object()

    result = ConnectedComponentsCVMethod().run_as_step(
        image,
        _params(),
        {"mask": None},
    )

    assert result.metrics["components"] == 1.0
    assert result.metrics["input_mode"] == "image"
    assert result.metrics["thresh_method"] == "otsu"


def test_connected_components_minimum_zero_is_preserved_without_changing_result() -> None:
    image = _image_with_one_object()
    method = ConnectedComponentsCVMethod()

    result = method.run_as_step(image, _params(area_min=0), {})

    assert result.metrics["components"] == 1.0


def test_connected_components_maximum_zero_is_a_configuration_error() -> None:
    image = _image_with_one_object()

    result = ConnectedComponentsCVMethod().run_as_step(
        image,
        _params(area_max=0),
        {},
    )

    assert result.normalized_status() == CVResultStatus.USER_CONFIG_ERROR
    assert result.issues[0].code == "invalid_component_area_limits"
