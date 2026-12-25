"""Freeze a bounded owner read without retaining a live domain object in JSON."""

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable
from uuid import uuid4

from PySide6.QtCore import QRect

from .candidates import alive
from .contracts import Observation, Rect, TargetRef
from .providers import OwnerCandidate


@dataclass(frozen=True)
class OwnerRead:
    target: TargetRef
    label: str
    properties_json: str
    rect: QRect
    token: object


def global_rect(widget):
    if not alive(widget) or not widget.isVisible():
        raise ValueError("The owner surface is unavailable")
    rect = widget.visibleRegion().boundingRect()
    if rect.isEmpty():
        raise ValueError("The owner surface is not visible")
    return QRect(widget.mapToGlobal(rect.topLeft()), rect.size())


def owner_candidate(surface_id: str, presentation: str, reader: Callable[[], OwnerRead]):
    initial = reader()

    def capture():
        current = reader()
        if (current.target != initial.target or current.token != initial.token
                or current.properties_json != initial.properties_json):
            raise ValueError("The selected owner context has changed")
        rect = current.rect
        return Observation(uuid4().hex, current.target, surface_id,
                           datetime.now(timezone.utc).isoformat(), current.label,
                           Rect(rect.x(), rect.y(), rect.width(), rect.height()),
                           current.properties_json, level="domain")

    return OwnerCandidate(f"{surface_id}:{presentation}:{initial.target.key}", surface_id,
                          initial.label, initial.rect, initial.target, capture)
