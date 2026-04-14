"""Lightweight typing contracts for the CV package."""

from typing import Any

from .methods.core.types import (
    CVDataKind,
    CVExecutionContext,
    CVExecutionMode,
    CVFrame,
    CVInputPort,
    CVMethodDescriptor,
    CVNodeFamily,
    CVOutputPort,
    CVResult,
)

CVPanelLike = Any

__all__ = [
    "CVPanelLike",
    "CVDataKind",
    "CVExecutionContext",
    "CVExecutionMode",
    "CVFrame",
    "CVInputPort",
    "CVMethodDescriptor",
    "CVNodeFamily",
    "CVOutputPort",
    "CVResult",
]
