"""Finite application-control adapter for opening Code and staging a draft.

Code owns workspace reuse, dirty documents and draft admission. Canvas is only
verified here: the caller must open the desired project through DocumentAccess
first. Nothing in this adapter sends a model turn or runs a program.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
from pathlib import Path, PureWindowsPath
import re

from . import refusals

MAX_SOURCE_BYTES = 4 * 1024 * 1024
MAX_CONTEXT_RECEIPTS = 128
MAX_MESSAGE_CHARS = 16000
_FIELDS = {'idempotency_key', 'workspace', 'file_path', 'expected_sha256',
           'message', 'project_json', 'expected_document_revision'}


def _fail(code, **details):
    raise refusals.ControlRefusal('agent.control.code_context.' + code, **details)


def _text(args, name, maximum, *, required=True):
    value = args.get(name)
    if value is None and not required:
        return None
    if not isinstance(value, str) or not value.strip() or len(value) > maximum or '\x00' in value:
        _fail('invalid_' + name)
    return value


def _digest(value, label):
    if not isinstance(value, str) or re.fullmatch(r'[a-f0-9]{64}', value) is None:
        _fail('invalid_' + label)
    return value


def _no_links(path):
    for component in (path, *path.parents):
        if component.is_symlink() or component.is_junction():
            _fail('links_rejected')


def _paths(args):
    raw_root = Path(_text(args, 'workspace', 4096))
    if not raw_root.is_absolute():
        _fail('absolute_workspace_required')
    _no_links(raw_root)
    root = raw_root.resolve(strict=True)
    if not root.is_dir():
        _fail('workspace_directory_required')
    relative = _text(args, 'file_path', 4096)
    parts = relative.replace('\\', '/').split('/')
    if (PureWindowsPath(relative).drive or relative.startswith(('/', '\\'))
            or any(part in ('', '.', '..') or ':' in part or any(ord(c) < 32 for c in part) for part in parts)):
        _fail('relative_file_required')
    raw_file = root.joinpath(*parts)
    _no_links(raw_file)
    target = raw_file.resolve(strict=True)
    if not target.is_relative_to(root) or not target.is_file():
        _fail('file_outside_workspace')
    expected = _digest(args.get('expected_sha256'), 'sha256')
    _verify_file(target, expected)
    return root, target


def _verify_file(path, expected):
    if path.stat().st_size > MAX_SOURCE_BYTES:
        _fail('source_too_large')
    with path.open('rb') as stream:
        raw = stream.read(MAX_SOURCE_BYTES + 1)
    if len(raw) > MAX_SOURCE_BYTES or hashlib.sha256(raw).hexdigest() != expected:
        _fail('source_changed')


def _current_project(control, args):
    raw = args.get('project_json')
    revision = args.get('expected_document_revision')
    if raw is None:
        if revision is not None:
            _fail('project_required_for_revision')
        return None, None, None
    raw = _text(args, 'project_json', 4096)
    _digest(revision, 'document_revision')
    path = Path(raw)
    if not path.is_absolute():
        _fail('absolute_project_required')
    path = path.resolve(strict=True)
    if not path.is_file():
        _fail('project_file_required')
    if control.application.tray_app.selector_window is None:
        _fail('canvas_not_open')
    document = control._document()
    control._require_current_document(document)
    state = document.inspect()
    if not state['project_path'] or Path(state['project_path']).resolve() != path:
        _fail('canvas_project_mismatch')
    if state['revision'] != revision:
        _fail('document_stale')
    if state['quarantined']:
        _fail('document_quarantined')
    return path, document, state


def open_code_context(control, args, client):
    """GUI-thread entry called only by ApplicationControl._execute.

    Receipts belong to this control lease and are retained until it closes.
    Cache before external effects: a lost reply or partial failure cannot
    append the same draft a second time on retry.
    """
    if set(args) - _FIELDS:
        _fail('unknown_argument')
    key = _text(args, 'idempotency_key', 128)
    owned = client.session, key  # Another agent may choose the same key.
    message = _text(args, 'message', MAX_MESSAGE_CHARS, required=False)
    digest = hashlib.sha256(json.dumps(args, sort_keys=True).encode('utf-8')).hexdigest()
    previous = control._code_context_receipts.get(owned)
    if previous is not None:
        if previous['digest'] != digest:
            _fail('idempotency_conflict')
        return deepcopy(previous['receipt'])
    if len(control._code_context_receipts) >= MAX_CONTEXT_RECEIPTS:
        _fail('receipt_limit')
    if control._pending_document_operation is not None:
        _fail('document_operation_pending', **refusals.document_operation(
            control._document_operations[control._pending_document_operation]))
    for record in control._tasks.values():
        if control._active(record):
            _fail('task_active', **refusals.occupied(
                record, record.window.controlled_task_status(), own=control._leads(client, record.conversation_id)))
    root, target = _paths(args)
    project, document, before = _current_project(control, args)
    settings_manager = control.application.settings_manager
    if settings_manager is None:
        _fail('settings_unavailable')
    draft = message or ('Review the selected code file in this workspace.\n'
                        f'File: {target.relative_to(root).as_posix()}\n'
                        f'File SHA-256: {args["expected_sha256"]}\n'
                        + (f'Canvas project: {project}\nCanvas revision: {before["revision"]}\n' if project else ''))
    initial = {'status': 'blocked', 'error_code': 'agent.control.code_context.incomplete',
               'idempotency_key': key, 'code_file_opened': False,
               'agent_draft_staged': False, 'agent_dispatched': False}
    cached = {'digest': digest, 'receipt': initial}
    control._code_context_receipts[owned] = cached
    try:
        from ide_interaction.codegen.workspace_entry import (
            open_codegen_workspace_file, open_codegen_plugin_task)
        window = open_codegen_workspace_file(root, target, project_json=project,
                                             settings_manager=settings_manager)
        # The public entry preserves dirty buffers. Read its public owner
        # snapshot to distinguish an opened document from a rejected open.
        snapshot = window.codegen_widget.code_workspace_owner.port().snapshot()
        active = snapshot.get('active_document')
        if not active or not active.get('path') or Path(active['path']).resolve() != target:
            _fail('file_open_unconfirmed')
        initial['code_file_opened'] = True
        if document is not None:
            control._require_current_document(document)
            if document.inspect() != before:
                _fail('document_stale')
        _verify_file(target, args['expected_sha256'])
        staged = open_codegen_plugin_task(root, draft, settings_manager=settings_manager)
        if not staged.get('opened') or staged.get('task_submitted') is not False:
            _fail('draft_staging_unconfirmed')
        result = {'status': 'opened', 'idempotency_key': key,
                  'code_file': str(target), 'workspace': str(root),
                  'source_sha256': args['expected_sha256'],
                  'canvas_project': str(project) if project else None,
                  'document_revision': before['revision'] if before else None,
                  'dirty_buffer_preserved': bool(active.get('dirty')),
                  'agent_draft_staged': True, 'agent_dispatched': False,
                  'draft_receipt': staged}
        cached['receipt'] = result
    except Exception as exc:
        code = str(exc)
        safe = code if re.fullmatch(r'agent\.control\.code_context\.[a-z0-9_]+', code) else 'agent.control.code_context.owner_blocked'
        cached['receipt'] = {**initial, 'error_code': safe, 'error_type': type(exc).__name__}
    return deepcopy(cached['receipt'])
