"""Selector policy for areas authored specifically for a Learning handoff."""

from screen_selector.selector.application.creation_tools import (
    learning_handoff_route_from_properties,
)
from screen_selector.selector.domain.dataset_relations import dataset_binding

DATASET_RELATION_WARNING_SUPPRESSED_KEY = (
    "selection.edges.dataset_relation_warning_suppressed"
)
DEFAULT_DATASET_RELATION_WARNING_SUPPRESSED = False
DATASET_RELATION_PREFER_MODEL_KEY = "selection.edges.dataset_relation_prefer_model"
DEFAULT_DATASET_RELATION_PREFER_MODEL = False


def is_dataset_area(element: object) -> bool:
    return bool(
        learning_handoff_route_from_properties(getattr(element, "properties", None))
        or dataset_binding(element)
    )
