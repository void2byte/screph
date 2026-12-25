"""Exercise actual Monaco models across the browser/Python event boundary."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from tests.built_editor import needs_built_editor


@needs_built_editor
def test_file_operations_keep_text_not_yet_delivered_by_webchannel():
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [sys.executable, str(Path(__file__).resolve()), "--probe"], cwd=root,
        env={**os.environ, "QT_QPA_PLATFORM": "windows" if sys.platform == "win32" else "offscreen", "QTWEBENGINE_CHROMIUM_FLAGS": "--disable-gpu",
             "PYTHONFAULTHANDLER": "1", "PYTHONUNBUFFERED": "1"},
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=55,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    report = json.loads(result.stdout.strip().splitlines()[-1])
    assert report == {"rename_pending_text": True, "trash_pending_text": True, "old_events_rejected": True,
                      "acknowledged_save_close_reload": True, "save_preserves_undo": True}


def _probe():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from PySide6.QtCore import QCoreApplication, QEvent, Qt, qInstallMessageHandler
    from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox, QTabBar, QWidget
    from unittest.mock import patch
    from ide_interaction.codegen.editor_documents import DocumentStore
    from ide_interaction.codegen.editor_documents.file_operations import WorkspaceFileOperations
    from ide_interaction.codegen.editor_host import monaco_host
    from ide_interaction.codegen.editor_host.monaco_widget import MonacoEditorWidget
    from ide_interaction.codegen.editor_host.startup import preload_monaco_qtwebengine_if_requested

    assert preload_monaco_qtwebengine_if_requested().diagnostics.available
    app = QApplication([])
    qInstallMessageHandler(lambda kind, context, message: print(f"Qt: {message}", file=sys.stderr, flush=True))
    # This probe owns the editor/file boundary; no LSP child or external LLM.
    monaco_host.build_python_lsp_provider = lambda: None
    editor = MonacoEditorWidget()
    editor.view.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    editor.view.resize(800, 600)
    editor.view.show()
    late_attach_deadline = time.monotonic() + 0.2
    while time.monotonic() < late_attach_deadline:
        app.processEvents()
        time.sleep(0.01)
    assert editor._load_started is False and editor._page_loaded is False
    store = DocumentStore()
    host = monaco_host.MonacoEditorHost(editor=editor, document_store=store)
    assert editor._load_started is True
    errors = []
    host.qt_bridge.event_error.connect(errors.append)
    probe_results = {}
    def on_event(event):
        if event.kind == "probeResult":
            probe_results[event.payload["token"]] = event.payload.get("value")
    host.qt_bridge.event_received.connect(on_event)

    def wait_for(predicate):
        deadline = time.monotonic() + 15
        while not predicate():
            app.processEvents()
            if time.monotonic() > deadline:
                raise AssertionError(f"Monaco did not deliver the expected state: {errors}")
            time.sleep(0.01)

    def javascript(script):
        token = str(len(probe_results))
        wrapped = """(() => {
            const value = (%s);
            window.screphQtBridge.postEvent(JSON.stringify({type: 'probeResult', payload: {token: %s, value}}));
        })()""" % (script, json.dumps(token))
        editor.view.page().runJavaScript(wrapped)
        wait_for(lambda: token in probe_results)
        return probe_results[token]

    def edit_without_delivery(document_id, text):
        result = javascript("""(() => {
            const record = window.screphMonacoBridge.state.documents.get(%s);
            record.model.setValue(%s);
            return record.model.getValue();
        })()""" % (json.dumps(document_id), json.dumps(text)))
        assert result == text

    try:
        host.initialize()
        wait_for(lambda: host.bridge.is_ready and host.bridge.applied_configuration is not None)
        print("Monaco ready", file=sys.stderr, flush=True)
        with tempfile.TemporaryDirectory(prefix="screph_monaco_fileops_") as directory:
            root = Path(directory)
            source = root / "source.txt"
            source.write_text("saved", encoding="utf-8")
            snapshot = host.set_text("saved", file_path=source, clean=True)
            print("Source published", file=sys.stderr, flush=True)
            javascript("""(() => {
                window.delayedEdits = [];
                window.originalPostEvent = window.screphQtBridge.postEvent;
                window.screphQtBridge.postEvent = (message) => {
                    if (JSON.parse(message).type === 'documentChanged') {
                        window.delayedEdits.push(message);
                    } else {
                        window.originalPostEvent(message);
                    }
                };
                return true;
            })()""")
            edit_without_delivery(snapshot.document_id, "typed before rename delivery")
            print("Rename edit delayed", file=sys.stderr, flush=True)
            assert store.active_text() == "saved" and not store.active_dirty()
            other = host.set_text("other tab", file_path=root / "other.txt", clean=True)
            edit_without_delivery(other.document_id, "other tab pending text")
            owner = WorkspaceFileOperations()
            rename = owner.prepare(root, "rename", source, name="renamed.txt")
            assert owner.execute(rename, move_to_trash=lambda path: "").success
            host.reconcile_file_operation(source, rename.destination)
            wait_for(lambda: store.find_by_file_path(rename.destination).current_text == "typed before rename delivery")
            print("Rename reconciled", file=sys.stderr, flush=True)
            assert store.find_by_file_path(rename.destination).dirty
            assert store.active_document_id == other.document_id
            assert javascript("window.screphMonacoBridge.state.editor.getModel().getValue()") == "other tab pending text"
            assert rename.destination.read_text(encoding="utf-8") == "saved"

            # A clean Python snapshot does not prove the browser has no edits.
            snapshot = host.set_text("saved", file_path=rename.destination, clean=True)
            edit_without_delivery(snapshot.document_id, "typed before trash delivery")
            assert store.active_text() == "saved" and not store.active_dirty()
            trash = owner.prepare(root, "trash", rename.destination)
            moved = root / "test-trash.txt"
            assert owner.execute(trash, move_to_trash=lambda path: str(path.rename(moved))).success
            host.reconcile_file_operation(rename.destination, None)
            wait_for(lambda: store.active_text() == "typed before trash delivery")
            print("Trash reconciled", file=sys.stderr, flush=True)
            assert store.active_file_path() is None and store.active_dirty()
            assert moved.read_text(encoding="utf-8") == "saved"
            javascript("""(() => {
                for (const message of window.delayedEdits) window.originalPostEvent(message);
                return window.delayedEdits.length;
            })()""")
            javascript("true")
            app.processEvents()
            assert store.find_by_file_path(source) is None
            assert store.find_by_file_path(rename.destination) is None
            assert store.active_text() == "typed before trash delivery"
            assert store.document_snapshot(other.document_id).current_text == "other tab pending text"
            assert not errors

            from ide_interaction.codegen.gui.editor_session_controller import CodegenEditorSessionController
            for document in host.documents():
                host.close_document(document.document_id, discard_dirty=True)
            parent = QWidget()
            with patch("ide_interaction.codegen.gui.editor_session_controller.create_editor_host", return_value=host):
                session = CodegenEditorSessionController(parent=parent, editor=editor, document_tabs=QTabBar(parent),
                    document_store=store, default_projects_dir=root, translate=lambda text: text,
                    on_active_document=lambda snapshot: None, set_status=lambda *args, **kwargs: None,
                    select_explorer_path=lambda path: None)
            operation_errors = []
            session._show_error = operation_errors.append
            target = root / "document.txt"
            target.write_text("baseline", encoding="utf-8")
            snapshot = session.open_path(target)
            javascript("""(() => {
                window.heldEvents = [];
                window.holdCapture = false;
                window.holdFinish = false;
                window.screphQtBridge.postEvent = (message) => {
                    const type = JSON.parse(message).type;
                    if (type === 'documentChanged' || (window.holdCapture && type === 'documentsCheckpointed')
                            || (window.holdFinish && type === 'checkpointFinished')) window.heldEvents.push(message);
                    else window.originalPostEvent(message);
                };
                const model = window.screphMonacoBridge.state.editor.getModel();
                model.pushStackElement();
                model.pushEditOperations([], [{range: model.getFullModelRange(), text: 'fresh browser text'}], () => null);
                model.pushStackElement();
                return true;
            })()""")
            assert store.active_text() == "baseline"
            host.activate_document(snapshot.document_id)
            assert javascript("window.screphMonacoBridge.state.editor.getModel().getValue()") == "fresh browser text"
            saved = []
            session.save(done=saved.append)
            wait_for(lambda: bool(saved))
            assert saved == [True] and not operation_errors
            assert target.read_text(encoding="utf-8") == "fresh browser text"
            assert not store.active_dirty()
            assert javascript("window.screphMonacoBridge.state.editor.getModel().canUndo()")
            javascript("(() => { window.screphMonacoBridge.state.editor.getModel().undo(); return true; })()")
            assert javascript("window.screphMonacoBridge.state.editor.getModel().getValue()") == "baseline"
            assert store.active_text() == "fresh browser text"
            print("Acknowledged save and Monaco undo verified", file=sys.stderr, flush=True)

            closed = []
            with patch.object(session.workflow, "_ask_changes", return_value=QMessageBox.StandardButton.Cancel):
                session.request_close(closed.append)
                wait_for(lambda: bool(closed))
            assert closed == [False] and store.active_text() == "baseline" and store.active_dirty()
            assert target.read_text(encoding="utf-8") == "fresh browser text"

            # A lost final acknowledgement keeps every model and its read-only lease.
            host.checkpoints.timeout_ms = 600
            javascript("window.holdFinish = true")
            closed.clear()
            with patch.object(session.workflow, "_ask_changes", return_value=QMessageBox.StandardButton.Discard):
                session.request_close(closed.append)
                wait_for(lambda: session.workflow.checkpoint is not None and session.workflow.checkpoint.phase == "finishing")
                assert javascript("window.screphMonacoBridge.state.documents.size") == 1
                assert javascript("window.screphMonacoBridge.state.editor.getRawOptions().readOnly")
                wait_for(lambda: bool(closed))
            assert closed == [False] and operation_errors
            assert javascript("window.screphMonacoBridge.state.documents.size") == 1
            javascript("""(() => {
                for (const event of window.heldEvents) {
                    if (JSON.parse(event).type === 'checkpointFinished') window.originalPostEvent(event);
                }
                window.heldEvents = []; window.holdFinish = false;
                return true;
            })()""")
            assert store.active_text() == "baseline"
            assert javascript("window.screphMonacoBridge.state.editor.getModel().canRedo()")
            host.checkpoints.timeout_ms = 5000

            # A programmatic edit after capture must survive a requested reload.
            target.write_text("external disk text", encoding="utf-8")
            javascript("window.holdCapture = true")
            session.reload_active()
            edit_without_delivery(snapshot.document_id, "edit after captured snapshot")
            with patch.object(session.workflow, "_ask_changes", return_value=QMessageBox.StandardButton.Discard):
                javascript("""(() => {
                    for (const event of window.heldEvents) {
                        if (JSON.parse(event).type === 'documentsCheckpointed') window.originalPostEvent(event);
                    }
                    window.heldEvents = []; window.holdCapture = false;
                    return true;
                })()""")
                wait_for(lambda: not session.document_operation_busy)
            assert store.active_text() == "edit after captured snapshot" and store.active_dirty()
            assert target.read_text(encoding="utf-8") == "external disk text"

            with patch.object(session.workflow, "_ask_changes", return_value=QMessageBox.StandardButton.Discard):
                session.reload_active()
                wait_for(lambda: not session.document_operation_busy)
            assert store.active_text() == "external disk text" and not store.active_dirty(), (
                store.active_text(), store.active_dirty(), operation_errors, errors
            )
            assert javascript("window.screphMonacoBridge.state.editor.getModel().getValue()") == "external disk text"

            new_target = root / "save-as.txt"
            edit_without_delivery(snapshot.document_id, "latest Save As text")
            saved.clear()
            with patch.object(QFileDialog, "getSaveFileName", return_value=(str(new_target), "")):
                session.save_as(done=saved.append)
                wait_for(lambda: bool(saved))
            assert saved == [True] and store.active_file_path() == str(new_target)
            assert store.active_text() == new_target.read_text(encoding="utf-8") == "latest Save As text"
            assert target.read_text(encoding="utf-8") == "external disk text"
            closed.clear()
            session.request_close(closed.append)
            wait_for(lambda: bool(closed))
            assert closed == [True] and not store.snapshots()
            assert javascript("window.screphMonacoBridge.state.documents.size") == 0
            assert not errors
            parent.deleteLater()
            print("Save As, reload, close cancellation and lost acknowledgement verified", file=sys.stderr, flush=True)
        print(json.dumps({"rename_pending_text": True, "trash_pending_text": True, "old_events_rejected": True,
                          "acknowledged_save_close_reload": True, "save_preserves_undo": True}), flush=True)
    finally:
        host.close_language_services()
        editor.close()
        editor.view.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        app.processEvents()


if __name__ == "__main__":
    _probe()
