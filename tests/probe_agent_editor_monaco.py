"""Subprocess proof of the owner checkpoint and native Monaco undo path."""
import json
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QObject
from PySide6.QtWidgets import QApplication, QWidget
from ide_interaction.codegen.editor_documents import DocumentStore
from ide_interaction.codegen.editor_host import monaco_host
from ide_interaction.codegen.editor_host.monaco_widget import MonacoEditorWidget
from ide_interaction.codegen.editor_documents.agent_port import MonacoDocumentPort


app = QApplication([])
monaco_host.build_python_lsp_provider = lambda: None
widget = QWidget()
editor = MonacoEditorWidget(widget)
editor.view.resize(700, 450)
editor.view.show()
store = DocumentStore()
host = monaco_host.MonacoEditorHost(editor=editor, document_store=store)
errors = []
host.qt_bridge.event_error.connect(errors.append)


def wait(predicate):
    deadline = time.monotonic() + 15
    while not predicate():
        app.processEvents()
        if time.monotonic() > deadline:
            raise AssertionError(str(errors))
        time.sleep(.01)


class Owner(QObject):
    document_operation_busy = False


owner = Owner(widget)
owner.host, owner.document_store, owner.parent = host, store, widget
port = MonacoDocumentPort(owner)
try:
    host.initialize()
    wait(lambda: host.bridge.is_ready)
    snapshot = host.set_text('original 😀', clean=True)
    job = port.execute('read', snapshot.document_id)
    wait(lambda: port.operation_status(job['operation_ref'])['state'] != 'pending')
    revision = port.operation_status(job['operation_ref'])['revision']
    job = port.execute('replace', snapshot.document_id, expected_revision=revision, text='agent changed 😀')
    wait(lambda: port.operation_status(job['operation_ref'])['state'] != 'pending')
    assert port.operation_status(job['operation_ref'])['state'] == 'completed', port.operation_status(job['operation_ref'])
    assert store.snapshot().current_text == 'agent changed 😀'
    assert store.snapshot().dirty
    editor.view.page().runJavaScript(
        'window.screphMonacoBridge.state.documents.get(' + json.dumps(snapshot.document_id) + ').model.undo()')
    wait(lambda: store.snapshot().current_text == 'original 😀')
    assert not store.snapshot().dirty
    print(json.dumps({'acknowledged_edit': True, 'native_undo': True}))
finally:
    host.checkpoints.cancel_all()
    host.close_language_services()
    editor.view.close()
    widget.close()
    app.processEvents()
