"""Agent documents: reader."""

from __future__ import annotations

from pathlib import Path
from typing import Mapping

from .contracts import (
    _MEDIA_SUFFIXES,
    _SHA256_RE,
    AGENT_DOCUMENT_RELATIVE_ROOT,
    AGENT_DOCUMENT_SCHEMA_URI,
    AGENT_DOCUMENT_SCHEMA_VERSION,
    MAX_AGENT_CONTEXT_BYTES,
    MAX_CANONICAL_BYTES,
    MAX_CV_SOURCE_DOCUMENT_BYTES,
    MAX_SOURCE_DOCUMENT_BYTES,
    MAX_SOURCE_DOCUMENT_COUNT,
    MAX_TOTAL_SOURCE_DOCUMENT_BYTES,
    AgentDocumentAdapterError,
    AgentDocumentProjectionStaleError,
    LoadedAgentDocumentProjection,
    VerifiedArchivedSource,
    _source_identity,
)
from .identity import _projection_identity
from .io import (
    _artifact_root,
    _decode_json_object,
    _digest,
    _json_bytes,
    _read_bounded_regular,
    _require_manifest_identity,
    _resolve_project_ref,
    _safe_subdirectory,
)
from .profile import _embedded_profile, _requires_cv_code
from .sources import _collect_source_documents


def load_agent_document_projection(
    canonical_project_path: str | Path,
) -> LoadedAgentDocumentProjection:
    """Load and independently verify the current projection and its archive."""

    canonical_path = Path(canonical_project_path).resolve(strict=True)
    canonical_bytes = _read_bounded_regular(
        canonical_path,
        limit=MAX_CANONICAL_BYTES,
        label="canonical project",
    )
    canonical_payload = _decode_json_object(
        canonical_bytes,
        label="canonical project",
    )
    profile = _embedded_profile(canonical_payload)
    if not bool(profile["enabled"]) and not _requires_cv_code(canonical_payload):
        raise AgentDocumentProjectionStaleError(
            "agent document simplification is disabled in the saved profile"
        )
    artifact_root = _artifact_root(
        canonical_path,
        canonical_payload,
        create=False,
    )
    projection_root = _safe_subdirectory(
        artifact_root,
        AGENT_DOCUMENT_RELATIVE_ROOT.parts,
        create=False,
    )
    pointer_path = projection_root / "current.json"
    pointer = _decode_json_object(
        _read_bounded_regular(
            pointer_path,
            limit=64 * 1024,
            label="agent document generation pointer",
        ),
        label="agent document generation pointer",
    )
    projection_id = str(pointer.get("projection_id") or "")
    if (
        not projection_id.startswith("projection_")
        or Path(projection_id).name != projection_id
    ):
        raise AgentDocumentAdapterError("agent document generation pointer is invalid")
    current_root = _safe_subdirectory(
        projection_root,
        ("generations", projection_id),
        create=False,
    )
    manifest_path = current_root / "manifest.json"
    if not manifest_path.exists() and not manifest_path.is_symlink():
        raise FileNotFoundError("agent document projection is not published")
    manifest_bytes = _read_bounded_regular(
        manifest_path,
        limit=2 * 1024 * 1024,
        label="agent document manifest",
    )
    manifest = _decode_json_object(
        manifest_bytes,
        label="agent document manifest",
    )
    if pointer.get("manifest_sha256_bytes") != _digest(manifest_bytes):
        raise AgentDocumentAdapterError(
            "agent document generation pointer digest mismatch"
        )
    _require_manifest_identity(manifest)
    canonical_digest = _digest(canonical_bytes)
    if manifest.get("canonical_sha256_bytes") != canonical_digest:
        raise AgentDocumentProjectionStaleError(
            "agent document projection belongs to another canonical revision"
        )
    expected_profile_digest = _digest(_json_bytes(profile, pretty=False))
    if manifest.get("profile_sha256_bytes") != expected_profile_digest:
        raise AgentDocumentProjectionStaleError(
            "agent document projection belongs to another simplification profile"
        )
    current_sources, unavailable = _collect_source_documents(
        canonical_path=canonical_path,
        canonical_payload=canonical_payload,
        canonical_bytes=canonical_bytes,
        artifact_root=artifact_root,
        projection_root=projection_root,
        archive_referenced_json=bool(profile["archive_referenced_json"]),
    )
    expected_projection_id = _projection_identity(
        canonical_digest, expected_profile_digest, current_sources, unavailable
    )
    if manifest.get("projection_id") != expected_projection_id:
        raise AgentDocumentProjectionStaleError(
            "agent document projection belongs to another dependency revision or generator"
        )
    if manifest.get("source_documents") != [
        item.public_payload() for item in current_sources
    ]:
        raise AgentDocumentAdapterError(
            "Source document inventory does not match the current inputs"
        )

    context_descriptor = manifest.get("agent_context")
    if not isinstance(context_descriptor, Mapping):
        raise AgentDocumentAdapterError(
            "agent document manifest has no agent_context descriptor"
        )
    context_path = _resolve_project_ref(
        canonical_path.parent,
        context_descriptor.get("ref"),
        label="agent context",
    )
    if not context_path.is_relative_to(projection_root):
        raise AgentDocumentAdapterError("agent context ref escapes the projection root")
    expected_context_size = context_descriptor.get("size_bytes")
    if not isinstance(expected_context_size, int) or expected_context_size < 0:
        raise AgentDocumentAdapterError("agent context size is invalid")
    context_bytes = _read_bounded_regular(
        context_path,
        limit=MAX_AGENT_CONTEXT_BYTES,
        expected_size=expected_context_size,
        label="agent context",
    )
    if _digest(context_bytes) != context_descriptor.get("sha256_bytes"):
        raise AgentDocumentAdapterError("agent context digest mismatch")
    context = _decode_json_object(context_bytes, label="agent context")
    if (
        context.get("$schema") != AGENT_DOCUMENT_SCHEMA_URI
        or context.get("json_role") != "agent_document_projection"
        or context.get("schema_version") != AGENT_DOCUMENT_SCHEMA_VERSION
        or context.get("projection_id") != manifest.get("projection_id")
        or context.get("canonical_sha256_bytes") != canonical_digest
    ):
        raise AgentDocumentAdapterError("agent context identity is invalid")

    sources = manifest.get("source_documents")
    if not isinstance(sources, list) or not sources:
        raise AgentDocumentAdapterError("source document archive is empty")
    if len(sources) > MAX_SOURCE_DOCUMENT_COUNT:
        raise AgentDocumentAdapterError("source document archive is oversized")
    total = 0
    canonical_verified = False
    archived_sources: list[VerifiedArchivedSource] = []
    try:
        archive_root = _safe_subdirectory(
            projection_root,
            ("archive", "sha256"),
            create=False,
        )
    except FileNotFoundError as exc:
        raise AgentDocumentAdapterError("source archive is unavailable") from exc
    for item in sources:
        if not isinstance(item, Mapping):
            raise AgentDocumentAdapterError("source document descriptor is invalid")
        roles = item.get("roles")
        if not isinstance(roles, list) or not all(
            isinstance(role, str) and role for role in roles
        ):
            raise AgentDocumentAdapterError("archived source roles are invalid")
        digest_match = _SHA256_RE.fullmatch(str(item.get("sha256_bytes") or "").strip())
        if digest_match is None:
            raise AgentDocumentAdapterError("archived source digest is invalid")
        digest_hex = digest_match.group(1).lower()
        try:
            shard = _safe_subdirectory(
                archive_root,
                (digest_hex[:2],),
                create=False,
            )
        except FileNotFoundError as exc:
            raise AgentDocumentAdapterError(
                "content-addressed source archive shard is unavailable"
            ) from exc
        archive_path = _resolve_project_ref(
            canonical_path.parent,
            item.get("archive_ref"),
            label="archived source document",
        )
        media_type = item.get("media_type")
        if media_type not in _MEDIA_SUFFIXES:
            raise AgentDocumentAdapterError("Unsupported archived source media type")
        expected_archive_path = shard / (digest_hex + _MEDIA_SUFFIXES[media_type])
        if expected_archive_path.is_symlink():
            raise AgentDocumentAdapterError(
                "archived source object must not be a symlink"
            )
        try:
            expected_archive_resolved = expected_archive_path.resolve(strict=True)
        except OSError as exc:
            raise AgentDocumentAdapterError(
                "content-addressed source archive object is unavailable"
            ) from exc
        if archive_path != expected_archive_resolved:
            raise AgentDocumentAdapterError(
                "source archive ref is not content-addressed"
            )
        size = item.get("size_bytes")
        if not isinstance(size, int) or size < 0:
            raise AgentDocumentAdapterError("source document size is invalid")
        total += size
        if total > MAX_TOTAL_SOURCE_DOCUMENT_BYTES:
            raise AgentDocumentAdapterError(
                "source document archive exceeds the total byte limit"
            )
        data = _read_bounded_regular(
            archive_path,
            limit=(
                MAX_CANONICAL_BYTES
                if "canonical_project" in roles
                else (
                    MAX_CV_SOURCE_DOCUMENT_BYTES
                    if item["required_for_cv_code"]
                    else MAX_SOURCE_DOCUMENT_BYTES
                )
            ),
            expected_size=size,
            label="archived source document",
        )
        if _digest(data) != item.get("sha256_bytes"):
            raise AgentDocumentAdapterError("archived source digest mismatch")
        source_id = str(item.get("source_id") or "").strip()
        if source_id != _source_identity(item["sha256_bytes"], media_type):
            raise AgentDocumentAdapterError("archived source id is invalid")
        archived_sources.append(
            VerifiedArchivedSource(
                path=archive_path,
                data=data,
                source_id=source_id,
                roles=tuple(roles),
                sha256_bytes=str(item.get("sha256_bytes") or ""),
                media_type=media_type,
                original_refs=tuple(item["original_refs"]),
                required_for_cv_code=item["required_for_cv_code"],
            )
        )
        if "canonical_project" in roles and data == canonical_bytes:
            canonical_verified = True
    if not canonical_verified:
        raise AgentDocumentAdapterError(
            "archive does not contain the exact current canonical document"
        )
    return LoadedAgentDocumentProjection(
        context_path=context_path,
        manifest_path=manifest_path,
        context_bytes=context_bytes,
        manifest_bytes=manifest_bytes,
        context=context,
        manifest=manifest,
        profile=profile,
        archived_sources=tuple(archived_sources),
    )
