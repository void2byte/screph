"""Reject an invalid store binding before publishing any plan or run files."""

from __future__ import annotations

import json

import numpy as np
import pytest

from screen_selector.cv.industrial.domain.actions import IndustrialAction, IndustrialActionStep
from screen_selector.cv.industrial.domain.inputs import IndustrialInputBundle
from screen_selector.cv.industrial.domain.plans import IndustrialCvPlan
from screen_selector.cv.industrial.domain.runs import IndustrialCvRun
from screen_selector.cv.industrial.execution.runner import IndustrialCvPlanRunResult
from screen_selector.cv.industrial.store import IndustrialCvRunStore


def _result(run_id, plan_id="plan"):
    # Typed persistence input, not a claim that the CV pipeline was executed.
    inputs = IndustrialInputBundle.from_frames({"frame": np.zeros((4, 4, 3), dtype=np.uint8)})
    plan = IndustrialCvPlan(plan_id=plan_id, actions=(IndustrialAction(
        action_id="count", action_type="count_parts", source_ref="frame",
        steps=(
            IndustrialActionStep("threshold", "threshold_mask", {"threshold": 127}),
            IndustrialActionStep("find", "find_contours", {"area_min": 1.0}),
            IndustrialActionStep("measure", "measure_contour", {"selection_policy": "all"}),
            IndustrialActionStep("emit", "emit_result"),
        ),
    ),))
    run = IndustrialCvRun(
        run_id=run_id, plan_id=plan_id, status="completed",
        inputs=(inputs.frames[0].provenance(),),
        outputs={"count": {"data": {"industrial": {"measurements": []}}}},
    )
    return IndustrialCvPlanRunResult(plan=plan, run=run, inputs=inputs)


def _tree(root):
    return {
        path.relative_to(root).as_posix(): path.read_bytes() if path.is_file() else None
        for path in root.rglob("*")
    }


@pytest.mark.parametrize("plan_id", ["plan", "new-plan"], ids=["existing-plan", "new-plan"])
def test_wrong_session_cannot_publish_or_block_corrected_retry(tmp_path, plan_id):
    store = IndustrialCvRunStore.at(tmp_path, session_id="owner-session")
    first = store.persist(_result("first"))
    pending = _result("next", plan_id)
    before = _tree(tmp_path)
    wrong = IndustrialCvRunStore.at(tmp_path, session_id="other-session")

    with pytest.raises(ValueError, match="session_id"):
        wrong.persist(pending)

    assert _tree(tmp_path) == before
    assert not store.layout.run_dir("next").exists()
    assert not (store.layout.run_dir("next").parent / ".next.tmp").exists()
    assert store.read_manifest().run_refs == (first.run_ref,)
    # Same result and run ID, only the store binding is corrected.
    reopened = IndustrialCvRunStore.at(tmp_path, session_id="owner-session")
    saved = reopened.persist(pending)
    assert reopened.read_manifest().run_refs == (first.run_ref, saved.run_ref)
    assert [row["run_id"] for row in reopened.list_runs()] == ["first", "next"]
    for path, content in before.items():
        if path != store.layout.manifest_path.relative_to(tmp_path).as_posix():
            assert _tree(tmp_path)[path] == content


@pytest.mark.parametrize("corruption", ["invalid-json", "unsupported-schema"])
def test_invalid_manifest_does_not_leave_a_published_run(tmp_path, corruption):
    store = IndustrialCvRunStore.at(tmp_path, session_id="session")
    store.persist(_result("first"))
    manifest_path = store.layout.manifest_path
    original = manifest_path.read_bytes()
    if corruption == "invalid-json":
        manifest_path.write_bytes(b"{broken")
    else:
        payload = json.loads(original)
        payload["schema_version"] = "unsupported"
        manifest_path.write_text(json.dumps(payload), encoding="utf-8")
    before = _tree(tmp_path)
    pending = _result("next", "new-plan")

    with pytest.raises(ValueError):
        store.persist(pending)

    assert _tree(tmp_path) == before
    # Repair the manifest, not orphaned run files, then retry the exact result.
    manifest_path.write_bytes(original)
    saved = store.persist(pending)
    assert store.read_manifest().run_refs[-1] == saved.run_ref
    assert [row["run_id"] for row in store.list_runs()] == ["first", "next"]


def test_first_persist_still_initializes_store_and_prevents_overwrite(tmp_path):
    root = tmp_path / "new-store"
    store = IndustrialCvRunStore.at(root, session_id="session")
    result = _result("first")
    assert not root.exists()

    saved = store.persist(result)

    manifest = store.read_manifest()
    assert manifest.session_id == "session"
    assert manifest.run_refs == (saved.run_ref,)
    assert json.loads((root / saved.run_ref).read_text(encoding="utf-8"))["run_id"] == "first"
    before = _tree(root)
    with pytest.raises(FileExistsError):
        store.persist(result)
    assert _tree(root) == before
