from __future__ import annotations

import os
from pathlib import Path
import io
import json
import subprocess
import sys

import pytest
from PIL import Image

from learning_data import ClassificationDraftStore, ImageClassDefinition
from learning_workspace.demo_dataset import install_flowers_demo
from project_core import ArtifactStore
from training_experiments.worker_protocol import write_worker_event

RUN_FULL_LEARNING_DEMO_E2E = os.environ.get("SCREPH_RUN_LEARNING_DEMO_E2E") == "1"
RUN_LEARNING_AUTOMATION_RUNTIME_E2E = (
    os.environ.get("SCREPH_RUN_LEARNING_AUTOMATION_RUNTIME_E2E") == "1"
)


def test_bundled_flowers_becomes_a_persistent_editable_draft(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "learning"
    workspace.mkdir()
    artifacts_root = workspace / "artifacts"
    artifacts_root.mkdir()
    artifacts = ArtifactStore(artifacts_root)

    installed = install_flowers_demo(workspace, artifacts=artifacts)

    assert installed.created is True
    assert installed.sample_count == 300
    assert installed.class_count == 5
    with ClassificationDraftStore.open(installed.database_path) as store:
        assert [item.name for item in store.list_classes()] == [
            "Daisy",
            "Dandelion",
            "Roses",
            "Sunflowers",
            "Tulips",
        ]
        assert [item.sample_count for item in store.class_statistics()] == [
            60,
            60,
            60,
            60,
            60,
        ]
        samples = store.list_samples(limit=300)
        assert len({sample.content_sha256 for sample in samples}) == 300
        for sample in samples:
            with Image.open(artifacts.resolve_ref(sample.artifact_ref)) as image:
                assert image.mode == "RGB"
                assert max(image.size) <= 320 and min(image.size) >= 100
                assert image.size == (sample.width, sample.height)
        first = next(
            item
            for item in store.list_samples(limit=300)
            if item.state.label_id == "class:flowers-daisy"
        )
        store.set_label(
            (first.sample_id,),
            "class:flowers-dandelion",
            expected_revision=store.revision,
        )
        edited_revision = store.revision

    reopened = install_flowers_demo(workspace, artifacts=artifacts)

    assert reopened.created is False
    with ClassificationDraftStore.open(reopened.database_path) as store:
        assert store.revision == edited_revision
        assert [item.sample_count for item in store.class_statistics()] == [
            59,
            61,
            60,
            60,
            60,
        ]


def test_demo_install_recovers_an_uncommitted_partial_database(tmp_path: Path) -> None:
    workspace = tmp_path / "learning"
    dataset_dir = workspace / "datasets" / "flowers-mini"
    dataset_dir.mkdir(parents=True)
    database = dataset_dir / "draft.sqlite3"
    with ClassificationDraftStore.create(
        database,
        draft_id="dataset:demo-flowers-mini",
        name="Interrupted demo",
    ) as partial:
        partial.add_classes(
            (ImageClassDefinition("class:partial", "Partial", "#777777"),),
            expected_revision=partial.revision,
        )
    artifacts = ArtifactStore(workspace / "artifacts")

    installed = install_flowers_demo(workspace, artifacts=artifacts)

    assert installed.created is True
    assert (dataset_dir / "install-receipt.json").is_file()
    with ClassificationDraftStore.open(database) as recovered:
        assert recovered.summary().sample_count == 300
        assert [item.name for item in recovered.list_classes()] == [
            "Daisy",
            "Dandelion",
            "Roses",
            "Sunflowers",
            "Tulips",
        ]


def test_ml_worker_protocol_is_utf8_independent_of_windows_console_code_page() -> None:
    stream = io.BytesIO()

    write_worker_event(
        {
            "event": "phase",
            "phase": "preparing_base_model",
            "message": "Готовим точное начальное состояние модели…",
        },
        stream=stream,
    )

    payload = stream.getvalue()
    assert payload.endswith(b"\n")
    assert json.loads(payload.decode("utf-8"))["message"].startswith("Готовим")


@pytest.mark.skipif(
    not RUN_FULL_LEARNING_DEMO_E2E,
    reason=(
        "Starts the complete Selector window and two real Torch CPU training runs; "
        "set SCREPH_RUN_LEARNING_DEMO_E2E=1 for the explicit E2E pass."
    ),
)
def test_full_selector_f8_edits_demo_dataset_and_runs_two_training_scenarios(
    tmp_path: Path,
) -> None:
    report_path = tmp_path / "learning-demo-e2e-report.json"
    workspace = tmp_path / "learning"
    config_root = tmp_path / "config"
    environment = os.environ.copy()
    environment["QT_QPA_PLATFORM"] = "offscreen"
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "application_test_lab.batch",
            "--project-root",
            str(Path(__file__).resolve().parents[1]),
            "--config-root",
            str(config_root),
            "--workspace-root",
            str(workspace),
            "--report",
            str(report_path),
            "--python",
            sys.executable,
            "--scenario",
            "app.startup.composition",
            "--scenario",
            "voice.runtime.contract",
            "--scenario",
            "selector.canvas.contract",
            "--scenario",
            "selector.annotation.tools",
            "--scenario",
            "roi.workspace.contract",
            "--scenario",
            "learning.demo.dataset",
            "--scenario",
            "learning.canvas-region-to-dataset",
            "--scenario",
            "learning.roi-result-to-dataset",
            "--scenario",
            "learning.demo.edit-label",
            "--scenario",
            "learning.runtime.probe",
            "--scenario",
            "learning.training.f8-suite",
        ],
        cwd=Path(__file__).resolve().parents[1],
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=360,
        check=False,
    )
    diagnostics = (
        f"exit={completed.returncode}\n"
        f"stdout:\n{completed.stdout[-8000:]}\n"
        f"stderr:\n{completed.stderr[-8000:]}"
    )
    assert report_path.is_file(), diagnostics
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert completed.returncode == 0, diagnostics + "\nreport=" + repr(report)
    assert report["format"] == "screph.application-test-run-report.v1"
    assert report["status"] == "passed"
    assert report["passed"] == 11
    assert report["failed"] == 0
    results = {item["scenario_id"]: item for item in report["results"]}
    assert results["learning.demo.dataset"]["evidence"]["sample_count"] == 300
    edit = results["learning.demo.edit-label"]["evidence"]
    assert edit["revision_after"] == edit["revision_before"] + 1
    assert (
        results["learning.canvas-region-to-dataset"]["evidence"][
            "canvas_source_preserved"
        ]
        is True
    )
    assert (
        results["learning.roi-result-to-dataset"]["evidence"]["canvas_source_preserved"]
        is True
    )
    training = results["learning.training.f8-suite"]["evidence"]
    assert len(training["run_ids"]) == 2
    assert all(run_id.startswith("run:") for run_id in training["run_ids"])
    assert training["history_rows"] >= 2
    assert results["roi.workspace.contract"]["status"] == "passed"
    assert results["voice.runtime.contract"]["evidence"]["microphone_accessed"] is False


def test_full_selector_demo_e2e_is_explicitly_gated() -> None:
    source = Path(__file__).read_text(encoding="utf-8")
    assert "SCREPH_RUN_LEARNING_DEMO_E2E" in source
    assert "SCREPH_RUN_LEARNING_AUTOMATION_RUNTIME_E2E" in source
    assert "application_test_lab.batch" in source
    assert "learning.training.f8-suite" in source
    assert "learning.training-candidate.automation-runtime" in source


@pytest.mark.skipif(
    not RUN_LEARNING_AUTOMATION_RUNTIME_E2E,
    reason=(
        "Runs a real CPU training candidate and its persistent inference worker; "
        "set SCREPH_RUN_LEARNING_AUTOMATION_RUNTIME_E2E=1 explicitly."
    ),
)
def test_training_candidate_runs_through_the_live_automation_runtime(
    tmp_path: Path,
) -> None:
    report_path = tmp_path / "learning-automation-runtime-report.json"
    environment = os.environ.copy()
    environment["QT_QPA_PLATFORM"] = "offscreen"
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "application_test_lab.batch",
            "--project-root",
            str(Path(__file__).resolve().parents[1]),
            "--config-root",
            str(tmp_path / "config"),
            "--workspace-root",
            str(tmp_path / "learning"),
            "--report",
            str(report_path),
            "--python",
            sys.executable,
            "--timeout",
            "300",
            "--scenario",
            "learning.training-candidate.automation-runtime",
        ],
        cwd=Path(__file__).resolve().parents[1],
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=330,
        check=False,
    )
    diagnostics = (
        f"exit={completed.returncode}\n"
        f"stdout:\n{completed.stdout[-8000:]}\n"
        f"stderr:\n{completed.stderr[-8000:]}"
    )
    assert report_path.is_file(), diagnostics
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert completed.returncode == 0, diagnostics + "\nreport=" + repr(report)
    assert report["status"] == "passed"
    result = report["results"][0]
    assert result["scenario_id"] == ("learning.training-candidate.automation-runtime")
    evidence = result["evidence"]
    assert evidence["model_kind"] == "candidate"
    assert evidence["runtime_state"] == "finished"
    assert evidence["frames_processed"] == 1
    assert evidence["terminal_receipt"] is True
    assert evidence["prediction_count"] >= 1
