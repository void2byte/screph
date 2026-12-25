"""Cancellation context for Qt-free project preparation and child processes."""

from contextvars import ContextVar
from threading import Event


cancel_token: ContextVar[Event | None] = ContextVar(
    "project_preparation_cancel", default=None
)


class ProjectJobCancelled(RuntimeError):
    pass


def check_cancelled() -> None:
    token = cancel_token.get()
    if token is not None and token.is_set():
        raise ProjectJobCancelled(
            "Project preparation cancelled; saved project data retained"
        )
