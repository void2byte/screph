"""Shared status helpers for locally managed CV/ML model assets."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable
from vision.model_paths import contained_model_path

from vision.model_artifacts import (
    get_huggingface_artifact,
    get_manual_artifact,
    get_yolo_release_asset,
    verify_known_sha256,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ModelAssetStatus:
    asset_id: str
    family: str
    display_name: str
    status: str
    path: str
    expected_size_mb: float = 0.0
    actual_size_mb: float = 0.0
    missing_files: tuple[str, ...] = ()
    broken_files: tuple[str, ...] = ()
    verified: bool = False
    verification_message: str = ""
    repair_hint: str = ""

    @property
    def is_ready(self) -> bool:
        return self.status == "valid"


def _file_size_mb(path: Path) -> float:
    try:
        return path.stat().st_size / (1024 * 1024)
    except OSError:
        return 0.0


def _tree_size_mb(path: Path) -> float:
    if path.is_file():
        return _file_size_mb(path)
    total = 0
    if path.exists():
        for item in path.rglob("*"):
            if item.is_file():
                try:
                    total += item.stat().st_size
                except OSError:
                    logger.exception("Failed to stat model asset file: %s", item)
    return total / (1024 * 1024)


def _verify_file(
    path: Path,
    *,
    expected_sha256: str,
    source_name: str,
) -> tuple[bool, str]:
    if not expected_sha256:
        return False, "SHA-256 pin is not declared"
    try:
        verify_known_sha256(
            path,
            expected_sha256=expected_sha256,
            source_name=source_name,
        )
        return True, "SHA-256 verified"
    except Exception as exc:
        return False, str(exc)


def yolo_model_status(
    model_name: str,
    *,
    models_dir: str | os.PathLike[str] | None = None,
    validate_hash: bool = False,
) -> ModelAssetStatus:
    from vision.yolo.model_manager import YOLO_MODELS_DIR, YoloModelManager
    from vision.yolo.models_registry import YOLO_MODELS_REGISTRY

    manager = YoloModelManager(os.fspath(models_dir or YOLO_MODELS_DIR))
    model_name = manager.normalize_model_name(model_name)
    filename = manager.get_model_filename(model_name)
    path = manager.resolve_model_path(model_name)
    info = YOLO_MODELS_REGISTRY.get(model_name, {})
    expected_size_mb = float(info.get("size_mb") or 0.0)

    if not path.is_file():
        return ModelAssetStatus(
            asset_id=str(model_name),
            family="yolo",
            display_name=str(model_name),
            status="missing",
            path=str(path),
            expected_size_mb=expected_size_mb,
            missing_files=(filename,),
            repair_hint="Download or import the YOLO model from the YOLO models tab.",
        )

    verified = False
    verification_message = ""
    broken_files: tuple[str, ...] = ()
    try:
        asset = get_yolo_release_asset(model_name)
        if validate_hash:
            verified, verification_message = _verify_file(
                path,
                expected_sha256=asset.sha256,
                source_name=asset.model_name,
            )
            if not verified:
                broken_files = (filename,)
        else:
            verification_message = "SHA-256 pin is declared; full check not requested"
    except KeyError:
        verification_message = "SHA-256 pin is not declared for this YOLO model"

    return ModelAssetStatus(
        asset_id=str(model_name),
        family="yolo",
        display_name=str(model_name),
        status="broken" if broken_files else "valid",
        path=str(path),
        expected_size_mb=expected_size_mb,
        actual_size_mb=_file_size_mb(path),
        broken_files=broken_files,
        verified=verified,
        verification_message=verification_message,
        repair_hint="Re-download or re-import the YOLO model.",
    )


def sam_checkpoint_status(
    backend_name: str,
    *,
    checkpoint_path: str | os.PathLike[str] | None = None,
    models_dir: str | os.PathLike[str] | None = None,
    validate_hash: bool = False,
) -> ModelAssetStatus:
    from vision.model_settings_access import SAM_DEFAULT_FILENAMES

    backend_key = str(backend_name or "").strip()
    filename = SAM_DEFAULT_FILENAMES.get(backend_key, f"{backend_key}.pt")
    if checkpoint_path:
        path = Path(checkpoint_path).expanduser().resolve()
    elif models_dir:
        path = Path(models_dir).expanduser().joinpath(filename).resolve()
    else:
        from vision.sam.sam_inference import get_checkpoint_path

        resolved = get_checkpoint_path(backend_key)
        path = Path(resolved).expanduser().resolve() if resolved else Path(filename)

    if not path.is_file():
        return ModelAssetStatus(
            asset_id=backend_key,
            family="sam",
            display_name=backend_key,
            status="missing",
            path=str(path),
            missing_files=(path.name,),
            repair_hint="Provision the SAM checkpoint from the SAM models tab.",
        )

    expected_sha256 = ""
    source_name = backend_key
    if backend_key == "mobile_sam":
        artifact = get_huggingface_artifact("dhkim2810/MobileSAM", "mobile_sam.pt")
        expected_sha256 = artifact.sha256
        source_name = f"{artifact.repo_id}:{artifact.filename}"
    elif backend_key == "efficient_sam":
        artifact = get_huggingface_artifact(
            "yunyangx/EfficientSAM",
            "efficient_sam_vits.pt",
        )
        expected_sha256 = artifact.sha256
        source_name = f"{artifact.repo_id}:{artifact.filename}"
    elif backend_key == "fast_sam":
        manual = get_manual_artifact("sam.fast_sam_s")
        source_name = manual.filename

    verified = False
    verification_message = ""
    broken_files: tuple[str, ...] = ()
    if validate_hash and expected_sha256:
        verified, verification_message = _verify_file(
            path,
            expected_sha256=expected_sha256,
            source_name=source_name,
        )
        if not verified:
            broken_files = (path.name,)
    elif expected_sha256:
        verification_message = "SHA-256 pin is declared; full check not requested"
    else:
        verification_message = "SHA-256 pin is not declared for this SAM checkpoint"

    return ModelAssetStatus(
        asset_id=backend_key,
        family="sam",
        display_name=backend_key,
        status="broken" if broken_files else "valid",
        path=str(path),
        actual_size_mb=_file_size_mb(path),
        broken_files=broken_files,
        verified=verified,
        verification_message=verification_message,
        repair_hint="Provision or replace the SAM checkpoint from the SAM models tab.",
    )


def omniparser_model_status(
    model_key: str,
    *,
    models_dir: str | os.PathLike[str] | None = None,
    validate_hash: bool = False,
) -> ModelAssetStatus:
    from vision.omniparser.model_manager import (
        OMNIPARSER_MODELS_DIR,
        OmniParserModelManager,
    )
    from vision.omniparser.models_registry import get_model_info

    info = get_model_info(model_key)
    if info is None:
        raise ValueError(f"Unknown OmniParser model: {model_key}")

    manager = OmniParserModelManager(os.fspath(models_dir or OMNIPARSER_MODELS_DIR))
    root = Path(manager.get_model_folder(model_key)).resolve()
    missing: list[str] = []
    broken: list[str] = []
    verified_files = 0
    verification_messages: list[str] = []

    for artifact in info.artifacts:
        try:
            local_path = contained_model_path(root, artifact.local_path)
        except ValueError as exc:
            broken.append(artifact.local_path)
            verification_messages.append(str(exc))
            continue
        if not local_path.is_file():
            missing.append(artifact.local_path)
            continue
        if local_path.stat().st_size == 0:
            broken.append(artifact.local_path)
            verification_messages.append(f"{artifact.local_path}: empty file")
            continue
        if validate_hash:
            expected = get_huggingface_artifact(
                artifact.repo_id,
                artifact.remote_path,
            )
            verified, message = _verify_file(
                local_path,
                expected_sha256=expected.sha256,
                source_name=f"{expected.repo_id}:{expected.filename}",
            )
            verification_messages.append(f"{artifact.local_path}: {message}")
            if verified:
                verified_files += 1
            else:
                broken.append(artifact.local_path)

    if missing:
        status = "missing"
    elif broken:
        status = "broken"
    else:
        status = "valid"

    if validate_hash and not verification_messages:
        verification_message = "No files were available for SHA-256 verification"
    elif validate_hash:
        verification_message = "; ".join(verification_messages)
    else:
        verification_message = "Required files are checked; full SHA-256 check not requested"

    return ModelAssetStatus(
        asset_id=str(model_key),
        family="omniparser",
        display_name=info.display_name,
        status=status,
        path=str(root),
        expected_size_mb=float(info.size_mb or 0.0),
        actual_size_mb=_tree_size_mb(root),
        missing_files=tuple(missing),
        broken_files=tuple(broken),
        verified=bool(validate_hash and verified_files == len(info.artifacts)),
        verification_message=verification_message,
        repair_hint="Download or re-download the OmniParser model from the OmniParser tab.",
    )


def count_ready(statuses: Iterable[ModelAssetStatus]) -> tuple[int, int]:
    items = list(statuses)
    return sum(1 for item in items if item.is_ready), len(items)


__all__ = [
    "ModelAssetStatus",
    "count_ready",
    "omniparser_model_status",
    "sam_checkpoint_status",
    "yolo_model_status",
]
