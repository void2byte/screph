"""Explicit opt-in: real main.py, three CPU training runs and held-out evaluation."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from application_test_lab.learning_fixtures import prepare_learning_fixtures


@pytest.mark.skipif(
    os.environ.get("SCREPH_RUN_LEARNING_THREE_TASKS_E2E") != "1",
    reason="Set SCREPH_RUN_LEARNING_THREE_TASKS_E2E=1 for real three-task CPU training",
)
def test_three_tasks_train_and_evaluate_through_main(tmp_path: Path):
    root = Path(__file__).resolve().parents[1]
    archive = Path(
        os.environ.get(
            "SCREPH_PENN_FUDAN_ARCHIVE",
            str(root / ".tmp/learning-three-tasks/PennFudanPed.zip"),
        )
    )
    assert (
        archive.is_file()
    ), f"Download the official Penn-Fudan archive first: {archive}"
    workspace = tmp_path / "learning"
    provenance = prepare_learning_fixtures(workspace, archive)
    assert len(provenance["samples"]) == 24
    report_path = tmp_path / "three-tasks-report.json"
    tasks = ("classification", "detection", "segmentation")
    scenarios = [
        "app.startup.composition",
        "selector.canvas.contract",
        "learning.demo.dataset",
        "learning.model.integration-ui",
    ]
    scenarios.extend(f"learning.training-evaluation.{task}" for task in tasks)
    command = [
        sys.executable,
        "-m",
        "application_test_lab.batch",
        "--project-root",
        str(root),
        "--workspace-root",
        str(workspace),
        "--config-root",
        str(tmp_path / "config"),
        "--report",
        str(report_path),
        "--python",
        sys.executable,
        "--timeout",
        "3600",
    ]
    for scenario in scenarios:
        command.extend(("--scenario", scenario))
    environment = dict(
        os.environ,
        QT_QPA_PLATFORM="offscreen",
        PYTHONUTF8="1",
        OMP_NUM_THREADS="2",
        MKL_NUM_THREADS="2",
    )
    log_path = tmp_path / "three-tasks-process.log"
    with log_path.open("w", encoding="utf-8") as log:
        completed = subprocess.run(
            command,
            cwd=root,
            env=environment,
            stdout=log,
            stderr=subprocess.STDOUT,
            timeout=3660,
            check=False,
        )
    diagnostics = (
        f"Process log: {log_path}\n"
        + log_path.read_text(encoding="utf-8", errors="replace")[-12000:]
    )
    assert report_path.is_file(), diagnostics
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert (
        completed.returncode == 0 and report["status"] == "passed"
    ), diagnostics + repr(report)
    assert report["failed"] == 0 and report["passed"] == len(scenarios)
    results = {item["scenario_id"]: item for item in report["results"]}
    run_ids = set()
    for task in tasks:
        result = results[f"learning.training-evaluation.{task}"]
        assert result["status"] == "passed"
        evidence = result["evidence"]
        assert evidence["task"] == task and evidence["epochs"] == 2
        assert evidence["preview_confirmed"] and evidence["evaluation_confirmed"]
        assert evidence["test_sample_count"] > 0 and evidence["history_rows"] > 0
        assert evidence["sample_count"] == (300 if task == "classification" else 24)
        assert evidence["metrics"] and evidence["test_metrics"]
        assert evidence["model_active"] and evidence["model_id"].startswith("model:")
        assert evidence["evaluation_status"] == "final_test_completed"
        assert evidence["inference_images"] == 1
        assert Path(evidence["inference_screenshot"]).is_file()
        assert Path(evidence["screenshot"]).is_file()
        run_ids.add(evidence["run_id"])
    assert len(run_ids) == 3
