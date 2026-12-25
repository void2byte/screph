"""Strict materialization adapter for the owner-bound affine corpus."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Mapping

from screen_selector.cv.quality.corpus import CVQualityCorpusCase
from screen_selector.cv.quality.synthetic_corpus import (
    CVQualitySyntheticCaseSpec,
    SYNTHETIC_AFFINE_ANNOTATION_REVISION_REF,
    SYNTHETIC_AFFINE_GENERATOR_REF,
)
from tests.cv_fixtures.affine_sequences import (
    AffineFixture2D,
    make_affine_fixture,
    make_excessive_transform_fixture,
    make_partial_occlusion_fixture,
)


_JSON_MAX_BYTES = 1024 * 1024


def _strict_mapping(
    value: object,
    *,
    expected: set[str],
    field_name: str,
) -> dict[str, object]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{field_name} must be a JSON object.")
    payload = dict(value)
    if set(payload) != expected:
        raise ValueError(f"{field_name} keys do not match its contract.")
    return payload


def _read_json(root: Path, artifact_ref: str) -> dict[str, object]:
    raw_ref = str(artifact_ref or "").strip()
    relative = Path(raw_ref)
    if not raw_ref or relative.is_absolute() or ".." in relative.parts:
        raise ValueError("synthetic artifact ref is invalid.")
    try:
        path = (root / relative).resolve()
        path.relative_to(root)
    except (OSError, ValueError) as exc:
        raise ValueError("synthetic artifact ref escapes its root.") from exc
    raw = path.read_bytes()
    if not raw or len(raw) > _JSON_MAX_BYTES:
        raise ValueError("synthetic artifact exceeds its byte contract.")
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(
            "synthetic artifact is not valid UTF-8 JSON."
        ) from exc
    if not isinstance(value, Mapping):
        raise ValueError("synthetic artifact must contain a JSON object.")
    return dict(value)


def read_synthetic_affine_case_spec(
    artifact_root: str | Path,
    case: CVQualityCorpusCase,
) -> CVQualitySyntheticCaseSpec:
    """Strictly read one selected case recipe and its ground truth."""

    if not isinstance(case, CVQualityCorpusCase):
        raise TypeError("case must be a CVQualityCorpusCase.")
    root = Path(artifact_root).resolve()
    source = _strict_mapping(
        _read_json(root, case.source_artifact_ref),
        expected={
            "json_role",
            "schema_version",
            "case_ref",
            "generator_ref",
            "fixture_kind",
            "seed",
            "size",
            "model",
            "tx",
            "ty",
            "angle_deg",
            "scale",
            "shear_x",
        },
        field_name="synthetic source case",
    )
    if (
        source["json_role"]
        != "screph_cv_quality_synthetic_source_case"
        or source["schema_version"] != 1
        or source["case_ref"] != case.case_ref
        or source["generator_ref"] != SYNTHETIC_AFFINE_GENERATOR_REF
    ):
        raise ValueError("synthetic source case identity is invalid.")
    size = source["size"]
    if (
        not isinstance(size, list)
        or len(size) != 2
        or any(
            isinstance(item, bool) or not isinstance(item, int)
            for item in size
        )
    ):
        raise ValueError("synthetic source case size is invalid.")
    spec = CVQualitySyntheticCaseSpec(
        case_ref=str(source["case_ref"]),
        seed=source["seed"],
        fixture_kind=str(source["fixture_kind"]),
        model=str(source["model"]),
        size=(size[0], size[1]),
        tx=source["tx"],
        ty=source["ty"],
        angle_deg=source["angle_deg"],
        scale=source["scale"],
        shear_x=source["shear_x"],
    )
    ground_truth = _strict_mapping(
        _read_json(root, case.ground_truth_artifact_ref),
        expected={
            "json_role",
            "schema_version",
            "case_ref",
            "annotation_revision_ref",
            "generator_ref",
            "transform_model",
            "tx",
            "ty",
            "angle_deg",
            "scale",
            "shear_x",
            "valid_overlap_policy_ref",
        },
        field_name="synthetic ground truth",
    )
    expected_truth = {
        "json_role": "screph_cv_quality_synthetic_ground_truth",
        "schema_version": 1,
        "case_ref": spec.case_ref,
        "annotation_revision_ref": (
            SYNTHETIC_AFFINE_ANNOTATION_REVISION_REF
        ),
        "generator_ref": SYNTHETIC_AFFINE_GENERATOR_REF,
        "transform_model": spec.model,
        "tx": spec.tx,
        "ty": spec.ty,
        "angle_deg": spec.angle_deg,
        "scale": spec.scale,
        "shear_x": spec.shear_x,
        "valid_overlap_policy_ref": "overlap.affine.warp_nonzero.v1",
    }
    for name, expected_value in expected_truth.items():
        actual = ground_truth[name]
        if isinstance(expected_value, float):
            if float(actual) != expected_value:
                raise ValueError(
                    "synthetic ground truth transform mismatch."
                )
        elif actual != expected_value:
            raise ValueError("synthetic ground truth identity mismatch.")
    return spec


def materialize_synthetic_affine_fixture(
    artifact_root: str | Path,
    case: CVQualityCorpusCase,
) -> AffineFixture2D:
    """Materialize one verified corpus case through the fixture owner."""

    spec = read_synthetic_affine_case_spec(artifact_root, case)
    if spec.fixture_kind in {"golden", "representative"}:
        return make_affine_fixture(
            model=spec.model,
            size=spec.size,
            seed=spec.seed,
            tx=spec.tx,
            ty=spec.ty,
            angle_deg=spec.angle_deg,
            scale=spec.scale,
            shear_x=spec.shear_x,
        )
    if spec.fixture_kind == "holdout_partial_occlusion":
        return make_partial_occlusion_fixture(
            size=spec.size,
            seed=spec.seed,
            tx=spec.tx,
            ty=spec.ty,
        )
    if spec.fixture_kind == "holdout_excessive_transform":
        return make_excessive_transform_fixture(
            size=spec.size,
            seed=spec.seed,
        )
    raise ValueError("synthetic fixture kind is unsupported.")


__all__ = [
    "materialize_synthetic_affine_fixture",
    "read_synthetic_affine_case_spec",
]
