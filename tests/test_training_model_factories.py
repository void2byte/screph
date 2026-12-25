from __future__ import annotations

import gc

import pytest

from training_experiments.classification_worker import (
    _build_model as build_classification_model,
)
from training_experiments.detection_worker import (
    _build_model as build_detection_model,
    _externalize_detection_output,
    _internal_label_offset,
)
from training_experiments.model_deployment import _model_construction_contract
from training_experiments.segmentation_worker import (
    _build_model as build_segmentation_model,
)


@pytest.mark.parametrize(
    ("architecture", "head_path"),
    (
        ("convnext_tiny", ("classifier", 2)),
        ("efficientnet_v2_s", ("classifier", 1)),
        ("resnet50", ("fc", None)),
        ("swin_v2_t", ("head", None)),
    ),
)
def test_extended_classification_factories_replace_the_exact_head(
    architecture: str,
    head_path: tuple[str, int | None],
) -> None:
    torch = pytest.importorskip("torch")
    models = pytest.importorskip("torchvision.models")

    model, filename, digest = build_classification_model(
        torch,
        models,
        architecture,
        3,
        False,
    )
    container = getattr(model, head_path[0])
    head = container if head_path[1] is None else container[head_path[1]]

    assert head.out_features == 3
    assert filename is None
    assert digest is None
    del model
    gc.collect()


def test_accuracy_detection_factory_replaces_the_box_predictor() -> None:
    torch = pytest.importorskip("torch")
    torchvision = pytest.importorskip("torchvision")
    from torchvision.models.detection.faster_rcnn import FastRCNNPredictor

    model, filename, digest = build_detection_model(
        torch,
        torchvision.models.detection,
        FastRCNNPredictor,
        architecture="fasterrcnn_resnet50_fpn_v2",
        class_count=2,
        pretrained=False,
        image_size=64,
    )

    assert model.roi_heads.box_predictor.cls_score.out_features == 3
    assert filename is None
    assert digest is None
    del model
    gc.collect()


@pytest.mark.parametrize(
    "architecture",
    (
        "ssdlite320_mobilenet_v3_large",
        "retinanet_resnet50_fpn_v2",
        "fcos_resnet50_fpn",
    ),
)
def test_one_stage_detection_factories_replace_the_exact_classification_head(
    architecture: str,
) -> None:
    torch = pytest.importorskip("torch")
    torchvision = pytest.importorskip("torchvision")
    from torchvision.models.detection.faster_rcnn import FastRCNNPredictor

    model, filename, digest = build_detection_model(
        torch,
        torchvision.models.detection,
        FastRCNNPredictor,
        architecture=architecture,
        class_count=2,
        pretrained=False,
        image_size=320,
    )

    classification_head = model.head.classification_head
    if architecture == "ssdlite320_mobilenet_v3_large":
        assert classification_head.num_columns == 3
        assert all(
            block[-1].out_channels % 3 == 0 for block in classification_head.module_list
        )
    else:
        assert classification_head.num_classes == 2
        assert classification_head.cls_logits.out_channels == (
            classification_head.num_anchors * 2
        )
    assert filename is None
    assert digest is None
    del model
    gc.collect()


def test_one_stage_detection_label_spaces_are_explicit_at_the_worker_boundary() -> None:
    torch = pytest.importorskip("torch")

    assert _internal_label_offset("ssdlite320_mobilenet_v3_large") == 1
    assert _internal_label_offset("fasterrcnn_resnet50_fpn_v2") == 1
    for architecture in (
        "retinanet_resnet50_fpn_v2",
        "fcos_resnet50_fpn",
    ):
        assert _internal_label_offset(architecture) == 0
        output = _externalize_detection_output(
            {
                "boxes": torch.tensor([[1.0, 2.0, 3.0, 4.0]]),
                "labels": torch.tensor([0]),
                "scores": torch.tensor([0.75]),
            },
            architecture,
        )
        assert output["labels"].tolist() == [1]
        assert output["boxes"].tolist() == [[1.0, 2.0, 3.0, 4.0]]


def test_accuracy_segmentation_factory_replaces_both_predictors() -> None:
    torch = pytest.importorskip("torch")
    torchvision = pytest.importorskip("torchvision")
    from torchvision.models.detection.faster_rcnn import FastRCNNPredictor
    from torchvision.models.detection.mask_rcnn import MaskRCNNPredictor

    model, filename, digest = build_segmentation_model(
        torch,
        torchvision.models.detection,
        FastRCNNPredictor,
        MaskRCNNPredictor,
        architecture="maskrcnn_resnet50_fpn_v2",
        class_count=2,
        pretrained=False,
        image_size=64,
    )

    assert model.roi_heads.box_predictor.cls_score.out_features == 3
    assert model.roi_heads.mask_predictor.mask_fcn_logits.out_channels == 3
    assert filename is None
    assert digest is None
    del model
    gc.collect()


@pytest.mark.parametrize(
    ("task_ref", "architecture", "factory", "head_path"),
    (
        (
            "classification.single_label.v1",
            "convnext_tiny",
            "torchvision.models.convnext_tiny",
            "classifier.2",
        ),
        (
            "classification.single_label.v1",
            "efficientnet_v2_s",
            "torchvision.models.efficientnet_v2_s",
            "classifier.1",
        ),
        (
            "classification.single_label.v1",
            "resnet50",
            "torchvision.models.resnet50",
            "fc",
        ),
        (
            "classification.single_label.v1",
            "swin_v2_t",
            "torchvision.models.swin_v2_t",
            "head",
        ),
        (
            "detection.axis_aligned_boxes.v1",
            "fasterrcnn_resnet50_fpn_v2",
            "torchvision.models.detection.fasterrcnn_resnet50_fpn_v2",
            "roi_heads.box_predictor",
        ),
        (
            "segmentation.instance_masks.v1",
            "maskrcnn_resnet50_fpn_v2",
            "torchvision.models.detection.maskrcnn_resnet50_fpn_v2",
            "roi_heads.box_predictor",
        ),
        (
            "detection.axis_aligned_boxes.v1",
            "ssdlite320_mobilenet_v3_large",
            "torchvision.models.detection.ssdlite320_mobilenet_v3_large",
            "head.classification_head.module_list[*][-1]",
        ),
        (
            "detection.axis_aligned_boxes.v1",
            "retinanet_resnet50_fpn_v2",
            "torchvision.models.detection.retinanet_resnet50_fpn_v2",
            "head.classification_head.cls_logits",
        ),
        (
            "detection.axis_aligned_boxes.v1",
            "fcos_resnet50_fpn",
            "torchvision.models.detection.fcos_resnet50_fpn",
            "head.classification_head.cls_logits",
        ),
    ),
)
def test_extended_models_have_exact_deployment_construction_contracts(
    task_ref: str,
    architecture: str,
    factory: str,
    head_path: str,
) -> None:
    contract = _model_construction_contract(
        task_ref,
        architecture=architecture,
        backend_ref="backend:torchvision",
        image_size=320,
        class_count=2,
    )

    assert contract["factory"] == factory
    assert contract["head_replacements"][0]["path"] == head_path
    assert contract["load_order"] == ("construct_replace_heads_then_load_state_dict")


@pytest.mark.parametrize(
    ("task_ref", "architecture", "factory"),
    (
        (
            "detection.axis_aligned_boxes.v1",
            "yolo11n",
            "ultralytics.nn.tasks.DetectionModel",
        ),
        (
            "detection.axis_aligned_boxes.v1",
            "rtdetr-l",
            "ultralytics.nn.tasks.RTDETRDetectionModel",
        ),
        (
            "segmentation.instance_masks.v1",
            "yolo11n-seg",
            "ultralytics.nn.tasks.SegmentationModel",
        ),
    ),
)
def test_ultralytics_models_have_safe_state_dict_construction_contracts(
    task_ref: str,
    architecture: str,
    factory: str,
) -> None:
    contract = _model_construction_contract(
        task_ref,
        architecture=architecture,
        backend_ref="backend:ultralytics",
        image_size=640,
        class_count=2,
    )

    assert contract["factory"] == factory
    assert contract["factory_kwargs"] == {
        "cfg": "checkpoint.model_yaml",
        "ch": 3,
        "nc": 2,
    }
    assert contract["head_replacements"] == []
    assert contract["load_order"] == ("construct_from_safe_yaml_then_load_state_dict")
