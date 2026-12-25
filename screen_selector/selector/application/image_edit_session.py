"""Draft edit of the current Canvas source image.

The session never mutates the Canvas source, the project or the timeline. It
holds a detached copy of the pixels it started from, the ordered recipe and a
step history. Only an explicit commit hands the result to its owner: Capture
appends it as a new derived frame, or the user saves it to a file.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
import hashlib
from typing import Any, Mapping
from uuid import uuid4

import numpy as np

from screen_selector.selector.domain.image_edit import (
    SCHEMA,
    EditRect,
    ImageEditError,
    ImageEditOperation,
    ImageEditRecipe,
)

# Context fields that describe the original pixels or their timeline place.
# A derived image gets its own identity from Capture when it is published.
_IDENTITY_KEYS = (
    "source_screenshot_id",
    "source_image_ref",
    "source_image_hash",
    "source_image_sha256",
    "preview_timeline_context",
    "capture_timeline_placement",
    "preview_is_selection",
    "frame_ref",
    "frame_id",
    "frame_number",
    "image_edit",
)
_SCREEN_KEYS = ("capture_origin", "logical_window_rect", "window_client_logical_rect")


@dataclass(frozen=True)
class ImageEditOrigin:
    """Exact Canvas source the draft started from."""

    source_revision: int
    project_generation: int
    source_ref: str = ""
    frame_ref: str = ""
    source_image_sha256: str = ""
    width: int = 0
    height: int = 0
    capture_context: Mapping[str, Any] = field(default_factory=dict)
    # Canvas geometry source token: markup bound to these pixels carries it.
    source_token: str = ""

    def to_provenance(self) -> dict[str, Any]:
        return {
            "source_ref": self.source_ref,
            "frame_ref": self.frame_ref,
            "source_image_sha256": self.source_image_sha256,
            "size": [self.width, self.height],
        }


class ImageEditSession:
    """Recipe, step history and pending preview over detached pixels."""

    def __init__(self, original: np.ndarray, origin: ImageEditOrigin) -> None:
        if (
            not isinstance(original, np.ndarray)
            or original.dtype != np.uint8
            or original.ndim != 3
            or original.shape[2] != 4
        ):
            raise ImageEditError("The draft needs an RGBA uint8 image")
        pixels = np.array(original, dtype=np.uint8, copy=True)
        pixels.setflags(write=False)
        self.session_id = uuid4().hex
        self._original = pixels
        self._origin = origin
        self._recipe = ImageEditRecipe()
        self._redo: list[ImageEditOperation] = []
        self._working = pixels
        self._pending: ImageEditOperation | None = None
        self._pending_result: np.ndarray | None = None
        self._rect: EditRect | None = None

    # -- state ---------------------------------------------------------------

    @property
    def origin(self) -> ImageEditOrigin:
        return self._origin

    def rebind_origin(self, origin: ImageEditOrigin) -> None:
        """Adopt a new identity of the very same pixels (e.g. after Save)."""
        if (
            origin.source_revision != self._origin.source_revision
            or origin.project_generation != self._origin.project_generation
            or (origin.width, origin.height) != (self._origin.width, self._origin.height)
        ):
            raise ImageEditError("The draft cannot move to another source image")
        self._origin = origin

    @property
    def original(self) -> np.ndarray:
        return self._original

    @property
    def recipe(self) -> ImageEditRecipe:
        return self._recipe

    @property
    def working(self) -> np.ndarray:
        """Result of the confirmed steps."""
        return self._working

    @property
    def pending(self) -> ImageEditOperation | None:
        return self._pending

    @property
    def rect(self) -> EditRect | None:
        """Selected rectangle in the coordinates of ``working``."""
        return self._rect

    @property
    def modified(self) -> bool:
        return bool(len(self._recipe))

    @property
    def can_undo(self) -> bool:
        return bool(len(self._recipe))

    @property
    def can_redo(self) -> bool:
        return bool(self._redo)

    def preview(self) -> np.ndarray:
        """What the user sees: confirmed steps plus the pending one."""
        return self._pending_result if self._pending_result is not None else self._working

    def size(self) -> tuple[int, int]:
        height, width = self._working.shape[:2]
        return int(width), int(height)

    def preview_translation(self) -> tuple[int, int] | None:
        recipe = self._recipe
        if self._pending is not None:
            recipe = recipe.appended(self._pending)
        return recipe.translation()

    # -- selection rectangle -------------------------------------------------

    def set_rect(self, rect: EditRect | None) -> EditRect | None:
        if rect is None:
            self._rect = None
            return None
        width, height = self.size()
        self._rect = rect.clamped(width, height)
        return self._rect

    def require_rect(self) -> EditRect:
        if self._rect is None:
            raise ImageEditError("Select a rectangle on the image first")
        return self._rect

    # -- steps -----------------------------------------------------------------

    def apply(self, operation: ImageEditOperation) -> None:
        """Confirm one step; the draft is unchanged when it fails."""
        result = operation.apply(self._working)
        self._recipe = self._recipe.appended(operation)
        self._redo.clear()
        self._set_working(result)

    def set_pending(self, operation: ImageEditOperation | None) -> None:
        """Preview a parametric step without adding it to the recipe."""
        if operation is None:
            self._pending = None
            self._pending_result = None
            return
        result = operation.apply(self._working)
        self._pending = operation
        self._pending_result = result

    def confirm_pending(self) -> bool:
        operation, result = self._pending, self._pending_result
        if operation is None or result is None:
            return False
        self._pending = None
        self._pending_result = None
        self._recipe = self._recipe.appended(operation)
        self._redo.clear()
        self._set_working(result)
        return True

    def undo(self) -> bool:
        if not len(self._recipe):
            return False
        self.set_pending(None)
        operations = self._recipe.operations
        self._redo.append(operations[-1])
        self._recipe = ImageEditRecipe(operations[:-1])
        self._set_working(self._recipe.apply(self._original) if len(self._recipe) else self._original)
        return True

    def redo(self) -> bool:
        if not self._redo:
            return False
        self.set_pending(None)
        operation = self._redo.pop()
        result = operation.apply(self._working)
        self._recipe = self._recipe.appended(operation)
        self._set_working(result)
        return True

    def reset(self) -> bool:
        if not len(self._recipe) and self._pending is None:
            return False
        self.set_pending(None)
        self._recipe = ImageEditRecipe()
        self._redo.clear()
        self._set_working(self._original)
        return True

    def _set_working(self, image: np.ndarray) -> None:
        previous = self.size()
        self._working = image
        if self.size() != previous:
            # The rectangle was drawn on other pixels.
            self._rect = None

    # -- result ----------------------------------------------------------------

    def provenance(self) -> dict[str, Any]:
        result = np.ascontiguousarray(self._working)
        translation = self._recipe.translation()
        return {
            "schema": SCHEMA,
            "derived_from": self._origin.to_provenance(),
            "operations": self._recipe.to_list(),
            "result_size": list(self.size()),
            "result_rgba_sha256": hashlib.sha256(result.tobytes()).hexdigest(),
            "screen_translation": None if translation is None else list(translation),
        }

    def derived_capture_context(self) -> dict[str, Any]:
        """Capture context of the result for its new timeline frame.

        A crop/padding-only recipe keeps the exact screen mapping by moving
        the capture origin. Any other geometry drops the screen mapping
        instead of pretending the old one still applies.
        """
        context = deepcopy(dict(self._origin.capture_context or {}))
        for key in _IDENTITY_KEYS:
            context.pop(key, None)
        width, height = self.size()
        context["raw_size_px"] = {"w": width, "h": height}
        translation = self._recipe.translation()
        if context.get("screen_mapping") == "unavailable":
            # An earlier edit already lost the mapping; a crop cannot restore it.
            translation = None
        if translation is None:
            for key in _SCREEN_KEYS:
                context.pop(key, None)
            context["screen_mapping"] = "unavailable"
        else:
            origin = context.get("capture_origin")
            origin = dict(origin) if isinstance(origin, Mapping) else {}
            context["capture_origin"] = {
                "x": int(origin.get("x", 0) or 0) + int(translation[0]),
                "y": int(origin.get("y", 0) or 0) + int(translation[1]),
            }
        context["image_edit"] = self.provenance()
        return context
