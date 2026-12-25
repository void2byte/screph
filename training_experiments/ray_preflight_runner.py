"""Cluster-side entry point for one bounded Screph Ray Train readiness probe."""

from __future__ import annotations

import argparse
from datetime import UTC, datetime
import os
from pathlib import Path
import platform
import sys
import tempfile
from typing import Mapping
from uuid import uuid4

from project_core import canonical_json_bytes, parse_canonical_json_bytes, sha256_bytes

from .ray_preflight import (
    RayPreflightIssue,
    RayPreflightReceipt,
    RayPreflightWorkerReport,
    decode_ray_preflight_invocation,
    read_ray_preflight_request,
)
from .worker_identity import installed_worker_identity


_ERROR_MARKER = "SCREPH_RAY_PREFLIGHT_ERROR"
_CHECKPOINT_FORMAT = "screph.ray-train-preflight-checkpoint.v1"


def _issue(code: str, detail: str) -> RayPreflightIssue:
    return RayPreflightIssue(code=code, detail=detail)


def _issue_document(code: str, detail: str) -> dict[str, str]:
    return _issue(code, detail).to_document()


def _release(value: str) -> str:
    return str(value).split("+", 1)[0]


def _python_abi(value: str) -> str:
    parts = str(value).split(".")
    return ".".join(parts[:2]) if len(parts) >= 2 else ""


def ray_preflight_train_loop(config: dict[str, object]) -> None:
    """Exercise the same Ray Train/DDP/checkpoint path as classification."""

    import ray
    import ray.train
    import ray.train.torch
    from ray.train import Checkpoint
    import torch
    import torch.distributed as dist
    import torchvision

    context = ray.train.get_context()
    rank = int(context.get_world_rank())
    world_size = int(context.get_world_size())
    expected_world_size = int(config["world_size"])
    if world_size != expected_world_size or world_size < 1:
        raise RuntimeError("Ray preflight world size differs from ScalingConfig")
    if not dist.is_initialized():
        raise RuntimeError("Ray Train did not initialize torch.distributed")

    issues: list[dict[str, str]] = []
    request_path = str(config["request_path"])
    expected_request_digest = str(config["request_digest"])
    actual_request_digest = ""
    try:
        request_payload = Path(request_path).resolve(strict=True).read_bytes()
        actual_request_digest = sha256_bytes(request_payload)
        read_ray_preflight_request(
            request_path,
            expected_digest=expected_request_digest,
        )
    except Exception as error:
        issues.append(
            _issue_document(
                "shared_request_unreadable",
                f"Worker cannot read the exact Screph request: {error}",
            )
        )

    runtime_context = ray.get_runtime_context()
    node_id = str(runtime_context.get_node_id())
    accelerator_ids = tuple(
        str(value)
        for value in (runtime_context.get_accelerator_ids().get("GPU", ()) or ())
    )
    python_implementation = platform.python_implementation()
    python_version = platform.python_version()
    ray_version = str(ray.__version__)
    torch_version = str(torch.__version__)
    torchvision_version = str(torchvision.__version__)

    import training_experiments.distributed_classification as worker_module

    worker_version, worker_record_digest, source_installed = installed_worker_identity(
        str(worker_module.__file__ or "")
    )
    if not worker_version:
        issues.append(
            _issue_document(
                "worker_distribution_missing",
                "Screph-ML-Workers is not installed as a wheel on this worker.",
            )
        )
    elif worker_version != str(config["worker_version"]):
        issues.append(
            _issue_document(
                "worker_version_mismatch",
                f"Worker has Screph-ML-Workers {worker_version}; expected "
                f"{config['worker_version']}.",
            )
        )
    if worker_record_digest != str(config["worker_record_digest"]):
        issues.append(
            _issue_document(
                "worker_record_digest_mismatch",
                "Worker Screph-ML-Workers build differs from the local managed runtime.",
            )
        )
    if not source_installed:
        issues.append(
            _issue_document(
                "worker_source_not_installed",
                "Distributed classification was imported outside the installed worker wheel.",
            )
        )

    if python_implementation != "CPython" or _python_abi(python_version) != str(
        config["python_abi"]
    ):
        issues.append(
            _issue_document(
                "python_abi_mismatch",
                f"Worker uses {python_implementation} {python_version}; expected "
                f"CPython {config['python_abi']}.",
            )
        )
    for actual, expected, code, label in (
        (ray_version, config["ray_release"], "ray_version_mismatch", "Ray"),
        (torch_version, config["torch_release"], "torch_version_mismatch", "PyTorch"),
        (
            torchvision_version,
            config["torchvision_release"],
            "torchvision_version_mismatch",
            "TorchVision",
        ),
    ):
        if _release(actual) != str(expected):
            issues.append(
                _issue_document(
                    code,
                    f"Worker {label} is {actual}; expected release is {expected}.",
                )
            )

    use_gpu = bool(config["use_gpu"])
    device = ray.train.torch.get_device()
    cuda_available = bool(torch.cuda.is_available())
    expected_device = "cuda" if use_gpu else "cpu"
    if device.type != expected_device or (use_gpu and not accelerator_ids):
        issues.append(
            _issue_document(
                "gpu_assignment_missing" if use_gpu else "device_assignment_mismatch",
                f"Ray Train assigned {device.type}; expected {expected_device}.",
            )
        )

    try:
        torch.set_num_threads(1)
        model = torchvision.models.mobilenet_v3_small(
            weights=None,
            num_classes=2,
        ).eval()
        model = ray.train.torch.prepare_model(model)
        image = torch.zeros((1, 3, 32, 32), dtype=torch.float32, device=device)
        with torch.no_grad():
            output = model(image)
        if tuple(output.shape) != (1, 2) or not bool(torch.isfinite(output).all()):
            raise RuntimeError("classification smoke returned invalid output")
        if use_gpu:
            torch.cuda.synchronize()
    except Exception as error:
        issues.append(_issue_document("classification_smoke_failed", str(error)))

    worker_document = {
        "worker_index": rank,
        "node_id": node_id,
        "python_implementation": python_implementation,
        "python_version": python_version,
        "ray_version": ray_version,
        "torch_version": torch_version,
        "torchvision_version": torchvision_version,
        "worker_version": worker_version,
        "worker_record_digest": worker_record_digest,
        "cuda_available": cuda_available,
        "accelerator_ids": list(accelerator_ids),
        "request_digest": actual_request_digest,
        "issues": issues,
    }
    gathered: list[object] = [None] * world_size
    dist.all_gather_object(gathered, worker_document)

    checkpoint_document = {
        "format": _CHECKPOINT_FORMAT,
        "probe_id": str(config["probe_id"]),
        "request_digest": expected_request_digest,
        "nonce": str(config["nonce"]),
        "world_size": world_size,
    }
    checkpoint_payload = canonical_json_bytes(checkpoint_document)
    metrics = {
        "worker_reports": gathered,
        "checkpoint_digest": sha256_bytes(checkpoint_payload),
        "world_size": world_size,
    }
    if rank == 0:
        with tempfile.TemporaryDirectory(prefix="screph-ray-preflight-") as directory:
            Path(directory, "preflight.json").write_bytes(checkpoint_payload)
            ray.train.report(
                metrics,
                checkpoint=Checkpoint.from_directory(directory),
            )
    else:
        ray.train.report(metrics)


def _driver_issues(
    request,
    *,
    driver_python_implementation: str,
    driver_python_version: str,
    driver_ray_version: str,
    driver_torch_version: str,
    driver_torchvision_version: str,
    driver_worker_version: str,
    driver_worker_record_digest: str,
    driver_source_installed: bool,
) -> list[RayPreflightIssue]:
    issues: list[RayPreflightIssue] = []
    if _release(request.dashboard_ray_version) != request.expected_ray_release:
        issues.append(
            _issue(
                "dashboard_ray_version_mismatch",
                f"Ray Dashboard reports {request.dashboard_ray_version}; expected "
                f"{request.expected_ray_release}.",
            )
        )
    if _release(driver_ray_version) != request.expected_ray_release:
        issues.append(
            _issue(
                "driver_ray_version_mismatch",
                f"Ray driver uses {driver_ray_version}; expected "
                f"{request.expected_ray_release}.",
            )
        )
    if _release(driver_ray_version) != _release(request.dashboard_ray_version):
        issues.append(
            _issue(
                "dashboard_driver_ray_mismatch",
                "Ray Dashboard and job driver report different releases.",
            )
        )
    if driver_python_implementation != "CPython" or _python_abi(
        driver_python_version
    ) != request.expected_python_abi:
        issues.append(
            _issue(
                "driver_python_abi_mismatch",
                f"Ray driver uses {driver_python_implementation} "
                f"{driver_python_version}; expected CPython "
                f"{request.expected_python_abi}.",
            )
        )
    if _release(driver_torch_version) != request.expected_torch_release:
        issues.append(
            _issue(
                "driver_torch_version_mismatch",
                f"Ray driver PyTorch is {driver_torch_version or 'missing'}; expected "
                f"{request.expected_torch_release}.",
            )
        )
    if _release(driver_torchvision_version) != request.expected_torchvision_release:
        issues.append(
            _issue(
                "driver_torchvision_version_mismatch",
                f"Ray driver TorchVision is "
                f"{driver_torchvision_version or 'missing'}; expected "
                f"{request.expected_torchvision_release}.",
            )
        )
    if driver_worker_version != request.expected_worker_version:
        issues.append(
            _issue(
                "driver_worker_version_mismatch",
                f"Ray driver has Screph-ML-Workers "
                f"{driver_worker_version or 'missing'}; expected "
                f"{request.expected_worker_version}.",
            )
        )
    if driver_worker_record_digest != request.expected_worker_record_digest:
        issues.append(
            _issue(
                "driver_worker_record_digest_mismatch",
                "Ray driver worker build differs from the local managed runtime.",
            )
        )
    if not driver_source_installed:
        issues.append(
            _issue(
                "driver_worker_source_not_installed",
                "Distributed classification was imported outside the installed worker wheel.",
            )
        )
    return issues


def _uniformity_issues(
    reports: tuple[RayPreflightWorkerReport, ...],
) -> tuple[RayPreflightIssue, ...]:
    fields = (
        ("python_version", "Python"),
        ("ray_version", "Ray"),
        ("torch_version", "PyTorch"),
        ("torchvision_version", "TorchVision"),
        ("worker_version", "Screph-ML-Workers"),
        ("worker_record_digest", "Screph-ML-Workers RECORD"),
    )
    issues: list[RayPreflightIssue] = []
    for field_name, label in fields:
        if len({getattr(report, field_name) for report in reports}) > 1:
            issues.append(
                _issue(
                    "worker_runtime_not_uniform",
                    f"Allocated workers do not use one uniform {label} identity.",
                )
            )
    return tuple(issues)


def _read_checkpoint(result, request, *, request_digest: str) -> str:
    if result.checkpoint is None:
        raise RuntimeError("Ray Train did not persist the rank-zero checkpoint")
    with result.checkpoint.as_directory() as directory:
        payload = Path(directory, "preflight.json").resolve(strict=True).read_bytes()
    document = parse_canonical_json_bytes(payload, max_bytes=64 * 1024)
    expected = {
        "format": _CHECKPOINT_FORMAT,
        "probe_id": request.probe_id,
        "request_digest": request_digest,
        "nonce": request.nonce,
        "world_size": request.ray_num_workers,
    }
    if document != expected:
        raise RuntimeError("Ray Train returned a checkpoint for a different probe")
    digest = sha256_bytes(payload)
    if digest != str(result.metrics.get("checkpoint_digest") or ""):
        raise RuntimeError("Ray Train checkpoint bytes differ from reported metrics")
    return digest


def run(invocation_token: str) -> int:
    invocation = decode_ray_preflight_invocation(invocation_token)
    try:
        request = read_ray_preflight_request(
            invocation.request_path,
            expected_digest=invocation.request_digest,
        )
    except Exception as error:
        return _abort(
            "shared_request_unreadable",
            f"Cluster cannot read the exact Screph request: {error}",
        )
    if request.probe_id != invocation.probe_id:
        return _abort("request_identity_mismatch", "Request and job probe IDs differ.")

    os.environ["RAY_TRAIN_V2_ENABLED"] = "1"
    try:
        import ray

        ray.init(address="auto")
    except Exception as error:
        return _abort("ray_train_unavailable", str(error))

    try:
        driver_python_implementation = platform.python_implementation()
        driver_python_version = platform.python_version()
        driver_ray_version = str(ray.__version__)
        driver_torch_version = ""
        driver_torchvision_version = ""
        issues: list[RayPreflightIssue] = []
        trainer_types = None
        try:
            import torch
            import torchvision
            from ray.train import FailureConfig, RunConfig, ScalingConfig
            from ray.train.torch import TorchTrainer

            driver_torch_version = str(torch.__version__)
            driver_torchvision_version = str(torchvision.__version__)
            trainer_types = (FailureConfig, RunConfig, ScalingConfig, TorchTrainer)
        except Exception as error:
            issues.append(
                _issue(
                    "ray_train_unavailable",
                    f"Ray Train/Torch/TorchVision cannot be imported: {error}",
                )
            )

        driver_worker_version = ""
        driver_worker_record_digest = ""
        driver_source_installed = False
        try:
            import training_experiments.distributed_classification as worker_module

            (
                driver_worker_version,
                driver_worker_record_digest,
                driver_source_installed,
            ) = installed_worker_identity(str(worker_module.__file__ or ""))
        except Exception as error:
            issues.append(_issue("driver_worker_import_failed", str(error)))
        issues.extend(
            _driver_issues(
                request,
                driver_python_implementation=driver_python_implementation,
                driver_python_version=driver_python_version,
                driver_ray_version=driver_ray_version,
                driver_torch_version=driver_torch_version,
                driver_torchvision_version=driver_torchvision_version,
                driver_worker_version=driver_worker_version,
                driver_worker_record_digest=driver_worker_record_digest,
                driver_source_installed=driver_source_installed,
            )
        )

        reports: tuple[RayPreflightWorkerReport, ...] = ()
        storage_roundtrip_digest = ""
        if trainer_types is not None:
            FailureConfig, RunConfig, ScalingConfig, TorchTrainer = trainer_types
            trainer = TorchTrainer(
                train_loop_per_worker=ray_preflight_train_loop,
                train_loop_config={
                    "probe_id": request.probe_id,
                    "nonce": request.nonce,
                    "request_path": invocation.request_path,
                    "request_digest": invocation.request_digest,
                    "world_size": request.ray_num_workers,
                    "use_gpu": request.ray_use_gpu,
                    "python_abi": request.expected_python_abi,
                    "ray_release": request.expected_ray_release,
                    "torch_release": request.expected_torch_release,
                    "torchvision_release": request.expected_torchvision_release,
                    "worker_version": request.expected_worker_version,
                    "worker_record_digest": request.expected_worker_record_digest,
                },
                scaling_config=ScalingConfig(
                    num_workers=request.ray_num_workers,
                    use_gpu=request.ray_use_gpu,
                ),
                run_config=RunConfig(
                    name=invocation.submission_id,
                    storage_path=request.ray_storage_path,
                    failure_config=FailureConfig(
                        max_failures=0,
                        controller_failure_limit=0,
                    ),
                ),
            )
            try:
                result = trainer.fit()
                metrics = result.metrics
                if not isinstance(metrics, Mapping):
                    raise RuntimeError("Ray Train returned invalid preflight metrics")
                documents = metrics.get("worker_reports")
                if not isinstance(documents, list):
                    raise RuntimeError("Ray Train omitted worker reports")
                reports = tuple(
                    sorted(
                        (
                            RayPreflightWorkerReport.from_document(document)
                            for document in documents
                        ),
                        key=lambda report: report.worker_index,
                    )
                )
                storage_roundtrip_digest = _read_checkpoint(
                    result,
                    request,
                    request_digest=invocation.request_digest,
                )
            except Exception as error:
                issues.append(_issue("torch_trainer_failed", str(error)))

        requested_workers = request.ray_num_workers
        if tuple(report.worker_index for report in reports) != tuple(
            range(requested_workers)
        ):
            issues.append(
                _issue(
                    "worker_count_mismatch",
                    f"TorchTrainer reported {len(reports)} of {requested_workers} workers.",
                )
            )
        for report in reports:
            issues.extend(
                _issue(
                    issue.code,
                    f"Worker {report.worker_index + 1}: {issue.detail}",
                )
                for issue in report.issues
            )
        issues.extend(_uniformity_issues(reports))

        resources = ray.cluster_resources()
        available = ray.available_resources()
        receipt = RayPreflightReceipt(
            probe_id=request.probe_id,
            submission_id=invocation.submission_id,
            request_digest=invocation.request_digest,
            execution_digest=request.execution_digest,
            created_at=datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            status="ready" if not issues else "incompatible",
            dashboard_ray_version=request.dashboard_ray_version,
            driver_python_implementation=driver_python_implementation,
            driver_python_version=driver_python_version,
            driver_ray_version=driver_ray_version,
            driver_torch_version=driver_torch_version,
            driver_torchvision_version=driver_torchvision_version,
            driver_worker_version=driver_worker_version,
            driver_worker_record_digest=driver_worker_record_digest,
            storage_roundtrip_digest=storage_roundtrip_digest,
            cpu_capacity=float(resources.get("CPU", 0.0) or 0.0),
            cpu_available=float(available.get("CPU", 0.0) or 0.0),
            gpu_capacity=float(resources.get("GPU", 0.0) or 0.0),
            gpu_available=float(available.get("GPU", 0.0) or 0.0),
            workers=reports,
            issues=tuple(issues),
        )
        _publish_receipt(invocation.receipt_path, receipt)
        return 0
    finally:
        ray.shutdown()


def _publish_receipt(path: str, receipt: RayPreflightReceipt) -> None:
    destination = Path(path).resolve(strict=False)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.parent / f".{destination.name}.tmp-{uuid4().hex}"
    temporary.write_bytes(canonical_json_bytes(receipt.to_document()))
    os.replace(temporary, destination)


def _abort(code: str, detail: str) -> int:
    print(f"{_ERROR_MARKER} code={code} detail={detail}", file=sys.stderr, flush=True)
    return 2


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Screph Ray cluster preflight")
    parser.add_argument("--request", required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        return run(args.request)
    except BaseException as error:
        return _abort(type(error).__name__, str(error) or type(error).__name__)


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = ["main", "ray_preflight_train_loop", "run"]
