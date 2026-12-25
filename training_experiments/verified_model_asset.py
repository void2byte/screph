"""Shared atomic storage for pinned, downloadable model assets."""

from __future__ import annotations

from collections.abc import Callable
import hashlib
import os
from pathlib import Path
from typing import Protocol
from uuid import uuid4


class VerifiedModelAsset(Protocol):
    display_name: str
    filename: str
    size_bytes: int
    sha256: str

    @property
    def digest(self) -> str: ...


def model_asset_checkpoint_path(
    asset: VerifiedModelAsset,
    model_dir: str | Path,
) -> Path:
    return Path(model_dir).expanduser().resolve(strict=False) / asset.filename


def sha256_hex(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def probe_model_asset_file(
    asset: VerifiedModelAsset,
    path: str | Path,
) -> dict[str, object]:
    checkpoint = Path(path)
    if not checkpoint.is_file():
        return {
            "status": "missing",
            "filename": asset.filename,
            "content_sha256": None,
        }
    digest_hex = sha256_hex(checkpoint)
    valid = checkpoint.stat().st_size == asset.size_bytes and digest_hex == asset.sha256
    return {
        "status": "valid" if valid else "broken",
        "filename": asset.filename,
        "content_sha256": f"sha256:{digest_hex}",
    }


def install_verified_model_asset(
    asset: VerifiedModelAsset,
    destination: str | Path,
    download_to: Callable[[Path], None],
    *,
    error_type: type[RuntimeError] = RuntimeError,
) -> Path:
    target = Path(destination).expanduser().resolve(strict=False)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.name}.{uuid4().hex}.part")
    try:
        download_to(temporary)
        probe = probe_model_asset_file(asset, temporary)
        if probe["status"] != "valid":
            actual_digest = probe.get("content_sha256") or "missing"
            actual_size = temporary.stat().st_size if temporary.is_file() else 0
            raise error_type(
                f"Downloaded {asset.display_name} weights failed verification: "
                f"expected {asset.size_bytes} bytes and {asset.digest}, "
                f"got {actual_size} bytes and {actual_digest}"
            )
        os.replace(temporary, target)
        return target
    finally:
        temporary.unlink(missing_ok=True)


__all__ = [
    "VerifiedModelAsset",
    "install_verified_model_asset",
    "model_asset_checkpoint_path",
    "probe_model_asset_file",
    "sha256_hex",
]
