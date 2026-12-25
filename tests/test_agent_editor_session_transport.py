"""Explicit two-process broker ownership and revocable editor authority."""
from dataclasses import replace
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject
from PySide6.QtWidgets import QWidget, QPlainTextEdit, QVBoxLayout

from ai_agent.adapters.editor_documents import EditorDocumentsAgentAdapter
from ai_agent.adapters.editor_documents_schemas import editor_document_specs
from ai_agent.contracts import ActionRequest, ActionStatus
from ide_interaction.codegen import agent_runtime
from ide_interaction.codegen.agent_ide import AgentIdeActionRequest
from ide_interaction.codegen.navigation import session_transport as navigation
from ide_interaction.codegen.navigation.contracts import ObjectCatalog
from ide_interaction.codegen.editor_documents.session_transport import MAX_WIRE_BYTES, _bounded
from ui_common.editor_documents import EditorDocumentRegistry
from ui_common.editor_text_port import QtTextDocumentPort
from tests.built_editor import needs_built_editor

pytestmark = pytest.mark.usefixtures('qt_application')


@pytest.fixture
def remote(monkeypatch, tmp_path, qtbot):
    paths = SimpleNamespace(session_dir=tmp_path / 'session', action_requests_dir=tmp_path / 'session/action_requests')
    monkeypatch.setattr(navigation, 'build_codegen_session_paths', lambda session: paths)
    monkeypatch.setattr(agent_runtime, 'CODEGEN_INSTANCES_DIR', tmp_path / 'instances')
    canonical = tmp_path / 'project.json'
    canonical.write_text(json.dumps({'project_info': {'project_id': 'editor_project'}}), encoding='utf-8')
    target = tmp_path / 'owned.py'
    target.write_text('original 😀\n', encoding='utf-8')
    window = QObject()
    window.code_navigation_adapter = SimpleNamespace(catalog=lambda: ObjectCatalog('editor_project', ()))
    binding = navigation.bind_selector_session(window, 'editor_session', tmp_path, canonical)
    port = binding.editor_documents
    registry = EditorDocumentRegistry()
    registry.register(port)
    worker = subprocess.Popen([sys.executable, str(Path(__file__).with_name('probe_remote_editor_codegen.py')), str(tmp_path)],
        cwd=Path(__file__).resolve().parents[1], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        env={**os.environ, 'QT_QPA_PLATFORM': 'offscreen', 'QTWEBENGINE_CHROMIUM_FLAGS': '--disable-gpu'},
        text=True, encoding='utf-8', errors='replace')
    try:
        qtbot.waitUntil(lambda: (tmp_path / 'ready.json').exists() or worker.poll() is not None, timeout=25000)
        assert worker.poll() is None, worker.communicate()
        qtbot.waitUntil(lambda: any(row['title'] == 'owned.py' for row in port.documents()), timeout=8000)
        row = next(row for row in registry.documents() if row['title'] == 'owned.py')
        yield EditorDocumentsAgentAdapter(registry=registry), binding, port, row, target
    finally:
        binding.close()
        (tmp_path / 'stop').touch()
        try:
            stdout, stderr = worker.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            worker.terminate()
            stdout, stderr = worker.communicate(timeout=5)
        assert worker.returncode == 0, stdout + stderr


def spec(kind):
    return next(item for item in editor_document_specs() if item.kind == kind)


def terminal(adapter, result, qtbot):
    token = result.output_payload['operation_ref']
    qtbot.waitUntil(lambda: adapter.operation_status(token)['state'] != 'pending', timeout=8000)
    return adapter.operation_status(token)


@needs_built_editor
def test_separate_monaco_owner_read_approved_edit_and_save(remote, qtbot):
    adapter, binding, port, row, target = remote
    request = ActionRequest('editor.read', {'document_ref': row['document_ref']})
    read = terminal(adapter, adapter.apply(request, spec(request.kind)), qtbot)
    assert read['state'] == 'completed'
    assert read['text'].rstrip() == 'original 😀'
    assert 'file_path' not in read
    request = ActionRequest('editor.replace', {'document_ref': row['document_ref'],
        'expected_revision': read['revision'], 'text': 'agent 😀\n'}, request_id='approved_turn')
    preview = adapter.preview(request, spec(request.kind))
    assert preview.preview_token
    assert target.read_text(encoding='utf-8') == 'original 😀\n'
    result = adapter.apply(replace(request, confirmed=True, preview_token=preview.preview_token), spec(request.kind))
    edited = terminal(adapter, result, qtbot)
    assert edited['state'] == 'completed', edited
    assert edited['dirty']
    assert adapter.apply(replace(request, confirmed=True, preview_token=preview.preview_token), spec(request.kind)).status == ActionStatus.BLOCKED
    qtbot.waitUntil(lambda: any(item['document_id'] == next(item['document_id'] for item in port.rows if item['title'] == 'owned.py')
                                  and item['revision'] == edited['revision'] for item in port.documents()), timeout=5000)
    save = ActionRequest('editor.save', {'document_ref': row['document_ref'], 'expected_revision': edited['revision']}, request_id='save_turn')
    preview = adapter.preview(save, spec(save.kind))
    saved = terminal(adapter, adapter.apply(replace(save, confirmed=True, preview_token=preview.preview_token), spec(save.kind)), qtbot)
    assert saved['state'] == 'completed', saved
    assert not saved['dirty']
    assert target.read_text(encoding='utf-8') == 'agent 😀\n'


@needs_built_editor
def test_remote_request_cancel_expiry_and_foreign_peer(remote, qtbot):
    adapter, binding, port, row, target = remote
    native = next(item['document_id'] for item in port.rows if item['title'] == 'owned.py')
    pending = port.execute('read', native)
    port.cancel(pending['operation_ref'])
    assert port.operation_status(pending['operation_ref'])['state'] == 'cancelled'
    assert target.read_text(encoding='utf-8') == 'original 😀\n'
    base = port.requests[pending['operation_ref']]
    for changes in ({'expires_at': 0.0}, {'peer': {**base.payload['peer'], 'endpoint_token': 'foreign'}}):
        request = AgentIdeActionRequest.create(session_id=base.session_id, conversation_id=base.conversation_id,
            target='navigation', kind='action', title='Invalid editor request', prompt='Bound request test.',
            action_kind=base.action_kind, requires_confirmation=False, payload={**base.payload, **changes})
        binding._store.submit(request)
        qtbot.waitUntil(lambda: binding._store.get(request.request_id).status != 'pending', timeout=8000)
        assert binding._store.get(request.request_id).status == 'rejected'
    read = terminal(adapter, adapter.apply(ActionRequest('editor.read', {'document_ref': row['document_ref']}), spec('editor.read')), qtbot)
    assert read['text'].rstrip() == 'original 😀'


def test_remote_json_budget_counts_utf8(qtbot):
    with pytest.raises(ValueError, match='transport_budget'):
        _bounded({'text': '😀' * (MAX_WIRE_BYTES // 4)})


@pytest.fixture
def visual_pair(monkeypatch, tmp_path, qtbot):
    from ide_interaction.codegen.editor_documents.session_transport import EditorSessionServer
    paths = SimpleNamespace(session_dir=tmp_path / 'session', action_requests_dir=tmp_path / 'session/action_requests')
    monkeypatch.setattr(navigation, 'build_codegen_session_paths', lambda session: paths)
    monkeypatch.setattr(agent_runtime, 'CODEGEN_INSTANCES_DIR', tmp_path / 'instances')
    canonical = tmp_path / 'project.json'
    canonical.write_text(json.dumps({'project_info': {'project_id': 'editor_project'}}), encoding='utf-8')
    class Settings:
        mode = 'show_all'
        def get_setting(self, key, default): return self.mode
    window = QObject()
    window.settings_manager = Settings()
    window.code_navigation_adapter = SimpleNamespace(catalog=lambda: ObjectCatalog('editor_project', ()))
    binding = navigation.bind_selector_session(window, 'editor_session', tmp_path, canonical)
    instance = agent_runtime.create_codegen_instance(session_id='editor_session', context_path=str(tmp_path / 'context.json'),
                                                     shutdown_request_path=str(tmp_path / 'shutdown.json'))
    agent_runtime.register_codegen_instance(instance)
    host = QWidget()
    qtbot.addWidget(host)
    layout = QVBoxLayout(host)
    editor = QPlainTextEdit('original', host)
    layout.addWidget(editor)
    host.resize(600, 400)
    host.show()
    class Port(QtTextDocumentPort):
        def __init__(self):
            super().__init__(editor, title='Owned draft', registry=EditorDocumentRegistry())
            self.jobs = {}
            self.controller = SimpleNamespace(host=SimpleNamespace(activate_document=lambda native: None))
            self.controller_ref = lambda: self.controller
        def execute(self, kind, native, *, authorize=None, authorize_worker=None, **arguments):
            if authorize is not None: authorize()
            if kind == 'save' and authorize_worker is not None:
                # This synchronous fixture simulates the save commit boundary.
                # Keep its explicit guard instead of forwarding it to the
                # GUI-only QtTextDocumentPort or silently dropping it.
                authorize_worker()
            result = super().execute(kind, native, **arguments)
            token = str(len(self.jobs))
            self.jobs[token] = {**result, 'operation': kind}
            return {'state': 'pending', 'operation_ref': token}
        def operation_status(self, token): return self.jobs[token]
        def cancel(self, token): pass
    port = Port()
    client = navigation.NavigationSessionClient(session_id='editor_session', workspace=tmp_path,
        project_id='editor_project', instance_reference=instance.reference(), parent=host)
    server = client.editor_documents = EditorSessionServer(client, port)
    remote = binding.editor_documents
    remote.refresh()
    server.poll()
    remote.refresh()
    assert remote.rows
    try:
        yield binding, server, remote, port, editor, window.settings_manager
    finally:
        binding.close()
        client.close()
        agent_runtime.unregister_codegen_instance(instance)


def _visual_edit(server, remote):
    row = remote.rows[0]
    job = remote.execute('replace', row['document_id'], expected_revision=row['revision'], text='actual change')
    server.poll()
    server.poll()
    return job['operation_ref']


def test_code_presentation_stop_after_receipt_before_queued_reveal(visual_pair):
    binding, server, remote, owner, editor, settings = visual_pair
    token = _visual_edit(server, remote)
    assert editor.toPlainText() == 'actual change'
    assert server.presentation is not None
    assert remote.operation_status(token)['state'] == 'pending'
    remote.cancel(token)
    server._present()
    assert server.presenter.cursor is None
    assert remote.operation_status(token)['state'] == 'cancelled'


def test_code_presentation_uses_actual_widget_and_quiet_change_settles_receipt(visual_pair, qtbot):
    binding, server, remote, owner, editor, settings = visual_pair
    token = _visual_edit(server, remote)
    qtbot.waitUntil(lambda: server.presenter.cursor is not None, timeout=3000)
    assert server.presenter.cursor.parentWidget() is editor.window()
    assert remote.operation_status(token)['state'] == 'pending'
    settings.mode = 'quiet'
    binding._publish(force=True)
    server.poll()
    assert not server.presenter.active
    assert remote.operation_status(token)['state'] == 'completed'
    assert editor.toPlainText() == 'actual change'


def test_code_quiet_mutation_has_no_cursor_or_delayed_pacing(visual_pair):
    binding, server, remote, owner, editor, settings = visual_pair
    settings.mode = 'quiet'
    binding._publish(force=True)
    token = _visual_edit(server, remote)
    assert remote.operation_status(token)['state'] == 'completed'
    assert server.presentation is None
    assert server.presenter.cursor is None
    assert editor.toPlainText() == 'actual change'


def test_two_completed_mutations_serialize_one_cursor_without_replaying_effect(visual_pair, qtbot):
    binding, server, remote, owner, editor, settings = visual_pair
    saved = []
    owner.commit = lambda text: saved.append(text) is None
    first = _visual_edit(server, remote)
    first_request = server.presentation[0].request_id
    row = remote.rows[0]
    second = remote.execute('save', row['document_id'], expected_revision=owner.revision())['operation_ref']
    server.poll()  # Start the owner save while the edit receipt awaits feedback.
    server.poll()  # Both owner effects have completed; only the first owns the cursor.
    assert server.presentation[0].request_id == first_request
    assert second in server.active
    assert remote.operation_status(second)['state'] == 'pending'
    assert saved == ['actual change']
    server.presenter.cancel()
    server._presentation_finished()
    server.poll()
    assert remote.operation_status(first)['state'] == 'completed'
    assert server.presentation[0].request_id == second
    qtbot.waitUntil(lambda: remote.operation_status(second)['state'] == 'completed', timeout=6000)
    assert saved == ['actual change']
    assert len(owner.jobs) == 2


def test_transient_status_sharing_denial_retries_without_repeating_effect(visual_pair, monkeypatch):
    from ide_interaction.codegen.editor_documents import session_transport as transport
    binding, server, remote, owner, editor, settings = visual_pair
    settings.mode = 'quiet'
    token = _visual_edit(server, remote)
    original = transport._record
    failed = []
    def sharing_denial(store, candidate):
        if candidate == token and not failed:
            failed.append(True)
            raise PermissionError('simulated publication sharing denial')
        return original(store, candidate)
    monkeypatch.setattr(transport, '_record', sharing_denial)
    assert remote.operation_status(token)['state'] == 'pending'
    assert remote.operation_status(token)['state'] == 'completed'
    assert len(owner.jobs) == 1
    assert editor.toPlainText() == 'actual change'


def test_remote_receipt_rejects_unknown_path_fields_and_invalid_document_shape():
    from ide_interaction.codegen.editor_documents.session_transport import _validated_receipt
    with pytest.raises(ValueError, match='invalid_receipt'):
        _validated_receipt({'state': 'completed', 'mutation_applied': False, 'file_path': 'arbitrary'}, 'read')
    with pytest.raises(ValueError, match='invalid_receipt'):
        _validated_receipt({'state': 'completed', 'mutation_applied': False, 'documents': [{}]}, 'list')


def test_close_retries_cancelled_terminal_publication_without_owner_replay(visual_pair, monkeypatch):
    binding, server, remote, owner, editor, settings = visual_pair
    token = _visual_edit(server, remote)
    resolve = server.client_ref()._store.resolve
    denied = []
    def sharing_denial(resolution):
        if resolution.request_id == token and not denied:
            denied.append(True)
            raise PermissionError('simulated terminal publication sharing denial')
        return resolve(resolution)
    monkeypatch.setattr(server.client_ref()._store, 'resolve', sharing_denial)
    server.close()
    assert token in server.pending_terminal
    assert token in server.active
    server.poll()
    assert not server.pending_terminal
    assert token not in server.active
    assert remote.operation_status(token)['state'] == 'cancelled'
    assert len(owner.jobs) == 1
    assert editor.toPlainText() == 'actual change'
