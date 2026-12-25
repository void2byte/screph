"""Lightweight typing contracts for the CV package."""

from typing import Any

from .methods.core.types import (
    CVDataKind,
    CVExecutionContext,
    CVExecutionMode,
    CVFrame,
    CVIssue,
    CVInputPort,
    CVMethodDescriptor,
    CVNodeFamily,
    CVOutputPort,
    CVResult,
    CVResultStatus,
)
from .payload_contracts import (
    CV_PAYLOAD_ENVELOPE_MAX_BYTES,
    CV_PAYLOAD_ENVELOPE_SCHEMA_VERSION,
    CV_PAYLOAD_MAX_DEPTH,
    CV_PAYLOAD_MAX_ITEMS,
    CV_PAYLOAD_MAX_ISSUES,
    CV_PAYLOAD_REF_PREFIX,
    CVPayloadEnvelope,
    CVPayloadIssue,
    CVPayloadState,
    CVPayloadStatus,
    is_payload_ref,
)

CVPanelLike = Any

__all__ = [
    "CVPanelLike",
    "CVDataKind",
    "CVExecutionContext",
    "CVExecutionMode",
    "CVFrame",
    "CVIssue",
    "CVInputPort",
    "CVMethodDescriptor",
    "CVNodeFamily",
    "CVOutputPort",
    "CVResult",
    "CVResultStatus",
    "CV_PAYLOAD_ENVELOPE_MAX_BYTES",
    "CV_PAYLOAD_ENVELOPE_SCHEMA_VERSION",
    "CV_PAYLOAD_MAX_DEPTH",
    "CV_PAYLOAD_MAX_ITEMS",
    "CV_PAYLOAD_MAX_ISSUES",
    "CV_PAYLOAD_REF_PREFIX",
    "CVPayloadEnvelope",
    "CVPayloadIssue",
    "CVPayloadState",
    "CVPayloadStatus",
    "is_payload_ref",
]
