from __future__ import annotations

import hashlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from training_experiments.torchvision_weights import (
    CLASSIFICATION_TASK_REF,
    DETECTION_TASK_REF,
    INSTANCE_SEGMENTATION_TASK_REF,
    TORCHVISION_WEIGHT_ASSETS,
    TorchVisionWeightAsset,
    TorchVisionWeightError,
    install_torchvision_weight,
    load_verified_torchvision_state,
    probe_torchvision_weight,
    probe_weight_file,
    torch_hub_dir_from_torch_home,
    torchvision_weight_asset,
    weight_checkpoint_path,
)


def _test_asset(content: bytes = b"verified weights") -> TorchVisionWeightAsset:
    return TorchVisionWeightAsset(
        asset_id="torchvision.test",
        task_ref=CLASSIFICATION_TASK_REF,
        architecture="mobilenet_v3_small",
        display_name="Test weights",
        training_dataset="Test dataset",
        url="https://download.example.test/test-weights.pth",
        filename="test-weights.pth",
        size_bytes=len(content),
        sha256=hashlib.sha256(content).hexdigest(),
        documentation_url="https://docs.example.test/model",
        terms_url="https://docs.example.test/terms",
    )


def test_catalog_is_the_closed_supported_training_surface() -> None:
    assert tuple(
        (asset.task_ref, asset.architecture) for asset in TORCHVISION_WEIGHT_ASSETS
    ) == (
        (CLASSIFICATION_TASK_REF, "mobilenet_v3_small"),
        (CLASSIFICATION_TASK_REF, "resnet18"),
        (CLASSIFICATION_TASK_REF, "efficientnet_b0"),
        (CLASSIFICATION_TASK_REF, "convnext_tiny"),
        (CLASSIFICATION_TASK_REF, "efficientnet_v2_s"),
        (CLASSIFICATION_TASK_REF, "resnet50"),
        (CLASSIFICATION_TASK_REF, "swin_v2_t"),
        (DETECTION_TASK_REF, "fasterrcnn_mobilenet_v3_large_320_fpn"),
        (DETECTION_TASK_REF, "fasterrcnn_resnet50_fpn_v2"),
        (DETECTION_TASK_REF, "ssdlite320_mobilenet_v3_large"),
        (DETECTION_TASK_REF, "retinanet_resnet50_fpn_v2"),
        (DETECTION_TASK_REF, "fcos_resnet50_fpn"),
        (INSTANCE_SEGMENTATION_TASK_REF, "maskrcnn_resnet50_fpn"),
        (INSTANCE_SEGMENTATION_TASK_REF, "maskrcnn_resnet50_fpn_v2"),
    )
    assert len({asset.asset_id for asset in TORCHVISION_WEIGHT_ASSETS}) == 14
    assert all(
        asset.url.startswith("https://download.pytorch.org/models/")
        for asset in TORCHVISION_WEIGHT_ASSETS
    )
    assert all(len(asset.sha256) == 64 for asset in TORCHVISION_WEIGHT_ASSETS)

    with pytest.raises(TorchVisionWeightError, match="Unsupported"):
        torchvision_weight_asset(CLASSIFICATION_TASK_REF, "custom-model")


def test_probe_requires_the_pinned_torchvision_enum_url(tmp_path: Path) -> None:
    asset = torchvision_weight_asset(
        CLASSIFICATION_TASK_REF,
        "mobilenet_v3_small",
    )
    torch = SimpleNamespace(hub=SimpleNamespace(get_dir=lambda: str(tmp_path)))

    with pytest.raises(TorchVisionWeightError, match="does not expose the pinned"):
        probe_torchvision_weight(
            torch,
            SimpleNamespace(url="https://download.example.test/other.pth"),
            task_ref=asset.task_ref,
            architecture=asset.architecture,
        )


def test_probe_and_load_require_full_size_and_sha256(tmp_path: Path) -> None:
    content = b"verified weights"
    asset = _test_asset(content)
    checkpoint = weight_checkpoint_path(asset, tmp_path)
    torch = SimpleNamespace(
        hub=SimpleNamespace(get_dir=lambda: str(tmp_path)),
        load=lambda path, **kwargs: {
            "path": str(path),
            "kwargs": kwargs,
        },
    )
    weights = SimpleNamespace(url=asset.url)

    assert probe_weight_file(asset, checkpoint) == {
        "status": "missing",
        "filename": asset.filename,
        "content_sha256": None,
    }
    with pytest.raises(TorchVisionWeightError, match="not installed"):
        load_verified_torchvision_state(torch, weights, asset)

    checkpoint.parent.mkdir(parents=True)
    checkpoint.write_bytes(content + b"extra")
    assert probe_weight_file(asset, checkpoint)["status"] == "broken"
    with pytest.raises(TorchVisionWeightError, match="corrupted"):
        load_verified_torchvision_state(torch, weights, asset)

    checkpoint.write_bytes(content)
    state, filename, digest = load_verified_torchvision_state(
        torch,
        weights,
        asset,
    )
    assert filename == asset.filename
    assert digest == asset.digest
    assert state["path"] == str(checkpoint)
    assert state["kwargs"] == {"map_location": "cpu", "weights_only": True}


def test_atomic_install_preserves_previous_file_on_failure_and_cancel(
    tmp_path: Path,
) -> None:
    content = b"verified weights"
    asset = _test_asset(content)
    destination = weight_checkpoint_path(asset, tmp_path)
    destination.parent.mkdir(parents=True)
    destination.write_bytes(b"previous file")

    with pytest.raises(TorchVisionWeightError, match="failed verification"):
        install_torchvision_weight(
            asset,
            tmp_path,
            lambda temporary: temporary.write_bytes(b"bad download"),
        )
    assert destination.read_bytes() == b"previous file"
    assert not tuple(destination.parent.glob(".*.part"))

    def cancel(temporary: Path) -> None:
        temporary.write_bytes(content[:4])
        raise RuntimeError("cancelled")

    with pytest.raises(RuntimeError, match="cancelled"):
        install_torchvision_weight(asset, tmp_path, cancel)
    assert destination.read_bytes() == b"previous file"
    assert not tuple(destination.parent.glob(".*.part"))

    installed = install_torchvision_weight(
        asset,
        tmp_path,
        lambda temporary: temporary.write_bytes(content),
    )
    assert installed == destination
    assert destination.read_bytes() == content


def test_managed_torch_home_maps_to_the_same_hub_checkpoint_layout(
    tmp_path: Path,
) -> None:
    asset = _test_asset()
    torch_home = tmp_path / "runtime" / "ml_cache" / "torch"

    assert (
        weight_checkpoint_path(
            asset,
            torch_hub_dir_from_torch_home(torch_home),
        )
        == torch_home / "hub" / "checkpoints" / asset.filename
    )
