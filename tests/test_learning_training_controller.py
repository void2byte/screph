from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QColor, QImage
import pytest

from learning_data import (
    ClassificationDraftStore,
    FrozenClassificationVersion,
    MediaSourceKind,
    ImageClassDefinition,
    ImageSampleImport,
)
from learning_workspace.training_controller import (
    ImageTrainingController,
    TrainingEnvironmentProbeResult,
)
from learning_workspace.training_panel import TrainingLaunchRequest
from learning_workspace.training_process_lane import TrainingProcessRequest, TrainingProcessResult
from learning_workspace.training_process_worker import TrainingProcessWorker
from project_core import ArtifactStore
from tests.learning_training_fixtures import freeze_synthetic_dataset
from training_experiments.run_control import RunControlStore
from training_experiments import FrozenVisionExperiment
from training_experiments.execution import TrainingExecutionRequest
from training_experiments.run_control.supervisor import read_supervisor_spec
from training_experiments.detection_worker import (
    WORKER_SPEC_FORMAT as DETECTION_WORKER_SPEC_FORMAT,
)
from training_experiments.classification_worker import (
    PREPROCESSING_PREVIEW_SPEC_FORMAT as CLASSIFICATION_PREVIEW_SPEC_FORMAT,
)
from training_experiments.detection_worker import (
    PREPROCESSING_PREVIEW_SPEC_FORMAT as DETECTION_PREVIEW_SPEC_FORMAT,
)


@pytest.mark.parametrize("operation", ["confirm", "refresh", "ray-preflight"])
def test_preview_launch_failure_releases_the_training_state(
    qtbot, tmp_path, monkeypatch, operation,
):
    controller = ImageTrainingController(program_mode_provider=lambda: "general", workspace_root=tmp_path)
    controller._request = TrainingLaunchRequest(
        task_ref="classification.single_label.v1",
        database_path=str(tmp_path / "draft.sqlite3"),
        artifact_root=str(tmp_path), draft_id="dataset:test", expected_revision=1,
        architecture="mobilenet_v3_small", pretrained=False, epochs=1,
        batch_size=2, learning_rate=0.001, image_size=64,
        validation_fraction=0.2, test_fraction=0.1, seed=42,
        device="cpu", augmentation=False,
        execution=TrainingExecutionRequest(
            executor="ray" if operation == "ray-preflight" else "local",
            ray_dashboard_url="http://127.0.0.1:8265",
            local_exchange_root=str(tmp_path),
            cluster_exchange_root="/tmp/exchange",
            ray_storage_path="/tmp/storage",
        ),
    )
    controller._preprocessing_preview_ready = True
    failures = []
    states = []
    controller.failed.connect(failures.append)
    controller.running_changed.connect(states.append)

    def fail(*_args):
        raise OSError("Preview launch failed")

    if operation == "ray-preflight":
        monkeypatch.setattr(controller, "_ray_preflight_is_fresh", lambda _request: False)
        monkeypatch.setattr(controller, "_start_ray_preflight", fail)
    else:
        monkeypatch.setattr(
            controller,
            "_launch_preprocessing_preview" if operation == "refresh"
            else "_launch_training_supervisor",
            fail,
        )
    if operation == "refresh":
        controller.refresh_preprocessing_preview()
    else:
        controller.continue_training()
    assert failures == ["Preview launch failed"]
    assert states == [False]
    assert not controller.is_running
    assert not controller._preprocessing_preview_ready
    controller.shutdown()


@pytest.mark.parametrize("operation", ["probe", "training"])
def test_cancel_intent_cannot_stop_a_replacement_lane(qtbot, operation):
    class Lane:
        cleanup_complete = True
        cleanup_error_code = None
        def __init__(self):
            self.stops = 0
        def request_stop(self):
            self.stops += 1
        def close(self):
            pass

    controller = ImageTrainingController(program_mode_provider=lambda: "general", workspace_root=Path.cwd())
    original, replacement = Lane(), Lane()
    controller._process_lane = original
    if operation == "probe":
        controller._process_stage = "runtime-probe"
        assert controller.cancel_environment_probe()
    else:
        controller._request = object()
        assert controller.cancel()
    controller._process_lane = replacement
    assert original.stops == 1 and replacement.stops == 0
    controller._process_lane = controller._request = None
    controller.shutdown()


def test_preprocessing_completion_does_not_report_training_as_complete(tmp_path) -> None:
    value = TrainingProcessRequest(1, "preprocessing-preview", (sys.executable,), str(tmp_path), ())
    worker = TrainingProcessWorker(value)
    worker._consume("stdout", b'{"event":"completed","kind":"preprocessing_preview","result":{}}\n')
    assert worker._completed is not None
    assert worker.events.empty()


@pytest.mark.parametrize("module_name", [
    "learning_workspace.training_controller",
    "tools.ui_lab.sandbox.learning_workspace.training_controller",
])
def test_controller_stage_order_waits_for_original_lane_cleanup(qtbot, tmp_path, monkeypatch, module_name):
    import importlib
    if module_name.startswith("tools."):
        pytest.importorskip(module_name, reason="the interface laboratory is not part of this copy")
    module = importlib.import_module(module_name)
    lanes, phases = [], []

    class Lane(QObject):
        event = Signal(object, object)
        finished = Signal(object)
        cleanup_blocked = Signal(object, str)
        cleanup_error_code = None
        cleanup_complete = False

        def __init__(self, owner):
            super().__init__(owner)
            lanes.append(self)

        def start(self, request, **_options):
            self.request = request
            phases.append(request.stage)

        def close(self):
            assert self.cleanup_complete is True

        def request_stop(self):
            pass

        def complete(self):
            self.cleanup_complete = True
            self.finished.emit(TrainingProcessResult(
                self.request, 0, False, None, "", {"event": "completed"}, "", True))

    monkeypatch.setattr(module, "TrainingProcessLane", Lane)
    controller = module.ImageTrainingController(workspace_root=tmp_path, **({"program_mode_provider": lambda: "general"} if module_name == "learning_workspace.training_controller" else {}))
    controller._request = module.TrainingLaunchRequest(
        task_ref="classification.single_label.v1", database_path=str(tmp_path / "draft.sqlite3"),
        artifact_root=str(tmp_path), draft_id="dataset:bounded", expected_revision=1,
        architecture="mobilenet_v3_small", pretrained=False, epochs=1, batch_size=2,
        learning_rate=0.001, image_size=64, validation_fraction=0.2, test_fraction=0.1,
        seed=42, device="cpu", augmentation=False,
        execution=TrainingExecutionRequest(local_lifecycle="attached"),
    )
    controller._frozen = SimpleNamespace(class_ids=("class:one",))
    controller._run_token = "bounded-order"
    controller._python_command = (sys.executable,)

    def publish(_event):
        assert controller._process_lane is None and lanes[0].cleanup_complete is True
        phases.append("immutable-experiment")

    def preview():
        controller._start_worker_process(tmp_path / "preview.json", stage="preprocessing-preview", phase="preview")

    def supervisor():
        assert controller._process_lane is None and lanes[-1].cleanup_complete is True
        phases.append("attached-supervisor")

    monkeypatch.setattr(controller, "_publish_experiment_from_base", publish)
    monkeypatch.setattr(controller, "_launch_preprocessing_preview", preview)
    monkeypatch.setattr(controller, "_validated_preprocessing_preview", lambda _value: {"ready": True})
    monkeypatch.setattr(controller, "_launch_training_supervisor", supervisor)
    controller._launch_base_preparation()
    original = lanes[0]
    original.event.emit(original.request, {"event": "completed"})
    assert phases == ["base-preparation"] and len(lanes) == 1
    original.complete()
    assert phases == ["base-preparation", "immutable-experiment", "preprocessing-preview"]
    assert lanes[1].request.generation > original.request.generation
    assert Path(lanes[1].request.cwd) == Path(__file__).resolve().parents[1]
    # A retired generation cannot publish or launch the next stage again.
    original.complete()
    assert len(lanes) == 2
    lanes[1].complete()
    assert controller.is_awaiting_preview_confirmation and controller._process_lane is None
    assert phases[-1] == "preprocessing-preview"
    controller.continue_training()
    assert phases[-1] == "attached-supervisor"
    controller.shutdown()


def test_runtime_probe_admission_failure_releases_inert_lane_and_temp(qtbot, tmp_path, monkeypatch):
    from learning_workspace import training_controller as module
    temporary_paths = []
    controller = ImageTrainingController(program_mode_provider=lambda: "general", workspace_root=tmp_path)
    started, failed = [], []
    controller.environment_probe_started.connect(lambda *args: started.append(args))
    controller.environment_probe_failed.connect(lambda *args: failed.append(args))

    class Lane(QObject):
        event = Signal(object, object)
        finished = Signal(object)
        cleanup_blocked = Signal(object, str)
        cleanup_complete = True

        def start(self, *_args, **_options):
            temporary_paths.append(Path(controller._probe_temp_dir.path()))
            raise RuntimeError("lane admission rejected before dispatch")

        def close(self):
            pass

    monkeypatch.setattr(module, "TrainingProcessLane", Lane)
    monkeypatch.setattr(controller._runtime_dependency_service, "python_command_for_component",
                        lambda _component: (sys.executable,))
    with pytest.raises(RuntimeError, match="lane admission rejected"):
        controller.probe_environment(task_ref="classification.single_label.v1", architecture="mobilenet_v3_small")
    assert controller._process_lane is None and controller._active_process_request is None
    assert controller._probe_temp_dir is None and not controller.is_probing_environment
    assert temporary_paths and not temporary_paths[0].exists()
    assert len(started) == len(failed) == 1
    assert started[0][0] and failed[0][:3] == started[0]
    assert failed[0][3] == "lane admission rejected before dispatch"
    controller.shutdown()


def test_runtime_probe_completion_has_an_independent_terminal_path(qtbot) -> None:
    controller = ImageTrainingController(program_mode_provider=lambda: "general", workspace_root=Path.cwd())
    class Lane:
        cleanup_complete = True
        def close(self):
            pass
    controller._process_lane = Lane()
    request = TrainingProcessRequest(1, "runtime-probe", (sys.executable,), str(Path.cwd()), ())
    controller._active_process_request = request
    controller._process_stage = "runtime-probe"
    controller._worker_task_ref = "classification.single_label.v1"
    controller._probe_task_ref = "classification.single_label.v1"
    controller._probe_request_id = "probe-under-test"
    controller._probe_architecture = "mobilenet_v3_small"
    controller._completed_event = {
        "event": "completed",
        "kind": "runtime_probe",
        "result": {
            "format": "screph.vision-training-runtime-probe.v1",
            "task_ref": "classification.single_label.v1",
            "architecture": "mobilenet_v3_small",
            "python_version": "3.12.10",
            "torch_version": "2.6.0",
            "torchvision_version": "0.21.0",
            "backend_ref": "backend:torchvision",
            "backend_version": "0.21.0",
            "cuda_available": False,
            "cuda_device_name": None,
            "pretrained_weights": {
                "status": "missing",
                "filename": "mobilenet.pth",
                "content_sha256": None,
            },
        },
    }
    ready: list[TrainingEnvironmentProbeResult] = []
    failures: list[str] = []
    controller.environment_probe_ready.connect(ready.append)
    controller.failed.connect(failures.append)

    controller._on_process_result(TrainingProcessResult(
        request, 0, False, None, "", controller._completed_event, "", True,
    ))

    assert len(ready) == 1
    assert ready[0].request_id == "probe-under-test"
    assert ready[0].architecture == "mobilenet_v3_small"
    assert ready[0].cuda_available is False
    assert controller._process_lane is None
    assert controller._process_stage == ""
    assert failures == []
    controller.shutdown()


def test_training_controller_builds_shared_result_publication_request(
    tmp_path: Path,
) -> None:
    artifact_root = tmp_path / "artifacts"
    artifact_root.mkdir()
    work_dir = tmp_path / "run_work" / "token"
    work_dir.mkdir(parents=True)
    artifacts = ArtifactStore(artifact_root.resolve(strict=True))
    dataset_version = artifacts.write_json(
        "datasets/test/versions/v1/manifest.json",
        {"format": "test.dataset-version"},
        producer="test.training_controller",
    )
    training_view = artifacts.write_bytes(
        "datasets/test/versions/v1/training-view.jsonl",
        b"{}\n",
        media_type="application/x-ndjson",
        file_ext="jsonl",
        producer="test.training_controller",
    )
    split = artifacts.write_bytes(
        "datasets/test/versions/v1/split.jsonl",
        b"{}\n",
        media_type="application/x-ndjson",
        file_ext="jsonl",
        producer="test.training_controller",
    )
    controller = ImageTrainingController(
        program_mode_provider=lambda: "general",
        workspace_root=tmp_path,
    )
    controller._request = TrainingLaunchRequest(
        task_ref="classification.single_label.v1",
        database_path=str(tmp_path / "draft.sqlite3"),
        artifact_root=str(artifact_root),
        draft_id="dataset:test",
        expected_revision=4,
        architecture="mobilenet_v3_small",
        pretrained=False,
        epochs=1,
        batch_size=2,
        learning_rate=0.001,
        image_size=64,
        validation_fraction=0.2,
        test_fraction=0.1,
        seed=42,
        device="cpu",
        augmentation=False,
    )
    controller._frozen = FrozenClassificationVersion(
        version_id="dataset-version:test",
        version_ref=dataset_version.artifact_ref,
        version_digest=dataset_version.content_sha256,
        parent_version_ref=None,
        version_diff_ref=None,
        version_diff_digest=None,
        version_diff_summary=(),
        training_view_ref=training_view.artifact_ref,
        training_view_digest=training_view.content_sha256,
        test_view_ref=None,
        test_view_digest=None,
        split_ref=split.artifact_ref,
        split_digest=split.content_sha256,
        test_policy="not_created_insufficient_evidence",
        sample_count=4,
        train_sample_count=2,
        validation_sample_count=2,
        test_sample_count=0,
        class_ids=("class:cat", "class:dog"),
        class_names=("Cat", "Dog"),
    )
    base_model = artifacts.write_bytes(
        "experiments/runs/test/base-model.pt",
        b"prepared base",
        file_ext="pt",
        producer="test.training_controller",
    )
    experiment_spec = artifacts.write_json(
        "experiments/runs/test/experiment-spec.json",
        {"format": "test.experiment-spec"},
        producer="test.training_controller",
    )
    controller._experiment = FrozenVisionExperiment(
        experiment_id="experiment:test",
        experiment_ref=experiment_spec.artifact_ref,
        experiment_digest=experiment_spec.content_sha256,
        base_model_ref=base_model.artifact_ref,
        base_model_digest=base_model.content_sha256,
        backend_ref="backend:torchvision",
        backend_version="0.21.0+cpu",
        resolved_device="cpu",
        max_wall_seconds=3600,
        max_output_bytes=1024 * 1024 * 1024,
    )
    controller._run_id = "run:test"
    controller._run_token = "test"
    controller._work_dir = work_dir.resolve(strict=True)

    publication = controller._training_result_publication_request()

    assert publication.experiment_spec_ref == experiment_spec.artifact_ref
    assert publication.experiment_spec_digest == experiment_spec.content_sha256
    assert publication.backend_ref == "backend:torchvision"
    assert publication.class_ids == ("class:cat", "class:dog")
    assert publication.execution.executor == "local"
    controller.shutdown()


@pytest.mark.parametrize("local_lifecycle", ("detached", "attached"))
def test_controller_publishes_experiment_before_building_training_worker_spec(
    tmp_path: Path,
    monkeypatch,
    qtbot,
    local_lifecycle: str,
) -> None:
    artifact_root = tmp_path / "artifacts"
    artifact_root.mkdir()
    artifacts = ArtifactStore(artifact_root.resolve(strict=True))
    frozen, summary = freeze_synthetic_dataset(
        tmp_path, artifacts, token="order", task_ref="classification.single_label.v1",
    )
    work_dir = tmp_path / "run_work" / "order"
    work_dir.mkdir(parents=True)
    base_checkpoint = work_dir / "base-model.pt"
    base_checkpoint.write_bytes(b"prepared model state")
    controller = ImageTrainingController(program_mode_provider=lambda: "general", workspace_root=tmp_path)
    controller._request = TrainingLaunchRequest(
        task_ref="classification.single_label.v1",
        database_path=str(tmp_path / "dataset-order" / "draft.sqlite3"),
        artifact_root=str(artifact_root),
        draft_id=summary.draft_id,
        expected_revision=summary.revision,
        architecture="mobilenet_v3_small",
        pretrained=False,
        epochs=2,
        batch_size=4,
        learning_rate=0.001,
        image_size=64,
        validation_fraction=0.2,
        test_fraction=0.1,
        seed=7,
        device="cpu",
        augmentation=True,
        execution=TrainingExecutionRequest(local_lifecycle=local_lifecycle),
    )
    controller._frozen = frozen
    controller._run_id = "run:order"
    controller._run_token = "order"
    controller._work_dir = work_dir.resolve(strict=True)
    controller._publish_experiment_from_base(
        {
            "checkpoint_path": str(base_checkpoint),
            "torch_version": "2.6.0+cpu",
            "torchvision_version": "0.21.0+cpu",
            "backend_ref": "backend:torchvision",
            "backend_version": "0.21.0+cpu",
            "python_version": "3.12.10",
            "resolved_device": "cpu",
            "upstream_weights_digest": None,
            "upstream_weights_filename": None,
        }
    )
    captured = {}

    def capture_start(spec_path, *, stage, phase):
        captured["spec_path"] = spec_path
        captured["stage"] = stage
        captured["phase"] = phase

    monkeypatch.setattr(controller, "_start_worker_process", capture_start)
    controller._preview_seed = 29
    controller._launch_preprocessing_preview()

    preview_spec = json.loads(Path(captured["spec_path"]).read_text("utf-8"))
    assert captured["stage"] == "preprocessing-preview"
    assert preview_spec["format"] == CLASSIFICATION_PREVIEW_SPEC_FORMAT
    assert preview_spec["preview_seed"] == 29
    assert preview_spec["experiment_spec_digest"] == (
        controller._experiment.experiment_digest
    )

    launched = {}
    monkeypatch.setattr(
        controller,
        "_start_detached_supervisor",
        lambda path: launched.update(kind="detached", spec_path=path),
    )
    monkeypatch.setattr(
        controller,
        "_start_attached_supervisor",
        lambda path, *, activation_token: launched.update(
            kind="attached",
            spec_path=path,
            activation_token=activation_token,
        ),
    )
    controller._launch_training_supervisor()

    supervisor_spec = read_supervisor_spec(launched["spec_path"])
    worker_spec = json.loads(Path(supervisor_spec.worker_spec_path).read_text("utf-8"))
    assert launched["kind"] == local_lifecycle
    assert supervisor_spec.launch_mode == local_lifecycle
    if local_lifecycle == "attached":
        assert launched["activation_token"] == supervisor_spec.launch_nonce
    assert Path(launched["spec_path"]).name.startswith("supervisor-spec-")
    assert (work_dir / "control.sqlite3").is_file()
    registered, output = RunControlStore.inspect_lineage(work_dir / "control.sqlite3")
    assert output is None
    assert registered.spec_ref == worker_spec["experiment_spec_ref"]
    assert registered.spec_digest == worker_spec["experiment_spec_digest"]
    assert artifacts.load_json(registered.spec_ref)["dataset_version_digest"] == frozen.version_digest
    assert artifacts.current_digest(worker_spec["experiment_spec_ref"]) == (
        worker_spec["experiment_spec_digest"]
    )
    assert worker_spec["base_model_ref"] == controller._experiment.base_model_ref
    assert worker_spec["device"] == "cpu"
    assert worker_spec["augmentation"] is True
    assert worker_spec["attempt_id"] == supervisor_spec.attempt_id
    assert worker_spec["resume_checkpoint_ref"] is None
    controller.shutdown()


def test_training_controller_runs_freeze_base_spec_and_training_processes(
    tmp_path: Path,
    monkeypatch,
    qtbot,
) -> None:
    if os.environ.get("SCREPH_CODEX_SANDBOX_PYTEST") == "1":
        pytest.skip(
            "the required Windows test sandbox terminates nested native Torch workers"
        )
    if (
        importlib.util.find_spec("torch") is None
        or importlib.util.find_spec("torchvision") is None
    ):
        pytest.skip("managed test environment does not contain TorchVision")
    artifact_root = tmp_path / "artifacts"
    artifact_root.mkdir()
    artifacts = ArtifactStore(artifact_root.resolve(strict=True))
    database = tmp_path / "draft.sqlite3"
    with ClassificationDraftStore.create(
        database,
        draft_id="dataset:controller-e2e",
        name="Controller E2E",
    ) as store:
        store.add_classes(
            (
                ImageClassDefinition("class:red", "Red", "#ef4444"),
                ImageClassDefinition("class:blue", "Blue", "#3b82f6"),
            ),
            expected_revision=store.revision,
        )
        samples = []
        for index in range(6):
            source = tmp_path / f"controller-image-{index}.png"
            image = QImage(32, 32, QImage.Format.Format_RGB32)
            image.fill(QColor("#dd2222" if index < 3 else "#2244dd"))
            image.setPixelColor(index, index, QColor(index, 255 - index, 31))
            assert image.save(str(source), "PNG")
            artifact = artifacts.write_file(
                f"datasets/controller-e2e/media/{index}.png",
                source.resolve(strict=True),
                media_type="image/png",
                file_ext="png",
                producer="test.training_controller.e2e",
            )
            samples.append(
                ImageSampleImport(
                    sample_id=f"sample:controller-{index}",
                    artifact=artifact,
                    width=32,
                    height=32,
                    original_name=source.name,
                    source_kind=MediaSourceKind.FILE,
                    source_ref=f"file:controller:{index}",
                    initial_class_id=("class:red" if index < 3 else "class:blue"),
                )
            )
        store.add_samples(samples, expected_revision=store.revision)
        revision = store.revision

    monkeypatch.setattr(
        "learning_workspace.training_controller."
        "RuntimeDependencyService.python_command_for_component",
        lambda _service, _component: (sys.executable,),
    )
    controller = ImageTrainingController(program_mode_provider=lambda: "general", workspace_root=tmp_path)
    completed = []
    previews = []
    failures = []
    controller.completed.connect(completed.append)
    controller.preprocessing_preview_ready.connect(previews.append)
    controller.preprocessing_preview_ready.connect(
        lambda _payload: controller.continue_training()
    )
    controller.failed.connect(failures.append)
    controller.start(
        TrainingLaunchRequest(
            task_ref="classification.single_label.v1",
            database_path=str(database),
            artifact_root=str(artifact_root),
            draft_id="dataset:controller-e2e",
            expected_revision=revision,
            architecture="mobilenet_v3_small",
            pretrained=False,
            epochs=1,
            batch_size=4,
            learning_rate=0.001,
            image_size=64,
            validation_fraction=0.34,
            test_fraction=0.1,
            seed=11,
            device="cpu",
            augmentation=False,
        )
    )

    qtbot.waitUntil(lambda: bool(completed or failures), timeout=120_000)
    assert failures == []
    assert len(previews) == 1
    assert len(completed) == 1
    result = completed[0]
    assert artifacts.current_digest(result.experiment_spec_ref) == (
        result.experiment_spec_digest
    )
    candidate = json.loads(
        artifacts.resolve_ref(result.candidate_manifest_ref).read_text("utf-8")
    )
    assert candidate["experiment_spec_ref"] == result.experiment_spec_ref
    assert controller.is_running is False
    controller.shutdown()


def test_training_controller_builds_detection_worker_from_same_lifecycle(
    tmp_path: Path,
    monkeypatch,
) -> None:
    artifacts = ArtifactStore(tmp_path / "artifacts")
    frozen, summary = freeze_synthetic_dataset(
        tmp_path, artifacts, token="detection", task_ref="detection.axis_aligned_boxes.v1",
    )
    work_dir = tmp_path / "run_work" / "detection"
    work_dir.mkdir(parents=True)
    base_checkpoint = work_dir / "base-model.pt"
    base_checkpoint.write_bytes(b"prepared detector state")
    controller = ImageTrainingController(program_mode_provider=lambda: "general", workspace_root=tmp_path)
    controller._request = TrainingLaunchRequest(
        task_ref="detection.axis_aligned_boxes.v1",
        database_path=str(tmp_path / "dataset-detection" / "draft.sqlite3"),
        artifact_root=str(artifacts.root_dir),
        draft_id=summary.draft_id,
        expected_revision=summary.revision,
        architecture="fasterrcnn_mobilenet_v3_large_320_fpn",
        pretrained=False,
        epochs=2,
        batch_size=2,
        learning_rate=0.0005,
        image_size=320,
        validation_fraction=0.2,
        test_fraction=0.1,
        seed=7,
        device="cpu",
        augmentation=True,
    )
    controller._frozen = frozen
    controller._run_id = "run:detection"
    controller._run_token = "detection"
    controller._work_dir = work_dir.resolve(strict=True)
    controller._publish_experiment_from_base(
        {
            "checkpoint_path": str(base_checkpoint),
            "torch_version": "2.6.0+cpu",
            "torchvision_version": "0.21.0+cpu",
            "backend_ref": "backend:torchvision",
            "backend_version": "0.21.0+cpu",
            "python_version": "3.12.10",
            "resolved_device": "cpu",
            "upstream_weights_digest": None,
            "upstream_weights_filename": None,
        }
    )
    captured = {}

    def capture_start(spec_path, *, stage, phase):
        captured["spec_path"] = spec_path
        captured["stage"] = stage
        captured["phase"] = phase

    monkeypatch.setattr(controller, "_start_worker_process", capture_start)
    controller._preview_seed = 31
    controller._launch_preprocessing_preview()

    preview_spec = json.loads(Path(captured["spec_path"]).read_text("utf-8"))
    assert captured["stage"] == "preprocessing-preview"
    assert preview_spec["format"] == DETECTION_PREVIEW_SPEC_FORMAT

    detached = {}
    monkeypatch.setattr(
        controller,
        "_start_detached_supervisor",
        lambda path: detached.setdefault("spec_path", path),
    )
    controller._launch_training_supervisor()

    detached_spec = read_supervisor_spec(detached["spec_path"])
    spec = json.loads(Path(detached_spec.worker_spec_path).read_text("utf-8"))
    assert Path(detached["spec_path"]).name.startswith("supervisor-spec-")
    experiment = json.loads(
        artifacts.resolve_ref(controller._experiment.experiment_ref).read_text("utf-8")
    )
    assert spec["format"] == DETECTION_WORKER_SPEC_FORMAT
    registered, output = RunControlStore.inspect_lineage(work_dir / "control.sqlite3")
    assert output is None
    assert registered.spec_digest == controller._experiment.experiment_digest
    assert experiment["dataset_version_digest"] == frozen.version_digest
    assert spec["architecture"] == "fasterrcnn_mobilenet_v3_large_320_fpn"
    assert experiment["task_ref"] == "detection.axis_aligned_boxes.v1"
    assert experiment["evaluator"]["primary_metric_ref"] == "metric:map50"
    controller.shutdown()
