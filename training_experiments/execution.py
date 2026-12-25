"""Execution choices shared by the Learning GUI and training adapters."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from ipaddress import ip_address
from pathlib import Path
from urllib.parse import urlsplit

LOCAL_EXECUTOR = "local"
RAY_EXECUTOR = "ray"
LOCAL_DETACHED = "detached"
LOCAL_ATTACHED = "attached"


@dataclass(frozen=True, slots=True)
class TrainingExecutionEvidence:
    executor: str
    world_size: int
    batch_size_semantics: str
    per_worker_batch_size: int
    effective_global_batch_size: int

    def __post_init__(self) -> None:
        if self.executor not in {LOCAL_EXECUTOR, RAY_EXECUTOR}:
            raise ValueError("Unsupported training executor evidence")
        if type(self.world_size) is not int or self.world_size < 1:
            raise ValueError("world_size must be positive")
        if self.batch_size_semantics != "per_worker":
            raise ValueError("Only per_worker batch semantics are supported")
        if (
            type(self.per_worker_batch_size) is not int
            or self.per_worker_batch_size < 1
        ):
            raise ValueError("per_worker_batch_size must be positive")
        if type(self.effective_global_batch_size) is not int:
            raise ValueError("effective_global_batch_size must be int")
        if self.effective_global_batch_size != (
            self.world_size * self.per_worker_batch_size
        ):
            raise ValueError("effective_global_batch_size is inconsistent")

    def to_document(self) -> dict[str, object]:
        return {
            "executor": self.executor,
            "world_size": self.world_size,
            "batch_size_semantics": self.batch_size_semantics,
            "per_worker_batch_size": self.per_worker_batch_size,
            "effective_global_batch_size": self.effective_global_batch_size,
        }

    @classmethod
    def from_document(cls, document: object) -> "TrainingExecutionEvidence":
        if not isinstance(document, Mapping):
            raise ValueError("Training execution evidence must be an object")
        expected = {
            "executor",
            "world_size",
            "batch_size_semantics",
            "per_worker_batch_size",
            "effective_global_batch_size",
        }
        if set(document) != expected:
            raise ValueError("Training execution evidence fields differ")
        return cls(
            executor=_required_str(document["executor"], "executor"),
            world_size=_required_int(document["world_size"], "world_size"),
            batch_size_semantics=_required_str(
                document["batch_size_semantics"], "batch_size_semantics"
            ),
            per_worker_batch_size=_required_int(
                document["per_worker_batch_size"], "per_worker_batch_size"
            ),
            effective_global_batch_size=_required_int(
                document["effective_global_batch_size"],
                "effective_global_batch_size",
            ),
        )


@dataclass(frozen=True, slots=True)
class TrainingExecutionRequest:
    """Per-run execution choice; model and dataset recipe stay elsewhere."""

    executor: str = LOCAL_EXECUTOR
    local_lifecycle: str = LOCAL_DETACHED
    ray_dashboard_url: str = ""
    ray_auth_token_path: str = ""
    local_exchange_root: str = ""
    cluster_exchange_root: str = ""
    ray_storage_path: str = ""
    ray_num_workers: int = 2
    ray_use_gpu: bool = True

    def __post_init__(self) -> None:
        for field_name in (
            "executor",
            "local_lifecycle",
            "ray_dashboard_url",
            "ray_auth_token_path",
            "local_exchange_root",
            "cluster_exchange_root",
            "ray_storage_path",
        ):
            if type(getattr(self, field_name)) is not str:
                raise TypeError(f"{field_name} must be str")
        if self.executor not in {LOCAL_EXECUTOR, RAY_EXECUTOR}:
            raise ValueError(f"Unsupported training executor: {self.executor}")
        if self.local_lifecycle not in {LOCAL_DETACHED, LOCAL_ATTACHED}:
            raise ValueError(
                f"Unsupported local training lifecycle: {self.local_lifecycle}"
            )
        if type(self.ray_num_workers) is not int or not 1 <= self.ray_num_workers <= 64:
            raise ValueError("ray_num_workers must be in 1..64")
        if type(self.ray_use_gpu) is not bool:
            raise TypeError("ray_use_gpu must be bool")
        if self.executor != RAY_EXECUTOR:
            return
        dashboard = urlsplit(self.ray_dashboard_url)
        if dashboard.scheme not in {"http", "https"} or not dashboard.netloc:
            raise ValueError("Ray dashboard URL must be an absolute HTTP(S) URL")
        if dashboard.username is not None or dashboard.password is not None:
            raise ValueError("Ray credentials must not be embedded in the URL")
        if dashboard.scheme == "http" and not _is_loopback_host(dashboard.hostname):
            raise ValueError(
                "Remote Ray dashboard URLs require HTTPS or a local tunnel"
            )
        if self.ray_auth_token_path:
            token_path = Path(self.ray_auth_token_path).expanduser()
            if not token_path.is_absolute():
                raise ValueError("Ray authentication token file must be absolute")
        local_root = Path(self.local_exchange_root).expanduser()
        if not local_root.is_absolute():
            raise ValueError("Local Ray exchange root must be an absolute path")
        for field_name, value in (
            ("cluster_exchange_root", self.cluster_exchange_root),
            ("ray_storage_path", self.ray_storage_path),
        ):
            if not value.strip() or "\n" in value or "\r" in value:
                raise ValueError(f"{field_name} is required for Ray execution")

    def to_document(self) -> dict[str, object]:
        return {
            "executor": self.executor,
            "local_lifecycle": self.local_lifecycle,
            "ray_dashboard_url": self.ray_dashboard_url,
            "ray_auth_token_path": self.ray_auth_token_path,
            "local_exchange_root": self.local_exchange_root,
            "cluster_exchange_root": self.cluster_exchange_root,
            "ray_storage_path": self.ray_storage_path,
            "ray_num_workers": self.ray_num_workers,
            "ray_use_gpu": self.ray_use_gpu,
        }

    @classmethod
    def from_document(cls, document: object) -> "TrainingExecutionRequest":
        if not isinstance(document, dict):
            raise ValueError("Training execution settings must be an object")
        expected = {
            "executor",
            "local_lifecycle",
            "ray_dashboard_url",
            "ray_auth_token_path",
            "local_exchange_root",
            "cluster_exchange_root",
            "ray_storage_path",
            "ray_num_workers",
            "ray_use_gpu",
        }
        if set(document) != expected:
            raise ValueError("Training execution settings fields differ")
        return cls(
            executor=_required_str(document["executor"], "executor"),
            local_lifecycle=_required_str(
                document["local_lifecycle"], "local_lifecycle"
            ),
            ray_dashboard_url=_required_str(
                document["ray_dashboard_url"], "ray_dashboard_url"
            ),
            ray_auth_token_path=_required_str(
                document["ray_auth_token_path"], "ray_auth_token_path"
            ),
            local_exchange_root=_required_str(
                document["local_exchange_root"], "local_exchange_root"
            ),
            cluster_exchange_root=_required_str(
                document["cluster_exchange_root"], "cluster_exchange_root"
            ),
            ray_storage_path=_required_str(
                document["ray_storage_path"], "ray_storage_path"
            ),
            ray_num_workers=_required_int(
                document["ray_num_workers"], "ray_num_workers"
            ),
            ray_use_gpu=_required_bool(document["ray_use_gpu"], "ray_use_gpu"),
        )


def training_execution_from_settings(settings_manager) -> TrainingExecutionRequest:
    """Read the GUI defaults without coupling workers to SettingsManager."""

    get = settings_manager.get_setting
    return TrainingExecutionRequest(
        executor=_required_str(
            get("training.execution.default_executor", LOCAL_EXECUTOR), "executor"
        ),
        local_lifecycle=_required_str(
            get("training.execution.local_lifecycle", LOCAL_DETACHED),
            "local_lifecycle",
        ),
        ray_dashboard_url=_required_str(
            get("training.execution.ray.dashboard_url", "http://127.0.0.1:8265"),
            "ray_dashboard_url",
        ),
        ray_auth_token_path=_required_str(
            get("training.execution.ray.auth_token_path", ""),
            "ray_auth_token_path",
        ),
        local_exchange_root=_required_str(
            get("training.execution.ray.local_exchange_root", ""),
            "local_exchange_root",
        ),
        cluster_exchange_root=_required_str(
            get("training.execution.ray.cluster_exchange_root", ""),
            "cluster_exchange_root",
        ),
        ray_storage_path=_required_str(
            get("training.execution.ray.storage_path", ""), "ray_storage_path"
        ),
        ray_num_workers=_required_int(
            get("training.execution.ray.num_workers", 2), "ray_num_workers"
        ),
        ray_use_gpu=_required_bool(
            get("training.execution.ray.use_gpu", True), "ray_use_gpu"
        ),
    )


def ray_cluster_path(
    execution: TrainingExecutionRequest,
    local_path: str | Path,
) -> str:
    """Map one exact exchange artifact to the cluster view of the same root."""

    if execution.executor != RAY_EXECUTOR:
        raise ValueError("Ray cluster path requires the Ray executor")
    local_root = Path(execution.local_exchange_root).expanduser().resolve(strict=False)
    candidate = Path(local_path).expanduser().resolve(strict=False)
    try:
        relative = candidate.relative_to(local_root)
    except ValueError as error:
        raise ValueError("Ray exchange artifact is outside local_exchange_root") from error
    cluster_root = execution.cluster_exchange_root.rstrip("/\\")
    if not cluster_root:
        raise ValueError("cluster_exchange_root is required for Ray execution")
    return f"{cluster_root}/{relative.as_posix()}"


def _required_int(value: object, field_name: str) -> int:
    if type(value) is not int:
        raise ValueError(f"{field_name} must be int")
    return value


def _required_str(value: object, field_name: str) -> str:
    if type(value) is not str:
        raise ValueError(f"{field_name} must be str")
    return value


def _required_bool(value: object, field_name: str) -> bool:
    if type(value) is not bool:
        raise ValueError(f"{field_name} must be bool")
    return value


def _is_loopback_host(hostname: str | None) -> bool:
    if not hostname:
        return False
    if hostname.casefold() == "localhost":
        return True
    try:
        return ip_address(hostname).is_loopback
    except ValueError:
        return False


__all__ = [
    "LOCAL_ATTACHED",
    "LOCAL_DETACHED",
    "LOCAL_EXECUTOR",
    "RAY_EXECUTOR",
    "TrainingExecutionEvidence",
    "TrainingExecutionRequest",
    "ray_cluster_path",
    "training_execution_from_settings",
]
