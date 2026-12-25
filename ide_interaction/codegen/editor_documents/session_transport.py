"""Finite editor requests over the existing bound navigation action broker.

Only the current Selector/Code lease pair can publish documents. Persisted
broker records never revive a revoked request or a replacement endpoint.
"""
from __future__ import annotations

import json
import os
import re
import time
import weakref
from uuid import uuid4

from PySide6.QtCore import QObject, QTimer
from shiboken6 import isValid

from ui_common.editor_documents import editor_document_registry, replacement_preview, editor_action_display_mode
from ui_common.action_presentation import ActionPresentation, ActionPresentationStep
from ..agent_ide import AgentIdeActionRequest, AgentIdeActionResolution, AgentIdeActionRecord
from ..agent_runtime import require_registered_codegen_instance
from ..navigation.session_transport import (
    _NavigationRecordScanner, _read_control, SELECTOR_CONTROL_SCHEMA, CODE_CONTROL_SCHEMA,
)

SCHEMA = 'screph.codegen.editor_request.v1'
OPERATIONS = frozenset({'list', 'read', 'replace', 'save', 'cancel'})
MAX_WIRE_BYTES = 48_000


def _bounded(payload):
    if len(json.dumps(payload, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode('utf-8')) > MAX_WIRE_BYTES:
        raise ValueError('editor.transport_budget')
    return payload


def _record(store, token):
    with store._record_path(token).open('rb') as stream:
        data = stream.read(64 * 1024 + 1)
    if len(data) > 64 * 1024:
        raise ValueError('editor.transport_budget')
    return AgentIdeActionRecord.from_dict(json.loads(data))


def _validated_receipt(payload, operation):
    _bounded(payload)
    allowed = {'state', 'revision', 'text', 'dirty', 'mutation_applied', 'operation', 'error_code', 'documents'}
    if (not isinstance(payload, dict) or set(payload) - allowed
            or payload.get('state') not in {'completed', 'failed', 'cancelled'}
            or (payload.get('mutation_applied') is not None and type(payload['mutation_applied']) is not bool)):
        raise ValueError('editor.invalid_receipt')
    if payload['state'] == 'completed':
        if operation == 'list':
            rows = payload.get('documents')
            if not isinstance(rows, list) or len(rows) > 100:
                raise ValueError('editor.invalid_receipt')
            for row in rows:
                if (not isinstance(row, dict) or set(row) != {'document_id', 'title', 'revision', 'read_only', 'can_save', 'dirty'}
                        or not re.fullmatch('[a-f0-9]{32}', str(row['document_id']))
                        or not re.fullmatch('[a-f0-9]{64}', str(row['revision']))
                        or not isinstance(row['title'], str) or len(row['title']) > 512
                        or any(type(row[key]) is not bool for key in ('read_only', 'can_save', 'dirty'))):
                    raise ValueError('editor.invalid_receipt')
        elif operation != 'cancel':
            if (not re.fullmatch('[a-f0-9]{64}', str(payload.get('revision')))
                    or type(payload.get('dirty')) is not bool
                    or (operation == 'read' and (not isinstance(payload.get('text'), str) or payload.get('mutation_applied')))):
                raise ValueError('editor.invalid_receipt')
    return payload


def _identity(selector, code):
    if (any(selector.get(key) != code.get(key) for key in ('session_id', 'project_id', 'workspace'))
            or code.get('selector_window_id') != selector.get('window_id')
            or code.get('selector_lease_token') != selector.get('lease_token')):
        raise ValueError('editor.foreign_binding')
    instance = require_registered_codegen_instance(code.get('instance_reference', {}))
    if instance.session_id != code['session_id'] or instance.pid != code['pid']:
        raise ValueError('editor.foreign_instance')
    return {'session_id': code['session_id'], 'project_id': code['project_id'], 'workspace': code['workspace'],
            'selector_window_id': selector['window_id'], 'selector_lease_token': selector['lease_token'],
            'endpoint_id': code['endpoint_id'], 'endpoint_token': code['endpoint_token'],
            'instance_reference': instance.reference()}


class EditorSessionServer(QObject):
    def __init__(self, client, port):
        super().__init__(client)
        self.client_ref, self.port_ref = weakref.ref(client), weakref.ref(port)
        self.scanner = _NavigationRecordScanner(client._store, client.session_id)
        self.active = {}
        self.refs = {}
        self.presentation = None
        self.presented = set()
        self.pending_terminal = {}
        self.closing = False
        self.presenter = ActionPresentation(self)
        self.presenter.finished.connect(self._presentation_finished)
        self.timer = QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self.poll)
        self.timer.start()
        scanner = self.scanner
        self.destroyed.connect(scanner.close)

    def _authorize(self, request):
        # This function is also called by the save worker. Only bounded files,
        # OS identity and immutable request data are read here; no Qt mutation.
        client = self.client_ref()
        if client is None or client._closed:
            raise ValueError('editor.endpoint_revoked')
        selector = _read_control(client._selector_path, schema=SELECTOR_CONTROL_SCHEMA)
        code = _read_control(client._code_path, schema=CODE_CONTROL_SCHEMA)
        identity = _identity(selector, code)
        payload = dict(request.payload)
        if (payload.get('$schema') != SCHEMA or payload.get('peer') != identity
                or request.session_id != client.session_id
                or identity['endpoint_token'] != client.endpoint_token
                or identity['instance_reference']['pid'] != os.getpid()
                or not isinstance(payload.get('expires_at'), (float, int))
                or payload['expires_at'] <= time.time()
                or _record(client._store, request.request_id).status != 'pending'
                or _record(client._store, request.request_id).request != request):
            raise ValueError('editor.request_revoked_or_foreign')

    def _resolve(self, request, payload, *, rejected=False):
        client = self.client_ref()
        try:
            _bounded(payload)
        except ValueError:
            payload, rejected = {'state': 'failed', 'error_code': 'editor.transport_budget', 'mutation_applied': False}, True
        try:
            client._store.resolve(AgentIdeActionResolution.create(
                request_id=request.request_id, status='rejected' if rejected else 'resolved',
                responder='screph', payload={'editor': payload}))
            self.pending_terminal.pop(request.request_id, None)
            return True
        except PermissionError:
            self.pending_terminal[request.request_id] = (request, dict(payload), rejected)
            return False  # Retry on the next GUI tick after Windows publication.
        except (OSError, ValueError, RuntimeError):
            pass  # Cancellation or a previous terminal receipt wins.
        self.pending_terminal.pop(request.request_id, None)
        return True

    def _list(self):
        rows, live = [], set()
        for row in self.port_ref().documents()[:100]:
            native = row['document_id']
            ref = next((ref for ref, value in self.refs.items() if value == native), None)
            if ref is None:
                ref = uuid4().hex
                self.refs[ref] = native
            live.add(ref)
            rows.append({**row, 'document_id': ref})
        self.refs = {ref: native for ref, native in self.refs.items() if ref in live}
        return {'state': 'completed', 'documents': rows, 'mutation_applied': False}

    def _presentation_current(self):
        if self.presentation is None:
            return False
        request, token, receipt, native = self.presentation
        try:
            self._authorize(request)
            client = self.client_ref()
            selector = _read_control(client._selector_path, schema=SELECTOR_CONTROL_SCHEMA)
            return (selector.get('editor_action_display_mode') == 'show_all'
                    and any(row['document_id'] == native and row['revision'] == receipt['revision']
                            for row in self.port_ref().documents()))
        except (OSError, ValueError, RuntimeError):
            return False

    def _present(self):
        if not self._presentation_current():
            self._presentation_finished()
            return
        request, token, receipt, native = self.presentation
        port = self.port_ref()
        target = port.presentation_target(native)
        if target is None:
            self._presentation_finished()
            return
        def reveal():
            if not self._presentation_current():
                return False
            controller = port.controller_ref()
            controller.host.activate_document(native)
            target.window().show()
            target.window().raise_()
            return True
        try:
            self.presenter.present([ActionPresentationStep(target.window(), lambda: port.presentation_target(native),
                self.tr('Документ сохранён') if receipt.get('operation') == 'save' else self.tr('Документ изменён'),
                is_current=self._presentation_current, reveal=reveal)])
        except Exception:
            # A presentation failure does not alter the completed owner effect.
            self.presenter.cancel()
            self._presentation_finished()

    def _presentation_finished(self):
        presentation, self.presentation = self.presentation, None
        if presentation is None:
            return
        request, token, receipt, native = presentation
        self.presented.add(request.request_id)
        if len(self.presented) > 64:
            self.presented = {request.request_id}
        try:
            self._authorize(request)
            settled = self._resolve(request, receipt)
        except (OSError, ValueError, RuntimeError):
            settled = self._resolve(request, {'state': 'cancelled', 'mutation_applied': None})
        if settled:
            self.active.pop(request.request_id, None)

    def poll(self):
        client, port = self.client_ref(), self.port_ref()
        for request_id, (request, payload, rejected) in tuple(self.pending_terminal.items()):
            if self._resolve(request, payload, rejected=rejected):
                self.active.pop(request_id, None)
        if self.closing:
            if not self.pending_terminal:
                self.timer.stop()
            return
        if client is None or port is None or client._closed or not port.is_alive():
            self.timer.stop()
            return
        for request_id, (request, token) in tuple(self.active.items()):
            try:
                self._authorize(request)
                if self.presentation is not None and self.presentation[0].request_id == request_id:
                    if not self._presentation_current():
                        self.presenter.cancel()
                        self._presentation_finished()
                    continue
                payload = port.operation_status(token)
                if payload['state'] == 'pending':
                    continue
                if (payload['state'] == 'completed' and payload.get('mutation_applied')
                        and request.payload.get('display_mode') == 'show_all' and request_id not in self.presented):
                    if self.presentation is not None:
                        continue  # Another receipt owns the one visible cursor.
                    native = self.refs.get(request.payload['arguments']['document_ref'])
                    self.presentation = (request, token, dict(payload), native)
                    QTimer.singleShot(0, self, self._present)
                    continue
                if not self._resolve(request, payload):
                    continue
            except (OSError, ValueError, RuntimeError):
                port.cancel(token)
                if self.presentation is not None and self.presentation[0].request_id == request_id:
                    self.presenter.cancel()
                    self.presentation = None
                if not self._resolve(request, {'state': 'cancelled', 'mutation_applied': None}):
                    continue
            self.active.pop(request_id, None)
        for record in self.scanner.pending():
            request = record.request
            if not request.action_kind.startswith('navigation.editor.') or request.request_id in self.active:
                continue
            try:
                self._authorize(request)
                payload = dict(request.payload)
                operation = payload.get('operation')
                expected_fields = {'$schema', 'peer', 'expires_at', 'operation', 'arguments', 'display_mode'}
                if set(payload) != expected_fields or operation not in OPERATIONS or request.action_kind != 'navigation.editor.' + operation:
                    raise ValueError('editor.invalid_request')
                if payload['display_mode'] not in {'show_all', 'quiet'}:
                    raise ValueError('editor.invalid_display_mode')
                arguments = payload.get('arguments')
                allowed = ({'operation_ref'} if operation == 'cancel' else
                           {'document_ref', 'expected_revision', 'text'} if operation == 'replace' else {'document_ref', 'expected_revision'})
                if not isinstance(arguments, dict) or set(arguments) - (set() if operation == 'list' else allowed):
                    raise ValueError('editor.invalid_request')
                _bounded(payload)
                if operation == 'list':
                    self._resolve(request, self._list())
                    continue
                if operation == 'cancel':
                    original = _record(client._store, arguments.get('operation_ref'))
                    if original.request.payload.get('peer') != payload['peer'] or not original.request.action_kind.startswith('navigation.editor.'):
                        raise ValueError('editor.foreign_operation')
                    active = self.active.pop(original.request.request_id, None)
                    if active is not None:
                        port.cancel(active[1])
                    if self.presentation is not None and self.presentation[0].request_id == original.request.request_id:
                        self.presenter.cancel()
                        self.presentation = None
                    self._resolve(original.request, {'state': 'cancelled', 'mutation_applied': None})
                    self._resolve(request, {'state': 'completed', 'mutation_applied': False})
                    continue
                self._list()  # Remove refs for closed documents before resolving.
                native = self.refs.get(arguments.get('document_ref'))
                if native is None:
                    raise ValueError('editor.document_unavailable')
                revision = arguments.get('expected_revision')
                if operation != 'read' and (not isinstance(revision, str) or len(revision) != 64):
                    raise ValueError('editor.expected_revision_required')
                worker_authorization = ({'authorize_worker': lambda request=request: self._authorize(request)}
                                        if operation == 'save' else {})
                result = port.execute(operation, native, expected_revision=revision, text=arguments.get('text'),
                                      authorize=lambda request=request: self._authorize(request),
                                      **worker_authorization)
                self.active[request.request_id] = (request, result['operation_ref'])
            except (OSError, ValueError, RuntimeError) as exc:
                code = str(exc) if str(exc).startswith('editor.') else 'editor.binding_unavailable'
                self._resolve(request, {'state': 'failed', 'error_code': code[:160], 'mutation_applied': False}, rejected=True)

    def close(self):
        self.closing = True
        self.timer.stop()
        self.presenter.cancel()
        self.presentation = None
        self.scanner.close()
        port = self.port_ref()
        for request_id, (request, token) in tuple(self.active.items()):
            if port is not None and port.is_alive():
                port.cancel(token)
            if self._resolve(request, {'state': 'cancelled', 'mutation_applied': None}):
                self.active.pop(request_id, None)
        if self.pending_terminal:
            self.timer.start()


class RemoteEditorDocumentPort(QObject):
    def __init__(self, binding, *, registry=None):
        super().__init__(binding)
        self.binding_ref = weakref.ref(binding)
        self.registry = registry or editor_document_registry()
        self.registration = self.registry.register(self)
        self.rows, self.texts, self.requests = [], {}, {}
        self.list_request = None
        self.peer = None
        self.timer = QTimer(self)
        self.timer.setInterval(400)
        self.timer.timeout.connect(self.refresh)
        self.timer.start()
        registry, registration = self.registry, self.registration
        self.destroyed.connect(lambda: registry.unregister(registration))

    def is_alive(self):
        binding = self.binding_ref()
        return isValid(self) and binding is not None and isValid(binding) and not binding._closed

    def _controls(self):
        if not self.is_alive():
            raise ValueError('editor.endpoint_revoked')
        binding = self.binding_ref()
        selector = binding._publish()
        code = binding._code_control(selector)
        peer = _identity(selector, code)
        if self.peer is not None and peer != self.peer:
            self.rows, self.texts = [], {}
            raise ValueError('editor.endpoint_replaced')
        self.peer = peer
        return peer

    def _submit(self, operation, arguments):
        binding = self.binding_ref()
        peer = self._controls()
        mode = editor_action_display_mode(getattr(binding.parent(), 'settings_manager', None))
        payload = _bounded({'$schema': SCHEMA, 'peer': peer, 'expires_at': time.time() + 30, 'display_mode': mode,
                            'operation': operation, 'arguments': arguments})
        request = AgentIdeActionRequest.create(session_id=binding.session_id,
            conversation_id='editor_' + binding.window_id, target='navigation', kind='action',
            title='Bound editor request', prompt='Use the registered live document owner.',
            action_kind='navigation.editor.' + operation, requires_confirmation=False, payload=payload)
        binding._store.submit(request)
        self.requests[request.request_id] = request
        while len(self.requests) > 64:
            old = next(iter(self.requests))
            if _record(binding._store, old).status == 'pending':
                try:
                    binding._store.resolve(AgentIdeActionResolution.create(request_id=old, status='cancelled',
                        responder='ai_agent', payload={'editor': {'state': 'cancelled', 'mutation_applied': None}}))
                except (OSError, ValueError, RuntimeError):
                    pass
            self.requests.pop(old)
        return request.request_id

    def refresh(self):
        try:
            self._controls()
            if self.list_request is not None:
                payload = self.operation_status(self.list_request)
                if payload['state'] == 'pending':
                    return
                if payload['state'] == 'completed':
                    self.rows = payload['documents']
                    live = {row['document_id'] for row in self.rows}
                    self.texts = {ref: value for ref, value in self.texts.items() if ref in live}
                else:
                    self.rows = []
                self.requests.pop(self.list_request, None)
                self.list_request = None
            self.list_request = self._submit('list', {})
        except PermissionError:
            return  # A transient replace sharing denial is not endpoint loss.
        except (OSError, ValueError, RuntimeError):
            self.rows = []

    def documents(self):
        try:
            self._controls()
        except PermissionError:
            return list(self.rows)
        except (OSError, ValueError, RuntimeError):
            return []
        return list(self.rows)

    def preview_replacement(self, native, text):
        row = next((row for row in self.rows if row['document_id'] == native), None)
        cached = self.texts.get(native)
        if row is None or cached is None or cached[0] != row['revision']:
            raise ValueError('editor.read_required')
        return replacement_preview(cached[1], text)

    def execute(self, kind, native, *, expected_revision=None, text=None):
        if native not in {row['document_id'] for row in self.documents()}:
            raise ValueError('editor.document_unavailable')
        arguments = {'document_ref': native}
        if expected_revision is not None:
            arguments['expected_revision'] = expected_revision
        if kind == 'replace':
            arguments['text'] = text
        return {'state': 'pending', 'operation_ref': self._submit(kind, arguments), 'mutation_applied': False}

    def operation_status(self, token):
        request = self.requests.get(token)
        if request is None:
            raise ValueError('editor.operation_unavailable')
        try:
            self._controls()
            record = _record(self.binding_ref()._store, token)
        except PermissionError:
            return {'state': 'pending', 'mutation_applied': None}
        except OSError as exc:
            raise ValueError('editor.status_unavailable') from exc
        if record.request != request:
            raise ValueError('editor.foreign_receipt')
        if record.status == 'pending':
            if request.payload['expires_at'] <= time.time():
                self.cancel(token)
                return {'state': 'cancelled', 'mutation_applied': None}
            return {'state': 'pending', 'mutation_applied': False}
        if record.status == 'cancelled':
            return {'state': 'cancelled', 'mutation_applied': None}
        payload = dict(record.resolution.payload.get('editor', {})) if record.resolution else {}
        _validated_receipt(payload, request.payload['operation'])
        if request.payload['operation'] == 'read' and payload['state'] == 'completed':
            self.texts[request.payload['arguments']['document_ref']] = (payload['revision'], payload['text'])
            for row in self.rows:
                if row['document_id'] == request.payload['arguments']['document_ref']:
                    row['revision'], row['dirty'] = payload['revision'], payload['dirty']
        return payload

    def cancel(self, token):
        request = self.requests.get(token)
        if request is None:
            return
        binding = self.binding_ref()
        if request.payload['operation'] != 'cancel':
            try:
                self._submit('cancel', {'operation_ref': token})
            except (OSError, ValueError, RuntimeError):
                pass
        try:
            binding._store.resolve(AgentIdeActionResolution.create(request_id=token, status='cancelled',
                responder='ai_agent', payload={'editor': {'state': 'cancelled', 'mutation_applied': None}}))
        except (OSError, ValueError, RuntimeError):
            pass

    def presentation_target(self, native):
        # Cross-process geometry cannot be inferred from a local QWidget.
        return None

    def close(self):
        self.timer.stop()
        for token in tuple(self.requests):
            self.cancel(token)
        self.registry.unregister(self.registration)
        self.rows, self.texts = [], {}
