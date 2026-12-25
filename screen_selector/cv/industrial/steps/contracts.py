from __future__ import annotations

from ...methods.core.contracts import (
    CVParameterCondition,
    CVSpatialCapability,
    CVSpatialInputRequirement,
)


WORLD_UNITS_WHEN_MM = (
    CVSpatialInputRequirement(
        key="world_units",
        any_of=(
            CVSpatialCapability.WORLD_SCALE,
            CVSpatialCapability.WORLD_TRANSFORM,
        ),
        when=(
            CVParameterCondition(
                key="units",
                accepted_values=("mm",),
                default="px",
            ),
        ),
        description=(
            "Millimeter output requires a verified scale or world transform."
        ),
    ),
)

WORLD_UNITS_REQUIRED = (
    CVSpatialInputRequirement(
        key="world_units",
        any_of=(
            CVSpatialCapability.WORLD_SCALE,
            CVSpatialCapability.WORLD_TRANSFORM,
        ),
        description=(
            "This operation requires a verified scale or world transform."
        ),
    ),
)

WORLD_TRANSFORM_WHEN_WORLD_MM = (
    CVSpatialInputRequirement(
        key="world_transform",
        any_of=(CVSpatialCapability.WORLD_TRANSFORM,),
        when=(
            CVParameterCondition(
                key="space",
                accepted_values=("world_mm",),
                default="current_px",
            ),
        ),
        description=(
            "World-space geometry requires a verified world transform."
        ),
    ),
)
