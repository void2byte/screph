"""Base command contract for canonical selector project mutations."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable
from uuid import uuid4

from PySide6.QtGui import QUndoCommand

from .history_contracts import HistoryText
from .snapshot_values import snapshot_values_equal
from screen_selector.selector.application.change_author import PERSON, ChangeAuthor
from screph_process.messages import translate


class TransitionDirection(str, Enum):
    UNDO = "undo"
    REDO = "redo"


class TransitionPreparationError(RuntimeError):
    """An expected conflict found before the Qt stack changes its index."""


@dataclass(slots=True)
class TransitionPreparationContext:
    """Predicted immutable resource states along one uncommitted history path."""

    _values: dict[tuple[object, ...], object] = field(default_factory=dict, repr=False)
    _resources: dict[tuple[object, ...], object] = field(default_factory=dict, repr=False)

    def resource(self, key, factory):
        """Share an owner's detached projection across all commands in a path."""
        if key not in self._resources:
            self._resources[key] = factory()
        return self._resources[key]

    def transition(self, key, *, read_current, expected, target, conflict: str):
        current = self._values[key] if key in self._values else read_current()
        if not snapshot_values_equal(current, expected):
            raise TransitionPreparationError(conflict)
        self._values[key] = target
        return current


@dataclass(frozen=True, slots=True)
class SubjectRef:
    kind: str
    subject_id: str


@dataclass(frozen=True, slots=True)
class CommandMetadata:
    label: str
    project_generation: int
    command_id: str = field(default_factory=lambda: uuid4().hex)
    affected_subjects: tuple[SubjectRef, ...] = ()
    expected_before_revisions: tuple[tuple[SubjectRef, int], ...] = ()
    expected_after_revisions: tuple[tuple[SubjectRef, int], ...] = ()
    merge_key: str | None = None
    estimated_bytes: int = 0

    def __post_init__(self) -> None:
        if not self.label.strip():
            raise ValueError("command label must not be empty")
        if self.project_generation < 0:
            raise ValueError("project generation must be non-negative")
        if self.estimated_bytes < 0:
            raise ValueError("estimated_bytes must be non-negative")


@dataclass(frozen=True, slots=True)
class PreparedTransition:
    command_id: str
    direction: TransitionDirection
    nonce: str
    payload: Any = None


@dataclass(frozen=True, slots=True)
class CommandFailure:
    command_id: str
    direction: TransitionDirection
    error: BaseException
    rollback_succeeded: bool
    rollback_error: BaseException | None = None


class ProjectCommand(QUndoCommand):
    """A preflighted, deterministic command accepted by ProjectUndoService.

    Domain commands subclass this type and implement three protected methods.
    ``_prepare_transition`` must not mutate observable canonical state;
    ``_apply_prepared_transition`` is expected to be no-fail after preparation;
    and ``_rollback_failed_transition`` restores the state that existed before
    an unexpected apply exception.
    """

    def __init__(self, metadata: CommandMetadata) -> None:
        super().__init__(metadata.label)
        self._metadata = metadata
        self._prepared: PreparedTransition | None = None
        self._preparation_context: TransitionPreparationContext | None = None
        self._failure_handler: Callable[[CommandFailure], None] | None = None
        self._last_failure: CommandFailure | None = None
        self._has_succeeded = False
        self._author = PERSON

    @property
    def author(self) -> ChangeAuthor:
        return self._author

    def record_author(self, author: ChangeAuthor) -> None:
        """The history service, when it records the command."""

        self._author = author

    @property
    def metadata(self) -> CommandMetadata:
        return self._metadata

    @property
    def history_text(self) -> HistoryText:
        """Return the untranslated command label used by shared history UI."""

        return HistoryText.translated("HistoryEntry", self._metadata.label)

    @property
    def last_failure(self) -> CommandFailure | None:
        return self._last_failure

    @property
    def preparation_context(self) -> TransitionPreparationContext:
        if self._preparation_context is None:
            raise RuntimeError("Command preparation context is unavailable")
        return self._preparation_context

    def bind_failure_handler(
        self,
        handler: Callable[[CommandFailure], None] | None,
    ) -> None:
        self._failure_handler = handler

    def prepare_transition(
        self,
        direction: TransitionDirection,
        *,
        project_generation: int,
        context: TransitionPreparationContext | None = None,
    ) -> PreparedTransition:
        if project_generation != self._metadata.project_generation:
            raise TransitionPreparationError(
                translate("SelectorMessages", "Команда принадлежит другому поколению проекта")
            )
        if self._prepared is not None:
            raise TransitionPreparationError(
                translate("SelectorMessages", "Для команды уже подготовлен незавершённый переход")
            )
        self._preparation_context = context if context is not None else TransitionPreparationContext()
        try:
            payload = self._prepare_transition(direction)
        finally:
            self._preparation_context = None
        prepared = PreparedTransition(
            command_id=self._metadata.command_id,
            direction=direction,
            nonce=uuid4().hex,
            payload=payload,
        )
        self._prepared = prepared
        self._last_failure = None
        return prepared

    def discard_preparation(self) -> None:
        self._prepared = None

    def prepare_source_remap(self, remap_subject):
        """Prepare owned authored snapshots; unrelated command owners are no-op."""
        if self._prepared is not None or self._preparation_context is not None:
            raise TransitionPreparationError("Project command transition is in progress")
        from .source_remap import CommandSourceRemap

        replacements = self._prepare_source_remap(remap_subject)
        return CommandSourceRemap(
            self,
            tuple((attribute, getattr(self, attribute), value)
                  for attribute, value in replacements.items()),
        )

    def _prepare_source_remap(self, remap_subject) -> dict:
        # Snapshot owners containing authored source identities override this
        # hook explicitly. File payloads and result evidence are never scanned.
        return {}

    def redo(self) -> None:
        self._consume_and_apply(TransitionDirection.REDO)

    def undo(self) -> None:
        self._consume_and_apply(TransitionDirection.UNDO)

    def _consume_and_apply(self, direction: TransitionDirection) -> None:
        prepared = self._prepared
        self._prepared = None
        if prepared is None or prepared.direction is not direction:
            self._record_failure(
                direction,
                RuntimeError("Qt command callback executed without preflight token"),
                rollback=False,
            )
            return
        try:
            self._apply_prepared_transition(direction, prepared.payload)
        except BaseException as error:  # fail closed across the Qt void callback
            self._record_failure(direction, error)
            return
        self._has_succeeded = True

    def _record_failure(
        self,
        direction: TransitionDirection,
        error: BaseException,
        *,
        rollback: bool = True,
    ) -> None:
        rollback_error = None
        if rollback:
            try:
                self._rollback_failed_transition(direction, error)
                rollback_succeeded = True
            except BaseException as failure:  # preserve both diagnostics
                rollback_succeeded = False
                rollback_error = failure
        else:
            rollback_succeeded = True
        command_failure = CommandFailure(
            command_id=self._metadata.command_id,
            direction=direction,
            error=error,
            rollback_succeeded=rollback_succeeded,
            rollback_error=rollback_error,
        )
        self._last_failure = command_failure
        if not self._has_succeeded:
            # Qt does not add an obsolete command whose first redo failed.
            self.setObsolete(True)
        if self._failure_handler is not None:
            self._failure_handler(command_failure)

    def _prepare_transition(self, direction: TransitionDirection) -> Any:
        raise NotImplementedError

    def _apply_prepared_transition(
        self,
        direction: TransitionDirection,
        prepared_payload: Any,
    ) -> None:
        raise NotImplementedError

    def _rollback_failed_transition(
        self,
        direction: TransitionDirection,
        error: BaseException,
    ) -> None:
        raise NotImplementedError
