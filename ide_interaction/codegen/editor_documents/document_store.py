from __future__ import annotations

from pathlib import Path
from dataclasses import replace
import os
from typing import Any, Iterable, Mapping

from .write_guards import publishes_editor_state

from .models import (
    DiffPreviewSnapshot,
    DocumentSession,
    DocumentSnapshot,
    EditorSelectionSnapshot,
    document_uri_for_path,
    infer_language_from_path,
    normalize_document_path,
)


class DirtyDocumentError(RuntimeError):
    """Raised when a destructive document operation needs an explicit decision."""

    def __init__(self, snapshot: DocumentSnapshot) -> None:
        self.snapshot = snapshot
        super().__init__(f"Document has unsaved changes: {snapshot.document_id}")


class DocumentConflictError(RuntimeError):
    """Raised when save-as would alias another open document."""


class DocumentStore:
    """State owner for code editor documents independent of the current UI widget."""

    def __init__(self) -> None:
        self._documents: dict[str, DocumentSession] = {}
        self._active_document_id: str | None = None
        self._virtual_counter = 0
        self._diff_counter = 0
        self._diff_preview: DiffPreviewSnapshot | None = None

    @property
    def active_document_id(self) -> str | None:
        return self._active_document_id

    def document_id_for_file(self, file_path: Path | str) -> str:
        normalized = normalize_document_path(file_path) or str(file_path)
        return f"file:{os.path.normcase(normalized)}"

    def _new_virtual_document_id(self) -> str:
        self._virtual_counter += 1
        return f"virtual:{self._virtual_counter}"

    @publishes_editor_state
    def open_document(
        self,
        text: str,
        *,
        file_path: Path | str | None = None,
        clean: bool = True,
        language: str | None = None,
        document_id: str | None = None,
    ) -> DocumentSnapshot:
        normalized_path = normalize_document_path(file_path)
        resolved_document_id = str(document_id or "").strip()
        if not resolved_document_id:
            if normalized_path:
                resolved_document_id = self.document_id_for_file(normalized_path)
            else:
                resolved_document_id = self._new_virtual_document_id()

        lang = language or infer_language_from_path(normalized_path)
        current_text = str(text or "")
        existing = self._documents.get(resolved_document_id)
        saved_text = current_text if clean else (
            existing.saved_text
            if existing is not None and existing.file_path == normalized_path
            else ""
        )
        next_version = int(existing.version) + 1 if existing is not None else 1
        session = DocumentSession(
            document_id=resolved_document_id,
            uri=document_uri_for_path(
                normalized_path,
                fallback_id=resolved_document_id,
            ),
            file_path=normalized_path,
            language=lang,
            saved_text=saved_text,
            current_text=current_text,
            dirty=not clean and (existing is None or current_text != saved_text),
            version=next_version,
            diagnostics=list(existing.diagnostics) if existing is not None else [],
            decorations=list(existing.decorations) if existing is not None else [],
        )
        self._documents[resolved_document_id] = session
        self._active_document_id = resolved_document_id
        self._diff_preview = None
        return session.snapshot()

    def snapshots(self) -> tuple[DocumentSnapshot, ...]:
        return tuple(session.snapshot() for session in self._documents.values())

    @publishes_editor_state
    def reconcile_file_operation(
        self, source: Path, destination: Path | None,
    ) -> tuple[tuple[DocumentSnapshot, DocumentSnapshot], ...]:
        """Rebind renamed buffers; retain removed open documents as drafts.

        Even a host-clean buffer may have newer text in the browser process.
        The frontend transfers that text before disposing the old URI model.
        """
        changes = []
        rewritten = {}
        source = Path(source)
        for document_id, session in self._documents.items():
            try:
                relative = Path(session.file_path).relative_to(source) if session.file_path else None
            except ValueError:
                relative = None
            if relative is None:
                rewritten[document_id] = session
                continue
            previous = session.snapshot()
            new_path = str(destination / relative) if destination is not None else None
            new_id = self.document_id_for_file(new_path) if new_path else self._new_virtual_document_id()
            # A late host-created document at the destination must not be lost.
            if new_id != document_id and new_id in self._documents:
                new_path = None
                new_id = self._new_virtual_document_id()
            session.document_id = new_id
            session.file_path = new_path
            session.uri = document_uri_for_path(new_path, fallback_id=new_id)
            session.language = infer_language_from_path(new_path) if new_path else session.language
            session.version += 1
            session.diagnostics = []
            session.decorations = []
            if new_path is None:
                session.dirty = True
                session.saved_text = ""
            if session.selection is not None:
                session.selection = replace(session.selection, document_id=new_id, uri=session.uri,
                                            file_path=new_path, version=session.version)
            rewritten[new_id] = session
            if self._active_document_id == document_id:
                self._active_document_id = new_id
            changes.append((previous, session.snapshot()))
        self._documents = rewritten
        if self._active_document_id not in rewritten:
            self._active_document_id = next(reversed(rewritten), None)
        if changes:
            self._diff_preview = None
        return tuple(changes)

    def document_snapshot(self, document_id: str) -> DocumentSnapshot | None:
        session = self._documents.get(str(document_id or ""))
        return session.snapshot() if session is not None else None

    def find_by_file_path(self, file_path: Path | str) -> DocumentSnapshot | None:
        return self.document_snapshot(self.document_id_for_file(file_path))

    def activate_document(self, document_id: str) -> DocumentSnapshot:
        resolved = str(document_id or "").strip()
        session = self._documents.get(resolved)
        if session is None:
            raise KeyError(f"Unknown document: {resolved}")
        self._active_document_id = resolved
        self._diff_preview = None
        return session.snapshot()

    @publishes_editor_state
    def close_document(
        self,
        document_id: str | None = None,
        *,
        discard_dirty: bool = False,
    ) -> tuple[DocumentSnapshot, DocumentSnapshot | None]:
        resolved = str(document_id or self._active_document_id or "").strip()
        session = self._documents.get(resolved)
        if session is None:
            raise KeyError(f"Unknown document: {resolved}")
        closed = session.snapshot()
        if closed.dirty and not discard_dirty:
            raise DirtyDocumentError(closed)

        document_ids = list(self._documents)
        closed_index = document_ids.index(resolved)
        self._documents.pop(resolved)
        if self._active_document_id == resolved:
            remaining_ids = list(self._documents)
            if remaining_ids:
                next_index = min(closed_index, len(remaining_ids) - 1)
                self._active_document_id = remaining_ids[next_index]
            else:
                self._active_document_id = None
        self._diff_preview = None
        return closed, self.snapshot()

    def active_session(self) -> DocumentSession | None:
        if not self._active_document_id:
            return None
        return self._documents.get(self._active_document_id)

    def snapshot(self, document_id: str | None = None) -> DocumentSnapshot | None:
        session = (
            self._documents.get(str(document_id))
            if document_id is not None
            else self.active_session()
        )
        if session is None:
            return None
        return session.snapshot()

    def active_text(self) -> str:
        session = self.active_session()
        return session.current_text if session is not None else ""

    def active_file_path(self) -> str | None:
        session = self.active_session()
        return session.file_path if session is not None else None

    def active_dirty(self) -> bool:
        session = self.active_session()
        return bool(session and session.dirty)

    def update_active_text(self, text: str) -> DocumentSnapshot:
        return self.update_document_text(self._active_document_id, text)

    @publishes_editor_state
    def update_document_text(
        self,
        document_id: str | None,
        text: str,
    ) -> DocumentSnapshot:
        session = self._documents.get(str(document_id or ""))
        if session is None:
            if document_id:
                return self.open_document(
                    str(text or ""),
                    clean=False,
                    document_id=str(document_id),
                )
            return self.open_document(str(text or ""), clean=False)
        session.current_text = str(text or "")
        session.dirty = session.current_text != session.saved_text
        session.version += 1
        return session.snapshot()

    @publishes_editor_state
    def sync_document(
        self,
        *,
        document_id: str | None,
        text: str,
        file_path: Path | str | None = None,
        language: str | None = None,
        clean: bool,
    ) -> DocumentSnapshot:
        resolved = str(document_id or self._active_document_id or "").strip()
        session = self._documents.get(resolved)
        if session is None:
            return self.open_document(
                text,
                file_path=file_path,
                language=language,
                clean=clean,
                document_id=resolved or None,
            )
        session.current_text = str(text or "")
        if clean:
            session.saved_text = session.current_text
        session.dirty = not clean and session.current_text != session.saved_text
        session.version += 1
        return session.snapshot()

    @publishes_editor_state
    def mark_active_clean(
        self,
        *,
        file_path: Path | str | None = None,
        text: str | None = None,
    ) -> DocumentSnapshot:
        return self._mark_saved(self._active_document_id, file_path=file_path, text=text, replace_current=True)

    @publishes_editor_state
    def mark_document_saved(self, document_id: str, *, file_path: Path | str, text: str) -> DocumentSnapshot:
        """Record bytes actually saved without erasing text typed afterwards."""
        if document_id not in self._documents:
            raise KeyError(f"Unknown document: {document_id}")
        return self._mark_saved(document_id, file_path=file_path, text=text, replace_current=False)

    def _mark_saved(self, document_id, *, file_path, text, replace_current):
        session = self._documents.get(document_id)
        current_text = str(text if text is not None else self.active_text())
        if session is None:
            return self.open_document(current_text, file_path=file_path, clean=True)
        if file_path is not None:
            normalized_path = normalize_document_path(file_path)
            if not normalized_path:
                raise ValueError("A file-backed document requires a non-empty path.")
            next_document_id = self.document_id_for_file(normalized_path)
            conflict = self._documents.get(next_document_id)
            if conflict is not None and conflict is not session:
                raise DocumentConflictError(
                    f"Target file is already open: {normalized_path}"
                )
            previous_document_id = session.document_id
            session.document_id = next_document_id
            session.uri = document_uri_for_path(
                normalized_path,
                fallback_id=next_document_id,
            )
            session.file_path = normalized_path
            session.language = infer_language_from_path(normalized_path)
            if session.selection is not None:
                session.selection = None
            if previous_document_id != next_document_id:
                session.diagnostics = []
                session.decorations = []
                reordered: dict[str, DocumentSession] = {}
                for current_id, current_session in self._documents.items():
                    if current_id == previous_document_id:
                        reordered[next_document_id] = session
                    else:
                        reordered[current_id] = current_session
                self._documents = reordered
                if self._active_document_id == previous_document_id:
                    self._active_document_id = next_document_id
        if replace_current:
            session.current_text = current_text
        session.saved_text = current_text
        session.dirty = session.current_text != session.saved_text
        session.version += 1
        return session.snapshot()

    def set_active_selection(
        self,
        *,
        selected_text: str,
        start: int | None = None,
        end: int | None = None,
        document_id: str | None = None,
    ) -> EditorSelectionSnapshot | None:
        session = (
            self._documents.get(str(document_id))
            if document_id is not None
            else self.active_session()
        )
        if session is None:
            return None
        selection = EditorSelectionSnapshot(
            document_id=session.document_id,
            uri=session.uri,
            file_path=session.file_path,
            selected_text=str(selected_text or ""),
            start=start,
            end=end,
            version=session.version,
        )
        session.selection = selection
        return selection

    def set_diagnostics(
        self,
        document_id: str,
        diagnostics: Iterable[Mapping[str, Any]],
    ) -> DocumentSnapshot:
        session = self._require_session(document_id)
        session.diagnostics = [dict(item) for item in diagnostics]
        return session.snapshot()

    def set_decorations(
        self,
        document_id: str,
        decorations: Iterable[Mapping[str, Any]],
    ) -> DocumentSnapshot:
        session = self._require_session(document_id)
        session.decorations = [dict(item) for item in decorations]
        return session.snapshot()

    @property
    def diff_preview(self) -> DiffPreviewSnapshot | None:
        return self._diff_preview

    def open_diff_preview(
        self,
        *,
        original_text: str,
        modified_text: str,
        file_path: Path | str | None = None,
        language: str | None = None,
        title: str = "",
    ) -> DiffPreviewSnapshot:
        self._diff_counter += 1
        preview_id = f"diff:{self._diff_counter}"
        normalized_path = normalize_document_path(file_path)
        resolved_language = language or infer_language_from_path(normalized_path)
        preview = DiffPreviewSnapshot(
            preview_id=preview_id,
            title=str(title or ""),
            file_path=normalized_path,
            language=resolved_language,
            original_uri=f"screph-codegen://diff/{self._diff_counter}/original",
            modified_uri=f"screph-codegen://diff/{self._diff_counter}/modified",
            original_text=str(original_text or ""),
            modified_text=str(modified_text or ""),
        )
        self._diff_preview = preview
        return preview

    def close_diff_preview(self) -> DocumentSnapshot | None:
        self._diff_preview = None
        return self.snapshot()

    def _require_session(self, document_id: str) -> DocumentSession:
        resolved = str(document_id or "").strip()
        session = self._documents.get(resolved)
        if session is None:
            raise KeyError(f"Unknown document: {resolved}")
        return session
