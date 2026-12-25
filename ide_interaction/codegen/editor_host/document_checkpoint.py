"""Acknowledged, cancellable snapshots across the Qt/WebChannel boundary."""

from __future__ import annotations

from typing import Callable
from uuid import uuid4

from PySide6.QtCore import QObject, QTimer, Slot


class DocumentCheckpoint(QObject):
    def __init__(self, service, document_ids, callback, owner):
        super().__init__(service)
        self.service = service
        self.request_id = uuid4().hex
        self.bindings = {
            key: service.host.bridge.document_binding(key) for key in document_ids
        }
        self.snapshots = ()
        self.phase = "capturing"
        self.callback = callback
        self.finished_callback = None
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._timed_out)
        owner.destroyed.connect(self.abandon)

    def assert_current(self):
        if self.phase != "captured":
            raise RuntimeError("The editor snapshot is no longer active.")
        for snapshot in self.snapshots:
            current = self.service.host.document_store.document_snapshot(
                snapshot.document_id
            )
            if (
                current is None
                or current.uri != snapshot.uri
                or current.file_path != snapshot.file_path
                or current.current_text != snapshot.current_text
                or current.saved_text != snapshot.saved_text
                or self.service.host.bridge.document_binding(snapshot.document_id)
                != self.bindings[snapshot.document_id]
            ):
                raise RuntimeError(
                    "The document changed after its editor snapshot. Retry the operation."
                )

    def finish(self, actions: list[dict], callback: Callable[[bool, str], None]):
        if self.phase != "captured":
            raise RuntimeError("The editor snapshot is no longer active.")
        self.phase = "finishing"
        self.finished_callback = callback
        self.timer.start(self.service.timeout_ms)
        self.service.host._dispatch_command(
            {
                "type": "finishCheckpoint",
                "requestId": self.request_id,
                "actions": actions,
            }
        )

    def release(self):
        if self.phase == "released":
            return
        self.phase = "released"
        self.timer.stop()
        self.service.pending.pop(self.request_id, None)
        self.service.host._dispatch_command(
            {"type": "releaseCheckpoint", "requestId": self.request_id}
        )
        self.callback = None
        self.finished_callback = None
        self.deleteLater()

    @Slot()
    def abandon(self):
        # Owner destruction must never invoke a callback into that owner.
        self.release()

    @Slot()
    def _timed_out(self):
        self.fail(
            "The editor did not acknowledge the document operation. The window will remain open."
        )

    def fail(self, error):
        captured, finished, phase = self.callback, self.finished_callback, self.phase
        self.release()
        if phase == "capturing" and captured is not None:
            captured(None, error)
        elif phase == "finishing" and finished is not None:
            finished(False, error)


class DocumentCheckpointService(QObject):
    def __init__(self, host, *, timeout_ms=5000):
        super().__init__(host.qt_bridge)
        self.host = host
        self.timeout_ms = timeout_ms
        self.pending: dict[str, DocumentCheckpoint] = {}
        host.qt_bridge.event_received.connect(self._on_event)

    def capture(self, document_ids, callback, *, owner):
        document_ids = tuple(dict.fromkeys(document_ids))
        if not document_ids:
            raise ValueError("Select at least one document for a checkpoint.")
        if self.pending:
            raise RuntimeError(
                "Another document operation is still waiting for the editor."
            )
        request = DocumentCheckpoint(self, document_ids, callback, owner)
        if any(binding is None for binding in request.bindings.values()):
            request.release()
            raise RuntimeError("The document is no longer published in the editor.")
        self.pending[request.request_id] = request
        request.timer.start(self.timeout_ms)
        self.host._dispatch_command(
            {
                "type": "checkpointDocuments",
                "requestId": request.request_id,
                "documents": list(request.bindings.values()),
            }
        )
        return request

    def cancel_all(self):
        for request in tuple(self.pending.values()):
            request.release()

    @Slot(object)
    def _on_event(self, event):
        if event.kind not in {"documentsCheckpointed", "checkpointFinished"}:
            return
        payload = event.payload
        request = self.pending.get(str(payload.get("requestId") or ""))
        if request is None:
            return
        expected_phase = (
            "capturing" if event.kind == "documentsCheckpointed" else "finishing"
        )
        if request.phase != expected_phase:
            return
        if payload.get("success") is not True:
            request.fail(
                str(
                    payload.get("error")
                    or "The editor rejected the document operation."
                )
            )
            return
        if event.kind == "documentsCheckpointed":
            documents = payload.get("documents")
            if not isinstance(documents, list) or len(documents) != len(
                request.bindings
            ):
                request.fail("The editor returned an incomplete document snapshot.")
                return
            ids = [
                item.get("documentId") for item in documents if isinstance(item, dict)
            ]
            if (
                len(ids) != len(documents)
                or any(not isinstance(key, str) for key in ids)
                or len(set(ids)) != len(ids)
                or set(ids) != set(request.bindings)
            ):
                request.fail("The editor returned a different set of documents.")
                return
            for item in documents:
                binding = request.bindings[item["documentId"]]
                if (
                    not self.host.bridge.matches_document_binding(item, binding)
                    or self.host.bridge.document_binding(item["documentId"]) != binding
                    or self.host.document_store.document_snapshot(item["documentId"])
                    is None
                    or not isinstance(item.get("text"), str)
                ):
                    request.fail(
                        "The document publication changed before the editor replied."
                    )
                    return
            for item in documents:
                document_id = item["documentId"]
                old_binding = request.bindings[document_id]
                before = self.host.document_store.document_snapshot(document_id)
                if (
                    before is None
                    or self.host.bridge.document_binding(document_id) != old_binding
                    or before.version != old_binding["documentVersion"]
                ):
                    request.fail("The document changed before its editor snapshot was accepted.")
                    return
                accepted_binding = {
                    **old_binding,
                    "documentVersion": before.version + (before.current_text != item["text"]),
                }
                if not self.host.bridge.accept_document_snapshot(item):
                    request.fail("The editor document snapshot was rejected.")
                    return
                accepted = self.host.document_store.document_snapshot(document_id)
                if (
                    accepted is None
                    or accepted.version != accepted_binding["documentVersion"]
                    or accepted.current_text != item["text"]
                    or accepted.uri != before.uri
                    or accepted.file_path != before.file_path
                    or self.host.bridge.document_binding(document_id) != accepted_binding
                ):
                    request.fail("The document changed while its editor snapshot was accepted.")
                    return
                request.bindings[document_id] = accepted_binding
            request.snapshots = tuple(
                self.host.document_store.document_snapshot(key)
                for key in request.bindings
            )
            request.phase = "captured"
            request.timer.stop()
            callback, request.callback = request.callback, None
            callback(request, "")
        else:
            callback = request.finished_callback
            try:
                if callback is not None:
                    callback(True, "")
            finally:
                request.release()
