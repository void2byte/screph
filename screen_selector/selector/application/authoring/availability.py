"""Qt-free preflight for a declared set of frame subjects."""

from dataclasses import dataclass
from enum import Enum
from typing import Callable

from screen_selector.selector.domain.selection_subject import SelectionSubject


class FrameEditBlock(str, Enum):
    EMPTY = "empty"
    MISSING = "missing"
    LOCKED = "locked"
    SOURCE = "source"
    GEOMETRY = "geometry"
    FEATURE_MODE = "feature_mode"


def frame_geometry(item):
    geometry = getattr(item, "geometry_v1", None)
    return (
        geometry
        if geometry is not None
        else getattr(getattr(item, "geometry", None), "geometry_v1", None)
    )


def source_affinity(item, source_token: str, frame_ref: str = "") -> str:
    """Whether ``item`` was authored on the image identified by the arguments.

    Save re-points the objects of a Capture frame to the saved file, while
    Capture shows that frame under its own image identity. The frame is the
    same one, so an equal ``geometry_source_frame_ref`` is enough.
    """
    properties = getattr(item, "properties", {}) or {}
    expected = str(
        properties.get("geometry_source_revision")
        or getattr(getattr(item, "geometry", None), "source_revision", "")
        or ""
    ).removeprefix("sha256:")
    actual = str(source_token or "").removeprefix("sha256:")
    if expected and expected == actual:
        return "current"
    if frame_ref and properties.get("geometry_source_frame_ref") == frame_ref:
        return "current"
    if not expected or not actual:
        return "unknown"
    return "other"


def canvas_source_affinity(canvas, item) -> str:
    """Affinity of ``item`` to the image the Canvas shows now."""
    getter = getattr(canvas, "geometry_source_revision_token", None)
    return source_affinity(
        item,
        getter() if callable(getter) else "",
        str(getattr(getattr(canvas, "image_source", None), "frame_ref", "") or ""),
    )


@dataclass(frozen=True)
class FrameEditPolicy:
    """One current policy snapshot, used again immediately before mutation."""

    source_token: str
    source_required: bool
    locked_layers: frozenset[str]
    is_locked: Callable[[SelectionSubject], bool]
    feature_editable: bool
    frame_ref: str = ""

    def check(self, subjects, item_for, *, geometry=True):
        if not subjects:
            return FrameEditBlock.EMPTY
        for subject in subjects:
            item = item_for(subject)
            if item is None:
                return FrameEditBlock.MISSING
            layer = "annotations" if subject.kind.value == "element" else "features"
            if layer in self.locked_layers or self.is_locked(subject):
                return FrameEditBlock.LOCKED
            if (
                self.source_required
                and source_affinity(item, self.source_token, self.frame_ref) != "current"
            ):
                return FrameEditBlock.SOURCE
            if geometry and frame_geometry(item) is None:
                return FrameEditBlock.GEOMETRY
            if subject.kind.value == "feature" and not self.feature_editable:
                return FrameEditBlock.FEATURE_MODE
        return None
