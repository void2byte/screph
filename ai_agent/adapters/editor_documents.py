"""Agent projection of live text owners; never a filesystem tool."""
from __future__ import annotations

import weakref
from uuid import uuid4

from ai_agent.contracts import ActionResult, ActionStatus
from ui_common.editor_documents import MAX_TEXT, editor_document_registry
from .action_previews import ActionPreviews


class EditorDocumentsAgentAdapter:
    key = 'editor_documents'
    competence = 'application'

    def __init__(self, *, registry=None):
        self._registry = registry
        self._jobs = {}
        self._previews = ActionPreviews()

    @property
    def registry(self):
        return self._registry or editor_document_registry()

    def preview(self, request, spec):
        return self._execute(request, spec, preview=True)

    def apply(self, request, spec):
        return self._execute(request, spec, preview=False)

    def _execute(self, request, spec, *, preview):
        arguments = dict(request.input_payload)
        kind = spec.kind.removeprefix('editor.')
        try:
            if kind == 'list_documents':
                payload = {'documents': self.registry.documents()}
            elif kind == 'operation_status':
                payload = self.operation_status(arguments['operation_ref'])
            else:
                owner, native = self.registry.resolve(arguments['document_ref'])
                revision = arguments.get('expected_revision')
                if kind not in {'read', 'replace', 'save'}:
                    raise ValueError('editor.operation_unavailable')
                if kind != 'read':
                    if not isinstance(revision, str) or len(revision) != 64:
                        raise ValueError('editor.expected_revision_required')
                    row = next(row for row in owner.documents() if row['document_id'] == native)
                    if revision != row['revision']:
                        raise ValueError('editor.stale_revision')
                    if row['read_only']:
                        raise ValueError('editor.read_only')
                    if kind == 'save' and not row['can_save']:
                        raise ValueError('editor.save_unavailable')
                    if kind == 'replace' and (not isinstance(arguments.get('text'), str) or len(arguments['text']) > MAX_TEXT):
                        raise ValueError('editor.text_budget')
                    if kind == 'replace' and '[REDACTED' in arguments['text']:
                        raise ValueError('editor.redacted_replacement')
                    if preview:
                        details = owner.preview_replacement(native, arguments['text']) if kind == 'replace' else {}
                        return ActionResult(status=ActionStatus.PREVIEW, kind=spec.kind, competence=spec.competence,
                                            preview_payload={'document_ref': arguments['document_ref'], 'revision': revision,
                                                             'operation': kind, **details},
                                            requires_confirmation=True, preview_token=self._previews.prepare(request))
                    if not request.confirmed:
                        raise ValueError('editor.confirmation_required')
                    self._previews.consume(request)
                if len(self._jobs) >= 32:
                    for token, binding in tuple(self._jobs.items()):
                        job_owner = binding[0]()
                        try:
                            pending = job_owner is not None and job_owner.is_alive() and job_owner.operation_status(binding[1]).get('state') == 'pending'
                        except ValueError:
                            pending = False
                        if not pending:
                            self._jobs.pop(token)
                            if len(self._jobs) < 32:
                                break
                    if len(self._jobs) >= 32:
                        raise ValueError('editor.operation_budget')
                payload = owner.execute(kind, native, expected_revision=revision, text=arguments.get('text'))
                payload = dict(payload, document_ref=arguments['document_ref'])
                if payload.get('state') == 'pending':
                    token = uuid4().hex
                    self._jobs[token] = (weakref.ref(owner), payload['operation_ref'], arguments['document_ref'])
                    payload['operation_ref'] = token
            return ActionResult(status=ActionStatus.PREVIEW if preview else ActionStatus.APPLIED,
                                kind=spec.kind, competence=spec.competence,
                                preview_payload=payload if preview else {}, output_payload={} if preview else payload)
        except (ValueError, RuntimeError, KeyError, StopIteration) as exc:
            from PySide6.QtCore import QCoreApplication
            return ActionResult.blocked(kind=spec.kind, competence=spec.competence,
                                        code=str(exc) if isinstance(exc, (ValueError, RuntimeError)) else 'editor.invalid_request',
                                        message=QCoreApplication.translate('EditorDocumentsAgentAdapter', 'Владелец редактора отклонил запрос.'))

    def operation_status(self, token):
        binding = self._jobs.get(token)
        if binding is None:
            raise ValueError('editor.operation_unavailable')
        owner = binding[0]()
        if owner is None or not owner.is_alive():
            raise ValueError('editor.owner_unavailable')
        return dict(owner.operation_status(binding[1]), operation_ref=token, document_ref=binding[2])

    def cancel_owned_operation(self, token):
        binding = self._jobs.pop(token, None)
        owner = binding[0]() if binding else None
        if owner is not None and owner.is_alive():
            owner.cancel(binding[1])

    def cancel_pending(self):
        for token in tuple(self._jobs):
            self.cancel_owned_operation(token)

    def discard_preview_token(self, token):
        self._previews.discard(token)

    def presentation_steps(self, request, result):
        payload = result.output_payload
        if payload.get('state') != 'completed' or not payload.get('mutation_applied'):
            return None
        try:
            owner, native = self.registry.resolve(payload['document_ref'])
            target = owner.presentation_target(native)
            if target is None:
                return []
            from ui_common.action_presentation import ActionPresentationStep
            from PySide6.QtCore import QCoreApplication
            def current():
                return owner.is_alive() and any(row['document_id'] == native and row['revision'] == payload['revision']
                                               for row in owner.documents())
            return [ActionPresentationStep(target.window(), lambda: owner.presentation_target(native),
                                           QCoreApplication.translate('EditorDocumentsAgentAdapter', 'Документ изменён'),
                                           is_current=current)]
        except (ValueError, RuntimeError, KeyError):
            return []
