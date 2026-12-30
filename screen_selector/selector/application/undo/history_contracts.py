"""Contracts shared by project and panel-local history implementations.

The selector has several independent history engines.  This module deliberately
describes navigation rather than storage, so a Qt undo stack, a CV snapshot
sequence, and a timeline controller can all be routed through the same UI.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Sequence

from PySide6.QtCore import QCoreApplication, QObject, QT_TRANSLATE_NOOP, Signal

from screen_selector.selector.application.change_author import ChangeAuthor


def _translate_history_source(context: str, source: str) -> str:
    if context == "HistoryContext":
        return QCoreApplication.translate("HistoryContext", source)
    if context == "HistoryEntry":
        return QCoreApplication.translate("HistoryEntry", source)
    if context == "HistoryStaleReason":
        return QCoreApplication.translate("HistoryStaleReason", source)
    if context == "MainWindow":
        return QCoreApplication.translate("MainWindow", source)
    if context == "PresentationProcessingHistory":
        return QCoreApplication.translate("PresentationProcessingHistory", source)
    raise ValueError(f"unsupported history translation context: {context}")


@dataclass(frozen=True, slots=True)
class HistoryText:
    """A history UI string that is translated only when it is displayed."""

    context: str
    source: str
    arguments: tuple[tuple[str, object], ...] = ()
    translatable: bool = True

    def __post_init__(self) -> None:
        if self.translatable and not self.context.strip():
            raise ValueError("translatable history text requires a Qt context")
        if not self.source:
            raise ValueError("history text source must not be empty")

    def render(self) -> str:
        if not self.translatable:
            template = self.source
        else:
            template = _translate_history_source(self.context, self.source)
        if not self.arguments:
            return template
        values = {
            key: value.render() if isinstance(value, HistoryText) else value
            for key, value in self.arguments
        }
        return template.format(**values)

    @classmethod
    def translated(
        cls,
        context: str,
        source: str,
        **arguments: object,
    ) -> "HistoryText":
        return cls(
            context=str(context),
            source=str(source),
            arguments=tuple(arguments.items()),
        )

    @classmethod
    def literal(cls, value: object) -> "HistoryText":
        return cls(context="", source=str(value), translatable=False)


INITIAL_STATE_TEXT = HistoryText.translated(
    "HistoryEntry",
    QT_TRANSLATE_NOOP("HistoryEntry", "Начальное состояние"),
)
CHANGE_TEXT = HistoryText.translated(
    "HistoryEntry",
    QT_TRANSLATE_NOOP("HistoryEntry", "Изменение"),
)
PROJECT_CONTEXT_TEXT = HistoryText.translated(
    "HistoryContext",
    QT_TRANSLATE_NOOP("HistoryContext", "Проект"),
)

_STALE_REASON_TEXTS = {
    "context_changed": HistoryText.translated(
        "HistoryStaleReason",
        QT_TRANSLATE_NOOP("HistoryStaleReason", "Контекст истории изменён"),
    ),
    "checkpoint_action_unavailable": HistoryText.translated(
        "HistoryStaleReason",
        QT_TRANSLATE_NOOP(
            "HistoryStaleReason",
            "Checkpoint Action CV недоступен",
        ),
    ),
}


def history_stale_reason_text(code: str) -> str:
    normalized = str(code or "").strip()
    if not normalized:
        return ""
    try:
        return _STALE_REASON_TEXTS[normalized].render()
    except KeyError as error:
        raise ValueError(f"unknown history stale-reason code: {normalized}") from error


class HistoryScope(str, Enum):
    """Whether a history mutates the saved project or an ephemeral panel."""

    PROJECT = "project"
    LOCAL = "local"


@dataclass(frozen=True, slots=True)
class HistoryKey:
    """Stable identity of one independently navigable history sequence."""

    owner_kind: str
    owner_instance_id: str
    project_generation: int
    context_fingerprint: str = ""
    scope: HistoryScope = HistoryScope.LOCAL

    def __post_init__(self) -> None:
        if not self.owner_kind.strip():
            raise ValueError("owner_kind must not be empty")
        if not self.owner_instance_id.strip():
            raise ValueError("owner_instance_id must not be empty")
        if self.project_generation < 0:
            raise ValueError("project_generation must be non-negative")


# The plan and external callers use both names.  Keeping an alias avoids two
# subtly incompatible key types.
LocalHistoryKey = HistoryKey


@dataclass(frozen=True, slots=True)
class HistoryEntryView:
    """Read-only item displayed by a history navigator."""

    entry_id: str
    label_text: HistoryText
    index: int
    timestamp: datetime | None = None
    state_kind: str = "edit"
    stale_reason_code: str = ""
    impact_summary_text: HistoryText | None = None
    is_clean: bool = False
    authors: tuple[ChangeAuthor, ...] = ()  # of a project command; several for a group

    def __post_init__(self) -> None:
        if not isinstance(self.label_text, HistoryText):
            raise TypeError("history entry label_text must be HistoryText")
        if self.impact_summary_text is not None and not isinstance(
            self.impact_summary_text,
            HistoryText,
        ):
            raise TypeError("history entry impact_summary_text must be HistoryText")
        if (
            self.stale_reason_code
            and self.stale_reason_code not in _STALE_REASON_TEXTS
        ):
            raise ValueError(
                f"unknown history stale-reason code: {self.stale_reason_code}"
            )

    @property
    def label(self) -> str:
        return self.label_text.render()

    @property
    def stale_reason(self) -> str:
        return history_stale_reason_text(self.stale_reason_code)

    @property
    def impact_summary(self) -> str:
        text = self.impact_summary_text
        return "" if text is None else text.render()


class HistoryMoveStatus(str, Enum):
    MOVED = "moved"
    NOOP = "noop"
    UNAVAILABLE = "unavailable"
    NOT_FOUND = "not_found"
    STALE = "stale"
    CONFLICT = "conflict"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class HistoryMoveResult:
    """Result of an atomic history navigation request."""

    status: HistoryMoveStatus
    restored_entry_id: str | None = None
    message: str = ""
    stale_reason: str = ""
    refresh_targets: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return self.status in {
            HistoryMoveStatus.MOVED,
            HistoryMoveStatus.NOOP,
        }

    @property
    def changed(self) -> bool:
        return self.status is HistoryMoveStatus.MOVED

    @classmethod
    def moved(
        cls,
        entry_id: str | None,
        *,
        refresh_targets: Sequence[str] = (),
    ) -> "HistoryMoveResult":
        return cls(
            HistoryMoveStatus.MOVED,
            restored_entry_id=entry_id,
            refresh_targets=tuple(refresh_targets),
        )

    @classmethod
    def noop(cls, entry_id: str | None) -> "HistoryMoveResult":
        return cls(HistoryMoveStatus.NOOP, restored_entry_id=entry_id)


class HistoryAdapter(QObject):
    """QObject base contract for one independently navigable history.

    Subclasses must emit ``history_changed`` once after an externally visible
    sequence/index change.  They must not mark a project dirty unless their key
    has project scope.
    """

    history_changed = Signal()

    def __init__(
        self,
        *,
        key: HistoryKey,
        context_label: HistoryText,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        if not isinstance(context_label, HistoryText):
            raise TypeError("history adapter context_label must be HistoryText")
        self._key = key
        self._context_label_text = context_label

    @property
    def key(self) -> HistoryKey:
        return self._key

    @property
    def context_label(self) -> str:
        return self._context_label_text.render()

    @property
    def context_label_text(self) -> HistoryText:
        return self._context_label_text

    def can_move_previous(self) -> bool:
        raise NotImplementedError

    def can_move_next(self) -> bool:
        raise NotImplementedError

    def previous_label(self) -> str:
        return ""

    def next_label(self) -> str:
        return ""

    def entries(self) -> Sequence[HistoryEntryView]:
        raise NotImplementedError

    def current_entry_id(self) -> str | None:
        raise NotImplementedError

    def move_previous(self) -> HistoryMoveResult:
        raise NotImplementedError

    def move_next(self) -> HistoryMoveResult:
        raise NotImplementedError

    def move_to(self, entry_id: str) -> HistoryMoveResult:
        raise NotImplementedError

    def reset(self, reason: str = "") -> None:
        raise NotImplementedError

