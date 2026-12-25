"""Compatibility import surface for the Plan 38B payload contracts.

The canonical implementation lives in :mod:`payload_contracts`; this module
does not define a second payload authority.
"""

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

__all__ = [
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
