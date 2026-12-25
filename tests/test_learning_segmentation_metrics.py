from pathlib import Path
from types import SimpleNamespace

import pytest

from learning_data import BinaryInstanceMask, INSTANCE_MASK_FORMAT
from project_core import ArtifactStore
from training_experiments.final_evaluation_worker import _segmentation_evaluation
from training_experiments.segmentation_metrics import (
    evaluate_instance_segmentation,
)


def _mask(*indices: int, size: int = 2) -> bytes:
    packed = bytearray(size)
    for index in indices:
        packed[index // 8] |= 1 << (index % 8)
    return bytes(packed)


def test_perfect_instance_masks_score_one() -> None:
    truth = _mask(0, 1, 2, 8, 9)
    result = evaluate_instance_segmentation(
        {
            "sample:1": {
                "masks": [truth],
                "labels": [1],
                "scores": [0.99],
            }
        },
        {"sample:1": {"masks": [truth], "labels": [1]}},
        ("Defect",),
    )

    assert result["mask_map50"] == 1.0
    assert result["mask_map50_95"] == 1.0
    assert result["mask_precision"] == 1.0
    assert result["mask_recall"] == 1.0
    assert result["errors"] == []


def test_mask_metric_uses_pixels_instead_of_bounding_boxes() -> None:
    truth = _mask(0, 1, 8, 9)
    same_bounds_different_pixels = _mask(0, 8, 9)
    result = evaluate_instance_segmentation(
        {
            "sample:1": {
                "masks": [same_bounds_different_pixels],
                "labels": [1],
                "scores": [0.99],
            }
        },
        {"sample:1": {"masks": [truth], "labels": [1]}},
        ("Defect",),
    )

    assert result["mask_map50"] == 1.0
    assert result["mask_map50_95"] < result["mask_map50"]
    assert result["evaluation_protocol"]["iou_kind"] == "binary_mask"


def test_mask_metric_reports_instance_errors_at_iou_50() -> None:
    result = evaluate_instance_segmentation(
        {
            "sample:1": {
                "masks": [_mask(10, 11)],
                "labels": [1],
                "scores": [0.8],
            }
        },
        {"sample:1": {"masks": [_mask(0, 1)], "labels": [1]}},
        ("Defect",),
    )

    assert result["errors"] == [
        {
            "sample_id": "sample:1",
            "missed_instances": 1,
            "false_positive_instances": 1,
        }
    ]


def test_final_evaluation_reads_exact_locked_test_masks(tmp_path: Path) -> None:
    torch = pytest.importorskip("torch")
    pytest.importorskip("torchvision")
    from PIL import Image
    from torchvision.transforms import functional as transform_functional

    artifacts = ArtifactStore(tmp_path / "artifacts")
    image_path = tmp_path / "sample.png"
    Image.new("RGB", (8, 6), color=(24, 28, 32)).save(image_path)
    image_record = artifacts.write_file(
        "datasets/test/sample.png",
        image_path.resolve(strict=True),
        media_type="image/png",
        file_ext="png",
        producer="test.segmentation_final_evaluation",
    )
    truth = BinaryInstanceMask.from_foreground_indices(
        width=8,
        height=6,
        indices=(10, 11, 18, 19),
    )
    mask_record = artifacts.write_bytes(
        "datasets/test/mask.scmask",
        truth.to_bytes(),
        media_type="application/vnd.screph.instance-mask",
        file_ext="scmask",
        producer="test.segmentation_final_evaluation",
    )
    rows = (
        {
            "sample_id": "sample:1",
            "artifact_ref": image_record.artifact_ref,
            "content_sha256": image_record.content_sha256,
            "width": 8,
            "height": 6,
            "split": "test",
            "instances": [
                {
                    "instance_id": "instance:1",
                    "class_id": "class:defect",
                    "class_index": 0,
                    "mask_ref": mask_record.artifact_ref,
                    "mask_digest": mask_record.content_sha256,
                    "mask_format": INSTANCE_MASK_FORMAT,
                }
            ],
        },
    )

    class ExactModel:
        def __call__(self, images):
            outputs = []
            for image in images:
                mask = torch.zeros(
                    (1, 1, int(image.shape[-2]), int(image.shape[-1])),
                    dtype=torch.float32,
                    device=image.device,
                )
                mask[0, 0, 1:3, 2:4] = 1.0
                outputs.append(
                    {
                        "masks": mask,
                        "labels": torch.tensor([1], device=image.device),
                        "scores": torch.tensor([0.99], device=image.device),
                    }
                )
            return outputs

    metrics, errors = _segmentation_evaluation(
        artifacts=artifacts,
        rows=rows,
        bundle=SimpleNamespace(
            class_ids=("class:defect",),
            class_names=("Defect",),
            candidate={"recipe": {"batch_size": 1}},
        ),
        model=ExactModel(),
        device=torch.device("cpu"),
        torch=torch,
        transform_functional=transform_functional,
    )

    assert metrics["mask_map50"] == 1.0
    assert metrics["mask_map50_95"] == 1.0
    assert errors == []
