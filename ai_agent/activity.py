"""Whether the agent is acting now, for owners that attribute what appears on screen.

``AgentActionRouter.apply`` runs every agent action that can change the project or the
screen inside :func:`agent_acting`; an action that only reads leaves no mark. A frame
the agent asked for may reach Canvas after the action returned (frames are prepared
asynchronously), so :func:`is_agent_acting` stays true for ``AFTERGLOW`` seconds after.
A user action inside that window is attributed to the agent too; it is an ordering hint
(the Canvas image history, stacks on the project map), never a permission.
"""

from __future__ import annotations

from contextlib import contextmanager
from time import monotonic

AFTERGLOW = 3.0   # s
_depth = 0
_last_end = float("-inf")


@contextmanager
def agent_acting():
    """Mark the duration of one agent action (nesting allowed; GUI thread)."""
    global _depth, _last_end
    _depth += 1
    try:
        yield
    finally:
        _depth -= 1
        _last_end = monotonic()


def agent_action_running() -> bool:
    """Exactly now, without the afterglow: for edits applied inside the action itself."""
    return _depth > 0


def is_agent_acting(now: float | None = None) -> bool:
    if _depth > 0:
        return True
    return (monotonic() if now is None else now) - _last_end < AFTERGLOW
