from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..editor_documents import DocumentStore
from .base import EditorHost
from .monaco_host import MonacoEditorHost


@dataclass(frozen=True)
class EditorHostSelectionDiagnostics:
    requested: bool
    monaco_ready: bool
    widget_supported: bool
    selected_host: str
    reasons: tuple[str, ...]


def monaco_editor_requested() -> bool:
    return True


def monaco_editor_supported_by_widget(editor: Any) -> bool:
    return callable(getattr(editor, "dispatch_command", None))


def inspect_editor_host_selection(
    *,
    editor: Any,
) -> EditorHostSelectionDiagnostics:
    requested = True
    monaco_ready = MonacoEditorHost.is_ready()
    widget_supported = monaco_editor_supported_by_widget(editor)
    reasons: list[str] = []
    selected_host = "unavailable"
    if not monaco_ready:
        reasons.append("monaco_not_ready")
    if not widget_supported:
        reasons.append("editor_widget_lacks_dispatch_command")
    if not reasons:
        selected_host = "monaco"
        reasons.append("monaco_ready")
    return EditorHostSelectionDiagnostics(
        requested=requested,
        monaco_ready=monaco_ready,
        widget_supported=widget_supported,
        selected_host=selected_host,
        reasons=tuple(reasons),
    )


def create_editor_host(
    *,
    editor: Any,
    document_store: DocumentStore,
    workspace_root: Path | str | None = None,
) -> EditorHost:
    diagnostics = inspect_editor_host_selection(editor=editor)
    if diagnostics.selected_host == "monaco":
        return MonacoEditorHost(
            editor=editor,
            document_store=document_store,
            workspace_root=workspace_root,
        )
    raise RuntimeError(
        "Monaco editor host is required but unavailable: "
        + ", ".join(diagnostics.reasons)
    )
