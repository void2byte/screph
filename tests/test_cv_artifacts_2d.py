from __future__ import annotations

import json
import subprocess
import sys

import numpy as np
import pytest

from screen_selector.cv.artifacts_2d import (
    FEATURE_TRACK_SET_2D_SCHEMA,
    FRAME_TRANSFORM_2D_SCHEMA,
    FeatureTrackSet2D,
    FrameTransform2D,
)
from tests.cv_fixtures.affine_sequences import (
    BenchmarkRecord2D,
    canonical_params_hash,
    make_affine_fixture,
    make_excessive_transform_fixture,
    make_low_texture_image,
    make_motion_sequence,
    make_partial_occlusion_fixture,
)


def _transform(**overrides) -> FrameTransform2D:
    values = {
        "matrix": ((1.0, 0.0, 7.0), (0.0, 1.0, -4.0), (0.0, 0.0, 1.0)),
        "model": "translation",
        "direction": "source_to_target",
        "source_space": "source_px",
        "target_space": "target_px",
        "source_frame_ref": {"asset_id": "source", "revision": "s1"},
        "target_frame_ref": {"asset_id": "target", "revision": "t1"},
        "source_size": (128, 96),
        "target_size": (128, 96),
        "valid": True,
        "overlap_ratio": 0.88,
        "inlier_count": 12,
        "sample_count": 16,
        "residual": 0.25,
        "quality": {"correlation": 0.97},
        "provenance": {
            "algorithm": "fixture_translation",
            "implementation": "tests",
            "version": 1,
            "params_hash": "abc",
        },
        "issues": ({"code": "bounded_note", "message": "diagnostic"},),
    }
    values.update(overrides)
    return FrameTransform2D(**values)


def _tracks(**overrides) -> FeatureTrackSet2D:
    values = {
        "source_frame_ref": "frame:0",
        "target_frame_ref": "frame:1",
        "source_space": "source_frame_px",
        "target_space": "target_frame_px",
        "source_size": (128, 96),
        "target_size": (128, 96),
        "track_ids": ("track-a", "track-b", 3),
        "source_points": ((10.0, 11.0), (24.0, 9.0), (80.0, 70.0)),
        "target_points": ((17.0, 7.0), (31.0, 5.0), (87.0, 66.0)),
        "status": ("valid", "rejected", True),
        "lk_error": (0.1, 4.5, None),
        "fb_error": (0.05, None, 0.2),
        "coverage": 0.42,
        "provenance": {"algorithm": "lk", "params": {"window": 21}},
        "issues": ({"code": "track_rejected", "track_id": "track-b"},),
    }
    values.update(overrides)
    return FeatureTrackSet2D(**values)


def test_artifacts_module_standalone_import_does_not_load_pyside6() -> None:
    script = """
import sys
import screen_selector.cv.artifacts_2d
assert not any(name.startswith('PySide6') for name in sys.modules)
"""
    completed = subprocess.run(
        [sys.executable, "-c", script],
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stderr


def test_frame_transform_round_trip_is_json_safe_and_value_equal() -> None:
    source_ref = {"asset_id": "source", "revision": "s1"}
    transform = _transform(source_frame_ref=source_ref)
    source_ref["revision"] = "mutated-after-construction"

    payload = transform.to_data()
    restored = FrameTransform2D.from_data(
        json.loads(json.dumps(payload, allow_nan=False, sort_keys=True))
    )

    assert payload["schema_version"] == FRAME_TRANSFORM_2D_SCHEMA
    assert payload["source_frame_ref"]["revision"] == "s1"
    assert restored == transform
    matrix = restored.normalized_matrix()
    assert matrix.dtype == np.float64
    assert matrix.flags.writeable is False


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"schema_version": "screph.frame_transform_2d.v2"}, "schema version"),
        ({"matrix": ((1.0, 0.0), (0.0, 1.0))}, "shape"),
        (
            {"matrix": ((1.0, 0.0, float("nan")), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))},
            "finite",
        ),
        (
            {"matrix": ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.1, 0.0, 1.0))},
            "end with",
        ),
        ({"model": "homography"}, "model"),
        ({"direction": "current_to_reference"}, "direction"),
        ({"source_space": ""}, "source_space"),
        ({"target_frame_ref": {}}, "target_frame_ref"),
        ({"source_size": (0, 96)}, "positive"),
        ({"overlap_ratio": 1.1}, "at most"),
        ({"inlier_count": 17}, "must not exceed"),
        ({"residual": -0.1}, "at least"),
        ({"quality": {"bad": float("inf")}}, "non-finite"),
        ({"issues": ({"message": "missing code"},)}, "code"),
    ],
)
def test_frame_transform_rejects_invalid_contract(overrides, message) -> None:
    with pytest.raises(ValueError, match=message):
        _transform(**overrides)


def test_frame_transform_from_data_rejects_unknown_major_version() -> None:
    payload = _transform().to_data()
    payload["schema_version"] = "screph.frame_transform_2d.v9"

    with pytest.raises(ValueError, match="schema version"):
        FrameTransform2D.from_data(payload)


def test_inverse_and_point_mapping_follow_column_vector_pixel_center_convention() -> None:
    matrix = np.asarray(
        ((1.2, 0.35, 8.0), (-0.15, 0.9, -3.0), (0.0, 0.0, 1.0)),
        dtype=np.float64,
    )
    transform = _transform(matrix=matrix, model="affine")
    points = ((0.0, 0.0), (2.5, 7.0), (91.25, 11.5))

    expected = []
    for x, y in points:
        mapped = matrix @ np.asarray((x, y, 1.0))
        expected.append((mapped[0], mapped[1]))

    mapped = transform.map_points(points)
    np.testing.assert_allclose(mapped, expected, atol=1e-12)
    inverse = transform.inverse()
    np.testing.assert_allclose(inverse.map_points(mapped), points, atol=1e-10)
    assert inverse.direction == "target_to_source"
    assert inverse.source_space == transform.target_space
    assert inverse.target_frame_ref == transform.source_frame_ref
    assert inverse.residual is None


def test_composition_means_first_self_then_next_and_checks_intermediate_identity() -> None:
    first_matrix = np.asarray(
        ((1.0, 0.0, 5.0), (0.0, 1.0, -2.0), (0.0, 0.0, 1.0))
    )
    second_matrix = np.asarray(
        ((0.8, 0.2, 1.0), (-0.1, 1.1, 4.0), (0.0, 0.0, 1.0))
    )
    first = _transform(
        matrix=first_matrix,
        target_space="middle_px",
        target_frame_ref="frame:middle",
        target_size=(120, 90),
    )
    second = _transform(
        matrix=second_matrix,
        model="affine",
        source_space="middle_px",
        source_frame_ref="frame:middle",
        source_size=(120, 90),
        target_space="final_px",
        target_frame_ref="frame:final",
        target_size=(140, 100),
    )

    composed = first.then(second)

    np.testing.assert_allclose(
        composed.normalized_matrix(),
        second_matrix @ first_matrix,
    )
    point = ((13.0, 17.0),)
    np.testing.assert_allclose(composed.map_points(point), second.map_points(first.map_points(point)))
    assert composed.model == "affine"
    assert composed.source_frame_ref == first.source_frame_ref
    assert composed.target_frame_ref == second.target_frame_ref

    with pytest.raises(ValueError, match="frame_ref mismatch"):
        first.then(second.__class__.from_data({**second.to_data(), "source_frame_ref": "wrong"}))


def test_invalid_and_singular_transforms_fail_closed_for_geometry_operations() -> None:
    invalid = _transform(valid=False)
    singular = _transform(
        matrix=((1.0, 0.0, 0.0), (0.0, 0.0, 0.0), (0.0, 0.0, 1.0)),
        model="affine",
    )

    with pytest.raises(ValueError, match="invalid"):
        invalid.map_points(((0.0, 0.0),))
    with pytest.raises(ValueError, match="invalid"):
        invalid.inverse()
    with pytest.raises(ValueError, match="singular"):
        singular.inverse()


def test_feature_track_set_round_trip_preserves_rejected_tracks_and_errors() -> None:
    tracks = _tracks()
    payload = tracks.to_data()
    restored = FeatureTrackSet2D.from_data(
        json.loads(json.dumps(payload, allow_nan=False, sort_keys=True))
    )

    assert payload["schema_version"] == FEATURE_TRACK_SET_2D_SCHEMA
    assert restored == tracks
    assert restored.status == ("valid", "rejected", "valid")
    assert restored.valid_indices() == (0, 2)
    assert restored.track_ids[1] == "track-b"
    assert restored.lk_error == (0.1, 4.5, None)


def test_empty_feature_track_set_is_valid_and_distinct_from_invalid() -> None:
    empty = _tracks(
        track_ids=(),
        source_points=(),
        target_points=(),
        status=(),
        lk_error=None,
        fb_error=None,
        coverage=0.0,
        issues=({"code": "insufficient_tracks"},),
    )

    assert empty.valid_indices() == ()
    assert FeatureTrackSet2D.from_data(empty.to_data()) == empty


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"track_ids": ("same", "same", 3)}, "unique"),
        ({"source_points": ((1.0, 2.0),)}, "source_points length"),
        ({"target_points": ((1.0, 2.0), (3.0, 4.0), (float("nan"), 5.0))}, "finite"),
        ({"status": ("valid", "unknown", "valid")}, r"status\[1\]"),
        ({"lk_error": (0.1,)}, "length"),
        ({"fb_error": (0.1, -0.2, 0.3)}, "at least"),
        ({"coverage": 1.01}, "at most"),
        ({"source_size": (128.5, 96)}, "integers"),
        ({"provenance": {"array": np.zeros((2, 2))}}, "JSON-safe"),
    ],
)
def test_feature_track_set_rejects_invalid_contract(overrides, message) -> None:
    with pytest.raises(ValueError, match=message):
        _tracks(**overrides)


def test_deterministic_affine_fixtures_cover_geometry_and_failure_cases() -> None:
    first = make_affine_fixture(
        model="affine",
        tx=5.0,
        ty=-3.0,
        angle_deg=4.0,
        scale=1.02,
        shear_x=0.05,
    )
    second = make_affine_fixture(
        model="affine",
        tx=5.0,
        ty=-3.0,
        angle_deg=4.0,
        scale=1.02,
        shear_x=0.05,
    )
    occluded = make_partial_occlusion_fixture()
    excessive = make_excessive_transform_fixture()
    low_texture = make_low_texture_image()

    assert first.fixture_hash == second.fixture_hash
    np.testing.assert_array_equal(first.source_image, second.source_image)
    np.testing.assert_allclose(first.target_corners, first.source_corners @ first.matrix[:2, :2].T + first.matrix[:2, 2])
    assert 0 < np.count_nonzero(first.valid_overlap_mask) < first.valid_overlap_mask.size
    assert not np.array_equal(occluded.target_image, make_affine_fixture().target_image)
    assert np.count_nonzero(excessive.valid_overlap_mask) < excessive.valid_overlap_mask.size // 3
    assert int(np.ptp(low_texture)) == 0


def test_motion_sequence_and_benchmark_record_are_repeatable_json_safe_reports() -> None:
    first = make_motion_sequence(frame_count=5)
    second = make_motion_sequence(frame_count=5)
    params = {"dx_per_frame": 1.75, "dy_per_frame": -0.8, "frames": 5}
    record = BenchmarkRecord2D(
        fixture_id=first.fixture_id,
        fixture_hash=first.fixture_hash,
        size=first.size,
        params_hash=canonical_params_hash(params),
        expected_error=0.0,
        actual_error=0.2,
        valid_decision=True,
        duration_ms=1.5,
    )

    assert first.fixture_hash == second.fixture_hash
    assert len(first.frames) == 5
    np.testing.assert_allclose(first.source_to_frame[0], np.eye(3), atol=1e-12)
    assert not np.allclose(first.source_to_frame[-1], np.eye(3))
    assert len(record.params_hash) == 64
    json.dumps(record.to_data(), allow_nan=False, sort_keys=True)
