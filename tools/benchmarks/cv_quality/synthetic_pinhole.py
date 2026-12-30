"""Strict materialization adapter for the owner-bound pinhole corpus."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Mapping

from screen_selector.cv.quality.corpus import CVQualityCorpusCase
from screen_selector.cv.quality.synthetic_pinhole_corpus import (
    CVQualitySyntheticPinholeCaseSpec,
    SYNTHETIC_PINHOLE_ANNOTATION_REVISION_REF,
    SYNTHETIC_PINHOLE_GENERATOR_REF,
)
from tests.cv_fixtures.pinhole_sequences import (
    PinholePointSpriteFixture,
    make_pinhole_point_sprite_fixture,
)


_JSON_MAX_BYTES = 1024 * 1024
_SOURCE_KEYS = {
    "json_role",
    "schema_version",
    "case_ref",
    "generator_ref",
    "fixture_kind",
    "seed",
    "size",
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
    "sprite_spacing",
    "sprite_size",
}


def _read_json(root: Path, artifact_ref: str) -> dict[str, object]:
    raw_ref = str(artifact_ref or "").strip()
    relative = Path(raw_ref)
    if not raw_ref or relative.is_absolute() or ".." in relative.parts:
        raise ValueError("synthetic pinhole artifact ref is invalid.")
    try:
        path = (root / relative).resolve()
        path.relative_to(root)
    except (OSError, ValueError) as exc:
        raise ValueError(
            "synthetic pinhole artifact ref escapes its root."
        ) from exc
    raw = path.read_bytes()
    if not raw or len(raw) > _JSON_MAX_BYTES:
        raise ValueError(
            "synthetic pinhole artifact exceeds its byte contract."
        )
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(
            "synthetic pinhole artifact is not valid UTF-8 JSON."
        ) from exc
    if not isinstance(value, Mapping):
        raise ValueError(
            "synthetic pinhole artifact must contain a JSON object."
        )
    return dict(value)


def read_synthetic_pinhole_case_spec(
    artifact_root: str | Path,
    case: CVQualityCorpusCase,
) -> CVQualitySyntheticPinholeCaseSpec:
    if not isinstance(case, CVQualityCorpusCase):
        raise TypeError("case must be a CVQualityCorpusCase.")
    root = Path(artifact_root).resolve()
    source = _read_json(root, case.source_artifact_ref)
    if set(source) != _SOURCE_KEYS:
        raise ValueError(
            "synthetic pinhole source keys do not match its contract."
        )
    if (
        source["json_role"]
        != "screph_cv_quality_synthetic_pinhole_source_case"
        or source["schema_version"] != 1
        or source["case_ref"] != case.case_ref
        or source["generator_ref"] != SYNTHETIC_PINHOLE_GENERATOR_REF
    ):
        raise ValueError("synthetic pinhole source identity is invalid.")
    size = source["size"]
    if (
        not isinstance(size, list)
        or len(size) != 2
        or any(
            isinstance(item, bool) or not isinstance(item, int)
            for item in size
        )
    ):
        raise ValueError("synthetic pinhole source size is invalid.")
    spec = CVQualitySyntheticPinholeCaseSpec(
        case_ref=str(source["case_ref"]),
        seed=source["seed"],
        fixture_kind=str(source["fixture_kind"]),
        size=(size[0], size[1]),
        fx=source["fx"],
        fy=source["fy"],
        cx=source["cx"],
        cy=source["cy"],
        yaw_deg=source["yaw_deg"],
        tx=source["tx"],
        ty=source["ty"],
        tz=source["tz"],
        depth_min=source["depth_min"],
        depth_max=source["depth_max"],
        sprite_spacing=source["sprite_spacing"],
        sprite_size=source["sprite_size"],
    )
    ground_truth = _read_json(
        root,
        case.ground_truth_artifact_ref,
    )
    expected_ground_truth = spec.ground_truth_payload()
    if set(ground_truth) != set(expected_ground_truth):
        raise ValueError(
            "synthetic pinhole ground-truth keys do not match."
        )
    if ground_truth != expected_ground_truth:
        raise ValueError(
            "synthetic pinhole ground-truth identity is invalid."
        )
    if (
        ground_truth["annotation_revision_ref"]
        != SYNTHETIC_PINHOLE_ANNOTATION_REVISION_REF
    ):
        raise ValueError(
            "synthetic pinhole annotation revision is invalid."
        )
    return spec


def materialize_synthetic_pinhole_fixture(
    artifact_root: str | Path,
    case: CVQualityCorpusCase,
) -> PinholePointSpriteFixture:
    spec = read_synthetic_pinhole_case_spec(artifact_root, case)
    return make_pinhole_point_sprite_fixture(
        size=spec.size,
        seed=spec.seed,
        fx=spec.fx,
        fy=spec.fy,
        cx=spec.cx,
        cy=spec.cy,
        yaw_deg=spec.yaw_deg,
        tx=spec.tx,
        ty=spec.ty,
        tz=spec.tz,
        depth_min=spec.depth_min,
        depth_max=spec.depth_max,
        sprite_spacing=spec.sprite_spacing,
        sprite_size=spec.sprite_size,
    )


__all__ = [
    "materialize_synthetic_pinhole_fixture",
    "read_synthetic_pinhole_case_spec",
]
