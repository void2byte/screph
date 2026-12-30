"""Safe owner of the canonical project QUndoStack."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from enum import Enum
import logging
from typing import Callable

from PySide6.QtCore import QCoreApplication, QObject, QThread, Signal, Slot
from PySide6.QtGui import QUndoStack

from screen_selector.selector.application.change_author import current_author, note_change
from ui_common.undo_stack import destroy_undo_owner_before_collection

from .history_adapters import QUndoStackHistoryAdapter
from .history_contracts import (
    HistoryAdapter,
    HistoryEntryView,
    HistoryKey,
    HistoryMoveResult,
    HistoryMoveStatus,
    HistoryScope,
    PROJECT_CONTEXT_TEXT,
)
from .project_command import (
    CommandFailure,
    ProjectCommand,
    TransitionDirection,
    TransitionPreparationError,
    TransitionPreparationContext,
)
from .source_remap import SourceRemapPlan


logger = logging.getLogger(__name__)


class ProjectOperationStatus(str, Enum):
    EXECUTED = "executed"
    MOVED = "moved"
    NOOP = "noop"
    REJECTED = "rejected"
    FAILED = "failed"
    QUARANTINED = "quarantined"


@dataclass(frozen=True, slots=True)
class ProjectOperationResult:
    status: ProjectOperationStatus
    message: str = ""
    command_id: str | None = None
    stack_index: int | None = None

    @property
    def ok(self) -> bool:
        return self.status in {
            ProjectOperationStatus.EXECUTED,
            ProjectOperationStatus.MOVED,
            ProjectOperationStatus.NOOP,
        }


class ProjectHistoryAdapter(HistoryAdapter):
    """Project adapter that preserves ProjectUndoService preflight semantics."""

    def __init__(self, service: "ProjectUndoService", *, project_generation: int, parent=None) -> None:
        super().__init__(
            key=HistoryKey(
                owner_kind="project",
                owner_instance_id="canonical",
                project_generation=project_generation,
                context_fingerprint=f"generation:{project_generation}",
                scope=HistoryScope.PROJECT,
            ),
            context_label=PROJECT_CONTEXT_TEXT,
            parent=parent or service,
        )
        self._service = service
        service.state_changed.connect(self._on_service_changed)

    def _is_current(self) -> bool:
        return (self._service.adapter is self
                and self.key.project_generation == self._service.project_generation)

    def _on_service_changed(self) -> None:
        if self._is_current():
            self.history_changed.emit()

    def _stale_result(self):
        return HistoryMoveResult(HistoryMoveStatus.CONFLICT,
            message=QCoreApplication.translate("ProjectHistoryAdapter", "История принадлежит другому проекту"))

    def can_move_previous(self) -> bool:
        return self._is_current() and self._service.can_undo

    def can_move_next(self) -> bool:
        return self._is_current() and self._service.can_redo

    def previous_label(self) -> str:
        return self._service.undo_text if self._is_current() else ""

    def next_label(self) -> str:
        return self._service.redo_text if self._is_current() else ""

    def entries(self) -> tuple[HistoryEntryView, ...]:
        return self._service.entries() if self._is_current() else ()

    def current_entry_id(self) -> str | None:
        return self._service.current_entry_id() if self._is_current() else None

    def move_previous(self) -> HistoryMoveResult:
        if not self._is_current():
            return self._stale_result()
        return self._as_history_result(self._service.undo())

    def move_next(self) -> HistoryMoveResult:
        if not self._is_current():
            return self._stale_result()
        return self._as_history_result(self._service.redo())

    def move_to(self, entry_id: str) -> HistoryMoveResult:
        if not self._is_current():
            return self._stale_result()
        target = next(
            (entry for entry in self.entries() if entry.entry_id == entry_id),
            None,
        )
        if target is None:
            return HistoryMoveResult(
                HistoryMoveStatus.NOT_FOUND,
                restored_entry_id=self.current_entry_id(),
                message=QCoreApplication.translate(
                    "SelectorMessages",
                    "Состояние не принадлежит истории проекта",
                ),
            )
        return self._as_history_result(self._service.move_to(target.index))

    def reset(self, reason: str = "") -> None:
        del reason
        if not self._is_current():
            raise TransitionPreparationError("Project history adapter is no longer current")
        self._service.reset_for_document(
            self._service.project_generation,
            initially_clean=True,
        )

    def _as_history_result(
        self,
        result: ProjectOperationResult,
    ) -> HistoryMoveResult:
        current_id = self.current_entry_id()
        if result.status is ProjectOperationStatus.MOVED:
            return HistoryMoveResult.moved(current_id, refresh_targets=("project",))
        if result.status is ProjectOperationStatus.NOOP:
            return HistoryMoveResult.noop(current_id)
        status = (
            HistoryMoveStatus.CONFLICT
            if result.status is ProjectOperationStatus.REJECTED
            else HistoryMoveStatus.FAILED
        )
        return HistoryMoveResult(
            status,
            restored_entry_id=current_id,
            message=result.message,
        )


class ProjectUndoService(QObject):
    """Preflight, execute, navigate, and recover one project history."""

    state_changed = Signal()
    clean_changed = Signal(bool)
    command_failed = Signal(object)
    history_replaced = Signal(object)

    def __init__(
        self,
        *,
        project_generation: int = 0,
        initially_clean: bool = True,
        undo_limit: int = 200,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._project_generation = int(project_generation)
        self._undo_limit = max(0, int(undo_limit))
        self._forced_dirty = not bool(initially_clean)
        self._quarantined = False
        self._quarantine_reason = ""
        self._pending_failure: CommandFailure | None = None
        self._active_prepared_path: tuple[ProjectCommand, ...] = ()
        self._transaction_active = False
        self._inflight_operations = 0
        self._source_remap_epoch = 0
        self._last_clean = bool(initially_clean)
        self._document_reset_plan = None
        self._retired_document_stacks = []
        # UI refresh signals can be emitted immediately after a command has
        # published its canonical state.  While such a signal is dispatched,
        # the legacy dirty bridge must not turn the already-recorded command
        # back into an external (untracked) mutation.
        self._external_dirty_suppression_depth = 0
        self._stack: QUndoStack
        self._stack_view: QUndoStackHistoryAdapter
        self._adapter: ProjectHistoryAdapter
        self._build_stack()

    # A service without a living C++ owner is reclaimed by the cyclic collector.
    # It is destroyed on the C++ side before any wrapper of its stacks, commands
    # and adapters is cleared; see ui_common.undo_stack.
    _destroy_before_collection = staticmethod(destroy_undo_owner_before_collection)

    def __del__(self) -> None:
        self._destroy_before_collection(self)

    @property
    def project_generation(self) -> int:
        return self._project_generation

    @property
    def stack(self) -> QUndoStack:
        """Read-only access for diagnostics; mutations belong to this service."""

        return self._stack

    @property
    def adapter(self) -> ProjectHistoryAdapter:
        return self._adapter

    @property
    def can_undo(self) -> bool:
        return self._document_reset_plan is None and not self._quarantined and self._stack.canUndo()

    @property
    def can_redo(self) -> bool:
        return self._document_reset_plan is None and not self._quarantined and self._stack.canRedo()

    @property
    def undo_text(self) -> str:
        return "" if self._quarantined else self._stack_view.previous_label()

    @property
    def redo_text(self) -> str:
        return "" if self._quarantined else self._stack_view.next_label()

    @property
    def is_clean(self) -> bool:
        return not self._forced_dirty and self._stack.isClean()

    @property
    def is_quarantined(self) -> bool:
        return self._quarantined

    @property
    def quarantine_reason(self) -> str:
        return self._quarantine_reason

    def entries(self) -> tuple[HistoryEntryView, ...]:
        return self._stack_view.entries()

    def current_entry_id(self) -> str | None:
        return self._stack_view.current_entry_id()

    @property
    def navigation_revision(self) -> int:
        """Monotonic fence for reviewed navigation, including undo/redo ABA."""
        return self._source_remap_epoch

    def reviewed_move(
        self, direction: str, *, expected_key: HistoryKey,
        expected_revision: int, expected_entry_id: str,
        validate_current: Callable[[], None],
    ) -> ProjectOperationResult:
        """Move exactly one reviewed canonical step, independently of UI focus.

        The trusted caller's context validation also runs after command
        preparation, before Qt can invoke any mutation callback.
        """
        def guard() -> str:
            if QThread.currentThread() is not self.thread():
                return self.tr("История проекта требует потока владельца")
            if (direction not in {"undo", "redo"}
                    or type(expected_revision) is not int
                    or self.adapter.key != expected_key
                    or self.navigation_revision != expected_revision):
                return self.tr("История изменилась после просмотра")
            if self._document_reset_plan is not None or self._transaction_active or self._quarantined:
                return self.tr("История проекта занята или заблокирована")
            entries = self.entries()
            index = self._stack.index() + (direction == "redo")
            available = self.can_undo if direction == "undo" else self.can_redo
            if (not available or not 0 <= index < len(entries)
                    or entries[index].entry_id != expected_entry_id):
                return self.tr("Подтверждённый шаг истории больше недоступен")
            try:
                validate_current()
            except (ValueError, RuntimeError, AttributeError, TypeError):
                return self.tr("Контекст проекта изменился после просмотра истории")
            return ""

        error = guard()
        if error or self._inflight_operations or self._active_prepared_path:
            return ProjectOperationResult(ProjectOperationStatus.REJECTED,
                message=error or self.tr("Переход истории уже выполняется"),
                stack_index=self._stack.index())
        target = self._stack.index() + (-1 if direction == "undo" else 1)
        return self._move_to_index(target, preflight_guard=guard)

    @contextmanager
    def transaction(self, label: str):
        """Group several already-preflighted commands into one project step.

        The Qt macro is deliberately owned by the service, so callers cannot
        accidentally mix a local history stack into a project transaction.  If
        the body raises, commands pushed inside the macro are navigated back to
        its starting index before the exception is re-raised.
        """
        self._require_no_document_reset()
        if self._quarantined:
            raise RuntimeError(self._quarantine_reason or "project history is quarantined")
        if self._transaction_active:
            raise RuntimeError("Nested project history transactions are not supported")
        normalized = str(label or "").strip()
        if not normalized:
            raise ValueError("transaction label must not be empty")
        start_index = self._stack.index()
        self._stack.beginMacro(normalized)
        self._transaction_active = True
        try:
            yield self
        except BaseException:
            try:
                self._stack.endMacro()
                if self._stack.index() != start_index:
                    result = self._move_to_index(start_index)
                    if result.ok:
                        # Discard the aborted macro, including its redo branch.
                        # Qt removes obsolete commands without calling redo.
                        self._stack.command(start_index).setObsolete(True)
                        self._stack.redo()
                    else:
                        self._enter_quarantine(f"Transaction rollback failed: {result.message}")
            finally:
                self._publish_state()
            raise
        else:
            self._stack.endMacro()
            self._publish_state()
        finally:
            self._transaction_active = False

    @property
    def external_dirty_suppressed(self) -> bool:
        return self._external_dirty_suppression_depth > 0

    @contextmanager
    def suppress_external_dirty(self):
        """Temporarily silence legacy dirty signals during command UI refresh."""

        self._external_dirty_suppression_depth += 1
        try:
            yield self
        finally:
            self._external_dirty_suppression_depth = max(
                0,
                self._external_dirty_suppression_depth - 1,
            )

    def execute(self, command: ProjectCommand) -> ProjectOperationResult:
        self._inflight_operations += 1
        try:
            return self._execute(command)
        finally:
            self._inflight_operations -= 1

    def _execute(self, command: ProjectCommand) -> ProjectOperationResult:
        if self._document_reset_plan is not None:
            return self._document_reset_busy_result()
        if self._quarantined:
            return self._quarantined_result(command.metadata.command_id)
        if command.metadata.project_generation != self._project_generation:
            return ProjectOperationResult(
                ProjectOperationStatus.REJECTED,
                message=QCoreApplication.translate(
                    "SelectorMessages",
                    "Команда принадлежит другому поколению проекта",
                ),
                command_id=command.metadata.command_id,
                stack_index=self._stack.index(),
            )
        self._pending_failure = None
        command.bind_failure_handler(self._record_callback_failure)
        try:
            command.prepare_transition(
                TransitionDirection.REDO,
                project_generation=self._project_generation,
            )
        except (TransitionPreparationError, ValueError) as error:
            return ProjectOperationResult(
                ProjectOperationStatus.REJECTED,
                message=str(error),
                command_id=command.metadata.command_id,
                stack_index=self._stack.index(),
            )
        command.record_author(current_author())
        try:
            with self.suppress_external_dirty():
                self._stack.push(command)
        except BaseException as error:
            command.discard_preparation()
            self._enter_quarantine(QCoreApplication.translate(
                "SelectorMessages",
                "Ошибка QUndoStack.push: {error}",
            ).format(error=error))
            return ProjectOperationResult(
                ProjectOperationStatus.FAILED,
                message=self._quarantine_reason,
                command_id=command.metadata.command_id,
                stack_index=self._stack.index(),
            )
        failure_result = self._finish_transition_failure(command.metadata.command_id)
        if failure_result is not None:
            return failure_result
        # The stack now owns this mutation.  Dirty signals emitted by the
        # command were suppressed, while an older genuinely external dirty
        # marker remains intact.
        note_change(command.metadata.affected_subjects)
        self._publish_state()
        return ProjectOperationResult(
            ProjectOperationStatus.EXECUTED,
            command_id=command.metadata.command_id,
            stack_index=self._stack.index(),
        )

    def undo(self) -> ProjectOperationResult:
        if self._document_reset_plan is not None:
            return self._document_reset_busy_result()
        if self._quarantined:
            return self._quarantined_result()
        if not self._stack.canUndo():
            return self._noop_result()
        return self._move_to_index(self._stack.index() - 1)

    def redo(self) -> ProjectOperationResult:
        if self._document_reset_plan is not None:
            return self._document_reset_busy_result()
        if self._quarantined:
            return self._quarantined_result()
        if not self._stack.canRedo():
            return self._noop_result()
        return self._move_to_index(self._stack.index() + 1)

    def move_to(self, index: int) -> ProjectOperationResult:
        if self._document_reset_plan is not None:
            return self._document_reset_busy_result()
        if self._quarantined:
            return self._quarantined_result()
        target = int(index)
        if target < 0 or target > self._stack.count():
            return ProjectOperationResult(
                ProjectOperationStatus.REJECTED,
                message=QCoreApplication.translate(
                    "SelectorMessages",
                    "Индекс состояния находится вне истории проекта",
                ),
                stack_index=self._stack.index(),
            )
        if target == self._stack.index():
            return self._noop_result()
        return self._move_to_index(target)

    def mark_saved(self) -> None:
        self._require_no_document_reset()
        self._forced_dirty = False
        self._stack.setClean()
        self._publish_state()

    def prepare_source_remap(self, remap_subject: Callable[[object], bool]) -> SourceRemapPlan:
        """Prepare a publication-scoped rebase without changing history or live state."""
        if not callable(remap_subject):
            raise TypeError("Source remap requires an authored subject callback")
        self._require_source_remap_available()
        signature = self._source_remap_signature()
        changes = tuple(
            command.prepare_source_remap(remap_subject)
            for command in self._source_remap_commands()
        )
        plan = SourceRemapPlan(self, signature, changes)
        plan.check_current()
        return plan

    def _source_remap_commands(self) -> tuple[ProjectCommand, ...]:
        return tuple(
            command
            for index in range(self._stack.count())
            for command in self._project_commands_in_macro(
                self._stack.command(index), TransitionDirection.REDO
            )
        )

    def _require_source_remap_available(self) -> None:
        if (self._document_reset_plan is not None or self._quarantined or self._transaction_active
                or self._inflight_operations or self._active_prepared_path):
            raise TransitionPreparationError("Project history is busy or quarantined during source publication")
        if any(command._prepared is not None or command._preparation_context is not None
               for command in self._source_remap_commands()):
            raise TransitionPreparationError("Project command transition is in progress")

    def _source_remap_signature(self):
        return (self._stack, self._project_generation, self._stack.index(),
                self._stack.count(), self._source_remap_epoch,
                tuple(command.metadata.command_id for command in self._source_remap_commands()))

    def _advance_source_remap_epoch(self, *_args) -> None:
        self._source_remap_epoch += 1

    def mark_external_dirty(self) -> None:
        """Bridge a legacy canonical mutation not migrated to a command yet."""

        self._require_no_document_reset()
        if self.external_dirty_suppressed or self._forced_dirty:
            return
        self._forced_dirty = True
        self._publish_state()

    def reset_for_document(
        self,
        generation: int,
        *,
        initially_clean: bool,
    ) -> None:
        plan = self.prepare_document_reset(generation, initially_clean=initially_clean)
        try:
            plan.commit()
        except BaseException:
            plan.rollback()
            raise
        for error in plan.publish():
            logger.error("Project history reset publication failed: %s", error)

    def prepare_document_reset(self, generation: int, *, initially_clean: bool):
        from .document_reset import PreparedDocumentReset
        self._require_document_reset_available()
        return PreparedDocumentReset(self, generation, initially_clean=initially_clean)

    def _require_no_document_reset(self):
        if self._document_reset_plan is not None:
            raise TransitionPreparationError("Project document reset is awaiting publication")

    def _require_document_reset_available(self):
        if QThread.currentThread() is not self.thread():
            raise TransitionPreparationError("Project document reset requires its Qt owner thread")
        self._require_no_document_reset()
        if (self._transaction_active or self._inflight_operations or self._active_prepared_path
                or self._external_dirty_suppression_depth):
            raise TransitionPreparationError("Project history is busy during document reset")

    def _document_reset_signature(self):
        return (self._stack, self._stack_view, self._adapter, self._project_generation,
                self._stack.index(), self._stack.count(), self._stack.cleanIndex(),
                self._forced_dirty, self._quarantined, self._quarantine_reason,
                self._pending_failure, self._last_clean, self._source_remap_epoch,
                self._transaction_active, self._inflight_operations,
                self._active_prepared_path, self._external_dirty_suppression_depth)

    def _document_reset_busy_result(self):
        return ProjectOperationResult(ProjectOperationStatus.REJECTED,
            message=self.tr("Смена проекта ещё не опубликована"), stack_index=self._stack.index())

    def _dispose_document_stack(self, stack):
        try:
            stack.deleteLater()
        except Exception as error:
            if not any(item is stack for item in self._retired_document_stacks):
                self._retired_document_stacks.append(stack)
            return error
        return None

    def _build_stack(self) -> None:
        self._stack, self._stack_view, self._adapter = self._make_document_stack(self._project_generation)

    def _make_document_stack(self, generation):
        stack = QUndoStack(self)
        try:
            return self._configure_document_stack(stack, generation)
        except BaseException:
            self._dispose_document_stack(stack)
            raise

    def _configure_document_stack(self, stack, generation):
        if self._undo_limit:
            stack.setUndoLimit(self._undo_limit)
        view_key = HistoryKey(
            owner_kind="project-stack-view",
            owner_instance_id="canonical",
            project_generation=generation,
            context_fingerprint=f"generation:{generation}",
            scope=HistoryScope.PROJECT,
        )
        stack_view = QUndoStackHistoryAdapter(
            stack,
            key=view_key,
            context_label=PROJECT_CONTEXT_TEXT,
        )
        adapter = ProjectHistoryAdapter(self, project_generation=generation, parent=stack)
        stack.indexChanged.connect(self._on_document_stack_index_changed)
        stack.cleanChanged.connect(self._on_document_stack_clean_changed)
        return stack, stack_view, adapter

    @Slot(int)
    def _on_document_stack_index_changed(self, _index):
        self._on_document_stack_changed(self.sender(), index=True)

    @Slot(bool)
    def _on_document_stack_clean_changed(self, _clean):
        self._on_document_stack_changed(self.sender())

    def _on_document_stack_changed(self, stack, *, index=False):
        if getattr(self, "_stack", None) is stack and self._document_reset_plan is None:
            if index:
                self._advance_source_remap_epoch()
            self._publish_state()

    def _move_to_index(self, target: int, *, preflight_guard=None) -> ProjectOperationResult:
        self._inflight_operations += 1
        try:
            return self._move_to_index_impl(target, preflight_guard=preflight_guard)
        finally:
            self._inflight_operations -= 1

    def _move_to_index_impl(self, target: int, *, preflight_guard=None) -> ProjectOperationResult:
        prepared: list[ProjectCommand] = []
        context = TransitionPreparationContext()
        current = self._stack.index()
        if target < current:
            path = [
                (self._stack.command(index), TransitionDirection.UNDO)
                for index in range(current - 1, target - 1, -1)
            ]
        else:
            path = [
                (self._stack.command(index), TransitionDirection.REDO)
                for index in range(current, target)
            ]
        try:
            for raw_command, direction in path:
                if not isinstance(raw_command, ProjectCommand):
                    for command in self._project_commands_in_macro(raw_command, direction):
                        command.bind_failure_handler(self._record_callback_failure)
                        command.prepare_transition(
                            direction,
                            project_generation=self._project_generation,
                            context=context,
                        )
                        prepared.append(command)
                    continue
                raw_command.bind_failure_handler(self._record_callback_failure)
                raw_command.prepare_transition(
                    direction,
                    project_generation=self._project_generation,
                    context=context,
                )
                prepared.append(raw_command)
        except (TransitionPreparationError, ValueError) as error:
            for command in prepared:
                command.discard_preparation()
            return ProjectOperationResult(
                ProjectOperationStatus.REJECTED,
                message=str(error),
                stack_index=current,
            )
        except BaseException:
            # I/O failure or cancellation during preparation must not leave
            # earlier commands holding tokens that block every later retry.
            for command in prepared:
                command.discard_preparation()
            raise

        if preflight_guard is not None:
            try:
                error = preflight_guard()
            except BaseException:
                for command in prepared:
                    command.discard_preparation()
                raise
            if error:
                for command in prepared:
                    command.discard_preparation()
                return ProjectOperationResult(ProjectOperationStatus.REJECTED,
                    message=error, stack_index=self._stack.index())
        self._pending_failure = None
        self._active_prepared_path = tuple(prepared)
        try:
            with self.suppress_external_dirty():
                self._stack.setIndex(target)
        except BaseException as error:
            for command in prepared:
                command.discard_preparation()
            self._enter_quarantine(QCoreApplication.translate(
                "SelectorMessages",
                "Ошибка перехода по истории: {error}",
            ).format(error=error))
            return ProjectOperationResult(
                ProjectOperationStatus.FAILED,
                message=self._quarantine_reason,
                stack_index=self._stack.index(),
            )
        finally:
            self._active_prepared_path = ()
        for command in prepared:
            command.discard_preparation()
        failure_result = self._finish_transition_failure()
        if failure_result is not None:
            return failure_result
        self._publish_state()
        return ProjectOperationResult(
            ProjectOperationStatus.MOVED,
            stack_index=self._stack.index(),
        )

    def _project_commands_in_macro(
        self,
        raw_command,
        direction: TransitionDirection,
    ) -> tuple[ProjectCommand, ...]:
        if isinstance(raw_command, ProjectCommand):
            return (raw_command,)
        child_count = int(getattr(raw_command, "childCount", lambda: 0)() or 0)
        if child_count <= 0:
            raise TransitionPreparationError(
                QCoreApplication.translate(
                    "SelectorMessages",
                    "В проектном стеке обнаружена неподдерживаемая команда",
                )
            )
        children = [raw_command.child(index) for index in range(child_count)]
        if direction is TransitionDirection.UNDO:
            children.reverse()
        flattened: list[ProjectCommand] = []
        for child in children:
            flattened.extend(self._project_commands_in_macro(child, direction))
        return tuple(flattened)

    def _record_callback_failure(self, failure: CommandFailure) -> None:
        if self._pending_failure is None:
            self._pending_failure = failure
            # Qt continues invoking callbacks during setIndex/macro navigation.
            # Revoke remaining tokens so no later command mutates after failure.
            for command in self._active_prepared_path:
                command.discard_preparation()

    def _finish_transition_failure(
        self,
        command_id: str | None = None,
    ) -> ProjectOperationResult | None:
        failure = self._pending_failure
        self._pending_failure = None
        if failure is None:
            return None
        reason = QCoreApplication.translate(
            "SelectorMessages",
            "Команда {command_id} нарушила apply-инвариант: {error}",
        ).format(command_id=failure.command_id, error=failure.error)
        if not failure.rollback_succeeded:
            reason += QCoreApplication.translate(
                "SelectorMessages",
                "; rollback также не удался: {rollback_error}",
            ).format(rollback_error=failure.rollback_error)
        self._enter_quarantine(reason)
        self.command_failed.emit(failure)
        return ProjectOperationResult(
            ProjectOperationStatus.FAILED,
            message=reason,
            command_id=command_id or failure.command_id,
            stack_index=self._stack.index(),
        )

    def _enter_quarantine(self, reason: str) -> None:
        self._quarantined = True
        self._quarantine_reason = str(reason)
        self._forced_dirty = True
        logger.error("Project undo history quarantined: %s", reason)
        self._publish_state()

    def quarantine_document(self, reason: str) -> None:
        """Block uncertain aggregate state without replaying another document."""
        if QThread.currentThread() is not self.thread():
            raise TransitionPreparationError("Project quarantine requires its Qt owner thread")
        if self._document_reset_plan is not None:
            self._document_reset_plan._quarantine()
        self._enter_quarantine(str(reason))

    def _noop_result(self) -> ProjectOperationResult:
        return ProjectOperationResult(
            ProjectOperationStatus.NOOP,
            stack_index=self._stack.index(),
        )

    def _quarantined_result(
        self,
        command_id: str | None = None,
    ) -> ProjectOperationResult:
        return ProjectOperationResult(
            ProjectOperationStatus.QUARANTINED,
            message=self._quarantine_reason or QCoreApplication.translate(
                "SelectorMessages",
                "История проекта заблокирована",
            ),
            command_id=command_id,
            stack_index=self._stack.index(),
        )

    def _publish_state(self, *_args) -> None:
        clean = self.is_clean
        if clean != self._last_clean:
            self._last_clean = clean
            self.clean_changed.emit(clean)
        self.state_changed.emit()
