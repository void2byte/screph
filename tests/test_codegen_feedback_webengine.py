"""Exercise explicit exact selection capture through the built Monaco bridge."""

import json
import os
from pathlib import Path
import subprocess
import sys
import time

from tests.built_editor import needs_built_editor


@needs_built_editor
def test_live_monaco_feedback_is_exact_readonly_and_rejects_changed_selection():
    result = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--probe"],
        cwd=Path(__file__).resolve().parents[1],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen",
             "QTWEBENGINE_CHROMIUM_FLAGS": "--disable-gpu", "PYTHONFAULTHANDLER": "1"},
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=55)
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout.strip().splitlines()[-1]) == {
        "exact_crlf_whitespace": True, "no_editor_mutation": True,
        "stale_selection_rejected": True, "oversize_rejected": True}


def _probe():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from PySide6.QtCore import QCoreApplication, QEvent, QObject
    from PySide6.QtWidgets import QApplication
    from ide_interaction.codegen.editor_documents import DocumentStore
    from ide_interaction.codegen.editor_host import monaco_host
    from ide_interaction.codegen.editor_host.monaco_widget import MonacoEditorWidget

    app = QApplication([])
    monaco_host.build_python_lsp_provider = lambda: None
    editor = MonacoEditorWidget()
    editor.view.resize(800, 600)
    editor.view.show()
    store = DocumentStore()
    host = monaco_host.MonacoEditorHost(editor=editor, document_store=store)
    owner = QObject()
    events, errors = [], []
    host.qt_bridge.event_received.connect(events.append)
    host.qt_bridge.event_error.connect(errors.append)

    def wait_for(predicate):
        deadline = time.monotonic() + 12
        while not predicate():
            app.processEvents()
            if time.monotonic() > deadline:
                raise AssertionError(f"Monaco did not deliver its event: {errors}")
            time.sleep(0.01)

    def javascript(expression):
        results = []
        editor.view.page().runJavaScript(f"JSON.stringify(({expression}))", 0, results.append)
        wait_for(lambda: bool(results))
        return json.loads(results[0])

    def select(document, end_line, end_column):
        snapshot = store.document_snapshot(document.document_id)
        request = host.reveal_range(document.document_id, 1, 1, end_line, end_column,
                                    expected_version=snapshot.version)
        wait_for(lambda: any(event.kind == "rangeRevealed" and
            event.payload.get("requestId") == request and event.payload.get("success") for event in events))

    def state():
        return javascript("""(() => {const editor = window.screphMonacoBridge.state.editor;
            const model = editor.getModel(); return {value: model.getValue(),
            revision: model.getVersionId(), undoRevision: model.getAlternativeVersionId(),
            selection: editor.getSelection(), readonly: !!editor.getRawOptions().readOnly}; })()""")

    try:
        host.initialize()
        wait_for(lambda: host.bridge.is_ready)
        text = " \t😀\r\nline \t "
        first = host.set_text(text, file_path="private-first.py", clean=False)
        second = host.set_text("other dirty tab", file_path="private-second.py", clean=False)
        wait_for(lambda: any(event.kind == "snapshot" and
            event.payload.get("documentId") == second.document_id for event in events))
        select(first, 2, 8)
        before = state()
        before_buffer = store.snapshot()
        captured = []
        host.selection_captures.capture(lambda value, error: captured.append((value, error)), owner=owner)
        wait_for(lambda: bool(captured))
        assert captured[0][1] == "", (captured, before, before_buffer,
            host.bridge.document_binding(first.document_id), javascript(
                "window.screphMonacoBridge.state.documents.get(" + json.dumps(first.document_id) + ").document"))
        assert captured[0][0]["excerpt"] == text
        assert captured[0][0]["range"] == {"start_line": 1, "start_column": 1,
                                              "end_line": 2, "end_column": 8}
        assert state() == before and store.snapshot() == before_buffer
        assert store.document_snapshot(second.document_id).current_text == "other dirty tab"

        delayed = []
        dispatch = host._dispatch_command
        host._dispatch_command = delayed.append
        captured.clear()
        host.selection_captures.capture(lambda value, error: captured.append((value, error)), owner=owner)
        host._dispatch_command = dispatch
        javascript("""(() => { window.screphMonacoBridge.state.editor.setSelection({
            startLineNumber: 1, startColumn: 2, endLineNumber: 1, endColumn: 3}); return true; })()""")
        dispatch(delayed[0])
        wait_for(lambda: bool(captured))
        assert captured[0][0] is None and captured[0][1]

        large = host.set_text("x" * 8193, file_path="large.py", clean=False)
        wait_for(lambda: any(event.kind == "snapshot" and
            event.payload.get("documentId") == large.document_id for event in events))
        select(large, 1, 8194)
        captured.clear()
        host.selection_captures.capture(lambda value, error: captured.append((value, error)), owner=owner)
        wait_for(lambda: bool(captured))
        assert captured[0][0] is None and captured[0][1]
        assert not errors
        print(json.dumps({"exact_crlf_whitespace": True, "no_editor_mutation": True,
            "stale_selection_rejected": True, "oversize_rejected": True}), flush=True)
    finally:
        host.close_language_services()
        editor.close()
        editor.view.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        app.processEvents()


if __name__ == "__main__":
    _probe()
