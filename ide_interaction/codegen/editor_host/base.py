from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Mapping, Protocol, Sequence

from ..editor_documents.models import DiffPreviewSnapshot, DocumentSnapshot
from .configuration import (
    MonacoEditorConfiguration,
    MonacoLanguageServiceCapability,
)

if TYPE_CHECKING:
    from .document_checkpoint import DocumentCheckpointService
    from .monaco_bridge import MonacoBridge


class EditorHost(Protocol):
    """UI-facing editor contract implemented by the mandatory Monaco editor host."""

    bridge: MonacoBridge
    checkpoints: DocumentCheckpointService

    def saved_document_action(self, previous: DocumentSnapshot, snapshot: DocumentSnapshot) -> dict:
        """Publish a saved binding and retire the previous LSP URI when needed."""

    def initialize(self) -> DocumentSnapshot:
        """Import current widget state into the document store."""

    def configure_editor(
        self,
        configuration: MonacoEditorConfiguration,
    ) -> MonacoEditorConfiguration:
        """Apply the typed editor configuration to the single Monaco host."""

    def set_navigation_labels(
        self,
        *,
        show_linked_objects: str | None = None,
    ) -> None:
        """Apply Python-owned labels for explicit domain navigation actions."""

    def set_navigation_links(
        self,
        document_id: str,
        links: Sequence[Mapping[str, Any]],
        *,
        expected_version: int,
    ) -> None:
        """Publish version-bound, line-grouped Canvas navigation lenses."""

    def retranslate_ui(self) -> None:
        """Reapply host-owned translated labels after the application language changes."""

    def language_service_capabilities(
        self,
    ) -> tuple[MonacoLanguageServiceCapability, ...]:
        """Return the explicit language-service capability catalog."""

    def set_workspace_root(self, workspace_root: Path | str) -> None:
        """Restart workspace-bound external language services when required."""

    def language_service_diagnostics(self) -> tuple[dict[str, Any], ...]:
        """Return current external language-server lifecycle states."""

    def close_language_services(self, *, done: Callable[[], None] | None = None) -> None:
        """Close external servers and acknowledge after their processes finish."""

    def snapshot(self) -> DocumentSnapshot | None:
        """Return the active document snapshot, if any."""

    def documents(self) -> tuple[DocumentSnapshot, ...]:
        """Return every open document in stable tab order."""

    def activate_document(self, document_id: str) -> DocumentSnapshot:
        """Activate an already-open document and display its Monaco model."""

    def reveal_range(
        self,
        document_id: str,
        start_line: int,
        start_column: int,
        end_line: int,
        end_column: int,
        *,
        expected_version: int | None = None,
        focus: bool = True,
    ) -> int:
        """Reveal an exact UTF-16, one-based, end-exclusive range asynchronously."""

    def close_document(
        self,
        document_id: str | None = None,
        *,
        discard_dirty: bool = False,
    ) -> DocumentSnapshot | None:
        """Close a document and display the next active model, if any."""

    def reconcile_file_operation(self, source: Path, destination: Path | None) -> None:
        """Rebind or close affected models after a committed structural operation."""

    def current_text(self) -> str:
        """Return active document text without exposing the concrete editor widget."""

    def current_file_path(self) -> Path | None:
        """Return the active document file path, if the document is file-backed."""

    def set_text(
        self,
        text: str,
        *,
        file_path: Path | str | None = None,
        clean: bool = True,
    ) -> DocumentSnapshot:
        """Replace editor text and open/update the active document."""

    def bind_file(
        self,
        file_path: Path | str | None,
        *,
        text: str,
    ) -> DocumentSnapshot:
        """Mark the active document as clean and optionally bind it to a file."""

    def capture_selection(self) -> str:
        """Capture selected text into the document store and return it."""

    def is_bound_to_path(self, file_path: Path | str | None) -> bool:
        """Return whether the active document is bound to the given file path."""

    def set_diagnostics(
        self,
        document_id: str,
        diagnostics: Sequence[Mapping[str, Any]],
    ) -> DocumentSnapshot:
        """Replace diagnostics for one document and publish them to Monaco."""

    def set_decorations(
        self,
        document_id: str,
        decorations: Sequence[Mapping[str, Any]],
    ) -> DocumentSnapshot:
        """Replace decorations for one document and publish them to Monaco."""

    def show_diff(
        self,
        *,
        original_text: str,
        modified_text: str,
        file_path: Path | str | None = None,
        language: str | None = None,
        title: str = "",
    ) -> DiffPreviewSnapshot:
        """Display an immutable Monaco diff preview."""

    def close_diff(self) -> DocumentSnapshot | None:
        """Close the diff preview and restore the active document."""
