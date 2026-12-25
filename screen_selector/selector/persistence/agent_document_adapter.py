"""Public agent document adapter API.

Implementation is divided by responsibility in :mod:`.agent_documents`.
"""

from .agent_documents.builder import (
    build_agent_document_projection,
    ensure_agent_document_projection,
)
from .agent_documents.contracts import (
    AGENT_DOCUMENT_RELATIVE_ROOT,
    AGENT_DOCUMENT_SCHEMA_VERSION,
    AGENT_DOCUMENT_SEMANTIC_ROLE,
    AgentDocumentAdapterError,
    AgentDocumentBuildResult,
    LoadedAgentDocumentProjection,
    VerifiedArchivedSource,
)
from .agent_documents.reader import load_agent_document_projection

__all__ = [
    "AGENT_DOCUMENT_RELATIVE_ROOT",
    "AGENT_DOCUMENT_SCHEMA_VERSION",
    "AGENT_DOCUMENT_SEMANTIC_ROLE",
    "AgentDocumentAdapterError",
    "AgentDocumentBuildResult",
    "LoadedAgentDocumentProjection",
    "VerifiedArchivedSource",
    "build_agent_document_projection",
    "ensure_agent_document_projection",
    "load_agent_document_projection",
]
