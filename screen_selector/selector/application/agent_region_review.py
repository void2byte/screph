"""Frames, features and processing which an agent has made or changed and a person has not looked at yet.

The mark lies in the project with the object, so that the review goes on another day.
It forbids nothing: an unreviewed object works like any other.

The gateway of project changes sets the marks (``note_changes``) inside the same step of the history: what an
agent changes begins to wait, and a person who corrects a waiting object by hand has looked at it.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from screen_selector.capture.domain.temporal_identity import TimelineMappingService
from screph_process.messages import QT_TRANSLATE_NOOP

from .authoring.frame_scope import parse_source_frame_ref
from .change_author import AuthorKind, ChangeAuthor

WAITING, CONFIRMED = "candidate", "approved"
CHANGE = "agent_change"  # {"review_state", "parts", "author"}; it goes away when a person has looked
_MARKS = ("agent_region", "cv_result_region", CHANGE)
# What an agent has changed in an object.
CREATED, GEOMETRY, TEXT, CONTENT, PROCESSING = "created", "geometry", "text", "content", "processing"
_RECIPE = ("mode", "ui_mode", "cv_mode", "params", "pipeline", "graph", "full_image")


def _marks(item) -> dict[str, Mapping]:
    properties = getattr(item, "properties", None)
    if not isinstance(properties, Mapping):
        return {}
    return {key: properties[key] for key in _MARKS if isinstance(properties.get(key), Mapping)}


def awaits_review(item) -> bool:
    return any(mark.get("review_state") == WAITING for mark in _marks(item).values())


def set_review_state(items: Iterable, state: str) -> None:
    """Inside a change of the project; objects of which no agent knows stay as they are."""
    for item in items:
        for key, mark in _marks(item).items():
            if key == CHANGE and state == CONFIRMED:
                del item.properties[key]
            else:
                item.properties[key] = {**mark, "review_state": state}


def changed_parts(item) -> tuple[str, ...]:
    """What waits in the object, for the words of the review."""
    marks = {key: mark for key, mark in _marks(item).items() if mark.get("review_state") == WAITING}
    parts = marks.pop(CHANGE, {}).get("parts", ())
    return tuple(dict.fromkeys((*((CREATED,) if marks else ()), *parts)))


def change_author(item) -> str:
    return str(_marks(item).get(CHANGE, {}).get("author", ""))


def _content(kind: str, item) -> dict[str, Any]:
    """What a person looks at. Results, files, revisions and the owner of a feature are not a reason to."""
    properties = item.properties if isinstance(getattr(item, "properties", None), Mapping) else {}
    if kind == "feature":
        return {GEOMETRY: (item.geometry and (item.geometry.type, item.geometry.bbox, item.geometry.points),
                           item.point and (item.point.x, item.point.y),
                           item.target_point and (item.target_point.x, item.target_point.y)),
                TEXT: (item.name, item.description_human),
                CONTENT: (item.kind, item.color, item.pattern, item.grid)}
    binding = properties.get("cv_compute_binding")
    return {GEOMETRY: (item.x1, item.y1, item.x2, item.y2, getattr(item, "geometry_type", "rect") or "rect",
                       getattr(item, "geometry_data", None)),
            TEXT: (item.name, item.description_human),
            PROCESSING: binding and tuple(binding.get(key) for key in _RECIPE)}


def note_changes(author: ChangeAuthor, kind: str, before: Mapping[str, Any], now: Mapping[str, Any],
                 *, moved_along: Iterable[str] = ()) -> frozenset[str]:
    """Inside a change of the project. ``before`` holds the former states of the objects, none for a new one.

    Gives the objects whose place has changed. ``moved_along``: such frames; their features have only followed.
    """
    moved_along, moved = frozenset(moved_along), set()
    if author.kind is AuthorKind.PROGRAM:
        return frozenset()
    for key, item in now.items():
        known = before.get(key)
        if known is None:
            if author.kind is AuthorKind.AGENT:
                _wait(item, (CREATED,), author)
            continue
        if author.kind is AuthorKind.PERSON and not awaits_review(item):
            continue
        former, current = _content(kind, known), _content(kind, item)
        parts = [part for part in current if current[part] != former[part]]
        if GEOMETRY in parts:
            moved.add(key)
            if kind == "feature" and item.owner_element_id in moved_along:
                parts.remove(GEOMETRY)
        if not parts:
            continue
        if author.kind is AuthorKind.AGENT:
            _wait(item, parts, author)
        else:
            _look(item, parts)
    return frozenset(moved)


def _wait(item, parts: Iterable[str], author: ChangeAuthor) -> None:
    known = _marks(item).get(CHANGE, {}).get("parts", ())
    item.properties[CHANGE] = {"review_state": WAITING, "parts": list(dict.fromkeys((*known, *parts))),
                               "author": author.name}


def _look(item, parts: list[str]) -> None:
    """The person has corrected the object. Its processing is looked at apart from the rest of it."""
    mark = _marks(item).get(CHANGE, {})
    if parts == [PROCESSING]:
        left = [part for part in mark.get("parts", ()) if part != PROCESSING]
    else:
        left = [part for part in mark.get("parts", ()) if part == PROCESSING and part not in parts]
        set_review_state((item,), CONFIRMED)
    if left:
        item.properties[CHANGE] = {**mark, "parts": left}
    else:
        item.properties.pop(CHANGE, None)


@dataclass(frozen=True)
class WaitingRegion:
    id: str
    image: str  # equal for the objects of one picture
    kind: str = "element"

    @property
    def key(self) -> tuple[str, str]:
        return self.kind, self.id


def waiting_regions(elements: Mapping, mapping: TimelineMappingService | None,
                    features: Mapping | None = None) -> tuple[WaitingRegion, ...]:
    """In the order of the timeline; on one picture the least certain first, then as one reads."""
    found, placed = [], {}
    for kind, key, item in (*(("element", *row) for row in elements.items()),
                            *(("feature", *row) for row in (features or {}).items())):
        if not awaits_review(item):
            continue
        token = str(item.properties.get("geometry_source_frame_ref") or "")
        image = token or str(item.properties.get("geometry_source_sha256") or "")
        if image not in placed:
            ref = parse_source_frame_ref(token)
            placements = mapping.project_source_ref(ref) if mapping is not None and ref is not None else ()
            placed[image] = min((placement.timeline_frame_index for placement in placements), default=float("inf"))
        certainty = item.ocr_confidence if "cv_result_region" in item.properties else None
        x, y = (item.x1, item.y1) if kind == "element" else _corner(item)
        found.append((placed[image], image, 1. if certainty is None else float(certainty), y, x, kind, str(key)))
    return tuple(WaitingRegion(row[-1], row[1], row[-2]) for row in sorted(found))


def _corner(feature) -> tuple[int, int]:
    place = feature.geometry or feature.point
    return (place.x, place.y) if place is not None else (0, 0)


def confirm_regions(canvas, keys: Iterable[tuple[str, str]]) -> bool:
    """One step of the project history. ``keys``: those of ``WaitingRegion``."""
    caches = {"element": canvas.elements_cache, "feature": canvas.features_cache}
    items = {(kind, key): caches[kind][key] for kind, key in keys
             if key in caches[kind] and awaits_review(caches[kind][key])}
    if not items:
        return False

    def confirm():
        set_review_state(items.values(), CONFIRMED)
        canvas.update_view()
        canvas.elements_changed_signal.emit()
        canvas.data_manager.trigger_auto_save()
        return True

    gateway = canvas._project_mutation_gateway()
    if gateway is None:
        return confirm()
    elements, features = ([key for kind, key in items if kind == wanted] for wanted in ("element", "feature"))
    return bool(gateway.run_frame_mutation(confirm, element_ids=elements, feature_ids=features, label=QT_TRANSLATE_NOOP(
        "HistoryEntry", "Отметить правки агента проверенными")))


__all__ = ["CHANGE", "CONFIRMED", "CONTENT", "CREATED", "GEOMETRY", "PROCESSING", "TEXT", "WAITING", "WaitingRegion",
           "awaits_review", "change_author", "changed_parts", "confirm_regions", "note_changes", "set_review_state",
           "waiting_regions"]
