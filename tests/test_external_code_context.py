"""Scoped app-control Code opening; no editor, provider or program launch."""
from copy import deepcopy
import hashlib
from types import SimpleNamespace

from jsonschema import ValidationError, validate
import pytest

from ai_agent.external.code_context import open_code_context
from ai_agent.external.control_catalog import control_catalog
from runtime.agent_hosts.mcp_server import McpClient

CODEX, CLAUDE = McpClient('Codex', 'a' * 32), McpClient('Claude Code', 'b' * 32)


@pytest.fixture
def context(tmp_path, monkeypatch):
    from ide_interaction.codegen import workspace_entry
    workspace = tmp_path / 'workspace'; workspace.mkdir()
    source = workspace / 'script.py'; source.write_text('print("selected")\n', encoding='utf-8')
    project = tmp_path / 'canvas.json'; project.write_text('{}', encoding='utf-8')
    state = {'project_path': str(project), 'revision': 'a' * 64, 'quarantined': False, 'dirty': False}
    document = SimpleNamespace(inspect=lambda: deepcopy(state))
    settings = object()
    control = SimpleNamespace(_code_context_receipts={}, _pending_document_operation=None,
        _tasks={}, _active=lambda record: record.active,
        _document=lambda: document, _require_current_document=lambda doc: None,
        application=SimpleNamespace(settings_manager=settings,
                                    tray_app=SimpleNamespace(selector_window=object())))
    calls = []
    active = {'path': str(source), 'dirty': False}
    owner = SimpleNamespace(port=lambda: SimpleNamespace(snapshot=lambda: {'active_document': active}))
    window = SimpleNamespace(codegen_widget=SimpleNamespace(code_workspace_owner=owner))
    def open_file(root, path, **kwargs):
        calls.append(('file', root, path, kwargs))
        return window
    def stage(root, message, **kwargs):
        calls.append(('draft', root, message, kwargs))
        return {'opened': True, 'task_submitted': False, 'draft_sha256': 'b' * 64}
    monkeypatch.setattr(workspace_entry, 'open_codegen_workspace_file', open_file)
    monkeypatch.setattr(workspace_entry, 'open_codegen_plugin_task', stage)
    args = {'idempotency_key': 'selected-node', 'workspace': str(workspace),
            'file_path': 'script.py', 'expected_sha256': hashlib.sha256(source.read_bytes()).hexdigest()}
    return SimpleNamespace(control=control, args=args, source=source, project=project,
                           state=state, calls=calls, active=active, settings=settings)


def test_opens_exact_file_stages_draft_and_replays_without_duplicate(context):
    args = {**context.args, 'message': 'Explain this workflow block.',
            'project_json': str(context.project), 'expected_document_revision': 'a' * 64}
    result = open_code_context(context.control, args, CODEX)
    assert result['status'] == 'opened'
    assert result['code_file'] == str(context.source)
    assert result['canvas_project'] == str(context.project)
    assert result['agent_draft_staged'] and result['agent_dispatched'] is False
    assert context.calls[0][1:3] == (context.source.parent, context.source)
    assert context.calls[0][3]['settings_manager'] is context.settings
    assert context.calls[0][3]['project_json'] == context.project
    assert context.calls[1][2] == args['message']
    assert open_code_context(context.control, args, CODEX) == result
    assert len(context.calls) == 2
    result['draft_receipt']['opened'] = False
    assert open_code_context(context.control, args, CODEX)['draft_receipt']['opened'] is True
    with pytest.raises(ValueError, match='idempotency_conflict'):
        open_code_context(context.control, {**args, 'message': 'different'}, CODEX)


def test_every_agent_has_its_own_receipts_and_learns_whose_task_is_open(context):
    assert open_code_context(context.control, context.args, CODEX)['status'] == 'opened'
    assert open_code_context(context.control, context.args, CLAUDE)['status'] == 'opened'
    assert len(context.calls) == 4  # The same key of another agent is another request.
    context.control._tasks['task'] = SimpleNamespace(
        active=True, client='Codex', objective='Mark the buttons', started_at='2026-12-24T10:00:00+03:00',
        conversation_id='dialogue', window=SimpleNamespace(controlled_task_status=lambda: {'status': 'running'}))
    context.control._leads = lambda client, _conversation: client is CODEX
    for client, advice in ((CODEX, 'Finish it'), (CLAUDE, 'Wait until it ends')):
        with pytest.raises(ValueError, match='task_active') as refused:
            open_code_context(context.control, {**context.args, 'idempotency_key': 'next'}, client)
        assert refused.value.details['next'].startswith(advice)


def test_code_only_never_opens_canvas_and_preserves_dirty_editor(context):
    context.active['dirty'] = True
    context.control._document = lambda: pytest.fail('No Canvas request was made')
    result = open_code_context(context.control, context.args, CODEX)
    assert result['status'] == 'opened'
    assert result['canvas_project'] is None
    assert result['dirty_buffer_preserved'] is True
    assert 'script.py' in context.calls[1][2]


@pytest.mark.parametrize('path', ['../outside.py', '/absolute.py', 'C:\\outside.py',
                                'dir/../script.py', 'script.py:stream', './script.py'])
def test_rejects_unscoped_paths_before_any_owner_call(context, path):
    with pytest.raises(ValueError, match='relative_file_required'):
        open_code_context(context.control, {**context.args, 'file_path': path}, CODEX)
    assert context.calls == []


def test_rejects_changed_source_before_open(context):
    context.source.write_text('changed', encoding='utf-8')
    with pytest.raises(ValueError, match='source_changed'):
        open_code_context(context.control, context.args, CODEX)
    assert not context.calls


def test_blocks_symlink_escape(context, tmp_path):
    outside = tmp_path / 'outside.py'; outside.write_text('outside', encoding='utf-8')
    link = context.source.parent / 'link.py'
    try:
        link.symlink_to(outside)
    except OSError as exc:
        pytest.skip(f'Windows symlink privilege unavailable: {exc}')
    with pytest.raises(ValueError, match='links_rejected'):
        open_code_context(context.control, {**context.args, 'file_path': 'link.py'}, CODEX)
    assert not context.calls


@pytest.mark.parametrize('change,error', [('path', 'canvas_project_mismatch'), ('revision', 'document_stale'),
                                        ('quarantined', 'document_quarantined'), ('missing', 'canvas_not_open')])
def test_canvas_context_must_already_match(context, change, error):
    if change == 'path': context.state['project_path'] = str(context.source)
    if change == 'revision': context.state['revision'] = 'c' * 64
    if change == 'quarantined': context.state['quarantined'] = True
    if change == 'missing': context.control.application.tray_app.selector_window = None
    with pytest.raises(ValueError, match=error):
        open_code_context(context.control, {**context.args, 'project_json': str(context.project),
                         'expected_document_revision': 'a' * 64}, CODEX)
    assert not context.calls


def test_partial_owner_failure_is_not_retried_and_does_not_stage(context, monkeypatch):
    from ide_interaction.codegen import workspace_entry
    def changed(root, path, **kwargs):
        context.calls.append(('file', root, path))
        context.source.write_text('changed while opening', encoding='utf-8')
        return SimpleNamespace(codegen_widget=SimpleNamespace(code_workspace_owner=SimpleNamespace(
            port=lambda: SimpleNamespace(snapshot=lambda: {'active_document': context.active}))))
    monkeypatch.setattr(workspace_entry, 'open_codegen_workspace_file', changed)
    result = open_code_context(context.control, context.args, CODEX)
    assert result['status'] == 'blocked'
    assert result['code_file_opened'] and result['agent_draft_staged'] is False
    assert result['error_code'].endswith('source_changed')
    assert open_code_context(context.control, context.args, CODEX) == result
    assert len(context.calls) == 1


def test_schema_requires_revision_with_project_and_rejects_arbitrary_commands(context):
    spec = next(spec for spec in control_catalog() if spec.name == 'screph_app_open_code_context')
    validate(context.args, spec.input_schema)
    with pytest.raises(ValidationError):
        validate({**context.args, 'project_json': str(context.project)}, spec.input_schema)
    with pytest.raises(ValidationError):
        validate({**context.args, 'call': 'eval'}, spec.input_schema)


def test_application_execute_routes_code_context_on_gui_dispatch(monkeypatch):
    from ai_agent.external.bootstrap import ApplicationControl
    import ai_agent.external.code_context as adapter
    control = SimpleNamespace(_refresh_tasks=lambda: None, ui_ready=True)
    expected = {'status': 'opened'}
    seen = []
    monkeypatch.setattr(adapter, 'open_code_context', lambda owner, args: (seen.append((owner, args)) or expected))
    assert ApplicationControl._execute(control, 'screph_app_open_code_context', {'file_path': 'a.py'}) == expected
    assert seen == [(control, {'file_path': 'a.py'})]
