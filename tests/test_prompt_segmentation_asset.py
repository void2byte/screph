from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from training_experiments.prompt_segmentation import (
    MOBILE_SAM_ASSET,
    PROMPT_SEGMENTATION_MODEL_FORMAT,
    PromptSegmentationAsset,
    PromptSegmentationAssetError,
    install_prompt_segmentation_asset,
    probe_prompt_segmentation_asset,
    prompt_segmentation_checkpoint_path,
    prompt_segmentation_model_manifest,
)


def _asset(content: bytes) -> PromptSegmentationAsset:
    return PromptSegmentationAsset(
        asset_id="foundation-model:test-mobile-sam",
        display_name="Test MobileSAM",
        url="https://download.example.test/mobile_sam.pt",
        filename="mobile_sam.pt",
        size_bytes=len(content),
        sha256=hashlib.sha256(content).hexdigest(),
        documentation_url="https://docs.example.test/mobile-sam",
        terms_url="https://docs.example.test/license",
    )


def test_mobile_sam_asset_is_exact_and_has_project_manifest() -> None:
    assert MOBILE_SAM_ASSET.url == (
        "https://github.com/ultralytics/assets/releases/download/"
        "v8.1.0/mobile_sam.pt"
    )
    assert MOBILE_SAM_ASSET.size_bytes == 40_728_226
    assert MOBILE_SAM_ASSET.sha256 == (
        "6dbb90523a35330fedd7f1d3dfc66f995213d81b29a5ca8108dbcdd4e37d6c2f"
    )
    manifest = prompt_segmentation_model_manifest()
    assert manifest["format"] == PROMPT_SEGMENTATION_MODEL_FORMAT
    assert manifest["model_id"] == MOBILE_SAM_ASSET.asset_id
    assert manifest["checkpoint_digest"] == MOBILE_SAM_ASSET.digest


def test_prompt_model_uses_shared_atomic_verified_asset_storage(
    tmp_path: Path,
) -> None:
    content = b"verified MobileSAM checkpoint"
    asset = _asset(content)
    destination = prompt_segmentation_checkpoint_path(tmp_path, asset)

    assert probe_prompt_segmentation_asset(tmp_path, asset)["status"] == "missing"
    destination.parent.mkdir(parents=True)
    destination.write_bytes(b"old invalid file")

    with pytest.raises(PromptSegmentationAssetError, match="failed verification"):
        install_prompt_segmentation_asset(
            tmp_path,
            lambda temporary: temporary.write_bytes(b"bad download"),
            asset,
        )
    assert destination.read_bytes() == b"old invalid file"

    installed = install_prompt_segmentation_asset(
        tmp_path,
        lambda temporary: temporary.write_bytes(content),
        asset,
    )

    assert installed == destination
    assert probe_prompt_segmentation_asset(tmp_path, asset) == {
        "status": "valid",
        "filename": asset.filename,
        "content_sha256": asset.digest,
    }
