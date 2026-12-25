from __future__ import annotations

from dataclasses import replace

import pytest

import learning_data
from learning_data.experimental_decoded_pixels import (
    EXPERIMENTAL_API_STATUS,
    ExperimentalAlphaPolicyV0,
    ExperimentalColorPolicyV0,
    ExperimentalDecodePolicyV0,
    ExperimentalDecodedPixelEvidenceV0,
    ExperimentalFramePolicyV0,
    ExperimentalOrientationPolicyV0,
    ExperimentalPixelLayoutV0,
    experimental_encoded_to_oriented_boundary_point_v0,
    experimental_oriented_size_v0,
)


_DIGEST_A = "sha256:" + "a" * 64
_DIGEST_B = "sha256:" + "b" * 64


def _preserve_policy() -> ExperimentalDecodePolicyV0:
    return ExperimentalDecodePolicyV0(
        orientation=ExperimentalOrientationPolicyV0.APPLY_EXIF_ONCE,
        color=ExperimentalColorPolicyV0.CONVERT_EMBEDDED_PROFILE_TO_SRGB8,
        alpha=ExperimentalAlphaPolicyV0.PRESERVE_STRAIGHT_RGBA8,
        frames=ExperimentalFramePolicyV0.REJECT_MULTIFRAME,
        max_decoded_pixels=1_000_000,
    )


def _evidence() -> ExperimentalDecodedPixelEvidenceV0:
    return ExperimentalDecodedPixelEvidenceV0(
        policy=_preserve_policy(),
        source_content_sha256=_DIGEST_A,
        source_size_bytes=1024,
        encoded_size_px=(10, 20),
        logical_size_px=(20, 10),
        observed_exif_orientation=6,
        observed_frame_count=1,
        pixel_layout=ExperimentalPixelLayoutV0.RGBA8_STRAIGHT,
        normalized_pixel_sha256=_DIGEST_B,
        decoder_ref="decoder:parity-spike",
        decoder_version="0.1.0",
    )


def test_experimental_api_is_explicitly_noncanonical_and_not_package_exported():
    assert EXPERIMENTAL_API_STATUS == "experimental-noncanonical-v0"
    assert not hasattr(learning_data, "ExperimentalDecodedPixelEvidenceV0")


@pytest.mark.parametrize(
    ("orientation", "expected_size", "expected_point"),
    (
        (1, (10, 20), (2.0, 3.0)),
        (2, (10, 20), (8.0, 3.0)),
        (3, (10, 20), (8.0, 17.0)),
        (4, (10, 20), (2.0, 17.0)),
        (5, (20, 10), (3.0, 2.0)),
        (6, (20, 10), (17.0, 2.0)),
        (7, (20, 10), (17.0, 8.0)),
        (8, (20, 10), (3.0, 8.0)),
    ),
)
def test_exif_orientations_have_one_logical_size_and_boundary_transform(
    orientation,
    expected_size,
    expected_point,
):
    assert experimental_oriented_size_v0((10, 20), orientation) == expected_size
    assert experimental_encoded_to_oriented_boundary_point_v0(
        (2, 3),
        encoded_size_px=(10, 20),
        exif_orientation=orientation,
    ) == expected_point


def test_evidence_distinguishes_source_bytes_from_logical_pixels():
    evidence = _evidence()
    assert evidence.source_content_sha256 == _DIGEST_A
    assert evidence.normalized_pixel_sha256 == _DIGEST_B
    assert evidence.logical_size_px == (20, 10)


@pytest.mark.parametrize(
    ("mutation", "message"),
    (
        ({"logical_size_px": (10, 20)}, "EXIF-oriented"),
        ({"observed_frame_count": 2}, "multi-frame"),
        ({"observed_frame_count": True}, "multi-frame"),
        ({"pixel_layout": ExperimentalPixelLayoutV0.RGB8}, "preserved alpha"),
    ),
)
def test_incompatible_decode_evidence_is_rejected(mutation, message):
    with pytest.raises(ValueError, match=message):
        replace(_evidence(), **mutation)


def test_composite_policy_requires_explicit_background_and_rgb_evidence():
    with pytest.raises(ValueError, match="explicit 8-bit sRGB background"):
        ExperimentalDecodePolicyV0(
            orientation=ExperimentalOrientationPolicyV0.APPLY_EXIF_ONCE,
            color=ExperimentalColorPolicyV0.CONVERT_EMBEDDED_PROFILE_TO_SRGB8,
            alpha=ExperimentalAlphaPolicyV0.COMPOSITE_TO_SRGB8,
            frames=ExperimentalFramePolicyV0.REJECT_MULTIFRAME,
            max_decoded_pixels=1_000_000,
        )

    policy = ExperimentalDecodePolicyV0(
        orientation=ExperimentalOrientationPolicyV0.APPLY_EXIF_ONCE,
        color=ExperimentalColorPolicyV0.CONVERT_EMBEDDED_PROFILE_TO_SRGB8,
        alpha=ExperimentalAlphaPolicyV0.COMPOSITE_TO_SRGB8,
        frames=ExperimentalFramePolicyV0.REJECT_MULTIFRAME,
        max_decoded_pixels=1_000_000,
        composite_background_srgb8=(255, 255, 255),
    )
    evidence = replace(
        _evidence(),
        policy=policy,
        pixel_layout=ExperimentalPixelLayoutV0.RGB8,
    )
    assert evidence.policy.composite_background_srgb8 == (255, 255, 255)
