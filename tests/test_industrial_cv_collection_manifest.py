from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest

from screen_selector.cv.industrial.domain.actions import (
    IndustrialAction,
    IndustrialActionStep,
)
from screen_selector.cv.industrial.domain.inputs import IndustrialInputBundle
from screen_selector.cv.industrial.domain.plans import IndustrialCvPlan
from screen_selector.cv.industrial.domain.review import IndustrialReviewDecision
from screen_selector.cv.industrial.execution.runner import IndustrialCvPlanRunner
from screen_selector.cv.industrial.store import IndustrialCvRunStore


def _store(tmp_path: Path) -> IndustrialCvRunStore:
    return IndustrialCvRunStore.at(
        tmp_path / "industrial_cv",
        session_id="session_collection_manifest",
    )


def _image() -> np.ndarray:
    image = np.zeros((48, 80, 3), dtype=np.uint8)
    cv2.rectangle(image, (10, 8), (38, 30), (255, 255, 255), -1)
    return image


def _plan() -> IndustrialCvPlan:
    return IndustrialCvPlan(
        plan_id="plan_collection_0001",
        actions=(
            IndustrialAction(
                action_id="action_collection",
                action_type="collection_test",
                source_ref="frame_1",
                steps=(
                    IndustrialActionStep(
                        id="threshold",
                        step_type="threshold_mask",
                        params={"method": "fixed", "threshold": 100},
                    ),
                    IndustrialActionStep(id="contours", step_type="find_contours"),
                    IndustrialActionStep(id="measure", step_type="measure_contour"),
                    IndustrialActionStep(id="emit", step_type="emit_result"),
                ),
            ),
        ),
    )


def _missing_input_plan() -> IndustrialCvPlan:
    return IndustrialCvPlan(
        plan_id="plan_collection_missing_input",
        actions=(
            IndustrialAction(
                action_id="action_missing_input",
                action_type="collection_test",
                source_ref="missing_frame",
                steps=(IndustrialActionStep(id="emit", step_type="emit_result"),),
            ),
        ),
    )


def _persist_run(store: IndustrialCvRunStore) -> None:
    result = IndustrialCvPlanRunner().run_plan(
        _plan(),
        IndustrialInputBundle.from_frames({"frame_1": _image()}),
        run_id="run_collection_0001",
    )
    assert result.run.status == "completed"
    store.persist(result)


def _persist_failed_run(store: IndustrialCvRunStore) -> None:
    result = IndustrialCvPlanRunner().run_plan(
        _missing_input_plan(),
        IndustrialInputBundle.from_frames({"other_frame": _image()}),
        run_id="run_collection_failed_0001",
    )
    assert result.run.status == "failed"
    store.persist(result)


def _append_report_review(
    store: IndustrialCvRunStore,
    *,
    decision_id: str,
    run_id: str,
    run_ref: str,
    notes: str = "checked",
) -> IndustrialReviewDecision:
    return store.append_review_decision(
        IndustrialReviewDecision(
            decision_id=decision_id,
            run_id=run_id,
            run_ref=run_ref,
            artifact_ref="artifacts/report.json",
            decision="accepted",
            notes=notes,
            training_performed_by_screph=False,
        ),
    )


def test_collection_manifest_exports_contract_for_unreviewed_samples(tmp_path):
    store = _store(tmp_path)
    module = importlib.import_module(
        "screen_selector.cv.industrial.domain.collection"
    )
    manifest_cls = getattr(module, "IndustrialCollectionManifest")
    assert manifest_cls.__name__ == "IndustrialCollectionManifest"
    assert hasattr(store, "write_collection_manifest")
    assert hasattr(store, "read_collection_manifest")
    _persist_run(store)

    manifest_ref = store.write_collection_manifest(
        run_id="run_collection_0001",
        label_trust="unreviewed",
    )
    manifest_path = store.layout.root / manifest_ref
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))

    assert manifest_path.name == "collection_manifest.json"
    assert manifest_path.parent.name == "collection"
    assert payload["schema_version"] == "industrial-cv-collection.v1"

    sample = payload["sample"]
    assert sample["sample_id"]
    assert sample["run_id"] == "run_collection_0001"
    assert sample["run_ref"] == "runs/run_collection_0001/run.json"
    assert sample["plan_ref"] == "plans/plan_collection_0001.json"
    assert sample["source_refs"] == ["frame_1"]
    assert sample["trace_ref"] == "runs/run_collection_0001/trace.json"
    assert sample["diagnostics_ref"] == "runs/run_collection_0001/diagnostics.jsonl"
    assert sample["report_ref"] == "runs/run_collection_0001/artifacts/report.json"
    assert sample["label_trust"] == "unreviewed"
    assert sample["usable_for_ml"] is False
    assert sample["training_performed_by_screph"] is False
    assert payload["metadata"]["collection_scope"] == "collection_only"
    assert payload["metadata"]["workflow_bypass"] is False
    assert payload["metadata"]["workflow_status"]["blocked_reason"] == (
        "industrial_core_workflow_not_ready"
    )

    stored = store.read_collection_manifest()
    assert stored.to_dict() == payload


def test_collection_manifest_rejects_reviewed_without_accepted_decision(tmp_path):
    store = _store(tmp_path)
    _persist_run(store)

    with pytest.raises(ValueError, match="accepted review decision"):
        store.write_collection_manifest(
            run_id="run_collection_0001",
            label_trust="reviewed",
        )


def test_collection_manifest_blocks_reviewed_while_workflow_not_ready(tmp_path):
    store = _store(tmp_path)
    _persist_run(store)
    _append_report_review(
        store,
        decision_id="review_collection_blocked_0001",
        run_id="run_collection_0001",
        run_ref="runs/run_collection_0001/run.json",
    )

    with pytest.raises(ValueError, match="industrial_core_workflow_not_ready"):
        store.write_collection_manifest(
            run_id="run_collection_0001",
            label_trust="reviewed",
        )

    assert not (store.layout.collection_dir / "collection_manifest.json").exists()


def test_collection_manifest_accepts_reviewed_only_with_accepted_review(tmp_path):
    store = _store(tmp_path)
    _persist_run(store)
    _append_report_review(
        store,
        decision_id="review_collection_0001",
        run_id="run_collection_0001",
        run_ref="runs/run_collection_0001/run.json",
    )

    manifest_ref = store.write_collection_manifest(
        run_id="run_collection_0001",
        label_trust="reviewed",
        allow_workflow_not_ready=True,
    )
    payload = json.loads((store.layout.root / manifest_ref).read_text(encoding="utf-8"))

    assert payload["schema_version"] == "industrial-cv-collection.v1"
    assert payload["sample"]["label_trust"] == "reviewed"
    assert payload["sample"]["usable_for_ml"] is True
    assert payload["sample"]["training_performed_by_screph"] is False
    assert payload["metadata"]["collection_scope"] == "collection_only"
    assert payload["metadata"]["workflow_bypass"] is True
    assert payload["metadata"]["workflow_status"]["blocked_reason"] == (
        "industrial_core_workflow_not_ready"
    )


def test_collection_manifest_rejects_reviewed_failed_run_even_with_review(tmp_path):
    store = _store(tmp_path)
    _persist_failed_run(store)
    _append_report_review(
        store,
        decision_id="review_collection_failed_0001",
        run_id="run_collection_failed_0001",
        run_ref="runs/run_collection_failed_0001/run.json",
        notes="accepted report for failed run",
    )

    with pytest.raises(ValueError, match="requires a completed run"):
        store.write_collection_manifest(
            run_id="run_collection_failed_0001",
            label_trust="reviewed",
        )


def test_collection_manifest_rejects_training_flag_true():
    module = importlib.import_module(
        "screen_selector.cv.industrial.domain.collection"
    )
    manifest_cls = getattr(module, "IndustrialCollectionManifest")

    with pytest.raises(ValueError, match="must not mark training_performed_by_screph"):
        manifest_cls.from_dict(
            {
                "schema_version": "industrial-cv-collection.v1",
                "session_id": "session_collection_manifest",
                "samples": [],
                "training_performed_by_screph": True,
            }
        )


def test_collection_manifest_does_not_require_ml_dependencies(monkeypatch, tmp_path):
    blocked = {"torch", "tensorflow", "sklearn", "transformers", "ultralytics"}
    preexisting_modules = set(sys.modules)
    imported: list[str] = []
    original_import = __import__

    def guarded_import(name, globals=None, locals=None, fromlist=(), level=0):
        root_name = name.split(".", 1)[0]
        imported.append(root_name)
        if root_name in blocked:
            raise AssertionError(f"unexpected ML dependency import: {root_name}")
        return original_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr("builtins.__import__", guarded_import)
    module = importlib.import_module(
        "screen_selector.cv.industrial.domain.collection"
    )
    store_module = importlib.import_module("screen_selector.cv.industrial.store")

    store = _store(tmp_path)
    _persist_run(store)
    if hasattr(module, "IndustrialCollectionManifest"):
        getattr(module, "IndustrialCollectionManifest")
    if hasattr(store_module, "IndustrialCvRunStore"):
        store.write_collection_manifest(
            run_id="run_collection_0001",
            label_trust="unreviewed",
        )

    assert blocked.isdisjoint(set(imported))
    newly_loaded_modules = set(sys.modules).difference(preexisting_modules)
    assert blocked.isdisjoint(newly_loaded_modules)
