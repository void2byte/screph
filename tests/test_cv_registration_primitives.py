import cv2
import numpy as np
import pytest

from screen_selector.cv.artifacts_2d import FrameTransform2D
from tests.cv_fixtures.affine_sequences import (
    make_affine_fixture,
    make_low_texture_image,
)
from vision.cv_algorithms.registration import register_image_2d


@pytest.mark.parametrize(
    ("model", "fixture_kwargs", "corner_tolerance"),
    (
        ("translation", {"tx": 4.0, "ty": -3.0}, 0.35),
        (
            "euclidean",
            {"tx": 3.0, "ty": -2.0, "angle_deg": 2.0},
            0.8,
        ),
        (
            "affine",
            {
                "tx": 3.0,
                "ty": -2.0,
                "angle_deg": 1.5,
                "scale": 1.01,
                "shear_x": 0.01,
            },
            1.0,
        ),
    ),
)
def test_register_image_2d_proves_source_to_target_direction(
    model, fixture_kwargs, corner_tolerance
):
    fixture = make_affine_fixture(model=model, **fixture_kwargs)

    result = register_image_2d(
        fixture.source_image,
        fixture.target_image,
        model=model,
        initializer="phase_translation",
        max_iterations=300,
        epsilon=1e-7,
        min_correlation=0.75,
        min_overlap_ratio=0.75,
        max_translation_px=16.0,
        max_rotation_deg=5.0,
        max_scale_deviation=0.08,
        max_shear=0.08,
        source_frame_ref="fixture-source",
        target_frame_ref="fixture-target",
    )

    assert result.valid, (result.issue_code, result.issue_message)
    restored = FrameTransform2D.from_data(result.transform.to_data())
    assert restored.direction == "source_to_target"
    assert restored.source_frame_ref == "fixture-source"
    assert restored.target_frame_ref == "fixture-target"
    mapped = np.asarray(restored.map_points(fixture.source_corners))
    errors = np.linalg.norm(mapped - fixture.target_corners, axis=1)
    assert float(np.median(errors)) <= corner_tolerance
    assert result.valid_overlap_mask is not None
    assert result.valid_overlap_mask.dtype == np.uint8
    assert result.overlap_ratio >= 0.75
    assert result.residual_summary["sample_count"] > 0


def test_registration_reduces_false_change_area_and_uses_warped_valid_mask():
    fixture = make_affine_fixture(model="translation", tx=6.0, ty=-4.0)
    result = register_image_2d(
        fixture.source_image,
        fixture.target_image,
        max_iterations=250,
        epsilon=1e-7,
        min_correlation=0.7,
        min_overlap_ratio=0.8,
    )

    assert result.valid
    assert result.aligned_image is not None
    assert result.valid_overlap_mask is not None
    raw_diff = cv2.absdiff(
        cv2.cvtColor(fixture.source_image, cv2.COLOR_BGR2GRAY),
        cv2.cvtColor(fixture.target_image, cv2.COLOR_BGR2GRAY),
    )
    aligned_diff = cv2.absdiff(
        cv2.cvtColor(result.aligned_image, cv2.COLOR_BGR2GRAY),
        cv2.cvtColor(fixture.target_image, cv2.COLOR_BGR2GRAY),
    )
    valid = result.valid_overlap_mask > 0
    assert int(np.count_nonzero(aligned_diff[valid] >= 24)) < int(
        np.count_nonzero(raw_diff[valid] >= 24)
    ) * 0.15
    expected_mask = cv2.warpAffine(
        np.full(fixture.source_image.shape[:2], 255, dtype=np.uint8),
        result.transform.normalized_matrix()[:2],
        fixture.size,
        flags=cv2.INTER_NEAREST,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=0,
    )
    np.testing.assert_array_equal(result.valid_overlap_mask, expected_mask)


def test_registration_failures_are_typed_and_do_not_advertise_aligned_pixels():
    low_texture = make_low_texture_image()
    low_texture_result = register_image_2d(low_texture, low_texture)
    assert not low_texture_result.valid
    assert low_texture_result.issue_code == "registration_low_texture"
    assert low_texture_result.aligned_image is None
    assert low_texture_result.valid_overlap_mask is None

    fixture = make_affine_fixture(model="translation", tx=12.0, ty=0.0)
    excessive = register_image_2d(
        fixture.source_image,
        fixture.target_image,
        max_iterations=250,
        epsilon=1e-7,
        max_translation_px=5.0,
    )
    assert not excessive.valid
    assert excessive.issue_code == "registration_transform_out_of_bounds"
    assert excessive.aligned_image is None

    mismatch = register_image_2d(
        fixture.source_image,
        fixture.target_image[:80, :100],
        shape_policy="strict",
    )
    assert not mismatch.valid
    assert mismatch.issue_code == "registration_shape_mismatch"


def test_registration_rejects_low_overlap_and_normalizes_ecc_non_convergence(
    monkeypatch,
):
    fixture = make_affine_fixture(model="translation", tx=20.0, ty=0.0)
    low_overlap = register_image_2d(
        fixture.source_image,
        fixture.target_image,
        max_iterations=250,
        epsilon=1e-7,
        min_correlation=0.5,
        min_overlap_ratio=0.95,
        max_translation_px=32.0,
    )
    assert not low_overlap.valid
    assert low_overlap.issue_code == "registration_low_overlap"
    assert low_overlap.aligned_image is None
    assert low_overlap.valid_overlap_mask is None

    def fail_ecc(*_args, **_kwargs):
        raise cv2.error("findTransformECC", "fixture", "did not converge")

    monkeypatch.setattr(cv2, "findTransformECC", fail_ecc)
    non_converged = register_image_2d(
        fixture.source_image,
        fixture.target_image,
        max_translation_px=32.0,
    )
    assert not non_converged.valid
    assert non_converged.issue_code == "registration_non_converged"
    assert non_converged.aligned_image is None
