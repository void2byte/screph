import json

from ide_interaction.codegen.editor_documents import DocumentStore
from ide_interaction.codegen.editor_host import MonacoBridge, MonacoQtBridge


def test_monaco_qt_bridge_forwards_json_event_to_monaco_bridge():
    store = DocumentStore()
    initial = store.open_document("old", clean=True)
    bridge = MonacoBridge(document_store=store)
    published = bridge.open_document_command(initial)["document"]
    qt_bridge = MonacoQtBridge(monaco_bridge=bridge)
    received = []
    qt_bridge.event_received.connect(received.append)

    qt_bridge.postEvent(json.dumps({"type": "documentChanged", "payload": {**published, "text": "new"}}))

    assert store.active_text() == "new"
    assert received[-1].kind == "documentChanged"
    store.close_document(initial.document_id, discard_dirty=True)
    bridge.close_document_command(document_id=initial.document_id, next_document=None)
    qt_bridge.postEvent(json.dumps({"type": "snapshot", "payload": {**published, "text": "stale"}}))
    assert len(received) == 1  # A late event must not reopen a file in the LSP consumer either.
    assert store.snapshots() == ()


def test_monaco_qt_bridge_reports_invalid_event():
    qt_bridge = MonacoQtBridge(monaco_bridge=MonacoBridge(document_store=DocumentStore()))
    errors = []
    qt_bridge.event_error.connect(errors.append)

    qt_bridge.postEvent("not json")

    assert errors
