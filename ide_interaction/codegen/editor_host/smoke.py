from __future__ import annotations

import json
import tempfile
from dataclasses import asdict, dataclass

from ..editor_documents import DocumentStore
from .monaco_host import MonacoEditorHost
from .monaco_widget import inspect_monaco_widget_prerequisites
from .startup import preload_monaco_qtwebengine_if_requested


@dataclass(frozen=True)
class MonacoEditorStartupSmokeResult:
    requested: bool
    preload_available: bool
    runtime_ready: bool
    editor_type: str
    layout_widget_type: str
    has_dispatch_command: bool

    def as_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(frozen=True)
class MonacoEditorFlowSmokeResult:
    requested: bool
    preload_available: bool
    runtime_ready: bool
    host_type: str
    editor_type: str
    current_text: str
    file_path: str
    dirty: bool
    selected_text: str

    def as_dict(self) -> dict[str, object]:
        return asdict(self)


def run_monaco_editor_startup_smoke() -> MonacoEditorStartupSmokeResult:
    preload = preload_monaco_qtwebengine_if_requested()

    from PySide6.QtWidgets import QApplication, QWidget
    from ..gui.ui_generation_tab import create_primary_code_editor, editor_widget_for_layout

    app = QApplication.instance() or QApplication([])
    parent = QWidget()
    editor = create_primary_code_editor(parent)
    layout_widget = editor_widget_for_layout(editor)
    prerequisites = inspect_monaco_widget_prerequisites(import_qtwebengine_if_needed=False)

    result = MonacoEditorStartupSmokeResult(
        requested=preload.requested,
        preload_available=preload.diagnostics.available,
        runtime_ready=prerequisites.ready_for_runtime,
        editor_type=type(editor).__name__,
        layout_widget_type=type(layout_widget).__name__,
        has_dispatch_command=callable(getattr(editor, "dispatch_command", None)),
    )

    try:
        close = getattr(editor, "close", None)
        if callable(close):
            close()
    except Exception:
        pass
    try:
        layout_widget.deleteLater()
    except Exception:
        pass
    try:
        parent.deleteLater()
    except Exception:
        pass
    try:
        app.processEvents()
    except Exception:
        pass
    return result


def run_monaco_editor_flow_smoke() -> MonacoEditorFlowSmokeResult:
    preload = preload_monaco_qtwebengine_if_requested()

    from PySide6.QtWidgets import QApplication, QWidget
    from ..gui.ui_generation_tab import create_primary_code_editor

    app = QApplication.instance() or QApplication([])
    parent = QWidget()
    editor = create_primary_code_editor(parent)
    prerequisites = inspect_monaco_widget_prerequisites(import_qtwebengine_if_needed=False)
    if not preload.diagnostics.available or type(editor).__name__ != "MonacoEditorWidget":
        result = MonacoEditorFlowSmokeResult(
            requested=preload.requested,
            preload_available=preload.diagnostics.available,
            runtime_ready=prerequisites.ready_for_runtime,
            host_type="",
            editor_type=type(editor).__name__,
            current_text="",
            file_path="",
            dirty=False,
            selected_text="",
        )
        try:
            close = getattr(editor, "close", None)
            if callable(close):
                close()
        except Exception:
            pass
        try:
            parent.deleteLater()
        except Exception:
            pass
        try:
            app.processEvents()
        except Exception:
            pass
        return result

    store = DocumentStore()
    host = MonacoEditorHost(editor=editor, document_store=store)

    with tempfile.TemporaryDirectory(prefix="screph-monaco-flow-") as temp_dir:
        target = tempfile.NamedTemporaryFile(
            prefix="flow-",
            suffix=".py",
            dir=temp_dir,
            delete=False,
        )
        target.close()
        host.set_text("print('flow')\n", file_path=target.name, clean=True)
        host.qt_bridge.postEvent(
            json.dumps(
                {
                    "type": "documentChanged",
                    "payload": {"text": "print('changed')\n"},
                }
            )
        )
        host.bind_file(target.name, text="print('changed')\n")
        host.qt_bridge.postEvent(
            json.dumps(
                {
                    "type": "selectionChanged",
                    "payload": {"selectedText": "print", "start": 0, "end": 5},
                }
            )
        )
        snapshot = store.snapshot()
        result = MonacoEditorFlowSmokeResult(
            requested=preload.requested,
            preload_available=preload.diagnostics.available,
            runtime_ready=prerequisites.ready_for_runtime,
            host_type=type(host).__name__,
            editor_type=type(editor).__name__,
            current_text=snapshot.current_text if snapshot is not None else "",
            file_path=str(snapshot.file_path or "") if snapshot is not None else "",
            dirty=bool(snapshot.dirty) if snapshot is not None else False,
            selected_text=host.capture_selection(),
        )

    try:
        close = getattr(editor, "close", None)
        if callable(close):
            close()
    except Exception:
        pass
    try:
        parent.deleteLater()
    except Exception:
        pass
    try:
        app.processEvents()
    except Exception:
        pass
    return result
