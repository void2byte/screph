"""Live drafts and acknowledged editor ownership, without host path access."""
from dataclasses import replace
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
from PySide6.QtWidgets import QPlainTextEdit

from ai_agent.adapters.editor_documents import EditorDocumentsAgentAdapter
from ai_agent.adapters.editor_documents_schemas import editor_document_specs
from ai_agent.contracts import ActionRequest, ActionStatus
from ui_common.editor_documents import EditorDocumentRegistry
from ui_common.editor_text_port import QtTextDocumentPort
from tests.test_codegen_editor_session_controller import _controller
from tests.built_editor import needs_built_editor

pytestmark = pytest.mark.usefixtures('qt_application')


def _spec(kind):
    return next(spec for spec in editor_document_specs() if spec.kind == kind)


def _request(adapter, kind, arguments, *, confirmed=False):
    request = ActionRequest(kind, arguments, request_id='current-turn')
    preview = adapter.preview(request, _spec(kind))
    if confirmed:
        assert preview.status == ActionStatus.PREVIEW
        return adapter.apply(replace(request, confirmed=True, preview_token=preview.preview_token), _spec(kind))
    return preview


def test_qt_draft_edit_is_undoable_and_requires_exact_one_use_preview(qtbot):
    registry = EditorDocumentRegistry()
    editor = QPlainTextEdit()
    qtbot.addWidget(editor)
    editor.setPlainText('original')
    port = QtTextDocumentPort(editor, title='Draft', registry=registry)
    adapter = EditorDocumentsAgentAdapter(registry=registry)
    row = registry.documents()[0]
    arguments = {'document_ref': row['document_ref'], 'expected_revision': row['revision'], 'text': 'changed'}
    request = ActionRequest('editor.replace', arguments, request_id='current-turn')
    preview = adapter.preview(request, _spec(request.kind))
    assert preview.preview_token
    assert editor.toPlainText() == 'original'
    assert adapter.apply(request, _spec(request.kind)).status == ActionStatus.BLOCKED
    approved = replace(request, confirmed=True, preview_token=preview.preview_token)
    result = adapter.apply(approved, _spec(request.kind))
    assert result.status == ActionStatus.APPLIED
    assert editor.toPlainText() == 'changed'
    assert port.documents()[0]['dirty']
    assert adapter.apply(approved, _spec(request.kind)).status == ActionStatus.BLOCKED
    editor.undo()
    assert editor.toPlainText() == 'original'


def test_qt_readonly_conflict_and_owner_save(qtbot):
    registry = EditorDocumentRegistry()
    editor = QPlainTextEdit('original')
    qtbot.addWidget(editor)
    commits = []
    port = QtTextDocumentPort(editor, title='Owned', registry=registry,
                              commit=lambda text: commits.append(text) or True)
    adapter = EditorDocumentsAgentAdapter(registry=registry)
    row = registry.documents()[0]
    editor.insertPlainText('human')
    stale = _request(adapter, 'editor.replace', {'document_ref': row['document_ref'],
                    'expected_revision': row['revision'], 'text': 'overwrite'})
    assert stale.error_code == 'editor.stale_revision'
    row = registry.documents()[0]
    editor.setReadOnly(True)
    assert _request(adapter, 'editor.replace', {'document_ref': row['document_ref'],
                    'expected_revision': row['revision'], 'text': 'overwrite'}).error_code == 'editor.read_only'
    editor.setReadOnly(False)
    saved = _request(adapter, 'editor.save', {'document_ref': row['document_ref'],
                     'expected_revision': row['revision']}, confirmed=True)
    assert saved.status == ActionStatus.APPLIED
    assert commits == [editor.toPlainText()]
    assert not port.documents()[0]['dirty']
    assert _request(adapter, 'editor.read', {'document_ref': '../../secret'}).status == ActionStatus.BLOCKED


@pytest.mark.parametrize('text', ['Bearer [REDACTED_TOKEN]', 'api_key=[REDACTED_SECRET]', 'sk-[REDACTED]'])
def test_replacement_cannot_publish_redacted_read_placeholders(qtbot, text):
    registry = EditorDocumentRegistry()
    editor = QPlainTextEdit('original')
    qtbot.addWidget(editor)
    port = QtTextDocumentPort(editor, title='Owned', registry=registry)
    row = registry.documents()[0]
    adapter = EditorDocumentsAgentAdapter(registry=registry)
    result = _request(adapter, 'editor.replace', {'document_ref': row['document_ref'],
                      'expected_revision': row['revision'], 'text': text})
    assert result.error_code == 'editor.redacted_replacement'
    assert editor.toPlainText() == 'original'


def _command(controller, kind):
    return next(command for command in reversed(controller.host.editor.commands) if command['type'] == kind)


def _post(controller, kind, payload):
    controller.host.qt_bridge.postEvent(json.dumps({'type': kind, 'payload': payload}))


def _capture(controller, text):
    command = _command(controller, 'checkpointDocuments')
    _post(controller, 'documentsCheckpointed', {'requestId': command['requestId'], 'success': True,
           'documents': [{**binding, 'text': text} for binding in command['documents']]})


def test_monaco_read_captures_last_browser_keystroke_and_cancellation(monkeypatch, tmp_path, qtbot):
    controller, store, _, _ = _controller(monkeypatch, tmp_path)
    qtbot.addWidget(controller.parent)
    controller.initialize()
    snapshot = controller.set_text('cached', clean=True)
    port = controller.agent_documents
    job = port.execute('read', snapshot.document_id)
    qtbot.waitUntil(lambda: bool(controller.host.checkpoints.pending))
    _capture(controller, 'last browser keystroke')
    receipt = port.operation_status(job['operation_ref'])
    assert receipt['state'] == 'completed'
    assert receipt['text'] == 'last browser keystroke'
    assert receipt['dirty']
    job = port.execute('read', snapshot.document_id)
    port.cancel(job['operation_ref'])
    qtbot.wait(1)
    assert port.operation_status(job['operation_ref'])['state'] == 'cancelled'
    assert not controller.host.checkpoints.pending
    port._fail(job['operation_ref'], 'editor.late_checkpoint_failure')
    assert port.operation_status(job['operation_ref'])['state'] == 'cancelled'
    for _ in range(34):
        queued = port.execute('read', snapshot.document_id)
        port.cancel(queued['operation_ref'])
    qtbot.wait(1)  # Queued callbacks for evicted cancelled jobs remain harmless.
    assert len(port.jobs) == 32
    assert not controller.host.checkpoints.pending


def test_monaco_patch_rejects_stale_capture_then_waits_for_editor_ack(monkeypatch, tmp_path, qtbot):
    controller, store, _, _ = _controller(monkeypatch, tmp_path)
    qtbot.addWidget(controller.parent)
    controller.initialize()
    snapshot = controller.set_text('cached', clean=True)
    port = controller.agent_documents
    revision = port.revision(snapshot)
    stale = port.execute('replace', snapshot.document_id, expected_revision=revision, text='model')
    qtbot.waitUntil(lambda: bool(controller.host.checkpoints.pending))
    _capture(controller, 'human last keystroke')
    assert port.operation_status(stale['operation_ref'])['error_code'] == 'editor.stale_revision'
    assert store.snapshot().current_text == 'human last keystroke'
    revision = port.revision(store.snapshot())
    job = port.execute('replace', snapshot.document_id, expected_revision=revision, text='model')
    qtbot.waitUntil(lambda: bool(controller.host.checkpoints.pending))
    _capture(controller, 'human last keystroke')
    command = _command(controller, 'finishCheckpoint')
    assert store.snapshot().current_text == 'human last keystroke'
    binding = controller.host.bridge.document_binding(snapshot.document_id)
    _post(controller, 'documentChanged', {**binding, 'text': 'model'})
    _post(controller, 'checkpointFinished', {'requestId': command['requestId'], 'success': True})
    assert port.operation_status(job['operation_ref'])['state'] == 'completed'
    assert store.snapshot().current_text == 'model'
    assert store.snapshot().dirty


@pytest.mark.parametrize('text', ['a\rb', 'a\r\nb\nc'])
def test_monaco_rejects_unrepresentable_line_endings_before_edit(monkeypatch, tmp_path, qtbot, text):
    controller, store, _, _ = _controller(monkeypatch, tmp_path)
    qtbot.addWidget(controller.parent)
    controller.initialize()
    snapshot = controller.host.set_text('original', clean=True)
    port = controller.agent_documents
    job = port.execute('replace', snapshot.document_id, text=text)
    qtbot.waitUntil(lambda: bool(controller.host.checkpoints.pending))
    _capture(controller, 'original')
    result = port.operation_status(job['operation_ref'])
    assert result == {'state': 'failed', 'error_code': 'editor.unsupported_line_endings', 'mutation_applied': False}
    assert store.snapshot().current_text == 'original'
    assert not controller.host.checkpoints.pending


@needs_built_editor
def test_monaco_native_checkpoint_edit_and_undo():
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run([sys.executable, str(root / 'tests/probe_agent_editor_monaco.py')], cwd=root,
                            env={**os.environ, 'QT_QPA_PLATFORM': 'offscreen',
                                 'QTWEBENGINE_CHROMIUM_FLAGS': '--disable-gpu'},
                            capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout.strip().splitlines()[-1]) == {'acknowledged_edit': True, 'native_undo': True}


def test_monaco_save_rechecks_captured_revision_before_disk_write(monkeypatch, tmp_path, qtbot):
    controller, store, _, _ = _controller(monkeypatch, tmp_path)
    qtbot.addWidget(controller.parent)
    controller.initialize()
    errors = []
    monkeypatch.setattr(controller, '_show_error', errors.append)
    target = tmp_path / 'owned.py'
    target.write_text('original', encoding='utf-8')
    snapshot = controller.open_path(target)
    port = controller.agent_documents
    revision = port.revision(snapshot)
    job = port.execute('save', snapshot.document_id, expected_revision=revision)
    qtbot.waitUntil(lambda: bool(controller.host.checkpoints.pending))
    _capture(controller, 'human unsent edit')
    assert port.operation_status(job['operation_ref'])['state'] == 'failed'
    assert target.read_text(encoding='utf-8') == 'original'
    assert store.snapshot().current_text == 'human unsent edit'
    assert not controller.host.checkpoints.pending


def test_editor_completed_job_budget_does_not_disable_future_reads():
    class Port:
        counter = 0
        def is_alive(self): return True
        def documents(self):
            return [{'document_id': 'owned', 'revision': 'a' * 64, 'read_only': False, 'can_save': False}]
        def execute(self, *args, **kwargs):
            self.counter += 1
            return {'state': 'pending', 'operation_ref': str(self.counter)}
        def operation_status(self, token):
            return {'state': 'completed', 'text': token, 'revision': 'a' * 64}
    registry, owner = EditorDocumentRegistry(), Port()
    registry.register(owner)
    ref = registry.documents()[0]['document_ref']
    adapter = EditorDocumentsAgentAdapter(registry=registry)
    for index in range(45):
        result = adapter.apply(ActionRequest('editor.read', {'document_ref': ref}), _spec('editor.read'))
        assert result.status == ActionStatus.APPLIED
        assert adapter.operation_status(result.output_payload['operation_ref'])['text'] == str(index + 1)
    assert len(adapter._jobs) == 32


def test_monaco_owner_save_finishes_only_after_editor_ack(monkeypatch, tmp_path, qtbot):
    from tests.test_codegen_document_workflow import _finish
    controller, store, _, _ = _controller(monkeypatch, tmp_path)
    qtbot.addWidget(controller.parent)
    controller.initialize()
    controller.test_errors = []
    monkeypatch.setattr(controller, '_show_error', controller.test_errors.append)
    target = tmp_path / 'owned.py'
    target.write_text('original', encoding='utf-8')
    snapshot = controller.open_path(target)
    binding = controller.host.bridge.document_binding(snapshot.document_id)
    _post(controller, 'documentChanged', {**binding, 'text': 'agent draft'})
    port = controller.agent_documents
    job = port.execute('save', snapshot.document_id, expected_revision=port.revision(store.snapshot()))
    qtbot.waitUntil(lambda: bool(controller.host.checkpoints.pending))
    _capture(controller, 'agent draft')
    _finish(controller, qtbot)
    assert port.operation_status(job['operation_ref'])['state'] == 'completed'
    assert target.read_text(encoding='utf-8') == 'agent draft'
    assert not store.snapshot().dirty
