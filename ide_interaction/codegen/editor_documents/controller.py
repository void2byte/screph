from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from .document_store import DocumentStore
from .file_io import read_editor_file
from .models import DiffPreviewSnapshot, DocumentSnapshot
from .write_guards import editor_write_guard

if TYPE_CHECKING:
    from ..editor_host.base import EditorHost


class EditorDocumentController:
    """Opens documents and previews; acknowledged writes belong to the workflow."""

    def __init__(self, *, host: EditorHost, store: DocumentStore) -> None:
        self.host = host
        self.store = store

    def documents(self) -> tuple[DocumentSnapshot, ...]:
        return self.host.documents()

    def active_snapshot(self) -> DocumentSnapshot | None:
        return self.host.snapshot()

    def open_path(
        self,
        path: Path | str,
        *,
        reload: bool = False,
        discard_dirty: bool = False,
    ) -> DocumentSnapshot:
        target = Path(path)
        with editor_write_guard(target):
            if not target.is_file():
                raise FileNotFoundError(target)
            existing = self.store.find_by_file_path(target)
            if existing is not None and not reload:
                return self.host.activate_document(existing.document_id)
            if existing is not None and existing.dirty and not discard_dirty:
                raise RuntimeError(
                    f"Refusing to reload a dirty document without an explicit discard: {target}"
                )
            return self.host.set_text(
                read_editor_file(target),
                file_path=target,
                clean=True,
            )

    def show_text(
        self,
        text: str,
        *,
        file_path: Path | str | None = None,
        clean: bool = True,
    ) -> DocumentSnapshot:
        return self.host.set_text(text, file_path=file_path, clean=clean)

    def activate(self, document_id: str) -> DocumentSnapshot:
        return self.host.activate_document(document_id)

    def close(
        self,
        document_id: str | None = None,
        *,
        discard_dirty: bool = False,
    ) -> DocumentSnapshot | None:
        return self.host.close_document(
            document_id,
            discard_dirty=discard_dirty,
        )

    def show_diff(
        self,
        *,
        original_text: str,
        modified_text: str,
        file_path: Path | str | None = None,
        language: str | None = None,
        title: str = "",
    ) -> DiffPreviewSnapshot:
        return self.host.show_diff(
            original_text=original_text,
            modified_text=modified_text,
            file_path=file_path,
            language=language,
            title=title,
        )

    def close_diff(self) -> DocumentSnapshot | None:
        return self.host.close_diff()
