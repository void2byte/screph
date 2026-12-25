"""EXPERIMENTAL, NON-CANONICAL decoded-pixel contract probe.

Status: ``experimental-noncanonical-v0``.

This module makes a currently unresolved media/geometry seam executable without
changing any accepted Screph schema.  It is deliberately not exported from
``learning_data`` and is not a persistence or production authority.  Values
created here MUST NOT be written into project artifacts until a canonical media
contract is accepted.  The API may be deleted or replaced without migration.

The central distinction is between source-file bytes and the logical pixels a
person sees and annotates.  EXIF orientation, colour conversion, alpha handling
and multi-frame policy must be explicit so a GUI decoder and a training worker
cannot silently use different coordinate spaces.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
import math
from os import PathLike
from typing import Protocol, runtime_checkable

from project_core.validation import validate_sha256_digest


EXPERIMENTAL_API_STATUS = "experimental-noncanonical-v0"


class ExperimentalOrientationPolicyV0(StrEnum):
    APPLY_EXIF_ONCE = "apply_exif_once"


class ExperimentalColorPolicyV0(StrEnum):
    CONVERT_EMBEDDED_PROFILE_TO_SRGB8 = "convert_embedded_profile_to_srgb8"


class ExperimentalAlphaPolicyV0(StrEnum):
    PRESERVE_STRAIGHT_RGBA8 = "preserve_straight_rgba8"
    COMPOSITE_TO_SRGB8 = "composite_to_srgb8"


class ExperimentalFramePolicyV0(StrEnum):
    REJECT_MULTIFRAME = "reject_multiframe"


class ExperimentalPixelLayoutV0(StrEnum):
    RGB8 = "rgb8"
    RGBA8_STRAIGHT = "rgba8_straight"


def _positive_size(value: object, field_name: str) -> tuple[int, int]:
    if not isinstance(value, tuple) or len(value) != 2:
        raise ValueError(f"{field_name} must be a (width, height) tuple")
    width, height = value
    if (
        isinstance(width, bool)
        or not isinstance(width, int)
        or width <= 0
        or isinstance(height, bool)
        or not isinstance(height, int)
        or height <= 0
    ):
        raise ValueError(f"{field_name} dimensions must be positive integers")
    return width, height


def _exif_orientation(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value not in range(1, 9):
        raise ValueError("EXIF orientation must be an integer from 1 through 8")
    return value


def experimental_oriented_size_v0(
    encoded_size_px: tuple[int, int],
    exif_orientation: int,
) -> tuple[int, int]:
    """Return the logical size after applying EXIF orientation exactly once."""

    width, height = _positive_size(encoded_size_px, "encoded_size_px")
    orientation = _exif_orientation(exif_orientation)
    return (height, width) if orientation in {5, 6, 7, 8} else (width, height)


def experimental_encoded_to_oriented_boundary_point_v0(
    point: tuple[float, float],
    *,
    encoded_size_px: tuple[int, int],
    exif_orientation: int,
) -> tuple[float, float]:
    """Map a point in encoded pixel-boundary space into oriented boundary space.

    Coordinates use continuous pixel boundaries (``0..width``, ``0..height``),
    which avoids off-by-one assumptions tied to integer pixel-centre indexing.
    This function is a test oracle, not a persisted transform contract.
    """

    width, height = _positive_size(encoded_size_px, "encoded_size_px")
    orientation = _exif_orientation(exif_orientation)
    if not isinstance(point, tuple) or len(point) != 2:
        raise ValueError("point must be an (x, y) tuple")
    x, y = point
    if (
        isinstance(x, bool)
        or not isinstance(x, (int, float))
        or not math.isfinite(float(x))
        or isinstance(y, bool)
        or not isinstance(y, (int, float))
        or not math.isfinite(float(y))
    ):
        raise ValueError("point coordinates must be finite numbers")
    x = float(x)
    y = float(y)
    if not 0.0 <= x <= width or not 0.0 <= y <= height:
        raise ValueError("point must be inside encoded pixel-boundary space")

    transforms = {
        1: (x, y),
        2: (width - x, y),
        3: (width - x, height - y),
        4: (x, height - y),
        5: (y, x),
        6: (height - y, x),
        7: (height - y, width - x),
        8: (y, width - x),
    }
    return transforms[orientation]


@dataclass(frozen=True, slots=True)
class ExperimentalDecodePolicyV0:
    """Explicit decode choices for the design probe; never a hidden default."""

    orientation: ExperimentalOrientationPolicyV0
    color: ExperimentalColorPolicyV0
    alpha: ExperimentalAlphaPolicyV0
    frames: ExperimentalFramePolicyV0
    max_decoded_pixels: int
    composite_background_srgb8: tuple[int, int, int] | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "orientation", ExperimentalOrientationPolicyV0(self.orientation))
        object.__setattr__(self, "color", ExperimentalColorPolicyV0(self.color))
        object.__setattr__(self, "alpha", ExperimentalAlphaPolicyV0(self.alpha))
        object.__setattr__(self, "frames", ExperimentalFramePolicyV0(self.frames))
        if (
            isinstance(self.max_decoded_pixels, bool)
            or not isinstance(self.max_decoded_pixels, int)
            or self.max_decoded_pixels <= 0
        ):
            raise ValueError("max_decoded_pixels must be a positive integer")
        background = self.composite_background_srgb8
        if self.alpha is ExperimentalAlphaPolicyV0.COMPOSITE_TO_SRGB8:
            if (
                not isinstance(background, tuple)
                or len(background) != 3
                or any(
                    isinstance(channel, bool)
                    or not isinstance(channel, int)
                    or not 0 <= channel <= 255
                    for channel in background
                )
            ):
                raise ValueError(
                    "composite alpha policy requires an explicit 8-bit sRGB background"
                )
        elif background is not None:
            raise ValueError("preserved alpha must not define a composite background")


@dataclass(frozen=True, slots=True)
class ExperimentalDecodedPixelEvidenceV0:
    """Non-persistable evidence returned by an experimental decoder adapter.

    ``normalized_pixel_sha256`` covers tightly packed, top-to-bottom row-major
    logical pixels with no row padding.  The channel order is given by
    ``pixel_layout``.  This definition exists only to make cross-decoder parity
    testable during the spike.
    """

    policy: ExperimentalDecodePolicyV0
    source_content_sha256: str
    source_size_bytes: int
    encoded_size_px: tuple[int, int]
    logical_size_px: tuple[int, int]
    observed_exif_orientation: int
    observed_frame_count: int
    pixel_layout: ExperimentalPixelLayoutV0
    normalized_pixel_sha256: str
    decoder_ref: str
    decoder_version: str

    def __post_init__(self) -> None:
        if not isinstance(self.policy, ExperimentalDecodePolicyV0):
            raise TypeError("policy must be ExperimentalDecodePolicyV0")
        validate_sha256_digest(self.source_content_sha256)
        validate_sha256_digest(self.normalized_pixel_sha256)
        if (
            isinstance(self.source_size_bytes, bool)
            or not isinstance(self.source_size_bytes, int)
            or self.source_size_bytes <= 0
        ):
            raise ValueError("source_size_bytes must be a positive integer")
        encoded_size = _positive_size(self.encoded_size_px, "encoded_size_px")
        logical_size = _positive_size(self.logical_size_px, "logical_size_px")
        orientation = _exif_orientation(self.observed_exif_orientation)
        if logical_size != experimental_oriented_size_v0(encoded_size, orientation):
            raise ValueError("logical_size_px does not match EXIF-oriented source size")
        if logical_size[0] * logical_size[1] > self.policy.max_decoded_pixels:
            raise ValueError("decoded pixels exceed policy limit")
        if (
            isinstance(self.observed_frame_count, bool)
            or not isinstance(self.observed_frame_count, int)
            or self.observed_frame_count != 1
        ):
            raise ValueError("experimental v0 rejects multi-frame media")
        layout = ExperimentalPixelLayoutV0(self.pixel_layout)
        object.__setattr__(self, "pixel_layout", layout)
        if (
            self.policy.alpha is ExperimentalAlphaPolicyV0.PRESERVE_STRAIGHT_RGBA8
            and layout is not ExperimentalPixelLayoutV0.RGBA8_STRAIGHT
        ):
            raise ValueError("preserved alpha requires rgba8_straight evidence")
        if (
            self.policy.alpha is ExperimentalAlphaPolicyV0.COMPOSITE_TO_SRGB8
            and layout is not ExperimentalPixelLayoutV0.RGB8
        ):
            raise ValueError("composited alpha requires rgb8 evidence")
        for value, field_name in (
            (self.decoder_ref, "decoder_ref"),
            (self.decoder_version, "decoder_version"),
        ):
            if type(value) is not str or not value.strip() or len(value) > 160:
                raise ValueError(f"{field_name} must be a non-empty bounded string")


@runtime_checkable
class ExperimentalDecodedPixelEvidenceProviderPortV0(Protocol):
    """Adapter seam for parity spikes; it grants no artifact write authority."""

    def inspect_decoded_pixels(
        self,
        source_path: str | PathLike[str],
        *,
        policy: ExperimentalDecodePolicyV0,
    ) -> ExperimentalDecodedPixelEvidenceV0: ...


__all__ = [
    "EXPERIMENTAL_API_STATUS",
    "ExperimentalAlphaPolicyV0",
    "ExperimentalColorPolicyV0",
    "ExperimentalDecodePolicyV0",
    "ExperimentalDecodedPixelEvidenceProviderPortV0",
    "ExperimentalDecodedPixelEvidenceV0",
    "ExperimentalFramePolicyV0",
    "ExperimentalOrientationPolicyV0",
    "ExperimentalPixelLayoutV0",
    "experimental_encoded_to_oriented_boundary_point_v0",
    "experimental_oriented_size_v0",
]
