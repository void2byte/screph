"""Strict base-side contract for one disposable Ray cluster preflight job."""

from __future__ import annotations

import base64
from dataclasses import dataclass
from datetime import UTC, datetime
import os
from pathlib import Path
import subprocess
import sys
import time
from typing import Callable, Mapping
from uuid import uuid4

from project_core import (
    canonical_json_bytes,
    canonical_json_digest,
    parse_canonical_json_bytes,
    sha256_bytes,
    validate_sha256_digest,
    validate_utc_timestamp,
)

from .execution import RAY_EXECUTOR, TrainingExecutionRequest, ray_cluster_path
from .ray_executor import RayExecutorError, RayJobInfo, RayJobsClient


RAY_PREFLIGHT_REQUEST_FORMAT = "screph.ray-cluster-preflight-request.v1"
RAY_PREFLIGHT_RECEIPT_FORMAT = "screph.ray-cluster-preflight-receipt.v1"
RAY_PREFLIGHT_INVOCATION_FORMAT = "screph.ray-cluster-preflight-invocation.v1"
RAY_PREFLIGHT_REQUEST_NAME = "request.json"
RAY_PREFLIGHT_RECEIPT_NAME = "receipt.json"
MAX_RAY_PREFLIGHT_DOCUMENT_BYTES = 1024 * 1024

SUPPORTED_RAY_RELEASE = "2.57.0"
SUPPORTED_TORCH_RELEASE = "2.6.0"
SUPPORTED_TORCHVISION_RELEASE = "0.21.0"


class RayClusterPreflightError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        self.code = _required_token(code, "preflight error code")
        super().__init__(str(message or code))


@dataclass(frozen=True, slots=True)
class RayPreflightIssue:
    code: str
    detail: str

    def __post_init__(self) -> None:
        _required_token(self.code, "issue code")
        if type(self.detail) is not str or not self.detail or len(self.detail) > 4096:
            raise ValueError("Ray preflight issue detail is invalid")

    def to_document(self) -> dict[str, str]:
        return {"code": self.code, "detail": self.detail}

    @classmethod
    def from_document(cls, document: object) -> "RayPreflightIssue":
        if not isinstance(document, Mapping) or set(document) != {"code", "detail"}:
            raise ValueError("Ray preflight issue fields differ")
        return cls(
            code=_required_str(document["code"], "issue code"),
            detail=_required_str(document["detail"], "issue detail"),
        )


@dataclass(frozen=True, slots=True)
class RayPreflightWorkerReport:
    worker_index: int
    node_id: str
    python_implementation: str
    python_version: str
    ray_version: str
    torch_version: str
    torchvision_version: str
    worker_version: str
    worker_record_digest: str
    cuda_available: bool
    accelerator_ids: tuple[str, ...]
    request_digest: str
    issues: tuple[RayPreflightIssue, ...]

    def __post_init__(self) -> None:
        if type(self.worker_index) is not int or self.worker_index < 0:
            raise ValueError("Ray preflight worker index is invalid")
        for field_name in (
            "node_id",
            "python_implementation",
            "python_version",
            "ray_version",
            "torch_version",
            "torchvision_version",
            "worker_version",
            "worker_record_digest",
            "request_digest",
        ):
            if type(getattr(self, field_name)) is not str:
                raise ValueError(f"Ray preflight worker {field_name} must be str")
        if self.worker_record_digest:
            validate_sha256_digest(self.worker_record_digest)
        if self.request_digest:
            validate_sha256_digest(self.request_digest)
        if type(self.cuda_available) is not bool:
            raise ValueError("Ray preflight cuda_available must be bool")
        if not all(type(value) is str and value for value in self.accelerator_ids):
            raise ValueError("Ray preflight accelerator IDs are invalid")
        if not all(isinstance(issue, RayPreflightIssue) for issue in self.issues):
            raise ValueError("Ray preflight worker issues are invalid")

    def to_document(self) -> dict[str, object]:
        return {
            "worker_index": self.worker_index,
            "node_id": self.node_id,
            "python_implementation": self.python_implementation,
            "python_version": self.python_version,
            "ray_version": self.ray_version,
            "torch_version": self.torch_version,
            "torchvision_version": self.torchvision_version,
            "worker_version": self.worker_version,
            "worker_record_digest": self.worker_record_digest,
            "cuda_available": self.cuda_available,
            "accelerator_ids": list(self.accelerator_ids),
            "request_digest": self.request_digest,
            "issues": [issue.to_document() for issue in self.issues],
        }

    @classmethod
    def from_document(cls, document: object) -> "RayPreflightWorkerReport":
        expected = {
            "worker_index",
            "node_id",
            "python_implementation",
            "python_version",
            "ray_version",
            "torch_version",
            "torchvision_version",
            "worker_version",
            "worker_record_digest",
            "cuda_available",
            "accelerator_ids",
            "request_digest",
            "issues",
        }
        if not isinstance(document, Mapping) or set(document) != expected:
            raise ValueError("Ray preflight worker report fields differ")
        accelerator_ids = document["accelerator_ids"]
        issues = document["issues"]
        if not isinstance(accelerator_ids, list) or not isinstance(issues, list):
            raise ValueError("Ray preflight worker report lists are invalid")
        return cls(
            worker_index=_required_int(document["worker_index"], "worker_index"),
            node_id=_required_str(document["node_id"], "node_id"),
            python_implementation=_required_str(
                document["python_implementation"], "python_implementation"
            ),
            python_version=_required_str(document["python_version"], "python_version"),
            ray_version=_required_str(document["ray_version"], "ray_version"),
            torch_version=_required_str(document["torch_version"], "torch_version"),
            torchvision_version=_required_str(
                document["torchvision_version"], "torchvision_version"
            ),
            worker_version=_required_str(document["worker_version"], "worker_version"),
            worker_record_digest=_required_str(
                document["worker_record_digest"], "worker_record_digest"
            ),
            cuda_available=_required_bool(
                document["cuda_available"], "cuda_available"
            ),
            accelerator_ids=tuple(
                _required_str(value, "accelerator_id") for value in accelerator_ids
            ),
            request_digest=_required_str(document["request_digest"], "request_digest"),
            issues=tuple(RayPreflightIssue.from_document(value) for value in issues),
        )


@dataclass(frozen=True, slots=True)
class RayPreflightRequest:
    probe_id: str
    nonce: str
    execution_digest: str
    ray_storage_path: str
    ray_num_workers: int
    ray_use_gpu: bool
    dashboard_ray_version: str
    expected_worker_version: str
    expected_worker_record_digest: str
    expected_python_abi: str
    expected_ray_release: str
    expected_torch_release: str
    expected_torchvision_release: str
    created_at: str

    def __post_init__(self) -> None:
        _required_prefixed_hex(self.probe_id, "ray-preflight:", "probe_id")
        _required_hex(self.nonce, 32, "nonce")
        validate_sha256_digest(self.execution_digest)
        if (
            not self.ray_storage_path
            or "\n" in self.ray_storage_path
            or "\r" in self.ray_storage_path
        ):
            raise ValueError("Ray preflight storage path is invalid")
        if type(self.ray_num_workers) is not int or not 1 <= self.ray_num_workers <= 64:
            raise ValueError("Ray preflight worker count is invalid")
        if type(self.ray_use_gpu) is not bool:
            raise ValueError("Ray preflight GPU policy is invalid")
        validate_sha256_digest(self.expected_worker_record_digest)
        for field_name in (
            "dashboard_ray_version",
            "expected_worker_version",
            "expected_python_abi",
            "expected_ray_release",
            "expected_torch_release",
            "expected_torchvision_release",
        ):
            value = getattr(self, field_name)
            if type(value) is not str or not value or len(value) > 128:
                raise ValueError(f"Ray preflight {field_name} is invalid")
        validate_utc_timestamp(self.created_at)

    def to_document(self) -> dict[str, object]:
        return {
            "format": RAY_PREFLIGHT_REQUEST_FORMAT,
            "probe_id": self.probe_id,
            "nonce": self.nonce,
            "execution_digest": self.execution_digest,
            "ray_storage_path": self.ray_storage_path,
            "ray_num_workers": self.ray_num_workers,
            "ray_use_gpu": self.ray_use_gpu,
            "dashboard_ray_version": self.dashboard_ray_version,
            "expected_worker_version": self.expected_worker_version,
            "expected_worker_record_digest": self.expected_worker_record_digest,
            "expected_python_abi": self.expected_python_abi,
            "expected_ray_release": self.expected_ray_release,
            "expected_torch_release": self.expected_torch_release,
            "expected_torchvision_release": self.expected_torchvision_release,
            "created_at": self.created_at,
        }

    @classmethod
    def from_document(cls, document: object) -> "RayPreflightRequest":
        expected = {
            "format",
            "probe_id",
            "nonce",
            "execution_digest",
            "ray_storage_path",
            "ray_num_workers",
            "ray_use_gpu",
            "dashboard_ray_version",
            "expected_worker_version",
            "expected_worker_record_digest",
            "expected_python_abi",
            "expected_ray_release",
            "expected_torch_release",
            "expected_torchvision_release",
            "created_at",
        }
        if (
            not isinstance(document, Mapping)
            or set(document) != expected
            or document.get("format") != RAY_PREFLIGHT_REQUEST_FORMAT
        ):
            raise ValueError("Ray preflight request fields differ")
        return cls(
            probe_id=_required_str(document["probe_id"], "probe_id"),
            nonce=_required_str(document["nonce"], "nonce"),
            execution_digest=_required_str(
                document["execution_digest"], "execution_digest"
            ),
            ray_storage_path=_required_str(
                document["ray_storage_path"], "ray_storage_path"
            ),
            ray_num_workers=_required_int(
                document["ray_num_workers"], "ray_num_workers"
            ),
            ray_use_gpu=_required_bool(document["ray_use_gpu"], "ray_use_gpu"),
            dashboard_ray_version=_required_str(
                document["dashboard_ray_version"], "dashboard_ray_version"
            ),
            expected_worker_version=_required_str(
                document["expected_worker_version"], "expected_worker_version"
            ),
            expected_worker_record_digest=_required_str(
                document["expected_worker_record_digest"],
                "expected_worker_record_digest",
            ),
            expected_python_abi=_required_str(
                document["expected_python_abi"], "expected_python_abi"
            ),
            expected_ray_release=_required_str(
                document["expected_ray_release"], "expected_ray_release"
            ),
            expected_torch_release=_required_str(
                document["expected_torch_release"], "expected_torch_release"
            ),
            expected_torchvision_release=_required_str(
                document["expected_torchvision_release"],
                "expected_torchvision_release",
            ),
            created_at=_required_str(document["created_at"], "created_at"),
        )


@dataclass(frozen=True, slots=True)
class RayPreflightInvocation:
    probe_id: str
    submission_id: str
    request_path: str
    receipt_path: str
    request_digest: str

    def __post_init__(self) -> None:
        _required_prefixed_hex(self.probe_id, "ray-preflight:", "probe_id")
        _required_token(self.submission_id, "submission_id")
        for field_name in ("request_path", "receipt_path"):
            value = getattr(self, field_name)
            if type(value) is not str or not value or "\n" in value or "\r" in value:
                raise ValueError(f"Ray preflight {field_name} is invalid")
        validate_sha256_digest(self.request_digest)

    def to_document(self) -> dict[str, str]:
        return {
            "format": RAY_PREFLIGHT_INVOCATION_FORMAT,
            "probe_id": self.probe_id,
            "submission_id": self.submission_id,
            "request_path": self.request_path,
            "receipt_path": self.receipt_path,
            "request_digest": self.request_digest,
        }

    @classmethod
    def from_document(cls, document: object) -> "RayPreflightInvocation":
        expected = {
            "format",
            "probe_id",
            "submission_id",
            "request_path",
            "receipt_path",
            "request_digest",
        }
        if (
            not isinstance(document, Mapping)
            or set(document) != expected
            or document.get("format") != RAY_PREFLIGHT_INVOCATION_FORMAT
        ):
            raise ValueError("Ray preflight invocation fields differ")
        return cls(
            probe_id=_required_str(document["probe_id"], "probe_id"),
            submission_id=_required_str(document["submission_id"], "submission_id"),
            request_path=_required_str(document["request_path"], "request_path"),
            receipt_path=_required_str(document["receipt_path"], "receipt_path"),
            request_digest=_required_str(
                document["request_digest"], "request_digest"
            ),
        )


@dataclass(frozen=True, slots=True)
class RayPreflightReceipt:
    probe_id: str
    submission_id: str
    request_digest: str
    execution_digest: str
    created_at: str
    status: str
    dashboard_ray_version: str
    driver_python_implementation: str
    driver_python_version: str
    driver_ray_version: str
    driver_torch_version: str
    driver_torchvision_version: str
    driver_worker_version: str
    driver_worker_record_digest: str
    storage_roundtrip_digest: str
    cpu_capacity: float
    cpu_available: float
    gpu_capacity: float
    gpu_available: float
    workers: tuple[RayPreflightWorkerReport, ...]
    issues: tuple[RayPreflightIssue, ...]

    def __post_init__(self) -> None:
        _required_prefixed_hex(self.probe_id, "ray-preflight:", "probe_id")
        _required_token(self.submission_id, "submission_id")
        validate_sha256_digest(self.request_digest)
        validate_sha256_digest(self.execution_digest)
        validate_utc_timestamp(self.created_at)
        if self.status not in {"ready", "incompatible"}:
            raise ValueError("Ray preflight receipt status is invalid")
        for field_name in (
            "dashboard_ray_version",
            "driver_python_implementation",
            "driver_python_version",
            "driver_ray_version",
            "driver_torch_version",
            "driver_torchvision_version",
            "driver_worker_version",
            "driver_worker_record_digest",
            "storage_roundtrip_digest",
        ):
            if type(getattr(self, field_name)) is not str:
                raise ValueError(f"Ray preflight {field_name} must be str")
        if self.driver_worker_record_digest:
            validate_sha256_digest(self.driver_worker_record_digest)
        if self.storage_roundtrip_digest:
            validate_sha256_digest(self.storage_roundtrip_digest)
        for field_name in (
            "cpu_capacity",
            "cpu_available",
            "gpu_capacity",
            "gpu_available",
        ):
            value = getattr(self, field_name)
            if type(value) not in {int, float} or value < 0:
                raise ValueError(f"Ray preflight {field_name} is invalid")
        if not all(isinstance(item, RayPreflightWorkerReport) for item in self.workers):
            raise ValueError("Ray preflight workers are invalid")
        if not all(isinstance(item, RayPreflightIssue) for item in self.issues):
            raise ValueError("Ray preflight issues are invalid")
        if (self.status == "ready") != (not self.issues):
            raise ValueError("Ray preflight status and issues disagree")

    @property
    def ready(self) -> bool:
        return self.status == "ready"

    @property
    def node_count(self) -> int:
        return len({worker.node_id for worker in self.workers if worker.node_id})

    def to_document(self) -> dict[str, object]:
        return {
            "format": RAY_PREFLIGHT_RECEIPT_FORMAT,
            "probe_id": self.probe_id,
            "submission_id": self.submission_id,
            "request_digest": self.request_digest,
            "execution_digest": self.execution_digest,
            "created_at": self.created_at,
            "status": self.status,
            "dashboard_ray_version": self.dashboard_ray_version,
            "driver_python_implementation": self.driver_python_implementation,
            "driver_python_version": self.driver_python_version,
            "driver_ray_version": self.driver_ray_version,
            "driver_torch_version": self.driver_torch_version,
            "driver_torchvision_version": self.driver_torchvision_version,
            "driver_worker_version": self.driver_worker_version,
            "driver_worker_record_digest": self.driver_worker_record_digest,
            "storage_roundtrip_digest": self.storage_roundtrip_digest,
            "cpu_capacity": float(self.cpu_capacity),
            "cpu_available": float(self.cpu_available),
            "gpu_capacity": float(self.gpu_capacity),
            "gpu_available": float(self.gpu_available),
            "workers": [worker.to_document() for worker in self.workers],
            "issues": [issue.to_document() for issue in self.issues],
        }

    @classmethod
    def from_document(cls, document: object) -> "RayPreflightReceipt":
        expected = {
            "format",
            "probe_id",
            "submission_id",
            "request_digest",
            "execution_digest",
            "created_at",
            "status",
            "dashboard_ray_version",
            "driver_python_implementation",
            "driver_python_version",
            "driver_ray_version",
            "driver_torch_version",
            "driver_torchvision_version",
            "driver_worker_version",
            "driver_worker_record_digest",
            "storage_roundtrip_digest",
            "cpu_capacity",
            "cpu_available",
            "gpu_capacity",
            "gpu_available",
            "workers",
            "issues",
        }
        if (
            not isinstance(document, Mapping)
            or set(document) != expected
            or document.get("format") != RAY_PREFLIGHT_RECEIPT_FORMAT
        ):
            raise ValueError("Ray preflight receipt fields differ")
        workers = document["workers"]
        issues = document["issues"]
        if not isinstance(workers, list) or not isinstance(issues, list):
            raise ValueError("Ray preflight receipt lists are invalid")
        return cls(
            probe_id=_required_str(document["probe_id"], "probe_id"),
            submission_id=_required_str(document["submission_id"], "submission_id"),
            request_digest=_required_str(
                document["request_digest"], "request_digest"
            ),
            execution_digest=_required_str(
                document["execution_digest"], "execution_digest"
            ),
            created_at=_required_str(document["created_at"], "created_at"),
            status=_required_str(document["status"], "status"),
            dashboard_ray_version=_required_str(
                document["dashboard_ray_version"], "dashboard_ray_version"
            ),
            driver_python_implementation=_required_str(
                document["driver_python_implementation"],
                "driver_python_implementation",
            ),
            driver_python_version=_required_str(
                document["driver_python_version"], "driver_python_version"
            ),
            driver_ray_version=_required_str(
                document["driver_ray_version"], "driver_ray_version"
            ),
            driver_torch_version=_required_str(
                document["driver_torch_version"], "driver_torch_version"
            ),
            driver_torchvision_version=_required_str(
                document["driver_torchvision_version"],
                "driver_torchvision_version",
            ),
            driver_worker_version=_required_str(
                document["driver_worker_version"], "driver_worker_version"
            ),
            driver_worker_record_digest=_required_str(
                document["driver_worker_record_digest"],
                "driver_worker_record_digest",
            ),
            storage_roundtrip_digest=_required_str(
                document["storage_roundtrip_digest"],
                "storage_roundtrip_digest",
            ),
            cpu_capacity=_required_number(document["cpu_capacity"], "cpu_capacity"),
            cpu_available=_required_number(
                document["cpu_available"], "cpu_available"
            ),
            gpu_capacity=_required_number(document["gpu_capacity"], "gpu_capacity"),
            gpu_available=_required_number(
                document["gpu_available"], "gpu_available"
            ),
            workers=tuple(
                RayPreflightWorkerReport.from_document(value) for value in workers
            ),
            issues=tuple(RayPreflightIssue.from_document(value) for value in issues),
        )


@dataclass(frozen=True, slots=True)
class RayClusterPreflightResult:
    request: RayPreflightRequest
    receipt: RayPreflightReceipt
    request_path: str
    receipt_path: str
    receipt_digest: str
    qualified_monotonic: float

    def __post_init__(self) -> None:
        for field_name in ("request_path", "receipt_path"):
            value = getattr(self, field_name)
            if type(value) is not str or not value:
                raise ValueError(f"Ray cluster preflight {field_name} is invalid")
        validate_sha256_digest(self.receipt_digest)
        if (
            type(self.qualified_monotonic) not in {int, float}
            or self.qualified_monotonic < 0
        ):
            raise ValueError("Ray cluster preflight monotonic time is invalid")


def encode_ray_preflight_invocation(invocation: RayPreflightInvocation) -> str:
    payload = canonical_json_bytes(invocation.to_document())
    return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")


def decode_ray_preflight_invocation(token: str) -> RayPreflightInvocation:
    normalized = _required_token(token, "Ray preflight invocation token")
    try:
        raw = base64.urlsafe_b64decode(normalized + "=" * (-len(normalized) % 4))
    except (ValueError, TypeError) as error:
        raise ValueError("Ray preflight invocation token is invalid") from error
    document = parse_canonical_json_bytes(
        raw,
        max_bytes=MAX_RAY_PREFLIGHT_DOCUMENT_BYTES,
    )
    return RayPreflightInvocation.from_document(document)


def ray_preflight_execution_digest(execution: TrainingExecutionRequest) -> str:
    if execution.executor != RAY_EXECUTOR:
        raise ValueError("Ray preflight execution digest requires Ray")
    return canonical_json_digest(
        {
            "executor": execution.executor,
            "ray_dashboard_url": execution.ray_dashboard_url,
            "ray_auth_token_path": execution.ray_auth_token_path,
            "local_exchange_root": execution.local_exchange_root,
            "cluster_exchange_root": execution.cluster_exchange_root,
            "ray_storage_path": execution.ray_storage_path,
            "ray_num_workers": execution.ray_num_workers,
            "ray_use_gpu": execution.ray_use_gpu,
        }
    )


def managed_worker_identity(
    python_command: tuple[str, ...],
    *,
    checkpoint: Callable[[], None],
) -> tuple[str, str]:
    if not python_command or not all(type(item) is str and item for item in python_command):
        raise ValueError("Managed ML runtime Python command is required")
    checkpoint()
    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    environment.pop("PYTHONHOME", None)
    completed = subprocess.run(
        [
            *python_command,
            "-I",
            "-m",
            "training_experiments.worker_identity",
        ],
        capture_output=True,
        check=False,
        timeout=20.0,
        env=environment,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    checkpoint()
    if completed.returncode != 0:
        diagnostic = completed.stderr.decode("utf-8", errors="replace").strip()
        raise RayClusterPreflightError(
            "local_worker_identity_failed",
            diagnostic or "Managed ML runtime could not report its worker identity.",
        )
    payload = completed.stdout
    if len(payload) > 64 * 1024:
        raise RayClusterPreflightError(
            "local_worker_identity_failed",
            "Managed ML runtime returned an oversized worker identity.",
        )
    document = parse_canonical_json_bytes(payload.strip(), max_bytes=64 * 1024)
    expected = {
        "format",
        "distribution",
        "version",
        "record_digest",
        "source_installed",
    }
    if (
        not isinstance(document, Mapping)
        or set(document) != expected
        or document.get("format") != "screph.ml-worker-identity.v1"
        or document.get("distribution") != "Screph-ML-Workers"
        or document.get("source_installed") is not True
    ):
        raise RayClusterPreflightError(
            "local_worker_identity_failed",
            "Managed ML runtime returned an invalid worker identity.",
        )
    version = _required_str(document["version"], "local worker version")
    record_digest = _required_str(
        document["record_digest"], "local worker RECORD digest"
    )
    if not version:
        raise RayClusterPreflightError(
            "local_worker_distribution_missing",
            "Screph-ML-Workers is not installed in the managed ML runtime.",
        )
    validate_sha256_digest(record_digest)
    return version, record_digest


def run_managed_ray_cluster_preflight(
    execution: TrainingExecutionRequest,
    *,
    python_command: tuple[str, ...],
    expected_worker_version: str,
    checkpoint: Callable[[], None],
    timeout_seconds: float = 120.0,
) -> RayClusterPreflightResult:
    worker_version, worker_record_digest = managed_worker_identity(
        python_command,
        checkpoint=checkpoint,
    )
    if worker_version != expected_worker_version:
        raise RayClusterPreflightError(
            "local_worker_version_mismatch",
            f"Managed ML runtime has Screph-ML-Workers {worker_version}; "
            f"Screph requires {expected_worker_version}.",
        )
    return run_ray_cluster_preflight(
        execution,
        expected_worker_version=expected_worker_version,
        expected_worker_record_digest=worker_record_digest,
        checkpoint=checkpoint,
        timeout_seconds=timeout_seconds,
    )


def read_ray_preflight_request(
    path: str | Path,
    *,
    expected_digest: str = "",
) -> RayPreflightRequest:
    payload = Path(path).resolve(strict=True).read_bytes()
    if expected_digest and sha256_bytes(payload) != expected_digest:
        raise ValueError("Ray preflight request digest differs")
    document = parse_canonical_json_bytes(
        payload,
        max_bytes=MAX_RAY_PREFLIGHT_DOCUMENT_BYTES,
    )
    return RayPreflightRequest.from_document(document)


def read_ray_preflight_receipt(
    path: str | Path,
    *,
    request: RayPreflightRequest,
    invocation: RayPreflightInvocation,
) -> tuple[RayPreflightReceipt, str]:
    payload = Path(path).resolve(strict=True).read_bytes()
    document = parse_canonical_json_bytes(
        payload,
        max_bytes=MAX_RAY_PREFLIGHT_DOCUMENT_BYTES,
    )
    receipt = RayPreflightReceipt.from_document(document)
    _validate_receipt(receipt, request=request, invocation=invocation)
    return receipt, sha256_bytes(payload)


def run_ray_cluster_preflight(
    execution: TrainingExecutionRequest,
    *,
    expected_worker_version: str,
    expected_worker_record_digest: str,
    checkpoint: Callable[[], None],
    timeout_seconds: float = 120.0,
    poll_interval_seconds: float = 0.5,
) -> RayClusterPreflightResult:
    if execution.executor != RAY_EXECUTOR:
        raise ValueError("Ray cluster preflight requires Ray execution settings")
    if type(expected_worker_version) is not str or not expected_worker_version:
        raise ValueError("Expected Screph-ML-Workers version is required")
    validate_sha256_digest(expected_worker_record_digest)
    timeout = float(timeout_seconds)
    poll_interval = float(poll_interval_seconds)
    if not 5.0 <= timeout <= 300.0:
        raise ValueError("Ray cluster preflight timeout must be in 5..300 seconds")
    if not 0.1 <= poll_interval <= 5.0:
        raise ValueError("Ray cluster preflight poll interval must be in 0.1..5 seconds")

    checkpoint()
    client = RayJobsClient(
        execution.ray_dashboard_url,
        timeout_seconds=5.0,
        auth_token_path=execution.ray_auth_token_path,
    )
    version = client.version()
    dashboard_ray_version = str(
        version.get("ray_version") or version.get("version") or ""
    )
    if not dashboard_ray_version:
        raise RayClusterPreflightError(
            "jobs_api_version_missing",
            "Ray Jobs API did not report its Ray version.",
        )
    request, invocation, local_request_path, local_receipt_path = (
        _publish_preflight_request(
            execution,
            dashboard_ray_version=dashboard_ray_version,
            expected_worker_version=expected_worker_version,
            expected_worker_record_digest=expected_worker_record_digest,
        )
    )
    token = encode_ray_preflight_invocation(invocation)
    metadata = {
        "screph_preflight_id": request.probe_id,
        "screph_request_digest": invocation.request_digest,
        "screph_execution_digest": request.execution_digest,
    }
    checkpoint()
    client.submit_job(
        submission_id=invocation.submission_id,
        entrypoint=(
            "python -m training_experiments.ray_preflight_runner "
            f"--request {token}"
        ),
        metadata=metadata,
        runtime_env={"env_vars": {"RAY_TRAIN_V2_ENABLED": "1"}},
    )

    deadline = time.monotonic() + timeout
    while True:
        try:
            checkpoint()
        except Exception:
            _stop_preflight_job(client, invocation.submission_id)
            raise
        if time.monotonic() >= deadline:
            _stop_preflight_job(client, invocation.submission_id)
            raise RayClusterPreflightError(
                "preflight_timeout",
                "Ray cluster preflight timed out and the disposable job was stopped.",
            )
        info = client.get_job_info(invocation.submission_id)
        if not isinstance(info, RayJobInfo):
            raise RayClusterPreflightError(
                "job_status_invalid", "Ray returned an invalid preflight job status."
            )
        _validate_job_identity(info, invocation=invocation, metadata=metadata)
        if info.status in {"PENDING", "RUNNING"}:
            time.sleep(poll_interval)
            continue
        if info.status != "SUCCEEDED":
            diagnostic = _preflight_job_diagnostic(client, info)
            raise RayClusterPreflightError("preflight_job_failed", diagnostic)
        if not local_receipt_path.is_file():
            raise RayClusterPreflightError(
                "shared_receipt_missing",
                "Ray finished, but Screph cannot see the receipt. Check that the "
                "local and cluster paths point to the same writable shared folder.",
            )
        receipt, receipt_digest = read_ray_preflight_receipt(
            local_receipt_path,
            request=request,
            invocation=invocation,
        )
        return RayClusterPreflightResult(
            request=request,
            receipt=receipt,
            request_path=str(local_request_path),
            receipt_path=str(local_receipt_path.resolve(strict=True)),
            receipt_digest=receipt_digest,
            qualified_monotonic=time.monotonic(),
        )


def preflight_issue_summary(receipt: RayPreflightReceipt, *, limit: int = 6) -> str:
    selected = receipt.issues[: max(1, int(limit))]
    text = "; ".join(issue.detail for issue in selected)
    remaining = len(receipt.issues) - len(selected)
    return f"{text}; and {remaining} more issue(s)" if remaining > 0 else text


def _publish_preflight_request(
    execution: TrainingExecutionRequest,
    *,
    dashboard_ray_version: str,
    expected_worker_version: str,
    expected_worker_record_digest: str,
) -> tuple[RayPreflightRequest, RayPreflightInvocation, Path, Path]:
    local_root = Path(execution.local_exchange_root).expanduser().resolve(strict=False)
    local_root.mkdir(parents=True, exist_ok=True)
    if not local_root.is_dir():
        raise NotADirectoryError(str(local_root))
    token = uuid4().hex
    probe_id = f"ray-preflight:{token}"
    request = RayPreflightRequest(
        probe_id=probe_id,
        nonce=uuid4().hex,
        execution_digest=ray_preflight_execution_digest(execution),
        ray_storage_path=execution.ray_storage_path,
        ray_num_workers=execution.ray_num_workers,
        ray_use_gpu=execution.ray_use_gpu,
        dashboard_ray_version=dashboard_ray_version,
        expected_worker_version=expected_worker_version,
        expected_worker_record_digest=expected_worker_record_digest,
        expected_python_abi=f"{sys.version_info.major}.{sys.version_info.minor}",
        expected_ray_release=SUPPORTED_RAY_RELEASE,
        expected_torch_release=SUPPORTED_TORCH_RELEASE,
        expected_torchvision_release=SUPPORTED_TORCHVISION_RELEASE,
        created_at=_utc_now(),
    )
    request_dir = local_root / "preflight" / "requests" / token
    request_dir.mkdir(parents=True, exist_ok=False)
    local_request_path = request_dir / RAY_PREFLIGHT_REQUEST_NAME
    request_payload = canonical_json_bytes(request.to_document())
    temporary = request_dir / f".{RAY_PREFLIGHT_REQUEST_NAME}.tmp-{uuid4().hex}"
    temporary.write_bytes(request_payload)
    os.replace(temporary, local_request_path)
    local_receipt_path = (
        local_root
        / "preflight"
        / "results"
        / token
        / RAY_PREFLIGHT_RECEIPT_NAME
    )
    request_digest = sha256_bytes(request_payload)
    submission_id = f"screph_preflight_{request_digest.split(':', 1)[1][:48]}"
    invocation = RayPreflightInvocation(
        probe_id=probe_id,
        submission_id=submission_id,
        request_path=ray_cluster_path(execution, local_request_path),
        receipt_path=ray_cluster_path(execution, local_receipt_path),
        request_digest=request_digest,
    )
    return request, invocation, local_request_path.resolve(strict=True), local_receipt_path


def _validate_receipt(
    receipt: RayPreflightReceipt,
    *,
    request: RayPreflightRequest,
    invocation: RayPreflightInvocation,
) -> None:
    if (
        receipt.probe_id != request.probe_id
        or receipt.probe_id != invocation.probe_id
        or receipt.submission_id != invocation.submission_id
        or receipt.request_digest != invocation.request_digest
        or receipt.execution_digest != request.execution_digest
        or receipt.dashboard_ray_version != request.dashboard_ray_version
    ):
        raise ValueError("Ray preflight receipt identity differs")
    expected_indices = tuple(range(request.ray_num_workers))
    actual_indices = tuple(worker.worker_index for worker in receipt.workers)
    if receipt.ready and actual_indices != expected_indices:
        raise ValueError("Ready Ray preflight receipt has the wrong worker set")
    for worker in receipt.workers:
        if worker.request_digest != invocation.request_digest:
            raise ValueError("Ray preflight worker read a different request")
        if receipt.ready and worker.issues:
            raise ValueError("Ready Ray preflight receipt contains worker issues")
    if not receipt.ready:
        return
    if (
        _release_version(receipt.dashboard_ray_version)
        != request.expected_ray_release
        or _release_version(receipt.driver_ray_version)
        != request.expected_ray_release
        or receipt.driver_python_implementation != "CPython"
        or _python_abi(receipt.driver_python_version) != request.expected_python_abi
        or _release_version(receipt.driver_torch_version)
        != request.expected_torch_release
        or _release_version(receipt.driver_torchvision_version)
        != request.expected_torchvision_release
        or receipt.driver_worker_version != request.expected_worker_version
        or receipt.driver_worker_record_digest
        != request.expected_worker_record_digest
        or not receipt.storage_roundtrip_digest
    ):
        raise ValueError("Ready Ray preflight receipt has an incompatible driver")
    for worker in receipt.workers:
        if (
            not worker.node_id
            or worker.python_implementation != "CPython"
            or _python_abi(worker.python_version) != request.expected_python_abi
            or _release_version(worker.ray_version) != request.expected_ray_release
            or _release_version(worker.torch_version)
            != request.expected_torch_release
            or _release_version(worker.torchvision_version)
            != request.expected_torchvision_release
            or worker.worker_version != request.expected_worker_version
            or worker.worker_record_digest
            != request.expected_worker_record_digest
        ):
            raise ValueError("Ready Ray preflight receipt has an incompatible worker")
        if request.ray_use_gpu and (
            not worker.cuda_available or not worker.accelerator_ids
        ):
            raise ValueError("Ready Ray preflight receipt lacks a worker GPU")


def _validate_job_identity(
    info: RayJobInfo,
    *,
    invocation: RayPreflightInvocation,
    metadata: Mapping[str, str],
) -> None:
    if info.submission_id != invocation.submission_id:
        raise RayClusterPreflightError(
            "job_identity_mismatch", "Ray returned a different preflight job identity."
        )
    actual = dict(info.metadata)
    if any(actual.get(key) != value for key, value in metadata.items()):
        raise RayClusterPreflightError(
            "job_identity_mismatch",
            "Ray preflight metadata belongs to a different request.",
        )


def _preflight_job_diagnostic(client: RayJobsClient, info: RayJobInfo) -> str:
    message = info.message or f"Ray preflight job ended with {info.status}."
    try:
        logs = client.get_job_logs(info.submission_id)
    except RayExecutorError:
        return message
    tail = logs[-8000:].strip()
    return f"{message}\n{tail}" if tail else message


def _stop_preflight_job(client: RayJobsClient, submission_id: str) -> None:
    try:
        client.stop_job(submission_id)
    except RayExecutorError:
        return
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        try:
            info = client.get_job_info(submission_id)
        except RayExecutorError:
            return
        if isinstance(info, RayJobInfo) and info.is_terminal:
            return
        time.sleep(0.2)


def _utc_now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _release_version(value: str) -> str:
    return str(value).split("+", 1)[0]


def _python_abi(value: str) -> str:
    parts = str(value).split(".")
    return ".".join(parts[:2]) if len(parts) >= 2 else ""


def _required_str(value: object, field_name: str) -> str:
    if type(value) is not str:
        raise ValueError(f"Ray preflight {field_name} must be str")
    return value


def _required_int(value: object, field_name: str) -> int:
    if type(value) is not int:
        raise ValueError(f"Ray preflight {field_name} must be int")
    return value


def _required_bool(value: object, field_name: str) -> bool:
    if type(value) is not bool:
        raise ValueError(f"Ray preflight {field_name} must be bool")
    return value


def _required_number(value: object, field_name: str) -> float:
    if type(value) not in {int, float}:
        raise ValueError(f"Ray preflight {field_name} must be a number")
    return float(value)


def _required_token(value: object, field_name: str) -> str:
    normalized = _required_str(value, field_name)
    if (
        not normalized
        or len(normalized) > 4096
        or any(
            character
            not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.:-"
            for character in normalized
        )
    ):
        raise ValueError(f"Ray preflight {field_name} is invalid")
    return normalized


def _required_hex(value: object, length: int, field_name: str) -> str:
    normalized = _required_str(value, field_name)
    if len(normalized) != length or any(character not in "0123456789abcdef" for character in normalized):
        raise ValueError(f"Ray preflight {field_name} is invalid")
    return normalized


def _required_prefixed_hex(value: object, prefix: str, field_name: str) -> str:
    normalized = _required_str(value, field_name)
    suffix = normalized.removeprefix(prefix)
    if not normalized.startswith(prefix) or len(suffix) != 32 or any(
        character not in "0123456789abcdef" for character in suffix
    ):
        raise ValueError(f"Ray preflight {field_name} is invalid")
    return normalized


__all__ = [
    "MAX_RAY_PREFLIGHT_DOCUMENT_BYTES",
    "RAY_PREFLIGHT_INVOCATION_FORMAT",
    "RAY_PREFLIGHT_RECEIPT_FORMAT",
    "RAY_PREFLIGHT_RECEIPT_NAME",
    "RAY_PREFLIGHT_REQUEST_FORMAT",
    "RAY_PREFLIGHT_REQUEST_NAME",
    "SUPPORTED_RAY_RELEASE",
    "SUPPORTED_TORCH_RELEASE",
    "SUPPORTED_TORCHVISION_RELEASE",
    "RayClusterPreflightError",
    "RayClusterPreflightResult",
    "RayPreflightInvocation",
    "RayPreflightIssue",
    "RayPreflightReceipt",
    "RayPreflightRequest",
    "RayPreflightWorkerReport",
    "decode_ray_preflight_invocation",
    "encode_ray_preflight_invocation",
    "managed_worker_identity",
    "preflight_issue_summary",
    "ray_preflight_execution_digest",
    "read_ray_preflight_receipt",
    "read_ray_preflight_request",
    "run_managed_ray_cluster_preflight",
    "run_ray_cluster_preflight",
]
