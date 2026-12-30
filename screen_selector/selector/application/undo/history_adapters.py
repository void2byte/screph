"""Adapters from existing selector history engines to the shared contract."""

from __future__ import annotations

import re
from uuid import uuid4

from PySide6.QtCore import QCoreApplication, QT_TRANSLATE_NOOP, Slot
from PySide6.QtGui import QUndoCommand, QUndoStack
from shiboken6 import isValid

from screen_selector.selector.application.change_author import PERSON, ChangeAuthor

from .history_contracts import (
    HistoryAdapter,
    HistoryEntryView,
    HistoryKey,
    HistoryMoveResult,
    HistoryMoveStatus,
    HistoryText,
    INITIAL_STATE_TEXT,
)


def _entry_text(source: str, **arguments: object) -> HistoryText:
    return HistoryText.translated("HistoryEntry", source, **arguments)


def _method_flow_entry_text(entry, index: int) -> HistoryText:
    transaction = getattr(entry, "transaction", None)
    operation = str(getattr(transaction, "operation", "") or "").strip()
    message = str(getattr(entry, "message", "") or "").strip()
    if index == 0 or operation in {"reset", "initialize_graph"}:
        return _entry_text(
            QT_TRANSLATE_NOOP("HistoryEntry", "Начальное состояние графа")
        )
    if re.fullmatch(r"[a-z0-9_:-]+", operation):
        return _entry_text(QT_TRANSLATE_NOOP("HistoryEntry", "Изменение графа"))
    if message:
        return HistoryText.literal(message)
    return _entry_text(
        QT_TRANSLATE_NOOP("HistoryEntry", "Состояние {index}"),
        index=index,
    )


def _timeline_entry_text(entry) -> HistoryText:
    snapshot = entry.snapshot
    count = len(snapshot.selections)
    active = snapshot.active
    active_label = "" if active is None else str(active.label or "").strip()
    if active_label:
        return _entry_text(
            QT_TRANSLATE_NOOP(
                "HistoryEntry",
                "Интервалы: {count} · {label}",
            ),
            count=count,
            label=active_label,
        )
    return _entry_text(
        QT_TRANSLATE_NOOP("HistoryEntry", "Интервалы: {count}"),
        count=count,
    )


def _command_entry_text(command, index: int) -> HistoryText:
    semantic = getattr(command, "history_text", None)
    if isinstance(semantic, HistoryText):
        return semantic
    source = str(command.text() or "").strip()
    if source:
        return _entry_text(source)
    return _entry_text(
        QT_TRANSLATE_NOOP("HistoryEntry", "Состояние {index}"),
        index=index,
    )


def _command_authors(command) -> tuple[ChangeAuthor, ...]:
    """Those of its nested commands for a group; none for a command of a panel's own history."""

    author = getattr(command, "author", None)
    if author is not None:
        return (author,)
    nested = (_command_authors(command.child(index)) for index in range(command.childCount()))
    return tuple(dict.fromkeys(author for authors in nested for author in authors))


def _command_label(command, index: int) -> str:
    """The step which Undo or Redo is about to make, with whoever else than the person has made it."""

    label = _command_entry_text(command, index).render()
    others = ", ".join(author.title for author in _command_authors(command) if author != PERSON)
    return f"{label} ({others})" if others else label


class CVHistoryAdapter(HistoryAdapter):
    """Context-scoped navigation over the legacy interleaved CV history."""

    def __init__(
        self,
        manager,
        *,
        context,
        key: HistoryKey,
        context_label: HistoryText,
        parent=None,
    ) -> None:
        super().__init__(key=key, context_label=context_label, parent=parent)
        from screen_selector.shared.selection_context import SelectionContextToken

        self._manager = manager
        self._context = SelectionContextToken.from_value(context)
        manager.history_changed.connect(self._on_manager_changed)

    @property
    def context(self):
        return self._context

    def dispose(self) -> None:
        try:
            self._manager.history_changed.disconnect(self._on_manager_changed)
        except (RuntimeError, TypeError):
            pass
        self.deleteLater()

    def can_move_previous(self) -> bool:
        position = self._current_position()
        return self._context_is_active() and position is not None and position > 0

    def can_move_next(self) -> bool:
        states = self._states()
        position = self._current_position(states)
        return (
            self._context_is_active()
            and position is not None
            and position < len(states) - 1
        )

    def previous_label(self) -> str:
        states = self._states()
        position = self._current_position(states)
        if position is None or position <= 0:
            return ""
        return self._state_label_text(states[position - 1]).render()

    def next_label(self) -> str:
        states = self._states()
        position = self._current_position(states)
        if position is None or position >= len(states) - 1:
            return ""
        return self._state_label_text(states[position + 1]).render()

    def entries(self) -> tuple[HistoryEntryView, ...]:
        return tuple(
            HistoryEntryView(
                entry_id=str(state.id),
                label_text=self._state_label_text(state),
                index=index,
                timestamp=getattr(state, "timestamp", None),
                state_kind="run",
                impact_summary_text=(
                    self._state_label_text(state)
                    if str(getattr(state, "description", "") or "").strip()
                    else None
                ),
            )
            for index, state in enumerate(self._states())
        )

    def current_entry_id(self) -> str | None:
        if not self._context_is_active():
            return None
        current = self._manager.get_current()
        if current is None or not self._matches(current):
            return None
        return str(current.id)

    def move_previous(self) -> HistoryMoveResult:
        states = self._states()
        position = self._current_position(states)
        if not self._context_is_active():
            return self._stale_result()
        if position is None or position <= 0:
            return HistoryMoveResult(
                HistoryMoveStatus.UNAVAILABLE,
                restored_entry_id=self.current_entry_id(),
                message=QCoreApplication.translate(
                    "SelectorMessages",
                    "Предыдущее состояние CV недоступно",
                ),
            )
        return self._restore(states[position - 1])

    def move_next(self) -> HistoryMoveResult:
        states = self._states()
        position = self._current_position(states)
        if not self._context_is_active():
            return self._stale_result()
        if position is None or position >= len(states) - 1:
            return HistoryMoveResult(
                HistoryMoveStatus.UNAVAILABLE,
                restored_entry_id=self.current_entry_id(),
                message=QCoreApplication.translate(
                    "SelectorMessages",
                    "Следующее состояние CV недоступно",
                ),
            )
        return self._restore(states[position + 1])

    def move_to(self, entry_id: str) -> HistoryMoveResult:
        if not self._context_is_active():
            return self._stale_result()
        target = next(
            (state for state in self._states() if str(state.id) == str(entry_id)),
            None,
        )
        if target is None:
            return HistoryMoveResult(
                HistoryMoveStatus.NOT_FOUND,
                restored_entry_id=self.current_entry_id(),
                message=QCoreApplication.translate(
                    "SelectorMessages",
                    "Состояние не принадлежит активному CV-контексту",
                ),
            )
        if str(target.id) == self.current_entry_id():
            return HistoryMoveResult.noop(str(target.id))
        return self._restore(target)

    def reset(self, reason: str = "") -> None:
        del reason
        # The legacy manager has one storage sequence.  A full reset is only
        # used at the document boundary; context changes replace the adapter.
        self._manager.clear()

    def _states(self):
        return [
            state for state in self._manager.get_history() if self._matches(state)
        ]

    def _matches(self, state) -> bool:
        token = state.selection_context
        if self._context.project_ref or self._context.source_revision:
            return token == self._context
        return str(token.element_id or "") == str(self._context.element_id or "")

    def _context_is_active(self) -> bool:
        active = getattr(self._manager, "active_context", None)
        if active is None:
            return False
        if self._context.project_ref or self._context.source_revision:
            return active == self._context
        return str(active.element_id or "") == str(self._context.element_id or "")

    def _current_position(self, states=None) -> int | None:
        states = self._states() if states is None else states
        current_id = self.current_entry_id()
        if current_id is None:
            return None
        return next(
            (
                index
                for index, state in enumerate(states)
                if str(state.id) == current_id
            ),
            None,
        )

    def _restore(self, state) -> HistoryMoveResult:
        restored = self._manager.jump_to(str(state.id))
        if restored is None:
            return HistoryMoveResult(
                HistoryMoveStatus.FAILED,
                restored_entry_id=self.current_entry_id(),
                message=QCoreApplication.translate(
                    "SelectorMessages",
                    "CV-состояние не удалось восстановить",
                ),
            )
        return HistoryMoveResult.moved(
            str(restored.id),
            refresh_targets=("cv-panel", "canvas-overlay"),
        )

    def _stale_result(self) -> HistoryMoveResult:
        return HistoryMoveResult(
            HistoryMoveStatus.STALE,
            restored_entry_id=self.current_entry_id(),
            message=QCoreApplication.translate(
                "SelectorMessages",
                "CV-контекст изменился; выберите актуальную историю панели",
            ),
            stale_reason="context_changed",
        )

    @staticmethod
    def _state_label_text(state) -> HistoryText:
        description = str(getattr(state, "description", "") or "").strip()
        if description:
            return _entry_text(description)
        return HistoryText.literal(str(getattr(state, "display_name", "") or "CV"))

    @Slot()
    def _on_manager_changed(self) -> None:
        self.history_changed.emit()


class _RestorableHistoryAdapter(HistoryAdapter):
    """Disable navigation when both a restore and its rollback fail."""

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self._restore_failure = ""

    def _blocked_restore_result(self) -> HistoryMoveResult:
        return HistoryMoveResult(HistoryMoveStatus.FAILED, message=self._restore_failure)

    def _rollback_restore_failure(self, *, old_id, error, rollback, message):
        detail = f"{message}: {error}"
        try:
            rollback()
        except Exception as rollback_error:
            self._restore_failure = QCoreApplication.translate(
                "SelectorMessages",
                "{detail}; откат также не удался: {rollback_error}",
            ).format(detail=detail, rollback_error=rollback_error)
            result = self._blocked_restore_result()
        else:
            result = HistoryMoveResult(
                HistoryMoveStatus.FAILED, restored_entry_id=old_id, message=detail,
            )
        self.history_changed.emit()
        return result

    def _require_restored_state(self) -> None:
        if self._restore_failure:
            raise RuntimeError(self._restore_failure)


class MethodFlowHistoryAdapter(_RestorableHistoryAdapter):
    """Navigate one method-graph editor's snapshot sequence."""

    def __init__(
        self,
        history,
        *,
        restore_callback,
        restore_entry_callback=None,
        key: HistoryKey,
        context_label: HistoryText,
        parent=None,
    ) -> None:
        super().__init__(key=key, context_label=context_label, parent=parent)
        self._history = history
        self._restore_callback = restore_callback
        self._restore_entry_callback = restore_entry_callback

    def dispose(self) -> None:
        self._restore_callback = None
        self._restore_entry_callback = None
        self.deleteLater()

    def notify_source_changed(self) -> None:
        self.history_changed.emit()

    def can_move_previous(self) -> bool:
        return not self._restore_failure and self._history.can_undo()

    def can_move_next(self) -> bool:
        return not self._restore_failure and self._history.can_redo()

    def previous_label(self) -> str:
        target = self._history.previous_target()
        if target is None:
            return ""
        entries = self._history.entries()
        index = next(
            (
                position
                for position, entry in enumerate(entries)
                if entry.entry_id == target.entry_id
            ),
            0,
        )
        return _method_flow_entry_text(target, index).render()

    def next_label(self) -> str:
        target = self._history.next_target()
        if target is None:
            return ""
        entries = self._history.entries()
        index = next(
            (
                position
                for position, entry in enumerate(entries)
                if entry.entry_id == target.entry_id
            ),
            0,
        )
        return _method_flow_entry_text(target, index).render()

    def entries(self) -> tuple[HistoryEntryView, ...]:
        return tuple(
            HistoryEntryView(
                entry_id=entry.entry_id,
                label_text=_method_flow_entry_text(entry, index),
                index=index,
                timestamp=entry.timestamp,
                state_kind="edit" if index else "initial",
                impact_summary_text=self._impact_summary_text(entry),
            )
            for index, entry in enumerate(self._history.entries())
        )

    @staticmethod
    def _impact_summary_text(entry) -> HistoryText:
        transaction = getattr(entry, "transaction", None)
        change_kind = str(
            getattr(transaction, "change_kind", "") or ""
        ).strip()
        if change_kind == "identity_replacement":
            return _entry_text(
                QT_TRANSLATE_NOOP(
                    "HistoryEntry",
                    "Граф обработки: замена artifact identity",
                )
            )
        if change_kind == "layout":
            return _entry_text(
                QT_TRANSLATE_NOOP(
                    "HistoryEntry",
                    "Граф обработки: только раскладка",
                )
            )
        if change_kind == "semantic_and_layout":
            return _entry_text(
                QT_TRANSLATE_NOOP(
                    "HistoryEntry",
                    "Граф обработки: семантика и раскладка",
                )
            )
        if change_kind == "semantic":
            return _entry_text(
                QT_TRANSLATE_NOOP(
                    "HistoryEntry",
                    "Граф обработки: семантика выполнения",
                )
            )
        return _entry_text(QT_TRANSLATE_NOOP("HistoryEntry", "Граф обработки"))

    def current_entry_id(self) -> str | None:
        return None if self._restore_failure else self._history.current_entry_id()

    def move_previous(self) -> HistoryMoveResult:
        if not self._history.can_undo():
            return HistoryMoveResult(
                HistoryMoveStatus.UNAVAILABLE,
                restored_entry_id=self.current_entry_id(),
                message=QCoreApplication.translate(
                    "SelectorMessages",
                    "Предыдущее состояние графа недоступно",
                ),
            )
        if self._restore_entry_callback is not None:
            target = self._history.previous_target()
            return self._move_entry(target, status_message="Undo")
        return self._move(self._history.undo, status_message="Undo")

    def move_next(self) -> HistoryMoveResult:
        if not self._history.can_redo():
            return HistoryMoveResult(
                HistoryMoveStatus.UNAVAILABLE,
                restored_entry_id=self.current_entry_id(),
                message=QCoreApplication.translate(
                    "SelectorMessages",
                    "Следующее состояние графа недоступно",
                ),
            )
        if self._restore_entry_callback is not None:
            target = self._history.next_target()
            return self._move_entry(target, status_message="Redo")
        return self._move(self._history.redo, status_message="Redo")

    def move_to(self, entry_id: str) -> HistoryMoveResult:
        if entry_id == self.current_entry_id():
            return HistoryMoveResult.noop(entry_id)
        if entry_id not in {entry.entry_id for entry in self._history.entries()}:
            return HistoryMoveResult(
                HistoryMoveStatus.NOT_FOUND,
                restored_entry_id=self.current_entry_id(),
                message=QCoreApplication.translate(
                    "SelectorMessages",
                    "Состояние не принадлежит этому графу методов",
                ),
            )
        if self._restore_entry_callback is not None:
            return self._move_entry(
                self._history.target(entry_id),
                status_message="History",
            )
        return self._move(
            lambda: self._history.move_to(entry_id),
            status_message="History",
        )

    def reset(self, reason: str = "") -> None:
        self._require_restored_state()
        current = self._history.current()
        self._history.reset(current, message=reason or "Initial state")
        self.history_changed.emit()

    def _move(self, operation, *, status_message: str) -> HistoryMoveResult:
        if self._restore_failure:
            return self._blocked_restore_result()
        old_id = self.current_entry_id()
        old_spec = self._history.current()
        try:
            spec = operation()
            if spec is None or self._restore_callback is None:
                raise RuntimeError("snapshot is unavailable")
            self._restore_callback(spec, status_message=status_message)
        except Exception as error:
            def rollback():
                if old_id is not None:
                    self._history.move_to(old_id)
                if self._restore_callback is None:
                    raise RuntimeError("snapshot restore callback is unavailable")
                self._restore_callback(old_spec, status_message="History rollback")
            return self._rollback_restore_failure(
                old_id=old_id, error=error, rollback=rollback,
                message=QCoreApplication.translate(
                    "SelectorMessages",
                    "Не удалось восстановить состояние графа методов",
                ),
            )
        current_id = self.current_entry_id()
        self.history_changed.emit()
        return HistoryMoveResult.moved(
            current_id,
            refresh_targets=("method-flow", "cv-panel"),
        )

    def _move_entry(self, target, *, status_message: str) -> HistoryMoveResult:
        if self._restore_failure:
            return self._blocked_restore_result()
        old_id = self.current_entry_id()
        if target is None or self._restore_entry_callback is None:
            return HistoryMoveResult(
                HistoryMoveStatus.UNAVAILABLE,
                restored_entry_id=old_id,
                message=QCoreApplication.translate(
                    "SelectorMessages",
                    "Снимок графа методов недоступен",
                ),
            )
        try:
            self._restore_entry_callback(
                target.entry_id,
                status_message=status_message,
            )
        except Exception as error:
            from screen_selector.cv.pipeline.method_graph_ui.history import MethodFlowHistoryRestoreError
            if isinstance(error, MethodFlowHistoryRestoreError):
                self._restore_failure = str(error)
                self.history_changed.emit()
                return self._blocked_restore_result()
            return HistoryMoveResult(
                HistoryMoveStatus.FAILED,
                restored_entry_id=old_id,
                message=QCoreApplication.translate(
                    "SelectorMessages",
                    "Не удалось восстановить состояние графа методов: {error}",
                ).format(error=error),
            )
        current_id = self.current_entry_id()
        self.history_changed.emit()
        return HistoryMoveResult.moved(
            current_id,
            refresh_targets=("method-flow", "cv-panel"),
        )


class TimelineHistoryAdapter(_RestorableHistoryAdapter):
    """Navigate interval-selection snapshots owned by one timeline widget."""

    def __init__(
        self,
        controller,
        *,
        restore_callback,
        key: HistoryKey,
        context_label: HistoryText,
        parent=None,
    ) -> None:
        super().__init__(key=key, context_label=context_label, parent=parent)
        self._controller = controller
        self._restore_callback = restore_callback
        self._suppress_source_signal = False
        controller.add_history_listener(self._on_source_changed)

    def dispose(self) -> None:
        self._controller.remove_history_listener(self._on_source_changed)
        self._restore_callback = None
        self.deleteLater()

    def can_move_previous(self) -> bool:
        return not self._restore_failure and bool(self._controller.can_undo)

    def can_move_next(self) -> bool:
        return not self._restore_failure and bool(self._controller.can_redo)

    def previous_label(self) -> str:
        entries = self._controller.history_entries()
        position = self._current_position(entries)
        return (
            ""
            if position <= 0
            else _timeline_entry_text(entries[position - 1]).render()
        )

    def next_label(self) -> str:
        entries = self._controller.history_entries()
        position = self._current_position(entries)
        return (
            ""
            if position >= len(entries) - 1
            else _timeline_entry_text(entries[position + 1]).render()
        )

    def entries(self) -> tuple[HistoryEntryView, ...]:
        return tuple(
            HistoryEntryView(
                entry_id=entry.entry_id,
                label_text=_timeline_entry_text(entry),
                index=index,
                timestamp=entry.timestamp,
                state_kind="edit" if index else "initial",
                impact_summary_text=self._snapshot_summary_text(entry.snapshot),
            )
            for index, entry in enumerate(self._controller.history_entries())
        )

    def current_entry_id(self) -> str | None:
        return None if self._restore_failure else self._controller.current_history_entry_id()

    def move_previous(self) -> HistoryMoveResult:
        if not self._controller.can_undo:
            return HistoryMoveResult(
                HistoryMoveStatus.UNAVAILABLE,
                restored_entry_id=self.current_entry_id(),
                message=QCoreApplication.translate(
                    "SelectorMessages",
                    "Предыдущее состояние интервалов недоступно",
                ),
            )
        return self._move(lambda: self._controller.undo())

    def move_next(self) -> HistoryMoveResult:
        if not self._controller.can_redo:
            return HistoryMoveResult(
                HistoryMoveStatus.UNAVAILABLE,
                restored_entry_id=self.current_entry_id(),
                message=QCoreApplication.translate(
                    "SelectorMessages",
                    "Следующее состояние интервалов недоступно",
                ),
            )
        return self._move(lambda: self._controller.redo())

    def move_to(self, entry_id: str) -> HistoryMoveResult:
        if entry_id == self.current_entry_id():
            return HistoryMoveResult.noop(entry_id)
        if entry_id not in {
            entry.entry_id for entry in self._controller.history_entries()
        }:
            return HistoryMoveResult(
                HistoryMoveStatus.NOT_FOUND,
                restored_entry_id=self.current_entry_id(),
                message=QCoreApplication.translate(
                    "SelectorMessages",
                    "Состояние не принадлежит этому таймлайну",
                ),
            )
        return self._move(
            lambda: self._controller.move_to_history_entry(entry_id)
        )

    def reset(self, reason: str = "") -> None:
        del reason
        self._require_restored_state()
        self._controller.reset_history()

    def _move(self, operation) -> HistoryMoveResult:
        if self._restore_failure:
            return self._blocked_restore_result()
        old_id = self.current_entry_id()
        old_snapshot = self._controller.snapshot()
        self._suppress_source_signal = True
        try:
            snapshot = operation()
            if snapshot is None or self._restore_callback is None:
                raise RuntimeError("snapshot is unavailable")
            self._restore_callback(snapshot)
        except Exception as error:
            def rollback():
                if old_id is not None:
                    self._controller.move_to_history_entry(old_id)
                if self._restore_callback is None:
                    raise RuntimeError("snapshot restore callback is unavailable")
                self._restore_callback(old_snapshot)
            return self._rollback_restore_failure(
                old_id=old_id, error=error, rollback=rollback,
                message=QCoreApplication.translate(
                    "SelectorMessages",
                    "Не удалось восстановить состояние интервалов",
                ),
            )
        finally:
            self._suppress_source_signal = False
        self.history_changed.emit()
        return HistoryMoveResult.moved(
            self.current_entry_id(),
            refresh_targets=("timeline-selection", "capture"),
        )

    def _current_position(self, entries) -> int:
        current_id = self.current_entry_id()
        return next(
            (
                index
                for index, entry in enumerate(entries)
                if entry.entry_id == current_id
            ),
            0,
        )

    def _on_source_changed(self) -> None:
        if not self._suppress_source_signal:
            self.history_changed.emit()

    @staticmethod
    def _snapshot_summary_text(snapshot) -> HistoryText:
        return _entry_text(
            QT_TRANSLATE_NOOP(
                "HistoryEntry",
                "Выделенных интервалов: {count}",
            ),
            count=len(snapshot.selections),
        )


class SnapshotHistoryAdapter(_RestorableHistoryAdapter):
    """Apply one local snapshot sequence with rollback on restore failure."""

    def __init__(
        self,
        store,
        *,
        restore_callback,
        key: HistoryKey,
        context_label: HistoryText,
        impact_summary: HistoryText | None = None,
        parent=None,
    ) -> None:
        super().__init__(key=key, context_label=context_label, parent=parent)
        self._store = store
        self._disposed = False
        self._restore_callback = restore_callback
        if impact_summary is not None and not isinstance(impact_summary, HistoryText):
            raise TypeError("snapshot impact_summary must be HistoryText")
        self._impact_summary_text = impact_summary
        self._suppress_source_signal = False
        store.history_changed.connect(self._on_store_changed)

    def dispose(self) -> None:
        if self._disposed:
            return
        self._disposed = True
        self._restore_callback = None
        # Parent destruction may already have deleted both native objects,
        # while callers still hold their Python wrappers.
        if isValid(self):
            if isValid(self._store):
                self._store.history_changed.disconnect(self._on_store_changed)
            self.deleteLater()

    def can_move_previous(self) -> bool:
        return not self._restore_failure and bool(self._store.can_undo)

    def can_move_next(self) -> bool:
        return not self._restore_failure and bool(self._store.can_redo)

    def previous_label(self) -> str:
        entries = self._store.entries()
        position = self._current_position(entries)
        return "" if position <= 0 else str(entries[position - 1].label)

    def next_label(self) -> str:
        entries = self._store.entries()
        position = self._current_position(entries)
        return "" if position >= len(entries) - 1 else str(entries[position + 1].label)

    def entries(self) -> tuple[HistoryEntryView, ...]:
        return tuple(
            HistoryEntryView(
                entry_id=entry.entry_id,
                label_text=entry.label_text,
                index=index,
                timestamp=entry.timestamp,
                state_kind=entry.state_kind,
                impact_summary_text=self._impact_summary_text,
            )
            for index, entry in enumerate(self._store.entries())
        )

    def current_entry_id(self) -> str | None:
        return None if self._restore_failure else self._store.current_entry_id()

    def move_previous(self) -> HistoryMoveResult:
        if not self._store.can_undo:
            return self._unavailable(QCoreApplication.translate(
                "SelectorMessages",
                "Предыдущее состояние панели недоступно",
            ))
        return self._move(self._store.undo)

    def move_next(self) -> HistoryMoveResult:
        if not self._store.can_redo:
            return self._unavailable(QCoreApplication.translate(
                "SelectorMessages",
                "Следующее состояние панели недоступно",
            ))
        return self._move(self._store.redo)

    def move_to(self, entry_id: str) -> HistoryMoveResult:
        if entry_id == self.current_entry_id():
            return HistoryMoveResult.noop(entry_id)
        if entry_id not in {entry.entry_id for entry in self._store.entries()}:
            return HistoryMoveResult(
                HistoryMoveStatus.NOT_FOUND,
                restored_entry_id=self.current_entry_id(),
                message=QCoreApplication.translate(
                    "SelectorMessages",
                    "Состояние не принадлежит этой панели",
                ),
            )
        return self._move(lambda: self._store.move_to(entry_id))

    def reset(self, reason: str = "") -> None:
        self._require_restored_state()
        self._store.reset(
            self._store.current_payload(),
            label=(
                HistoryText.translated("HistoryEntry", reason)
                if reason
                else INITIAL_STATE_TEXT
            ),
        )

    def _move(self, operation) -> HistoryMoveResult:
        if self._restore_failure:
            return self._blocked_restore_result()
        old_id = self.current_entry_id()
        old_payload = self._store.current_payload()
        self._suppress_source_signal = True
        try:
            payload = operation()
            if payload is None or self._restore_callback is None:
                raise RuntimeError("snapshot is unavailable")
            self._restore_callback(payload)
        except Exception as error:
            def rollback():
                if old_id is not None:
                    self._store.move_to(old_id)
                if self._restore_callback is None:
                    raise RuntimeError("snapshot restore callback is unavailable")
                self._restore_callback(old_payload)
            return self._rollback_restore_failure(
                old_id=old_id, error=error, rollback=rollback,
                message=QCoreApplication.translate(
                    "SelectorMessages",
                    "Не удалось восстановить состояние панели",
                ),
            )
        finally:
            self._suppress_source_signal = False
        self.history_changed.emit()
        return HistoryMoveResult.moved(self.current_entry_id())

    def _current_position(self, entries) -> int:
        current_id = self.current_entry_id()
        return next(
            (
                index
                for index, entry in enumerate(entries)
                if entry.entry_id == current_id
            ),
            0,
        )

    def _unavailable(self, message: str) -> HistoryMoveResult:
        return HistoryMoveResult(
            HistoryMoveStatus.UNAVAILABLE,
            restored_entry_id=self.current_entry_id(),
            message=message,
        )

    @Slot()
    def _on_store_changed(self) -> None:
        if not self._suppress_source_signal:
            self.history_changed.emit()


class QUndoStackHistoryAdapter(HistoryAdapter):
    """Expose a ``QUndoStack`` as a sequence of restorable states.

    Entry index 0 is the state before the first command.  Entry index N is the
    state after commands ``0..N-1``.  Stable entry ids are retained while a
    command remains in the Qt stack, including across undo/redo navigation.
    """

    def __init__(
        self,
        stack: QUndoStack,
        *,
        key: HistoryKey,
        context_label: HistoryText,
        initial_label: HistoryText = INITIAL_STATE_TEXT,
        parent=None,
    ) -> None:
        # Keep the adapter's C++ lifetime inside the stack's lifetime.  This is
        # particularly important when a panel closes: QUndoStack may emit
        # teardown signals, and a separately destroyed receiver can otherwise
        # leave a dangling Shiboken connection.
        super().__init__(
            key=key,
            context_label=context_label,
            parent=stack if parent is None else parent,
        )
        self._stack = stack
        if not isinstance(initial_label, HistoryText):
            raise TypeError("undo-stack initial_label must be HistoryText")
        self._initial_label_text = initial_label
        self._initial_entry_id = f"initial:{uuid4().hex}"
        self._command_entry_ids: dict[int, str] = {}
        # Qt creates macro commands in C++. Without a retained Python wrapper,
        # successive command() calls may expose the same native command through
        # different Python identities. Keep the exact live wrappers alongside
        # their entry IDs; deleted commands are released on synchronization.
        self._commands: tuple[QUndoCommand, ...] = ()
        self._last_signature: tuple[tuple[int, ...], int, bool] | None = None
        self._suspend_notifications = False

        stack.indexChanged.connect(self._on_stack_changed)
        stack.cleanChanged.connect(self._on_stack_changed)
        stack.canUndoChanged.connect(self._on_stack_changed)
        stack.canRedoChanged.connect(self._on_stack_changed)
        self._synchronize_ids()

    def dispose(self) -> None:
        """Detach from a live stack before replacing a context adapter."""

        for signal in (
            self._stack.indexChanged,
            self._stack.cleanChanged,
            self._stack.canUndoChanged,
            self._stack.canRedoChanged,
        ):
            try:
                signal.disconnect(self._on_stack_changed)
            except (RuntimeError, TypeError):
                pass
        self._suspend_notifications = True
        self.deleteLater()

    @property
    def stack(self) -> QUndoStack:
        return self._stack

    def can_move_previous(self) -> bool:
        return self._stack.canUndo()

    def can_move_next(self) -> bool:
        return self._stack.canRedo()

    def previous_label(self) -> str:
        index = self._stack.index() - 1
        if index < 0:
            return ""
        return _command_label(self._stack.command(index), index + 1)

    def next_label(self) -> str:
        index = self._stack.index()
        if index >= self._stack.count():
            return ""
        return _command_label(self._stack.command(index), index + 1)

    def entries(self) -> tuple[HistoryEntryView, ...]:
        commands = self._synchronize_ids()
        clean_index = self._stack.cleanIndex()
        result = [
            HistoryEntryView(
                entry_id=self._initial_entry_id,
                label_text=self._initial_label_text,
                index=0,
                state_kind="initial",
                is_clean=clean_index == 0,
            )
        ]
        for command_index, command in enumerate(commands):
            result.append(
                HistoryEntryView(
                    entry_id=self._command_entry_ids[id(command)],
                    label_text=_command_entry_text(command, command_index + 1),
                    index=command_index + 1,
                    state_kind="edit",
                    is_clean=clean_index == command_index + 1,
                    authors=_command_authors(command),
                )
            )
        return tuple(result)

    def current_entry_id(self) -> str | None:
        commands = self._synchronize_ids()
        index = self._stack.index()
        if index == 0:
            return self._initial_entry_id
        if index < 0 or index > len(commands):
            return None
        return self._command_entry_ids[id(commands[index - 1])]

    def move_previous(self) -> HistoryMoveResult:
        if not self._stack.canUndo():
            return HistoryMoveResult(
                HistoryMoveStatus.UNAVAILABLE,
                restored_entry_id=self.current_entry_id(),
                message=QCoreApplication.translate(
                    "SelectorMessages",
                    "Предыдущее состояние недоступно",
                ),
            )
        previous_index = self._stack.index()
        self._stack.undo()
        return self._result_after_move(previous_index)

    def move_next(self) -> HistoryMoveResult:
        if not self._stack.canRedo():
            return HistoryMoveResult(
                HistoryMoveStatus.UNAVAILABLE,
                restored_entry_id=self.current_entry_id(),
                message=QCoreApplication.translate(
                    "SelectorMessages",
                    "Следующее состояние недоступно",
                ),
            )
        previous_index = self._stack.index()
        self._stack.redo()
        return self._result_after_move(previous_index)

    def move_to(self, entry_id: str) -> HistoryMoveResult:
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
                    "Состояние не принадлежит активной истории",
                ),
            )
        previous_index = self._stack.index()
        if target.index == previous_index:
            return HistoryMoveResult.noop(target.entry_id)
        self._stack.setIndex(target.index)
        return self._result_after_move(previous_index)

    def reset(self, reason: str = "") -> None:
        del reason
        self._suspend_notifications = True
        try:
            self._stack.clear()
        finally:
            self._suspend_notifications = False
        self._initial_entry_id = f"initial:{uuid4().hex}"
        self._command_entry_ids.clear()
        self._commands = ()
        self._last_signature = self._signature()
        self.history_changed.emit()

    def _result_after_move(self, previous_index: int) -> HistoryMoveResult:
        current_id = self.current_entry_id()
        if self._stack.index() == previous_index:
            return HistoryMoveResult.noop(current_id)
        return HistoryMoveResult.moved(current_id)

    def _synchronize_ids(self) -> tuple[QUndoCommand, ...]:
        commands = tuple(self._stack.command(index) for index in range(self._stack.count()))
        live_ids = {id(command) for command in commands}
        for command_id in live_ids:
            if command_id not in self._command_entry_ids:
                self._command_entry_ids[command_id] = f"command:{uuid4().hex}"
        stale_ids = set(self._command_entry_ids) - live_ids
        for command_id in stale_ids:
            del self._command_entry_ids[command_id]
        self._commands = commands
        return commands

    def _signature(self) -> tuple[tuple[int, ...], int, bool]:
        command_ids = tuple(id(command) for command in self._commands)
        return command_ids, self._stack.index(), self._stack.isClean()

    @Slot(int)
    @Slot(bool)
    def _on_stack_changed(self, *_args) -> None:
        # PySide can deliver a final QUndoStack signal while Python attributes
        # of a stack-owned child are already being cleared during interpreter
        # shutdown.  Treat that teardown notification as suspended work.
        if getattr(self, "_suspend_notifications", True):
            return
        try:
            self._synchronize_ids()
            signature = self._signature()
        except RuntimeError:
            self._suspend_notifications = True
            return
        if signature == self._last_signature:
            return
        self._last_signature = signature
        self.history_changed.emit()
