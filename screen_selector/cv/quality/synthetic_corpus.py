"""Owner-bound deterministic synthetic corpus source for Plan 40B.

This module describes one checked-in, generated-only corpus.  It deliberately
does not run OpenCV, materialize images, own a store, or register an evaluator.
The existing benchmark runner can consume its nested
``CVQualityCorpusManifest`` once a later 40C task supplies an evaluator.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import hashlib
import json
from pathlib import Path
import re
from typing import Any, Mapping

from .corpus import (
    CVQualityCorpusCase,
    CVQualityCorpusManifest,
    CVQualityCorpusPrivacyClass,
)


CV_QUALITY_SYNTHETIC_SCHEMA_VERSION = 1
CV_QUALITY_SYNTHETIC_JSON_ROLE = "screph_cv_quality_synthetic_source"
CV_QUALITY_SYNTHETIC_MAX_BYTES = 1024 * 1024

SYNTHETIC_AFFINE_OWNER_REF = (
    "owner.screen_selector.cv.quality.synthetic.v1"
)
SYNTHETIC_AFFINE_SOURCE_REF = "source.synthetic.affine_sequences.v1"
SYNTHETIC_AFFINE_CORPUS_MANIFEST_ARTIFACT_REF = "corpus.json"
SYNTHETIC_AFFINE_GENERATOR_REF = (
    "tests.cv_fixtures.affine_sequences.v1"
)
SYNTHETIC_AFFINE_DATASET_REVISION_REF = (
    "dataset.synthetic.affine_sequences.v1"
)
SYNTHETIC_AFFINE_ANNOTATION_GUIDE_REF = (
    "guide.synthetic.affine_sequences.v1"
)
SYNTHETIC_AFFINE_ANNOTATION_REVIEW_REF = (
    "review.synthetic.affine.generated.v1"
)
SYNTHETIC_AFFINE_HOLDOUT_POLICY_REF = (
    "holdout.synthetic.affine.immutable.v1"
)
SYNTHETIC_AFFINE_SEED_SET_REF = "seedset.synthetic.affine.v1"
SYNTHETIC_AFFINE_ANNOTATION_REVISION_REF = (
    "annotations.synthetic.affine.generated.v1"
)
SYNTHETIC_AFFINE_LICENSE_REF = "license.synthetic.generated.public.v1"

_SYNTHETIC_REF_RE = re.compile(r"cvqsrc:sha256:[0-9a-f]{64}\Z")


class CVQualitySyntheticReviewState(str, Enum):
    """Review state for generated annotations, not algorithm qualification."""

    VERIFIED = "synthetic_verified"


def _text(value: object, field_name: str, *, max_length: int = 1024) -> str:
    normalized = str(value or "").strip()
    if not normalized:
        raise ValueError(f"{field_name} is required.")
    if len(normalized) > max_length:
        raise ValueError(f"{field_name} exceeds its bounded contract.")
    return normalized


def _refs(
    values: object,
    field_name: str,
    *,
    max_items: int = 4096,
) -> tuple[str, ...]:
    if isinstance(values, (str, bytes)):
        raise TypeError(f"{field_name} must be a sequence.")
    normalized = tuple(
        dict.fromkeys(
            _text(item, f"{field_name} item")
            for item in tuple(values or ())
        )
    )
    if not normalized:
        raise ValueError(f"{field_name} must not be empty.")
    if len(normalized) > max_items:
        raise ValueError(f"{field_name} exceeds its bounded contract.")
    return normalized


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
class CVQualitySyntheticCaseSpec:
    """Deterministic recipe mirrored by ``tests/cv_fixtures/affine_sequences``."""

    case_ref: str
    seed: int
    fixture_kind: str
    model: str
    size: tuple[int, int]
    tx: float
    ty: float
    angle_deg: float = 0.0
    scale: float = 1.0
    shear_x: float = 0.0

    def __post_init__(self) -> None:
        object.__setattr__(self, "case_ref", _text(self.case_ref, "case_ref"))
        object.__setattr__(
            self,
            "fixture_kind",
            _text(self.fixture_kind, "fixture_kind"),
        )
        object.__setattr__(self, "model", _text(self.model, "model"))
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
            or any(item <= 0 for item in tuple(self.size))
        ):
            raise ValueError("size must contain two positive integers.")
        object.__setattr__(
            self,
            "size",
            (int(self.size[0]), int(self.size[1])),
        )
        for name in ("tx", "ty", "angle_deg", "scale", "shear_x"):
            value = float(getattr(self, name))
            if value != value or value in (float("inf"), float("-inf")):
                raise ValueError(f"{name} must be finite.")
            object.__setattr__(self, name, value)
        if self.scale <= 0.0:
            raise ValueError("scale must be positive.")

    def source_payload(self) -> dict[str, Any]:
        return {
            "json_role": "screph_cv_quality_synthetic_source_case",
            "schema_version": 1,
            "case_ref": self.case_ref,
            "generator_ref": SYNTHETIC_AFFINE_GENERATOR_REF,
            "fixture_kind": self.fixture_kind,
            "seed": self.seed,
            "size": list(self.size),
            "model": self.model,
            "tx": self.tx,
            "ty": self.ty,
            "angle_deg": self.angle_deg,
            "scale": self.scale,
            "shear_x": self.shear_x,
        }

    def ground_truth_payload(self) -> dict[str, Any]:
        return {
            "json_role": "screph_cv_quality_synthetic_ground_truth",
            "schema_version": 1,
            "case_ref": self.case_ref,
            "annotation_revision_ref": SYNTHETIC_AFFINE_ANNOTATION_REVISION_REF,
            "generator_ref": SYNTHETIC_AFFINE_GENERATOR_REF,
            "transform_model": self.model,
            "tx": self.tx,
            "ty": self.ty,
            "angle_deg": self.angle_deg,
            "scale": self.scale,
            "shear_x": self.shear_x,
            "valid_overlap_policy_ref": (
                "overlap.affine.warp_nonzero.v1"
            ),
        }


def synthetic_affine_source_artifact_bytes(
    spec: CVQualitySyntheticCaseSpec,
) -> bytes:
    if not isinstance(spec, CVQualitySyntheticCaseSpec):
        raise TypeError("spec must be a typed synthetic case spec.")
    return _canonical_bytes(spec.source_payload()) + b"\n"


def synthetic_affine_ground_truth_artifact_bytes(
    spec: CVQualitySyntheticCaseSpec,
) -> bytes:
    if not isinstance(spec, CVQualitySyntheticCaseSpec):
        raise TypeError("spec must be a typed synthetic case spec.")
    return _canonical_bytes(spec.ground_truth_payload()) + b"\n"


_SYNTHETIC_CASES: tuple[CVQualitySyntheticCaseSpec, ...] = (
    CVQualitySyntheticCaseSpec(
        case_ref="affine-golden-translation-7301",
        seed=7301,
        fixture_kind="golden",
        model="translation",
        size=(128, 96),
        tx=7.0,
        ty=-4.0,
    ),
    CVQualitySyntheticCaseSpec(
        case_ref="affine-golden-translation-7302",
        seed=7302,
        fixture_kind="golden",
        model="translation",
        size=(128, 96),
        tx=-5.0,
        ty=3.0,
    ),
    CVQualitySyntheticCaseSpec(
        case_ref="affine-representative-euclidean-7311",
        seed=7311,
        fixture_kind="representative",
        model="euclidean",
        size=(128, 96),
        tx=4.0,
        ty=2.0,
        angle_deg=1.5,
    ),
    CVQualitySyntheticCaseSpec(
        case_ref="affine-representative-affine-7312",
        seed=7312,
        fixture_kind="representative",
        model="affine",
        size=(128, 96),
        tx=3.0,
        ty=-2.0,
        angle_deg=-2.0,
        shear_x=0.04,
    ),
    CVQualitySyntheticCaseSpec(
        case_ref="affine-holdout-partial-occlusion-7321",
        seed=7321,
        fixture_kind="holdout_partial_occlusion",
        model="translation",
        size=(128, 96),
        tx=8.0,
        ty=-5.0,
    ),
    CVQualitySyntheticCaseSpec(
        case_ref="affine-holdout-excessive-transform-7322",
        seed=7322,
        fixture_kind="holdout_excessive_transform",
        model="affine",
        size=(128, 96),
        tx=115.2,
        ty=67.2,
        angle_deg=22.0,
        shear_x=0.12,
    ),
)


def synthetic_affine_case_specs() -> tuple[CVQualitySyntheticCaseSpec, ...]:
    """Return the immutable ordered seed set used by the checked-in source."""

    return _SYNTHETIC_CASES


def _build_affine_manifest() -> CVQualityCorpusManifest:
    cases: list[CVQualityCorpusCase] = []
    for spec in _SYNTHETIC_CASES:
        source_ref = f"cases/{spec.case_ref}/source.json"
        ground_truth_ref = f"cases/{spec.case_ref}/ground_truth.json"
        source_bytes = synthetic_affine_source_artifact_bytes(spec)
        ground_truth_bytes = synthetic_affine_ground_truth_artifact_bytes(
            spec
        )
        split = spec.fixture_kind
        cases.append(
            CVQualityCorpusCase(
                case_ref=spec.case_ref,
                source_artifact_ref=source_ref,
                source_digest=_digest_bytes(source_bytes),
                ground_truth_artifact_ref=ground_truth_ref,
                ground_truth_digest=_digest_bytes(ground_truth_bytes),
                slice_refs=(
                    f"{SYNTHETIC_AFFINE_DATASET_REVISION_REF}/{split}",
                    f"{SYNTHETIC_AFFINE_DATASET_REVISION_REF}/affine",
                ),
                annotation_revision_ref=(
                    SYNTHETIC_AFFINE_ANNOTATION_REVISION_REF
                ),
            )
        )
    return CVQualityCorpusManifest(
        dataset_revision_ref=SYNTHETIC_AFFINE_DATASET_REVISION_REF,
        annotation_guide_ref=SYNTHETIC_AFFINE_ANNOTATION_GUIDE_REF,
        license_refs=(SYNTHETIC_AFFINE_LICENSE_REF,),
        privacy_classification=CVQualityCorpusPrivacyClass.PUBLIC,
        cases=tuple(cases),
    )


@dataclass(frozen=True, slots=True)
class CVQualitySyntheticCorpusSource:
    """Owner/source wrapper around one existing corpus manifest."""

    source_ref: str
    owner_ref: str
    generator_ref: str
    corpus_manifest_artifact_ref: str
    annotation_review_ref: str
    holdout_policy_ref: str
    seed_set_ref: str
    seed_values: tuple[int, ...]
    golden_case_refs: tuple[str, ...]
    representative_case_refs: tuple[str, ...]
    holdout_case_refs: tuple[str, ...]
    review_state: CVQualitySyntheticReviewState
    manifest: CVQualityCorpusManifest
    synthetic_ref: str = ""
    schema_version: int = CV_QUALITY_SYNTHETIC_SCHEMA_VERSION
    json_role: str = CV_QUALITY_SYNTHETIC_JSON_ROLE

    def __post_init__(self) -> None:
        if (
            isinstance(self.schema_version, bool)
            or self.schema_version != CV_QUALITY_SYNTHETIC_SCHEMA_VERSION
            or self.json_role != CV_QUALITY_SYNTHETIC_JSON_ROLE
        ):
            raise ValueError("unsupported synthetic corpus source schema.")
        for name in (
            "source_ref",
            "owner_ref",
            "generator_ref",
            "corpus_manifest_artifact_ref",
            "annotation_review_ref",
            "holdout_policy_ref",
            "seed_set_ref",
        ):
            object.__setattr__(
                self,
                name,
                _text(getattr(self, name), name),
            )
        if not isinstance(self.manifest, CVQualityCorpusManifest):
            raise TypeError("manifest must be a typed corpus manifest.")
        seed_values = tuple(self.seed_values or ())
        if not seed_values or len(seed_values) > 4096:
            raise ValueError("seed_values must be bounded and non-empty.")
        if any(
            isinstance(item, bool) or not isinstance(item, int)
            for item in seed_values
        ):
            raise TypeError("seed_values must contain integers.")
        if len(seed_values) != len(self.manifest.cases):
            raise ValueError(
                "seed_values must align one-to-one with manifest cases."
            )
        if len(set(seed_values)) != len(seed_values):
            raise ValueError("seed_values must be unique.")
        object.__setattr__(self, "seed_values", seed_values)
        categories = {}
        for name in (
            "golden_case_refs",
            "representative_case_refs",
            "holdout_case_refs",
        ):
            refs = _refs(getattr(self, name), name, max_items=4096)
            object.__setattr__(self, name, refs)
            for case_ref in refs:
                previous = categories.setdefault(case_ref, name)
                if previous != name:
                    raise ValueError(
                        "synthetic case categories must be disjoint."
                    )
        manifest_refs = tuple(item.case_ref for item in self.manifest.cases)
        if set(categories) != set(manifest_refs):
            raise ValueError(
                "synthetic case categories must cover the exact manifest."
            )
        if not isinstance(self.review_state, CVQualitySyntheticReviewState):
            object.__setattr__(
                self,
                "review_state",
                CVQualitySyntheticReviewState(str(self.review_state)),
            )
        if self.manifest.privacy_classification is not (
            CVQualityCorpusPrivacyClass.PUBLIC
        ):
            raise ValueError(
                "checked-in synthetic corpus must be explicitly public."
            )
        expected_ref = (
            "cvqsrc:sha256:"
            + hashlib.sha256(
                _canonical_bytes(self._content_payload())
            ).hexdigest()
        )
        supplied_ref = str(self.synthetic_ref or "").strip().lower()
        if supplied_ref and supplied_ref != expected_ref:
            raise ValueError("synthetic corpus source digest mismatch.")
        object.__setattr__(self, "synthetic_ref", expected_ref)
        if len(canonical_synthetic_corpus_source_bytes(self)) > (
            CV_QUALITY_SYNTHETIC_MAX_BYTES
        ):
            raise ValueError(
                "synthetic corpus source exceeds its byte budget."
            )

    def _content_payload(self) -> dict[str, Any]:
        return {
            "json_role": self.json_role,
            "schema_version": self.schema_version,
            "source_ref": self.source_ref,
            "owner_ref": self.owner_ref,
            "generator_ref": self.generator_ref,
            "corpus_manifest_artifact_ref": (
                self.corpus_manifest_artifact_ref
            ),
            "annotation_review_ref": self.annotation_review_ref,
            "holdout_policy_ref": self.holdout_policy_ref,
            "seed_set_ref": self.seed_set_ref,
            "seed_values": list(self.seed_values),
            "golden_case_refs": list(self.golden_case_refs),
            "representative_case_refs": list(self.representative_case_refs),
            "holdout_case_refs": list(self.holdout_case_refs),
            "review_state": self.review_state.value,
            "manifest": self.manifest.to_dict(),
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            **self._content_payload(),
            "synthetic_ref": self.synthetic_ref,
        }

    @classmethod
    def from_mapping(
        cls,
        value: Mapping[str, Any],
    ) -> "CVQualitySyntheticCorpusSource":
        if not isinstance(value, Mapping):
            raise TypeError("synthetic corpus source must be a mapping.")
        payload = dict(value)
        expected = {
            "json_role",
            "schema_version",
            "synthetic_ref",
            "source_ref",
            "owner_ref",
            "generator_ref",
            "corpus_manifest_artifact_ref",
            "annotation_review_ref",
            "holdout_policy_ref",
            "seed_set_ref",
            "seed_values",
            "golden_case_refs",
            "representative_case_refs",
            "holdout_case_refs",
            "review_state",
            "manifest",
        }
        if set(payload) != expected:
            raise ValueError(
                "synthetic corpus source keys do not match its contract."
            )
        for name in (
            "seed_values",
            "golden_case_refs",
            "representative_case_refs",
            "holdout_case_refs",
        ):
            if not isinstance(payload[name], list):
                raise TypeError(f"{name} must be a list.")
        if not isinstance(payload["manifest"], Mapping):
            raise TypeError("manifest must be a mapping.")
        return cls(
            source_ref=payload["source_ref"],
            owner_ref=payload["owner_ref"],
            generator_ref=payload["generator_ref"],
            corpus_manifest_artifact_ref=payload[
                "corpus_manifest_artifact_ref"
            ],
            annotation_review_ref=payload["annotation_review_ref"],
            holdout_policy_ref=payload["holdout_policy_ref"],
            seed_set_ref=payload["seed_set_ref"],
            seed_values=tuple(payload["seed_values"]),
            golden_case_refs=tuple(payload["golden_case_refs"]),
            representative_case_refs=tuple(
                payload["representative_case_refs"]
            ),
            holdout_case_refs=tuple(payload["holdout_case_refs"]),
            review_state=payload["review_state"],
            manifest=CVQualityCorpusManifest.from_mapping(
                payload["manifest"]
            ),
            synthetic_ref=payload["synthetic_ref"],
            schema_version=payload["schema_version"],
            json_role=payload["json_role"],
        )


def build_synthetic_affine_corpus_source() -> CVQualitySyntheticCorpusSource:
    """Build the exact owner-bound synthetic source descriptor."""

    specs = synthetic_affine_case_specs()
    manifest = _build_affine_manifest()
    return CVQualitySyntheticCorpusSource(
        source_ref=SYNTHETIC_AFFINE_SOURCE_REF,
        owner_ref=SYNTHETIC_AFFINE_OWNER_REF,
        generator_ref=SYNTHETIC_AFFINE_GENERATOR_REF,
        corpus_manifest_artifact_ref=(
            SYNTHETIC_AFFINE_CORPUS_MANIFEST_ARTIFACT_REF
        ),
        annotation_review_ref=SYNTHETIC_AFFINE_ANNOTATION_REVIEW_REF,
        holdout_policy_ref=SYNTHETIC_AFFINE_HOLDOUT_POLICY_REF,
        seed_set_ref=SYNTHETIC_AFFINE_SEED_SET_REF,
        seed_values=tuple(item.seed for item in specs),
        golden_case_refs=tuple(
            item.case_ref
            for item in specs
            if item.fixture_kind == "golden"
        ),
        representative_case_refs=tuple(
            item.case_ref
            for item in specs
            if item.fixture_kind == "representative"
        ),
        holdout_case_refs=tuple(
            item.case_ref
            for item in specs
            if item.fixture_kind.startswith("holdout_")
        ),
        review_state=CVQualitySyntheticReviewState.VERIFIED,
        manifest=manifest,
    )


def canonical_synthetic_corpus_source_bytes(
    source: CVQualitySyntheticCorpusSource | Mapping[str, Any],
) -> bytes:
    normalized = (
        source
        if isinstance(source, CVQualitySyntheticCorpusSource)
        else CVQualitySyntheticCorpusSource.from_mapping(source)
    )
    return _canonical_bytes(normalized.to_dict()) + b"\n"


def decode_synthetic_corpus_source_bytes(
    raw: bytes,
) -> CVQualitySyntheticCorpusSource:
    encoded = bytes(raw or b"")
    if not encoded or len(encoded) > CV_QUALITY_SYNTHETIC_MAX_BYTES:
        raise ValueError(
            "synthetic corpus source bytes violate their bounded contract."
        )
    try:
        payload = json.loads(encoded.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(
            "synthetic corpus source bytes are not valid UTF-8 JSON."
        ) from exc
    if not isinstance(payload, Mapping):
        raise TypeError("synthetic corpus source JSON must be an object.")
    return CVQualitySyntheticCorpusSource.from_mapping(payload)


def read_synthetic_corpus_source_path(
    path: str | Path,
    *,
    expected_ref: str,
) -> CVQualitySyntheticCorpusSource:
    normalized = _text(expected_ref, "expected_ref").lower()
    if not _SYNTHETIC_REF_RE.fullmatch(normalized):
        raise ValueError(
            "expected_ref must use cvqsrc:sha256:<64 lowercase hex>."
        )
    target = Path(path)
    raw = target.read_bytes()
    source = decode_synthetic_corpus_source_bytes(raw)
    if source.synthetic_ref != normalized:
        raise ValueError("synthetic corpus source ref mismatch.")
    if canonical_synthetic_corpus_source_bytes(source) != raw:
        raise ValueError("synthetic corpus source is not canonical.")
    return source


__all__ = [
    "CV_QUALITY_SYNTHETIC_JSON_ROLE",
    "CV_QUALITY_SYNTHETIC_MAX_BYTES",
    "CV_QUALITY_SYNTHETIC_SCHEMA_VERSION",
    "CVQualitySyntheticCaseSpec",
    "CVQualitySyntheticCorpusSource",
    "CVQualitySyntheticReviewState",
    "SYNTHETIC_AFFINE_ANNOTATION_GUIDE_REF",
    "SYNTHETIC_AFFINE_ANNOTATION_REVIEW_REF",
    "SYNTHETIC_AFFINE_ANNOTATION_REVISION_REF",
    "SYNTHETIC_AFFINE_DATASET_REVISION_REF",
    "SYNTHETIC_AFFINE_CORPUS_MANIFEST_ARTIFACT_REF",
    "SYNTHETIC_AFFINE_GENERATOR_REF",
    "SYNTHETIC_AFFINE_HOLDOUT_POLICY_REF",
    "SYNTHETIC_AFFINE_LICENSE_REF",
    "SYNTHETIC_AFFINE_OWNER_REF",
    "SYNTHETIC_AFFINE_SEED_SET_REF",
    "SYNTHETIC_AFFINE_SOURCE_REF",
    "build_synthetic_affine_corpus_source",
    "canonical_synthetic_corpus_source_bytes",
    "decode_synthetic_corpus_source_bytes",
    "read_synthetic_corpus_source_path",
    "synthetic_affine_case_specs",
    "synthetic_affine_ground_truth_artifact_bytes",
    "synthetic_affine_source_artifact_bytes",
]
