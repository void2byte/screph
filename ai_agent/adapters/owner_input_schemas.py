"""Finite JSON contracts for the existing application action owners."""

from .capture_schemas import capture_input_schemas
from .cv_legacy_schemas import cv_legacy_input_schemas
from .platform_action_schemas import platform_action_input_schemas


def owner_input_schemas():
    result = {}
    for schemas in (capture_input_schemas(), cv_legacy_input_schemas(), platform_action_input_schemas()):
        overlap = result.keys() & schemas.keys()
        if overlap:
            raise ValueError(f"Duplicate owner action schemas: {sorted(overlap)}")
        result.update(schemas)
    return result
