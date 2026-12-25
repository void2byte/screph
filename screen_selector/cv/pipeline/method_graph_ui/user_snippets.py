from __future__ import annotations

from dataclasses import dataclass
import json
import logging
import re
from pathlib import Path
from typing import Any, Mapping

from screen_selector.selector.persistence.artifact_refs import sanitize_artifact_part
from utils.file_publication import write_json_atomic

from .clipboard import (
    MethodFlowClipboardPackage,
    deserialize_clipboard_package,
    serialize_clipboard_package,
)
from .snippets import MethodFlowSnippet

logger = logging.getLogger(__name__)

USER_SNIPPET_JSON_ROLE = "cv_method_flow_user_snippet"
USER_SNIPPET_VERSION = 1


@dataclass(frozen=True)
class UserMethodFlowSnippetRecord:
    snippet: MethodFlowSnippet
    package: MethodFlowClipboardPackage
    path: Path


def user_method_flow_snippet_path(snippets_dir: str | Path, snippet_id: str) -> Path:
    """Resolve the exact reviewed destination without creating directories."""
    normalized_id = _normalize_snippet_id(snippet_id)
    if not normalized_id:
        raise ValueError("User method-flow snippet_id must not be empty")
    return Path(snippets_dir).expanduser().resolve() / sanitize_artifact_part(
        f"{normalized_id}.json", fallback="snippet.json")


def save_user_method_flow_snippet(
    *,
    snippets_dir: str | Path,
    snippet_id: str,
    title: str,
    package: MethodFlowClipboardPackage,
    category: str = "user",
    description: str = "",
    keywords: tuple[str, ...] = (),
    overwrite: bool = False,
) -> UserMethodFlowSnippetRecord:
    normalized_id = _normalize_snippet_id(snippet_id)
    if not normalized_id:
        raise ValueError("User method-flow snippet_id must not be empty")
    if package is None or not list(package.nodes or ()):
        raise ValueError("User method-flow snippet must contain at least one node")
    path = user_method_flow_snippet_path(snippets_dir, snippet_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and not overwrite:
        raise FileExistsError(f"User method-flow snippet already exists: {normalized_id}")
    payload = {
        "json_role": USER_SNIPPET_JSON_ROLE,
        "version": USER_SNIPPET_VERSION,
        "snippet": {
            "snippet_id": normalized_id,
            "title": str(title or normalized_id).strip() or normalized_id,
            "category": str(category or "user").strip() or "user",
            "description": str(description or "").strip(),
            "keywords": [str(item) for item in keywords if str(item or "").strip()],
            "export_policy": "",
            "output_kind": "",
        },
        "package": serialize_clipboard_package(package),
    }
    # The check above already refused an existing fragment the caller did not agree to replace.
    write_json_atomic(path, payload, overwrite=True)
    return _record_from_payload(path, payload)


def load_user_method_flow_snippets(
    snippets_dir: str | Path,
) -> dict[str, UserMethodFlowSnippetRecord]:
    root = Path(snippets_dir).expanduser()
    if not root.exists():
        return {}
    if not root.is_dir():
        raise NotADirectoryError(f"User method-flow snippets path is not a directory: {root}")
    records: dict[str, UserMethodFlowSnippetRecord] = {}
    for path in sorted(root.glob("*.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            record = _record_from_payload(path, payload)
        except Exception as exc:
            logger.error("cv.method_flow.user_snippet_load_failed path=%s error=%s", path, exc)
            continue
        records[record.snippet.snippet_id] = record
    return records


def read_user_method_flow_snippet(path: str | Path) -> UserMethodFlowSnippetRecord:
    source = Path(path)
    if source.stat().st_size > 8 * 1024 * 1024:
        raise ValueError("Graph fragment exceeds 8 MiB.")
    return _record_from_payload(source, json.loads(source.read_text(encoding="utf-8")))


def _record_from_payload(
    path: Path,
    payload: Mapping[str, Any],
) -> UserMethodFlowSnippetRecord:
    if not isinstance(payload, Mapping):
        raise ValueError("User method-flow snippet must be an object")
    if str(payload.get("json_role") or "") != USER_SNIPPET_JSON_ROLE:
        raise ValueError("Invalid user method-flow snippet json_role")
    snippet_payload = payload.get("snippet")
    package_payload = payload.get("package")
    if not isinstance(snippet_payload, Mapping):
        raise ValueError("User method-flow snippet metadata must be an object")
    package = deserialize_clipboard_package(package_payload)
    if package is None:
        raise ValueError("User method-flow snippet package is invalid")
    snippet_id = _normalize_snippet_id(snippet_payload.get("snippet_id"))
    if not snippet_id:
        raise ValueError("User method-flow snippet_id must not be empty")
    snippet = MethodFlowSnippet(
        snippet_id=snippet_id,
        title=str(snippet_payload.get("title") or snippet_id).strip() or snippet_id,
        category=str(snippet_payload.get("category") or "user").strip() or "user",
        description=str(snippet_payload.get("description") or "").strip(),
        keywords=tuple(
            str(item)
            for item in list(snippet_payload.get("keywords") or [])
            if str(item or "").strip()
        ),
        export_policy=str(snippet_payload.get("export_policy") or "").strip(),
        output_kind=str(snippet_payload.get("output_kind") or "").strip(),
    )
    return UserMethodFlowSnippetRecord(snippet=snippet, package=package, path=Path(path))


def _normalize_snippet_id(value: object) -> str:
    text = str(value or "").strip().lower()
    text = re.sub(r"[^a-z0-9_-]+", "_", text)
    text = re.sub(r"_+", "_", text).strip("_-")
    return text[:80]
