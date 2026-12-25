"""Version 2 agent handoff contracts and orchestration.

This package is the only production project-handoff boundary.  It deliberately
does not read the removed v1 sidecar/variant formats.
"""

from .capabilities import AgentCapability
from .coding_scope import CodingScope
from .write_policy import WritePolicyEvaluator, WritePolicyViolation
from .verification import (
    HostVerificationExecutor,
    VerificationCommandResolver,
    VerificationResolution,
)
from .contracts import (
    AGENT_HANDOFF_SCHEMA_VERSION,
    AgentTask,
    GenerationManifest,
    GenerationPointer,
    ResourceDescriptor,
)
from .errors import AgentHandoffError
from .service import AgentHandoffPreparation, prepare_agent_handoff

__all__ = [
    "AGENT_HANDOFF_SCHEMA_VERSION",
    "AgentCapability",
    "CodingScope",
    "WritePolicyEvaluator",
    "WritePolicyViolation",
    "HostVerificationExecutor",
    "VerificationCommandResolver",
    "VerificationResolution",
    "AgentHandoffError",
    "AgentHandoffPreparation",
    "AgentTask",
    "GenerationManifest",
    "GenerationPointer",
    "ResourceDescriptor",
    "prepare_agent_handoff",
]
