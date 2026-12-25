"""Agent documents: builder."""

from __future__ import annotations

import os
import stat
import time
import uuid
from pathlib import Path

from project_core.locking import AdvisoryFileLock
from project_core.safe_fs import PinnedDirectory, PinnedDirectoryError

from .context import _build_context_payload
from .contracts import (
    AGENT_DOCUMENT_MANIFEST_SCHEMA_URI,
    AGENT_DOCUMENT_RELATIVE_ROOT,
    AGENT_DOCUMENT_SCHEMA_VERSION,
    MAX_AGENT_CONTEXT_BYTES,
    MAX_CANONICAL_BYTES,
    AgentDocumentAdapterError,
    AgentDocumentBuildResult,
    AgentDocumentProjectionStaleError,
    LoadedAgentDocumentProjection,
    _ProjectionAudit,
)
from .identity import _projection_identity
from .io import (
    _artifact_root,
    _atomic_write,
    _decode_json_object,
    _digest,
    _json_bytes,
    _project_relative_ref,
    _read_bounded_regular,
    _safe_subdirectory,
)
from .profile import _embedded_profile, _profile_payload, _requires_cv_code
from .reader import load_agent_document_projection
from .retention import _prune_old_generations, _remove_current_projection
from .sources import (
    _collect_source_documents,
    _prune_unreferenced_archive_objects,
    _publish_source_archive,
    _stable_projection_timestamp,
)


def _directory_identity(parent: PinnedDirectory, name: str) -> tuple[int, int, int, int] | None:
    path = parent.child_path(name)
    item = parent.stat_child(name)
    if item is None:
        return None
    is_junction = getattr(path, "is_junction", None)
    if not stat.S_ISDIR(item.st_mode) or path.is_symlink() or (is_junction and is_junction()):
        raise AgentDocumentAdapterError("agent document generation is not a real directory")
    return item.st_dev, item.st_ino, item.st_mode, item.st_mtime_ns


def _publish_generation_directory(temporary_root: Path, generation_root: Path) -> None:
    """Publish a staged generation; Windows rename refuses a competing target."""
    if temporary_root.parent != generation_root.parent:
        raise AgentDocumentAdapterError("agent document generation must have one parent")
    with PinnedDirectory(temporary_root.parent) as parent:
        source_identity = _directory_identity(parent, temporary_root.name)
        if source_identity is None or _directory_identity(parent, generation_root.name) is not None:
            raise AgentDocumentAdapterError("agent document generation changed before publication")
        for attempt in range(11):
            parent.assert_unchanged()
            if (
                _directory_identity(parent, temporary_root.name) != source_identity
                or _directory_identity(parent, generation_root.name) is not None
            ):
                raise PinnedDirectoryError(
                    "agent document generation changed before publication attempt"
                )
            try:
                # On Windows os.rename refuses an existing destination, unlike
                # os.replace; our advisory lock serializes cooperating builders.
                os.rename(temporary_root, generation_root)
                return
            except PermissionError as exc:
                if os.name != "nt" or getattr(exc, "winerror", None) not in (5, 32) or attempt == 10:
                    raise
                time.sleep(0.05)
                parent.assert_unchanged()
                if (
                    _directory_identity(parent, temporary_root.name) != source_identity
                    or _directory_identity(parent, generation_root.name) is not None
                ):
                    raise PinnedDirectoryError(
                        "agent document generation changed while waiting for publication"
                    ) from exc


def build_agent_document_projection(
    canonical_project_path: str | Path,
    profile: object,
) -> AgentDocumentBuildResult:
    canonical_path = Path(canonical_project_path).resolve(strict=True)
    canonical_payload = _decode_json_object(
        _read_bounded_regular(
            canonical_path,
            limit=MAX_CANONICAL_BYTES,
            label="canonical project",
        ),
        label="canonical project",
    )
    _artifact_root(canonical_path, canonical_payload)
    lock_path = canonical_path.parent / f".{canonical_path.stem}.agent-documents.lock"
    with AdvisoryFileLock(lock_path, timeout_seconds=10.0):
        return _build_agent_document_projection_unlocked(canonical_path, profile)


def _build_agent_document_projection_unlocked(
    canonical_project_path: str | Path,
    profile: object,
) -> AgentDocumentBuildResult:
    """Archive exact typed sources and publish the current compact projection."""
    from ..project_job import check_cancelled

    check_cancelled()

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
    if str(canonical_payload.get("json_role") or "canonical_project") != (
        "canonical_project"
    ):
        raise AgentDocumentAdapterError(
            "agent document adapter accepts only canonical_project JSON"
        )

    profile_payload = _profile_payload(profile)
    artifact_root = _artifact_root(canonical_path, canonical_payload)
    if not bool(profile_payload["enabled"]) and not _requires_cv_code(
        canonical_payload
    ):
        projection_root = artifact_root / AGENT_DOCUMENT_RELATIVE_ROOT
        if projection_root.exists() or projection_root.is_symlink():
            projection_root = _safe_subdirectory(
                artifact_root,
                AGENT_DOCUMENT_RELATIVE_ROOT.parts,
                create=False,
            )
            _remove_current_projection(projection_root)
        return AgentDocumentBuildResult(enabled=False, projection_root=projection_root)
    projection_root = _safe_subdirectory(
        artifact_root,
        AGENT_DOCUMENT_RELATIVE_ROOT.parts,
        create=True,
    )

    canonical_digest = _digest(canonical_bytes)
    profile_bytes = _json_bytes(profile_payload, pretty=False)
    profile_digest = _digest(profile_bytes)
    source_documents, unavailable_source_refs = _collect_source_documents(
        canonical_path=canonical_path,
        canonical_payload=canonical_payload,
        canonical_bytes=canonical_bytes,
        artifact_root=artifact_root,
        projection_root=projection_root,
        archive_referenced_json=bool(profile_payload["archive_referenced_json"]),
    )
    projection_id = _projection_identity(
        canonical_digest, profile_digest, source_documents, unavailable_source_refs
    )
    _publish_source_archive(projection_root, source_documents)

    audit = _ProjectionAudit.create()
    if not bool(profile_payload["archive_referenced_json"]):
        audit.omitted_sections["referenced_json_documents"] = (
            "archive_disabled_by_profile"
        )
    for index, source_ref in enumerate(unavailable_source_refs):
        audit.omitted_sections[f"referenced_json[{index}]"] = (
            f"unavailable_or_unsafe:{source_ref}"
        )
    context = _build_context_payload(
        canonical_path=canonical_path,
        canonical_payload=canonical_payload,
        canonical_digest=canonical_digest,
        projection_root=projection_root,
        projection_id=projection_id,
        profile=profile_payload,
        source_documents=source_documents,
        audit=audit,
    )
    context_bytes = _json_bytes(
        context,
        pretty=bool(profile_payload["pretty_print"]),
    )
    if len(context_bytes) > MAX_AGENT_CONTEXT_BYTES:
        raise AgentDocumentAdapterError(
            "agent document projection exceeds the 8 MiB output limit"
        )

    generations_root = _safe_subdirectory(
        projection_root,
        ("generations",),
        create=True,
    )
    generation_root = generations_root / projection_id
    if generation_root.is_symlink():
        raise AgentDocumentAdapterError("agent document generation is a symlink")
    temporary_root = generations_root / f".g-{uuid.uuid4().hex[:8]}"
    temporary_root.mkdir()
    context_path = temporary_root / "agent_context.json"
    manifest_path = temporary_root / "manifest.json"
    context_ref = _project_relative_ref(
        canonical_path.parent,
        generation_root / "agent_context.json",
    )
    manifest = {
        "$schema": AGENT_DOCUMENT_MANIFEST_SCHEMA_URI,
        "json_role": "agent_document_archive_manifest",
        "schema_version": AGENT_DOCUMENT_SCHEMA_VERSION,
        "projection_id": projection_id,
        "created_at": _stable_projection_timestamp(canonical_payload),
        "canonical_sha256_bytes": canonical_digest,
        "profile_sha256_bytes": profile_digest,
        "agent_context": {
            "ref": context_ref,
            "sha256_bytes": _digest(context_bytes),
            "size_bytes": len(context_bytes),
        },
        "source_documents": [item.public_payload() for item in source_documents],
        "metrics": {
            "canonical_size_bytes": len(canonical_bytes),
            "archived_source_size_bytes": sum(
                len(item.data) for item in source_documents
            ),
            "agent_context_size_bytes": len(context_bytes),
            "canonical_reduction_bytes": max(
                0, len(canonical_bytes) - len(context_bytes)
            ),
            "agent_context_to_canonical_ratio": round(
                len(context_bytes) / max(1, len(canonical_bytes)),
                6,
            ),
            "omitted_section_count": len(audit.omitted_sections),
            "truncated_field_count": len(audit.truncated_fields),
            "unavailable_source_document_count": len(unavailable_source_refs),
        },
        "archive_policy": {
            "canonical_exact_bytes": True,
            "referenced_json_exact_bytes": bool(
                profile_payload["archive_referenced_json"]
            ),
            "content_addressed": True,
            "cv_code_exact_bytes": _requires_cv_code(canonical_payload),
        },
    }
    manifest_bytes = _json_bytes(manifest, pretty=True)
    _atomic_write(context_path, context_bytes)
    _atomic_write(manifest_path, manifest_bytes)
    if generation_root.exists():
        import shutil

        matches = (
            _read_bounded_regular(
                generation_root / "manifest.json",
                limit=2 * 1024 * 1024,
                label="existing manifest",
            )
            == manifest_bytes
            and _read_bounded_regular(
                generation_root / "agent_context.json",
                limit=MAX_AGENT_CONTEXT_BYTES,
                label="existing context",
            )
            == context_bytes
        )
        shutil.rmtree(temporary_root)
        if not matches:
            raise AgentDocumentAdapterError(
                "Existing generation does not match its declared inputs; pointer preserved"
            )
    else:
        _publish_generation_directory(temporary_root, generation_root)
    context_path = generation_root / "agent_context.json"
    manifest_path = generation_root / "manifest.json"
    current_sources, current_unavailable = _collect_source_documents(
        canonical_path=canonical_path,
        canonical_payload=canonical_payload,
        canonical_bytes=_read_bounded_regular(
            canonical_path, limit=MAX_CANONICAL_BYTES, label="canonical project"
        ),
        artifact_root=artifact_root,
        projection_root=projection_root,
        archive_referenced_json=bool(profile_payload["archive_referenced_json"]),
    )
    if (
        _projection_identity(
            canonical_digest, profile_digest, current_sources, current_unavailable
        )
        != projection_id
    ):
        raise AgentDocumentProjectionStaleError(
            "Project inputs changed during document build; pointer preserved"
        )
    check_cancelled()
    _atomic_write(
        projection_root / "current.json",
        _json_bytes(
            {
                "schema_version": AGENT_DOCUMENT_SCHEMA_VERSION,
                "projection_id": projection_id,
                "generation_ref": f"generations/{projection_id}",
                "manifest_sha256_bytes": _digest(manifest_bytes),
            },
            pretty=True,
        ),
    )

    loaded = load_agent_document_projection(canonical_path)
    if loaded.context_bytes != context_bytes:
        raise AgentDocumentAdapterError(
            "agent document projection failed its publication round-trip"
        )
    _prune_unreferenced_archive_objects(projection_root, source_documents)
    _prune_old_generations(projection_root, projection_id)
    return AgentDocumentBuildResult(
        enabled=True,
        projection_root=projection_root,
        context_path=context_path,
        manifest_path=manifest_path,
        projection_id=projection_id,
        canonical_sha256_bytes=canonical_digest,
        source_document_count=len(source_documents),
        source_document_bytes=sum(len(item.data) for item in source_documents),
        context_size_bytes=len(context_bytes),
    )


def ensure_agent_document_projection(
    canonical_project_path: str | Path,
) -> LoadedAgentDocumentProjection | None:
    """Return a current projection, building only when absent or stale."""

    canonical_path = Path(canonical_project_path).resolve(strict=True)
    payload = _decode_json_object(
        _read_bounded_regular(
            canonical_path,
            limit=MAX_CANONICAL_BYTES,
            label="canonical project",
        ),
        label="canonical project",
    )
    profile = _embedded_profile(payload)
    if not bool(profile["enabled"]) and not _requires_cv_code(payload):
        return None
    try:
        return load_agent_document_projection(canonical_path)
    except (FileNotFoundError, AgentDocumentProjectionStaleError):
        build_agent_document_projection(canonical_path, profile)
        return load_agent_document_projection(canonical_path)
