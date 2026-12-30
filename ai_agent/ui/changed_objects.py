"""The objects of the project which an agent has changed: links under its answer and in the journal.

They are kept with the message about the action, because the history of the project ends when it is closed.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import replace
from typing import Any

from PySide6.QtCore import QCoreApplication

from screen_selector.selector.application.canvas_object_inventory import object_item, object_key
from screen_selector.selector.integrations.context_feedback.objects import CANVAS_KINDS
from screen_selector.selector.integrations.context_feedback.snapshot import object_ref
from ui_common.agent_chat.rendering import TranscriptMessage
from ui_common.context_picker.objects import object_owners

KEY = "changed_objects"  # of the metadata of a message and of an event of the journal
MOST = 300    # links of one action
_GONE, _OTHERS = "gone", "others"
CHANGED = "changed"  # instead of the number which an object of a message has


def changed_objects(window, subjects: Iterable) -> list[dict[str, Any]]:
    """``{"kind", "label", "target"}`` of what the history has recorded, as it is after the action."""
    canvas = getattr(window, "canvas_controller", None)
    if canvas is None:
        return []
    named = ((subject.kind, subject.subject_id) for subject in subjects if subject.kind in CANVAS_KINDS)
    known = [(kind, identity, object_item(canvas, kind, identity)) for kind, identity in named]
    present = [(kind, object_key(kind, item)) for kind, _identity, item in known if item is not None]
    try:
        targets = [object_ref(canvas, *key) for key in present[:MOST]]
    except ValueError:  # the project has no identity yet: nothing could be found by a link later
        return []
    rows = [{"kind": facts.kind, "label": facts.label, "target": target.to_dict()}
            for target, (_state, facts) in zip(targets, object_owners().read(targets)) if facts is not None]
    rows += [{"kind": _GONE, "id": f"{kind} {identity}"} for kind, identity, item in known if item is None]
    if left := len(present) - len(targets):
        rows.append({"kind": _OTHERS, "count": left})
    return rows


def changed_link(rows: Iterable[Mapping[str, Any]]) -> dict[str, Any] | None:
    """One more object of a message for ``open_link``: everything changed, each object once, as it was named last."""
    distinct, others = {}, 0
    for row in rows:
        if row["kind"] == _OTHERS:
            others += row["count"]
        else:
            distinct[row["target"]["key"] if "target" in row else row["id"]] = row
    if not distinct:
        return None
    members = [row for row in distinct.values() if "target" in row]
    if len(members) == len(distinct) == 1 and not others:
        return {**members[0], "number": CHANGED,
                "label": _changed().format(objects=members[0]["label"])}
    counts = Counter(row["kind"] for row in distinct.values())
    words = {
        "frame": QCoreApplication.translate("ChangedObjects", "рамок — {count}"),
        "area": QCoreApplication.translate("ChangedObjects", "областей — {count}"),
        "feature": QCoreApplication.translate("ChangedObjects", "признаков — {count}"),
        "relation": QCoreApplication.translate("ChangedObjects", "связей — {count}"),
        "group": QCoreApplication.translate("ChangedObjects", "групп — {count}"),
        _GONE: QCoreApplication.translate("ChangedObjects", "удалено — {count}"),
    }
    said = [text.format(count=counts[kind]) for kind, text in words.items() if counts[kind]]
    if others:
        said.append(QCoreApplication.translate("ChangedObjects", "ещё {count}").format(count=others))
    return {"number": CHANGED, "label": _changed().format(objects=", ".join(said)),
            "members": members}


class ChangedObjects:
    """Of the messages of one transcript: an answer speaks for the steps which fold under it."""

    def __init__(self, metadata: Callable[[str], Mapping[str, Any]]) -> None:
        self._metadata = metadata  # of a saved message by its id
        self._links: dict[str, dict[str, Any]] = {}

    def of(self, message_id: str) -> tuple[Mapping[str, Any], ...]:
        link = self._links.get(message_id)
        return (link,) if link is not None else ()

    def shown(self, messages: Sequence[TranscriptMessage]) -> list[TranscriptMessage]:
        self._links.clear()
        return [self._with_link(message) for message in messages]

    def _with_link(self, message: TranscriptMessage) -> TranscriptMessage:
        if message.role != "assistant":
            return message
        link = changed_link(row for key in (*(step.id for step in message.activity), message.id)
                            for row in self._metadata(key).get(KEY, ()))
        if link is None:
            return message
        self._links[message.id] = link
        return replace(message, objects=(*message.objects, (link["label"], f"object:{CHANGED}")))


def _changed() -> str:
    return QCoreApplication.translate("ChangedObjects", "Изменено: {objects}")


__all__ = ["CHANGED", "KEY", "ChangedObjects", "changed_link", "changed_objects"]
