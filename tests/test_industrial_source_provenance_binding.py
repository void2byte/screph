"""Persist source pixels only when they match the run's declared provenance."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
import json

import cv2
import numpy as np
import pytest

from screen_selector.cv.industrial.domain.actions import IndustrialAction, IndustrialActionStep
from screen_selector.cv.industrial.domain.inputs import IndustrialFrameInput, IndustrialInputBundle
from screen_selector.cv.industrial.domain.plans import IndustrialCvPlan
from screen_selector.cv.industrial.domain.runs import IndustrialCvRun
from screen_selector.cv.industrial.execution.runner import IndustrialCvPlanRunResult
from screen_selector.cv.industrial.store import IndustrialCvPersistenceError, IndustrialCvRunStore


def _result(run_id="run"):
    # Typed persistence fixture: no CV execution is claimed here.
    inputs = IndustrialInputBundle(tuple(
        IndustrialFrameInput(role, np.full((4, 5, 3), value, dtype=np.uint8))
        for role, value in (("source", 11), ("reference", 17))
    ))
    plan = IndustrialCvPlan("plan", (IndustrialAction(
        "inspect", "reference_check", "source", steps=(IndustrialActionStep(
            "compare", "reference_diff", {"reference_ref": "reference", "alignment": "none"},
        ),),
    ),))
    records = tuple(frame.provenance() for frame in inputs.frames)
    run = IndustrialCvRun(
        run_id, plan.plan_id, "completed", inputs=records,
        outputs={"inspect": {"source": records[0]}},
        traces=({"action_id": "inspect", "source": records[0], "references": [records[1]]},),
    )
    return IndustrialCvPlanRunResult(plan, run, inputs)


def _assert_saved_sources(store, result, stored):
    run_path = store.layout.root / stored.run_ref
    payload = json.loads(run_path.read_text(encoding="utf-8"))
    for action_id, output in result.run.outputs.items():
        assert payload["outputs"][action_id]["source"] == output["source"]
    for record in payload["inputs"]:
        encoded = np.frombuffer((run_path.parent / record["artifact_ref"]).read_bytes(), dtype=np.uint8)
        decoded = cv2.imdecode(encoded, cv2.IMREAD_UNCHANGED)
        assert decoded is not None
        restored = IndustrialFrameInput(record["source_ref"], decoded)
        assert restored.content_hash == record["content_hash"]
        assert list(decoded.shape) == record["shape"]
        assert str(decoded.dtype) == record["dtype"]
        np.testing.assert_array_equal(decoded, result.inputs.get(record["source_ref"]).image)


@pytest.mark.parametrize("role", ["source", "reference"])
@pytest.mark.parametrize("mismatch", ["pixels", "content_hash", "shape", "dtype", "missing_hash"])
def test_conflicting_source_provenance_is_not_published_and_retry_works(tmp_path, role, mismatch):
    store = IndustrialCvRunStore.at(tmp_path, session_id="session")
    store.persist(_result("kept"))
    history = {path.relative_to(tmp_path): path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()}
    correct = _result()
    if mismatch == "pixels":
        # A different bundle can reuse the same source names, sizes and dtypes.
        pending = replace(correct, inputs=IndustrialInputBundle(tuple(
            IndustrialFrameInput(frame.source_ref, np.full_like(frame.image, 203))
            if frame.source_ref == role else frame
            for frame in correct.inputs.frames
        )))
    else:
        records = deepcopy(correct.run.inputs)
        record = next(item for item in records if item["source_ref"] == role)
        if mismatch == "missing_hash":
            record.pop("content_hash")
        else:
            record[mismatch] = {"content_hash": "sha256:" + "0" * 64, "shape": [5, 4, 3], "dtype": "uint16"}[mismatch]
        pending = replace(correct, run=replace(correct.run, inputs=records))
    before = deepcopy(pending.to_dict())

    with pytest.raises(IndustrialCvPersistenceError, match="source_artifact_write_failed") as error:
        store.persist(pending)

    assert "does not match run provenance" in error.value.diagnostic.found["error"]
    assert repr(role) in error.value.diagnostic.found["error"]
    assert pending.to_dict() == before
    assert not store.layout.run_dir("run").exists()
    assert not store.layout.run_dir("run").with_name(".run.tmp").exists()
    assert {path.relative_to(tmp_path): path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()} == history
    # Retry the unmodified result under the same ID, without repairing run files.
    reopened = IndustrialCvRunStore.at(tmp_path, session_id="session")
    stored = reopened.persist(correct)
    _assert_saved_sources(reopened, correct, stored)
    assert reopened.read_manifest().run_refs.count(stored.run_ref) == 1


@pytest.mark.parametrize("reverse_frames", [False, True])
def test_equal_pixels_in_distinct_input_objects_remain_valid(tmp_path, reverse_frames):
    result = _result()
    frames = tuple(IndustrialFrameInput(frame.source_ref, frame.image.copy()) for frame in result.inputs.frames)
    if reverse_frames:
        frames = frames[::-1]
    # An unused, PNG-incompatible input must not become a used source.
    inputs = IndustrialInputBundle((*frames, IndustrialFrameInput("unused", np.ones((2, 2), dtype=np.float32))))
    result = replace(result, inputs=inputs)
    store = IndustrialCvRunStore.at(tmp_path, session_id="session")

    stored = store.persist(result)

    _assert_saved_sources(store, result, stored)
    assert store.read_manifest().source_refs == ("source", "reference")


def test_real_count_parts_result_rejects_rebound_source_before_persistence(tmp_path):
    from screen_selector.cv.industrial.planning.presets import IndustrialPresetRequest, build_industrial_preset
    from screen_selector.cv.industrial.run_service import IndustrialRunRequest, execute_industrial_run_request

    image = np.zeros((32, 40, 3), dtype=np.uint8)
    image[10:20, 12:22] = 255
    inputs = IndustrialInputBundle.from_frames({"frame": image})
    plan = build_industrial_preset(IndustrialPresetRequest(
        preset_id="count_parts", plan_id="count", action_id="count", source_ref="frame",
        roi={"space": "image_px", "x": 4, "y": 3, "w": 30, "h": 24},
    ))
    result = execute_industrial_run_request(IndustrialRunRequest(plan, inputs, "count-run")).result
    assert result.run.status == "completed", result.run.diagnostics
    assert result.run.outputs["count"]["metrics"]["measure_contour.industrial.measure_contour.count"] == 1
    rebound = replace(result, inputs=IndustrialInputBundle.from_frames({"frame": np.zeros_like(image)}))
    store = IndustrialCvRunStore.at(tmp_path, session_id="session")

    with pytest.raises(IndustrialCvPersistenceError, match="source_artifact_write_failed"):
        store.persist(rebound)

    assert not store.read_manifest().run_refs
    stored = store.persist(result)
    _assert_saved_sources(store, result, stored)
