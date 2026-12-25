"""Stateless execution control public API.

This package defines a small control plane. It does not own execution,
persistence, permissions, GUI automation or domain-specific operations.
"""

from .contracts import (
    CORE_CONTRACT_VERSION,
    AckStatus,
    CapabilityEffect,
    CapabilityUnavailableError,
    ContractValidationError,
    ControlAck,
    ControlCapabilityDescriptor,
    ControlCommandEnvelope,
    OutOfOrderControlEventError,
    RuntimeControlError,
    RuntimeControlEvent,
    RuntimeSessionRef,
    RuntimeStateSnapshot,
    RuntimeTargetDescriptor,
    StaleStateRevisionError,
    TargetIdentityMismatchError,
    TargetUnavailableError,
    UnsupportedCapabilityError,
    ensure_current_revision,
    require_capability,
    validate_command_route,
    validate_next_event,
)
from .ports import (
    AttachResult,
    ControlSubscription,
    RuntimeControlBackend,
    RuntimeControlClient,
    RuntimeControlObserver,
)
from .client import InProcessRuntimeControlClient

__all__ = [
    "CORE_CONTRACT_VERSION",
    "AckStatus",
    "AttachResult",
    "CapabilityEffect",
    "CapabilityUnavailableError",
    "ContractValidationError",
    "ControlAck",
    "ControlCapabilityDescriptor",
    "ControlCommandEnvelope",
    "ControlSubscription",
    "InProcessRuntimeControlClient",
    "OutOfOrderControlEventError",
    "RuntimeControlBackend",
    "RuntimeControlClient",
    "RuntimeControlError",
    "RuntimeControlEvent",
    "RuntimeControlObserver",
    "RuntimeSessionRef",
    "RuntimeStateSnapshot",
    "RuntimeTargetDescriptor",
    "StaleStateRevisionError",
    "TargetIdentityMismatchError",
    "TargetUnavailableError",
    "UnsupportedCapabilityError",
    "ensure_current_revision",
    "require_capability",
    "validate_command_route",
    "validate_next_event",
]
