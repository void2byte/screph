"""Actual Monaco gutter -> version-bound Qt breakpoint event."""
import json
import os
from pathlib import Path
import subprocess
import sys

from tests.built_editor import needs_built_editor


@needs_built_editor
def test_debug_gutter_and_execution_decorations_in_webengine():
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run([sys.executable, str(Path(__file__).resolve()), '--probe'], cwd=root,
        env={**os.environ, 'QT_QPA_PLATFORM': 'offscreen', 'QTWEBENGINE_CHROMIUM_FLAGS': '--disable-gpu'},
        capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=50)
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout.strip().splitlines()[-1]) == {'line': 2, 'bound': True, 'stale_rejected': True}


def probe():
    import time
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from PySide6.QtCore import Qt, QPoint, QEvent, QCoreApplication
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    from ide_interaction.codegen.editor_documents import DocumentStore
    from ide_interaction.codegen.editor_host import monaco_host
    from ide_interaction.codegen.editor_host.monaco_widget import MonacoEditorWidget
    app = QApplication([])
    monaco_host.build_python_lsp_provider = lambda: None
    editor = MonacoEditorWidget()
    editor.view.resize(900, 450)
    editor.view.show()
    host = monaco_host.MonacoEditorHost(editor=editor, document_store=DocumentStore())
    events, errors = [], []
    host.qt_bridge.event_received.connect(events.append)
    host.qt_bridge.event_error.connect(errors.append)

    def wait(predicate):
        deadline = time.monotonic() + 15
        while not predicate():
            app.processEvents()
            if time.monotonic() > deadline:
                raise AssertionError(f'Debug gutter timed out: {errors}')
            time.sleep(.01)

    def js(expression):
        results = []
        editor.view.page().runJavaScript(f'JSON.stringify(({expression}))', 0, results.append)
        wait(lambda: bool(results))
        return json.loads(results[0])

    try:
        host.initialize()
        wait(lambda: host.bridge.is_ready)
        snapshot = host.set_text('# Read Canvas region\nregion = 4\nprint(region)\n', file_path='debug.py', clean=True)
        wait(lambda: any(e.kind == 'snapshot' and e.payload.get('documentId') == snapshot.document_id for e in events))
        host.set_decorations(snapshot.document_id, [dict(owner='debugger', range=[2, 1, 2, 1],
            options=dict(isWholeLine=True, glyphMarginClassName='screph-debug-breakpoint', className='screph-debug-line'))])
        expression = """(() => { const node = document.querySelector('.screph-debug-breakpoint');
            if (!node) return null; const r = node.getBoundingClientRect();
            return r.width && r.height ? {x:r.x+r.width/2, y:r.y+r.height/2} : null; })()"""
        position = []
        def visible():
            position[:] = [js(expression)]
            return position[0] is not None
        try:
            wait(visible)
        except AssertionError:
            print(js("""(() => {const s=window.screphMonacoBridge.state; return {
                active:s.activeDocumentId, records:[...s.documents.values()].map(r=>({uri:r.model.uri.toString(),
                document:r.document, decorations:r.model.getAllDecorations().map(d=>({range:d.range,options:d.options}))})),
                html:document.querySelector('.glyph-margin')?.outerHTML};})()"""), flush=True)
            raise
        QTest.qWait(100)
        receiver = editor.view.focusProxy() or editor.view
        QTest.mouseClick(receiver, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                         QPoint(round(position[0]['x']), round(position[0]['y'])))
        wait(lambda: any(e.kind == 'debugBreakpointToggled' for e in events))
        event = next(e for e in events if e.kind == 'debugBreakpointToggled')
        binding = host.bridge.document_binding(snapshot.document_id)
        assert host.bridge.matches_document_binding(event.payload, binding)
        assert all(event.payload[key] == value for key, value in binding.items() if key != 'uri')
        assert event.payload['line'] == 2
        artifact = Path('.local/code-debugger-20261027/debug-monaco.png')
        artifact.parent.mkdir(parents=True, exist_ok=True)
        assert editor.view.grab().save(str(artifact.resolve()))
        changed = dict(event.payload, documentVersion=-1)
        assert host.bridge.handle_event({'type': 'debugBreakpointToggled', 'payload': changed}) is None
        assert not errors
        print(json.dumps(dict(line=2, bound=True, stale_rejected=True)), flush=True)
    finally:
        host.close_language_services()
        editor.close()
        editor.view.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        app.processEvents()


if __name__ == '__main__':
    probe()
