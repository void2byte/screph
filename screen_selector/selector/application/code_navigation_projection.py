"""Qt-free object classification shared by Selector navigation projections."""

from __future__ import annotations

from collections.abc import Mapping

from screen_selector.selector.application.creation_tools import (
    learning_handoff_route_from_properties,
)
from screen_selector.selector.domain.dataset_relations import (
    DATASET_BINDING_KEY,
    validate_dataset_binding,
)


def object_value(value: object, name: str, default=None):
    if isinstance(value, Mapping):
        return value.get(name, default)
    return getattr(value, name, default)


def object_properties(value: object) -> Mapping:
    properties = object_value(value, "properties", {})
    return properties if isinstance(properties, Mapping) else {}


def dataset_binding_value(value: object) -> dict | None:
    properties = object_properties(value)
    if DATASET_BINDING_KEY not in properties:
        return None
    return validate_dataset_binding(properties[DATASET_BINDING_KEY])


def is_dataset_area_value(value: object) -> bool:
    return bool(
        learning_handoff_route_from_properties(object_properties(value))
        or dataset_binding_value(value)
    )


def dataset_key_value(value: object) -> str:
    binding = dataset_binding_value(value)
    return binding["dataset_id"] if binding else "pending:"


__all__ = [
    "dataset_binding_value",
    "dataset_key_value",
    "is_dataset_area_value",
    "object_properties",
    "object_value",
]
