from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Dict, Optional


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
    try:
        text = path.read_text(encoding="utf-8")
    except Exception:
        return ""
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
) -> Optional[Path]:
    try:
        artifacts = ensure_pearai_artifacts(workspace)
        request_id = datetime.utcnow().strftime("%Y%m%d_%H%M%S_%f")
        payload = {
            "id": request_id,
            "op": "chat",
            "kind": kind,
            "source": "screph",
            "message": message,
            "project_json": str(project_json) if project_json is not None else None,
            "guide_path": str(guide_path) if guide_path is not None else None,
        }
        request_path = artifacts["requests"] / f"{request_id}.json"
        request_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return request_path
    except Exception:
        return None
