from __future__ import annotations

import sys
from pathlib import Path

import pytest

from learning_workspace.training_controller import ImageTrainingController
from project_core import ArtifactStore
from training_experiments.distributed_classification import (
    _rank_strided_validation_indices,
    _validate_frozen_runtime_compatibility,
    _write_terminal_outputs,
)
from training_experiments.execution import TrainingExecutionRequest
from training_experiments.execution import TrainingExecutionEvidence
from training_experiments.external_run_record import (
    new_external_run_record,
    read_external_run_record,
    write_external_run_record,
)
from training_experiments.ray_executor import RayJobInfo, RayJobsClient
from training_experiments.ray_runner_protocol import (
    RayClassificationRunnerRequest,
    decode_ray_runner_request,
    encode_ray_runner_request,
    ray_submission_id,
)
from training_experiments.run_comparison import (
    TrainingRunEvidence,
    compare_training_run_evidence,
)


def _ray_execution(tmp_path: Path) -> TrainingExecutionRequest:
    exchange = tmp_path / "exchange"
    exchange.mkdir(exist_ok=True)
    return TrainingExecutionRequest(
        executor="ray",
        ray_dashboard_url="https://ray-head:8265",
        local_exchange_root=str(exchange.resolve()),
        cluster_exchange_root="/mnt/screph-training",
        ray_storage_path="s3://test-bucket/ray-train",
        ray_num_workers=2,
        ray_use_gpu=False,
    )


def _external_record(tmp_path: Path, *, state: str = "active"):
    work_dir = tmp_path / "run_work" / "case"
    work_dir.mkdir(parents=True, exist_ok=True)
    bundle = tmp_path / "exchange" / "jobs" / "case"
    result = tmp_path / "exchange" / "results" / "case"
    bundle.mkdir(parents=True, exist_ok=True)
    result.parent.mkdir(parents=True, exist_ok=True)
    record = new_external_run_record(
        run_id="run:test",
        run_token="test",
        attempt_id="attempt:test",
        bundle_id="training-job:" + "a" * 64,
        task_ref="classification.single_label.v1",
        architecture="resnet18",
        epochs=2,
        artifact_root=str(tmp_path / "artifacts"),
        local_bundle_path=str(bundle),
        local_result_path=str(result),
        submission_id="screph_" + "b" * 64,
        execution=_ray_execution(tmp_path),
    ).with_status(state=state, ray_status="RUNNING")
    record_path = work_dir / "external-run.json"
    write_external_run_record(record_path, record)
    return record, record_path


def _ray_info(record, status: str, *, message: str = "") -> RayJobInfo:
    return RayJobInfo(
        submission_id=record.submission_id,
        status=status,
        message=message,
        metadata=(
            ("screph_attempt_id", record.attempt_id),
            ("screph_bundle_id", record.bundle_id),
            ("screph_run_id", record.run_id),
        ),
    )


def test_ray_runner_request_round_trips_as_one_shell_safe_token() -> None:
    request = RayClassificationRunnerRequest(
        bundle_id="training-job:" + "a" * 64,
        bundle_path="/mnt/shared/jobs/job one",
        result_path="/mnt/shared/results/job one",
        execution_root="/mnt/shared/executions/job one",
        storage_path="s3://bucket/ray results",
        submission_id="screph_" + "b" * 64,
        num_workers=4,
        use_gpu=True,
    )
    token = encode_ray_runner_request(request)
    assert token.replace("_", "").replace("-", "").isalnum()
    assert decode_ray_runner_request(token) == request
    assert ray_submission_id(request.bundle_id) == ray_submission_id(request.bundle_id)


def test_execution_evidence_rejects_json_boolean_as_world_size() -> None:
    with pytest.raises(ValueError, match="world_size must be int"):
        TrainingExecutionEvidence.from_document(
            {
                "executor": "ray",
                "world_size": True,
                "batch_size_semantics": "per_worker",
                "per_worker_batch_size": 4,
                "effective_global_batch_size": 4,
            }
        )


def test_ray_runner_rejects_json_boolean_as_worker_count() -> None:
    request = RayClassificationRunnerRequest(
        bundle_id="training-job:" + "a" * 64,
        bundle_path="/mnt/shared/jobs/job",
        result_path="/mnt/shared/results/job",
        execution_root="/mnt/shared/executions/job",
        storage_path="s3://bucket/ray-results",
        submission_id="screph_" + "b" * 64,
        num_workers=2,
        use_gpu=False,
    ).to_document()
    request["num_workers"] = True

    with pytest.raises(ValueError, match="num_workers must be int"):
        RayClassificationRunnerRequest.from_document(request)


def test_base_executor_contract_does_not_import_ray() -> None:
    before = {name for name in sys.modules if name == "ray" or name.startswith("ray.")}
    __import__("training_experiments.ray_executor")
    __import__("training_experiments.portable_training")
    __import__("training_experiments.distributed_classification")
    after = {name for name in sys.modules if name == "ray" or name.startswith("ray.")}
    assert after == before


def test_distributed_worker_requires_the_frozen_runtime(tmp_path) -> None:
    artifacts = ArtifactStore(tmp_path / "artifacts")
    profile = artifacts.write_json(
        "experiments/run/runtime-profile.json",
        {
            "format": "screph.ml-runtime-profile.v1",
            "runtime_profile_ref": "runtime-profile:test",
            "python_version": "3.12.10",
            "torch_version": "2.6.0+cu124",
            "torchvision_version": "0.21.0+cu124",
            "device": "cuda",
            "created_at": "2026-08-25T00:00:00Z",
        },
    )
    experiment = {
        "backend": {
            "backend_version": "0.21.0+cu124",
            "runtime_profile_artifact_ref": profile.artifact_ref,
            "runtime_profile_digest": profile.content_sha256,
        }
    }

    _validate_frozen_runtime_compatibility(
        artifacts,
        experiment,
        python_version="3.12.11",
        torch_version="2.6.0+cu126",
        torchvision_version="0.21.0+cu126",
        device="cuda",
    )
    with pytest.raises(RuntimeError, match="incompatible with the frozen"):
        _validate_frozen_runtime_compatibility(
            artifacts,
            experiment,
            python_version="3.12.10",
            torch_version="2.7.0+cu128",
            torchvision_version="0.22.0+cu128",
            device="cuda",
        )


def test_rank_strided_validation_covers_each_sample_exactly_once() -> None:
    shards = tuple(
        _rank_strided_validation_indices(7, rank=rank, world_size=3)
        for rank in range(3)
    )
    flattened = tuple(index for shard in shards for index in shard)

    assert sorted(flattened) == list(range(7))
    assert len(flattened) == len(set(flattened))
    assert _rank_strided_validation_indices(2, rank=3, world_size=4) == ()


def test_distributed_checkpoint_preserves_metric_and_sampler_semantics(
    tmp_path: Path,
) -> None:
    torch = pytest.importorskip("torch")

    execution = {
        "executor": "ray",
        "world_size": 3,
        "batch_size_semantics": "per_worker",
        "per_worker_batch_size": 4,
        "effective_global_batch_size": 12,
        "training_sampler": "distributed_padded",
        "training_padding_samples_per_epoch": 2,
        "validation_sampler": "rank_strided_exact",
        "output_writer_rank": 0,
        "resume_supported": False,
    }
    metrics = {
        "task_ref": "classification.single_label.v1",
        "backend_ref": "backend:torchvision",
        "backend_version": "0.21.0+cu126",
        "epoch": 2,
        "training_sample_count": 10,
        "validation_sample_count": 4,
        "train_loss": 0.4,
        "validation_loss": 0.5,
        "accuracy": 0.75,
        "macro_f1": 0.7,
        "class_names": ["A", "B"],
        "errors": [],
        "python_version": "3.12.10",
        "ray_version": "2.57.0",
        "torch_version": "2.6.0+cu126",
        "torchvision_version": "0.21.0+cu126",
        "distributed_execution": execution,
    }
    spec = {
        "architecture": "resnet18",
        "class_ids": ["class:a", "class:b"],
        "class_names": ["A", "B"],
        "image_size": 224,
        "experiment_spec_ref": "experiments/run/spec.json",
        "experiment_spec_digest": "sha256:" + "1" * 64,
        "base_model_ref": "experiments/run/base.pt",
        "base_model_digest": "sha256:" + "2" * 64,
        "max_output_bytes": 1024 * 1024,
    }

    _write_terminal_outputs(
        torch,
        spec,
        tmp_path,
        {"weight": torch.ones(2, 2)},
        metrics,
        world_size=3,
    )

    captured = torch.load(
        tmp_path / "best-model.pt",
        map_location="cpu",
        weights_only=True,
    )
    checkpoint_execution = captured["distributed_execution"]
    assert isinstance(checkpoint_execution, dict)
    assert checkpoint_execution["validation_sampler"] == "rank_strided_exact"
    assert checkpoint_execution["output_writer_rank"] == 0
    assert checkpoint_execution["resume_supported"] is False
    assert checkpoint_execution["torch_version"] == "2.6.0+cu126"
    assert (tmp_path / "metrics.json").is_file()
    assert (tmp_path / "output-verification.json").is_file()
    assert not tuple(tmp_path.glob("*.tmp"))


def test_distributed_metrics_publish_explicit_dataset_sample_counts() -> None:
    source = Path(
        __import__(
            "training_experiments.distributed_classification",
            fromlist=["__file__"],
        ).__file__
    ).read_text(encoding="utf-8")

    assert '"training_sample_count": len(train_rows)' in source
    assert '"validation_sample_count": validation_count' in source
    assert 'evaluation_model = model.module if hasattr(model, "module") else model' in source
    assert "logits = evaluation_model(images)" in source


def test_ray_settings_require_explicit_shared_paths(tmp_path) -> None:
    with pytest.raises(ValueError, match="cluster_exchange_root"):
        TrainingExecutionRequest(
            executor="ray",
            ray_dashboard_url="https://ray-head:8265",
            local_exchange_root=str(tmp_path),
            cluster_exchange_root="",
            ray_storage_path="s3://bucket/results",
        )


def test_comparison_rejects_different_distributed_recipe() -> None:
    common = dict(
        task_ref="classification.single_label.v1",
        architecture="resnet18",
        dataset_version_ref="datasets/v1.json",
        dataset_version_digest="sha256:" + "1" * 64,
        split_assignment_ref="datasets/split.jsonl",
        split_assignment_digest="sha256:" + "2" * 64,
        class_map=(("class:a", "A"), ("class:b", "B")),
        metric_protocol_ref="metrics:classification",
        metric_protocol_version="1",
        primary_metric_ref="metric:accuracy",
        primary_metric_direction="maximize",
        metrics=(("metric:accuracy", 0.8),),
    )
    local = TrainingRunEvidence(
        run_id="run:local",
        execution=(("executor", "local"), ("world_size", 1)),
        **common,
    )
    distributed = TrainingRunEvidence(
        run_id="run:ray",
        execution=(("executor", "ray"), ("world_size", 2)),
        **common,
    )
    comparison = compare_training_run_evidence(local, distributed)
    assert comparison.compatibility == "incompatible"
    assert comparison.reason_code == "execution_recipe_mismatch"


def test_ray_terminal_fence_rejects_foreign_cluster_job(
    tmp_path,
    qtbot,
) -> None:
    execution = TrainingExecutionRequest(
        executor="ray",
        ray_dashboard_url="https://ray-head:8265",
        local_exchange_root=str(tmp_path / "exchange"),
        cluster_exchange_root="/mnt/screph-training",
        ray_storage_path="s3://test-bucket/ray-train",
        ray_num_workers=2,
        ray_use_gpu=False,
    )
    record = new_external_run_record(
        run_id="run:test",
        run_token="test",
        attempt_id="attempt:test",
        bundle_id="training-job:" + "a" * 64,
        task_ref="classification.single_label.v1",
        architecture="resnet18",
        epochs=2,
        artifact_root=str(tmp_path / "artifacts"),
        local_bundle_path=str(tmp_path / "exchange" / "jobs" / "test"),
        local_result_path=str(tmp_path / "exchange" / "results" / "test"),
        submission_id="screph_" + "b" * 64,
        execution=execution,
    )
    record_path = tmp_path / "external-run.json"
    write_external_run_record(record_path, record)
    controller = ImageTrainingController(program_mode_provider=lambda: "general", workspace_root=tmp_path)
    controller._external_record = record
    controller._external_record_path = record_path
    failures: list[str] = []
    controller.failed.connect(failures.append)

    controller._handle_ray_job_info(
        RayJobInfo(
            submission_id=record.submission_id,
            status="RUNNING",
            message="",
            metadata=(
                ("screph_attempt_id", "attempt:foreign"),
                ("screph_bundle_id", record.bundle_id),
                ("screph_run_id", record.run_id),
            ),
        )
    )

    assert failures == ["Ray job identity differs from Screph record"]
    assert read_external_run_record(record_path).state == "failed"
    controller.shutdown()


def test_ray_reattach_keeps_exact_external_identity_without_new_attempt(
    tmp_path: Path,
    qtbot,
    monkeypatch,
) -> None:
    record, record_path = _external_record(tmp_path)
    monkeypatch.setattr(
        "learning_workspace.training_controller.read_training_job_bundle",
        lambda _path: object(),
    )
    controller = ImageTrainingController(program_mode_provider=lambda: "general", workspace_root=tmp_path)
    polls: list[bool] = []
    monkeypatch.setattr(controller, "_poll_external_run", lambda: polls.append(True))
    monkeypatch.setattr(controller, "refresh_run_history", lambda: ())

    assert controller.reattach_existing_run() is True

    reattached = read_external_run_record(record_path)
    assert (
        reattached.submission_id,
        reattached.bundle_id,
        reattached.run_id,
        reattached.attempt_id,
    ) == (
        record.submission_id,
        record.bundle_id,
        record.run_id,
        record.attempt_id,
    )
    assert polls == [True]
    assert tuple((tmp_path / "run_work").glob("*/external-run.json")) == (
        record_path,
    )
    controller.shutdown()


def test_ray_stop_cancels_without_import_or_new_attempt(
    tmp_path: Path,
    qtbot,
) -> None:
    record, record_path = _external_record(tmp_path, state="cancelling")
    controller = ImageTrainingController(program_mode_provider=lambda: "general", workspace_root=tmp_path)
    controller._external_record = record
    controller._external_record_path = record_path
    cancelled: list[bool] = []
    completed: list[object] = []
    controller.cancelled.connect(lambda: cancelled.append(True))
    controller.completed.connect(completed.append)

    controller._handle_ray_job_info(_ray_info(record, "STOPPED"))

    terminal = read_external_run_record(record_path)
    assert terminal.state == "cancelled"
    assert terminal.ray_status == "STOPPED"
    assert cancelled == [True]
    assert completed == []
    assert not Path(record.local_result_path).exists()
    assert len(tuple((tmp_path / "run_work").glob("*/external-run.json"))) == 1
    controller.shutdown()


@pytest.mark.parametrize("ray_status", ["FAILED", "SUCCEEDED"])
def test_ray_failure_or_missing_terminal_manifest_never_creates_replacement_attempt(
    tmp_path: Path,
    qtbot,
    ray_status: str,
) -> None:
    record, record_path = _external_record(tmp_path)
    controller = ImageTrainingController(program_mode_provider=lambda: "general", workspace_root=tmp_path)
    controller._external_record = record
    controller._external_record_path = record_path
    failures: list[str] = []
    completed: list[object] = []
    controller.failed.connect(failures.append)
    controller.completed.connect(completed.append)

    controller._handle_ray_job_info(
        _ray_info(record, ray_status, message="worker failed")
    )

    terminal = read_external_run_record(record_path)
    assert terminal.state == "failed"
    assert terminal.ray_status == ray_status
    assert len(failures) == 1
    assert completed == []
    assert not Path(record.local_result_path).exists()
    assert len(tuple((tmp_path / "run_work").glob("*/external-run.json"))) == 1
    controller.shutdown()


def test_remote_plain_http_ray_dashboard_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="HTTPS or a local tunnel"):
        TrainingExecutionRequest(
            executor="ray",
            ray_dashboard_url="http://ray-head:8265",
            local_exchange_root=str(tmp_path),
            cluster_exchange_root="/mnt/screph-training",
            ray_storage_path="s3://bucket/ray-train",
        )


def test_ray_credentials_cannot_be_embedded_in_dashboard_url(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="must not be embedded"):
        TrainingExecutionRequest(
            executor="ray",
            ray_dashboard_url="https://user:secret@ray-head:8265",
            local_exchange_root=str(tmp_path),
            cluster_exchange_root="/mnt/screph-training",
            ray_storage_path="s3://bucket/ray-train",
        )


def test_dashboard_does_not_forward_requests_to_redirects():
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from threading import Thread

    from training_experiments.ray_executor import RayExecutorError

    hits = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            self.send_response(302)
            self.send_header("Location", "/elsewhere")
            self.end_headers()

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            client = RayJobsClient(f"http://127.0.0.1:{server.server_port}")
            with pytest.raises(RayExecutorError, match="HTTP 302"):
                client.version()
            assert hits == ["/api/version"]
        finally:
            server.shutdown()
            thread.join()


def test_ray_jobs_client_reads_bearer_token_from_file(
    tmp_path: Path,
    monkeypatch,
) -> None:
    token_path = tmp_path / "ray.token"
    token_path.write_text("secret-token\n", encoding="utf-8")
    captured = []

    class _Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self, _limit: int) -> bytes:
            return b'{"ray_version":"2.57.0"}'

    def _urlopen(request, *, timeout: float):
        captured.append((request, timeout))
        return _Response()

    client = RayJobsClient(
        "https://ray-head:8265",
        auth_token_path=str(token_path),
    )

    monkeypatch.setattr(client._opener, "open", _urlopen)
    assert client.version() == {"ray_version": "2.57.0"}
    assert captured[0][0].get_header("Authorization") == "Bearer secret-token"
