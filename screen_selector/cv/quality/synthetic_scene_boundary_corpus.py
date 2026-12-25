"""Generated-only hard-cut corpus for native scene-boundary quality."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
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


SYNTHETIC_SCENE_BOUNDARY_OWNER_REF = (
    "owner.screen_selector.cv.quality.synthetic.v1"
)
SYNTHETIC_SCENE_BOUNDARY_SOURCE_REF = (
    "source.synthetic.scene_boundary_hard_cuts.v1"
)
SYNTHETIC_SCENE_BOUNDARY_GENERATOR_REF = (
    "tests.cv_fixtures.scene_boundary_sequences.v1"
)
SYNTHETIC_SCENE_BOUNDARY_DATASET_REVISION_REF = (
    "dataset.synthetic.scene_boundary_hard_cuts.v1"
)
SYNTHETIC_SCENE_BOUNDARY_CORPUS_MANIFEST_ARTIFACT_REF = "corpus.json"
SYNTHETIC_SCENE_BOUNDARY_ANNOTATION_GUIDE_REF = (
    "guide.synthetic.scene_boundary_hard_cuts.v1"
)
SYNTHETIC_SCENE_BOUNDARY_ANNOTATION_REVIEW_REF = (
    "review.synthetic.scene_boundary_hard_cuts.generated.v1"
)
SYNTHETIC_SCENE_BOUNDARY_ANNOTATION_REVISION_REF = (
    "annotations.synthetic.scene_boundary_hard_cuts.generated.v1"
)
SYNTHETIC_SCENE_BOUNDARY_HOLDOUT_POLICY_REF = (
    "holdout.synthetic.scene_boundary_hard_cuts.immutable.v1"
)
SYNTHETIC_SCENE_BOUNDARY_SEED_SET_REF = (
    "seedset.synthetic.scene_boundary_hard_cuts.v1"
)
SYNTHETIC_SCENE_BOUNDARY_LICENSE_REF = (
    "license.synthetic.generated.public.v1"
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
class CVQualitySyntheticSceneBoundaryCaseSpec:
    case_ref: str
    seed: int
    fixture_kind: str
    size: tuple[int, int]
    segment_lengths: tuple[int, ...]
    scene_levels: tuple[int, ...]
    texture_strength: int

    def __post_init__(self) -> None:
        case_ref = str(self.case_ref or "").strip()
        fixture_kind = str(self.fixture_kind or "").strip()
        if not case_ref:
            raise ValueError("case_ref is required.")
        if fixture_kind not in {"golden", "representative", "holdout"}:
            raise ValueError("fixture_kind is invalid.")
        object.__setattr__(self, "case_ref", case_ref)
        object.__setattr__(self, "fixture_kind", fixture_kind)
        if isinstance(self.seed, bool) or not isinstance(self.seed, int):
            raise TypeError("seed must be an integer.")
        if self.seed < 0:
            raise ValueError("seed must be non-negative.")
        size = tuple(self.size)
        if (
            len(size) != 2
            or any(
                isinstance(value, bool) or not isinstance(value, int)
                for value in size
            )
            or size[0] < 32
            or size[1] < 24
        ):
            raise ValueError("size must contain two sufficiently large ints.")
        object.__setattr__(self, "size", (int(size[0]), int(size[1])))
        lengths = tuple(self.segment_lengths)
        levels = tuple(self.scene_levels)
        if len(lengths) < 2 or len(lengths) != len(levels):
            raise ValueError(
                "segment_lengths and scene_levels need the same 2+ length."
            )
        if any(
            isinstance(value, bool)
            or not isinstance(value, int)
            or value < 2
            for value in lengths
        ):
            raise ValueError("segment lengths must be integers >= 2.")
        if any(
            isinstance(value, bool)
            or not isinstance(value, int)
            or not 0 <= value <= 255
            for value in levels
        ):
            raise ValueError("scene levels must be integers inside 0..255.")
        if any(
            abs(left - right) < 32
            for left, right in zip(levels, levels[1:])
        ):
            raise ValueError("adjacent hard cuts need at least 32 luma steps.")
        object.__setattr__(self, "segment_lengths", lengths)
        object.__setattr__(self, "scene_levels", levels)
        if (
            isinstance(self.texture_strength, bool)
            or not isinstance(self.texture_strength, int)
            or not 0 <= self.texture_strength <= 64
        ):
            raise ValueError(
                "texture_strength must be an integer inside 0..64."
            )

    @property
    def boundary_frames(self) -> tuple[int, ...]:
        return tuple(
            sum(self.segment_lengths[:index])
            for index in range(1, len(self.segment_lengths))
        )

    @property
    def frame_count(self) -> int:
        return sum(self.segment_lengths)

    def source_payload(self) -> dict[str, Any]:
        return {
            "json_role": (
                "screph_cv_quality_synthetic_scene_boundary_source_case"
            ),
            "schema_version": 1,
            "case_ref": self.case_ref,
            "generator_ref": SYNTHETIC_SCENE_BOUNDARY_GENERATOR_REF,
            "fixture_kind": self.fixture_kind,
            "seed": self.seed,
            "size": list(self.size),
            "segment_lengths": list(self.segment_lengths),
            "scene_levels": list(self.scene_levels),
            "texture_strength": self.texture_strength,
        }

    def ground_truth_payload(self) -> dict[str, Any]:
        return {
            "json_role": (
                "screph_cv_quality_synthetic_scene_boundary_ground_truth"
            ),
            "schema_version": 1,
            "case_ref": self.case_ref,
            "annotation_revision_ref": (
                SYNTHETIC_SCENE_BOUNDARY_ANNOTATION_REVISION_REF
            ),
            "generator_ref": SYNTHETIC_SCENE_BOUNDARY_GENERATOR_REF,
            "event_kind": "hard_cut",
            "clock_domain": "timeline_frame",
            "frame_convention": "first_frame_of_new_scene",
            "evaluated_frame_count": self.frame_count,
            "boundary_frames": list(self.boundary_frames),
        }


def synthetic_scene_boundary_source_artifact_bytes(
    spec: CVQualitySyntheticSceneBoundaryCaseSpec,
) -> bytes:
    if not isinstance(spec, CVQualitySyntheticSceneBoundaryCaseSpec):
        raise TypeError("spec must be a typed scene-boundary case spec.")
    return _canonical_bytes(spec.source_payload()) + b"\n"


def synthetic_scene_boundary_ground_truth_artifact_bytes(
    spec: CVQualitySyntheticSceneBoundaryCaseSpec,
) -> bytes:
    if not isinstance(spec, CVQualitySyntheticSceneBoundaryCaseSpec):
        raise TypeError("spec must be a typed scene-boundary case spec.")
    return _canonical_bytes(spec.ground_truth_payload()) + b"\n"


_SYNTHETIC_SCENE_BOUNDARY_CASES = (
    CVQualitySyntheticSceneBoundaryCaseSpec(
        "scene-golden-single-cut-40501",
        40_501,
        "golden",
        (96, 64),
        (4, 4),
        (20, 235),
        0,
    ),
    CVQualitySyntheticSceneBoundaryCaseSpec(
        "scene-golden-two-cuts-40502",
        40_502,
        "golden",
        (96, 64),
        (3, 4, 3),
        (25, 230, 45),
        0,
    ),
    CVQualitySyntheticSceneBoundaryCaseSpec(
        "scene-representative-textured-cut-40503",
        40_503,
        "representative",
        (128, 72),
        (5, 6),
        (35, 190),
        18,
    ),
    CVQualitySyntheticSceneBoundaryCaseSpec(
        "scene-representative-textured-two-cuts-40504",
        40_504,
        "representative",
        (128, 72),
        (4, 5, 4),
        (210, 55, 180),
        24,
    ),
    CVQualitySyntheticSceneBoundaryCaseSpec(
        "scene-holdout-textured-cut-40505",
        40_505,
        "holdout",
        (128, 80),
        (6, 5),
        (30, 170),
        30,
    ),
    CVQualitySyntheticSceneBoundaryCaseSpec(
        "scene-holdout-textured-two-cuts-40506",
        40_506,
        "holdout",
        (128, 80),
        (5, 4, 5),
        (200, 60, 220),
        20,
    ),
)


def synthetic_scene_boundary_case_specs(
) -> tuple[CVQualitySyntheticSceneBoundaryCaseSpec, ...]:
    return _SYNTHETIC_SCENE_BOUNDARY_CASES


def _build_scene_boundary_manifest() -> CVQualityCorpusManifest:
    cases = []
    for spec in _SYNTHETIC_SCENE_BOUNDARY_CASES:
        source_ref = f"cases/{spec.case_ref}/source.json"
        ground_truth_ref = (
            f"cases/{spec.case_ref}/ground_truth.json"
        )
        cases.append(
            CVQualityCorpusCase(
                case_ref=spec.case_ref,
                source_artifact_ref=source_ref,
                source_digest=_digest_bytes(
                    synthetic_scene_boundary_source_artifact_bytes(spec)
                ),
                ground_truth_artifact_ref=ground_truth_ref,
                ground_truth_digest=_digest_bytes(
                    synthetic_scene_boundary_ground_truth_artifact_bytes(
                        spec
                    )
                ),
                slice_refs=(
                    f"{SYNTHETIC_SCENE_BOUNDARY_DATASET_REVISION_REF}/"
                    f"{spec.fixture_kind}",
                    f"{SYNTHETIC_SCENE_BOUNDARY_DATASET_REVISION_REF}/"
                    "hard_cut",
                ),
                annotation_revision_ref=(
                    SYNTHETIC_SCENE_BOUNDARY_ANNOTATION_REVISION_REF
                ),
            )
        )
    return CVQualityCorpusManifest(
        dataset_revision_ref=(
            SYNTHETIC_SCENE_BOUNDARY_DATASET_REVISION_REF
        ),
        annotation_guide_ref=(
            SYNTHETIC_SCENE_BOUNDARY_ANNOTATION_GUIDE_REF
        ),
        license_refs=(SYNTHETIC_SCENE_BOUNDARY_LICENSE_REF,),
        privacy_classification=CVQualityCorpusPrivacyClass.PUBLIC,
        cases=tuple(cases),
    )


def build_synthetic_scene_boundary_corpus_source(
) -> CVQualitySyntheticCorpusSource:
    specs = synthetic_scene_boundary_case_specs()
    return CVQualitySyntheticCorpusSource(
        source_ref=SYNTHETIC_SCENE_BOUNDARY_SOURCE_REF,
        owner_ref=SYNTHETIC_SCENE_BOUNDARY_OWNER_REF,
        generator_ref=SYNTHETIC_SCENE_BOUNDARY_GENERATOR_REF,
        corpus_manifest_artifact_ref=(
            SYNTHETIC_SCENE_BOUNDARY_CORPUS_MANIFEST_ARTIFACT_REF
        ),
        annotation_review_ref=(
            SYNTHETIC_SCENE_BOUNDARY_ANNOTATION_REVIEW_REF
        ),
        holdout_policy_ref=(
            SYNTHETIC_SCENE_BOUNDARY_HOLDOUT_POLICY_REF
        ),
        seed_set_ref=SYNTHETIC_SCENE_BOUNDARY_SEED_SET_REF,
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
        manifest=_build_scene_boundary_manifest(),
    )


__all__ = [
    "CVQualitySyntheticSceneBoundaryCaseSpec",
    "SYNTHETIC_SCENE_BOUNDARY_ANNOTATION_GUIDE_REF",
    "SYNTHETIC_SCENE_BOUNDARY_ANNOTATION_REVISION_REF",
    "SYNTHETIC_SCENE_BOUNDARY_CORPUS_MANIFEST_ARTIFACT_REF",
    "SYNTHETIC_SCENE_BOUNDARY_DATASET_REVISION_REF",
    "SYNTHETIC_SCENE_BOUNDARY_GENERATOR_REF",
    "SYNTHETIC_SCENE_BOUNDARY_OWNER_REF",
    "SYNTHETIC_SCENE_BOUNDARY_SOURCE_REF",
    "build_synthetic_scene_boundary_corpus_source",
    "synthetic_scene_boundary_case_specs",
    "synthetic_scene_boundary_ground_truth_artifact_bytes",
    "synthetic_scene_boundary_source_artifact_bytes",
]
