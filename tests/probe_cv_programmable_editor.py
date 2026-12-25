"""Real QtWebEngine proof for the CV-owned virtual editor document."""

import json
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtWidgets import QApplication, QWidget
from ide_interaction.codegen.editor_host import monaco_host
from ide_interaction.codegen.editor_host.monaco_widget import MonacoEditorWidget
from screen_selector.cv.programmable.editor_dialog import CodeMethodEditorDialog
from screen_selector.cv.programmable.ui import ProgrammableOperationSettingsWidget
from ui_common.editor_documents import editor_document_registry


app = QApplication([])
monaco_host.build_python_lsp_provider = lambda: None
source = 'def process(inputs):\n    return {"image": inputs["image"]}\n'
edited = "# Agent draft 😀\n" + source
panel = QWidget()
widget = ProgrammableOperationSettingsWidget("python_code", {}, panel=panel)
assert widget._publish_source(source)
widget.trusted_code.setChecked(True)
dialog = CodeMethodEditorDialog(source, widget, editor_factory=MonacoEditorWidget,
    commit_source=widget._publish_source, commit_revision=lambda: widget._draft_digest(widget.get_params()))
assert dialog._host is not None, dialog._message.text()
dialog.show()
port = dialog._document_owner.port
errors = []
dialog._host.qt_bridge.event_error.connect(errors.append)


def wait(predicate):
    deadline = time.monotonic() + 15
    while not predicate():
        app.processEvents()
        if time.monotonic() > deadline:
            raise AssertionError(str(errors))
        time.sleep(.01)


def operation(kind, **arguments):
    row = port.documents()[0]
    job = port.execute(kind, row["document_id"], **arguments)
    wait(lambda: port.operation_status(job["operation_ref"])["state"] != "pending")
    result = port.operation_status(job["operation_ref"])
    assert result["state"] == "completed", result
    return result


try:
    wait(lambda: dialog._host.bridge.is_ready)
    registry = editor_document_registry()
    assert any(registry.resolve(row["document_ref"])[0] is port for row in registry.documents())
    read = operation("read")
    operation("replace", expected_revision=read["revision"], text=edited)
    assert widget.get_params()["source"] == source
    native = port.documents()[0]["document_id"]
    dialog._editor.view.page().runJavaScript(
        "window.screphMonacoBridge.state.documents.get(" + json.dumps(native) + ").model.undo()")
    wait(lambda: dialog._store.snapshot().current_text == source)
    read = operation("read")
    operation("replace", expected_revision=read["revision"], text=edited)
    operation("save", expected_revision=port.documents()[0]["revision"])
    params = widget.get_params()
    assert params["source"] == edited and params["revision"] == 2
    assert not params["trusted_code"] and not port.documents()[0]["dirty"]
    assert not widget._generation.is_running and dialog._store.snapshot().file_path is None
    # A fresh Windows model uses CRLF even though the requested reviewed code
    # is LF. Replacement must preserve exact text and one native Undo/Redo.
    empty = CodeMethodEditorDialog('', widget, editor_factory=MonacoEditorWidget)
    empty.show()
    try:
        empty_host = empty._host
        empty_port = empty._document_owner.port
        native_empty = empty._document_owner.document_id
        wait(lambda: empty_host.bridge.is_ready)
        for replacement in (edited, edited.replace('\n', '\r\n')):
            job = empty_port.execute('replace', native_empty, text=replacement)
            wait(lambda: empty_port.operation_status(job['operation_ref'])['state'] != 'pending')
            assert empty_port.operation_status(job['operation_ref'])['state'] == 'completed'
            assert empty_host.current_text() == replacement
            empty._editor.view.page().runJavaScript(
                'window.screphMonacoBridge.state.documents.get(' + json.dumps(native_empty) + ').model.undo()')
            wait(lambda: empty_host.current_text() == '')
            empty._editor.view.page().runJavaScript(
                'window.screphMonacoBridge.state.documents.get(' + json.dumps(native_empty) + ').model.redo()')
            wait(lambda: empty_host.current_text() == replacement)
            job = empty_port.execute('read', native_empty)
            wait(lambda: empty_port.operation_status(job['operation_ref'])['state'] != 'pending')
            assert empty_port.operation_status(job['operation_ref'])['text'] == replacement
            empty._editor.view.page().runJavaScript(
                'window.screphMonacoBridge.state.documents.get(' + json.dumps(native_empty) + ').model.undo()')
            wait(lambda: empty_host.current_text() == '')
    finally:
        empty.reject()
    dialog.accept()
    wait(lambda: dialog._editor_closed)
    assert dialog.source() == edited and widget.get_params()["revision"] == 2
    assert not port.is_alive()
    print(json.dumps({"native_undo": True, "owner_save": True, "registered_dialog": True}))
finally:
    dialog.reject()
    dialog._editor.view.close()
    widget.close()
    panel.close()
    app.processEvents()
