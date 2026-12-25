"""CV-owned virtual source document over the existing Monaco checkpoint port."""

from PySide6.QtCore import QCoreApplication, QObject
from shiboken6 import isValid

from ide_interaction.codegen.editor_documents.agent_port import MonacoDocumentPort


class CodeSourceDocumentOwner(QObject):
    def __init__(self, dialog, *, commit_source=None, commit_revision=None, registry=None):
        super().__init__(dialog)
        self.parent = dialog
        self.host, self.document_store, self.editor = dialog._host, dialog._store, dialog._editor
        self.document_id = self.document_store.active_document_id
        self.commit_source, self.commit_revision = commit_source, commit_revision
        self.expected_owner_revision = commit_revision() if commit_revision is not None else None
        self.committed_source = None
        self.document_operation_busy = False
        self.port = CodeSourceDocumentPort(self, registry=registry)

    def commit(self, source):
        if self.commit_source is None:
            raise ValueError("editor.save_unavailable")
        if self.commit_revision is not None and self.commit_revision() != self.expected_owner_revision:
            raise ValueError("editor.cv_owner_stale")
        # The same source can be accepted after an Agent save without another
        # publication, source revision increment or trust transition.
        if source != self.committed_source:
            if self.commit_source(source) is not True:
                raise ValueError("editor.cv_source_rejected")
            self.committed_source = source
            if self.commit_revision is not None:
                self.expected_owner_revision = self.commit_revision()

    def close(self):
        for token in tuple(self.port.jobs):
            self.port.cancel(token)
        self.port.registry.unregister(self.port.registration)


class CodeSourceDocumentPort(MonacoDocumentPort):
    def is_alive(self):
        owner = self.controller_ref()
        return (super().is_alive() and isValid(owner.parent)
                and not owner.parent._editor_closed)

    def documents(self):
        if not self.is_alive():
            return []
        owner = self.controller_ref()
        return [dict(row, title=QCoreApplication.translate("CodeMethodEditorDialog", "Код Python операции CV"),
                     can_save=owner.commit_source is not None and not row["read_only"])
                for row in super().documents() if row["document_id"] == owner.document_id]

    def _start(self, token, kind, native, expected, text, authorize=None, authorize_worker=None):
        if kind != "save":
            return super()._start(token, kind, native, expected, text, authorize, authorize_worker)
        if self.jobs.get(token, {}).get("state") != "pending":
            return
        owner = self.controller_ref()
        try:
            if not self.is_alive():
                raise ValueError("editor.owner_unavailable")
            if owner.host.read_only:
                raise ValueError("editor.read_only")
            if authorize is not None:
                authorize()

            def captured(checkpoint, error):
                if checkpoint is None:
                    self._fail(token, "editor.checkpoint_failed")
                    return
                self.checkpoints[token] = checkpoint
                try:
                    if self.jobs.get(token, {}).get("state") != "pending":
                        checkpoint.release()
                        return
                    snapshot = checkpoint.snapshots[0]
                    self._validate(snapshot, expected)
                    checkpoint.assert_current()
                    if owner.host.read_only:
                        raise ValueError("editor.read_only")
                    if owner.document_store.active_document_id != native:
                        raise ValueError("editor.document_unavailable")
                    if authorize is not None:
                        authorize()
                    owner.commit(snapshot.current_text)
                    self.jobs[token]["domain_committed"] = True
                    if self.jobs[token]["state"] != "pending":
                        # Owner notifications may reenter Stop during commit.
                        # Report the publication, then leave the editor alone.
                        self.jobs[token]["mutation_applied"] = True
                        checkpoint.release()
                        return
                    # Publication belongs to the CV owner. Updating Monaco's
                    # saved baseline preserves its existing native undo stack.
                    saved = owner.document_store.mark_active_clean(text=snapshot.current_text)
                    action = owner.host.saved_document_action(snapshot, saved)
                    checkpoint.finish([action], lambda success, error:
                        self._complete(token, native, "save", True) if success
                        else self._fail(token, "editor.owner_operation_failed"))
                except (ValueError, RuntimeError) as exc:
                    checkpoint.release()
                    self._fail(token, str(exc))
            self.checkpoints[token] = owner.host.checkpoints.capture([native], captured, owner=self)
        except (ValueError, RuntimeError) as exc:
            self._fail(token, str(exc))

    def _fail(self, token, code, *, mutation_applied=False):
        if self.jobs.get(token, {}).get("state") != "pending":
            return
        committed = self.jobs.get(token, {}).get("domain_committed", False)
        if not committed:
            return super()._fail(token, code, mutation_applied=mutation_applied)
        # A lost editor acknowledgement cannot undo the CV publication.
        self.jobs[token] = {"state": "failed", "error_code": code,
                            "mutation_applied": True, "domain_committed": True}
        self.finished.emit(token, dict(self.jobs[token]))

    def cancel(self, token):
        job = self.jobs.get(token, {})
        if job.get("state") != "pending" or not job.get("domain_committed"):
            return super().cancel(token)
        checkpoint = self.checkpoints.pop(token, None)
        if checkpoint is not None:
            checkpoint.release()
        self.jobs[token] = {"state": "cancelled", "mutation_applied": True, "domain_committed": True}
        self.finished.emit(token, dict(self.jobs[token]))
