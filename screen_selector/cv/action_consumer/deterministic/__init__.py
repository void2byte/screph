"""Deterministic candidate generation for action CV bundles."""

from .runner import (
    ActionDeterministicCandidateRunner,
    ActionDeterministicConfig,
    ActionDeterministicRunResult,
)
from .roi import ActionRoiConfig, build_click_roi

__all__ = [
    "ActionDeterministicCandidateRunner",
    "ActionDeterministicConfig",
    "ActionDeterministicRunResult",
    "ActionRoiConfig",
    "build_click_roi",
]
