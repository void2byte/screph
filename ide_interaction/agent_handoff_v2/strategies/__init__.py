"""Current v2-only projection strategy seam."""

from .base import HandoffProjectionStrategy, ProjectionPlan, ProjectionResource
from .registry import (
    DEFAULT_PROJECTION_STRATEGY_ID,
    get_projection_strategy,
    projection_strategy_ids,
)

__all__ = [
    "DEFAULT_PROJECTION_STRATEGY_ID",
    "HandoffProjectionStrategy",
    "ProjectionPlan",
    "ProjectionResource",
    "get_projection_strategy",
    "projection_strategy_ids",
]
