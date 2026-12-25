from types import SimpleNamespace

import pytest

from learning_data import decode_instance_mask_transport
from training_experiments.segmentation_worker import (
    _preview_mask_payloads,
    _segmentation_model_input_preview,
)
from training_experiments.vision_preprocessing import _select_preview_rows


def test_classification_preview_selection_round_robins_classes() -> None:
    candidates = [
        {
            "sample_id": f"sample:a-{index}",
            "class_id": "class:a",
        }
        for index in range(6)
    ] + [
        {
            "sample_id": f"sample:b-{index}",
            "class_id": "class:b",
        }
        for index in range(3)
    ]

    selected = _select_preview_rows(
        candidates,
        max_samples=4,
        task_ref="classification.single_label.v1",
    )

    assert [row["class_id"] for row in selected] == [
        "class:a",
        "class:b",
        "class:a",
        "class:b",
    ]


def test_detection_preview_selection_includes_class_coverage_and_empty_scene() -> None:
    candidates = (
        {
            "sample_id": "sample:a",
            "objects": [{"class_id": "class:a"}],
        },
        {
            "sample_id": "sample:empty",
            "objects": [],
        },
        {
            "sample_id": "sample:b",
            "objects": [{"class_id": "class:b"}],
        },
        {
            "sample_id": "sample:more-a",
            "objects": [{"class_id": "class:a"}],
        },
    )

    selected = _select_preview_rows(
        candidates,
        max_samples=3,
        task_ref="detection.axis_aligned_boxes.v1",
    )

    assert {row["sample_id"] for row in selected} == {
        "sample:a",
        "sample:b",
        "sample:empty",
    }


def test_segmentation_model_preview_resizes_exact_masks_with_the_image() -> None:
    torch = pytest.importorskip("torch")
    pytest.importorskip("torchvision")
    from PIL import Image
    from torchvision.models.detection.transform import GeneralizedRCNNTransform
    from torchvision.transforms import functional as transform_functional

    model = SimpleNamespace(
        transform=GeneralizedRCNNTransform(
            min_size=8,
            max_size=16,
            image_mean=(0.485, 0.456, 0.406),
            image_std=(0.229, 0.224, 0.225),
        )
    )
    source_mask = torch.zeros((1, 4, 8), dtype=torch.uint8)
    source_mask[0, 1:3, 2:6] = 1

    display, boxes, masks, resized_size, display_size = (
        _segmentation_model_input_preview(
            torch,
            transform_functional,
            model,
            Image.new("RGB", (8, 4), color=(32, 48, 64)),
            ((2, 1, 6, 3),),
            source_mask,
        )
    )
    payload = _preview_mask_payloads(
        torch,
        ({"instance_id": "instance:1", "class_id": "class:defect"},),
        masks,
    )[0]
    origin_x, origin_y, restored = decode_instance_mask_transport(payload["mask"])

    assert display.size == display_size == (32, 32)
    assert resized_size == (16, 8)
    assert boxes == ((4.0, 2.0, 12.0, 6.0),)
    assert (origin_x, origin_y) == (4, 2)
    assert (restored.width, restored.height, restored.area) == (8, 4, 32)
