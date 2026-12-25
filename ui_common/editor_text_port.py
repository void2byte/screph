"""Opt-in plain text drafts. Persistence is an explicit owner callback."""
from __future__ import annotations

import hashlib
import weakref

from PySide6.QtCore import QObject
from PySide6.QtGui import QTextCursor
from shiboken6 import isValid

from .editor_documents import MAX_TEXT, editor_document_registry, replacement_preview


class QtTextDocumentPort(QObject):
    def __init__(self, editor, *, title, commit=None, registry=None):
        super().__init__(editor)
        self.editor_ref = weakref.ref(editor)
        self.title = title
        self.commit = commit
        self.baseline = editor.toPlainText()
        self.registry = registry or editor_document_registry()
        self.registration = self.registry.register(self)
        registry, registration = self.registry, self.registration
        self.destroyed.connect(lambda: registry.unregister(registration))

    def is_alive(self):
        editor = self.editor_ref()
        return editor is not None and isValid(editor) and isValid(self)

    def revision(self):
        editor = self.editor_ref()
        return hashlib.sha256((str(editor.document().revision()) + '\0' + editor.toPlainText()).encode()).hexdigest()

    def documents(self):
        editor = self.editor_ref()
        return [{'document_id': 'draft', 'title': self.title, 'revision': self.revision(),
                 'read_only': editor.isReadOnly() or not editor.isEnabled(), 'can_save': self.commit is not None,
                 'dirty': editor.toPlainText() != self.baseline}]

    def preview_replacement(self, native, text):
        return replacement_preview(self.editor_ref().toPlainText(), text)

    def execute(self, kind, native, *, expected_revision=None, text=None):
        if native != 'draft' or not self.is_alive():
            raise ValueError('editor.document_unavailable')
        editor = self.editor_ref()
        if expected_revision is not None and expected_revision != self.revision():
            raise ValueError('editor.stale_revision')
        if kind != 'read' and (editor.isReadOnly() or not editor.isEnabled()):
            raise ValueError('editor.read_only')
        if kind == 'replace':
            if not isinstance(text, str) or len(text) > MAX_TEXT:
                raise ValueError('editor.text_budget')
            cursor = QTextCursor(editor.document())
            cursor.beginEditBlock()
            cursor.select(QTextCursor.SelectionType.Document)
            cursor.insertText(text)
            cursor.endEditBlock()
        elif kind == 'save':
            if self.commit is None:
                raise ValueError('editor.save_unavailable')
            if self.commit(editor.toPlainText()) is not True:
                raise ValueError('editor.owner_commit_failed')
            self.baseline = editor.toPlainText()
        elif kind != 'read':
            raise ValueError('editor.operation_unavailable')
        value = editor.toPlainText()
        if kind == 'read' and len(value) > MAX_TEXT:
            raise ValueError('editor.text_budget')
        return {'state': 'completed', 'revision': self.revision(), 'text': value if kind == 'read' else None,
                'dirty': value != self.baseline, 'mutation_applied': kind != 'read'}

    def presentation_target(self, native):
        return self.editor_ref() if self.is_alive() else None
