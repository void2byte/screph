"""Explicit user-created links, stored separately from the disposable index."""
from __future__ import annotations

from dataclasses import asdict
import json
from pathlib import Path

from .contracts import CodeAnchor, CodeLink, ObjectRef, SourceRange

MANUAL_LINKS_PATH = ".screph/object_links.json"
SCHEMA = "screph.object_code_links.v1"


def read_manual_links(root: Path, project_id: str, issues: list[str]) -> tuple[CodeLink, ...]:
    from .index import contained_path, read_json
    try:
        path = contained_path(root, MANUAL_LINKS_PATH)
        if not path.exists():
            return ()
        payload = read_json(path)
        if payload.get("schema_version") != SCHEMA or payload.get("project_id") != project_id:
            raise ValueError("Manual links belong to another project/version")
        rows = payload["links"]
        if not isinstance(rows, list) or len(rows) > 2000:
            raise ValueError("Manual link limit exceeded")
        result = []
        for row in rows:
            ref = ObjectRef.from_dict(row["object_ref"])
            if ref.project_id != project_id:
                raise ValueError("Foreign manual object reference")
            anchor = row["anchor"]
            result.append(CodeLink(ref, CodeAnchor(anchor["path"], SourceRange(**anchor["range"]),
                                                   anchor["text_sha256"], anchor.get("excerpt", "")),
                                   "manual", "manual"))
        return tuple(result)
    except (OSError, ValueError, KeyError, TypeError) as error:
        issues.append(f"{MANUAL_LINKS_PATH}: {error}")
        return ()


def save_manual_link(root: Path, link: CodeLink, *, remove: bool = False) -> None:
    from .index import contained_path, read_bounded
    from ..editor_documents import atomic_write_editor_file
    from ..editor_documents.write_guards import EditorFileOperationError, editor_write_guard
    path = contained_path(root, MANUAL_LINKS_PATH)
    with editor_write_guard(path) as dirty:
        if dirty:
            raise EditorFileOperationError("dirty_buffer", "Save the modified object-links document first")
        before = read_bounded(path) if path.exists() else None
        issues = []
        existing = read_manual_links(root, link.object_ref.project_id, issues)
        if issues:
            raise ValueError(issues[0])
        links = {item.key: item for item in existing}
        if remove:
            links = {key: item for key, item in links.items()
                     if not (item.object_ref == link.object_ref and item.anchor.path == link.anchor.path
                             and item.anchor.excerpt == link.anchor.excerpt)}
        else:
            if not link.anchor.excerpt or len(link.anchor.excerpt) > 8192:
                raise ValueError("Select a non-empty code fragment of at most 8192 characters")
            links[link.key] = link
        if len(links) > 2000:
            raise ValueError("Manual link limit exceeded")
        payload = {"schema_version": SCHEMA, "project_id": link.object_ref.project_id,
                   "links": [{"object_ref": item.object_ref.to_dict(), "anchor": asdict(item.anchor)}
                             for item in links.values()]}
        content = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
        if len(content.encode("utf-8")) > 2 * 1024 * 1024:
            raise ValueError("Manual link byte limit exceeded")
        def unchanged():
            now = read_bounded(path) if path.exists() else None
            if now != before:
                raise ValueError("Object links changed during publication; refresh and retry")
        atomic_write_editor_file(path, content, before_publish=unchanged)
