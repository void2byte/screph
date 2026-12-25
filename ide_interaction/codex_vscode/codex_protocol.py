from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import stat
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, Mapping, Optional
from screph_process.messages import translate


logger = logging.getLogger(__name__)
_SAFE_REQUEST_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_]{0,127}")
CODEX_BRIDGE_MAX_ATTACHMENT_COUNT = 64
CODEX_BRIDGE_MAX_ATTACHMENT_BYTES = 32 * 1024 * 1024
CODEX_BRIDGE_MAX_REQUEST_BYTES = 4 * 1024 * 1024
_FILE_ATTRIBUTE_REPARSE_POINT = 0x400


def new_codex_request_id() -> str:
    """Return the stable filename-safe id used by Codex request artifacts."""

    return datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")


def codex_v2_request_id(delivery_id: str) -> str:
    """Return the one stable request id allowed for a v2 delivery.

    A deterministic id makes the request-file commit idempotent even if the
    process stops between the atomic file replace and SQLite bookkeeping.
    """

    normalized = str(delivery_id or "").strip()
    request_id = f"screph_v2_{normalized}"
    if not _SAFE_REQUEST_ID.fullmatch(request_id):
        raise ValueError("v2 delivery id cannot form a safe Codex request id")
    return request_id


def _is_reparse_point(path: Path) -> bool:
    try:
        return bool(
            int(getattr(path.lstat(), "st_file_attributes", 0))
            & _FILE_ATTRIBUTE_REPARSE_POINT
        )
    except OSError:
        return False


def _read_bounded_request_file(path: Path) -> bytes:
    """Read one stable regular request without allocating beyond its cap."""

    candidate = Path(path)
    try:
        if _is_reparse_point(candidate):
            raise OSError("request is a reparse point")
        before = candidate.stat()
        if (
            not stat.S_ISREG(before.st_mode)
            or before.st_size < 0
            or before.st_size > CODEX_BRIDGE_MAX_REQUEST_BYTES
        ):
            raise OSError("request is not a bounded regular file")
        with candidate.open("rb") as stream:
            opened = os.fstat(stream.fileno())
            if (
                not stat.S_ISREG(opened.st_mode)
                or opened.st_size != before.st_size
            ):
                raise OSError("request changed before reading")
            raw = stream.read(CODEX_BRIDGE_MAX_REQUEST_BYTES + 1)
            after_handle = os.fstat(stream.fileno())
        after_path = candidate.stat()
    except OSError as exc:
        raise ValueError(
            "Codex request artifact is unavailable or changed"
        ) from exc
    if (
        _is_reparse_point(candidate)
        or len(raw) != before.st_size
        or len(raw) > CODEX_BRIDGE_MAX_REQUEST_BYTES
        or after_handle.st_size != before.st_size
        or after_path.st_size != before.st_size
    ):
        raise ValueError("Codex request artifact changed while reading")
    return raw


def load_codex_request_artifact(
    request_path: Path,
    *,
    workspace: Path,
    expected_request_id: str | None = None,
) -> dict[str, Any]:
    """Boundedly load one request from the exact workspace request directory."""

    workspace_resolved = Path(workspace).resolve(strict=True)
    request = Path(request_path)
    expected_directory = (
        workspace_resolved / "codex_artifacts" / "requests"
    ).resolve()
    if request.is_symlink() or _is_reparse_point(request):
        raise ValueError("Codex request artifact must not be a link")
    try:
        resolved = request.resolve(strict=True)
    except (FileNotFoundError, OSError, RuntimeError) as exc:
        raise ValueError("Codex request artifact is unavailable") from exc
    if resolved.parent != expected_directory or not resolved.is_file():
        raise ValueError(
            "Codex request artifact is outside the exact request directory"
        )
    raw = _read_bounded_request_file(resolved)
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Codex request artifact is not valid UTF-8 JSON") from exc
    if not isinstance(payload, dict):
        raise ValueError("Codex request artifact must be an object")
    request_id = str(payload.get("id") or "").strip()
    required_id = str(expected_request_id or request.stem).strip()
    if (
        not _SAFE_REQUEST_ID.fullmatch(request_id)
        or request_id != required_id
        or resolved.stem != request_id
    ):
        raise ValueError("Codex request artifact id/path correlation failed")
    try:
        payload_workspace = Path(str(payload.get("workspace") or "")).resolve(
            strict=True
        )
    except (FileNotFoundError, OSError, RuntimeError) as exc:
        raise ValueError("Codex request workspace is unavailable") from exc
    if payload_workspace != workspace_resolved:
        raise ValueError("Codex request workspace correlation failed")
    return payload


def find_committed_codex_v2_request(
    *,
    workspace: Path,
    expected_handoff: Mapping[str, Any],
    expected_kind: str,
    expected_message: str,
    expected_attachments: Iterable[Path | str],
) -> Path | None:
    """Find and validate the single deterministic request for a v2 delivery."""

    request_id = str(expected_handoff.get("request_id") or "").strip()
    if not request_id:
        raise ValueError("expected v2 handoff has no request id")
    request_path = (
        Path(workspace)
        / "codex_artifacts"
        / "requests"
        / f"{request_id}.json"
    )
    if not request_path.exists():
        return None
    payload = load_codex_request_artifact(
        request_path,
        workspace=workspace,
        expected_request_id=request_id,
    )
    if (
        payload.get("op") != "chat"
        or payload.get("source") != "screph"
        or payload.get("kind") != str(expected_kind)
        or payload.get("message") != str(expected_message)
        or payload.get("composer_message") != str(expected_message)
        or payload.get("project_json") is not None
        or payload.get("guide_path") is not None
        or payload.get("agent_handoff_v2") != dict(expected_handoff)
    ):
        raise ValueError("committed Codex v2 request metadata is inconsistent")
    normalized_attachments = _normalize_scoped_attachment_paths(
        expected_attachments,
        workspace=Path(workspace),
        selected_project_files=_validated_handoff_attachment_paths(Path(workspace), expected_handoff),
    )
    if payload.get("attachments") != normalized_attachments:
        raise ValueError("committed Codex v2 request attachment set changed")
    if payload.get("attachment_manifest") != _build_attachment_manifest(
        normalized_attachments
    ):
        raise ValueError("committed Codex v2 request attachments changed")
    return request_path.resolve()


def ensure_codex_artifacts(workspace: Path) -> Dict[str, Path]:
    base = Path(workspace) / "codex_artifacts"
    requests_dir = base / "requests"
    responses_dir = base / "responses"
    payloads_dir = base / "payloads"
    requests_dir.mkdir(parents=True, exist_ok=True)
    responses_dir.mkdir(parents=True, exist_ok=True)
    payloads_dir.mkdir(parents=True, exist_ok=True)
    return {
        "base": base,
        "requests": requests_dir,
        "responses": responses_dir,
        "payloads": payloads_dir,
    }


def _read_text_truncated(path: Path, max_chars: int) -> str:
    try:
        text = path.read_text(encoding="utf-8")
    except Exception:
        logger.exception("Failed to read the Codex context file: %s", path)
        raise
    if max_chars > 0 and len(text) > max_chars:
        logger.info(
            "The Codex context file will be truncated: path=%s chars=%s max_chars=%s",
            path,
            len(text),
            max_chars,
        )
        return text[:max_chars] + "\n..."
    return text


def _normalize_attachment_paths(
    attachments: Optional[Iterable[Path | str]],
) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for raw_item in attachments or ():
        if raw_item is None:
            continue
        try:
            item = Path(raw_item)
        except Exception as exc:
            raise ValueError(translate(
                "CodeIntegrationMessages",
                "Некорректный путь attachment для Codex: {raw_item!r}",
            ).format(raw_item=raw_item)) from exc
        try:
            key = str(item.resolve())
        except Exception:
            key = str(item)
        if not key or key in seen:
            continue
        seen.add(key)
        result.append(str(item))
    return result


def _validated_handoff_attachment_paths(workspace_path: Path, agent_handoff_v2: Mapping[str, Any]) -> frozenset[Path]:
    from ide_interaction.agent_handoff_v2.adapters import load_and_validate_delivery_bundle
    from ide_interaction.agent_handoff_v2.adapters.bundle_io import _read_bounded_regular, _secure_file_within
    if not isinstance(agent_handoff_v2, Mapping):
        raise TypeError("agent_handoff_v2 must be an object")
    bundle = _secure_file_within(workspace_path, Path(agent_handoff_v2["bundle_path"]), label="Codex transport")
    content = _read_bounded_regular(bundle, limit=16 * 1024 * 1024, label="Codex transport")
    if "sha256:" + hashlib.sha256(content).hexdigest() != agent_handoff_v2["bundle_sha256_bytes"]:
        raise ValueError("Codex transport digest differs from the captured delivery")
    transport, task, startup = load_and_validate_delivery_bundle(transport_path=bundle, workspace=workspace_path)
    if any(transport[field] != agent_handoff_v2[field] for field in (
        "task_id", "task_sha256_bytes", "generation_id", "manifest_sha256_bytes", "delivery_id")):
        raise ValueError("Codex handoff identity differs from the selected delivery")
    return frozenset(startup)


def _normalize_scoped_attachment_paths(
    attachments: Optional[Iterable[Path | str]],
    *,
    workspace: Path,
    selected_project_files: frozenset[Path] = frozenset(),
) -> list[str]:
    workspace_path = Path(workspace)
    if not workspace_path.is_dir():
        raise ValueError(f"Codex workspace does not exist: {workspace_path}")
    workspace_resolved = workspace_path.resolve()
    result: list[str] = []
    seen: set[str] = set()
    for raw_item in attachments or ():
        if raw_item is None:
            continue
        try:
            candidate = Path(raw_item)
        except Exception as exc:
            raise ValueError(
                translate(
                    "CodeIntegrationMessages",
                    "Некорректный путь attachment для Codex: {raw_item!r}",
                ).format(raw_item=raw_item)
            ) from exc
        if not candidate.is_absolute():
            raise ValueError(
                f"Codex attachment path must be absolute: {candidate}"
            )
        if candidate.is_symlink():
            raise ValueError(
                f"Codex attachment must not be a symlink: {candidate}"
            )
        try:
            resolved = candidate.resolve(strict=True)
            if not resolved.is_relative_to(workspace_resolved) and resolved not in selected_project_files:
                raise ValueError("Attachment was not selected by the project owner")
        except (FileNotFoundError, OSError, RuntimeError, ValueError) as exc:
            raise ValueError(
                f"Codex attachment must be a file inside workspace: {candidate}"
            ) from exc
        if not resolved.is_file():
            raise ValueError(
                f"Codex attachment must be a regular file: {resolved}"
            )
        key = os.path.normcase(str(resolved))
        if key in seen:
            continue
        seen.add(key)
        result.append(str(resolved))
    return result


def _build_attachment_manifest(paths: Iterable[Path | str]) -> list[dict[str, Any]]:
    """Create immutable-input evidence for generic bridge attachments."""

    normalized_paths = [Path(raw_path) for raw_path in paths]
    if len(normalized_paths) > CODEX_BRIDGE_MAX_ATTACHMENT_COUNT:
        raise ValueError(
            "Codex request exceeds the attachment count limit: "
            f"{len(normalized_paths)} > {CODEX_BRIDGE_MAX_ATTACHMENT_COUNT}"
        )
    manifest: list[dict[str, Any]] = []
    for path in normalized_paths:
        size_bytes = path.stat().st_size
        if size_bytes > CODEX_BRIDGE_MAX_ATTACHMENT_BYTES:
            raise ValueError(
                "Codex attachment exceeds the per-file size limit: "
                f"{path} ({size_bytes} > {CODEX_BRIDGE_MAX_ATTACHMENT_BYTES})"
            )
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        manifest.append(
            {
                "path": str(path),
                "size_bytes": size_bytes,
                "sha256": digest.hexdigest(),
            }
        )
    return manifest


def _safe_kind_fragment(kind: str) -> str:
    fragment = "".join(
        char if char.isalnum() or char in {"-", "_"} else "_"
        for char in str(kind or "").strip().lower()
    )
    return fragment or "request"


def _payload_file_suffix(kind: str) -> str:
    normalized_kind = str(kind or "").strip().lower()
    if normalized_kind in {"selection_json"} or normalized_kind.endswith("_json"):
        return ".json"
    return ".md"


def _normalize_project_label(
    project_label: Optional[str],
    *,
    project_json: Optional[Path],
) -> str:
    raw = str(project_label or "").strip()
    if not raw and project_json is not None:
        raw = Path(project_json).stem
    return " ".join(raw.split())[:160]


def _format_payload_file_text(kind: str, message: str) -> str:
    if _payload_file_suffix(kind) != ".json":
        return message.rstrip() + "\n"

    try:
        parsed = json.loads(message)
    except json.JSONDecodeError as exc:
        logger.exception("Invalid Codex JSON payload: kind=%s", kind)
        raise ValueError(
            translate(
                "CodeIntegrationMessages",
                "Codex payload kind={kind!r} требует корректный JSON",
            ).format(kind=kind)
        ) from exc
    return json.dumps(parsed, ensure_ascii=False, indent=2) + "\n"


def _write_text_atomic(target_path: Path, text: str) -> None:
    tmp_path = target_path.with_name(
        f".{target_path.name}.{os.getpid()}.tmp"
    )
    try:
        tmp_path.write_text(text, encoding="utf-8")
        tmp_path.replace(target_path)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except Exception:
            logger.exception(
                "Failed to delete the Codex temporary file: %s",
                tmp_path,
            )
        raise


def _write_payload_file(
    *,
    artifacts: Dict[str, Path],
    request_id: str,
    kind: str,
    message: str,
) -> Path:
    kind_fragment = _safe_kind_fragment(kind)
    suffix = _payload_file_suffix(kind)
    payload_path = artifacts["payloads"] / f"{request_id}.{kind_fragment}{suffix}"
    _write_text_atomic(
        payload_path,
        _format_payload_file_text(kind, message),
    )
    return payload_path


def build_codex_context_message(
    *,
    project_json: Optional[Path],
    guide_path: Optional[Path],
    attachments: Optional[Iterable[Path | str]] = None,
    max_project_json_chars: int = 30_000,
    max_guide_chars: int = 12_000,
) -> str:
    parts: list[str] = []
    attachment_paths = _normalize_attachment_paths(attachments)
    if attachment_paths:
        parts.append(
            "attached_files:\n"
            + "\n".join(f"- {attachment}" for attachment in attachment_paths)
        )
    if guide_path is not None:
        parts.append(f"guide_path: {guide_path}")
        guide_text = _read_text_truncated(guide_path, max_guide_chars)
        if guide_text.strip():
            parts.append("guide:\n" + guide_text)
    if project_json is not None:
        parts.append(f"project_json: {project_json}")
        json_text = _read_text_truncated(project_json, max_project_json_chars)
        if json_text.strip():
            parts.append("project_json_content:\n" + json_text)
    return "\n\n".join(parts).strip()


def write_codex_chat_request(
    *,
    workspace: Path,
    message: str,
    project_json: Optional[Path],
    guide_path: Optional[Path],
    kind: str = "project_context",
    project_label: Optional[str] = None,
    attachments: Optional[Iterable[Path | str]] = None,
    composer_message: Optional[str] = None,
    screph_log_endpoint: Optional[str] = None,
    bridge_options: Optional[dict] = None,
    handoff: Optional[dict[str, Any]] = None,
    agent_handoff_v2: Optional[Mapping[str, Any]] = None,
    request_id: Optional[str] = None,
    attach_payload: bool = True,
) -> Optional[Path]:
    normalized_message = str(message or "").strip()
    if not normalized_message:
        raise ValueError("Codex VS Code request message is empty")
    normalized_composer_message = (
        str(composer_message or "").strip() or normalized_message
    )
    if (
        len(normalized_message.encode("utf-8"))
        + len(normalized_composer_message.encode("utf-8"))
        > CODEX_BRIDGE_MAX_REQUEST_BYTES
    ):
        raise ValueError(
            "Codex request text exceeds the request artifact size limit"
        )
    normalized_bridge_options = dict(bridge_options or {})
    if "auto_send_pending" in normalized_bridge_options:
        raise ValueError(
            "auto_send_pending is unsupported: Codex requests require "
            "an explicit user Send action"
        )
    normalized_request_id = str(request_id or "").strip() or new_codex_request_id()
    if not _SAFE_REQUEST_ID.fullmatch(normalized_request_id):
        raise ValueError("Codex request id contains unsafe filename characters")
    workspace_path = Path(workspace)
    selected_project_files = (_validated_handoff_attachment_paths(workspace_path, agent_handoff_v2)
                              if agent_handoff_v2 is not None else frozenset())
    raw_attachments = list(attachments or ())
    # The bridge treats project_json/guide_path as attachments for generic
    # requests even when the explicit attachments list is empty.
    normalized_input_attachments = _normalize_scoped_attachment_paths(
        (*raw_attachments, project_json, guide_path),
        workspace=workspace_path,
        selected_project_files=selected_project_files,
    )
    payload_size_bytes = 0
    if attach_payload:
        payload_size_bytes = len(
            _format_payload_file_text(kind, normalized_message).encode("utf-8")
        )
        if payload_size_bytes > CODEX_BRIDGE_MAX_ATTACHMENT_BYTES:
            raise ValueError(
                "Codex payload exceeds the per-file attachment size limit: "
                f"{payload_size_bytes} > {CODEX_BRIDGE_MAX_ATTACHMENT_BYTES}"
            )
    attachment_count = len(normalized_input_attachments) + int(attach_payload)
    if attachment_count > CODEX_BRIDGE_MAX_ATTACHMENT_COUNT:
        raise ValueError(
            "Codex request exceeds the attachment count limit: "
            f"{attachment_count} > {CODEX_BRIDGE_MAX_ATTACHMENT_COUNT}"
        )
    if any(
        Path(item).stat().st_size > CODEX_BRIDGE_MAX_ATTACHMENT_BYTES
        for item in normalized_input_attachments
    ):
        raise ValueError(
            "Codex attachment exceeds the per-file size limit "
            f"({CODEX_BRIDGE_MAX_ATTACHMENT_BYTES} bytes)"
        )
    provided_attachments = _normalize_scoped_attachment_paths(
        raw_attachments,
        workspace=workspace_path,
        selected_project_files=selected_project_files,
    )
    artifacts = ensure_codex_artifacts(workspace_path)
    payload_path = _write_payload_file(
        artifacts=artifacts,
        request_id=normalized_request_id,
        kind=kind,
        message=normalized_message,
    )
    attachment_values: list[Path | str] = list(provided_attachments)
    if attach_payload:
        attachment_values.insert(0, payload_path)
    bridge_attachment_values: list[Path | str] = list(attachment_values)
    bridge_attachment_values.extend(
        value for value in (guide_path, project_json) if value is not None
    )
    normalized_bridge_attachments = _normalize_scoped_attachment_paths(
        bridge_attachment_values,
        workspace=workspace_path,
        selected_project_files=selected_project_files,
    )
    payload = {
        "id": normalized_request_id,
        "op": "chat",
        "kind": kind,
        "source": "screph",
        "message": normalized_message,
        "composer_message": normalized_composer_message,
        "workspace": str(workspace_path),
        "project_json": str(project_json) if project_json is not None else None,
        "guide_path": str(guide_path) if guide_path is not None else None,
        "payload_path": str(payload_path),
        "attachments": _normalize_scoped_attachment_paths(
            attachment_values,
            workspace=workspace_path,
            selected_project_files=selected_project_files,
        ),
        "attachment_manifest": _build_attachment_manifest(
            normalized_bridge_attachments
        ),
    }
    normalized_project_label = _normalize_project_label(
        project_label,
        project_json=project_json,
    )
    if normalized_project_label:
        payload["project_label"] = normalized_project_label
    if handoff:
        payload["handoff"] = dict(handoff)
    if agent_handoff_v2 is not None:
        if not isinstance(agent_handoff_v2, Mapping):
            raise TypeError("agent_handoff_v2 must be an object")
        payload["agent_handoff_v2"] = dict(agent_handoff_v2)
    normalized_log_endpoint = str(screph_log_endpoint or "").strip()
    if normalized_log_endpoint:
        payload["screph_log_endpoint"] = normalized_log_endpoint
    if normalized_bridge_options:
        payload["bridge_options"] = normalized_bridge_options
    request_path = artifacts["requests"] / f"{normalized_request_id}.json"
    serialized = json.dumps(payload, ensure_ascii=False, indent=2)
    serialized_size = len(serialized.encode("utf-8"))
    if serialized_size > CODEX_BRIDGE_MAX_REQUEST_BYTES:
        try:
            payload_path.unlink(missing_ok=True)
        except Exception:
            logger.exception(
                "Failed to remove payload after oversized request rejection: %s",
                payload_path,
            )
        raise ValueError(
            "Codex request artifact exceeds the size limit: "
            f"{serialized_size} > {CODEX_BRIDGE_MAX_REQUEST_BYTES}"
        )
    _write_text_atomic(request_path, serialized)
    logger.info(
        "Codex VS Code request written: path=%s kind=%s payload=%s attachments=%s",
        request_path,
        kind,
        payload_path,
        len(payload["attachments"]),
    )
    return request_path
