"""Closed catalog and verified local storage for supported TorchVision weights."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from .model_catalog import (
    CLASSIFICATION_TASK_REF,
    DETECTION_TASK_REF,
    INSTANCE_SEGMENTATION_TASK_REF,
)
from .verified_model_asset import (
    install_verified_model_asset,
    model_asset_checkpoint_path,
    probe_model_asset_file,
)

RUNTIME_PROBE_RESULT_FORMAT = "screph.vision-training-runtime-probe.v1"


class TorchVisionWeightError(RuntimeError):
    """A supported weight asset is absent, incompatible, or invalid."""


@dataclass(frozen=True, slots=True)
class TorchVisionWeightAsset:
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
    torchvision_version: str = "0.21.0"

    @property
    def digest(self) -> str:
        return f"sha256:{self.sha256}"


TORCHVISION_WEIGHT_ASSETS = (
    TorchVisionWeightAsset(
        asset_id="torchvision.mobilenet_v3_small.imagenet1k_v1",
        task_ref=CLASSIFICATION_TASK_REF,
        architecture="mobilenet_v3_small",
        display_name="MobileNetV3 Small",
        training_dataset="ImageNet-1K",
        url=("https://download.pytorch.org/models/" "mobilenet_v3_small-047dcff4.pth"),
        filename="mobilenet_v3_small-047dcff4.pth",
        size_bytes=10_306_551,
        sha256=("047dcff4addef86ea5bc2eff13c9614dc11f47ab1160d0a71a25e7db994f4e1f"),
        documentation_url=(
            "https://docs.pytorch.org/vision/0.21/models/generated/"
            "torchvision.models.mobilenet_v3_small.html"
        ),
        terms_url="https://image-net.org/accessagreement",
    ),
    TorchVisionWeightAsset(
        asset_id="torchvision.resnet18.imagenet1k_v1",
        task_ref=CLASSIFICATION_TASK_REF,
        architecture="resnet18",
        display_name="ResNet-18",
        training_dataset="ImageNet-1K",
        url="https://download.pytorch.org/models/resnet18-f37072fd.pth",
        filename="resnet18-f37072fd.pth",
        size_bytes=46_830_571,
        sha256=("f37072fd47e89c5e827621c5baffa7500819f7896bbacec160b1a16c560e07ec"),
        documentation_url=(
            "https://docs.pytorch.org/vision/0.21/models/generated/"
            "torchvision.models.resnet18.html"
        ),
        terms_url="https://image-net.org/accessagreement",
    ),
    TorchVisionWeightAsset(
        asset_id="torchvision.efficientnet_b0.imagenet1k_v1",
        task_ref=CLASSIFICATION_TASK_REF,
        architecture="efficientnet_b0",
        display_name="EfficientNet-B0",
        training_dataset="ImageNet-1K",
        url=(
            "https://download.pytorch.org/models/"
            "efficientnet_b0_rwightman-7f5810bc.pth"
        ),
        filename="efficientnet_b0_rwightman-7f5810bc.pth",
        size_bytes=21_444_401,
        sha256=("7f5810bc96def8f7552d5b7e68d53c4786f81167d28291b21c0d90e1fca14934"),
        documentation_url=(
            "https://docs.pytorch.org/vision/0.21/models/generated/"
            "torchvision.models.efficientnet_b0.html"
        ),
        terms_url="https://image-net.org/accessagreement",
    ),
    TorchVisionWeightAsset(
        asset_id="torchvision.convnext_tiny.imagenet1k_v1",
        task_ref=CLASSIFICATION_TASK_REF,
        architecture="convnext_tiny",
        display_name="ConvNeXt Tiny",
        training_dataset="ImageNet-1K",
        url="https://download.pytorch.org/models/convnext_tiny-983f1562.pth",
        filename="convnext_tiny-983f1562.pth",
        size_bytes=114_419_221,
        sha256=("983f1562536e84ff750a1576fb08e54de751dbf2e17c0d8a4a13704341fdcd3d"),
        documentation_url=(
            "https://docs.pytorch.org/vision/0.21/models/generated/"
            "torchvision.models.convnext_tiny.html"
        ),
        terms_url="https://image-net.org/accessagreement",
    ),
    TorchVisionWeightAsset(
        asset_id="torchvision.efficientnet_v2_s.imagenet1k_v1",
        task_ref=CLASSIFICATION_TASK_REF,
        architecture="efficientnet_v2_s",
        display_name="EfficientNetV2-S",
        training_dataset="ImageNet-1K",
        url="https://download.pytorch.org/models/efficientnet_v2_s-dd5fe13b.pth",
        filename="efficientnet_v2_s-dd5fe13b.pth",
        size_bytes=86_721_253,
        sha256=("dd5fe13b1d60ec15317ccc8ca158186e134d3366c3dde9cb9a4e301f2dc66c74"),
        documentation_url=(
            "https://docs.pytorch.org/vision/0.21/models/generated/"
            "torchvision.models.efficientnet_v2_s.html"
        ),
        terms_url="https://image-net.org/accessagreement",
    ),
    TorchVisionWeightAsset(
        asset_id="torchvision.resnet50.imagenet1k_v2",
        task_ref=CLASSIFICATION_TASK_REF,
        architecture="resnet50",
        display_name="ResNet-50 V2",
        training_dataset="ImageNet-1K",
        url="https://download.pytorch.org/models/resnet50-11ad3fa6.pth",
        filename="resnet50-11ad3fa6.pth",
        size_bytes=102_540_417,
        sha256=("11ad3fa62ca79e40addfd354a8ec4b7c75143b3038b8d2a807fbc68deab379ca"),
        documentation_url=(
            "https://docs.pytorch.org/vision/0.21/models/generated/"
            "torchvision.models.resnet50.html"
        ),
        terms_url="https://image-net.org/accessagreement",
    ),
    TorchVisionWeightAsset(
        asset_id="torchvision.swin_v2_t.imagenet1k_v1",
        task_ref=CLASSIFICATION_TASK_REF,
        architecture="swin_v2_t",
        display_name="Swin V2 Tiny",
        training_dataset="ImageNet-1K",
        url="https://download.pytorch.org/models/swin_v2_t-b137f0e2.pth",
        filename="swin_v2_t-b137f0e2.pth",
        size_bytes=113_902_449,
        sha256=("b137f0e2d744bbe1e82ad10ddb8dc938676cf04a4332eae66e45c2048ac09711"),
        documentation_url=(
            "https://docs.pytorch.org/vision/0.21/models/generated/"
            "torchvision.models.swin_v2_t.html"
        ),
        terms_url="https://image-net.org/accessagreement",
    ),
    TorchVisionWeightAsset(
        asset_id="torchvision.fasterrcnn_mobilenet_v3_large_320_fpn.coco_v1",
        task_ref=DETECTION_TASK_REF,
        architecture="fasterrcnn_mobilenet_v3_large_320_fpn",
        display_name="Faster R-CNN MobileNetV3 320 FPN",
        training_dataset="COCO train2017",
        url=(
            "https://download.pytorch.org/models/"
            "fasterrcnn_mobilenet_v3_large_320_fpn-907ea3f9.pth"
        ),
        filename="fasterrcnn_mobilenet_v3_large_320_fpn-907ea3f9.pth",
        size_bytes=77_844_807,
        sha256=("907ea3f91ff92242bc1baea8049276a3e76bca48ce7560bd268cc029f37977b5"),
        documentation_url=(
            "https://docs.pytorch.org/vision/0.21/models/generated/"
            "torchvision.models.detection."
            "fasterrcnn_mobilenet_v3_large_320_fpn.html"
        ),
        terms_url="https://cocodataset.org/#termsofuse",
    ),
    TorchVisionWeightAsset(
        asset_id="torchvision.fasterrcnn_resnet50_fpn_v2.coco_v1",
        task_ref=DETECTION_TASK_REF,
        architecture="fasterrcnn_resnet50_fpn_v2",
        display_name="Faster R-CNN ResNet-50 FPN V2",
        training_dataset="COCO train2017",
        url=(
            "https://download.pytorch.org/models/"
            "fasterrcnn_resnet50_fpn_v2_coco-dd69338a.pth"
        ),
        filename="fasterrcnn_resnet50_fpn_v2_coco-dd69338a.pth",
        size_bytes=175_221_657,
        sha256=("dd69338a24b8d7381807e247652bdc356325bcbaf1cd3e092e00e0a1a58706bf"),
        documentation_url=(
            "https://docs.pytorch.org/vision/0.21/models/generated/"
            "torchvision.models.detection.fasterrcnn_resnet50_fpn_v2.html"
        ),
        terms_url="https://cocodataset.org/#termsofuse",
    ),
    TorchVisionWeightAsset(
        asset_id="torchvision.ssdlite320_mobilenet_v3_large.coco_v1",
        task_ref=DETECTION_TASK_REF,
        architecture="ssdlite320_mobilenet_v3_large",
        display_name="SSDLite320 MobileNetV3 Large",
        training_dataset="COCO train2017",
        url=(
            "https://download.pytorch.org/models/"
            "ssdlite320_mobilenet_v3_large_coco-a79551df.pth"
        ),
        filename="ssdlite320_mobilenet_v3_large_coco-a79551df.pth",
        size_bytes=14_069_355,
        sha256=("a79551df90c79834bcd3bb3845ef9d966b5449a3a9b2833ae8404778ca5d65d2"),
        documentation_url=(
            "https://docs.pytorch.org/vision/0.21/models/generated/"
            "torchvision.models.detection.ssdlite320_mobilenet_v3_large.html"
        ),
        terms_url="https://cocodataset.org/#termsofuse",
    ),
    TorchVisionWeightAsset(
        asset_id="torchvision.retinanet_resnet50_fpn_v2.coco_v1",
        task_ref=DETECTION_TASK_REF,
        architecture="retinanet_resnet50_fpn_v2",
        display_name="RetinaNet ResNet-50 FPN V2",
        training_dataset="COCO train2017",
        url=(
            "https://download.pytorch.org/models/"
            "retinanet_resnet50_fpn_v2_coco-5905b1c5.pth"
        ),
        filename="retinanet_resnet50_fpn_v2_coco-5905b1c5.pth",
        size_bytes=153_130_989,
        sha256=("5905b1c544219215e544dbe319720397bc4e68de61a733a59350d7976645b769"),
        documentation_url=(
            "https://docs.pytorch.org/vision/0.21/models/generated/"
            "torchvision.models.detection.retinanet_resnet50_fpn_v2.html"
        ),
        terms_url="https://cocodataset.org/#termsofuse",
    ),
    TorchVisionWeightAsset(
        asset_id="torchvision.fcos_resnet50_fpn.coco_v1",
        task_ref=DETECTION_TASK_REF,
        architecture="fcos_resnet50_fpn",
        display_name="FCOS ResNet-50 FPN",
        training_dataset="COCO train2017",
        url=(
            "https://download.pytorch.org/models/"
            "fcos_resnet50_fpn_coco-99b0c9b7.pth"
        ),
        filename="fcos_resnet50_fpn_coco-99b0c9b7.pth",
        size_bytes=129_612_099,
        sha256=("99b0c9b7cfb1527d782db86b91d207f00547c792fb4103fc612b651d0a07b9e7"),
        documentation_url=(
            "https://docs.pytorch.org/vision/0.21/models/generated/"
            "torchvision.models.detection.fcos_resnet50_fpn.html"
        ),
        terms_url="https://cocodataset.org/#termsofuse",
    ),
    TorchVisionWeightAsset(
        asset_id="torchvision.maskrcnn_resnet50_fpn.coco_v1",
        task_ref=INSTANCE_SEGMENTATION_TASK_REF,
        architecture="maskrcnn_resnet50_fpn",
        display_name="Mask R-CNN ResNet-50 FPN",
        training_dataset="COCO train2017",
        url=(
            "https://download.pytorch.org/models/"
            "maskrcnn_resnet50_fpn_coco-bf2d0c1e.pth"
        ),
        filename="maskrcnn_resnet50_fpn_coco-bf2d0c1e.pth",
        size_bytes=178_090_079,
        sha256=("bf2d0c1efbc936eeee2bc95a48e80ebc86b891f61b0106485937fc29f9315fc0"),
        documentation_url=(
            "https://docs.pytorch.org/vision/0.21/models/generated/"
            "torchvision.models.detection.maskrcnn_resnet50_fpn.html"
        ),
        terms_url="https://cocodataset.org/#termsofuse",
    ),
    TorchVisionWeightAsset(
        asset_id="torchvision.maskrcnn_resnet50_fpn_v2.coco_v1",
        task_ref=INSTANCE_SEGMENTATION_TASK_REF,
        architecture="maskrcnn_resnet50_fpn_v2",
        display_name="Mask R-CNN ResNet-50 FPN V2",
        training_dataset="COCO train2017",
        url=(
            "https://download.pytorch.org/models/"
            "maskrcnn_resnet50_fpn_v2_coco-73cbd019.pth"
        ),
        filename="maskrcnn_resnet50_fpn_v2_coco-73cbd019.pth",
        size_bytes=185_828_065,
        sha256=("73cbd0190fcbe3ba339921fbce2c3a0b6bb9126c9a133c85e43a2a8e060a109e"),
        documentation_url=(
            "https://docs.pytorch.org/vision/0.21/models/generated/"
            "torchvision.models.detection.maskrcnn_resnet50_fpn_v2.html"
        ),
        terms_url="https://cocodataset.org/#termsofuse",
    ),
)

_ASSET_BY_TASK_AND_ARCHITECTURE = {
    (asset.task_ref, asset.architecture): asset for asset in TORCHVISION_WEIGHT_ASSETS
}


def torchvision_weight_asset(
    task_ref: str,
    architecture: str,
) -> TorchVisionWeightAsset:
    key = (str(task_ref), str(architecture))
    try:
        return _ASSET_BY_TASK_AND_ARCHITECTURE[key]
    except KeyError as exc:
        raise TorchVisionWeightError(
            "Unsupported TorchVision weight asset: "
            f"task={key[0]!r}, architecture={key[1]!r}"
        ) from exc


def supported_weight_architectures(task_ref: str) -> tuple[str, ...]:
    normalized = str(task_ref)
    return tuple(
        asset.architecture
        for asset in TORCHVISION_WEIGHT_ASSETS
        if asset.task_ref == normalized
    )


def torch_hub_dir_from_torch_home(torch_home: str | Path) -> Path:
    return Path(torch_home).expanduser().resolve(strict=False) / "hub"


def weight_checkpoint_path(
    asset: TorchVisionWeightAsset,
    torch_hub_dir: str | Path,
) -> Path:
    return model_asset_checkpoint_path(
        asset,
        Path(torch_hub_dir).expanduser().resolve(strict=False) / "checkpoints",
    )


def probe_weight_file(
    asset: TorchVisionWeightAsset,
    path: str | Path,
) -> dict[str, object]:
    return probe_model_asset_file(asset, path)


def probe_torchvision_weight(
    torch,
    weights,
    *,
    task_ref: str,
    architecture: str,
) -> dict[str, object]:
    asset = torchvision_weight_asset(task_ref, architecture)
    require_matching_torchvision_enum(asset, weights)
    return probe_weight_file(
        asset,
        weight_checkpoint_path(asset, torch.hub.get_dir()),
    )


def require_matching_torchvision_enum(
    asset: TorchVisionWeightAsset,
    weights,
) -> None:
    actual_url = str(getattr(weights, "url", "") or "")
    if actual_url != asset.url:
        raise TorchVisionWeightError(
            "Installed TorchVision does not expose the pinned weight asset for "
            f"{asset.display_name}: expected {asset.url!r}, got {actual_url!r}"
        )


def load_verified_torchvision_state(
    torch,
    weights,
    asset: TorchVisionWeightAsset,
) -> tuple[Mapping[str, object], str, str]:
    require_matching_torchvision_enum(asset, weights)
    checkpoint = weight_checkpoint_path(asset, torch.hub.get_dir())
    probe = probe_weight_file(asset, checkpoint)
    if probe["status"] == "missing":
        raise TorchVisionWeightError(
            f"Pretrained weights for {asset.display_name} are not installed. "
            "Install them in the training panel or disable pretrained weights."
        )
    if probe["status"] != "valid":
        raise TorchVisionWeightError(
            f"Pretrained weights file for {asset.display_name} is corrupted. "
            "Re-install it in the training panel."
        )
    state = torch.load(checkpoint, map_location="cpu", weights_only=True)
    return state, asset.filename, asset.digest


def install_torchvision_weight(
    asset: TorchVisionWeightAsset,
    torch_hub_dir: str | Path,
    download_to: Callable[[Path], None],
) -> Path:
    destination = weight_checkpoint_path(asset, torch_hub_dir)
    return install_verified_model_asset(
        asset,
        destination,
        download_to,
        error_type=TorchVisionWeightError,
    )


__all__ = [
    "CLASSIFICATION_TASK_REF",
    "DETECTION_TASK_REF",
    "INSTANCE_SEGMENTATION_TASK_REF",
    "RUNTIME_PROBE_RESULT_FORMAT",
    "TORCHVISION_WEIGHT_ASSETS",
    "TorchVisionWeightAsset",
    "TorchVisionWeightError",
    "install_torchvision_weight",
    "load_verified_torchvision_state",
    "probe_torchvision_weight",
    "probe_weight_file",
    "require_matching_torchvision_enum",
    "supported_weight_architectures",
    "torch_hub_dir_from_torch_home",
    "torchvision_weight_asset",
    "weight_checkpoint_path",
]
