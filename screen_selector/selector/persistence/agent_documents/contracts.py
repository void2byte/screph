"""Agent documents: contracts."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

AGENT_DOCUMENT_SCHEMA_VERSION = "2.0.0"


AGENT_DOCUMENT_SCHEMA_URI = (
    "https://screph.local/schemas/screph-agent-document-projection-2.0.0.schema.json"
)


AGENT_DOCUMENT_MANIFEST_SCHEMA_URI = (
    "https://screph.local/schemas/screph-agent-document-archive-2.0.0.schema.json"
)


AGENT_DOCUMENT_RELATIVE_ROOT = Path("agent_documents") / "v2"


AGENT_DOCUMENT_SEMANTIC_ROLE = "agent_document_projection"


MAX_CANONICAL_BYTES = 32 * 1024 * 1024


MAX_SOURCE_DOCUMENT_BYTES = 16 * 1024 * 1024


MAX_SOURCE_DOCUMENT_COUNT = 641


MAX_TOTAL_SOURCE_DOCUMENT_BYTES = 128 * 1024 * 1024


MAX_CV_SOURCE_DOCUMENT_BYTES = 64 * 1024 * 1024


MAX_AGENT_CONTEXT_BYTES = 8 * 1024 * 1024


MAX_NESTED_ITEMS = 256


MAX_RECORDED_TRUNCATIONS = 256


MAX_RESOURCE_OWNERS = 8


_SHA256_RE = re.compile(r"^(?:sha256:)?([0-9a-fA-F]{64})$")


_ARCHIVE_OBJECT_RE = re.compile(r"^[0-9a-f]{64}\.(?:json|py|txt)$")


_MEDIA_SUFFIXES = {
    "application/json": ".json",
    "text/x-python": ".py",
    "text/plain": ".txt",
}


_PATH_KEY_PARTS = ("path", "file", "directory", "dir")


class AgentDocumentAdapterError(ValueError):
    """The experimental projection could not be built or verified."""


class AgentDocumentProjectionStaleError(AgentDocumentAdapterError):
    """The current projection belongs to another canonical revision/profile."""


@dataclass(frozen=True)
class AgentDocumentBuildResult:
    enabled: bool
    projection_root: Path | None = None
    context_path: Path | None = None
    manifest_path: Path | None = None
    projection_id: str = ""
    canonical_sha256_bytes: str = ""
    source_document_count: int = 0
    source_document_bytes: int = 0
    context_size_bytes: int = 0


@dataclass(frozen=True)
class LoadedAgentDocumentProjection:
    context_path: Path
    manifest_path: Path
    context_bytes: bytes
    manifest_bytes: bytes
    context: dict[str, Any]
    manifest: dict[str, Any]
    profile: dict[str, Any]
    archived_sources: tuple["VerifiedArchivedSource", ...]


@dataclass(frozen=True)
class VerifiedArchivedSource:
    path: Path
    data: bytes
    source_id: str
    roles: tuple[str, ...]
    sha256_bytes: str
    media_type: str
    original_refs: tuple[str, ...]
    required_for_cv_code: bool


@dataclass(frozen=True)
class _SourceDocument:
    path: Path
    original_refs: tuple[str, ...]
    roles: tuple[str, ...]
    json_role: str
    data: bytes
    payload: Any
    sha256_bytes: str
    archive_ref: str
    media_type: str = "application/json"
    required_for_cv_code: bool = False

    @property
    def source_id(self) -> str:
        return _source_identity(self.sha256_bytes, self.media_type)

    def public_payload(self) -> dict[str, Any]:
        return {
            "source_id": self.source_id,
            "roles": list(self.roles),
            "json_role": self.json_role,
            "original_ref": self.original_refs[0],
            "original_refs": list(self.original_refs),
            "archive_ref": self.archive_ref,
            "sha256_bytes": self.sha256_bytes,
            "size_bytes": len(self.data),
            "media_type": self.media_type,
            "required_for_cv_code": self.required_for_cv_code,
        }


@dataclass
class _ProjectionAudit:
    omitted_sections: dict[str, str]
    section_counts: dict[str, dict[str, int]]
    truncated_fields: list[str]
    removed_absolute_paths: int = 0
    collapsed_resource_duplicates: int = 0

    @classmethod
    def create(cls) -> "_ProjectionAudit":
        return cls(omitted_sections={}, section_counts={}, truncated_fields=[])

    def truncate(self, path: str) -> None:
        if (
            path not in self.truncated_fields
            and len(self.truncated_fields) < MAX_RECORDED_TRUNCATIONS
        ):
            self.truncated_fields.append(path)


def _source_identity(digest: str, media_type: str) -> str:
    return (
        "source_"
        + hashlib.sha256((media_type + "|" + digest).encode("utf-8")).hexdigest()[:24]
    )
