"""Prepared replacement of one live history, without serializing Qt commands."""
from dataclasses import dataclass, replace

from PySide6.QtCore import QThread

from .project_command import TransitionPreparationError


@dataclass(frozen=True)
class _DocumentHistoryState:
    stack: object
    view: object
    adapter: object
    generation: int
    forced_dirty: bool
    quarantined: bool
    quarantine_reason: str
    pending_failure: object
    dirty_suppression: int
    last_clean: bool
    remap_epoch: int

    @classmethod
    def capture(cls, service):
        return cls(service._stack, service._stack_view, service._adapter,
                   service._project_generation, service._forced_dirty,
                   service._quarantined, service._quarantine_reason,
                   service._pending_failure, service._external_dirty_suppression_depth,
                   service._last_clean, service._source_remap_epoch)

    def install(self, service):
        service._stack = self.stack
        service._stack_view = self.view
        service._adapter = self.adapter
        service._project_generation = self.generation
        service._forced_dirty = self.forced_dirty
        service._quarantined = self.quarantined
        service._quarantine_reason = self.quarantine_reason
        service._pending_failure = self.pending_failure
        service._external_dirty_suppression_depth = self.dirty_suppression
        service._last_clean = self.last_clean
        service._source_remap_epoch = self.remap_epoch


class PreparedDocumentReset:
    """Own old and candidate Qt objects through silent acceptance or rollback."""

    def __init__(self, service, generation, *, initially_clean):
        generation = int(generation)
        if generation < 0:
            raise ValueError("project generation must be non-negative")
        self.generation = generation
        self.initially_clean = bool(initially_clean)
        self._service = service
        self._state = "prepared"
        self._before = _DocumentHistoryState.capture(service)
        self._signature = service._document_reset_signature()
        self._publication_errors = ()
        stack, view, adapter = service._make_document_stack(generation)
        self._after = replace(self._before, stack=stack, view=view, adapter=adapter,
            generation=generation, forced_dirty=not self.initially_clean,
            quarantined=False, quarantine_reason="", pending_failure=None,
            dirty_suppression=0, remap_epoch=self._before.remap_epoch + 1)
        try:
            self.check_current()
        except BaseException:
            service._dispose_document_stack(stack)
            self._state = "rolled_back"
            raise

    def _require_thread(self):
        if QThread.currentThread() is not self._service.thread():
            raise TransitionPreparationError("Project document reset requires its Qt owner thread")

    def check_current(self):
        self._require_thread()
        service = self._service
        if self._state == "prepared":
            service._require_document_reset_available()
        elif self._state == "committed":
            if service._document_reset_plan is not self:
                raise TransitionPreparationError("Project document reset owner changed")
        else:
            raise TransitionPreparationError("Project document reset is no longer active")
        if service._document_reset_signature() != self._signature:
            raise TransitionPreparationError("Project history changed during document preparation")

    def commit(self):
        if self._state == "published":
            return
        self.check_current()
        if self._state == "committed":
            return
        try:
            self._after.install(self._service)
        except BaseException:
            self._before.install(self._service)
            raise
        self._service._document_reset_plan = self
        self._signature = self._service._document_reset_signature()
        self._state = "committed"

    def rollback(self):
        self._require_thread()
        if self._state == "rolled_back":
            return
        if self._state == "published":
            raise TransitionPreparationError("Published project history cannot be rolled back")
        if self._state == "committed":
            self.check_current()
            self._before.install(self._service)
            self._service._document_reset_plan = None
        self._state = "rolled_back"
        self._service._dispose_document_stack(self._after.stack)

    def publish(self):
        self._require_thread()
        if self._state == "published":
            return self._publication_errors
        self.check_current()
        if self._state != "committed":
            raise TransitionPreparationError("Project document reset was not accepted")
        # No callback/disposal can turn accepted B into an attempted rollback A.
        self._state = "published"
        errors = []
        try:
            for notify in (
                lambda: self._service.history_replaced.emit(self._after.adapter),
                self._service._publish_state,
            ):
                try:
                    notify()
                except Exception as error:
                    errors.append(error)
            disposal_error = self._service._dispose_document_stack(self._before.stack)
            if disposal_error is not None:
                errors.append(disposal_error)
        finally:
            self._service._document_reset_plan = None
        self._publication_errors = tuple(errors)
        return self._publication_errors

    def _quarantine(self):
        """Retain unpublished alternatives when aggregate rollback is uncertain."""
        self._require_thread()
        self._state = "published"
        for stack in (self._before.stack, self._after.stack):
            if stack is not self._service._stack:
                self._service._retired_document_stacks.append(stack)
        self._service._document_reset_plan = None
