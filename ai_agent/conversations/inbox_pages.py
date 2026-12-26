"""Fit the serialized inbox, keeping delivery and continuation independent."""

from __future__ import annotations

import json
from typing import Any


def size(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False))


def reference(subject: str, field: str = "text", offset: int = 0) -> dict:
    return {"id": subject, "field": field, "offset": offset}


def text_page(text: str, start: int, budget: int) -> str:
    """Offsets are Python character positions. Quotes and control characters cost more on the wire."""
    end = min(len(text), start + budget)
    if size(text[start:end]) <= budget:
        return text[start:end]
    low, high = start, end
    while high - low > 1:
        mid = (low + high) // 2
        if size(text[start:mid]) <= budget:
            low = mid
        else:
            high = mid
    return text[start:low]


def questions(rows: list[dict], subject: str, budget: int) -> dict:
    """Keep enough space for the first new message, even with many open questions."""
    if size(rows) <= budget:
        return {"questions": rows}
    compact = [{"question_id": row["question_id"], "text_ref": reference(row["question_id"])} for row in rows]
    if size(compact) <= budget:
        return {"questions": compact}
    return {"questions": [], "questions_total": len(rows), "questions_ref": reference(subject, "questions")}


def fit_event(event: dict, cursor: str, budget: int) -> None:
    """Preserve the current words first. Anything deferred has a specific way to retrieve it."""
    if event["event"] != "message":
        ids = event.pop("message_ids", [])
        if ids:
            event.update(message_ids_total=len(ids), message_ids_ref=reference(cursor, "message_ids"))
        return
    subject = event["message_id"]
    for key, fields in (("reply_to", ("message", "question")), ("last_reply", ("text",))):
        context = event.get(key, {})
        for field in fields:
            if field in context:
                context.pop(field)
                context[field + "_ref"] = reference(context["reply_id" if key == "last_reply" else field + "_id"])
    if size(event) <= budget:
        return
    objects = event.pop("objects", [])
    if objects:
        event.update(objects=[], objects_total=len(objects))
    for key in ("tasks", "images"):
        if size(event) > budget and event.get(key):
            event[key + "_total"] = len(event.pop(key))
            event[key + "_ref"] = reference(subject, key)
    if size(event) > budget:
        text = event["text"]
        event.update(text="", text_ref=reference(subject))
        event["text"] = text_page(text, 0, budget - size(event) - 8)
        event["text_ref"]["offset"] = len(event["text"])
    left = budget - size(event)
    for item in objects:
        left -= size(item) + 2
        if left < 0:
            break
        event["objects"].append(item)
