"""Explicit, application-scoped text owners; no filesystem authority."""
from __future__ import annotations

import weakref
from uuid import uuid4

MAX_TEXT = 120_000


def editor_action_display_mode(settings_manager):
    """Binary wire value for the Code editor peer: show the receipt or not.

    The Agent setting distinguishes full and optimized pacing; the editor peer
    only needs to know whether a receipt is shown at all.
    """
    if settings_manager is None:
        return 'quiet'
    value = settings_manager.get_setting('ai_agent.action_display_mode', 'optimized')
    if value == 'quiet':
        return 'quiet'
    return 'show_all' if value in {'full', 'optimized', 'show_all'} else 'quiet'


def replacement_preview(before, after):
    position = 0
    while position < min(len(before), len(after)) and before[position] == after[position]:
        position += 1
    start = max(0, position - 160)
    return {'change_offset': position, 'excerpt_offset': start,
            'before_excerpt': before[start:start + 3000], 'after_excerpt': after[start:start + 3000],
            'before_length': len(before), 'after_length': len(after),
            'excerpts_truncated': len(before) > start + 3000 or len(after) > start + 3000}


class EditorDocumentRegistry:
    def __init__(self):
        self._owners = {}
        self._documents = {}

    def register(self, port):
        key = uuid4().hex
        self._owners[key] = weakref.ref(port)
        return key

    def unregister(self, key):
        self._owners.pop(key, None)
        self._documents = {ref: binding for ref, binding in self._documents.items() if binding[0] != key}

    def documents(self):
        rows, live = [], set()
        for key, reference in tuple(self._owners.items()):
            port = reference()
            if port is None or not port.is_alive():
                self.unregister(key)
                continue
            for row in port.documents():
                native = row['document_id']
                binding = (key, native)
                ref = next((ref for ref, item in self._documents.items() if item == binding), None)
                if ref is None:
                    ref = uuid4().hex
                    self._documents[ref] = binding
                live.add(ref)
                rows.append({k: v for k, v in row.items() if k != 'document_id'} | {'document_ref': ref})
        self._documents = {ref: binding for ref, binding in self._documents.items() if ref in live}
        return rows[:100]

    def resolve(self, ref):
        self.documents()
        binding = self._documents.get(ref)
        if binding is None:
            raise ValueError('editor.document_unavailable')
        owner = self._owners[binding[0]]()
        if owner is None or not owner.is_alive():
            raise ValueError('editor.owner_unavailable')
        return owner, binding[1]


def editor_document_registry():
    # Import Qt only when desktop composition requests its scoped registry.
    from PySide6.QtCore import QCoreApplication, QThread
    app = QCoreApplication.instance()
    if app is None:
        raise RuntimeError('Editor registry requires the application owner')
    if QThread.currentThread() != app.thread():
        raise RuntimeError('Editor registry requires the GUI thread')
    registry = getattr(app, '_screph_editor_documents', None)
    if registry is None:
        registry = EditorDocumentRegistry()
        app._screph_editor_documents = registry
    return registry
