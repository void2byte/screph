from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

from screen_selector.selector.persistence.artifact_refs import sanitize_artifact_part


def _resolve_run_ref(ref: str, *, run_ref: str, root: Path) -> Path:
    text = str(ref or "").strip()
    if not text:
        raise ValueError("Ground robotics run artifact_ref is required.")
    path = Path(text)
    root_path = root.resolve()
    if path.is_absolute():
        resolved = path.resolve()
    else:
        run_path = root / run_ref
        resolved = (run_path.parent / path).resolve()
    if resolved != root_path and root_path not in resolved.parents:
        raise ValueError(f"Ground robotics run artifact_ref escapes store root: {ref}")
    return resolved


def _read_jsonl_objects(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise ValueError(f"Invalid ground robotics JSONL artifact: {path}") from exc
    for index, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(
                f"Invalid ground robotics JSONL artifact row {index}: {path}"
            ) from exc
        if not isinstance(payload, dict):
            raise ValueError(
                f"Ground robotics JSONL artifact row {index} must be an object: {path}"
            )
        rows.append(payload)
    return rows


def _resolve_store_ref(ref: str, *, root: Path) -> Path:
    text = str(ref or "").strip()
    if not text:
        raise ValueError("Ground robotics export artifact_ref is required.")
    path = Path(text)
    root_path = root.resolve()
    resolved = path.resolve() if path.is_absolute() else (root / path).resolve()
    if resolved != root_path and root_path not in resolved.parents:
        raise ValueError(
            f"Ground robotics export artifact_ref escapes store root: {ref}"
        )
    return resolved


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False)
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_text(text + "\n", encoding="utf-8")
    temporary.replace(path)


def _read_json_object(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Invalid ground robotics JSON artifact: {path}") from exc
    if not isinstance(payload, dict):
        raise ValueError(f"Ground robotics JSON artifact must be an object: {path}")
    return payload


def _relative(path: Path, root: Path) -> str:
    return Path(os.path.relpath(path, root)).as_posix()


def _safe_filename(value: str) -> str:
    return sanitize_artifact_part(value, fallback="source")
