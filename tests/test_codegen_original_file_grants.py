"""Owner-issued original file grants; local files only, no model or GUI launch."""
from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from ide_interaction.agent_handoff_v2.write_policy import WritePolicyEvaluator, WritePolicyViolation
from ide_interaction.codegen.agent_core.workspace_tools import WorkspaceToolService
from ide_interaction.codegen.agent_core.workspace_recovery import WorkspaceChangeJournal, WorkspaceJournalError


@pytest.fixture
def originals(tmp_path):
    workspace = tmp_path / 'code'
    source = tmp_path / 'source'
    workspace.mkdir()
    source.mkdir()
    project = source / 'canonical.json'
    project.write_text('{"geometry":{"x":1}}\n', encoding='utf-8')
    other = source / 'unrelated.json'
    other.write_text('unrelated', encoding='utf-8')
    return workspace, project, other


def policy(workspace, files=(), deny=(), read_files=()):
    return WritePolicyEvaluator.from_payload(workspace_root=workspace,
        write_policy=dict(roots=['workspace://'], allow=['*.py', '*.json'], deny=list(deny),
                          project_files=[str(path) for path in files],
                          read_files=[str(path) for path in read_files]))


def request(path, command='str_replace', **kwargs):
    result = dict(tool='file', command=command, path=str(path))
    if command == 'str_replace':
        result.update(old_str='"x":1', new_str='"x":2')
    result.update(kwargs)
    return result


def record(journal, result):
    journal.record_observation(tool_name='screph_file', observation=SimpleNamespace(**result.data))


def test_sibling_original_view_edit_undo_and_request_rollback(originals):
    workspace, project, _ = originals
    grant = policy(workspace, [project])
    service = WorkspaceToolService(workspace_root=workspace, write_policy=grant)
    journal = WorkspaceChangeJournal(workspace, write_policy=grant)
    assert not service.execute(request(project, 'view')).is_error
    before = project.read_bytes()
    changed = service.execute(request(project))
    assert not changed.is_error and changed.data['mutation_applied'] is True
    assert json.loads(project.read_text())['geometry']['x'] == 2
    record(journal, changed)
    assert journal.applied_payload()[0]['path'] == str(project)
    undone = service.execute(request(project, 'undo_edit'))
    assert not undone.is_error and project.read_bytes() == before
    record(journal, undone)
    assert journal.applied_payload() == []
    record(journal, service.execute(request(project)))
    rollback = journal.rollback()
    assert rollback.success and rollback.restored_paths == (str(project),)
    assert project.read_bytes() == before


@pytest.mark.parametrize('grant_kind', ['none', 'empty', 'other'])
@pytest.mark.parametrize('command', ['view', 'str_replace'])
def test_external_paths_require_exact_owner_membership(originals, grant_kind, command):
    workspace, project, other = originals
    grant = None if grant_kind == 'none' else policy(workspace, [other] if grant_kind == 'other' else [])
    result = WorkspaceToolService(workspace_root=workspace, write_policy=grant).execute(request(project, command))
    assert result.is_error and result.error_code == 'write_policy_violation'
    assert json.loads(project.read_text())['geometry']['x'] == 1


def test_grant_does_not_authorize_siblings_directories_or_parent_traversal(originals):
    workspace, project, other = originals
    service = WorkspaceToolService(workspace_root=workspace, write_policy=policy(workspace,[project]))
    for path in [other, project.parent, project.parent/'new.json',
                 workspace/'..'/'source'/project.name, '../source/canonical.json']:
        assert service.execute(request(path,'view')).is_error
        assert service.execute(request(path)).is_error
    assert service.execute(dict(tool='workspace',command='list',path=str(project.parent))).is_error
    assert service.execute(dict(tool='search',pattern='geometry',path=str(project))).is_error


def test_original_grant_keeps_protected_and_explicit_denials(originals):
    workspace, project, _ = originals
    protected = project.parent/'.screph'/'binding.json'
    protected.parent.mkdir()
    protected.write_text('protected')
    inside = workspace/'private.json'
    inside.write_text('private')
    grant = policy(workspace,[project,protected,inside],deny=['canonical.json','private.json','.screph/**'])
    service = WorkspaceToolService(workspace_root=workspace, write_policy=grant)
    for file in [project,protected,inside]:
        assert not service.execute(request(file,'view')).is_error
        assert service.execute(request(file)).error_code == 'write_policy_violation'


@pytest.mark.parametrize('absolute', [True, False])
def test_exact_working_copy_grant_keeps_control_and_cas_protected(originals, absolute):
    workspace, project, _ = originals
    delivery = workspace / '.screph/agent_handoff/deliveries/job'
    delivery.mkdir(parents=True)
    selected = delivery/'canonical.json'
    selected.write_bytes(project.read_bytes())
    manifest = delivery/'manifest.json'
    manifest.write_text('control')
    transport = delivery/'transport.json'
    transport.write_text('control')
    cas = workspace/'.screph/agent_documents/objects/abc.json'
    cas.parent.mkdir(parents=True)
    cas.write_text('baseline')
    grant = policy(workspace,[selected])
    service = WorkspaceToolService(workspace_root=workspace,write_policy=grant)
    path = selected if absolute else selected.relative_to(workspace)
    result = service.execute(request(path))
    assert not result.is_error and json.loads(selected.read_text())['geometry']['x']==2
    assert json.loads(project.read_text())['geometry']['x']==1
    journal = WorkspaceChangeJournal(workspace,write_policy=grant)
    record(journal,result)
    assert journal.rollback().success
    for file in [manifest,transport,cas]:
        target = file if absolute else file.relative_to(workspace)
        assert service.execute(request(target)).error_code=='write_policy_violation'
    assert manifest.read_text()==transport.read_text()=='control' and cas.read_text()=='baseline'


def test_owner_payload_is_captured_and_file_contents_are_mutable(originals):
    workspace, project, other = originals
    payload = dict(roots=['workspace://'],allow=['*.json'],deny=[],project_files=[str(project)])
    grant = WritePolicyEvaluator.from_payload(workspace_root=workspace,write_policy=payload)
    payload['project_files'].append(str(other))
    service = WorkspaceToolService(workspace_root=workspace,write_policy=grant)
    assert service.execute(request(other,'view')).is_error
    replacement = project.with_suffix('.new')
    replacement.write_text('{"geometry":{"x":1}}\n')
    replacement.replace(project)
    assert not service.execute(request(project)).is_error


@pytest.mark.parametrize('target', ['workspace', 'source'])
def test_directory_substitution_revokes_original_access(originals, target):
    workspace, project, _ = originals
    service = WorkspaceToolService(workspace_root=workspace,write_policy=policy(workspace,[project]))
    directory = workspace if target == 'workspace' else project.parent
    directory.rename(directory.with_name(directory.name+'-old'))
    directory.mkdir()
    if target == 'source':
        project.write_text('{"geometry":{"x":1}}\n')
    assert service.execute(request(project,'view')).error_code == 'write_policy_violation'
    assert service.execute(request(project)).error_code == 'write_policy_violation'


def test_hardlink_rejected_at_capture_and_after_grant(originals):
    workspace, project, other = originals
    grant = policy(workspace,[project])
    linked = other.with_name('linked.json')
    os.link(project, linked)
    with pytest.raises(WritePolicyViolation,match='single-link'):
        policy(workspace,[project])
    service = WorkspaceToolService(workspace_root=workspace,write_policy=grant)
    assert service.execute(request(project,'view')).error_code == 'write_policy_violation'
    assert service.execute(request(project)).error_code == 'write_policy_violation'


@pytest.mark.skipif(os.name != 'nt', reason='native Windows junction guard')
def test_original_parent_junction_is_never_followed(originals):
    import _winapi
    workspace, project, _ = originals
    grant = policy(workspace,[project])
    old = project.parent.with_name('renamed-source')
    project.parent.rename(old)
    _winapi.CreateJunction(str(old), str(project.parent))
    with pytest.raises(WritePolicyViolation):
        policy(workspace,[project])
    result = WorkspaceToolService(workspace_root=workspace,write_policy=grant).execute(request(project))
    assert result.error_code == 'write_policy_violation'
    assert json.loads((old/project.name).read_text())['geometry']['x'] == 1


@pytest.mark.parametrize('guard_kind', ['captured','live'])
def test_external_original_dirty_buffers_are_preserved(originals,guard_kind):
    from ide_interaction.codegen.editor_documents import DocumentStore
    workspace, project, _ = originals
    original = project.read_text()
    store = DocumentStore()
    store.open_document(original,file_path=project,clean=True)
    guards = [dict(workspace_path=str(project),document_id='original-tab')] if guard_kind=='captured' else []
    service = WorkspaceToolService(workspace_root=workspace,write_policy=policy(workspace,[project]),
                                   dirty_buffer_guards=guards)
    store.update_active_text('unsaved original geometry')
    result = service.execute(request(project))
    assert result.error_code == 'dirty_buffer_conflict'
    assert project.read_text()==original and store.active_text()=='unsaved original geometry'
    assert not service.execute(request(project,'view')).is_error


def test_external_undo_and_request_rollback_preserve_intervening_edits(originals):
    workspace,project,_ = originals
    grant=policy(workspace,[project])
    service=WorkspaceToolService(workspace_root=workspace,write_policy=grant)
    journal=WorkspaceChangeJournal(workspace,write_policy=grant)
    record(journal,service.execute(request(project)))
    project.write_text('user updated original')
    assert service.execute(request(project,'undo_edit')).error_code=='workspace_edit_conflict'
    assert journal.rollback().conflicts==(str(project),)
    assert project.read_text()=='user updated original'


def test_journal_cannot_gain_authority_from_model_receipt(originals):
    workspace, project, other = originals
    grant=policy(workspace,[project])
    journal=WorkspaceChangeJournal(workspace,write_policy=grant)
    receipt=SimpleNamespace(command='str_replace',path=str(other),mutation_applied=True,
                            prev_exist=True,old_content='old',new_content='new')
    with pytest.raises(WorkspaceJournalError,match='mutation was applied'):
        journal.record_observation(tool_name='screph_file',observation=receipt)
    assert journal.applied_payload()[0]['mutation_applied'] is True
    assert not journal.rollback().success
    assert other.read_text()=='unrelated'
    with pytest.raises(ValueError,match='cannot change'):
        journal.bind_write_policy(policy(workspace,[project,other]))


def test_native_codex_uses_same_grant_and_reports_journal_failure(originals,monkeypatch):
    from tests.test_codegen_codex_tools import _tools
    workspace,project,_=originals
    payload=dict(roots=['workspace://'],allow=['*.json'],deny=[],project_files=[str(project)])
    tools=_tools(workspace,write_policy=payload)
    result=tools.call_tool('screph_file',dict(command='str_replace',path=str(project),old_str='"x":1',new_str='"x":2'))
    assert not result.is_error
    assert tools.journal.applied_payload()[0]['path']==str(project)
    assert tools.journal.rollback().success
    tools.close()
    failing=_tools(workspace,write_policy=payload)
    def fail(**kwargs):
        raise OSError('fixture journal unavailable')
    monkeypatch.setattr(failing.journal,'_record_observation',fail)
    result=failing.call_tool('screph_file',dict(command='str_replace',path=str(project),old_str='"x":1',new_str='"x":2'))
    assert result.is_error and 'mutation was applied' in result.content[0]['text']
    assert json.loads(project.read_text())['geometry']['x']==2
    assert failing.journal.applied_payload()[0]['mutation_applied'] is True
    assert not failing.journal.rollback().success
    failing.close()


def test_native_openhands_file_observation_is_recoverable_with_same_owner_grant(originals,monkeypatch):
    from tests.test_codegen_openhands_screph_native_tools import _import_native_tools_with_fake_openhands
    workspace,project,_=originals
    module=_import_native_tools_with_fake_openhands(monkeypatch)
    grant=policy(workspace,[project])
    executor=module.ScrephFileExecutor(workspace_root=workspace,write_policy=grant)
    journal=WorkspaceChangeJournal(workspace,write_policy=grant)
    result=executor(module.ScrephFileAction(command='str_replace',path=str(project),
        old_str='"x":1',new_str='"x":2'))
    assert not result.is_error and result.mutation_applied is True
    journal.record_observation(tool_name='screph_file',observation=result)
    assert journal.applied_payload()[0]['path']==str(project)
    assert journal.rollback().success
    assert json.loads(project.read_text())['geometry']['x']==1


def test_readonly_external_guide_is_readable_but_never_writable(originals):
    workspace, project, guide = originals
    guide.write_text('Product guide: immutable documentation',encoding='utf-8')
    adjacent=guide.with_name('another-guide.md')
    adjacent.write_text('not granted')
    grant=policy(workspace,[project],read_files=[guide])
    service=WorkspaceToolService(workspace_root=workspace,write_policy=grant)
    result=service.execute(request(guide,'view'))
    assert not result.is_error and 'immutable documentation' in result.text
    for command in ['str_replace','insert','undo_edit','create']:
        assert service.execute(request(guide,command)).error_code=='write_policy_violation'
    assert service.execute(request(adjacent,'view')).error_code=='write_policy_violation'
    assert service.execute(request(guide.parent,'view')).is_error
    assert service.execute(request('../source/unrelated.json','view')).is_error
    assert not service.execute(request(project)).is_error
    assert guide.read_text()=='Product guide: immutable documentation'


def test_readonly_workspace_input_does_not_inherit_generic_write_allow(originals):
    workspace,_,_=originals
    guide=workspace/'guide.json'
    guide.write_text('immutable guide')
    service=WorkspaceToolService(workspace_root=workspace,write_policy=policy(workspace,read_files=[guide]))
    assert not service.execute(request(guide.name,'view')).is_error
    assert service.execute(request(guide.name)).error_code=='write_policy_violation'
    assert guide.read_text()=='immutable guide'


def test_readonly_grants_capture_owner_payload_and_reject_directory_replacement(originals):
    workspace,_,guide=originals
    extra=guide.with_name('extra.json');extra.write_text('not granted')
    payload=dict(roots=['workspace://'],allow=['*.json'],deny=[],read_files=[str(guide)])
    grant=WritePolicyEvaluator.from_payload(workspace_root=workspace,write_policy=payload)
    payload['read_files'].append(str(extra))
    service=WorkspaceToolService(workspace_root=workspace,write_policy=grant)
    assert service.execute(request(extra,'view')).is_error
    guide.parent.rename(guide.parent.with_name('old-guides'))
    guide.parent.mkdir();guide.write_text('replacement guide')
    assert service.execute(request(guide,'view')).error_code=='write_policy_violation'


def test_readonly_hardlink_and_unsafe_declared_paths_are_rejected(originals):
    workspace,_,guide=originals
    grant=policy(workspace,read_files=[guide])
    os.link(guide,guide.with_name('linked-guide.json'))
    service=WorkspaceToolService(workspace_root=workspace,write_policy=grant)
    assert service.execute(request(guide,'view')).error_code=='write_policy_violation'
    with pytest.raises(WritePolicyViolation,match='single-link'):
        policy(workspace,read_files=[guide])
    for raw in [guide.parent, '../source/unrelated.json', workspace/'..'/'source'/guide.name]:
        with pytest.raises(WritePolicyViolation):
            policy(workspace,read_files=[raw])


@pytest.mark.skipif(os.name!='nt',reason='native Windows junction guard')
def test_readonly_guide_parent_junction_is_rejected(originals):
    import _winapi
    workspace,_,guide=originals
    grant=policy(workspace,read_files=[guide])
    old=guide.parent.with_name('original-guides')
    guide.parent.rename(old)
    _winapi.CreateJunction(str(old),str(guide.parent))
    with pytest.raises(WritePolicyViolation):
        policy(workspace,read_files=[guide])
    result=WorkspaceToolService(workspace_root=workspace,write_policy=grant).execute(request(guide,'view'))
    assert result.error_code=='write_policy_violation'


def test_task_schema_exposes_only_bounded_readonly_file_list(originals):
    from jsonschema import validate, ValidationError
    workspace,_,guide=originals
    schema=json.loads((Path(__file__).parents[1]/'schemas/screph-agent-task-3.0.0.schema.json').read_text())
    contract=schema['properties']['write_policy']
    payload=dict(roots=['workspace://'],allow=['*.json'],deny=[],
                 enforcement_required='adapter_or_sandbox',read_files=[str(guide)])
    validate(payload,contract)
    for invalid in [[str(guide),str(guide)],str(guide),[None]]:
        with pytest.raises(ValidationError):
            validate(dict(payload,read_files=invalid),contract)
