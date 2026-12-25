"""Acknowledged editor jobs, independent of Agent and provider runtimes."""
from __future__ import annotations

import hashlib
import json
import weakref
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QObject, QTimer, Signal
from shiboken6 import isValid

from ui_common.editor_documents import MAX_TEXT, editor_document_registry, replacement_preview


class MonacoDocumentPort(QObject):
    finished = Signal(str, object)

    def __init__(self, controller, *, registry=None):
        super().__init__(controller)
        self.controller_ref = weakref.ref(controller)
        self.registry = registry or editor_document_registry()
        self.jobs = {}
        self.checkpoints = {}
        self.active_save = None
        self.registration = self.registry.register(self)
        registry, registration = self.registry, self.registration
        self.destroyed.connect(lambda: registry.unregister(registration))

    def is_alive(self):
        controller = self.controller_ref()
        return controller is not None and isValid(controller) and isValid(self)

    def revision(self, snapshot):
        binding = self.controller_ref().host.bridge.document_binding(snapshot.document_id)
        return hashlib.sha256(json.dumps([binding, snapshot.version, snapshot.current_text, snapshot.saved_text],
                                         ensure_ascii=False, sort_keys=True).encode()).hexdigest()

    def documents(self):
        controller = self.controller_ref()
        read_only = controller.host.read_only
        return [{'document_id': snapshot.document_id,
                 'title': Path(snapshot.file_path).name if snapshot.file_path else self.tr('Документ кода {number}').format(number=index + 1),
                 'revision': self.revision(snapshot),
                 'read_only': read_only, 'can_save': bool(snapshot.file_path) and not read_only, 'dirty': snapshot.dirty}
                for index, snapshot in enumerate(controller.host.documents())]

    def execute(self, kind, native, *, expected_revision=None, text=None, authorize=None,
                authorize_worker=None):
        """authorize runs on GUI; authorize_worker must be Qt-free/thread-safe."""
        if any(hook is not None and not callable(hook) for hook in (authorize, authorize_worker)):
            raise TypeError('editor.authorization_hook_not_callable')
        controller = self.controller_ref()
        if not self.is_alive() or controller.document_store.document_snapshot(native) is None:
            raise ValueError('editor.document_unavailable')
        if (controller.document_operation_busy or controller.host.checkpoints.pending
                or any(job['state'] == 'pending' for job in self.jobs.values())):
            raise ValueError('editor.owner_busy')
        if kind != 'read' and controller.host.read_only:
            raise ValueError('editor.read_only')
        if len(self.jobs) >= 32:
            for old in tuple(self.jobs):
                if self.jobs[old]['state'] != 'pending':
                    self.jobs.pop(old)
                    self.checkpoints.pop(old, None)
                    if len(self.jobs) < 32:
                        break
        if len(self.jobs) >= 32:
            raise ValueError('editor.operation_budget')
        token = uuid4().hex
        self.jobs[token] = {'state': 'pending', 'mutation_applied': False}
        QTimer.singleShot(0, self, lambda: self._start(
            token, kind, native, expected_revision, text, authorize, authorize_worker))
        return {'state': 'pending', 'operation_ref': token, 'mutation_applied': False}

    def preview_replacement(self, native, text):
        snapshot = self.controller_ref().document_store.document_snapshot(native)
        return replacement_preview(snapshot.current_text, text)

    def _start(self, token, kind, native, expected, text, authorize=None, authorize_worker=None):
        if self.jobs.get(token, {}).get('state') != 'pending':
            return
        controller = self.controller_ref()
        try:
            if not self.is_alive():
                raise ValueError('editor.owner_unavailable')
            if authorize is not None:
                authorize()
            if kind != 'read' and controller.host.read_only:
                raise ValueError('editor.read_only')
            if kind == 'save':
                if controller.document_operation_busy:
                    raise ValueError('editor.owner_busy')
                def validate(snapshot):
                    if authorize is not None:
                        authorize()
                    self._validate(snapshot, expected)
                    if controller.host.read_only:
                        raise ValueError('editor.read_only')
                    if not snapshot.file_path:
                        raise ValueError('editor.save_unavailable')
                self.active_save = token
                controller.workflow.start([native], mode='save', validate_snapshot=validate,
                                          authorize=authorize,
                                          authorize_worker=authorize_worker,
                                          done=lambda success: self._complete(token, native, 'save', success))
                return
            def captured(checkpoint, error):
                if checkpoint is None:
                    self._fail(token, 'editor.checkpoint_failed')
                    return
                self.checkpoints[token] = checkpoint
                try:
                    if self.jobs.get(token, {}).get('state') != 'pending':
                        checkpoint.release()
                        return
                    snapshot = checkpoint.snapshots[0]
                    self._validate(snapshot, expected)
                    checkpoint.assert_current()
                    if authorize is not None:
                        authorize()
                    if kind == 'read':
                        if len(snapshot.current_text) > MAX_TEXT:
                            raise ValueError('editor.text_budget')
                        self.jobs[token] = {'state': 'completed', 'revision': self.revision(snapshot),
                                            'text': snapshot.current_text, 'dirty': snapshot.dirty,
                                            'mutation_applied': False}
                        checkpoint.release()
                        self.finished.emit(token, dict(self.jobs[token]))
                    elif kind == 'replace':
                        if not isinstance(text, str) or len(text) > MAX_TEXT:
                            raise ValueError('editor.text_budget')
                        # Monaco models have one LF or CRLF convention. Reject
                        # unrepresentable exact text before any editor edit.
                        without_crlf = text.replace('\r\n', '')
                        if '\r' in without_crlf or ('\r\n' in text and '\n' in without_crlf):
                            raise ValueError('editor.unsupported_line_endings')
                        checkpoint.finish([{'action': 'edit', 'previousDocumentId': native, 'text': text}],
                                          lambda success, error: self._complete(token, native, 'replace', success,
                                                                                expected_text=text))
                    else:
                        raise ValueError('editor.operation_unavailable')
                except (ValueError, RuntimeError) as exc:
                    checkpoint.release()
                    self._fail(token, str(exc))
            self.checkpoints[token] = controller.host.checkpoints.capture([native], captured, owner=self)
        except (ValueError, RuntimeError) as exc:
            self._fail(token, str(exc))

    def _validate(self, snapshot, expected):
        if expected is not None and self.revision(snapshot) != expected:
            raise ValueError('editor.stale_revision')

    def _complete(self, token, native, kind, success, *, expected_text=None):
        if self.active_save == token:
            self.active_save = None
        if self.jobs.get(token, {}).get('state') != 'pending':
            return
        snapshot = self.controller_ref().document_store.document_snapshot(native)
        if not success or snapshot is None or (expected_text is not None and snapshot.current_text != expected_text):
            self._fail(token, 'editor.owner_operation_failed', mutation_applied=(
                kind == 'save' and self.controller_ref().workflow.file_writes_applied))
            return
        self.jobs[token] = {'state': 'completed', 'revision': self.revision(snapshot),
                            'dirty': snapshot.dirty, 'mutation_applied': True, 'operation': kind}
        self.finished.emit(token, dict(self.jobs[token]))

    def _fail(self, token, code, *, mutation_applied=False):
        if self.active_save == token:
            self.active_save = None
        if self.jobs.get(token, {}).get('state') != 'pending':
            return
        self.jobs[token] = {'state': 'failed', 'error_code': code, 'mutation_applied': mutation_applied}
        self.finished.emit(token, dict(self.jobs[token]))

    def operation_status(self, token):
        if token not in self.jobs:
            raise ValueError('editor.operation_unavailable')
        return dict(self.jobs[token])

    def cancel(self, token):
        if self.jobs.get(token, {}).get('state') != 'pending':
            return
        checkpoint = self.checkpoints.pop(token, None)
        uncertain = checkpoint is not None and checkpoint.phase == 'finishing'
        if checkpoint is not None:
            checkpoint.release()
        if self.active_save == token:
            uncertain = True
            self.controller_ref().workflow.cancel()
            self.active_save = None
        self.jobs[token] = {'state': 'cancelled', 'mutation_applied': None if uncertain else False}
        self.finished.emit(token, dict(self.jobs[token]))

    def presentation_target(self, native):
        controller = self.controller_ref()
        if self.is_alive() and controller.document_store.document_snapshot(native) is not None:
            from PySide6.QtWidgets import QWidget
            widget = getattr(controller.editor, 'widget', None)
            widget = widget() if callable(widget) else widget
            return widget if isinstance(widget, QWidget) else controller.parent
        return None
