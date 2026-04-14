"""Trusted model artifact manifest and helpers for vision downloads."""

from __future__ import annotations

import hashlib
import json
import logging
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
) -> Path:
    asset = get_yolo_release_asset(model_name)
    target = Path(destination_path).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)

    response = requests.get(asset.url, stream=True, timeout=timeout_sec)
    response.raise_for_status()

    with target.open("wb") as file_handle:
        for chunk in response.iter_content(chunk_size=1024 * 1024):
            if chunk:
                file_handle.write(chunk)

    return verify_known_sha256(
        target,
        expected_sha256=asset.sha256,
        source_name=asset.model_name,
    )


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
    "get_operator_managed_model_path_policy",
    "get_yolo_release_asset",
    "load_local_transformers_from_pretrained",
    "verify_known_sha256",
]
