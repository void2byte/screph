from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from PySide6.QtCore import QCoreApplication

from ..editor_documents import DiffPreviewSnapshot, DocumentSnapshot, DocumentStore
from .configuration import (
    MonacoEditorConfiguration,
    MonacoLanguageServiceCapability,
    MonacoLanguageServiceRegistry,
)
from .external_lsp import (
    ExternalLspProvider,
    MonacoExternalLspController,
    build_python_lsp_provider,
)
from .monaco_bridge import MonacoBridge
from .monaco_qt_bridge import MonacoQtBridge
from .document_checkpoint import DocumentCheckpointService
from .selection_capture import SelectionCaptureService
from .monaco_widget import inspect_monaco_widget_prerequisites
from .qtwebengine import qtwebengine_available


class MonacoEditorHost:
    """EditorHost implementation backed by the Python/Monaco bridge contract."""

    def __init__(
        self,
        *,
        editor: Any,
        document_store: DocumentStore,
        language_service_registry: MonacoLanguageServiceRegistry | None = None,
        workspace_root: Path | str | None = None,
        external_lsp_controller: MonacoExternalLspController | None = None,
    ) -> None:
        if not self.is_available():
            raise RuntimeError("QtWebEngine is not available; Monaco editor host cannot start.")
        self.editor = editor
        self.document_store = document_store
        self.bridge = MonacoBridge(document_store=document_store)
        self._configuration = MonacoEditorConfiguration()
        provider = build_python_lsp_provider()
        providers: tuple[ExternalLspProvider, ...] = (
            (provider,) if provider is not None else ()
        )
        self._language_service_registry = (
            language_service_registry
            or MonacoLanguageServiceRegistry(external_providers=providers)
        )
        self.qt_bridge = MonacoQtBridge(monaco_bridge=self.bridge)
        self._next_reveal_request_id = 0
        self.checkpoints = DocumentCheckpointService(self)
        self.selection_captures = SelectionCaptureService(self)
        self._external_lsp = external_lsp_controller
        if self._external_lsp is None and providers:
            self._external_lsp = MonacoExternalLspController(
                editor=editor,
                providers=providers,
                workspace_root=Path(workspace_root or Path.cwd()),
                parent=self.qt_bridge,
            )
        if self._external_lsp is not None:
            self.qt_bridge.event_received.connect(
                self._external_lsp.handle_bridge_event
            )
        self._attach_qt_bridge()

    @classmethod
    def is_available(cls) -> bool:
        return qtwebengine_available()

    @classmethod
    def is_ready(cls) -> bool:
        return inspect_monaco_widget_prerequisites(
            import_qtwebengine_if_needed=False,
        ).ready_for_runtime

    def initialize(self) -> DocumentSnapshot:
        self._dispatch_configuration()
        self.retranslate_ui()
        snapshot = self.document_store.snapshot()
        if snapshot is None:
            snapshot = self.document_store.open_document("", clean=True)
        self._dispatch_command(self.bridge.open_document_command(snapshot))
        self._publish_document_annotations(snapshot)
        return snapshot

    def configure_editor(
        self,
        configuration: MonacoEditorConfiguration,
    ) -> MonacoEditorConfiguration:
        if not isinstance(configuration, MonacoEditorConfiguration):
            raise TypeError(
                "Monaco editor configuration must be MonacoEditorConfiguration."
            )
        self._configuration = configuration
        self._dispatch_configuration()
        return configuration

    def set_navigation_labels(
        self,
        *,
        show_linked_objects: str | None = None,
    ) -> None:
        """Send Python-owned domain-navigation labels to Monaco.

        ``None`` obtains the label from this host's Qt translation context;
        callers may provide an already translated value for an explicit UI
        presentation without changing the bridge's command shape.
        """
        label = (
            self._translated_navigation_label()
            if show_linked_objects is None
            else show_linked_objects
        )
        self._dispatch_command(
            self.bridge.configure_navigation_command(show_linked_objects=label)
        )

    def set_navigation_links(
        self,
        document_id: str,
        links: Sequence[Mapping[str, Any]],
        *,
        expected_version: int,
    ) -> None:
        """Publish one Canvas CodeLens per validated source line.

        The browser receives no object identity: only its current document
        publication and a bounded presentation marker.  A later edit, URI
        transition, or publication change makes the command inapplicable.
        """
        snapshot = self.document_store.document_snapshot(str(document_id))
        if snapshot is None:
            raise KeyError(f"Unknown document: {document_id}")
        if type(expected_version) is not int or snapshot.version != expected_version:
            raise ValueError("The document changed before inline navigation was published.")
        normalized = _normalize_navigation_links(snapshot.current_text, links)
        self._dispatch_command(
            self.bridge.set_navigation_links_command(snapshot, normalized)
        )

    def retranslate_ui(self) -> None:
        """Refresh Monaco context-action labels after a Qt language change."""
        self.set_navigation_labels()

    @staticmethod
    def _translated_navigation_label() -> str:
        return QCoreApplication.translate("MonacoEditorHost", "Связанные объекты")

    def language_service_capabilities(
        self,
    ) -> tuple[MonacoLanguageServiceCapability, ...]:
        return self._language_service_registry.capabilities()

    def set_workspace_root(self, workspace_root: Path | str) -> None:
        if self._external_lsp is not None:
            self._external_lsp.set_workspace_root(Path(workspace_root))
            self._dispatch_command(self.bridge.request_snapshot_command())

    def language_service_diagnostics(self) -> tuple[dict[str, Any], ...]:
        if self._external_lsp is None:
            return ()
        return self._external_lsp.diagnostics()

    def close_language_services(self, *, done: Callable[[], None] | None = None) -> None:
        try:
            self.selection_captures.abandon()
        finally:
            if self._external_lsp is not None:
                self._external_lsp.close(done=done)
            elif done is not None:
                done()

    def snapshot(self) -> DocumentSnapshot | None:
        return self.document_store.snapshot()

    def documents(self) -> tuple[DocumentSnapshot, ...]:
        return self.document_store.snapshots()

    def activate_document(self, document_id: str) -> DocumentSnapshot:
        snapshot = self.document_store.activate_document(document_id)
        self._dispatch_command(self.bridge.activate_document_command(snapshot))
        self._publish_document_annotations(snapshot)
        return snapshot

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
        """Request a version-bound Monaco reveal for a UTF-16 source range.

        Positions use Monaco's one-based, end-exclusive convention.  A stale
        local snapshot or invalid range fails before a browser command is sent;
        the browser reports the actual reveal through ``rangeRevealed``.
        """
        snapshot = self.document_store.document_snapshot(document_id)
        if snapshot is None:
            raise KeyError(f"Unknown document: {document_id}")
        if expected_version is not None and snapshot.version != expected_version:
            raise ValueError("The document changed before range navigation.")
        _validate_monaco_range(
            snapshot.current_text,
            start_line=start_line,
            start_column=start_column,
            end_line=end_line,
            end_column=end_column,
        )
        self._next_reveal_request_id += 1
        request_id = self._next_reveal_request_id
        self._dispatch_command(
            self.bridge.reveal_range_command(
                snapshot,
                request_id=request_id,
                start_line=start_line,
                start_column=start_column,
                end_line=end_line,
                end_column=end_column,
                focus=bool(focus),
            )
        )
        return request_id

    def close_document(
        self,
        document_id: str | None = None,
        *,
        discard_dirty: bool = False,
    ) -> DocumentSnapshot | None:
        current = self.document_store.snapshot(document_id)
        closed, next_snapshot = self.document_store.close_document(
            document_id,
            discard_dirty=discard_dirty,
        )
        if current is not None and self._external_lsp is not None:
            self._external_lsp.close_document(current.uri)
        command = self.bridge.close_document_command(document_id=closed.document_id, next_document=next_snapshot)
        self._dispatch_command(command)
        if next_snapshot is not None:
            self._publish_document_annotations(next_snapshot)
        return next_snapshot

    def current_text(self) -> str:
        snapshot = self.snapshot()
        return snapshot.current_text if snapshot is not None else ""

    @property
    def read_only(self) -> bool:
        return self._configuration.read_only

    def readiness_diagnostics(self) -> dict[str, Any]:
        widget_diagnostics = getattr(self.editor, "readiness_diagnostics", None)
        details = (
            dict(widget_diagnostics())
            if callable(widget_diagnostics)
            else {}
        )
        details.update(
            {
                "bridge_ready": bool(self.bridge.is_ready),
                "configuration_applied": self.bridge.applied_configuration is not None,
            }
        )
        return details

    def reconcile_file_operation(self, source: Path, destination: Path | None) -> None:
        changes = self.document_store.reconcile_file_operation(source, destination)
        if not changes:
            return
        for previous, _next in changes:
            if self._external_lsp is not None:
                self._external_lsp.close_document(previous.uri)
        # Rebind in one browser transaction: Python may not have received the
        # last keystroke yet. Never close a model before transferring its text.
        self._dispatch_command(self.bridge.reconcile_documents_command(changes))
        for _previous, next_snapshot in changes:
            self._publish_document_annotations(next_snapshot)

    def current_file_path(self) -> Path | None:
        file_path = self.document_store.active_file_path()
        return Path(file_path) if file_path else None

    def set_text(
        self,
        text: str,
        *,
        file_path: Path | str | None = None,
        clean: bool = True,
    ) -> DocumentSnapshot:
        snapshot = self.document_store.open_document(
            str(text or ""),
            file_path=file_path,
            clean=clean,
        )
        self._dispatch_command(self.bridge.open_document_command(snapshot))
        self._publish_document_annotations(snapshot)
        return snapshot

    def bind_file(
        self,
        file_path: Path | str | None,
        *,
        text: str,
    ) -> DocumentSnapshot:
        previous = self.snapshot()
        snapshot = self.document_store.mark_active_clean(
            file_path=file_path,
            text=text,
        )
        if previous is not None and previous.document_id != snapshot.document_id:
            self._dispatch_command(
                self.bridge.close_document_command(
                    document_id=previous.document_id,
                    next_document=snapshot,
                )
            )
        self._dispatch_command(self.bridge.open_document_command(snapshot))
        self._publish_document_annotations(snapshot)
        return snapshot

    def saved_document_action(self, previous: DocumentSnapshot, snapshot: DocumentSnapshot) -> dict:
        if previous.uri != snapshot.uri and self._external_lsp is not None:
            self._external_lsp.close_document(previous.uri)
        return self.bridge.saved_document_action(previous.document_id, snapshot)

    def capture_selection(self) -> str:
        snapshot = self.document_store.snapshot()
        if snapshot is None or snapshot.selection is None:
            return ""
        return snapshot.selection.selected_text.strip()

    def is_bound_to_path(self, file_path: Path | str | None) -> bool:
        current = self.current_file_path()
        if current is None or file_path is None:
            return False
        try:
            return str(current.resolve()) == str(Path(file_path).resolve())
        except Exception:
            return str(current) == str(file_path)

    def set_diagnostics(
        self,
        document_id: str,
        diagnostics: Sequence[Mapping[str, Any]],
    ) -> DocumentSnapshot:
        snapshot = self.document_store.set_diagnostics(document_id, diagnostics)
        self._dispatch_command(
            self.bridge.set_diagnostics_command(
                uri=snapshot.uri,
                diagnostics=[dict(item) for item in diagnostics],
            )
        )
        return snapshot

    def set_decorations(
        self,
        document_id: str,
        decorations: Sequence[Mapping[str, Any]],
    ) -> DocumentSnapshot:
        snapshot = self.document_store.set_decorations(document_id, decorations)
        self._dispatch_command(
            self.bridge.set_decorations_command(
                uri=snapshot.uri,
                decorations=[dict(item) for item in decorations],
            )
        )
        return snapshot

    def show_diff(
        self,
        *,
        original_text: str,
        modified_text: str,
        file_path: Path | str | None = None,
        language: str | None = None,
        title: str = "",
    ) -> DiffPreviewSnapshot:
        preview = self.document_store.open_diff_preview(
            original_text=original_text,
            modified_text=modified_text,
            file_path=file_path,
            language=language,
            title=title,
        )
        self._dispatch_command(self.bridge.show_diff_command(preview))
        return preview

    def close_diff(self) -> DocumentSnapshot | None:
        snapshot = self.document_store.close_diff_preview()
        self._dispatch_command(self.bridge.close_diff_command(snapshot))
        if snapshot is not None:
            self._publish_document_annotations(snapshot)
        return snapshot

    def _publish_document_annotations(self, snapshot: DocumentSnapshot) -> None:
        self._dispatch_command(
            self.bridge.set_diagnostics_command(
                uri=snapshot.uri,
                diagnostics=[dict(item) for item in snapshot.diagnostics],
            )
        )
        self._dispatch_command(
            self.bridge.set_decorations_command(
                uri=snapshot.uri,
                decorations=[dict(item) for item in snapshot.decorations],
            )
        )

    def _dispatch_configuration(self) -> None:
        self._dispatch_command(
            self.bridge.configure_editor_command(
                self._configuration,
                self.language_service_capabilities(),
            )
        )

    def _dispatch_command(self, command: dict[str, Any]) -> None:
        dispatch = getattr(self.editor, "dispatch_command", None)
        if callable(dispatch):
            dispatch(command)

    def _attach_qt_bridge(self) -> None:
        attach = getattr(self.editor, "set_qt_bridge", None)
        if callable(attach):
            attach(self.qt_bridge)


def _validate_monaco_range(
    text: str,
    *,
    start_line: int,
    start_column: int,
    end_line: int,
    end_column: int,
) -> None:
    positions = (start_line, start_column, end_line, end_column)
    if any(type(value) is not int or value < 1 for value in positions):
        raise ValueError("Monaco range positions must be positive integers.")
    lines = str(text).replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if start_line > len(lines) or end_line > len(lines):
        raise ValueError("Monaco range line is outside the document.")
    for line_number, column in ((start_line, start_column), (end_line, end_column)):
        max_column = _utf16_code_units(lines[line_number - 1]) + 1
        if column > max_column:
            raise ValueError("Monaco range column is outside the document.")
    if (end_line, end_column) < (start_line, start_column):
        raise ValueError("Monaco range end precedes its start.")


def _utf16_code_units(text: str) -> int:
    return len(str(text).encode("utf-16-le")) // 2


def _normalize_navigation_links(
    text: str,
    links: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    if isinstance(links, (str, bytes)) or len(links) > 2000:
        raise ValueError("Inline navigation links must contain at most 2000 markers.")
    lines = str(text).replace("\r\n", "\n").replace("\r", "\n").split("\n")
    normalized: list[dict[str, Any]] = []
    seen_lines: set[int] = set()
    for link in links:
        if not isinstance(link, Mapping):
            raise ValueError("Inline navigation marker must be an object.")
        line, column = link.get("line"), link.get("column")
        title, tooltip = link.get("title"), link.get("tooltip")
        if type(line) is not int or type(column) is not int or line < 1 or column < 1:
            raise ValueError("Inline navigation marker position must be positive integers.")
        if line > len(lines) or column > _utf16_code_units(lines[line - 1]) + 1:
            raise ValueError("Inline navigation marker is outside the document.")
        if line in seen_lines:
            raise ValueError("Inline navigation markers must be grouped by start line.")
        if not isinstance(title, str) or not title.strip() or len(title) > 512:
            raise ValueError("Inline navigation marker title is invalid.")
        if not isinstance(tooltip, str) or not tooltip.strip() or len(tooltip) > 2048:
            raise ValueError("Inline navigation marker tooltip is invalid.")
        seen_lines.add(line)
        normalized.append(
            {"line": line, "column": column, "title": title, "tooltip": tooltip}
        )
    return normalized
