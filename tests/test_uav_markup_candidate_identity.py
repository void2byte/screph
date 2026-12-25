"""Candidate IDs must resolve to one row in every typed UAV markup package."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
import json

import pytest

from screen_selector.cv.uav.domain.markup import (
    UAV_MARKUP_REFS_SCHEMA,
    UavMarkupRef,
    UavMarkupRefPackage,
    map_uav_run_to_markup_refs,
)
from screen_selector.cv.uav.domain.runs import UavCvRun


def _ref(candidate_id: str = "candidate-1") -> UavMarkupRef:
    return UavMarkupRef(
        markup_candidate_id=candidate_id,
        evidence_kind="detection",
        evidence_id="det-1",
        run_id="run-1",
        action_id="action-1",
        type_id="OBJECT_CANDIDATE",
        frame_id="frame-1",
        geometry={
            "type": "bbox",
            "space": "frame_px",
            "bbox": {"x": 2.0, "y": 3.0, "width": 4.0, "height": 5.0},
        },
    )


def _payload(refs: tuple[UavMarkupRef, ...]) -> dict:
    # Deliberately do not construct a package: negative inputs must reach decode.
    return {
        "schema_version": UAV_MARKUP_REFS_SCHEMA,
        "cv_mode": "uav",
        "run_id": "run-1",
        "plan_id": "plan-1",
        "refs": [ref.to_dict() for ref in refs],
    }


@pytest.mark.parametrize("route", ["constructor", "json"])
@pytest.mark.parametrize("case", ["identical", "geometry", "kind", "nonadjacent"])
def test_duplicate_candidate_id_is_rejected_without_repair(route, case):
    first = _ref()
    if case == "geometry":
        second = replace(first, geometry={**first.geometry, "bbox": {
            "x": 20.0, "y": 30.0, "width": 4.0, "height": 5.0,
        }})
    elif case == "kind":
        second = replace(
            first, action_id="action-2", evidence_kind="segment", type_id="AOI"
        )
    else:
        second = first
    refs = (first, _ref("candidate-2"), second) if case == "nonadjacent" else (first, second)
    payload = _payload(refs)
    original = deepcopy(payload)

    with pytest.raises(ValueError, match="duplicate markup_candidate_id") as error:
        if route == "constructor":
            UavMarkupRefPackage(run_id="run-1", plan_id="plan-1", refs=refs)
        else:
            UavMarkupRefPackage.from_dict(json.loads(json.dumps(payload)))

    assert "candidate-1" in str(error.value)
    assert payload == original
    assert [ref.to_dict() for ref in refs] == original["refs"]


def test_duplicate_check_uses_existing_ref_normalization():
    payload = _payload((_ref(), _ref("candidate-2")))
    payload["refs"][1]["markup_candidate_id"] = " candidate-1 "
    original = deepcopy(payload)

    with pytest.raises(ValueError, match="duplicate markup_candidate_id"):
        UavMarkupRefPackage.from_dict(payload)

    assert payload == original


def _output(*detection_ids: str) -> dict:
    return {"data": {"uav": {"detections": [
        {
            "detection_id": detection_id,
            "frame_id": "frame-1",
            "bbox": {"x": 2 + index * 10, "y": 3, "width": 4, "height": 5},
        }
        for index, detection_id in enumerate(detection_ids)
    ]}}}


@pytest.mark.parametrize("case", ["duplicate_evidence", "evidence_token", "action_token"])
def test_mapper_rejects_collisions_in_generated_candidate_ids(case):
    if case == "duplicate_evidence":
        outputs = {"action-1": _output("det-1", "det-1")}
    elif case == "evidence_token":
        # Distinct producer IDs collide in the existing _safe_token conversion.
        outputs = {"action-1": _output("det/1", "det?1")}
    else:
        outputs = {"action/1": _output("det-1"), "action?1": _output("det-1")}
    run = UavCvRun(run_id="run-1", plan_id="plan-1", status="completed", outputs=outputs)
    original = deepcopy(run.to_dict())

    with pytest.raises(ValueError, match="duplicate markup_candidate_id"):
        map_uav_run_to_markup_refs(run)

    assert run.to_dict() == original


def test_mapper_keeps_local_evidence_ids_scoped_and_ordered():
    first = _output("item-1")
    first["data"]["uav"]["segments"] = [{
        "segment_id": "item-1",
        "frame_id": "frame-1",
        "bbox": {"x": 7, "y": 8, "width": 9, "height": 10},
    }]
    run = UavCvRun(
        run_id="run-1", plan_id="plan-1", status="completed",
        outputs={"action-1": first, "action-2": _output("item-1")},
    )
    original = deepcopy(run.to_dict())
    package = map_uav_run_to_markup_refs(run)

    assert [ref.markup_candidate_id for ref in package.refs] == [
        "uav:run-1:action-1:detection:item-1",
        "uav:run-1:action-1:segment:item-1",
        "uav:run-1:action-2:detection:item-1",
    ]
    assert [ref.evidence_id for ref in package.refs] == ["item-1"] * 3
    assert [ref.type_id for ref in package.refs] == ["OBJECT_CANDIDATE", "AOI", "OBJECT_CANDIDATE"]
    assert run.to_dict() == original
    assert UavMarkupRefPackage.from_dict(package.to_dict()) == package


@pytest.mark.parametrize("ids", [(), ("candidate-1",), ("Candidate-1", "candidate-1")])
def test_valid_package_round_trip_preserves_order_geometry_and_summary(ids):
    refs = tuple(_ref(candidate_id) for candidate_id in ids)
    package = UavMarkupRefPackage(run_id="run-1", plan_id="plan-1", refs=refs)
    payload = package.to_dict()
    restored = UavMarkupRefPackage.from_dict(json.loads(json.dumps(payload)))

    assert restored == package
    assert [ref.markup_candidate_id for ref in restored.refs] == list(ids)
    assert payload["summary"]["candidate_count"] == len(ids)
    assert restored.to_dict() == payload


def test_candidate_uniqueness_is_package_local():
    first = UavMarkupRefPackage(run_id="run-1", plan_id="plan-1", refs=(_ref(),))
    second = UavMarkupRefPackage(
        run_id="run-2", plan_id="plan-2", refs=(replace(_ref(), run_id="run-2"),)
    )
    assert first.refs[0].markup_candidate_id == second.refs[0].markup_candidate_id
    assert UavMarkupRefPackage.from_dict(first.to_dict()) == first
    assert UavMarkupRefPackage.from_dict(second.to_dict()) == second


def test_replace_validates_new_refs_and_keeps_original_package():
    package = UavMarkupRefPackage(run_id="run-1", plan_id="plan-1", refs=(_ref(),))
    original = deepcopy(package.to_dict())

    with pytest.raises(ValueError, match="duplicate markup_candidate_id"):
        replace(package, refs=package.refs * 2)

    assert package.to_dict() == original
