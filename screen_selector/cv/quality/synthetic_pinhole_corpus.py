"""Concrete generated-only pinhole corpus for monocular VO quality."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
from typing import Any, Mapping

from .corpus import (
    CVQualityCorpusCase,
    CVQualityCorpusManifest,
    CVQualityCorpusPrivacyClass,
)
from .synthetic_corpus import (
    CVQualitySyntheticCorpusSource,
    CVQualitySyntheticReviewState,
)


SYNTHETIC_PINHOLE_OWNER_REF = (
    "owner.screen_selector.cv.quality.synthetic.v1"
)
SYNTHETIC_PINHOLE_SOURCE_REF = (
    "source.synthetic.pinhole_point_sprites.v1"
)
SYNTHETIC_PINHOLE_GENERATOR_REF = (
    "tests.cv_fixtures.pinhole_sequences.v1"
)
SYNTHETIC_PINHOLE_DATASET_REVISION_REF = (
    "dataset.synthetic.pinhole_point_sprites.v1"
)
SYNTHETIC_PINHOLE_CORPUS_MANIFEST_ARTIFACT_REF = "corpus.json"
SYNTHETIC_PINHOLE_ANNOTATION_GUIDE_REF = (
    "guide.synthetic.pinhole_point_sprites.v1"
)
SYNTHETIC_PINHOLE_ANNOTATION_REVIEW_REF = (
    "review.synthetic.pinhole_point_sprites.generated.v1"
)
SYNTHETIC_PINHOLE_ANNOTATION_REVISION_REF = (
    "annotations.synthetic.pinhole_point_sprites.generated.v1"
)
SYNTHETIC_PINHOLE_HOLDOUT_POLICY_REF = (
    "holdout.synthetic.pinhole_point_sprites.immutable.v1"
)
SYNTHETIC_PINHOLE_SEED_SET_REF = (
    "seedset.synthetic.pinhole_point_sprites.v1"
)
SYNTHETIC_PINHOLE_LICENSE_REF = "license.synthetic.generated.public.v1"
SYNTHETIC_PINHOLE_CALIBRATION_REF = (
    "inline_calibration_sha256:"
    "f7e89342e91c706f1e20f9fbf8e3c9c"
    "fd383d198bd2ef7e08e075292cd9cd283"
)


def _canonical_bytes(value: Mapping[str, Any]) -> bytes:
    return json.dumps(
        dict(value),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def _digest_bytes(value: bytes) -> str:
    return "sha256:" + hashlib.sha256(bytes(value)).hexdigest()


@dataclass(frozen=True, slots=True)
class CVQualitySyntheticPinholeCaseSpec:
    case_ref: str
    seed: int
    fixture_kind: str
    size: tuple[int, int]
    fx: float
    fy: float
    cx: float
    cy: float
    yaw_deg: float
    tx: float
    ty: float
    tz: float
    depth_min: float = 3.5
    depth_max: float = 12.0
    sprite_spacing: int = 18
    sprite_size: int = 11

    def __post_init__(self) -> None:
        for name in ("case_ref", "fixture_kind"):
            normalized = str(getattr(self, name) or "").strip()
            if not normalized:
                raise ValueError(f"{name} is required.")
            object.__setattr__(self, name, normalized)
        if isinstance(self.seed, bool) or not isinstance(self.seed, int):
            raise TypeError("seed must be an integer.")
        if self.seed < 0:
            raise ValueError("seed must be non-negative.")
        if (
            len(tuple(self.size)) != 2
            or any(
                isinstance(item, bool) or not isinstance(item, int)
                for item in tuple(self.size)
            )
            or any(int(item) <= 0 for item in tuple(self.size))
        ):
            raise ValueError("size must contain two positive integers.")
        object.__setattr__(
            self,
            "size",
            (int(self.size[0]), int(self.size[1])),
        )
        for name in (
            "fx",
            "fy",
            "cx",
            "cy",
            "yaw_deg",
            "tx",
            "ty",
            "tz",
            "depth_min",
            "depth_max",
        ):
            value = float(getattr(self, name))
            if not math.isfinite(value):
                raise ValueError(f"{name} must be finite.")
            object.__setattr__(self, name, value)
        if self.fx <= 0.0 or self.fy <= 0.0:
            raise ValueError("fx/fy must be positive.")
        if not (
            0.0 <= self.cx < self.size[0]
            and 0.0 <= self.cy < self.size[1]
        ):
            raise ValueError("cx/cy must lie inside the image.")
        if self.depth_min <= 0.0 or self.depth_max <= self.depth_min:
            raise ValueError("depth bounds are invalid.")
        if math.sqrt(self.tx**2 + self.ty**2 + self.tz**2) <= 1e-12:
            raise ValueError("translation must be non-zero.")
        for name in ("sprite_spacing", "sprite_size"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int):
                raise TypeError(f"{name} must be an integer.")
        if self.sprite_spacing < 12:
            raise ValueError("sprite_spacing must be at least 12.")
        if self.sprite_size < 5 or self.sprite_size % 2 == 0:
            raise ValueError("sprite_size must be an odd integer >= 5.")

    def source_payload(self) -> dict[str, Any]:
        return {
            "json_role": (
                "screph_cv_quality_synthetic_pinhole_source_case"
            ),
            "schema_version": 1,
            "case_ref": self.case_ref,
            "generator_ref": SYNTHETIC_PINHOLE_GENERATOR_REF,
            "fixture_kind": self.fixture_kind,
            "seed": self.seed,
            "size": list(self.size),
            "fx": self.fx,
            "fy": self.fy,
            "cx": self.cx,
            "cy": self.cy,
            "yaw_deg": self.yaw_deg,
            "tx": self.tx,
            "ty": self.ty,
            "tz": self.tz,
            "depth_min": self.depth_min,
            "depth_max": self.depth_max,
            "sprite_spacing": self.sprite_spacing,
            "sprite_size": self.sprite_size,
        }

    def ground_truth_payload(self) -> dict[str, Any]:
        return {
            "json_role": (
                "screph_cv_quality_synthetic_pinhole_ground_truth"
            ),
            "schema_version": 1,
            "case_ref": self.case_ref,
            "annotation_revision_ref": (
                SYNTHETIC_PINHOLE_ANNOTATION_REVISION_REF
            ),
            "generator_ref": SYNTHETIC_PINHOLE_GENERATOR_REF,
            "pose_kind": "camera_pose_se3",
            "direction": "current_camera_to_origin_camera",
            "source_space": "camera_frame",
            "target_space": "vo_origin_frame",
            "translation_unit": "unit_step",
            "rotation_unit": "rad",
            "scale_status": "unit_step_unscaled",
            "frame_convention": (
                "current_camera_to_segment_origin_camera"
            ),
            "calibration_ref": SYNTHETIC_PINHOLE_CALIBRATION_REF,
            "current_from_origin_yaw_deg": self.yaw_deg,
            "current_from_origin_translation": [
                self.tx,
                self.ty,
                self.tz,
            ],
        }


def synthetic_pinhole_source_artifact_bytes(
    spec: CVQualitySyntheticPinholeCaseSpec,
) -> bytes:
    if not isinstance(spec, CVQualitySyntheticPinholeCaseSpec):
        raise TypeError("spec must be a typed pinhole case spec.")
    return _canonical_bytes(spec.source_payload()) + b"\n"


def synthetic_pinhole_ground_truth_artifact_bytes(
    spec: CVQualitySyntheticPinholeCaseSpec,
) -> bytes:
    if not isinstance(spec, CVQualitySyntheticPinholeCaseSpec):
        raise TypeError("spec must be a typed pinhole case spec.")
    return _canonical_bytes(spec.ground_truth_payload()) + b"\n"


_SYNTHETIC_PINHOLE_CASES = (
    CVQualitySyntheticPinholeCaseSpec(
        "pinhole-golden-forward-40401",
        40_401,
        "golden",
        (320, 240),
        280.0,
        280.0,
        160.0,
        120.0,
        0.0,
        0.2,
        0.01,
        0.02,
    ),
    CVQualitySyntheticPinholeCaseSpec(
        "pinhole-golden-yaw-40402",
        40_402,
        "golden",
        (320, 240),
        280.0,
        280.0,
        160.0,
        120.0,
        0.3,
        0.3,
        0.01,
        0.02,
    ),
    CVQualitySyntheticPinholeCaseSpec(
        "pinhole-representative-yaw-40403",
        40_403,
        "representative",
        (320, 240),
        280.0,
        280.0,
        160.0,
        120.0,
        0.5,
        0.4,
        0.01,
        0.02,
    ),
    CVQualitySyntheticPinholeCaseSpec(
        "pinhole-representative-negative-yaw-40404",
        40_404,
        "representative",
        (320, 240),
        280.0,
        280.0,
        160.0,
        120.0,
        -0.4,
        0.25,
        0.01,
        0.02,
    ),
    CVQualitySyntheticPinholeCaseSpec(
        "pinhole-holdout-yaw-40405",
        40_405,
        "holdout",
        (320, 240),
        280.0,
        280.0,
        160.0,
        120.0,
        1.0,
        0.5,
        0.01,
        0.02,
    ),
    CVQualitySyntheticPinholeCaseSpec(
        "pinhole-holdout-negative-yaw-40406",
        40_406,
        "holdout",
        (320, 240),
        280.0,
        280.0,
        160.0,
        120.0,
        -0.8,
        0.6,
        0.01,
        0.02,
    ),
)


def synthetic_pinhole_case_specs(
) -> tuple[CVQualitySyntheticPinholeCaseSpec, ...]:
    return _SYNTHETIC_PINHOLE_CASES


def _build_pinhole_manifest() -> CVQualityCorpusManifest:
    cases = []
    for spec in _SYNTHETIC_PINHOLE_CASES:
        source_ref = f"cases/{spec.case_ref}/source.json"
        ground_truth_ref = (
            f"cases/{spec.case_ref}/ground_truth.json"
        )
        cases.append(
            CVQualityCorpusCase(
                case_ref=spec.case_ref,
                source_artifact_ref=source_ref,
                source_digest=_digest_bytes(
                    synthetic_pinhole_source_artifact_bytes(spec)
                ),
                ground_truth_artifact_ref=ground_truth_ref,
                ground_truth_digest=_digest_bytes(
                    synthetic_pinhole_ground_truth_artifact_bytes(spec)
                ),
                slice_refs=(
                    f"{SYNTHETIC_PINHOLE_DATASET_REVISION_REF}/"
                    f"{spec.fixture_kind}",
                    f"{SYNTHETIC_PINHOLE_DATASET_REVISION_REF}/"
                    "pinhole_point_sprites",
                ),
                annotation_revision_ref=(
                    SYNTHETIC_PINHOLE_ANNOTATION_REVISION_REF
                ),
            )
        )
    return CVQualityCorpusManifest(
        dataset_revision_ref=SYNTHETIC_PINHOLE_DATASET_REVISION_REF,
        annotation_guide_ref=SYNTHETIC_PINHOLE_ANNOTATION_GUIDE_REF,
        license_refs=(SYNTHETIC_PINHOLE_LICENSE_REF,),
        privacy_classification=CVQualityCorpusPrivacyClass.PUBLIC,
        cases=tuple(cases),
    )


def build_synthetic_pinhole_corpus_source(
) -> CVQualitySyntheticCorpusSource:
    specs = synthetic_pinhole_case_specs()
    return CVQualitySyntheticCorpusSource(
        source_ref=SYNTHETIC_PINHOLE_SOURCE_REF,
        owner_ref=SYNTHETIC_PINHOLE_OWNER_REF,
        generator_ref=SYNTHETIC_PINHOLE_GENERATOR_REF,
        corpus_manifest_artifact_ref=(
            SYNTHETIC_PINHOLE_CORPUS_MANIFEST_ARTIFACT_REF
        ),
        annotation_review_ref=(
            SYNTHETIC_PINHOLE_ANNOTATION_REVIEW_REF
        ),
        holdout_policy_ref=SYNTHETIC_PINHOLE_HOLDOUT_POLICY_REF,
        seed_set_ref=SYNTHETIC_PINHOLE_SEED_SET_REF,
        seed_values=tuple(spec.seed for spec in specs),
        golden_case_refs=tuple(
            spec.case_ref
            for spec in specs
            if spec.fixture_kind == "golden"
        ),
        representative_case_refs=tuple(
            spec.case_ref
            for spec in specs
            if spec.fixture_kind == "representative"
        ),
        holdout_case_refs=tuple(
            spec.case_ref
            for spec in specs
            if spec.fixture_kind == "holdout"
        ),
        review_state=CVQualitySyntheticReviewState.VERIFIED,
        manifest=_build_pinhole_manifest(),
    )


__all__ = [
    "CVQualitySyntheticPinholeCaseSpec",
    "SYNTHETIC_PINHOLE_ANNOTATION_GUIDE_REF",
    "SYNTHETIC_PINHOLE_ANNOTATION_REVISION_REF",
    "SYNTHETIC_PINHOLE_CALIBRATION_REF",
    "SYNTHETIC_PINHOLE_CORPUS_MANIFEST_ARTIFACT_REF",
    "SYNTHETIC_PINHOLE_DATASET_REVISION_REF",
    "SYNTHETIC_PINHOLE_GENERATOR_REF",
    "SYNTHETIC_PINHOLE_OWNER_REF",
    "SYNTHETIC_PINHOLE_SOURCE_REF",
    "build_synthetic_pinhole_corpus_source",
    "synthetic_pinhole_case_specs",
    "synthetic_pinhole_ground_truth_artifact_bytes",
    "synthetic_pinhole_source_artifact_bytes",
]
