"""Qualified trainable-model catalog shared by GUI, workers, and contracts."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

CLASSIFICATION_TASK_REF = "classification.single_label.v1"
DETECTION_TASK_REF = "detection.axis_aligned_boxes.v1"
INSTANCE_SEGMENTATION_TASK_REF = "segmentation.instance_masks.v1"

TORCHVISION_BACKEND_REF = "backend:torchvision"
ULTRALYTICS_BACKEND_REF = "backend:ultralytics"

COMPACT_GROUP = "compact"
BALANCED_GROUP = "balanced"
ACCURACY_GROUP = "accuracy"
REALTIME_GROUP = "realtime"


class TrainingModelQualification(str, Enum):
    """Source maturity without making packaged-product claims."""

    SOURCE_VERIFIED = "source_verified"
    PACKAGED_VERIFIED = "packaged_verified"
    PREVIEW = "preview"


@dataclass(frozen=True, slots=True)
class TrainingModelGroupDefinition:
    group_id: str
    display_name: str
    summary: str
    tradeoff: str


@dataclass(frozen=True, slots=True)
class TrainingModelDefinition:
    architecture: str
    task_ref: str
    group_id: str
    display_name: str
    provider: str
    summary: str
    best_for: str
    limitation: str
    reference_metric: str
    extended: bool = False
    recommended: bool = False
    backend_ref: str = TORCHVISION_BACKEND_REF
    requires_pretrained: bool = False
    fixed_image_size: int | None = None
    minimum_image_size: int = 64
    qualification: TrainingModelQualification = TrainingModelQualification.PREVIEW
    qualification_evidence_ref: str = ""

    def __post_init__(self) -> None:
        if not 64 <= self.minimum_image_size <= 1024:
            raise ValueError("minimum_image_size must be in 64..1024")
        if self.fixed_image_size is not None and not (
            self.minimum_image_size <= self.fixed_image_size <= 1024
        ):
            raise ValueError(
                "fixed_image_size must satisfy the model image-size limits"
            )
        if not isinstance(self.qualification, TrainingModelQualification):
            raise TypeError("qualification must be TrainingModelQualification")
        if not self.qualification_evidence_ref.strip():
            raise ValueError("qualification_evidence_ref is required")

    @property
    def model_ref(self) -> str:
        provider_token = self.provider.lower().replace("_", "-")
        architecture_token = self.architecture.lower().replace("_", "-")
        return f"model:{provider_token}-{architecture_token}"


@dataclass(frozen=True, slots=True)
class TrainingBackendDefinition:
    backend_ref: str
    provider: str
    display_name: str
    runtime_distribution: str
    architecture_license: str
    architecture_license_url: str
    backend_license: str
    backend_license_url: str
    trained_output_terms: str


def _source_verified_torchvision_model(*args, **kwargs) -> TrainingModelDefinition:
    """Make source qualification an explicit catalog-authoring decision."""

    backend_ref = kwargs.pop("backend_ref", TORCHVISION_BACKEND_REF)
    if backend_ref != TORCHVISION_BACKEND_REF:
        raise ValueError("TorchVision qualification helper received another backend")
    return TrainingModelDefinition(
        *args,
        backend_ref=backend_ref,
        qualification=TrainingModelQualification.SOURCE_VERIFIED,
        qualification_evidence_ref="tests/test_training_model_factories.py",
        **kwargs,
    )


def _source_verified_ultralytics_model(*args, **kwargs) -> TrainingModelDefinition:
    """Make source qualification an explicit catalog-authoring decision."""

    backend_ref = kwargs.pop("backend_ref", ULTRALYTICS_BACKEND_REF)
    if backend_ref != ULTRALYTICS_BACKEND_REF:
        raise ValueError("Ultralytics qualification helper received another backend")
    return TrainingModelDefinition(
        *args,
        backend_ref=backend_ref,
        qualification=TrainingModelQualification.SOURCE_VERIFIED,
        qualification_evidence_ref="tests/test_training_models_managed_runtime.py",
        **kwargs,
    )


TRAINING_BACKEND_DEFINITIONS = (
    TrainingBackendDefinition(
        backend_ref=TORCHVISION_BACKEND_REF,
        provider="torchvision",
        display_name="TorchVision",
        runtime_distribution="torchvision",
        architecture_license="BSD-3-Clause",
        architecture_license_url="https://github.com/pytorch/vision/blob/main/LICENSE",
        backend_license="BSD-3-Clause",
        backend_license_url="https://github.com/pytorch/vision/blob/main/LICENSE",
        trained_output_terms=(
            "project-owned output; review dataset obligations separately"
        ),
    ),
    TrainingBackendDefinition(
        backend_ref=ULTRALYTICS_BACKEND_REF,
        provider="ultralytics",
        display_name="Ultralytics",
        runtime_distribution="ultralytics",
        architecture_license="AGPL-3.0-only",
        architecture_license_url=(
            "https://github.com/ultralytics/ultralytics/blob/v8.3.181/LICENSE"
        ),
        backend_license="AGPL-3.0-only",
        backend_license_url=(
            "https://github.com/ultralytics/ultralytics/blob/v8.3.181/LICENSE"
        ),
        trained_output_terms=(
            "AGPL-3.0-only in the public edition; review dataset obligations "
            "separately"
        ),
    ),
)


TRAINING_MODEL_GROUPS = (
    TrainingModelGroupDefinition(
        COMPACT_GROUP,
        "Компактные и быстрые",
        "Модели для быстрых итераций, CPU и ограниченной видеопамяти.",
        "Обучаются и запускаются быстрее, но могут хуже различать мелкие или похожие объекты.",
    ),
    TrainingModelGroupDefinition(
        BALANCED_GROUP,
        "Универсальные",
        "Основной выбор для большинства задач без заранее известного узкого ограничения.",
        "Требуют больше ресурсов, чем компактные модели, зато обычно дают более устойчивое качество.",
    ),
    TrainingModelGroupDefinition(
        ACCURACY_GROUP,
        "Повышенная точность",
        "Более тяжёлые модели для задач, где качество важнее времени обучения и размера.",
        "Желательна CUDA; обучение, проверка и последующий запуск занимают больше памяти и времени.",
    ),
    TrainingModelGroupDefinition(
        REALTIME_GROUP,
        "В реальном времени",
        "Модели YOLO для быстрого обнаружения объектов или выделения их масок в реальном времени.",
        "Быстрее тяжёлых двухстадийных моделей, но требуют отдельной оценки мелких и сильно перекрывающихся объектов.",
    ),
)


TRAINING_MODEL_DEFINITIONS = (
    _source_verified_torchvision_model(
        "mobilenet_v3_small",
        CLASSIFICATION_TASK_REF,
        COMPACT_GROUP,
        "MobileNetV3 Small",
        "torchvision",
        "Лёгкий современный классификатор и быстрый старт для дообучения.",
        "Первый запуск, CPU, небольшие датасеты и частые эксперименты.",
        "Может уступать более крупным моделям на мелких деталях и похожих классах.",
        "ImageNet-1K top-1: 67,668%",
        recommended=True,
    ),
    _source_verified_torchvision_model(
        "efficientnet_b0",
        CLASSIFICATION_TASK_REF,
        BALANCED_GROUP,
        "EfficientNet-B0",
        "torchvision",
        "Компактный классификатор с хорошим соотношением скорости и качества.",
        "Обычная классификация, когда MobileNet уже недостаточно точен.",
        "Медленнее MobileNetV3; выигрыш зависит от объёма и качества разметки.",
        "ImageNet-1K top-1: 77,692%",
    ),
    _source_verified_torchvision_model(
        "convnext_tiny",
        CLASSIFICATION_TASK_REF,
        BALANCED_GROUP,
        "ConvNeXt Tiny",
        "torchvision",
        "Современный универсальный классификатор с сильными официальными весами.",
        "Качественное дообучение на GPU без перехода к очень крупным моделям.",
        "Существенно тяжелее компактных моделей и менее удобен для CPU-инференса.",
        "ImageNet-1K top-1: 82,520%",
    ),
    _source_verified_torchvision_model(
        "efficientnet_v2_s",
        CLASSIFICATION_TASK_REF,
        ACCURACY_GROUP,
        "EfficientNetV2-S",
        "torchvision",
        "Классификатор повышенной точности с эффективным обучением на GPU.",
        "Финальные качественные варианты классификации при достаточной видеопамяти.",
        "Официальные веса рассчитаны на крупный вход; обучение и инференс дороже.",
        "ImageNet-1K top-1: 84,228%",
    ),
    _source_verified_torchvision_model(
        "resnet50",
        CLASSIFICATION_TASK_REF,
        ACCURACY_GROUP,
        "ResNet-50 V2",
        "torchvision",
        "Проверенная глубокая базовая архитектура с весами ImageNet V2.",
        "Сравнимый отраслевой baseline и проекты, где важна узнаваемая архитектура.",
        "Обычно тяжелее новых моделей с сопоставимым качеством.",
        "ImageNet-1K top-1: 80,858%",
        extended=True,
    ),
    _source_verified_torchvision_model(
        "resnet18",
        CLASSIFICATION_TASK_REF,
        COMPACT_GROUP,
        "ResNet-18",
        "torchvision",
        "Простой и хорошо изученный компактный baseline.",
        "Диагностика pipeline, воспроизводимые сравнения и очень малые задачи.",
        "Качество часто ниже MobileNetV3 и EfficientNet при близкой стоимости.",
        "ImageNet-1K top-1: 69,758%",
        extended=True,
    ),
    _source_verified_torchvision_model(
        "swin_v2_t",
        CLASSIFICATION_TASK_REF,
        ACCURACY_GROUP,
        "Swin V2 Tiny",
        "torchvision",
        "Компактный vision transformer с оконным вниманием и сильными официальными весами.",
        "Задачи, где полезна transformer-архитектура и доступно обучение на GPU.",
        "Тяжелее компактных CNN и не гарантирует выигрыш относительно ConvNeXt на конкретном датасете.",
        "ImageNet-1K top-1: 82,072%",
        extended=True,
    ),
    _source_verified_torchvision_model(
        "fasterrcnn_mobilenet_v3_large_320_fpn",
        DETECTION_TASK_REF,
        COMPACT_GROUP,
        "Faster R-CNN MobileNetV3 320 FPN",
        "torchvision",
        "Компактный детектор объектов с входом 320 пикселей.",
        "Быстрые эксперименты, крупные объекты и ограниченные ресурсы.",
        "Мелкие объекты и сложные сцены распознаёт хуже тяжёлого ResNet-50 V2.",
        "COCO val2017 box mAP: 22,8",
        recommended=True,
    ),
    _source_verified_torchvision_model(
        "fasterrcnn_resnet50_fpn_v2",
        DETECTION_TASK_REF,
        ACCURACY_GROUP,
        "Faster R-CNN ResNet-50 FPN V2",
        "torchvision",
        "Точный двухстадийный детектор на ResNet-50 FPN V2.",
        "Финальное обнаружение мелких и перекрывающихся объектов на GPU.",
        "Большие веса, медленное обучение и высокая стоимость инференса.",
        "COCO val2017 box mAP: 46,7",
        extended=True,
    ),
    _source_verified_torchvision_model(
        "ssdlite320_mobilenet_v3_large",
        DETECTION_TASK_REF,
        COMPACT_GROUP,
        "SSDLite320 MobileNetV3 Large",
        "torchvision",
        "Очень лёгкий однопроходный детектор для CPU и ограниченных устройств.",
        "Минимальный размер модели и быстрый инференс при крупных хорошо различимых объектах.",
        "Референсная точность ниже более тяжёлых детекторов, особенно на мелких объектах.",
        "COCO val2017 box mAP: 21,3",
        fixed_image_size=320,
    ),
    _source_verified_torchvision_model(
        "retinanet_resnet50_fpn_v2",
        DETECTION_TASK_REF,
        BALANCED_GROUP,
        "RetinaNet ResNet-50 FPN V2",
        "torchvision",
        "Качественный однопроходный детектор с focal loss и ResNet-50 FPN V2.",
        "Баланс качества и простой TorchVision-поставки без отдельного backend.",
        "Тяжелее real-time моделей и требует больше памяти, чем мобильные варианты.",
        "COCO val2017 box mAP: 41,5",
        extended=True,
    ),
    _source_verified_torchvision_model(
        "fcos_resnet50_fpn",
        DETECTION_TASK_REF,
        BALANCED_GROUP,
        "FCOS ResNet-50 FPN",
        "torchvision",
        "Anchor-free детектор без заранее заданного набора anchor-box.",
        "Сцены с разнообразными формами и как независимый одностадийный baseline.",
        "Тяжёлый ResNet-50 backbone; практическое преимущество нужно подтверждать на своих данных.",
        "COCO val2017 box mAP: 39,2",
        extended=True,
    ),
    _source_verified_ultralytics_model(
        "yolo11n",
        DETECTION_TASK_REF,
        REALTIME_GROUP,
        "YOLO11n",
        "ultralytics",
        "Самый компактный YOLO11 для быстрых итераций и real-time инференса.",
        "Первое дообучение однопроходного детектора и устройства с ограниченными ресурсами.",
        "Ниже запас точности на мелких и перекрывающихся объектах, чем у более крупных вариантов.",
        "COCO val2017 box mAP50-95: 39,5",
        backend_ref=ULTRALYTICS_BACKEND_REF,
        requires_pretrained=True,
    ),
    _source_verified_ultralytics_model(
        "yolo11s",
        DETECTION_TASK_REF,
        REALTIME_GROUP,
        "YOLO11s",
        "ultralytics",
        "Сбалансированный YOLO11 с более высокой точностью при умеренной стоимости.",
        "Основной real-time детектор, когда YOLO11n уже недостаточно точен.",
        "Требует больше памяти и времени обучения, особенно на CPU.",
        "COCO val2017 box mAP50-95: 47,0",
        backend_ref=ULTRALYTICS_BACKEND_REF,
        requires_pretrained=True,
    ),
    _source_verified_ultralytics_model(
        "yolo11m",
        DETECTION_TASK_REF,
        REALTIME_GROUP,
        "YOLO11m",
        "ultralytics",
        "YOLO11 повышенной точности для GPU и более сложных сцен.",
        "Финальное дообучение real-time детектора при достаточной видеопамяти.",
        "Существенно тяжелее YOLO11n/s и не предназначен для обычного CPU-обучения.",
        "COCO val2017 box mAP50-95: 51,5",
        extended=True,
        backend_ref=ULTRALYTICS_BACKEND_REF,
        requires_pretrained=True,
    ),
    _source_verified_ultralytics_model(
        "rtdetr-l",
        DETECTION_TASK_REF,
        ACCURACY_GROUP,
        "RT-DETR-L",
        "ultralytics",
        "Transformer-детектор повышенной точности с фиксированным набором object queries.",
        "GPU-обучение и сложные сцены, где качество важнее размера и задержки.",
        "Очень тяжёлый для CPU; использует отдельную от YOLO схему preprocessing и postprocessing.",
        "COCO val2017 box mAP50-95: 53,0",
        extended=True,
        backend_ref=ULTRALYTICS_BACKEND_REF,
        requires_pretrained=True,
        minimum_image_size=128,
    ),
    _source_verified_torchvision_model(
        "maskrcnn_resnet50_fpn",
        INSTANCE_SEGMENTATION_TASK_REF,
        BALANCED_GROUP,
        "Mask R-CNN ResNet-50 FPN",
        "torchvision",
        "Универсальная instance-сегментация объектов с масками и рамками.",
        "Основной проверенный вариант сегментации общего назначения.",
        "Требовательна к памяти и заметно медленнее классификаторов.",
        "COCO val2017 box/mask mAP: 37,9 / 34,6",
        recommended=True,
    ),
    _source_verified_torchvision_model(
        "maskrcnn_resnet50_fpn_v2",
        INSTANCE_SEGMENTATION_TASK_REF,
        ACCURACY_GROUP,
        "Mask R-CNN ResNet-50 FPN V2",
        "torchvision",
        "Улучшенная конфигурация Mask R-CNN для более точных масок.",
        "Финальная сегментация сложных контуров при доступной CUDA.",
        "Самая тяжёлая модель текущего каталога; CPU подходит лишь для проверки.",
        "COCO val2017 box/mask mAP: 47,4 / 41,8",
        extended=True,
    ),
    _source_verified_ultralytics_model(
        "yolo11n-seg",
        INSTANCE_SEGMENTATION_TASK_REF,
        REALTIME_GROUP,
        "YOLO11n Seg",
        "ultralytics",
        "Компактная real-time instance-сегментация для быстрых итераций.",
        "Первое дообучение масок YOLO и последующий быстрый инференс.",
        "Полигонная обучающая материализация приближает сложные растровые маски.",
        "COCO val2017 mask mAP50-95: 32,0",
        backend_ref=ULTRALYTICS_BACKEND_REF,
        requires_pretrained=True,
    ),
    _source_verified_ultralytics_model(
        "yolo11s-seg",
        INSTANCE_SEGMENTATION_TASK_REF,
        REALTIME_GROUP,
        "YOLO11s Seg",
        "ultralytics",
        "Сбалансированная YOLO11 instance-сегментация с более точными масками.",
        "Основной real-time сегментатор при доступной GPU.",
        "Требует больше памяти и всё ещё обучается на полигонном представлении масок.",
        "COCO val2017 mask mAP50-95: 37,8",
        backend_ref=ULTRALYTICS_BACKEND_REF,
        requires_pretrained=True,
    ),
)

_MODEL_BY_TASK_AND_ARCHITECTURE = {
    (item.task_ref, item.architecture): item for item in TRAINING_MODEL_DEFINITIONS
}
_GROUP_BY_ID = {item.group_id: item for item in TRAINING_MODEL_GROUPS}
_BACKEND_BY_REF = {item.backend_ref: item for item in TRAINING_BACKEND_DEFINITIONS}


def training_model_group(group_id: str) -> TrainingModelGroupDefinition:
    try:
        return _GROUP_BY_ID[str(group_id)]
    except KeyError as exc:
        raise ValueError(f"Unsupported training model group: {group_id!r}") from exc


def training_model_definition(
    task_ref: str, architecture: str
) -> TrainingModelDefinition:
    key = (str(task_ref), str(architecture))
    try:
        return _MODEL_BY_TASK_AND_ARCHITECTURE[key]
    except KeyError as exc:
        raise ValueError(
            f"Unsupported training model: task={key[0]!r}, architecture={key[1]!r}"
        ) from exc


def training_backend_definition(backend_ref: str) -> TrainingBackendDefinition:
    try:
        return _BACKEND_BY_REF[str(backend_ref)]
    except KeyError as exc:
        raise ValueError(f"Unsupported training backend: {backend_ref!r}") from exc


def training_backend_for_model(
    task_ref: str,
    architecture: str,
) -> TrainingBackendDefinition:
    model = training_model_definition(task_ref, architecture)
    return training_backend_definition(model.backend_ref)


def training_models_for_task(task_ref: str) -> tuple[TrainingModelDefinition, ...]:
    normalized = str(task_ref)
    return tuple(
        item for item in TRAINING_MODEL_DEFINITIONS if item.task_ref == normalized
    )


def supported_model_architectures(task_ref: str) -> tuple[str, ...]:
    return tuple(item.architecture for item in training_models_for_task(task_ref))


def validate_training_model_image_size(
    task_ref: str,
    architecture: str,
    image_size: int,
) -> int:
    model = training_model_definition(task_ref, architecture)
    if type(image_size) is not int or not 64 <= image_size <= 1024:
        raise ValueError("image_size must be an integer in 64..1024")
    if image_size < model.minimum_image_size:
        raise ValueError(
            f"{model.display_name} requires image_size >= "
            f"{model.minimum_image_size}"
        )
    if model.fixed_image_size is not None and image_size != model.fixed_image_size:
        raise ValueError(
            f"{model.display_name} requires image_size={model.fixed_image_size}"
        )
    return image_size


def recommended_model_for_task(task_ref: str) -> TrainingModelDefinition:
    models = training_models_for_task(task_ref)
    for item in models:
        if item.recommended:
            return item
    raise ValueError(f"No recommended model for task: {task_ref!r}")


__all__ = [
    "ACCURACY_GROUP",
    "BALANCED_GROUP",
    "CLASSIFICATION_TASK_REF",
    "COMPACT_GROUP",
    "DETECTION_TASK_REF",
    "INSTANCE_SEGMENTATION_TASK_REF",
    "REALTIME_GROUP",
    "TORCHVISION_BACKEND_REF",
    "TRAINING_BACKEND_DEFINITIONS",
    "TRAINING_MODEL_DEFINITIONS",
    "TRAINING_MODEL_GROUPS",
    "TrainingModelDefinition",
    "TrainingModelGroupDefinition",
    "TrainingModelQualification",
    "TrainingBackendDefinition",
    "ULTRALYTICS_BACKEND_REF",
    "recommended_model_for_task",
    "supported_model_architectures",
    "training_model_definition",
    "training_backend_definition",
    "training_backend_for_model",
    "training_model_group",
    "training_models_for_task",
    "validate_training_model_image_size",
]
