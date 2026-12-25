from __future__ import annotations

import json
import logging
from pathlib import Path, PurePosixPath
from typing import Any, Mapping

from PySide6.QtGui import QImageReader

logger = logging.getLogger(__name__)

_EVIDENCE_JSON_PREVIEW_MAX_BYTES = 64 * 1024
_EVIDENCE_IMAGE_PREVIEW_SUFFIXES = {
    ".bmp",
    ".gif",
    ".jpeg",
    ".jpg",
    ".png",
    ".tif",
    ".tiff",
    ".webp",
}
_EVIDENCE_METADATA_PREVIEW_KINDS = frozenset(
    {"json_object", "json_array", "json_scalar", "image"}
)


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _artifact_health_summary_from_statuses(
    artifact_statuses: list[dict[str, Any]],
) -> dict[str, Any]:
    artifact_missing = [
        item for item in artifact_statuses if item.get("status") == "missing"
    ]
    artifact_invalid = [
        item for item in artifact_statuses if item.get("status") == "invalid_ref"
    ]
    artifact_preview_errors = [
        item
        for item in artifact_statuses
        if _mapping(item.get("metadata")).get("preview_error")
    ]
    artifact_preview_skipped = [
        item
        for item in artifact_statuses
        if _mapping(item.get("metadata")).get("preview_kind") == "json_too_large"
    ]
    artifact_metadata_previews = [
        item
        for item in artifact_statuses
        if _mapping(item.get("metadata")).get("preview_kind")
        in _EVIDENCE_METADATA_PREVIEW_KINDS
    ]
    artifact_status_counts = _artifact_status_counts(artifact_statuses)
    artifact_preview_kind_counts = _artifact_preview_kind_counts(artifact_statuses)
    artifact_issue_counts = _artifact_issue_counts(
        missing=len(artifact_missing),
        invalid_ref=len(artifact_invalid),
        preview_error=len(artifact_preview_errors),
        preview_skipped=len(artifact_preview_skipped),
    )
    artifact_issue_total = sum(artifact_issue_counts.values())
    return {
        "artifact_statuses": artifact_statuses,
        "artifact_status_counts": artifact_status_counts,
        "artifact_missing_count": len(artifact_missing),
        "artifact_invalid_ref_count": len(artifact_invalid),
        "artifact_preview_error_count": len(artifact_preview_errors),
        "artifact_preview_skipped_count": len(artifact_preview_skipped),
        "artifact_metadata_preview_count": len(artifact_metadata_previews),
        "artifact_health": _artifact_health(artifact_issue_counts),
        "artifact_health_reason": _artifact_health_reason(artifact_issue_counts),
        "artifact_issue_total": artifact_issue_total,
        "artifact_issue_counts": artifact_issue_counts,
        "artifact_preview_kinds": list(artifact_preview_kind_counts),
        "artifact_preview_kind_counts": artifact_preview_kind_counts,
    }


def _artifact_health(issue_counts: Mapping[str, int]) -> str:
    if int(issue_counts.get("missing", 0)) or int(issue_counts.get("invalid_ref", 0)):
        return "blocked"
    if issue_counts:
        return "warning"
    return "ok"


def _artifact_health_reason(issue_counts: Mapping[str, int]) -> str:
    for key in ("invalid_ref", "missing", "preview_error", "preview_skipped"):
        if int(issue_counts.get(key, 0)):
            return key
    return "none"


def _artifact_issue_counts(
    *,
    missing: int,
    invalid_ref: int,
    preview_error: int,
    preview_skipped: int,
) -> dict[str, int]:
    return {
        key: value
        for key, value in {
            "invalid_ref": invalid_ref,
            "missing": missing,
            "preview_error": preview_error,
            "preview_skipped": preview_skipped,
        }.items()
        if value > 0
    }


def _artifact_status_counts(
    artifact_statuses: list[dict[str, Any]],
) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in artifact_statuses:
        status = _artifact_status_key(item.get("status"))
        if not status:
            continue
        counts[status] = counts.get(status, 0) + 1
    return dict(sorted(counts.items()))


def _artifact_status_key(value: object) -> str:
    text = str(value or "").strip().lower()
    if not text or len(text) > 64:
        return ""
    if not all(ch.isascii() and (ch.isalnum() or ch in {"_", "-"}) for ch in text):
        return ""
    return text


def _artifact_preview_kind_counts(
    artifact_statuses: list[dict[str, Any]],
) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in artifact_statuses:
        kind = _artifact_preview_kind(
            _mapping(item.get("metadata")).get("preview_kind")
        )
        if not kind:
            continue
        counts[kind] = counts.get(kind, 0) + 1
    return dict(sorted(counts.items()))


def _artifact_preview_kind(value: object) -> str:
    text = str(value or "").strip().lower()
    if not text or len(text) > 64:
        return ""
    if not all(ch.isascii() and (ch.isalnum() or ch in {"_", "-"}) for ch in text):
        return ""
    return text


def _run_id_from_artifact_refs(refs: list[str]) -> str:
    for ref in refs:
        normalized = str(ref or "").replace("\\", "/").strip("/")
        parts = [part for part in normalized.split("/") if part]
        if len(parts) >= 2 and parts[0] == "runs":
            return parts[1]
    return ""


def _industrial_evidence_artifact_status(
    panel: object,
    ref: Mapping[str, Any],
) -> dict[str, Any]:
    artifact_ref = str(ref.get("artifact_ref") or "").strip()
    kind = str(ref.get("kind") or "").strip()
    status = "no_artifact_ref"
    exists: bool | None = None
    metadata: dict[str, Any] = {}
    if artifact_ref:
        root = _industrial_evidence_store_root(panel)
        resolved_path = ""
        if root:
            try:
                resolved = _resolve_industrial_evidence_artifact_path(
                    root,
                    artifact_ref,
                )
            except ValueError as exc:
                logger.warning(
                    "industrial.workspace.evidence_artifact_ref_invalid",
                    extra={
                        "artifact_ref": artifact_ref,
                        "reason": str(exc),
                    },
                )
                status = "invalid_ref"
                exists = False
                metadata = _industrial_evidence_artifact_ref_error_metadata(
                    artifact_ref,
                    str(exc),
                )
            else:
                resolved_path = str(resolved)
                exists = resolved.exists()
                status = "present" if exists else "missing"
                if exists:
                    metadata = _industrial_evidence_artifact_metadata(resolved)
        else:
            status = "not_checked"
            resolved_path = artifact_ref
    else:
        resolved_path = ""
    return {
        "kind": kind,
        "artifact_ref": artifact_ref,
        "resolved_path": resolved_path,
        "status": status,
        "exists": exists,
        "metadata": metadata,
        "markup_candidate_id": str(ref.get("markup_candidate_id") or ""),
        "decision_id": str(ref.get("decision_id") or ""),
    }


def _candidate_evidence_with_artifact_health(
    panel: object,
    summary: Mapping[str, Any],
) -> dict[str, Any]:
    payload = dict(summary or {})
    artifacts = [
        dict(item)
        for item in list(payload.get("artifacts") or [])
        if isinstance(item, Mapping)
    ]
    if not payload.get("available") or not artifacts:
        payload["artifact_health"] = "not_applicable"
        payload["artifact_health_reason"] = "none"
        payload["artifact_status_counts"] = {}
        payload["artifact_issue_counts"] = {}
        return payload
    candidate_id = str(payload.get("candidate_id") or "").strip()
    resolved = [
        _industrial_evidence_artifact_status(
            panel,
            {
                "kind": str(item.get("kind") or "artifact"),
                "artifact_ref": str(item.get("artifact_ref") or ""),
                "markup_candidate_id": candidate_id,
            },
        )
        for item in artifacts
    ]
    sanitized = [
        {
            "kind": str(item.get("kind") or "artifact"),
            "artifact_ref": str(item.get("artifact_ref") or ""),
            "status": str(item.get("status") or "unknown"),
            "metadata": _candidate_evidence_artifact_metadata(
                _mapping(item.get("metadata"))
            ),
        }
        for item in resolved
    ]
    missing = sum(1 for item in resolved if item.get("status") == "missing")
    invalid_ref = sum(1 for item in resolved if item.get("status") == "invalid_ref")
    preview_error = sum(
        1
        for item in resolved
        if bool(_mapping(item.get("metadata")).get("preview_error"))
    )
    preview_skipped = sum(
        1
        for item in resolved
        if _mapping(item.get("metadata")).get("preview_kind") == "json_too_large"
    )
    issues = _artifact_issue_counts(
        missing=missing,
        invalid_ref=invalid_ref,
        preview_error=preview_error,
        preview_skipped=preview_skipped,
    )
    payload["artifacts"] = sanitized
    payload["artifact_status_counts"] = _artifact_status_counts(resolved)
    payload["artifact_issue_counts"] = issues
    if resolved and all(item.get("status") == "not_checked" for item in resolved):
        payload["artifact_health"] = "not_checked"
        payload["artifact_health_reason"] = "store_unavailable"
    else:
        payload["artifact_health"] = _artifact_health(issues)
        payload["artifact_health_reason"] = _artifact_health_reason(issues)
    return payload


def _candidate_evidence_artifact_metadata(
    metadata: Mapping[str, Any],
) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    for key in (
        "suffix",
        "preview_kind",
        "byte_size",
        "json_top_level",
        "json_key_count",
        "json_keys",
        "json_item_count",
        "image_format",
        "image_width",
        "image_height",
        "preview_limit_bytes",
    ):
        if key in metadata:
            payload[key] = metadata.get(key)
    if metadata.get("preview_error"):
        payload["preview_error"] = True
    return payload


def _industrial_evidence_store_root(panel: object) -> object:
    return getattr(panel, "industrial_cv_store_root", None) or getattr(
        panel,
        "industrial_store_root",
        None,
    )


def _resolve_industrial_evidence_artifact_path(
    root: object,
    artifact_ref: str,
) -> Path:
    normalized = str(artifact_ref or "").replace("\\", "/").strip()
    if not normalized:
        raise ValueError("Artifact ref is empty.")
    posix_ref = PurePosixPath(normalized)
    if posix_ref.is_absolute() or Path(normalized).is_absolute():
        raise ValueError("Artifact ref must be relative to industrial store root.")
    parts = posix_ref.parts
    if any(part == ".." for part in parts):
        raise ValueError("Artifact ref must not contain parent-directory segments.")
    if any(":" in part for part in parts):
        raise ValueError("Artifact ref must not contain drive or scheme separators.")
    root_path = Path(root).resolve()
    resolved = (root_path / normalized).resolve()
    try:
        resolved.relative_to(root_path)
    except ValueError as exc:
        raise ValueError(
            "Artifact ref resolves outside industrial store root."
        ) from exc
    return resolved


def _industrial_evidence_artifact_ref_error_metadata(
    artifact_ref: str,
    message: str,
) -> dict[str, Any]:
    return {
        "suffix": Path(str(artifact_ref or "")).suffix.lower(),
        "preview_kind": "artifact_ref_error",
        "preview_error": message,
    }


def _industrial_evidence_artifact_metadata(path: Path) -> dict[str, Any]:
    metadata: dict[str, Any] = {
        "suffix": path.suffix.lower(),
        "preview_kind": "file",
    }
    try:
        stat = path.stat()
    except OSError as exc:
        logger.exception(
            "industrial.workspace.evidence_artifact_stat_failed",
            extra={"path": str(path)},
        )
        return {
            **metadata,
            "preview_kind": "stat_error",
            "preview_error": str(exc),
        }
    metadata["byte_size"] = int(stat.st_size)
    suffix = path.suffix.lower()
    if suffix in _EVIDENCE_IMAGE_PREVIEW_SUFFIXES:
        return _industrial_evidence_image_metadata(path, metadata)
    if suffix != ".json":
        return metadata
    if stat.st_size > _EVIDENCE_JSON_PREVIEW_MAX_BYTES:
        metadata["preview_kind"] = "json_too_large"
        metadata["preview_limit_bytes"] = _EVIDENCE_JSON_PREVIEW_MAX_BYTES
        return metadata
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        logger.exception(
            "industrial.workspace.evidence_artifact_json_preview_failed",
            extra={"path": str(path)},
        )
        metadata["preview_kind"] = "json_error"
        metadata["preview_error"] = str(exc)
        return metadata
    if isinstance(payload, Mapping):
        metadata["preview_kind"] = "json_object"
        metadata["json_top_level"] = "object"
        metadata["json_key_count"] = len(payload)
        metadata["json_keys"] = [str(key) for key in list(payload.keys())[:12]]
    elif isinstance(payload, list):
        metadata["preview_kind"] = "json_array"
        metadata["json_top_level"] = "array"
        metadata["json_item_count"] = len(payload)
    else:
        metadata["preview_kind"] = "json_scalar"
        metadata["json_top_level"] = type(payload).__name__
    return metadata


def _industrial_evidence_image_metadata(
    path: Path,
    metadata: dict[str, Any],
) -> dict[str, Any]:
    reader = QImageReader(str(path))
    image_format = bytes(reader.format()).decode("ascii", errors="replace")
    if image_format:
        metadata["image_format"] = image_format.lower()
    if not reader.canRead():
        metadata["preview_kind"] = "image_error"
        metadata["preview_error"] = (
            reader.errorString()
            or f"Unsupported or corrupt image artifact: {path.name}"
        )
        return metadata
    size = reader.size()
    metadata["preview_kind"] = "image"
    metadata["image_width"] = int(size.width())
    metadata["image_height"] = int(size.height())
    return metadata
