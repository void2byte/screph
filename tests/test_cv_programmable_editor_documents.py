"""CV publication authority over acknowledged, undoable editor operations."""

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
from PySide6.QtWidgets import QDialogButtonBox, QWidget

from ide_interaction.codegen.editor_host import (
    MonacoBuildMissingError,
    MonacoEditorHost,
    monaco_runtime_assets_ready,
)
from screen_selector.cv.programmable.editor_dialog import CodeMethodEditorDialog
from screen_selector.cv.programmable.ui import ProgrammableOperationSettingsWidget
from ui_common.editor_documents import editor_document_registry


SOURCE = 'def process(inputs):\n    return {"image": inputs["image"]}\n'
EDITED = '# edited 😀\n' + SOURCE
pytestmark = pytest.mark.usefixtures("qt_application")


class Editor(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.commands = []

    def dispatch_command(self, command):
        self.commands.append(command)

    def set_qt_bridge(self, bridge):
        self.qt_bridge = bridge


def dialog(monkeypatch, qtbot, *, owned=True):
    monkeypatch.setattr(MonacoEditorHost, "is_available", classmethod(lambda cls: True))
    monkeypatch.setattr("ide_interaction.codegen.editor_host.monaco_host.build_python_lsp_provider", lambda: None)
    monkeypatch.setattr("ide_interaction.codegen.editor_host.create_editor_host",
                        lambda **kwargs: MonacoEditorHost(**kwargs))
    panel = QWidget()
    qtbot.addWidget(panel)
    widget = ProgrammableOperationSettingsWidget("python_code", {}, panel=panel)
    widget._test_panel = panel
    qtbot.addWidget(widget)
    assert widget._publish_source(SOURCE)
    widget.trusted_code.setChecked(True)
    window = CodeMethodEditorDialog(SOURCE, widget, editor_factory=Editor,
        commit_source=widget._publish_source if owned else None,
        commit_revision=(lambda: widget._draft_digest(widget.get_params())) if owned else None)
    qtbot.addWidget(window)
    assert window._host is not None, window._message.text()
    return window, widget, window._document_owner.port


def test_missing_editor_build_is_explained_in_the_dialog(monkeypatch, qtbot):
    def missing_build(_parent=None):
        raise MonacoBuildMissingError

    monkeypatch.setattr(
        "ide_interaction.codegen.gui.ui_generation_tab._create_primary_monaco_editor", missing_build)
    window = CodeMethodEditorDialog(SOURCE)
    qtbot.addWidget(window)

    assert "npm ci\nnpm run build" in window._message.text()
    assert not window._buttons.button(QDialogButtonBox.StandardButton.Ok).isEnabled()
    assert window.source() == SOURCE


def test_owner_editor_keeps_agent_review_available_and_closes_with_owner(monkeypatch, qtbot):
    window, widget, _ = dialog(monkeypatch, qtbot)
    window.close()
    monkeypatch.setattr("screen_selector.cv.programmable.ui.CodeMethodEditorDialog",
        lambda source, parent, **kwargs: CodeMethodEditorDialog(source, parent, editor_factory=Editor, **kwargs))
    widget._open_editor()
    current = widget._source_editors[0]
    assert current.isVisible() and not current.isModal()
    widget._open_editor()
    assert widget._source_editors == [current]
    assert current._document_owner.port.is_alive()
    widget.shutdown()
    assert not current._document_owner.port.is_alive()
    assert not widget._source_editors


def command(window, kind):
    return next(item for item in reversed(window._editor.commands) if item["type"] == kind)


def post(window, kind, payload):
    window._host.qt_bridge.postEvent(json.dumps({"type": kind, "payload": payload}))


def capture(window, qtbot, text):
    qtbot.waitUntil(lambda: bool(window._host.checkpoints.pending))
    request = command(window, "checkpointDocuments")
    post(window, "documentsCheckpointed", {"requestId": request["requestId"], "success": True,
         "documents": [{**binding, "text": text} for binding in request["documents"]]})


def finish(window, text=None):
    request = command(window, "finishCheckpoint")
    for action in request["actions"]:
        if "document" in action:
            post(window, "snapshot", action["document"])
        elif action["action"] == "edit":
            binding = window._host.bridge.document_binding(action["previousDocumentId"])
            post(window, "snapshot", {**binding, "text": text or action["text"]})
    post(window, "checkpointFinished", {"requestId": request["requestId"], "success": True})


def test_cv_read_captures_unsent_text_replace_waits_for_ack_and_does_not_publish(monkeypatch, qtbot):
    window, widget, port = dialog(monkeypatch, qtbot)
    row = port.documents()[0]
    job = port.execute("read", row["document_id"])
    capture(window, qtbot, EDITED)
    read = port.operation_status(job["operation_ref"])
    assert read["text"] == EDITED and read["mutation_applied"] is False
    assert widget.get_params()["source"] == SOURCE
    replacement = EDITED + "# second edit\n"
    job = port.execute("replace", row["document_id"], expected_revision=read["revision"], text=replacement)
    capture(window, qtbot, EDITED)
    assert port.operation_status(job["operation_ref"])["state"] == "pending"
    assert command(window, "finishCheckpoint")["actions"][0]["action"] == "edit"
    finish(window)
    assert port.operation_status(job["operation_ref"])["mutation_applied"] is True
    assert window._store.snapshot().current_text == replacement
    assert widget.get_params()["source"] == SOURCE
    assert not widget._generation.is_running
    window.reject()


def test_cv_save_publishes_exact_live_source_resets_trust_and_waits_for_ack(monkeypatch, qtbot):
    window, widget, port = dialog(monkeypatch, qtbot)
    changes = []
    widget.params_changed.connect(changes.append)
    post(window, "snapshot", {**window._host.bridge.document_binding(port.documents()[0]["document_id"]), "text": EDITED})
    row = port.documents()[0]
    job = port.execute("save", row["document_id"], expected_revision=row["revision"])
    capture(window, qtbot, EDITED)
    params = widget.get_params()
    assert params["source"] == EDITED and params["revision"] == 2
    assert params["trusted_code"] is False and not widget.trusted_code.isChecked()
    assert changes and all(item["trusted_code"] is False for item in changes)
    assert port.operation_status(job["operation_ref"])["state"] == "pending"
    assert not widget._generation.is_running
    finish(window)
    assert port.operation_status(job["operation_ref"])["mutation_applied"] is True
    assert not port.documents()[0]["dirty"]
    assert window._store.snapshot().file_path is None
    # Normal OK after the Agent publication captures the same live source and
    # closes without a second domain publication or source revision increment.
    window.accept()
    capture(window, qtbot, EDITED)
    finish(window)
    assert window.source() == EDITED and widget.get_params()["revision"] == 2
    assert not port.is_alive()


@pytest.mark.parametrize("change, expected", [("editor", "editor.stale_revision"),
                                              ("owner", "editor.cv_owner_stale"),
                                              ("invalid", "editor.cv_source_rejected")])
def test_cv_save_rejects_changed_editor_owner_or_invalid_source(monkeypatch, qtbot, change, expected):
    window, widget, port = dialog(monkeypatch, qtbot)
    source = "def broken(:" if change == "invalid" else EDITED
    post(window, "snapshot", {**window._host.bridge.document_binding(port.documents()[0]["document_id"]), "text": source})
    row = port.documents()[0]
    if change == "owner":
        widget.title_edit.setText("Human changed the CV draft")
    before = widget.get_params()
    job = port.execute("save", row["document_id"], expected_revision=row["revision"])
    capture(window, qtbot, source + "# unsent" if change == "editor" else source)
    result = port.operation_status(job["operation_ref"])
    assert result["state"] == "failed" and result["error_code"] == expected
    assert widget.get_params() == before
    assert not window._host.checkpoints.pending
    assert not widget._generation.is_running
    window.reject()


def test_cv_manual_ok_reads_actual_text_and_close_revokes_pending_ref(monkeypatch, qtbot):
    window, widget, port = dialog(monkeypatch, qtbot, owned=False)
    registry = editor_document_registry()
    ref = next(row["document_ref"] for row in registry.documents()
               if registry.resolve(row["document_ref"])[0] is port)
    assert not port.documents()[0]["can_save"]
    window.accept()
    capture(window, qtbot, EDITED)
    assert window.source() == EDITED
    assert not port.is_alive()
    with pytest.raises(ValueError, match="document_unavailable"):
        registry.resolve(ref)
    window, widget, port = dialog(monkeypatch, qtbot)
    row = port.documents()[0]
    pending = port.execute("save", row["document_id"], expected_revision=row["revision"])
    qtbot.waitUntil(lambda: bool(window._host.checkpoints.pending))
    window.reject()
    assert port.operation_status(pending["operation_ref"])["state"] == "cancelled"
    assert not window._host.checkpoints.pending
    assert widget.get_params()["source"] == SOURCE


def test_cv_noop_source_commit_preserves_revision_and_trust(monkeypatch, qtbot):
    window, widget, port = dialog(monkeypatch, qtbot)
    before = widget.get_params()
    changes = []
    widget.params_changed.connect(changes.append)
    window.accept()
    capture(window, qtbot, SOURCE)
    finish(window)
    assert widget.get_params() == before
    assert widget.get_params()["trusted_code"] is True
    assert not changes


@pytest.mark.parametrize("terminal", ["cancel", "failed_ack"])
def test_cv_publication_receipt_survives_stop_or_lost_editor_ack(monkeypatch, qtbot, terminal):
    window, widget, port = dialog(monkeypatch, qtbot)
    post(window, "snapshot", {**window._host.bridge.document_binding(port.documents()[0]["document_id"]), "text": EDITED})
    row = port.documents()[0]
    job = port.execute("save", row["document_id"], expected_revision=row["revision"])
    capture(window, qtbot, EDITED)
    if terminal == "cancel":
        port.cancel(job["operation_ref"])
    else:
        request = command(window, "finishCheckpoint")
        post(window, "checkpointFinished", {"requestId": request["requestId"], "success": False})
    result = port.operation_status(job["operation_ref"])
    assert result["state"] == ("cancelled" if terminal == "cancel" else "failed")
    assert result["mutation_applied"] is True
    assert widget.get_params()["source"] == EDITED
    assert not widget.get_params()["trusted_code"]
    window.reject()


def test_cv_reentrant_stop_after_publication_dispatches_no_editor_finish(monkeypatch, qtbot):
    window, widget, port = dialog(monkeypatch, qtbot)
    post(window, "snapshot", {**window._host.bridge.document_binding(port.documents()[0]["document_id"]), "text": EDITED})
    owner = window._document_owner
    original_commit = owner.commit_source
    token = None
    def commit_and_stop(source):
        result = original_commit(source)
        port.cancel(token)
        return result
    owner.commit_source = commit_and_stop
    row = port.documents()[0]
    token = port.execute("save", row["document_id"], expected_revision=row["revision"])["operation_ref"]
    capture(window, qtbot, EDITED)
    assert port.operation_status(token)["state"] == "cancelled"
    assert port.operation_status(token)["mutation_applied"] is True
    assert widget.get_params()["source"] == EDITED
    assert not any(item["type"] == "finishCheckpoint" for item in window._editor.commands)
    assert not window._host.checkpoints.pending
    window.reject()


@pytest.mark.skipif(not monaco_runtime_assets_ready(),
                    reason="the editor is not built; see monaco_frontend/README.md")
def test_cv_real_monaco_document_replace_undo_and_owner_save():
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run([sys.executable, str(root / "tests/probe_cv_programmable_editor.py")], cwd=root,
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QTWEBENGINE_CHROMIUM_FLAGS": "--disable-gpu"},
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout.strip().splitlines()[-1]) == {
        "native_undo": True, "owner_save": True, "registered_dialog": True}
