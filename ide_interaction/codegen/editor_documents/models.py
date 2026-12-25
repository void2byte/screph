from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping


def normalize_document_path(file_path: Path | str | None) -> str | None:
    if file_path is None:
        return None
    try:
        return str(Path(file_path).resolve())
    except Exception:
        return str(file_path)


def document_uri_for_path(file_path: Path | str | None, *, fallback_id: str) -> str:
    normalized = normalize_document_path(file_path)
    if not normalized:
        return f"screph-codegen://documents/{fallback_id}"
    try:
        return Path(normalized).as_uri()
    except Exception:
        safe_path = normalized.replace("\\", "/")
        return f"file:///{safe_path}"


def infer_language_from_path(file_path: Path | str | None) -> str:
    suffix = ""
    if file_path is not None:
        try:
            suffix = Path(file_path).suffix.lower()
        except Exception:
            suffix = ""
    if suffix == ".py":
        return "python"
    if suffix == ".json":
        return "json"
    if suffix in {".md", ".markdown"}:
        return "markdown"
    return "plaintext"


@dataclass(frozen=True)
class EditorSelectionSnapshot:
    document_id: str
    uri: str
    file_path: str | None
    selected_text: str
    start: int | None = None
    end: int | None = None
    version: int = 0


@dataclass(frozen=True)
class DocumentSnapshot:
    document_id: str
    uri: str
    file_path: str | None
    language: str
    saved_text: str
    current_text: str
    dirty: bool
    version: int
    selection: EditorSelectionSnapshot | None = None
    diagnostics: tuple[Mapping[str, Any], ...] = ()
    decorations: tuple[Mapping[str, Any], ...] = ()


@dataclass
class DocumentSession:
    document_id: str
    uri: str
    file_path: str | None
    language: str
    saved_text: str = ""
    current_text: str = ""
    dirty: bool = False
    version: int = 0
    selection: EditorSelectionSnapshot | None = None
    diagnostics: list[dict[str, Any]] = field(default_factory=list)
    decorations: list[dict[str, Any]] = field(default_factory=list)

    def snapshot(self) -> DocumentSnapshot:
        return DocumentSnapshot(
            document_id=self.document_id,
            uri=self.uri,
            file_path=self.file_path,
            language=self.language,
            saved_text=self.saved_text,
            current_text=self.current_text,
            dirty=self.dirty,
            version=self.version,
            selection=self.selection,
            diagnostics=tuple(dict(item) for item in self.diagnostics),
            decorations=tuple(dict(item) for item in self.decorations),
        )


@dataclass(frozen=True)
class DiffPreviewSnapshot:
    preview_id: str
    title: str
    file_path: str | None
    language: str
    original_uri: str
    modified_uri: str
    original_text: str
    modified_text: str
