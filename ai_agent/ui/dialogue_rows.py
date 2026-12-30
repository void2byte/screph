"""One list from the agents who are here now and the history of the project: a dialogue has one row in it.

Nothing is read here. ``AgentRoster.rows`` say what the agents do, ``conversations.history`` which dialogues exist.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import datetime

from .agent_roster import SCREPH, WAITS, WORKS, AgentRow, dialogue_key
from .message_captions import day_or_time

EARLIER, PICTURES, ARCHIVE, FOUND = "earlier", "pictures", "archive", "found"
FOLDABLE = (PICTURES, ARCHIVE)
CLOSED_ACCESS = "access"


def history_rows(history: Sequence[Mapping], *, found: bool = False, general: bool = True) -> tuple[AgentRow, ...]:
    """``history``: rows of ``conversations.history.history_row``.

    ``found`` puts them in one group for a search. A window which is not ``general`` has one subject,
    so its dialogues about pictures are not a group apart.
    """
    return tuple(_history_row(row, found, general) for row in history)


def _history_row(row: Mapping, found: bool, general: bool) -> AgentRow:
    changed, title, session = str(row.get("changed") or ""), str(row["title"]), str(row["id"])
    group = (FOUND if found else ARCHIVE if row.get("archived") else
             PICTURES if general and row.get("category") == "image_processing" else EARLIER)
    when = day_or_time(datetime.fromisoformat(changed)) if changed else ""
    return AgentRow(
        dialogue_key(session, "" if row.get("archived") else row.get("conversation_id", "")), group, row["agent"],
        f"{row['agent']} · {title}", "\n".join(filter(None, (when, row.get("excerpt")))),
        str(row.get("subtitle") or ""), subject=title, open=lambda window: window.conversations.open(session))


def merged(live: Sequence[AgentRow], history: Sequence[AgentRow]) -> tuple[AgentRow, ...]:
    """Those who wait and work, then the dialogues by the time of the last message, whoever leads them."""
    families: list[list[AgentRow]] = []
    for row in live:
        if row.parent and families:
            families[-1].append(row)
        else:
            families.append([row])
    now = [family for family in families if family[0].group in (WAITS, WORKS)]
    busy = {family[0].key for family in now}
    known = {row.key for row in history}
    quiet = {family[0].key: family for family in families if family[0].key not in busy | {SCREPH}}
    if not any(row.key.startswith("agent:") for row in history):
        quiet.pop(CLOSED_ACCESS, None)  # nobody has connected an agent here
    earlier = [family for key, family in quiet.items() if key not in known]  # nothing has been written to them yet
    earlier += [quiet.get(row.key, [row]) for row in history if row.key not in busy]
    rest = [replace(row, group=place) for family, place in (
        (family, _place(family[0])) for family in earlier) for row in family]
    order = (EARLIER, PICTURES, ARCHIVE)
    return (*(row for family in now for row in family), *sorted(rest, key=lambda row: order.index(row.group)))


def _place(row: AgentRow) -> str:
    return row.group if row.group in FOLDABLE else EARLIER


__all__ = ["ARCHIVE", "CLOSED_ACCESS", "EARLIER", "FOLDABLE", "FOUND", "PICTURES", "history_rows", "merged"]
