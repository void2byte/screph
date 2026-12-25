"""A review target must identify exactly one Industrial evidence ref."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path

import pytest

from screen_selector.cv.industrial.domain.markup import (
    IndustrialMarkupRef,
    IndustrialMarkupRefPackage,
    map_industrial_run_to_markup_refs,
)
from screen_selector.cv.industrial.domain.runs import IndustrialCvRun
from screen_selector.cv.industrial.stored_run_loader import (
    read_industrial_markup_refs_for_stored_run,
)


def _ref(candidate_id: str, *, x: float = 1.0) -> IndustrialMarkupRef:
    return IndustrialMarkupRef(
        markup_candidate_id=candidate_id,
        evidence_kind="measurement", evidence_id="m", run_id="run",
        action_id="inspect", type_id="PART",
        source_artifact_key="measurements",
        source_artifact_ref="artifacts/measurements.jsonl",
        geometry={
            "type": "bbox", "space": "current_px",
            "bbox": {"x": x, "y": 2.0, "width": 3.0, "height": 4.0},
        },
    )


def _package(refs: tuple[IndustrialMarkupRef, ...]) -> IndustrialMarkupRefPackage:
    return IndustrialMarkupRefPackage(run_id="run", plan_id="plan", refs=refs)


def _measurement(measurement_id: str | None, x: int) -> dict:
    # Synthetic producer-shaped evidence; this test does not execute CV.
    row = {
        "kind": "contour", "width_px": 3.0,
        "bbox_px": {"x": x, "y": 2, "width": 3, "height": 4},
    }
    if measurement_id is not None:
        row["measurement_id"] = measurement_id
    return row


def _run(actions: dict[str, list[dict]]) -> IndustrialCvRun:
    return IndustrialCvRun(
        run_id="run", plan_id="plan", status="completed",
        outputs={
            action_id: {"data": {"industrial": {"measurements": rows}}}
            for action_id, rows in actions.items()
        },
    )


@pytest.mark.parametrize("decode", [False, True], ids=["constructor", "json"])
@pytest.mark.parametrize("variant", ["identical", "geometry", "kind", "whitespace"])
def test_duplicate_candidate_ids_are_rejected(decode: bool, variant: str) -> None:
    first = _ref("candidate")
    second = {
        "identical": first,
        "geometry": _ref("candidate", x=20.0),
        "kind": replace(first, evidence_kind="component", evidence_id="component"),
        "whitespace": _ref(" candidate "),
    }[variant]
    refs = (first, _ref("other"), second)
    before = deepcopy([ref.to_dict() for ref in refs])

    with pytest.raises(ValueError, match="duplicate markup_candidate_id 'candidate'"):
        if decode:
            payload = _package(()).to_dict()
            payload["refs"] = [ref.to_dict() for ref in refs]
            IndustrialMarkupRefPackage.from_dict(json.loads(json.dumps(payload)))
        else:
            _package(refs)

    assert [ref.to_dict() for ref in refs] == before


@pytest.mark.parametrize("ids", [
    ("m", "m"), ("m/1", "m:1"), ("measurement_000002", None),
], ids=["repeated-evidence", "sanitized-evidence", "fallback-collision"])
def test_mapper_rejects_colliding_evidence_without_mutating_run(ids: tuple) -> None:
    run = _run({"inspect": [_measurement(ids[0], 1), _measurement(ids[1], 20)]})
    before = deepcopy(run.to_dict())

    with pytest.raises(ValueError, match="duplicate markup_candidate_id"):
        map_industrial_run_to_markup_refs(run)

    assert run.to_dict() == before


def test_mapper_rejects_distinct_action_ids_that_collide_after_sanitizing() -> None:
    run = _run({
        "inspect/1": [_measurement("m", 1)],
        "inspect:1": [_measurement("m", 20)],
    })
    before = deepcopy(run.to_dict())

    with pytest.raises(ValueError, match="duplicate markup_candidate_id"):
        map_industrial_run_to_markup_refs(run)

    assert run.to_dict() == before


def test_unique_actions_and_evidence_kinds_keep_provenance_and_existing_ids() -> None:
    run = _run({"first": [_measurement("m", 1)], "second": [_measurement("m", 20)]})
    run.outputs["first"]["data"]["industrial"]["components"] = [
        {"component_id": "m", "bbox": {"x": 9, "y": 2, "width": 3, "height": 4}},
    ]
    before = deepcopy(run.to_dict())
    artifacts = {"components": "artifacts/c.jsonl", "measurements": "artifacts/m.jsonl"}

    package = map_industrial_run_to_markup_refs(run, artifact_refs=artifacts)

    assert [ref.markup_candidate_id for ref in package.refs] == [
        "industrial:run:first:component:m",
        "industrial:run:first:measurement:m",
        "industrial:run:second:measurement:m",
    ]
    assert [ref.action_id for ref in package.refs] == ["first", "first", "second"]
    assert [ref.geometry["bbox"]["x"] for ref in package.refs] == [9.0, 1.0, 20.0]
    assert [ref.source_artifact_ref for ref in package.refs] == [
        artifacts["components"], artifacts["measurements"], artifacts["measurements"],
    ]
    assert run.to_dict() == before
    payload = package.to_dict()
    assert IndustrialMarkupRefPackage.from_dict(json.loads(json.dumps(payload))).to_dict() == payload


@pytest.mark.parametrize("ids", [(), ("a",), ("b", "a", "A")])
def test_empty_order_and_case_sensitive_unique_packages_round_trip(ids: tuple) -> None:
    package = _package(tuple(_ref(candidate_id) for candidate_id in ids))
    payload = package.to_dict()
    assert [ref.markup_candidate_id for ref in package.refs] == list(ids)
    assert payload["summary"]["candidate_count"] == len(ids)
    assert IndustrialMarkupRefPackage.from_dict(json.loads(json.dumps(payload))).to_dict() == payload
    assert _package(package.refs).to_dict() == payload  # Not a global registry.


def test_package_snapshots_the_ref_sequence_and_replace_revalidates() -> None:
    first = _ref("a")
    caller_refs = [first]
    package = IndustrialMarkupRefPackage(run_id="run", plan_id="plan", refs=caller_refs)
    caller_refs.append(_ref("a", x=20.0))

    assert package.refs == (first,)
    with pytest.raises(ValueError, match="duplicate markup_candidate_id"):
        replace(package, refs=tuple(caller_refs))
    assert package.refs == (first,)


@pytest.mark.parametrize("duplicate", [False, True], ids=["unique", "ambiguous"])
def test_stored_reader_validates_identity_without_rewriting_file(
    tmp_path: Path, duplicate: bool,
) -> None:
    payload = _package((_ref("a"), _ref("b", x=20.0))).to_dict()
    if duplicate:
        payload["refs"][1]["markup_candidate_id"] = "a"
    path = tmp_path / "markup_refs.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    before = path.read_bytes()
    stored_run = {"run_id": "run", "plan_id": "plan", "markup_refs_ref": path.name}

    if duplicate:
        with pytest.raises(ValueError, match="duplicate markup_candidate_id"):
            read_industrial_markup_refs_for_stored_run(tmp_path, stored_run)
    else:
        assert read_industrial_markup_refs_for_stored_run(tmp_path, stored_run) == payload
    assert path.read_bytes() == before
