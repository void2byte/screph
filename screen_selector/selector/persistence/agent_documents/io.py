"""Agent documents: io."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any, Iterable, Mapping

from .contracts import (
    _SHA256_RE,
    AGENT_DOCUMENT_MANIFEST_SCHEMA_URI,
    AGENT_DOCUMENT_SCHEMA_VERSION,
    AgentDocumentAdapterError,
)


def _artifact_root(
    canonical_path: Path,
    canonical_payload: Mapping[str, Any],
    *,
    create: bool = True,
) -> Path:
    raw = str(canonical_payload.get("artifact_root") or "").strip()
    if not raw:
        raise AgentDocumentAdapterError("canonical project has no artifact_root")
    ref = Path(raw)
    if ref.is_absolute() or ref.drive or ".." in ref.parts:
        raise AgentDocumentAdapterError("canonical artifact_root is unsafe")
    project_dir = canonical_path.parent.resolve()
    root = (project_dir / ref).resolve()
    if not root.is_relative_to(project_dir):
        raise AgentDocumentAdapterError("canonical artifact_root escapes project")
    if create:
        root.mkdir(parents=True, exist_ok=True)
    return root


def _safe_subdirectory(
    root: Path,
    parts: Iterable[str],
    *,
    create: bool,
) -> Path:
    try:
        resolved_root = Path(root).resolve(strict=True)
    except OSError as exc:
        raise FileNotFoundError("agent document root is unavailable") from exc
    current = resolved_root
    for raw_part in parts:
        part = str(raw_part or "").strip()
        if not part or part in {".", ".."} or Path(part).name != part:
            raise AgentDocumentAdapterError("agent document directory is unsafe")
        candidate = current / part
        if candidate.is_symlink():
            raise AgentDocumentAdapterError(
                "agent document directory traverses a symlink"
            )
        if candidate.exists():
            if not candidate.is_dir():
                raise AgentDocumentAdapterError(
                    "agent document directory is not a directory"
                )
        elif create:
            candidate.mkdir()
        else:
            raise FileNotFoundError("agent document directory is unavailable")
        current = candidate.resolve(strict=True)
        if not current.is_relative_to(resolved_root):
            raise AgentDocumentAdapterError("agent document directory escapes its root")
    return current


def _normalized_digest(value: object) -> str:
    match = _SHA256_RE.fullmatch(str(value or "").strip())
    return "sha256:" + match.group(1).lower() if match else ""


def _require_manifest_identity(manifest: Mapping[str, Any]) -> None:
    if (
        manifest.get("$schema") != AGENT_DOCUMENT_MANIFEST_SCHEMA_URI
        or manifest.get("json_role") != "agent_document_archive_manifest"
        or manifest.get("schema_version") != AGENT_DOCUMENT_SCHEMA_VERSION
        or not str(manifest.get("projection_id") or "")
    ):
        raise AgentDocumentAdapterError("agent document manifest identity is invalid")


def _safe_resource_ref(value: object) -> str:
    raw = str(value or "").strip().replace("\\", "/")
    if not raw or raw.startswith("/") or "://" in raw:
        return ""
    first = raw.split("/", 1)[0]
    if ":" in first:
        return ""
    ref = Path(raw)
    if ref.is_absolute() or ref.drive or ".." in ref.parts:
        return ""
    return ref.as_posix()


def _resolve_project_ref(project_dir: Path, value: object, *, label: str) -> Path:
    ref = Path(str(value or "").strip())
    if not str(ref) or ref.is_absolute() or ref.drive or ".." in ref.parts:
        raise AgentDocumentAdapterError(f"unsafe {label} ref")
    root = project_dir.resolve()
    try:
        resolved = (root / ref).resolve(strict=True)
    except OSError as exc:
        raise AgentDocumentAdapterError(f"{label} is unavailable") from exc
    if not resolved.is_relative_to(root):
        raise AgentDocumentAdapterError(f"{label} escapes the project")
    return resolved


def _project_relative_ref(project_dir: Path, path: Path) -> str:
    root = project_dir.resolve()
    resolved = path.resolve()
    if not resolved.is_relative_to(root):
        raise AgentDocumentAdapterError("document path escapes the project")
    return resolved.relative_to(root).as_posix()


def _read_bounded_regular(
    path: Path,
    *,
    limit: int,
    label: str,
    expected_size: int | None = None,
) -> bytes:
    candidate = Path(path)
    if candidate.is_symlink() or not candidate.is_file():
        raise AgentDocumentAdapterError(f"{label} must be a regular file")
    size = candidate.stat().st_size
    if expected_size is not None and size != expected_size:
        raise AgentDocumentAdapterError(f"{label} size changed")
    if size > limit:
        raise AgentDocumentAdapterError(f"{label} exceeds its byte limit")
    with candidate.open("rb") as handle:
        if os.fstat(handle.fileno()).st_size != size:
            raise AgentDocumentAdapterError(f"{label} changed while opening")
        data = handle.read(size + 1)
        if os.fstat(handle.fileno()).st_size != size:
            raise AgentDocumentAdapterError(f"{label} changed while reading")
    if len(data) != size or len(data) > limit:
        raise AgentDocumentAdapterError(f"{label} changed while reading")
    return data


def _decode_json_object(data: bytes, *, label: str) -> dict[str, Any]:
    try:
        payload = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise AgentDocumentAdapterError(f"{label} is invalid UTF-8 JSON") from exc
    if not isinstance(payload, dict):
        raise AgentDocumentAdapterError(f"{label} must contain a JSON object")
    return payload


def _json_bytes(value: object, *, pretty: bool) -> bytes:
    if pretty:
        text = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True)
    else:
        text = json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
    return (text + "\n").encode("utf-8")


def _digest(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _atomic_write(path: Path, data: bytes) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        # CAS filenames already contain a full digest; repeating it in the
        # temporary filename can push a valid Windows destination over MAX_PATH.
        prefix=".ad-",
        suffix=".tmp",
        dir=str(target.parent),
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
    finally:
        if temporary.exists():
            temporary.unlink()
