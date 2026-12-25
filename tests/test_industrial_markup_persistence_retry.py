"""A rejected markup package must not poison the next persist of that run ID."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path

import numpy as np
import pytest

from screen_selector.cv.industrial import run_repository as repository_module
from screen_selector.cv.industrial.domain.actions import IndustrialAction, IndustrialActionStep
from screen_selector.cv.industrial.domain.inputs import IndustrialFrameInput, IndustrialInputBundle
from screen_selector.cv.industrial.domain.manifests import IndustrialCvArtifactLayout
from screen_selector.cv.industrial.domain.markup import IndustrialMarkupRefPackage
from screen_selector.cv.industrial.domain.plans import IndustrialCvPlan
from screen_selector.cv.industrial.domain.runs import IndustrialCvRun
from screen_selector.cv.industrial.execution.runner import IndustrialCvPlanRunResult, IndustrialCvPlanRunner
from screen_selector.cv.industrial.run_repository import IndustrialRunRepository
from screen_selector.cv.industrial.store_artifacts import _read_json_object


def _result(*, run_id="run_retry", plan_id="plan", action_ids=("first", "second")):
    # Persistence boundary fixture, not a claim that CV produced this output.
    actions = tuple(
        IndustrialAction(
            action_id=action_id, action_type="measure_distance", source_ref=f"frame-{index}",
            steps=(
                IndustrialActionStep(id="measure", step_type="measure_distance", params={
                    "x1": 0.0, "y1": 0.0, "x2": float(index + 1), "y2": 0.0, "units": "px",
                }),
                IndustrialActionStep(id="emit", step_type="emit_result"),
            ),
        ) for index, action_id in enumerate(action_ids)
    )
    plan = IndustrialCvPlan(plan_id=plan_id, actions=actions)
    inputs = IndustrialInputBundle(frames=tuple(
        IndustrialFrameInput(
            source_ref=action.source_ref, image=np.full((4, 4), index, dtype=np.uint8),
            metadata={"capture": {"sample": index}},
        ) for index, action in enumerate(actions)
    ))
    outputs = {}
    for index, action in enumerate(actions):
        source = inputs.frames[index].provenance()
        industrial = {
            "run_id": run_id, "plan_id": plan_id, "action_id": action.action_id,
            "source": source,
            "measurements": [{
                "measurement_id": "distance_001", "kind": "distance", "space": "current_px",
                "points_px": {"start": {"x": 0.0, "y": 0.0}, "end": {"x": index + 1.0, "y": 0.0}},
                "distance_px": index + 1.0, "value": index + 1.0, "unit": "px",
            }],
        }
        outputs[action.action_id] = {
            "source": source, "status": "ok", "data": {"industrial": industrial},
            "metrics": {"measure_distance.industrial.measure_distance.value": index + 1.0},
            "artifacts": {"industrial_result": deepcopy(industrial)},
        }
    run = IndustrialCvRun(
        run_id=run_id, plan_id=plan_id, status="completed", outputs=outputs,
        inputs=tuple(frame.provenance() for frame in inputs.frames),
        traces=tuple({"action_id": action.action_id, "steps": []} for action in actions),
    )
    return IndustrialCvPlanRunResult(plan=plan, run=run, inputs=inputs)


def _staging(repo, run_id):
    target = repo.layout.run_dir(run_id)
    return target.with_name(f".{target.name}.tmp")


def _bytes_or_none(path):
    return path.read_bytes() if path.exists() else None


def _fail_markup_replace(monkeypatch):
    original = Path.replace
    failure = OSError("injected markup publication failure")

    def replace_file(path, target):
        if path.name == ".markup_refs.json.tmp":
            raise failure
        return original(path, target)

    monkeypatch.setattr(Path, "replace", replace_file)
    return failure


def _assert_published(repo, result, stored):
    run = _read_json_object(repo.layout.root / stored.run_ref)
    assert tuple(run["outputs"]) == ("first", "second")
    package = IndustrialMarkupRefPackage.from_dict(
        _read_json_object(repo.layout.root / stored.markup_refs_ref)
    )
    assert [ref.action_id for ref in package.refs] == ["first", "second"]
    assert [ref.properties["value"] for ref in package.refs] == [1.0, 2.0]
    for index, action_id in enumerate(("first", "second")):
        assert run["outputs"][action_id]["source"] == result.inputs.frames[index].provenance()
        source_path = (repo.layout.root / stored.run_ref).parent / run["inputs"][index]["artifact_ref"]
        assert source_path.is_file()
    assert repo.read_manifest().run_refs.count(stored.run_ref) == 1
    assert not _staging(repo, result.run.run_id).exists()
    assert repo.layout.plan_path(result.plan.plan_id).is_file()


@pytest.mark.parametrize("existing", [False, True], ids=["new-store", "existing-run"])
@pytest.mark.parametrize("failure_kind", ["mapper", "serialization", "replace"])
def test_markup_failure_cleans_own_staging_and_retry_preserves_history(
    tmp_path, monkeypatch, existing, failure_kind,
):
    repo = IndustrialRunRepository(IndustrialCvArtifactLayout(tmp_path), "session")
    if existing:
        repo.persist(_result(run_id="kept"))
    history = repo.list_runs()
    manifest_before = _bytes_or_none(repo.layout.manifest_path)
    kept_before = {
        path.relative_to(tmp_path): path.read_bytes()
        for path in repo.layout.run_dir("kept").rglob("*") if path.is_file()
    }
    good = _result()
    bad = replace(good, run=replace(good.run, outputs=deepcopy(good.run.outputs)))
    payload = bad.run.outputs["first"]["data"]["industrial"]
    if failure_kind == "mapper":
        payload["components"] = [{"bbox": {"x": 0, "y": 0, "width": 1, "height": 1}}]
        message = "requires component_id"
    elif failure_kind == "serialization":
        payload["measurements"][0]["confidence"] = float("nan")
        message = "Out of range float"
    else:
        message = "injected markup publication failure"
    before = json.dumps(bad.to_dict(), sort_keys=True)
    mapping_calls = []
    real_mapper = repository_module.map_industrial_run_to_markup_refs

    def observe_mapping(*args, **kwargs):
        stage = _staging(repo, "run_retry")
        assert (stage / "trace.json").is_file()
        source_files = list((stage / "artifacts" / "sources").iterdir())
        assert len(source_files) == 2
        assert all(path.read_bytes().startswith(b"\x89PNG\r\n\x1a\n") for path in source_files)
        mapping_calls.append(True)
        return real_mapper(*args, **kwargs)

    with monkeypatch.context() as fault:
        fault.setattr(repository_module, "map_industrial_run_to_markup_refs", observe_mapping)
        injected = _fail_markup_replace(fault) if failure_kind == "replace" else None
        with pytest.raises(OSError if injected else ValueError, match=message) as error:
            repo.persist(bad)
        if injected:
            assert error.value is injected
    assert mapping_calls == [True]
    assert not _staging(repo, "run_retry").exists()
    assert not repo.layout.run_dir("run_retry").exists()
    assert _bytes_or_none(repo.layout.manifest_path) == manifest_before
    assert json.dumps(bad.to_dict(), sort_keys=True) == before
    assert _read_json_object(repo.layout.plan_path(good.plan.plan_id)) == good.plan.to_dict()
    reopened = IndustrialRunRepository(repo.layout, repo.session_id)
    assert reopened.list_runs() == history
    with pytest.raises(ValueError, match="unknown run_id"):
        reopened._find_run_payload("run_retry")
    for path, content in kept_before.items():
        assert (tmp_path / path).read_bytes() == content
    stored = reopened.persist(good)
    _assert_published(reopened, good, stored)
    assert reopened.list_runs()[:-1] == history


def test_preexisting_staging_is_not_removed(tmp_path):
    repo = IndustrialRunRepository(IndustrialCvArtifactLayout(tmp_path), "session")
    stage = _staging(repo, "run_retry")
    stage.mkdir(parents=True)
    marker = stage / "belongs-to-another-attempt"
    marker.write_bytes(b"keep")
    with pytest.raises(RuntimeError, match="staging directory already exists"):
        repo.persist(_result())
    assert marker.read_bytes() == b"keep"
    assert not repo.layout.run_dir("run_retry").exists()
    assert not repo.layout.manifest_path.exists()


def test_runner_result_retry_after_markup_write_failure(tmp_path, monkeypatch):
    # Real runner/project case; no synthetic successful pipeline output.
    fixture = _result()
    result = IndustrialCvPlanRunner().run_plan(fixture.plan, fixture.inputs, run_id="run_retry")
    assert result.run.status == "completed", result.run.diagnostics
    repo = IndustrialRunRepository(IndustrialCvArtifactLayout(tmp_path), "session")
    with monkeypatch.context() as fault:
        failure = _fail_markup_replace(fault)
        with pytest.raises(OSError) as error:
            repo.persist(result)
        assert error.value is failure
    assert not _staging(repo, "run_retry").exists()
    assert not repo.layout.run_dir("run_retry").exists()
    assert not repo.read_manifest().run_refs
    reopened = IndustrialRunRepository(repo.layout, repo.session_id)
    _assert_published(reopened, result, reopened.persist(result))
