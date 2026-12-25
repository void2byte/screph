from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path
import tempfile
from typing import Any, Dict, Iterable, Optional
from uuid import uuid4

logger = logging.getLogger(__name__)


def ensure_pearai_artifacts(workspace: Path) -> Dict[str, Path]:
    base = Path(workspace) / "pearai_artifacts"
    requests_dir = base / "requests"
    responses_dir = base / "responses"
    patches_dir = base / "patches"
    requests_dir.mkdir(parents=True, exist_ok=True)
    responses_dir.mkdir(parents=True, exist_ok=True)
    patches_dir.mkdir(parents=True, exist_ok=True)
    return {
        "base": base,
        "requests": requests_dir,
        "responses": responses_dir,
        "patches": patches_dir,
    }


def _read_text_truncated(path: Path, max_chars: int) -> str:
    with path.open("r", encoding="utf-8") as stream:
        text = stream.read(max_chars + 1) if max_chars > 0 else stream.read()
    if max_chars > 0 and len(text) > max_chars:
        return text[:max_chars] + "\n..."
    return text


def build_pearai_context_message(
    *,
    project_json: Optional[Path],
    guide_path: Optional[Path],
    max_project_json_chars: int = 30_000,
    max_guide_chars: int = 12_000,
) -> str:
    parts: list[str] = []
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


def write_pearai_chat_request(
    *,
    workspace: Path,
    message: str,
    project_json: Optional[Path],
    guide_path: Optional[Path],
    kind: str = "project_context",
    attachments: Optional[Iterable[Path | str]] = None,
    handoff: Optional[dict[str, Any]] = None,
) -> Optional[Path]:
    try:
        if not isinstance(message, str) or not message.strip():
            raise ValueError("PearAI request requires a non-empty message")
        if kind not in {"project_context", "generate_code"}:
            raise ValueError(f"Unsupported PearAI request kind: {kind!r}")
        artifacts = ensure_pearai_artifacts(workspace)
        request_id = f"{datetime.now(timezone.utc):%Y%m%d_%H%M%S_%f}_{uuid4().hex}"
        payload = {
            "id": request_id,
            "op": "chat",
            "kind": kind,
            "source": "screph",
            "message": message,
            "project_json": str(project_json) if project_json is not None else None,
            "guide_path": str(guide_path) if guide_path is not None else None,
            "attachments": [str(Path(item)) for item in list(attachments or ())],
        }
        if handoff:
            payload["handoff"] = dict(handoff)
        request_path = artifacts["requests"] / f"{request_id}.json"
        temporary_path = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=artifacts["requests"],
                prefix=".request-", suffix=".tmp", delete=False,
            ) as stream:
                temporary_path = Path(stream.name)
                json.dump(payload, stream, ensure_ascii=False, indent=2)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary_path, request_path)
        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)
        return request_path
    except Exception:
        logger.exception("Failed to publish PearAI request in %s", workspace)
        return None
