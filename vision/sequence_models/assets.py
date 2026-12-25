"""Finite, verified model weights shared by sequence inference and Learning."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from training_experiments.sam2_mask_propagation import (
    SAM2_HIERA_TINY_ASSET,
    sam2_checkpoint_path,
)
from training_experiments.torchvision_weights import torch_hub_dir_from_torch_home
from training_experiments.training_model_assets import (
    ULTRALYTICS_WEIGHT_ASSETS,
    training_model_checkpoint_path,
)
from training_experiments.verified_model_asset import (
    install_verified_model_asset,
    model_asset_checkpoint_path,
    probe_model_asset_file,
)


class SequenceModelAssetError(RuntimeError):
    """A selected sequence model has missing or damaged pinned weights."""


@dataclass(frozen=True, slots=True)
class SequenceModelAsset:
    model_id: str
    display_name: str
    adapter_ids: tuple[str, ...]
    url: str
    filename: str
    size_bytes: int
    sha256: str
    documentation_url: str
    terms_url: str
    license_id: str

    @property
    def digest(self) -> str:
        return f"sha256:{self.sha256}"


_YOLO_ASSETS = {
    asset.architecture: asset
    for asset in ULTRALYTICS_WEIGHT_ASSETS
    if asset.architecture in {"yolo11n", "yolo11s"}
}


def _yolo_asset(model_id: str) -> SequenceModelAsset:
    source = _YOLO_ASSETS[model_id]
    return SequenceModelAsset(
        model_id=model_id,
        display_name=source.display_name,
        adapter_ids=("ultralytics.bytetrack", "ultralytics.botsort"),
        url=source.url,
        filename=source.filename,
        size_bytes=source.size_bytes,
        sha256=source.sha256,
        documentation_url=source.documentation_url,
        terms_url=source.terms_url,
        license_id="AGPL-3.0-only",
    )


SEQUENCE_MODEL_ASSETS = (
    _yolo_asset("yolo11n"),
    _yolo_asset("yolo11s"),
    SequenceModelAsset(
        model_id="raft-small",
        display_name="RAFT Small · C_T_V2",
        adapter_ids=("torchvision.raft_small",),
        url="https://download.pytorch.org/models/raft_small_C_T_V2-01064c6d.pth",
        filename="raft_small_C_T_V2-01064c6d.pth",
        size_bytes=4_006_189,
        sha256="01064c6dba73b0fc9fc8edf772248560a00a3acfd62ac6677e9eeebad9680e27",
        documentation_url=(
            "https://docs.pytorch.org/vision/0.21/models/generated/"
            "torchvision.models.optical_flow.raft_small.html"
        ),
        terms_url="https://github.com/pytorch/vision/blob/v0.21.0/LICENSE",
        license_id="BSD-3-Clause",
    ),
    SequenceModelAsset(
        model_id="raft-large",
        display_name="RAFT Large · C_T_SKHT_V2",
        adapter_ids=("torchvision.raft_large",),
        url="https://download.pytorch.org/models/raft_large_C_T_SKHT_V2-ff5fadd5.pth",
        filename="raft_large_C_T_SKHT_V2-ff5fadd5.pth",
        size_bytes=21_106_607,
        sha256="ff5fadd56d26b40647388883af1547351ea17868b765c05b27231e72dd16a322",
        documentation_url=(
            "https://docs.pytorch.org/vision/0.21/models/generated/"
            "torchvision.models.optical_flow.raft_large.html"
        ),
        terms_url="https://github.com/pytorch/vision/blob/v0.21.0/LICENSE",
        license_id="BSD-3-Clause",
    ),
    SequenceModelAsset(
        model_id="sam2.1-tiny",
        display_name=SAM2_HIERA_TINY_ASSET.display_name,
        adapter_ids=("meta.sam2",),
        url=SAM2_HIERA_TINY_ASSET.url,
        filename=SAM2_HIERA_TINY_ASSET.filename,
        size_bytes=SAM2_HIERA_TINY_ASSET.size_bytes,
        sha256=SAM2_HIERA_TINY_ASSET.sha256,
        documentation_url=SAM2_HIERA_TINY_ASSET.documentation_url,
        terms_url=SAM2_HIERA_TINY_ASSET.terms_url,
        license_id="Apache-2.0",
    ),
)
_ASSET_BY_MODEL_ID = {asset.model_id: asset for asset in SEQUENCE_MODEL_ASSETS}


def sequence_model_assets(adapter_id: str | None = None) -> tuple[SequenceModelAsset, ...]:
    if adapter_id is None:
        return SEQUENCE_MODEL_ASSETS
    return tuple(asset for asset in SEQUENCE_MODEL_ASSETS if adapter_id in asset.adapter_ids)


def sequence_model_asset(model_id: str) -> SequenceModelAsset:
    try:
        return _ASSET_BY_MODEL_ID[model_id]
    except KeyError as exc:
        raise SequenceModelAssetError(f"Unknown sequence model: {model_id!r}") from exc


def sequence_model_path(asset: SequenceModelAsset, torch_home: str | Path) -> Path:
    """Use the selected managed TORCH_HOME; reuse Learning's YOLO/SAM storage."""
    hub_dir = torch_hub_dir_from_torch_home(torch_home)
    if asset.model_id in _YOLO_ASSETS:
        return training_model_checkpoint_path(_YOLO_ASSETS[asset.model_id], hub_dir)
    if asset.model_id == "sam2.1-tiny":
        return sam2_checkpoint_path(torch_home)
    return model_asset_checkpoint_path(asset, hub_dir / "checkpoints")


def probe_sequence_model_asset(
    asset: SequenceModelAsset, torch_home: str | Path
) -> dict[str, object]:
    return probe_model_asset_file(asset, sequence_model_path(asset, torch_home))


def install_sequence_model_asset(
    asset: SequenceModelAsset,
    torch_home: str | Path,
    download_to: Callable[[Path], None],
) -> Path:
    return install_verified_model_asset(
        asset,
        sequence_model_path(asset, torch_home),
        download_to,
        error_type=SequenceModelAssetError,
    )


__all__ = [
    "SEQUENCE_MODEL_ASSETS",
    "SequenceModelAsset",
    "SequenceModelAssetError",
    "install_sequence_model_asset",
    "probe_sequence_model_asset",
    "sequence_model_asset",
    "sequence_model_assets",
    "sequence_model_path",
]
