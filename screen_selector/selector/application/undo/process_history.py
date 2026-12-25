"""Adapters for immutable checkpoints produced by asynchronous processes."""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication, QT_TRANSLATE_NOOP

from screen_selector.selector.application.undo.history_contracts import (
    HistoryAdapter,
    HistoryEntryView,
    HistoryKey,
    HistoryMoveResult,
    HistoryMoveStatus,
    HistoryText,
)


class ActionCvCheckpointHistoryAdapter(HistoryAdapter):
    """Navigate completed Action CV checkpoints without mutating the project.

    The review panel owns durable run artifacts and the current action cursor.
    This adapter deliberately does not expose accept/reject or retry as undoable
    operations: those are separate review/project boundaries.  It only maps the
    immutable completed action list to the shared previous/next/jump contract.
    """

    _COMPLETED_STATUSES = frozenset(
        {
            "needs_review",
            "accepted",
            "exported",
            "failed_final",
            "failed_retryable",
            "blocked_privacy",
            "blocked_llm",
        }
    )

    def __init__(
        self,
        panel,
        *,
        key: HistoryKey,
        context_label: HistoryText,
        parent=None,
    ) -> None:
        super().__init__(key=key, context_label=context_label, parent=parent)
        self._panel = panel
        signal = getattr(panel, "local_history_changed", None)
        if signal is not None:
            signal.connect(self._on_source_changed)

    def dispose(self) -> None:
        signal = getattr(self._panel, "local_history_changed", None)
        if signal is not None:
            try:
                signal.disconnect(self._on_source_changed)
            except (RuntimeError, TypeError):
                pass
        self._panel = None
        self.deleteLater()

    def _items(self) -> tuple[object, ...]:
        panel = self._panel
        session = getattr(panel, "_session_status", None)
        items = tuple(getattr(session, "items", ()) or ()) if session is not None else ()
        return tuple(
            item
            for item in items
            if str(getattr(item, "status", "") or "") in self._COMPLETED_STATUSES
        )

    @staticmethod
    def _item_id(item: object) -> str:
        return str(getattr(item, "action_id", "") or "")

    @staticmethod
    def _item_label(item: object) -> str:
        action_id = str(getattr(item, "action_id", "") or "")
        label = str(getattr(item, "label", "") or "")
        return f"{action_id} · {label}" if label else action_id

    def entries(self) -> tuple[HistoryEntryView, ...]:
        return tuple(
            HistoryEntryView(
                entry_id=self._item_id(item),
                label_text=HistoryText.literal(self._item_label(item)),
                index=index,
                state_kind="checkpoint",
                impact_summary_text=HistoryText.translated(
                    "HistoryEntry",
                    QT_TRANSLATE_NOOP(
                        "HistoryEntry",
                        "Завершённый checkpoint Action CV",
                    ),
                ),
                is_clean=False,
            )
            for index, item in enumerate(self._items())
            if self._item_id(item)
        )

    def current_entry_id(self) -> str | None:
        selected = str(getattr(self._panel, "selected_action_id", lambda: "")() or "")
        return selected if selected in {entry.entry_id for entry in self.entries()} else None

    def can_move_previous(self) -> bool:
        position = self._position()
        return position > 0

    def can_move_next(self) -> bool:
        position = self._position()
        return 0 <= position < len(self.entries()) - 1

    def previous_label(self) -> str:
        entries = self.entries()
        position = self._position()
        return entries[position - 1].label if position > 0 else ""

    def next_label(self) -> str:
        entries = self.entries()
        position = self._position()
        return entries[position + 1].label if 0 <= position < len(entries) - 1 else ""

    def move_previous(self) -> HistoryMoveResult:
        entries = self.entries()
        position = self._position()
        if position <= 0:
            return self._unavailable(QCoreApplication.translate(
                "SelectorMessages",
                "Предыдущий checkpoint Action CV недоступен",
            ))
        return self.move_to(entries[position - 1].entry_id)

    def move_next(self) -> HistoryMoveResult:
        entries = self.entries()
        position = self._position()
        if position < 0 or position + 1 >= len(entries):
            return self._unavailable(QCoreApplication.translate(
                "SelectorMessages",
                "Следующий checkpoint Action CV недоступен",
            ))
        return self.move_to(entries[position + 1].entry_id)

    def move_to(self, entry_id: str) -> HistoryMoveResult:
        normalized = str(entry_id or "")
        if normalized == self.current_entry_id():
            return HistoryMoveResult.noop(normalized)
        if normalized not in {entry.entry_id for entry in self.entries()}:
            return HistoryMoveResult(
                HistoryMoveStatus.NOT_FOUND,
                restored_entry_id=self.current_entry_id(),
                message=QCoreApplication.translate(
                    "SelectorMessages",
                    "Checkpoint Action CV больше не принадлежит текущей сессии",
                ),
            )
        selector = getattr(self._panel, "select_action", None)
        if not callable(selector) or not selector(normalized):
            return HistoryMoveResult(
                HistoryMoveStatus.STALE,
                restored_entry_id=self.current_entry_id(),
                stale_reason="checkpoint_action_unavailable",
                message=QCoreApplication.translate(
                    "SelectorMessages",
                    "Checkpoint Action CV недоступен в текущей проекции панели",
                ),
            )
        self.history_changed.emit()
        return HistoryMoveResult.moved(normalized, refresh_targets=("action-cv-review",))

    def reset(self, reason: str = "") -> None:
        del reason
        reload_panel = getattr(self._panel, "reload", None)
        if callable(reload_panel):
            reload_panel()

    def notify_source_changed(self) -> None:
        self.history_changed.emit()

    def _position(self) -> int:
        current = self.current_entry_id()
        return next(
            (index for index, entry in enumerate(self.entries()) if entry.entry_id == current),
            -1,
        )

    def _on_source_changed(self, *_args) -> None:
        self.history_changed.emit()

    def _unavailable(self, message: str) -> HistoryMoveResult:
        return HistoryMoveResult(
            HistoryMoveStatus.UNAVAILABLE,
            restored_entry_id=self.current_entry_id(),
            message=message,
        )
