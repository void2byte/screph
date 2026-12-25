"""A single cancellable read of the current browser selection, without locks."""

import re
from uuid import uuid4

from PySide6.QtCore import QObject, QTimer

from feedback.code_policy import MAX_EXCERPT_BYTES
from ..navigation.contracts import SourceRange
from ..navigation.index import range_excerpt


def exact_selection(text, span):
    """Resolve validated UTF-16 positions without normalizing source newlines."""
    range_excerpt(text, span)  # Bounds and surrogate-boundary validation.
    newlines = tuple(re.finditer(r"\r\n|\r|\n", text))
    starts = (0, *(match.end() for match in newlines))
    ends = (*(match.start() for match in newlines), len(text))

    def offset(line, column):
        start = starts[line - 1]
        raw = text[start:ends[line - 1]].encode("utf-16-le")
        return start + len(raw[:(column - 1) * 2].decode("utf-16-le"))

    start, end = offset(span.start_line, span.start_column), offset(span.end_line, span.end_column)
    offsets = tuple(len(text[:position].encode("utf-16-le")) // 2 for position in (start, end))
    return text[start:end], offsets


class SelectionCaptureService(QObject):
    def __init__(self, host, *, timeout_ms=5000):
        super().__init__(host.qt_bridge)
        self.host = host
        self.timeout_ms = timeout_ms
        self.pending = None
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(lambda: self._finish(None, "Editor selection capture timed out."))
        host.qt_bridge.event_received.connect(self._event)

    def capture(self, callback, *, owner):
        if self.pending is not None:
            raise ValueError("An editor selection capture is already pending")
        document_id = self.host.document_store.active_document_id
        binding = self.host.bridge.document_binding(document_id)
        if not self.host.bridge.is_ready or binding is None:
            raise ValueError("The live editor is unavailable")
        snapshot = self.host.document_store.document_snapshot(document_id)
        selection = snapshot.selection if snapshot is not None else None
        if (selection is None or selection.version != snapshot.version
                or type(selection.start) is not int or type(selection.end) is not int
                or selection.start >= selection.end):
            raise ValueError("Select a current code range before attaching it")
        request_id = uuid4().hex
        self.pending = (request_id, dict(binding), callback, owner, (selection.start, selection.end))
        owner.destroyed.connect(self.abandon)
        self.timer.start(self.timeout_ms)
        self.host._dispatch_command({"type": "captureSelection", "request": {
            "requestId": request_id, **binding, "maxBytes": MAX_EXCERPT_BYTES,
            "selectionStart": selection.start, "selectionEnd": selection.end}})
        return request_id

    def abandon(self, *_):
        self._finish(None, "", notify=False)

    def cancel(self):
        self._finish(None, "Editor selection capture cancelled.")

    def _finish(self, value, error, *, notify=True):
        pending, self.pending = self.pending, None
        self.timer.stop()
        if pending is None:
            return
        try:
            pending[3].destroyed.disconnect(self.abandon)
        except (RuntimeError, TypeError):
            pass
        if notify:
            pending[2](value, error)

    def _event(self, event):
        if event.kind != "selectionCaptured" or self.pending is None:
            return
        request_id, binding, _, _, expected_offsets = self.pending
        payload = event.payload
        if payload.get("requestId") != request_id:
            return
        try:
            if payload.get("success") is not True:
                raise ValueError("The live selection changed or is unavailable")
            if (self.host.document_store.active_document_id != binding["documentId"]
                    or self.host.bridge.document_binding(binding["documentId"]) != binding
                    or any(payload.get(key) != binding[key] for key in binding)):
                raise ValueError("The editor document changed before capture completed")
            snapshot = self.host.document_store.document_snapshot(binding["documentId"])
            if snapshot is None or snapshot.version != binding["documentVersion"]:
                raise ValueError("The editor revision is unavailable")
            span = SourceRange(**payload["range"])
            excerpt = payload["excerpt"]
            expected_excerpt, offsets = exact_selection(snapshot.current_text, span)
            if (type(excerpt) is not str or not excerpt or len(excerpt.encode("utf-8")) > MAX_EXCERPT_BYTES
                    or expected_excerpt != excerpt or offsets != expected_offsets):
                raise ValueError("The selected code does not match the live buffer")
            result = {"generation": binding["generation"], "document_version": snapshot.version,
                      "range": {
                          "start_line": span.start_line, "start_column": span.start_column,
                          "end_line": span.end_line, "end_column": span.end_column},
                      "excerpt": excerpt, "language": snapshot.language,
                      "document_id": snapshot.document_id}
        except (ValueError, TypeError, KeyError, UnicodeError) as exc:
            self._finish(None, str(exc))
        else:
            self._finish(result, "")
