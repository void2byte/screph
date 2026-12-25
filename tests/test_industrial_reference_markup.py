"""Reference summaries are evidence; only localized failures are candidates."""

from __future__ import annotations

import json
from copy import deepcopy

import pytest

from screen_selector.cv.industrial.domain.markup import (
    IndustrialMarkupRefPackage,
    map_industrial_run_to_markup_refs,
)
from screen_selector.cv.industrial.domain.runs import IndustrialCvRun


_BBOX = {"x": 14, "y": 9, "width": 12, "height": 8}
_ARTIFACTS = {
    "decisions": "artifacts/decisions.jsonl",
    "reference_diff": "artifacts/reference_diff.jsonl",
}


def _run(*, passed: object, bbox: object, with_diff: bool = True) -> IndustrialCvRun:
    # The two payloads mirror ReferenceDiffStep.run_as_step; no CV/UI execution.
    actual = 0 if bbox is None else 96
    maximum = actual if passed is True else 0
    industrial = {
        "decisions": [{
            "decision_id": "reference_diff_001", "kind": "reference_diff",
            "passed": passed, "actual": actual, "maximum": maximum,
            "unit": "px2", "reference_ref": "golden",
        }],
    }
    if with_diff:
        industrial["reference_diff"] = {
            "reference_ref": "golden", "reference_hash": "sha256:reference",
            "alignment": "none", "alignment_shift": {"x": 0.0, "y": 0.0},
            "alignment_response": 1.0, "diff_threshold": 24,
            "changed_area_px2": actual, "changed_ratio": actual / (320 * 240),
            "changed_component_count": int(actual > 0), "changed_bbox": bbox,
            "max_changed_area_px2": maximum, "passed": passed,
        }
    return IndustrialCvRun(
        run_id="run_reference", plan_id="plan_reference",
        status="decision_failed" if passed is False else "completed",
        outputs={"inspect": {"data": {"industrial": industrial}}},
        artifact_refs=dict(_ARTIFACTS),
    )


def _map_without_mutation(run: IndustrialCvRun) -> IndustrialMarkupRefPackage:
    before = json.dumps(run.to_dict(), sort_keys=True)
    package = map_industrial_run_to_markup_refs(run, artifact_refs=_ARTIFACTS)
    assert json.dumps(run.to_dict(), sort_keys=True) == before
    # Invalid evidence may be retained in the run, but never leaks into geometry.
    json.dumps(package.to_dict(), allow_nan=False)
    return package


@pytest.mark.parametrize("bbox", [None, _BBOX], ids=["identical", "allowed-change"])
def test_reference_success_remains_evidence_only(bbox: object) -> None:
    run = _run(passed=True, bbox=bbox)

    package = _map_without_mutation(run)

    assert package.refs == ()
    assert package.to_dict()["summary"] == {"candidate_count": 0, "by_evidence_kind": {}}
    restored = IndustrialCvRun.from_dict(json.loads(json.dumps(run.to_dict())))
    evidence = restored.outputs["inspect"]["data"]["industrial"]
    assert evidence["decisions"][0]["passed"] is True
    assert evidence["reference_diff"]["changed_bbox"] == bbox
    assert restored.artifact_refs == _ARTIFACTS


@pytest.mark.parametrize("passed", [True, False])
def test_reference_scalar_without_spatial_output_is_not_a_candidate(passed: bool) -> None:
    run = _run(passed=passed, bbox=None, with_diff=False)
    assert _map_without_mutation(run).refs == ()


def test_failed_reference_emits_one_localized_candidate_with_stable_provenance() -> None:
    run = _run(passed=False, bbox=dict(_BBOX))

    package = _map_without_mutation(run)

    assert len(package.refs) == 1
    candidate = package.refs[0]
    assert candidate.markup_candidate_id == "industrial:run_reference:inspect:reference_diff:golden"
    assert candidate.evidence_kind == candidate.source_artifact_key == "reference_diff"
    assert candidate.type_id == "DEFECT"
    assert candidate.source_artifact_ref == _ARTIFACTS["reference_diff"]
    assert candidate.geometry == {"type": "bbox", "space": "current_px", "bbox": _BBOX}
    assert candidate.properties == run.outputs["inspect"]["data"]["industrial"]["reference_diff"]
    payload = package.to_dict()
    assert IndustrialMarkupRefPackage.from_dict(json.loads(json.dumps(payload))).to_dict() == payload
    assert _map_without_mutation(run).to_dict() == payload


@pytest.mark.parametrize("bbox", [
    None, {}, [],
    {"y": 9, "width": 12, "height": 8},
    {**_BBOX, "x": None}, {**_BBOX, "x": -1},
    {**_BBOX, "x": float("nan")}, {**_BBOX, "y": float("inf")},
    {**_BBOX, "width": 0}, {**_BBOX, "height": -1},
    {**_BBOX, "width": float("inf")}, {**_BBOX, "height": "invalid"},
    {**_BBOX, "width": True},
])
def test_failed_reference_without_valid_bbox_remains_evidence_only(bbox: object) -> None:
    assert _map_without_mutation(_run(passed=False, bbox=bbox)).refs == ()


@pytest.mark.parametrize("passed", [None, 0, "false"])
def test_reference_requires_explicit_failed_outcome(passed: object) -> None:
    assert _map_without_mutation(_run(passed=passed, bbox=dict(_BBOX))).refs == ()


@pytest.mark.parametrize("passed, expected_type", [(True, "TOLERANCE_REGION"), (False, "DEFECT")])
def test_reference_filter_preserves_other_decision_mapping_and_ids(
    passed: bool, expected_type: str,
) -> None:
    run = _run(passed=True, bbox=None)
    industrial = run.outputs["inspect"]["data"]["industrial"]
    decision = {"kind": "nominal_tolerance", "passed": passed, "value": 12, "units": "px"}
    industrial["decisions"].append(deepcopy(decision))

    package = _map_without_mutation(run)

    assert len(package.refs) == 1
    candidate = package.refs[0]
    assert candidate.markup_candidate_id == "industrial:run_reference:inspect:decision:decision_000002"
    assert candidate.type_id == expected_type
    assert candidate.source_artifact_ref == _ARTIFACTS["decisions"]
    assert candidate.properties == decision
