"""Pinned SAM 2.1 asset and provider contract for temporal mask proposals."""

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

SAM2_MASK_PROPAGATION_SPEC_FORMAT = "screph.sam2-mask-propagation.v1"
SAM2_MASK_PROPAGATION_RESULT_FORMAT = "screph.sam2-mask-propagation-result.v1"
SAM2_MASK_PROPAGATION_MODEL_FORMAT = "screph.foundation-model-asset.v1"
SAM2_MASK_PROPAGATION_MODEL_ID = (
    "foundation-model:meta-sam2.1-hiera-tiny-mask-propagation-v1"
)
SAM2_MASK_PROPAGATION_PROVIDER_REF = "meta.sam2.1.hiera-tiny.mask-propagation.v1"
SAM2_CONFIG_FILE = "configs/sam2.1/sam2.1_hiera_t.yaml"
SAM2_UPSTREAM_COMMIT = "2b90b9f5ceec907a1c18123530e92e794ad901a4"
SAM2_DOCUMENTATION_URL = "https://github.com/facebookresearch/sam2"
SAM2_LICENSE_URL = (
    "https://github.com/facebookresearch/sam2/blob/" f"{SAM2_UPSTREAM_COMMIT}/LICENSE"
)
SAM2_CONFIDENCE_METHOD = "mean_foreground_sigmoid_mask_logit_uncalibrated"


class Sam2MaskPropagationAssetError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class Sam2MaskPropagationAsset:
    asset_id: str
    display_name: str
    url: str
    filename: str
    size_bytes: int
    sha256: str
    documentation_url: str
    terms_url: str
    provider_ref: str = SAM2_MASK_PROPAGATION_PROVIDER_REF

    @property
    def digest(self) -> str:
        return f"sha256:{self.sha256}"


SAM2_HIERA_TINY_ASSET = Sam2MaskPropagationAsset(
    asset_id="foundation-model:meta-sam2.1-hiera-tiny-092824",
    display_name="SAM 2.1 Hiera Tiny",
    url=(
        "https://dl.fbaipublicfiles.com/segment_anything_2/092824/"
        "sam2.1_hiera_tiny.pt"
    ),
    filename="sam2.1_hiera_tiny.pt",
    size_bytes=156_008_466,
    sha256="7402e0d864fa82708a20fbd15bc84245c2f26dff0eb43a4b5b93452deb34be69",
    documentation_url=SAM2_DOCUMENTATION_URL,
    terms_url=SAM2_LICENSE_URL,
)


def sam2_checkpoint_path(
    torch_home: str | Path,
    asset: Sam2MaskPropagationAsset = SAM2_HIERA_TINY_ASSET,
) -> Path:
    hub_dir = torch_hub_dir_from_torch_home(torch_home)
    return model_asset_checkpoint_path(asset, hub_dir / "checkpoints")


def probe_sam2_asset(
    torch_home: str | Path,
    asset: Sam2MaskPropagationAsset = SAM2_HIERA_TINY_ASSET,
) -> dict[str, object]:
    return probe_model_asset_file(asset, sam2_checkpoint_path(torch_home, asset))


def install_sam2_asset(
    torch_home: str | Path,
    download_to: Callable[[Path], None],
    asset: Sam2MaskPropagationAsset = SAM2_HIERA_TINY_ASSET,
) -> Path:
    return install_verified_model_asset(
        asset,
        sam2_checkpoint_path(torch_home, asset),
        download_to,
        error_type=Sam2MaskPropagationAssetError,
    )


def sam2_mask_propagation_model_manifest(
    asset: Sam2MaskPropagationAsset = SAM2_HIERA_TINY_ASSET,
) -> dict[str, object]:
    return {
        "format": SAM2_MASK_PROPAGATION_MODEL_FORMAT,
        "model_id": SAM2_MASK_PROPAGATION_MODEL_ID,
        "provider_ref": asset.provider_ref,
        "display_name": "SAM 2.1 Tiny · перенос маски по видео",
        "checkpoint": {
            "asset_id": asset.asset_id,
            "filename": asset.filename,
            "size_bytes": asset.size_bytes,
            "digest": asset.digest,
            "source_url": asset.url,
        },
        "implementation": {
            "package": "SAM-2",
            "upstream_commit": SAM2_UPSTREAM_COMMIT,
            "config_file": SAM2_CONFIG_FILE,
            "prompt": "full-resolution binary mask on one keyframe",
            "threshold": "mask_logit > 0",
            "confidence": SAM2_CONFIDENCE_METHOD,
            "offload_video_to_cpu": True,
        },
        "upstream": {
            "project": "Meta SAM 2",
            "documentation_url": asset.documentation_url,
            "license": "Apache-2.0",
            "license_url": asset.terms_url,
        },
        "status": "experimental_explicit_provider",
        "limitations": [
            "all selected frames must have equal source-pixel dimensions",
            "the proposal score is an uncalibrated mask-logit ranking signal",
            "every produced mask remains a proposal until human review",
        ],
    }


__all__ = [
    "SAM2_CONFIG_FILE",
    "SAM2_CONFIDENCE_METHOD",
    "SAM2_DOCUMENTATION_URL",
    "SAM2_HIERA_TINY_ASSET",
    "SAM2_LICENSE_URL",
    "SAM2_MASK_PROPAGATION_MODEL_FORMAT",
    "SAM2_MASK_PROPAGATION_MODEL_ID",
    "SAM2_MASK_PROPAGATION_PROVIDER_REF",
    "SAM2_MASK_PROPAGATION_RESULT_FORMAT",
    "SAM2_MASK_PROPAGATION_SPEC_FORMAT",
    "SAM2_UPSTREAM_COMMIT",
    "Sam2MaskPropagationAsset",
    "Sam2MaskPropagationAssetError",
    "install_sam2_asset",
    "probe_sam2_asset",
    "sam2_checkpoint_path",
    "sam2_mask_propagation_model_manifest",
]
