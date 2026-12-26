"""Agent documents: sources."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Iterable, Mapping

from .contracts import (
    _ARCHIVE_OBJECT_RE,
    _MEDIA_SUFFIXES,
    MAX_CANONICAL_BYTES,
    MAX_CV_SOURCE_DOCUMENT_BYTES,
    MAX_SOURCE_DOCUMENT_BYTES,
    MAX_SOURCE_DOCUMENT_COUNT,
    MAX_TOTAL_SOURCE_DOCUMENT_BYTES,
    AgentDocumentAdapterError,
    AgentDocumentProjectionStaleError,
    _SourceDocument,
)
from .io import (
    _atomic_write,
    _digest,
    _project_relative_ref,
    _read_bounded_regular,
    _safe_subdirectory,
)
from .profile import _requires_cv_code


def _collect_source_documents(
    *,
    canonical_path: Path,
    canonical_payload: Mapping[str, Any],
    canonical_bytes: bytes,
    artifact_root: Path,
    projection_root: Path,
    archive_referenced_json: bool,
) -> tuple[tuple[_SourceDocument, ...], tuple[str, ...]]:
    project_dir = canonical_path.parent.resolve()
    candidates: dict[Path, set[str]] = {canonical_path: {"canonical_project"}}
    cv_sources = {}
    delivery_index = None
    unavailable_refs: set[str] = set()
    from ros_integration.project_input import REF as ROS_INPUT_REF, read_project_input
    if read_project_input(canonical_path) is not None:
        candidates[project_dir / ROS_INPUT_REF] = {"ros_node_input"}
    if archive_referenced_json:
        for raw_ref, role in _declared_json_document_refs(canonical_payload):
            resolved = _resolve_source_document_ref(
                raw_ref,
                project_dir=project_dir,
                artifact_root=artifact_root,
            )
            if resolved is None:
                raise AgentDocumentAdapterError(
                    "declared project document is unavailable: "
                    f"{role}:{_safe_unavailable_ref(raw_ref)}"
                )
            if resolved.is_relative_to(projection_root):
                continue
            candidates.setdefault(resolved, set()).add(role)
    if _requires_cv_code(canonical_payload):
        from ..cv_code_delivery import load_cv_project_delivery

        delivery = load_cv_project_delivery(canonical_path)
        delivery_index = delivery
        candidates[delivery.index_path] = {"cv_code_delivery_index"}
        for source in delivery.files:
            candidates.setdefault(source.source, set()).add(source.semantic_role)
            cv_sources[source.source] = source
    if len(candidates) > MAX_SOURCE_DOCUMENT_COUNT:
        raise AgentDocumentAdapterError(
            "project exceeds the declared typed source document count"
        )

    total = 0
    result: list[_SourceDocument] = []
    ordered = sorted(
        candidates.items(),
        key=lambda item: (
            0 if item[0] == canonical_path else 1,
            _project_relative_ref(project_dir, item[0]),
        ),
    )
    for path, roles in ordered:
        cv_source = cv_sources.get(path)
        required_code = cv_source is not None or "cv_code_delivery_index" in roles
        media_type = (
            cv_source.media_type if cv_source is not None else "application/json"
        )
        if media_type not in _MEDIA_SUFFIXES:
            raise AgentDocumentAdapterError(
                f"Unsupported declared source type: {media_type}"
            )
        data = (
            canonical_bytes
            if path == canonical_path
            else _read_bounded_regular(
                path,
                limit=(
                    MAX_CV_SOURCE_DOCUMENT_BYTES
                    if required_code
                    else MAX_SOURCE_DOCUMENT_BYTES
                ),
                label="referenced typed source",
            )
        )
        total += len(data)
        if total > MAX_TOTAL_SOURCE_DOCUMENT_BYTES:
            raise AgentDocumentAdapterError(
                "Typed source archive exceeds the 128 MiB total limit"
            )
        if cv_source is not None and (
            _digest(data) != "sha256:" + cv_source.sha256
            or len(data) != cv_source.size_bytes
        ):
            raise AgentDocumentProjectionStaleError(
                "CV source changed during archive capture"
            )
        if "cv_variant_library" in roles:
            from ..cv_variant_artifacts import CV_VARIANT_LIBRARY_PROJECT_FIELD

            declared = canonical_payload[CV_VARIANT_LIBRARY_PROJECT_FIELD]
            if hashlib.sha256(data).hexdigest() != declared.get("content_hash"):
                raise AgentDocumentAdapterError(
                    "CV variant library digest differs from canonical ref"
                )
        if media_type == "application/octet-stream":
            if (cv_source is None or not cv_source.target_ref.endswith(".so")
                    or cv_source.semantic_role != "cv_dependencies" or not data.startswith(b"\x7fELF")):
                raise AgentDocumentAdapterError("Native archive source must be a declared CV ELF dependency")
            payload = None
        else:
            try:
                decoded = data.decode("utf-8")
                payload = json.loads(decoded) if media_type == "application/json" else None
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise AgentDocumentAdapterError(
                    f"referenced source does not match its declared text/JSON type: {path}"
                ) from exc
        if "cv_code_delivery_index" in roles and payload != delivery_index.index:
            raise AgentDocumentProjectionStaleError(
                "CV delivery index changed during archive capture"
            )
        digest = _digest(data)
        digest_hex = digest.removeprefix("sha256:")
        archive_path = (
            projection_root
            / "archive"
            / "sha256"
            / digest_hex[:2]
            / (digest_hex + _MEDIA_SUFFIXES[media_type])
        )
        result.append(
            _SourceDocument(
                path=path,
                original_refs=(_project_relative_ref(project_dir, path),),
                roles=tuple(sorted(roles)),
                json_role=_source_json_role(payload, fallback=sorted(roles)[0]),
                data=data,
                payload=payload,
                sha256_bytes=digest,
                archive_ref=_project_relative_ref(project_dir, archive_path),
                media_type=media_type,
                required_for_cv_code=required_code,
            )
        )
    deduplicated: dict[tuple[str, str], _SourceDocument] = {}
    for source in result:
        key = (source.sha256_bytes, source.media_type)
        existing = deduplicated.get(key)
        if existing is None:
            deduplicated[key] = source
            continue
        merged_roles = tuple(sorted({*existing.roles, *source.roles}))
        deduplicated[key] = _SourceDocument(
            path=existing.path,
            original_refs=tuple(
                sorted({*existing.original_refs, *source.original_refs})
            ),
            roles=merged_roles,
            json_role=(
                existing.json_role
                if existing.json_role != "referenced_json"
                else source.json_role
            ),
            data=existing.data,
            payload=existing.payload,
            sha256_bytes=existing.sha256_bytes,
            archive_ref=existing.archive_ref,
            media_type=source.media_type,
            required_for_cv_code=existing.required_for_cv_code
            or source.required_for_cv_code,
        )
    return tuple(deduplicated.values()), tuple(sorted(unavailable_refs))


def _source_json_role(payload: object, *, fallback: str) -> str:
    if not isinstance(payload, Mapping):
        return fallback
    value = payload.get("json_role")
    if not isinstance(value, str):
        return fallback
    normalized = value.strip()
    if (
        not normalized
        or len(normalized) > 128
        or any(ord(character) < 32 for character in normalized)
    ):
        return fallback
    return normalized


def _stable_projection_timestamp(canonical_payload: Mapping[str, Any]) -> str:
    project_info = canonical_payload.get("project_info")
    raw = (
        project_info.get("annotation_timestamp")
        if isinstance(project_info, Mapping)
        else None
    )
    text = str(raw or "").strip()
    if text:
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=UTC)
            return parsed.astimezone(UTC).isoformat().replace("+00:00", "Z")
        except ValueError:
            pass
    return "1970-01-01T00:00:00Z"


def _safe_unavailable_ref(raw_ref: str) -> str:
    ref = Path(str(raw_ref or "").strip())
    if not str(ref) or ref.is_absolute() or ref.drive or ".." in ref.parts:
        return "<unsafe-ref>"
    return ref.as_posix()


def _declared_json_document_refs(
    payload: Mapping[str, Any],
) -> Iterable[tuple[str, str]]:
    """Return only document references declared by the canonical project contract."""
    from ..cv_variant_artifacts import (
        CV_VARIANT_LIBRARY_ARTIFACT_REF,
        CV_VARIANT_LIBRARY_PROJECT_FIELD,
    )

    manifest_ref = payload.get("cv_result_manifest_path")
    if isinstance(manifest_ref, str) and manifest_ref.strip():
        yield manifest_ref.strip(), "cv_result_manifest"
    for field, role in (
        ("temporal_markup", "temporal_document"),
        ("sequence_experiment_library", "sequence_document"),
        ("cv_named_graph_artifact_library", "graph_document"),
        (CV_VARIANT_LIBRARY_PROJECT_FIELD, "cv_variant_library"),
    ):
        declared = payload.get(field)
        if not isinstance(declared, Mapping):
            continue
        artifact_ref = declared.get("artifact_ref")
        if (
            field == CV_VARIANT_LIBRARY_PROJECT_FIELD
            and artifact_ref != CV_VARIANT_LIBRARY_ARTIFACT_REF
        ):
            raise AgentDocumentAdapterError("Invalid declared CV variant library ref")
        if isinstance(artifact_ref, str) and artifact_ref.strip():
            yield artifact_ref.strip(), role


def _resolve_source_document_ref(
    raw_ref: str,
    *,
    project_dir: Path,
    artifact_root: Path,
) -> Path | None:
    ref = Path(str(raw_ref or "").strip())
    if not str(ref) or ".." in ref.parts:
        return None
    candidates = (
        (ref if ref.is_absolute() else project_dir / ref),
        artifact_root / ref,
    )
    for candidate in candidates:
        try:
            resolved = candidate.resolve(strict=True)
        except OSError:
            continue
        if (
            resolved.is_relative_to(project_dir)
            and resolved.is_file()
            and not resolved.is_symlink()
        ):
            return resolved
    return None


def _publish_source_archive(
    projection_root: Path,
    sources: Iterable[_SourceDocument],
) -> None:
    for source in sources:
        digest_hex = source.sha256_bytes.removeprefix("sha256:")
        shard = _safe_subdirectory(
            projection_root,
            ("archive", "sha256", digest_hex[:2]),
            create=True,
        )
        target = shard / (digest_hex + _MEDIA_SUFFIXES[source.media_type])
        if target.is_symlink():
            raise AgentDocumentAdapterError(
                "source archive object must not be a symlink"
            )
        if target.exists():
            existing = _read_bounded_regular(
                target,
                limit=(
                    MAX_CANONICAL_BYTES
                    if "canonical_project" in source.roles
                    else (
                        MAX_CV_SOURCE_DOCUMENT_BYTES
                        if source.required_for_cv_code
                        else MAX_SOURCE_DOCUMENT_BYTES
                    )
                ),
                label="existing source archive object",
            )
            if existing != source.data:
                raise AgentDocumentAdapterError(
                    "content-addressed source archive object changed"
                )
            continue
        _atomic_write(target, source.data)


def _prune_unreferenced_archive_objects(
    projection_root: Path,
    sources: Iterable[_SourceDocument],
) -> None:
    """Bound the CAS to objects reachable from the current projection."""

    archive_root = projection_root / "archive" / "sha256"
    if not archive_root.exists():
        return
    if archive_root.is_symlink() or not archive_root.is_dir():
        raise AgentDocumentAdapterError("source archive root is invalid")
    keep = {Path(source.archive_ref).name for source in sources}
    for shard in tuple(archive_root.iterdir()):
        if (
            shard.is_symlink()
            or not shard.is_dir()
            or not re.fullmatch(r"[0-9a-f]{2}", shard.name)
        ):
            continue
        for candidate in tuple(shard.iterdir()):
            if candidate.is_symlink() or not candidate.is_file():
                continue
            if not _ARCHIVE_OBJECT_RE.fullmatch(candidate.name):
                continue
            digest_hex = candidate.stem
            if digest_hex[:2] != shard.name:
                continue
            if candidate.name not in keep:
                candidate.unlink()
        try:
            shard.rmdir()
        except OSError:
            pass
