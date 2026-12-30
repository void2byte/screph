"""Who is changing the project now: for its history, for the journal of agents and for the review of their work.

The owner of an action opens ``changing_as`` around it, and the history service stamps every command recorded
meanwhile. Work which ends later remembers ``author_of_run`` when it begins and opens ``changing_as`` again to
publish its result, otherwise the change would be ascribed to the person.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING

from screph_process.messages import translate

if TYPE_CHECKING:
    from .undo.project_command import SubjectRef


class AuthorKind(str, Enum):
    PERSON = "person"
    AGENT = "agent"
    PROGRAM = "program"  # a calculation which has begun by itself


@dataclass(frozen=True, slots=True)
class ChangeAuthor:
    kind: AuthorKind
    name: str = ""  # of the agent, as people know it

    @property
    def title(self) -> str:
        if self.kind is AuthorKind.PERSON:
            return translate("ChangeAuthor", "вы")
        if self.kind is AuthorKind.PROGRAM:
            return translate("ChangeAuthor", "автоматически")
        return self.name or translate("ChangeAuthor", "агент")


PERSON = ChangeAuthor(AuthorKind.PERSON)
PROGRAM = ChangeAuthor(AuthorKind.PROGRAM)


def screph_agent() -> ChangeAuthor:
    """The agent of Screph itself, which has no name of its own."""
    return ChangeAuthor(AuthorKind.AGENT, translate("AgentMessages", "Агент Screph"))


@dataclass(slots=True)
class ChangeRecord:
    """What the history has recorded while ``changing_as`` was open."""

    author: ChangeAuthor
    _subjects: dict[SubjectRef, None] = field(default_factory=dict)

    @property
    def subjects(self) -> tuple[SubjectRef, ...]:
        return tuple(self._subjects)

    def add(self, subjects: Iterable[SubjectRef]) -> None:
        self._subjects.update(dict.fromkeys(subjects))


_current: ContextVar[ChangeRecord | None] = ContextVar("screph_change_record", default=None)


@contextmanager
def changing_as(author: ChangeAuthor) -> Iterator[ChangeRecord]:
    record = ChangeRecord(author)
    token = _current.set(record)
    try:
        yield record
    finally:
        _current.reset(token)


def current_author() -> ChangeAuthor:
    record = _current.get()
    return PERSON if record is None else record.author


def note_change(subjects: Iterable[SubjectRef]) -> None:
    """The history service: a command has been recorded."""
    if (record := _current.get()) is not None:
        record.add(subjects)


def author_of_run(initiator: str) -> ChangeAuthor:
    """For a background run at its beginning. ``initiator``: "user", "agent" or "automatic", see ``CVApplyRequest``."""
    author = current_author()
    if author != PERSON:
        return author
    return {"agent": ChangeAuthor(AuthorKind.AGENT), "automatic": PROGRAM}.get(initiator, PERSON)


__all__ = ["AuthorKind", "ChangeAuthor", "ChangeRecord", "PERSON", "PROGRAM", "author_of_run", "changing_as",
           "current_author", "note_change", "screph_agent"]
