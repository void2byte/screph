"""Trusted model artifact manifest and helpers for vision downloads."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import requests


logger = logging.getLogger(__name__)

MANIFEST_PATH = Path(__file__).resolve().with_name("model_artifacts_manifest.json")
LOCAL_FILES_ONLY_REVISION = "local-files-only"
OPERATOR_MANAGED_MODEL_PATH_POLICY = "warning-only"


@dataclass(frozen=True)
class HuggingFaceArtifact:
    repo_id: str
    filename: str
    revision: str
    sha256: str = ""
    loader: str = ""


@dataclass(frozen=True)
class YoloReleaseAsset:
    model_name: str
    url: str
    sha256: str = ""


@dataclass(frozen=True)
class ManualArtifact:
    artifact_id: str
    filename: str
    source_url: str = ""
    notes: str = ""


@dataclass(frozen=True)
class ModelCapabilityResourceBinding:
    resource_id: str
    kind: str
    source_kind: str
    artifact: HuggingFaceArtifact
    verification_policy: str


@dataclass(frozen=True)
class ModelCapabilityBinding:
    capability_id: str
    catalog_state: str
    runtime_component_id: str
    device_policy: str
    resolution_setting_keys: tuple[str, ...]
    resources: tuple[ModelCapabilityResourceBinding, ...]


@lru_cache(maxsize=1)
def _load_manifest() -> dict[str, Any]:
    with MANIFEST_PATH.open("r", encoding="utf-8") as file_handle:
        payload = json.load(file_handle)
    if not isinstance(payload, dict):
        raise ValueError(f"Invalid model artifact manifest: {MANIFEST_PATH}")
    return payload


def get_local_files_only_revision() -> str:
    return LOCAL_FILES_ONLY_REVISION


def get_operator_managed_model_path_policy() -> str:
    return OPERATOR_MANAGED_MODEL_PATH_POLICY


def get_model_artifact_manifest_version() -> int:
    version = _load_manifest().get("version")
    if not isinstance(version, int) or version < 1:
        raise ValueError("Model artifact manifest version must be a positive integer")
    return version


def get_huggingface_repo_revision(repo_id: str) -> str:
    repositories = _load_manifest().get("huggingface_repositories") or {}
    repo_payload = repositories.get(str(repo_id or "").strip())
    if not isinstance(repo_payload, dict):
        raise KeyError(f"Unknown trusted Hugging Face repository: {repo_id}")
    revision = str(repo_payload.get("revision") or "").strip()
    if not revision:
        raise ValueError(f"Trusted repository {repo_id} is missing a pinned revision")
    return revision


def get_huggingface_artifact(repo_id: str, filename: str) -> HuggingFaceArtifact:
    repositories = _load_manifest().get("huggingface_repositories") or {}
    repo_payload = repositories.get(str(repo_id or "").strip())
    if not isinstance(repo_payload, dict):
        raise KeyError(f"Unknown trusted Hugging Face repository: {repo_id}")

    artifacts = repo_payload.get("artifacts") or {}
    artifact_payload = artifacts.get(str(filename or "").strip())
    if not isinstance(artifact_payload, dict):
        raise KeyError(
            f"Unknown trusted artifact for repository {repo_id}: {filename}"
        )

    return HuggingFaceArtifact(
        repo_id=str(repo_id).strip(),
        filename=str(filename).strip(),
        revision=get_huggingface_repo_revision(repo_id),
        sha256=str(artifact_payload.get("sha256") or "").strip(),
        loader=str(artifact_payload.get("loader") or "").strip(),
    )


def get_yolo_release_asset(model_name: str) -> YoloReleaseAsset:
    payload = (_load_manifest().get("yolo_release_assets") or {}).get(
        str(model_name or "").strip()
    )
    if not isinstance(payload, dict):
        raise KeyError(
            f"Unknown trusted YOLO release asset: {model_name}. "
            "Add it to vision/model_artifacts_manifest.json first."
        )
    return YoloReleaseAsset(
        model_name=str(model_name).strip(),
        url=str(payload.get("url") or "").strip(),
        sha256=str(payload.get("sha256") or "").strip(),
    )


def get_manual_artifact(artifact_id: str) -> ManualArtifact:
    payload = (_load_manifest().get("manual_artifacts") or {}).get(
        str(artifact_id or "").strip()
    )
    if not isinstance(payload, dict):
        raise KeyError(
            f"Unknown manually provisioned artifact: {artifact_id}. "
            "Add it to vision/model_artifacts_manifest.json first."
        )
    return ManualArtifact(
        artifact_id=str(artifact_id).strip(),
        filename=str(payload.get("filename") or "").strip(),
        source_url=str(payload.get("source_url") or "").strip(),
        notes=str(payload.get("notes") or "").strip(),
    )


def get_model_capability_binding(capability_id: str) -> ModelCapabilityBinding:
    capability_key = str(capability_id or "").strip()
    payload = (_load_manifest().get("capability_bindings") or {}).get(
        capability_key
    )
    if not isinstance(payload, dict):
        raise KeyError(f"Unknown model capability binding: {capability_id}")

    resources = []
    for raw_resource in payload.get("resources") or ():
        if not isinstance(raw_resource, dict):
            raise ValueError(
                f"Invalid resource binding for model capability: {capability_key}"
            )
        source_kind = str(raw_resource.get("source_kind") or "").strip()
        if source_kind != "huggingface_artifact":
            raise ValueError(
                f"Unsupported resource source kind for {capability_key}: {source_kind}"
            )
        artifact = get_huggingface_artifact(
            str(raw_resource.get("repo_id") or ""),
            str(raw_resource.get("filename") or ""),
        )
        verification_policy = str(
            raw_resource.get("verification_policy") or ""
        ).strip()
        if (
            verification_policy != "manifest_sha256_required"
            or not artifact.sha256
        ):
            raise ValueError(
                f"Capability resource must require a pinned SHA-256: {capability_key}"
            )
        resource_id = str(raw_resource.get("resource_id") or "").strip()
        kind = str(raw_resource.get("kind") or "").strip()
        if not resource_id or not kind:
            raise ValueError(
                f"Capability resource id and kind are required: {capability_key}"
            )
        resources.append(
            ModelCapabilityResourceBinding(
                resource_id=resource_id,
                kind=kind,
                source_kind=source_kind,
                artifact=artifact,
                verification_policy=verification_policy,
            )
        )
    if not resources:
        raise ValueError(
            f"Model capability binding has no resources: {capability_key}"
        )

    catalog_state = str(payload.get("catalog_state") or "").strip()
    runtime_component_id = str(
        payload.get("runtime_component_id") or ""
    ).strip()
    device_policy = str(payload.get("device_policy") or "").strip()
    if (
        catalog_state != "declared"
        or not runtime_component_id
        or not device_policy
    ):
        raise ValueError(
            f"Incomplete model capability binding: {capability_key}"
        )
    resolution_setting_keys = tuple(
        str(key).strip()
        for key in payload.get("resolution_setting_keys") or ()
    )
    if not all(resolution_setting_keys):
        raise ValueError(
            f"Capability resolution setting keys must be non-empty: {capability_key}"
        )
    return ModelCapabilityBinding(
        capability_id=capability_key,
        catalog_state=catalog_state,
        runtime_component_id=runtime_component_id,
        device_policy=device_policy,
        resolution_setting_keys=resolution_setting_keys,
        resources=tuple(resources),
    )


def compute_file_sha256(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as file_handle:
        for chunk in iter(lambda: file_handle.read(1024 * 1024), b""):
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def verify_known_sha256(
    path: str | Path,
    *,
    expected_sha256: str = "",
    source_name: str = "",
) -> Path:
    file_path = Path(path).resolve()
    if not file_path.exists():
        raise FileNotFoundError(file_path)

    digest = str(expected_sha256 or "").strip().lower()
    if not digest:
        logger.debug("No SHA256 pinned yet for trusted artifact: %s", source_name or file_path)
        return file_path

    actual = compute_file_sha256(file_path).lower()
    if actual != digest:
        raise ValueError(
            f"SHA256 mismatch for {source_name or file_path}: expected {digest}, got {actual}"
        )
    return file_path


def download_huggingface_artifact(
    *,
    repo_id: str,
    filename: str,
    local_dir: str | Path | None = None,
) -> Path:
    from utils.ml_cache_environment import configure_managed_ml_cache_environment

    configure_managed_ml_cache_environment()
    from huggingface_hub import hf_hub_download

    artifact = get_huggingface_artifact(repo_id, filename)
    download_kwargs: dict[str, Any] = {
        "repo_id": artifact.repo_id,
        "filename": artifact.filename,
        "revision": artifact.revision,
    }
    if local_dir is not None:
        download_kwargs["local_dir"] = str(Path(local_dir))
        download_kwargs["local_dir_use_symlinks"] = False
    # Revision and digest are resolved from the trusted manifest before download.
    downloaded = hf_hub_download(  # nosec B615
        **download_kwargs,
    )
    return verify_known_sha256(
        downloaded,
        expected_sha256=artifact.sha256,
        source_name=f"{artifact.repo_id}:{artifact.filename}",
    )


def download_huggingface_prefix(
    *,
    repo_id: str,
    prefix: str,
    local_dir: str | Path | None = None,
) -> Path:
    from utils.ml_cache_environment import configure_managed_ml_cache_environment

    configure_managed_ml_cache_environment()
    from huggingface_hub import snapshot_download

    revision = get_huggingface_repo_revision(repo_id)
    download_kwargs: dict[str, Any] = {
        "repo_id": str(repo_id).strip(),
        "revision": revision,
        "allow_patterns": [f"{str(prefix).strip()}*"],
    }
    if local_dir is not None:
        download_kwargs["local_dir"] = str(Path(local_dir))
        download_kwargs["local_dir_use_symlinks"] = False
    # Revision is resolved from the trusted manifest before download.
    downloaded_root = snapshot_download(  # nosec B615
        **download_kwargs,
    )
    return Path(downloaded_root).resolve()


def download_trusted_yolo_release(
    model_name: str,
    destination_path: str | Path,
    *,
    timeout_sec: float = 60.0,
    cancelled: Callable[[], bool] | None = None,
) -> Path:
    def check_cancelled() -> None:
        if cancelled is not None and cancelled():
            raise InterruptedError("Model download cancelled")

    check_cancelled()
    asset = get_yolo_release_asset(model_name)
    if not asset.sha256:
        raise ValueError(f"YOLO release asset requires a pinned SHA-256: {model_name}")
    target = Path(destination_path).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        dir=target.parent, prefix=f".{target.name}.", suffix=".part", delete=False
    ) as pending_file:
        pending = Path(pending_file.name)
    try:
        with requests.get(asset.url, stream=True, timeout=timeout_sec) as response:
            response.raise_for_status()
            with pending.open("wb") as file_handle:
                for chunk in response.iter_content(chunk_size=1024 * 1024):
                    check_cancelled()
                    if chunk:
                        file_handle.write(chunk)
        verify_known_sha256(
            pending,
            expected_sha256=asset.sha256,
            source_name=asset.model_name,
        )
        check_cancelled()
        os.replace(pending, target)
        return target
    finally:
        pending.unlink(missing_ok=True)


def load_local_transformers_from_pretrained(
    loader: Any,
    model_path: str | Path,
    **kwargs: Any,
) -> Any:
    return loader.from_pretrained(
        str(Path(model_path).resolve()),
        local_files_only=True,
        revision=get_local_files_only_revision(),
        **kwargs,
    )


def assert_operator_managed_model_path(
    model_path: str | Path,
    *,
    allowed_roots: tuple[Path, ...] | list[Path],
) -> Path:
    candidate = Path(model_path).expanduser().resolve()
    if not candidate.exists():
        raise FileNotFoundError(candidate)

    resolved_roots = [Path(root).expanduser().resolve() for root in allowed_roots]
    for root in resolved_roots:
        try:
            candidate.relative_to(root)
            return candidate
        except ValueError:
            continue

    if get_operator_managed_model_path_policy() != "warning-only":
        raise RuntimeError(
            "Unsupported operator-managed model path policy: "
            f"{get_operator_managed_model_path_policy()}"
        )

    logger.warning(
        "Loading model outside managed roots under warning-only policy: %s. "
        "Treating it as an explicit operator-managed override.",
        candidate,
    )
    return candidate


__all__ = [
    "HuggingFaceArtifact",
    "ManualArtifact",
    "ModelCapabilityBinding",
    "ModelCapabilityResourceBinding",
    "YoloReleaseAsset",
    "assert_operator_managed_model_path",
    "compute_file_sha256",
    "download_huggingface_artifact",
    "download_huggingface_prefix",
    "download_trusted_yolo_release",
    "get_huggingface_artifact",
    "get_huggingface_repo_revision",
    "get_local_files_only_revision",
    "get_manual_artifact",
    "get_model_artifact_manifest_version",
    "get_model_capability_binding",
    "get_operator_managed_model_path_policy",
    "get_yolo_release_asset",
    "load_local_transformers_from_pretrained",
    "verify_known_sha256",
]
