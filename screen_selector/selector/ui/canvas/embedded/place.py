"""What a small Canvas shows: frames of the project and where to look on them."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace

from screen_selector.selector.application.authoring.availability import frame_geometry
from screen_selector.selector.application.canvas_object_inventory import object_item

Box = tuple[float, float, float, float]
_ROOM, _SMALLEST_ROOM = .6, 48  # around what is shown, of its longer side and in pixels


@dataclass(frozen=True)
class CanvasPlace:
    """One frame. Objects are kept by their keys: their geometry is read when the frame is shown."""

    frame: str = ""      # the address on the source, asset@revision:ordinal
    digest: str = ""     # of an image which the timeline does not have
    objects: tuple[tuple[str, str], ...] = ()  # (kind, id)
    boxes: tuple[Box, ...] = ()
    before: tuple[tuple[tuple[float, float], ...], ...] = ()  # outlines of an offered change
    after: tuple[tuple[tuple[float, float], ...], ...] = ()

    @property
    def key(self) -> str:
        return self.frame or self.digest


def frame_address(reference) -> str:
    return f"{reference.asset_id}@{reference.asset_revision_id}:{reference.source_frame_ordinal}"


def place_of(item) -> tuple[str, str]:
    """The frame and the image an object was drawn on."""
    properties = getattr(item, "properties", None) or {}
    return (str(properties.get("geometry_source_frame_ref") or ""),
            str(properties.get("geometry_source_revision") or properties.get("geometry_source_sha256") or "")
            .removeprefix("sha256:"))


def places_of_objects(canvas, objects) -> tuple[CanvasPlace, ...]:
    """The frames of the objects in the order they are named; objects without a picture are left out."""
    found = []
    for kind, identity in objects:
        item = object_item(canvas, kind, identity) if kind in ("element", "feature") else None
        if item is not None:
            frame, digest = place_of(item)
            if frame or digest:
                found.append(CanvasPlace(frame, "" if frame else digest, ((kind, identity),)))
    return one_per_frame(found)


def one_per_frame(places: Iterable[CanvasPlace]) -> tuple[CanvasPlace, ...]:
    result: dict[str, CanvasPlace] = {}
    for place in places:
        known = result.get(place.key)
        result[place.key] = place if known is None else replace(
            known, objects=tuple(dict.fromkeys((*known.objects, *place.objects))),
            boxes=tuple(dict.fromkeys((*known.boxes, *place.boxes))))
    return tuple(result.values())


def look_at(canvas, place: CanvasPlace, width: int, height: int, shape: float) -> Box | None:
    """The part of the picture with everything the place names and some room; None for the whole picture.

    ``shape``: width to height of the view. The part has it too, as far as the picture allows.
    """
    boxes = list(place.boxes)
    for outline in (*place.before, *place.after):
        xs, ys = zip(*outline)
        boxes.append((min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)))
    for kind, identity in place.objects:
        item = object_item(canvas, kind, identity)
        geometry = frame_geometry(item) if item is not None else None
        if geometry is not None:
            bounds = geometry.bounds
            boxes.append((bounds.left, bounds.top, bounds.width, bounds.height))
        elif kind == "element" and item is not None:
            boxes.append((item.x1, item.y1, item.width, item.height))
        elif getattr(item, "point", None) is not None:
            boxes.append((item.point.x, item.point.y, 1, 1))
    if not boxes:
        return None
    left, top = min(box[0] for box in boxes), min(box[1] for box in boxes)
    right, bottom = max(box[0] + box[2] for box in boxes), max(box[1] + box[3] for box in boxes)
    room = max(_SMALLEST_ROOM, _ROOM * max(right - left, bottom - top))
    wide, high = right - left + 2 * room, bottom - top + 2 * room
    wide, high = min(width, max(wide, high * shape)), min(height, max(high, wide / shape))
    left = min(max((left + right - wide) / 2, 0), width - wide)
    top = min(max((top + bottom - high) / 2, 0), height - high)
    return left, top, wide, high


__all__ = ["CanvasPlace", "frame_address", "look_at", "one_per_frame", "place_of", "places_of_objects"]
