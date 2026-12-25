"""One verified local asset authority for every trainable image model."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from .model_catalog import (
    DETECTION_TASK_REF,
    INSTANCE_SEGMENTATION_TASK_REF,
    ULTRALYTICS_BACKEND_REF,
    training_model_definition,
)
from .torchvision_weights import TORCHVISION_WEIGHT_ASSETS
from .verified_model_asset import (
    install_verified_model_asset,
    model_asset_checkpoint_path,
    probe_model_asset_file,
)

ULTRALYTICS_VERSION = "8.3.181"


class TrainingModelAsset(Protocol):
    asset_id: str
    task_ref: str
    architecture: str
    display_name: str
    training_dataset: str
    url: str
    filename: str
    size_bytes: int
    sha256: str
    documentation_url: str
    terms_url: str

    @property
    def digest(self) -> str: ...


class TrainingModelAssetError(RuntimeError):
    """A catalogued model asset is unavailable, incompatible, or damaged."""


@dataclass(frozen=True, slots=True)
class UltralyticsWeightAsset:
    asset_id: str
    task_ref: str
    architecture: str
    display_name: str
    training_dataset: str
    url: str
    filename: str
    size_bytes: int
    sha256: str
    documentation_url: str
    terms_url: str
    backend_ref: str = ULTRALYTICS_BACKEND_REF
    ultralytics_version: str = ULTRALYTICS_VERSION

    @property
    def digest(self) -> str:
        return f"sha256:{self.sha256}"


ULTRALYTICS_WEIGHT_ASSETS = (
    UltralyticsWeightAsset(
        asset_id="ultralytics.yolo11n.coco.v8.4.0",
        task_ref=DETECTION_TASK_REF,
        architecture="yolo11n",
        display_name="YOLO11n",
        training_dataset="COCO train2017",
        url=(
            "https://github.com/ultralytics/assets/releases/download/"
            "v8.4.0/yolo11n.pt"
        ),
        filename="yolo11n.pt",
        size_bytes=5_613_764,
        sha256="0ebbc80d4a7680d14987a577cd21342b65ecfd94632bd9a8da63ae6417644ee1",
        documentation_url="https://docs.ultralytics.com/models/yolo11/",
        terms_url="https://www.ultralytics.com/license",
    ),
    UltralyticsWeightAsset(
        asset_id="ultralytics.yolo11s.coco.v8.4.0",
        task_ref=DETECTION_TASK_REF,
        architecture="yolo11s",
        display_name="YOLO11s",
        training_dataset="COCO train2017",
        url=(
            "https://github.com/ultralytics/assets/releases/download/"
            "v8.4.0/yolo11s.pt"
        ),
        filename="yolo11s.pt",
        size_bytes=19_313_732,
        sha256="85a76fe86dd8afe384648546b56a7a78580c7cb7b404fc595f97969322d502d5",
        documentation_url="https://docs.ultralytics.com/models/yolo11/",
        terms_url="https://www.ultralytics.com/license",
    ),
    UltralyticsWeightAsset(
        asset_id="ultralytics.yolo11m.coco.v8.4.0",
        task_ref=DETECTION_TASK_REF,
        architecture="yolo11m",
        display_name="YOLO11m",
        training_dataset="COCO train2017",
        url=(
            "https://github.com/ultralytics/assets/releases/download/"
            "v8.4.0/yolo11m.pt"
        ),
        filename="yolo11m.pt",
        size_bytes=40_684_120,
        sha256="d5ffc1a674953a08e11a8d21e022781b1b23a19b730afc309290bd9fb5305b95",
        documentation_url="https://docs.ultralytics.com/models/yolo11/",
        terms_url="https://www.ultralytics.com/license",
    ),
    UltralyticsWeightAsset(
        asset_id="ultralytics.rtdetr-l.coco.v8.4.0",
        task_ref=DETECTION_TASK_REF,
        architecture="rtdetr-l",
        display_name="RT-DETR-L",
        training_dataset="COCO train2017",
        url=(
            "https://github.com/ultralytics/assets/releases/download/"
            "v8.4.0/rtdetr-l.pt"
        ),
        filename="rtdetr-l.pt",
        size_bytes=66_511_432,
        sha256="6de60b10d4bc566f00cda0f5b4d64afe4b66d48dc9695d2171effb7859d8e73f",
        documentation_url="https://docs.ultralytics.com/models/rtdetr/",
        terms_url="https://www.ultralytics.com/license",
    ),
    UltralyticsWeightAsset(
        asset_id="ultralytics.yolo11n-seg.coco.v8.4.0",
        task_ref=INSTANCE_SEGMENTATION_TASK_REF,
        architecture="yolo11n-seg",
        display_name="YOLO11n Seg",
        training_dataset="COCO train2017",
        url=(
            "https://github.com/ultralytics/assets/releases/download/"
            "v8.4.0/yolo11n-seg.pt"
        ),
        filename="yolo11n-seg.pt",
        size_bytes=6_182_636,
        sha256="55ed65c56c91713d23e8402371c6c49a6fd84f257f7dce452e8d70e41dcbe152",
        documentation_url="https://docs.ultralytics.com/models/yolo11/",
        terms_url="https://www.ultralytics.com/license",
    ),
    UltralyticsWeightAsset(
        asset_id="ultralytics.yolo11s-seg.coco.v8.4.0",
        task_ref=INSTANCE_SEGMENTATION_TASK_REF,
        architecture="yolo11s-seg",
        display_name="YOLO11s Seg",
        training_dataset="COCO train2017",
        url=(
            "https://github.com/ultralytics/assets/releases/download/"
            "v8.4.0/yolo11s-seg.pt"
        ),
        filename="yolo11s-seg.pt",
        size_bytes=20_669_228,
        sha256="1caa81c0195412efa411b632bcfb8c184939dddb6ae41f6a80c41b211ff257c3",
        documentation_url="https://docs.ultralytics.com/models/yolo11/",
        terms_url="https://www.ultralytics.com/license",
    ),
)

TRAINING_MODEL_ASSETS: tuple[TrainingModelAsset, ...] = (
    *TORCHVISION_WEIGHT_ASSETS,
    *ULTRALYTICS_WEIGHT_ASSETS,
)

_ASSET_BY_TASK_AND_ARCHITECTURE = {
    (asset.task_ref, asset.architecture): asset for asset in TRAINING_MODEL_ASSETS
}


def training_model_asset(task_ref: str, architecture: str) -> TrainingModelAsset:
    model = training_model_definition(task_ref, architecture)
    key = (model.task_ref, model.architecture)
    try:
        return _ASSET_BY_TASK_AND_ARCHITECTURE[key]
    except KeyError as exc:
        raise TrainingModelAssetError(
            "Qualified training model has no verified base asset: "
            f"task={key[0]!r}, architecture={key[1]!r}"
        ) from exc


def training_model_checkpoint_path(
    asset: TrainingModelAsset,
    torch_hub_dir: str | Path,
) -> Path:
    return model_asset_checkpoint_path(
        asset,
        Path(torch_hub_dir).expanduser().resolve(strict=False) / "checkpoints",
    )


def probe_training_model_asset(
    asset: TrainingModelAsset,
    path: str | Path,
) -> dict[str, object]:
    return probe_model_asset_file(asset, path)


def install_training_model_asset(
    asset: TrainingModelAsset,
    torch_hub_dir: str | Path,
    download_to: Callable[[Path], None],
) -> Path:
    return install_verified_model_asset(
        asset,
        training_model_checkpoint_path(asset, torch_hub_dir),
        download_to,
        error_type=TrainingModelAssetError,
    )


def require_ultralytics_version(ultralytics_module) -> str:
    version = str(getattr(ultralytics_module, "__version__", "") or "")
    if version != ULTRALYTICS_VERSION:
        raise TrainingModelAssetError(
            "Ultralytics runtime version differs from the qualified backend: "
            f"expected {ULTRALYTICS_VERSION}, got {version or '<missing>'}"
        )
    return version


def load_verified_ultralytics_checkpoint_path(
    *,
    ultralytics_module,
    task_ref: str,
    architecture: str,
    torch_hub_dir: str | Path,
) -> tuple[Path, str, str]:
    require_ultralytics_version(ultralytics_module)
    asset = training_model_asset(task_ref, architecture)
    if not isinstance(asset, UltralyticsWeightAsset):
        raise TrainingModelAssetError("Selected model is not an Ultralytics asset")
    path = training_model_checkpoint_path(asset, torch_hub_dir)
    probe = probe_training_model_asset(asset, path)
    if probe["status"] == "missing":
        raise TrainingModelAssetError(
            f"Pretrained weights for {asset.display_name} are not installed"
        )
    if probe["status"] != "valid":
        raise TrainingModelAssetError(
            f"Pretrained weights for {asset.display_name} are damaged"
        )
    return path.resolve(strict=True), asset.filename, asset.digest


__all__ = [
    "TRAINING_MODEL_ASSETS",
    "ULTRALYTICS_VERSION",
    "ULTRALYTICS_WEIGHT_ASSETS",
    "TrainingModelAsset",
    "TrainingModelAssetError",
    "UltralyticsWeightAsset",
    "install_training_model_asset",
    "load_verified_ultralytics_checkpoint_path",
    "probe_training_model_asset",
    "require_ultralytics_version",
    "training_model_asset",
    "training_model_checkpoint_path",
]
