"""Strict materialization adapter for the synthetic hard-cut corpus."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Mapping

from screen_selector.cv.quality.corpus import CVQualityCorpusCase
from screen_selector.cv.quality.synthetic_scene_boundary_corpus import (
    CVQualitySyntheticSceneBoundaryCaseSpec,
    SYNTHETIC_SCENE_BOUNDARY_GENERATOR_REF,
)
from tests.cv_fixtures.scene_boundary_sequences import (
    HardCutSceneFixture,
    make_hard_cut_scene_fixture,
)


_JSON_MAX_BYTES = 1024 * 1024


def _read_json(root: Path, artifact_ref: str) -> dict[str, object]:
    raw_ref = str(artifact_ref or "").strip()
    relative = Path(raw_ref)
    if not raw_ref or relative.is_absolute() or ".." in relative.parts:
        raise ValueError("synthetic scene artifact ref is invalid.")
    try:
        path = (root / relative).resolve()
        path.relative_to(root)
    except (OSError, ValueError) as exc:
        raise ValueError(
            "synthetic scene artifact ref escapes its root."
        ) from exc
    raw = path.read_bytes()
    if not raw or len(raw) > _JSON_MAX_BYTES:
        raise ValueError("synthetic scene artifact exceeds its byte contract.")
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(
            "synthetic scene artifact is not valid UTF-8 JSON."
        ) from exc
    if not isinstance(value, Mapping):
        raise ValueError("synthetic scene artifact must be a JSON object.")
    return dict(value)


def _strict_payload(
    value: Mapping[str, object],
    *,
    expected_fields: set[str],
    field_name: str,
) -> dict[str, object]:
    payload = dict(value)
    if set(payload) != expected_fields:
        raise ValueError(f"{field_name} keys do not match its contract.")
    return payload


def read_synthetic_scene_boundary_case_spec(
    artifact_root: str | Path,
    case: CVQualityCorpusCase,
) -> CVQualitySyntheticSceneBoundaryCaseSpec:
    if not isinstance(case, CVQualityCorpusCase):
        raise TypeError("case must be a CVQualityCorpusCase.")
    root = Path(artifact_root).resolve()
    source = _strict_payload(
        _read_json(root, case.source_artifact_ref),
        expected_fields={
            "json_role",
            "schema_version",
            "case_ref",
            "generator_ref",
            "fixture_kind",
            "seed",
            "size",
            "segment_lengths",
            "scene_levels",
            "texture_strength",
        },
        field_name="synthetic scene source case",
    )
    if (
        source["json_role"]
        != "screph_cv_quality_synthetic_scene_boundary_source_case"
        or source["schema_version"] != 1
        or source["case_ref"] != case.case_ref
        or source["generator_ref"]
        != SYNTHETIC_SCENE_BOUNDARY_GENERATOR_REF
    ):
        raise ValueError("synthetic scene source identity is invalid.")
    size = source["size"]
    lengths = source["segment_lengths"]
    levels = source["scene_levels"]
    if not all(
        isinstance(value, list)
        for value in (size, lengths, levels)
    ):
        raise ValueError("synthetic scene source arrays are invalid.")
    spec = CVQualitySyntheticSceneBoundaryCaseSpec(
        case_ref=str(source["case_ref"]),
        seed=source["seed"],
        fixture_kind=str(source["fixture_kind"]),
        size=tuple(size),
        segment_lengths=tuple(lengths),
        scene_levels=tuple(levels),
        texture_strength=source["texture_strength"],
    )
    ground_truth = _strict_payload(
        _read_json(root, case.ground_truth_artifact_ref),
        expected_fields={
            "json_role",
            "schema_version",
            "case_ref",
            "annotation_revision_ref",
            "generator_ref",
            "event_kind",
            "clock_domain",
            "frame_convention",
            "evaluated_frame_count",
            "boundary_frames",
        },
        field_name="synthetic scene ground truth",
    )
    if ground_truth != spec.ground_truth_payload():
        raise ValueError("synthetic scene ground truth identity mismatch.")
    return spec


def materialize_synthetic_scene_boundary_fixture(
    artifact_root: str | Path,
    case: CVQualityCorpusCase,
) -> HardCutSceneFixture:
    spec = read_synthetic_scene_boundary_case_spec(artifact_root, case)
    fixture = make_hard_cut_scene_fixture(
        size=spec.size,
        seed=spec.seed,
        segment_lengths=spec.segment_lengths,
        scene_levels=spec.scene_levels,
        texture_strength=spec.texture_strength,
    )
    if (
        fixture.boundary_frames != spec.boundary_frames
        or len(fixture.frames) != spec.frame_count
    ):
        raise ValueError(
            "synthetic scene materialization changed ground truth."
        )
    return fixture


__all__ = [
    "materialize_synthetic_scene_boundary_fixture",
    "read_synthetic_scene_boundary_case_spec",
]
