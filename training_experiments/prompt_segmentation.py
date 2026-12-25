"""Pinned MobileSAM asset contract used by Canvas prompt segmentation."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .torchvision_weights import torch_hub_dir_from_torch_home
from .verified_model_asset import (
    install_verified_model_asset,
    model_asset_checkpoint_path,
    probe_model_asset_file,
)

PROMPT_SEGMENTATION_SPEC_FORMAT = "screph.prompt-segmentation-inference.v1"
PROMPT_SEGMENTATION_RESULT_FORMAT = "screph.prompt-segmentation-inference-result.v1"
PROMPT_SEGMENTATION_PROVIDER_REF = "ultralytics.mobile-sam.prompt.v8.1.2"
PROMPT_SEGMENTATION_MODEL_FORMAT = "screph.foundation-model-asset.v1"


class PromptSegmentationAssetError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class PromptSegmentationAsset:
    asset_id: str
    display_name: str
    url: str
    filename: str
    size_bytes: int
    sha256: str
    documentation_url: str
    terms_url: str
    provider_ref: str = PROMPT_SEGMENTATION_PROVIDER_REF

    @property
    def digest(self) -> str:
        return f"sha256:{self.sha256}"


MOBILE_SAM_ASSET = PromptSegmentationAsset(
    asset_id="foundation-model:ultralytics-mobile-sam-v8.1.0",
    display_name="MobileSAM",
    url=(
        "https://github.com/ultralytics/assets/releases/download/"
        "v8.1.0/mobile_sam.pt"
    ),
    filename="mobile_sam.pt",
    size_bytes=40_728_226,
    sha256="6dbb90523a35330fedd7f1d3dfc66f995213d81b29a5ca8108dbcdd4e37d6c2f",
    documentation_url="https://docs.ultralytics.com/models/mobile-sam/",
    terms_url="https://github.com/ChaoningZhang/MobileSAM/blob/master/LICENSE",
)


def prompt_segmentation_checkpoint_path(
    torch_home: str | Path,
    asset: PromptSegmentationAsset = MOBILE_SAM_ASSET,
) -> Path:
    hub_dir = torch_hub_dir_from_torch_home(torch_home)
    return model_asset_checkpoint_path(asset, hub_dir / "checkpoints")


def probe_prompt_segmentation_asset(
    torch_home: str | Path,
    asset: PromptSegmentationAsset = MOBILE_SAM_ASSET,
) -> dict[str, object]:
    return probe_model_asset_file(
        asset,
        prompt_segmentation_checkpoint_path(torch_home, asset),
    )


def install_prompt_segmentation_asset(
    torch_home: str | Path,
    download_to: Callable[[Path], None],
    asset: PromptSegmentationAsset = MOBILE_SAM_ASSET,
) -> Path:
    return install_verified_model_asset(
        asset,
        prompt_segmentation_checkpoint_path(torch_home, asset),
        download_to,
        error_type=PromptSegmentationAssetError,
    )


def prompt_segmentation_model_manifest(
    asset: PromptSegmentationAsset = MOBILE_SAM_ASSET,
) -> dict[str, object]:
    return {
        "format": PROMPT_SEGMENTATION_MODEL_FORMAT,
        "model_id": asset.asset_id,
        "provider_ref": asset.provider_ref,
        "display_name": asset.display_name,
        "filename": asset.filename,
        "size_bytes": asset.size_bytes,
        "checkpoint_digest": asset.digest,
        "source_url": asset.url,
        "documentation_url": asset.documentation_url,
        "terms_url": asset.terms_url,
    }


__all__ = [
    "MOBILE_SAM_ASSET",
    "PROMPT_SEGMENTATION_MODEL_FORMAT",
    "PROMPT_SEGMENTATION_PROVIDER_REF",
    "PROMPT_SEGMENTATION_RESULT_FORMAT",
    "PROMPT_SEGMENTATION_SPEC_FORMAT",
    "PromptSegmentationAsset",
    "PromptSegmentationAssetError",
    "install_prompt_segmentation_asset",
    "probe_prompt_segmentation_asset",
    "prompt_segmentation_checkpoint_path",
    "prompt_segmentation_model_manifest",
]
