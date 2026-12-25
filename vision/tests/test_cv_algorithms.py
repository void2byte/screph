import numpy as np
import pytest
import cv2
from vision.cv_algorithms.edges import CannyParams, run_canny
from vision.cv_algorithms.color import HSVRange, mask_hsv
from vision.cv_algorithms.color import mask_kmeans
from vision.cv_algorithms.contours import ContourFilters, extract_contours
from vision.cv_algorithms.preprocess import (
    adjust_brightness_contrast,
    apply_clahe,
    apply_gamma,
    crop_pad_image,
    deskew_image,
    gaussian_blur,
    median_blur,
    resize_image,
    rotate_image,
    to_grayscale_image,
)
from vision.cv_algorithms.gui_features import (
    align_to_reference,
    assemble_ui_layout,
    before_after_diff,
    feature_match,
    line_rect_layout,
    point_region_grow,
    target_track_klt,
    template_match,
    visual_reid_fingerprints,
)
from tests.cv_fixtures.affine_sequences import make_affine_fixture


def test_canny_on_edges():
    img = np.zeros((100, 100, 3), dtype=np.uint8)
    cv2.rectangle(img, (20, 20), (80, 80), (255, 255, 255), 2)
    edges, m = run_canny(
        img,
        CannyParams(
            threshold1=50,
            threshold2=150,
            apertureSize=5,
            blur=0,
            l2gradient=True,
        ),
    )
    assert edges.shape == (100, 100)
    assert m["edges_count"] > 0
    assert m["aperture_size"] == 5
    assert m["l2gradient"] == 1


def test_hsv_mask_basic():
    img = np.zeros((50, 50, 3), dtype=np.uint8)
    img[:] = (0, 0, 255)
    mask, metrics = mask_hsv(img, HSVRange(h=(0, 179), s=(0, 255), v=(200, 255)))
    assert mask.shape == (50, 50)
    assert metrics["mask_pixels"] > 0


def test_extract_contours_from_mask():
    mask = np.zeros((60, 60), dtype=np.uint8)
    cv2.circle(mask, (30, 30), 10, 255, -1)
    contours, stats = extract_contours(mask, ContourFilters(area_min=10))
    assert len(contours) >= 1
    assert stats["contours_count"] >= 1


def test_template_match_detects_repeated_gui_patch():
    img = np.zeros((80, 120, 3), dtype=np.uint8)
    template = np.zeros((20, 24, 3), dtype=np.uint8)
    cv2.rectangle(template, (2, 3), (21, 17), (230, 230, 230), -1)
    cv2.rectangle(template, (2, 3), (21, 17), (255, 255, 255), 1)
    cv2.line(template, (5, 6), (18, 14), (0, 0, 0), 2)
    cv2.circle(template, (17, 7), 2, (40, 40, 40), -1)
    img[20:40, 20:44] = template
    img[20:40, 70:94] = template

    detections, mask, metrics = template_match(
        img,
        template,
        threshold=0.99,
        top_k=5,
    )

    assert len(detections) >= 2
    assert mask.shape == img.shape[:2]
    assert metrics["best_score"] >= 0.99


def test_point_region_grow_segments_region_under_prompt():
    img = np.zeros((60, 80, 3), dtype=np.uint8)
    cv2.rectangle(img, (20, 15), (55, 40), (40, 170, 220), -1)

    mask, contours, metrics, elements = point_region_grow(
        img,
        (30, 25),
        tolerance=8.0,
        min_area=20,
    )

    assert mask.shape == img.shape[:2]
    assert np.count_nonzero(mask) > 100
    assert contours
    assert elements[0]["role"] == "point_region"
    assert metrics["too_large"] is False


def test_line_rect_layout_and_ui_assembly_emit_elements():
    img = np.zeros((96, 140, 3), dtype=np.uint8)
    cv2.rectangle(img, (10, 10), (130, 86), (255, 255, 255), 2)
    cv2.rectangle(img, (24, 28), (116, 48), (255, 255, 255), 1)
    cv2.line(img, (10, 60), (130, 60), (255, 255, 255), 1)

    elements, contours, mask, metrics = line_rect_layout(
        img,
        min_line_length=20,
        min_rect_area=20,
    )
    assembled, assembled_mask, assembled_metrics = assemble_ui_layout(img)

    assert elements
    assert metrics["elements_count"] == len(elements)
    assert contours
    assert mask.shape == img.shape[:2]
    assert assembled
    assert assembled_mask.shape == img.shape[:2]
    assert assembled_metrics["elements_count"] == len(assembled)


def test_before_after_diff_and_klt_tracking_find_changed_target():
    before = np.zeros((90, 120, 3), dtype=np.uint8)
    after = before.copy()
    cv2.rectangle(before, (20, 25), (52, 55), (255, 255, 255), -1)
    cv2.rectangle(after, (28, 25), (60, 55), (255, 255, 255), -1)
    cv2.line(before, (25, 30), (47, 50), (0, 0, 0), 2)
    cv2.line(before, (47, 30), (25, 50), (0, 0, 0), 2)
    cv2.line(after, (33, 30), (55, 50), (0, 0, 0), 2)
    cv2.line(after, (55, 30), (33, 50), (0, 0, 0), 2)

    mask, contours, detections, metrics = before_after_diff(
        before,
        after,
        color_space="gray",
        threshold=10.0,
        min_area=5,
    )
    tracked, track_metrics = target_track_klt(
        before,
        after,
        [20, 25, 52, 55],
        min_points=2,
    )

    assert mask.shape == before.shape[:2]
    assert contours
    assert detections
    assert metrics["changed_pixels"] > 0
    assert tracked
    assert track_metrics["tracked_points"] >= 2
    assert tracked[0]["bbox"][0] > 20
    assert set(track_metrics) == {
        "seed_points",
        "tracked_points",
        "median_dx",
        "median_dy",
    }
    assert abs(track_metrics["median_dx"] - 8.0) < 0.1
    assert abs(track_metrics["median_dy"]) < 0.1


def test_align_to_reference_characterizes_mode_specific_matrix_direction():
    fixture = make_affine_fixture(model="translation", tx=3.0, ty=-2.0)

    phase_aligned, phase_matrix, phase_metrics = align_to_reference(
        fixture.target_image,
        fixture.source_image,
        mode="phase",
    )
    ecc_aligned, ecc_matrix, ecc_metrics = align_to_reference(
        fixture.target_image,
        fixture.source_image,
        mode="ecc",
        warp_mode="translation",
        max_iterations=200,
        epsilon=1e-6,
    )

    assert phase_aligned.shape == fixture.source_image.shape
    assert ecc_aligned.shape == fixture.source_image.shape
    # Existing compatibility semantics are intentionally asymmetric: phase returns the matrix
    # applied directly to current->reference, while ECC returns reference->current and uses
    # WARP_INVERSE_MAP when rendering. 37C must normalize this explicitly, not guess it.
    np.testing.assert_allclose(phase_matrix[:2, 2], (-3.0, 2.0), atol=0.15)
    np.testing.assert_allclose(ecc_matrix[:2, 2], (3.0, -2.0), atol=0.15)
    assert set(phase_metrics) == {
        "mode",
        "shift_x",
        "shift_y",
        "response",
        "output_shape",
        "changes_geometry",
    }
    assert set(ecc_metrics) == {
        "mode",
        "warp_mode",
        "correlation",
        "output_shape",
        "changes_geometry",
    }


def test_feature_match_characterizes_reference_to_image_homography():
    fixture = make_affine_fixture(model="translation", tx=7.0, ty=-4.0)

    detections, metrics = feature_match(
        fixture.target_image,
        fixture.source_image,
        detector="akaze",
        ratio=0.82,
        min_matches=8,
        ransac_reproj_threshold=3.0,
    )

    assert len(detections) == 1
    homography = np.asarray(detections[0]["homography"], dtype=np.float64)
    point = np.asarray((31.25, 19.5, 1.0), dtype=np.float64)
    mapped = homography @ point
    mapped = mapped[:2] / mapped[2]
    np.testing.assert_allclose(mapped, (38.25, 15.5), atol=0.5)
    assert set(metrics) == {
        "detector",
        "reference_keypoints",
        "image_keypoints",
        "good_matches",
        "inliers",
    }
    assert metrics["inliers"] >= 8


def test_visual_reid_fingerprints_score_reference_hash():
    img = np.zeros((40, 80, 3), dtype=np.uint8)
    cv2.circle(img, (20, 20), 10, (255, 255, 255), -1)
    candidates = [{"bbox": [8, 8, 32, 32], "role": "icon"}]

    first, _first_metrics = visual_reid_fingerprints(img, candidates=candidates)
    second, metrics = visual_reid_fingerprints(
        img,
        candidates=candidates,
        reference_hash=first[0]["visual_hash"],
    )

    assert metrics["reference_hash_present"] is True
    assert second[0]["score"] == 1.0


def test_kmeans_basic():
    img = np.zeros((40, 60, 3), dtype=np.uint8)
    img[:, :30] = (0, 0, 255)
    img[:, 30:] = (0, 255, 0)
    mask, metrics = mask_kmeans(img, k=2, space="BGR", pick="largest")
    assert mask.shape == (40, 60)
    assert metrics["cluster_pixels"] > 0


def test_grabcut_basic():
    img = np.zeros((80, 120, 3), dtype=np.uint8)
    cv2.rectangle(img, (30, 20), (90, 60), (0, 0, 255), -1)
    mask, metrics = run_grabcut(img, iterations=3, rect_margin_pct=5.0)
    assert mask.shape == (80, 120)
    assert metrics["fg_pixels"] > 0
    assert metrics["rect_margin_pct"] == 5.0


def test_watershed_basic():
    img = np.zeros((80, 120, 3), dtype=np.uint8)
    cv2.circle(img, (60, 40), 15, (255, 255, 255), -1)
    mask, metrics = run_watershed(
        img,
        blur_k=7,
        opening_iterations=1,
        background_iterations=2,
        foreground_ratio=0.3,
        invert=False,
    )
    assert mask.shape == (80, 120)
    assert metrics["fg_pixels"] >= 0
    assert metrics["foreground_ratio"] == 0.3


def test_hough_lines():
    img = np.zeros((60, 100, 3), dtype=np.uint8)
    cv2.line(img, (10, 10), (90, 10), (255, 255, 255), 2)
    mask, metrics = detect_hough_lines(img, min_line_length=20, max_line_gap=5)
    assert mask.shape == (60, 100)
    assert metrics["lines"] >= 0


def test_hough_circles():
    img = np.zeros((80, 120, 3), dtype=np.uint8)
    cv2.circle(img, (60, 40), 20, (255, 255, 255), -1)
    mask, metrics = detect_hough_circles(
        img,
        dp=1.2,
        min_dist=10,
        param1=120,
        param2=20,
        min_radius=10,
        max_radius=30,
    )
    assert mask.shape == (80, 120)
    assert metrics["circles"] >= 0


def test_mser():
    img = np.zeros((80, 120, 3), dtype=np.uint8)
    cv2.putText(
        img,
        "A",
        (30, 50),
        cv2.FONT_HERSHEY_SIMPLEX,
        1.2,
        (255, 255, 255),
        2,
        cv2.LINE_AA,
    )
    mask, metrics = detect_mser(
        img,
        delta=3,
        min_area=20,
        max_area=4_000,
        max_variation=0.3,
    )
    assert mask.shape == (80, 120)
    assert metrics["regions"] >= 0
    assert metrics["delta"] == 3


def test_connected_components():
    img = np.zeros((80, 120, 3), dtype=np.uint8)
    cv2.rectangle(img, (10, 10), (30, 30), (255, 255, 255), -1)
    cv2.rectangle(img, (50, 10), (70, 30), (255, 255, 255), -1)
    mask, metrics = detect_connected_components(
        img,
        thresh_method="adaptive",
        area_min=10,
        area_max=10000,
    )
    assert mask.shape == (80, 120)
    assert metrics["components"] >= 0


from vision.cv_algorithms.segmentation import (
    run_grabcut,
    run_watershed,
    run_slic_superpixels,
)
from vision.cv_algorithms.shapes import (
    detect_hough_lines,
    detect_hough_circles,
    detect_mser,
    detect_connected_components,
)


def test_superpixels_optional():
    if not hasattr(getattr(cv2, "ximgproc", None), "createSuperpixelSLIC"):
        pytest.skip("SLIC requires the optional OpenCV contrib runtime")
    img = np.zeros((60, 80, 3), dtype=np.uint8)
    cv2.rectangle(img, (10, 10), (40, 50), (0, 0, 255), -1)
    mask, metrics = run_slic_superpixels(
        img,
        algorithm="SLICO",
        region_size=10,
        ruler=10.0,
        iterations=5,
        pick="largest",
    )
    assert mask.shape == (60, 80)


def test_preprocess_algorithms_preserve_geometry_and_uint8():
    img = np.zeros((32, 48, 3), dtype=np.uint8)
    img[:, :24] = (20, 40, 60)
    img[:, 24:] = (180, 200, 220)

    transforms = [
        to_grayscale_image(img, keep_channels=True),
        adjust_brightness_contrast(img, alpha=1.2, beta=-30),
        apply_gamma(img, gamma=1.4),
        gaussian_blur(img, kernel=3, sigma=0.0),
        median_blur(img, kernel=3),
        apply_clahe(img, color_mode="lab_l", clip_limit=2.0, tile_grid=8),
    ]

    for out, metrics in transforms:
        assert out.shape[:2] == img.shape[:2]
        assert out.dtype == np.uint8
        assert metrics["shape"] == list(out.shape)
        assert metrics["dtype"] == "uint8"


def test_resize_image_reports_actual_scale_and_spatial_transform():
    img = np.zeros((4, 5, 3), dtype=np.uint8)

    out, metrics, transform = resize_image(img, mode="scale", scale=2.0)

    assert out.shape == (8, 10, 3)
    assert metrics["changes_geometry"] is True
    assert metrics["width"] == 10
    assert metrics["height"] == 8
    np.testing.assert_allclose(
        transform,
        np.array([[2.0, 0.0, 0.0], [0.0, 2.0, 0.0], [0.0, 0.0, 1.0]]),
    )


def test_crop_pad_image_uses_signed_margins_and_translation_transform():
    img = np.zeros((4, 5, 3), dtype=np.uint8)

    out, metrics, transform = crop_pad_image(
        img,
        left=1,
        top=-2,
        right=-3,
        bottom=1,
        pad_mode="constant",
        pad_value=17,
    )

    assert out.shape == (5, 7, 3)
    assert metrics["crop_left"] == 1
    assert metrics["crop_bottom"] == 1
    assert metrics["pad_top"] == 2
    assert metrics["pad_right"] == 3
    assert metrics["changes_geometry"] is True
    np.testing.assert_allclose(
        transform,
        np.array([[1.0, 0.0, -1.0], [0.0, 1.0, 2.0], [0.0, 0.0, 1.0]]),
    )


def test_rotate_image_expands_canvas_and_noops_at_zero_degrees():
    img = np.zeros((4, 5, 3), dtype=np.uint8)

    out, metrics, transform = rotate_image(img, angle=90.0, expand_canvas=True)
    noop, noop_metrics, noop_transform = rotate_image(img, angle=0.0, expand_canvas=True)

    assert out.shape[:2] == (5, 4)
    assert metrics["changes_geometry"] is True
    assert transform.shape == (3, 3)
    assert noop.shape == img.shape
    assert noop_metrics["changes_geometry"] is False
    np.testing.assert_allclose(noop_transform, np.eye(3))


def test_deskew_image_applies_projection_profile_correction_when_confident():
    img = np.full((120, 240, 3), 255, dtype=np.uint8)
    for y in (35, 60, 85):
        cv2.line(img, (30, y), (210, y), (0, 0, 0), 2)
    skewed, _skew_metrics, _skew_transform = rotate_image(
        img,
        angle=3.0,
        expand_canvas=True,
        border_mode="constant",
        border_value=255,
    )

    out, metrics, transform = deskew_image(
        skewed,
        max_angle=7.0,
        min_angle_to_apply=0.05,
        border_mode="constant",
        border_value=255,
    )

    assert out.dtype == np.uint8
    assert metrics["status"] == "applied"
    assert metrics["changes_geometry"] is True
    assert -4.0 < metrics["applied_angle"] < -2.0
    assert transform.shape == (3, 3)


def test_deskew_image_hough_lines_corrects_positive_and_negative_skew():
    img = np.full((120, 180, 3), 255, dtype=np.uint8)
    for y in range(25, 100, 20):
        cv2.line(img, (20, y), (160, y), (0, 0, 0), 2)

    for skew_angle, expected_min, expected_max in (
        (3.0, -4.0, -2.0),
        (-3.0, 2.0, 4.0),
    ):
        skewed, _skew_metrics, _skew_transform = rotate_image(
            img,
            angle=skew_angle,
            expand_canvas=False,
            border_mode="constant",
            border_value=255,
        )

        _out, metrics, transform = deskew_image(
            skewed,
            algorithm="hough_lines",
            max_angle=7.0,
            min_confidence=1.0,
        )

        assert metrics["status"] == "applied"
        assert expected_min < metrics["applied_angle"] < expected_max
        assert transform.shape == (3, 3)


def test_deskew_image_skips_low_signal_roi_without_spatial_transform():
    img = np.full((64, 64, 3), 255, dtype=np.uint8)

    out, metrics, transform = deskew_image(img)

    assert out.shape == img.shape
    assert metrics["status"] == "skipped"
    assert metrics["changes_geometry"] is False
    np.testing.assert_allclose(transform, np.eye(3))


def test_brightness_contrast_negative_beta_clamps_without_absolute_wrap():
    img = np.full((4, 4, 3), 10, dtype=np.uint8)

    out, metrics = adjust_brightness_contrast(img, alpha=1.0, beta=-40)

    assert out.min() == 0
    assert out.max() == 0
    assert metrics["beta"] == -40


def test_grayscale_defaults_to_three_channel_image_for_downstream_methods():
    img = np.zeros((8, 9, 3), dtype=np.uint8)
    img[:, :] = (0, 0, 255)

    out, metrics = to_grayscale_image(img, keep_channels=True)

    assert out.shape == img.shape
    assert metrics["keep_channels"] is True


def test_gamma_uses_opencv_exponent_convention():
    img = np.full((1, 1, 3), 128, dtype=np.uint8)

    darker, darker_metrics = apply_gamma(img, gamma=2.0)
    brighter, brighter_metrics = apply_gamma(img, gamma=0.5)

    assert int(darker[0, 0, 0]) < 128
    assert int(brighter[0, 0, 0]) > 128
    assert darker_metrics["gamma_convention"] == "opencv_exponent"
    assert brighter_metrics["gamma_convention"] == "opencv_exponent"


def test_preprocess_rejects_non_uint8_and_non_bgr_inputs():
    float_img = np.zeros((4, 4, 3), dtype=np.float32)
    alpha_img = np.zeros((4, 4, 4), dtype=np.uint8)

    try:
        apply_gamma(float_img, gamma=1.0)
    except TypeError as exc:
        assert "uint8" in str(exc)
    else:
        raise AssertionError("expected float image to be rejected")

    try:
        to_grayscale_image(alpha_img)
    except ValueError as exc:
        assert "3-channel BGR" in str(exc)
    else:
        raise AssertionError("expected 4-channel image to be rejected")


def test_clahe_rejects_unknown_color_mode():
    img = np.zeros((8, 8, 3), dtype=np.uint8)

    try:
        apply_clahe(img, color_mode="hsv")
    except ValueError as exc:
        assert "color_mode" in str(exc)
    else:
        raise AssertionError("expected invalid CLAHE mode to be rejected")
