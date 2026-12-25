"""Canvas annotation snapshot, separate from a dataset-level model relation."""

from collections.abc import Mapping

from .dataset_relations import dataset_binding

DATASET_ANNOTATION_KEY = "learning_annotation"
DATASET_ANNOTATION_FORMAT = "screph.canvas-dataset-annotation.v1"


def validate_dataset_annotation(value: object, *, dataset_id: str) -> dict:
    if not isinstance(value, Mapping) or set(value) != {
        "format",
        "dataset_id",
        "class_id",
        "class_name",
    }:
        raise ValueError("Canvas dataset annotation requires an exact class identity")
    if value["format"] != DATASET_ANNOTATION_FORMAT:
        raise ValueError("Unsupported Canvas dataset annotation format")
    for key in ("dataset_id", "class_id", "class_name"):
        if not isinstance(value[key], str) or not value[key].strip():
            raise ValueError(f"Canvas dataset annotation {key} must be nonempty text")
    if value["dataset_id"] != dataset_id:
        raise ValueError("Canvas annotation belongs to another dataset")
    return dict(value)


def dataset_annotation(element: object) -> dict | None:
    properties = getattr(element, "properties", {})
    if not isinstance(properties, Mapping) or DATASET_ANNOTATION_KEY not in properties:
        return None
    binding = dataset_binding(element)
    if binding is None:
        raise ValueError("Canvas dataset annotation requires a dataset binding")
    return validate_dataset_annotation(
        properties[DATASET_ANNOTATION_KEY], dataset_id=binding["dataset_id"]
    )
