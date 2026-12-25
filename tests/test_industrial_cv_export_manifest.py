from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np
import pytest

from screen_selector.cv.industrial.domain.actions import (
    IndustrialAction,
    IndustrialActionStep,
)
from screen_selector.cv.industrial.domain.coordinates import SpatialContract
from screen_selector.cv.industrial.domain.inputs import IndustrialInputBundle
from screen_selector.cv.industrial.domain.plans import IndustrialCvPlan
from screen_selector.cv.industrial.domain.review import IndustrialReviewDecision
from screen_selector.cv.industrial.execution.runner import (
    IndustrialCvPlanRunner,
    IndustrialCvPlanRunnerConfig,
)
from screen_selector.cv.industrial.store import IndustrialCvRunStore


def _scene() -> np.ndarray:
    image = np.zeros((96, 96, 3), dtype=np.uint8)
    cv2.rectangle(image, (18, 20), (72, 70), (255, 255, 255), -1)
    return image


def _svg_plan(plan_id: str) -> IndustrialCvPlan:
    return IndustrialCvPlan(
        plan_id=plan_id,
        spatial=SpatialContract(mm_per_pixel=0.2),
        actions=(
            IndustrialAction(
                action_id=f"{plan_id}-action",
                action_type="terminal_test",
                source_ref="current",
                steps=(
                    IndustrialActionStep(
                        id="threshold",
                        step_type="threshold_mask",
                        params={"method": "fixed", "threshold": 1},
                    ),
                    IndustrialActionStep(
                        id="contours",
                        step_type="find_contours",
                        params={"area_min": 1.0},
                    ),
                    IndustrialActionStep(
                        id="export",
                        step_type="export_vector",
                        params={
                            "format": "svg",
                            "units": "mm",
                            "artifact_key": "vector_export",
                        },
                    ),
                ),
            ),
        ),
    )


def _gcode_plan(plan_id: str) -> IndustrialCvPlan:
    return IndustrialCvPlan(
        plan_id=plan_id,
        spatial=SpatialContract(mm_per_pixel=0.2),
        actions=(
            IndustrialAction(
                action_id=f"{plan_id}-action",
                action_type="terminal_test",
                source_ref="current",
                steps=(
                    IndustrialActionStep(
                        id="threshold",
                        step_type="threshold_mask",
                        params={"method": "fixed", "threshold": 1},
                    ),
                    IndustrialActionStep(
                        id="contours",
                        step_type="find_contours",
                        params={"area_min": 1.0},
                    ),
                    IndustrialActionStep(
                        id="export",
                        step_type="export_gcode_basic",
                        params={
                            "units": "mm",
                            "safe_z": 5.0,
                            "cut_z": -1.0,
                            "feed_rate": 300.0,
                            "spindle": False,
                            "artifact_key": "gcode_export",
                        },
                    ),
                ),
            ),
        ),
    )


def _run(plan: IndustrialCvPlan, *, run_id: str):
    return IndustrialCvPlanRunner(
        IndustrialCvPlanRunnerConfig(allow_side_effect_steps=True)
    ).run_plan(
        plan,
        IndustrialInputBundle.from_frames({"current": _scene()}),
        run_id=run_id,
    )


def _store(tmp_path: Path) -> IndustrialCvRunStore:
    return IndustrialCvRunStore.at(
        tmp_path / "industrial_cv",
        session_id="session_export_manifest",
    )


def test_industrial_export_manifest_blocks_write_while_workflow_not_ready(tmp_path):
    store = _store(tmp_path)
    result = _run(_svg_plan("export-svg"), run_id="run_export_svg")
    store.persist(result)

    assert hasattr(store, "write_export_manifest")
    with pytest.raises(ValueError, match="industrial_core_workflow_not_ready"):
        store.write_export_manifest(
            run_id="run_export_svg",
            artifact_keys=("vector_export",),
            require_review=False,
        )

    assert not (store.layout.exports_dir / "export_manifest.json").exists()


def test_industrial_export_manifest_writes_contract_and_artifact_refs_with_explicit_bypass(
    tmp_path,
):
    store = _store(tmp_path)
    result = _run(_svg_plan("export-svg"), run_id="run_export_svg")
    stored = store.persist(result)

    manifest_ref = store.write_export_manifest(
        run_id="run_export_svg",
        artifact_keys=("vector_export",),
        require_review=False,
        allow_workflow_not_ready=True,
    )

    manifest_path = store.layout.root / manifest_ref
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    run_payload = json.loads(
        (store.layout.root / stored.run_ref).read_text(encoding="utf-8")
    )
    artifact = run_payload["outputs"]["export-svg-action"]["artifacts"]["vector_export"]

    assert manifest_path.name == "export_manifest.json"
    assert manifest_path.parent.name == "exports"
    assert payload["schema_version"] == "industrial-cv-export-manifest.v1"
    assert payload["session_id"] == "session_export_manifest"
    assert payload["run_id"] == "run_export_svg"
    assert payload["run_ref"] == stored.run_ref
    assert payload["plan_ref"] == stored.plan_ref
    assert payload["source_refs"] == ["current"]
    assert payload["review_required"] is False
    assert payload["metadata"]["workflow_bypass"] is True
    assert payload["metadata"]["workflow_status"]["workflow_ready"] is False
    assert payload["metadata"]["workflow_status"]["blocked_reason"] == (
        "industrial_core_workflow_not_ready"
    )
    assert payload["artifacts"][0]["artifact_key"] == "vector_export"
    assert payload["artifacts"][0]["ref"] == artifact["path"]
    assert payload["artifacts"][0]["format"] == artifact["format"]
    assert payload["artifacts"][0]["media_type"] == artifact["media_type"]


def test_industrial_export_manifest_rejects_unknown_run_id(tmp_path):
    store = _store(tmp_path)

    with pytest.raises(ValueError, match="unknown run_id"):
        store.write_export_manifest(
            run_id="missing-run",
            artifact_keys=("vector_export",),
            require_review=False,
        )


def test_industrial_export_manifest_requires_review_decision_before_write(tmp_path):
    store = _store(tmp_path)
    result = _run(_gcode_plan("export-gcode"), run_id="run_export_gcode")
    stored = store.persist(result)

    with pytest.raises(ValueError, match="review_required"):
        store.write_export_manifest(
            run_id="run_export_gcode",
            artifact_keys=("gcode_export",),
            require_review=True,
        )

    run_payload = json.loads(
        (store.layout.root / stored.run_ref).read_text(encoding="utf-8")
    )
    artifact_ref = run_payload["outputs"]["export-gcode-action"]["artifacts"][
        "gcode_export"
    ]["path"]
    decision = IndustrialReviewDecision(
        decision_id="review_export_000001",
        run_id="run_export_gcode",
        run_ref=stored.run_ref,
        artifact_ref=artifact_ref,
        decision="accepted",
        notes="ok",
        training_performed_by_screph=False,
    )
    review = store.append_review_decision(
        decision,
    )

    manifest_ref = store.write_export_manifest(
        run_id="run_export_gcode",
        artifact_keys=("gcode_export",),
        require_review=True,
        allow_workflow_not_ready=True,
    )
    payload = json.loads((store.layout.root / manifest_ref).read_text(encoding="utf-8"))

    assert payload["review_required"] is True
    assert review.metadata["workflow_bypass"] is False
    assert review.metadata["decision_scope"] == "candidate_evidence"
    assert payload["metadata"]["workflow_bypass"] is True
    assert payload["review_decision_ref"].endswith("review/decisions.jsonl")
    assert payload["artifacts"][0]["artifact_key"] == "gcode_export"
    assert payload["artifacts"][0]["media_type"] == "text/plain"
