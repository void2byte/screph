"""Show an image cropped to its markup: the rectangle and the user's choices.

A view only. Nothing here changes an image, a timeline frame or the
coordinates of markup; the rectangle says which part of the image the Canvas
and the timeline previews show.

Two switches decide whether an image is shown cropped. The switch of the
timeline applies to every image. The switch of the Canvas pins a choice for
one image; a pinned image keeps its choice whatever the first switch does,
until the user removes the pin.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

MIN_MARGIN_PX = 20
# Larger markup gets a proportionally larger margin, never below the minimum.
MARGIN_SHARE = 0.05
MAX_IMAGE_CHOICES = 512

Bounds = tuple[float, float, float, float]  # left, top, right, bottom
Rect = tuple[int, int, int, int]  # x, y, width, height


def union_bounds(bounds: Iterable[Bounds]) -> Bounds | None:
    """The smallest box around the given boxes; None when there is none."""
    left = top = math.inf
    right = bottom = -math.inf
    for item in bounds:
        try:
            a, b, c, d = (float(value) for value in item)
        except (TypeError, ValueError):
            continue
        if not all(math.isfinite(value) for value in (a, b, c, d)) or c < a or d < b:
            continue
        left, top, right, bottom = min(left, a), min(top, b), max(right, c), max(bottom, d)
    if left is math.inf or not all(math.isfinite(value) for value in (left, top, right, bottom)):
        return None
    return left, top, right, bottom


def padded_rect(bounds: Bounds | None) -> Rect | None:
    """Markup bounds with the margin around them, in whole image pixels."""
    if bounds is None:
        return None
    left, top, right, bottom = bounds
    margin = max(MIN_MARGIN_PX, math.ceil(MARGIN_SHARE * max(right - left, bottom - top)))
    x0, y0 = math.floor(left) - margin, math.floor(top) - margin
    x1, y1 = math.ceil(right) + margin, math.ceil(bottom) + margin
    return x0, y0, max(1, x1 - x0), max(1, y1 - y0)


def clip_rect(rect: Rect | None, image_size: tuple[int, int]) -> Rect | None:
    """The part of ``rect`` inside the image; None when it leaves nothing to crop.

    None means "show the whole image": the rectangle misses the image or
    covers all of it.
    """
    if rect is None:
        return None
    width, height = int(image_size[0]), int(image_size[1])
    if width <= 0 or height <= 0:
        return None
    x0, y0 = max(0, rect[0]), max(0, rect[1])
    x1, y1 = min(width, rect[0] + rect[2]), min(height, rect[1] + rect[3])
    if x1 <= x0 or y1 <= y0 or (x0, y0, x1, y1) == (0, 0, width, height):
        return None
    return x0, y0, x1 - x0, y1 - y0


def markup_crop_rect(bounds: Iterable[Bounds], image_size: tuple[int, int]) -> Rect | None:
    """The part of an image to show around its markup, or None for the whole image."""
    return clip_rect(padded_rect(union_bounds(bounds)), image_size)


@dataclass(frozen=True)
class MarkupCropChoices:
    """What the user chose: the switch for all images and the pinned images."""

    all_images: bool = False
    images: Mapping[str, bool] = field(default_factory=dict)

    def choice_for(self, key: str) -> bool | None:
        """The pinned choice of one image, or None when it follows all images."""
        return self.images.get(str(key)) if key else None

    def enabled_for(self, key: str) -> bool:
        choice = self.choice_for(key)
        return self.all_images if choice is None else choice

    def with_all_images(self, enabled: bool) -> "MarkupCropChoices":
        """Switch every image that is not pinned; pinned images keep their choice."""
        return MarkupCropChoices(bool(enabled), dict(self.images))

    def with_image(self, key: str, enabled: bool | None) -> "MarkupCropChoices":
        """Pin one image to a choice; ``None`` removes its pin."""
        key = str(key or "")
        if not key:
            return self
        images = {name: value for name, value in self.images.items() if name != key}
        if enabled is not None:
            images[key] = bool(enabled)  # the latest choice is kept longest
            while len(images) > MAX_IMAGE_CHOICES:
                images.pop(next(iter(images)))
        return MarkupCropChoices(self.all_images, images)

    def without_images(self) -> "MarkupCropChoices":
        return MarkupCropChoices(self.all_images, {})

    def to_payload(self) -> dict:
        return {"all_images": self.all_images,
                "images": [[key, value] for key, value in self.images.items()]}

    @classmethod
    def from_payload(cls, payload: object) -> "MarkupCropChoices":
        if not isinstance(payload, Mapping):
            return cls()
        images: dict[str, bool] = {}
        rows = payload.get("images")
        for row in rows if isinstance(rows, (list, tuple)) else ():
            if (isinstance(row, (list, tuple)) and len(row) == 2 and isinstance(row[0], str)
                    and row[0] and isinstance(row[1], bool)):
                images.pop(row[0], None)
                images[row[0]] = row[1]
        while len(images) > MAX_IMAGE_CHOICES:
            images.pop(next(iter(images)))
        return cls(payload.get("all_images") is True, images)


__all__ = ["MAX_IMAGE_CHOICES", "MIN_MARGIN_PX", "MarkupCropChoices", "clip_rect", "markup_crop_rect",
           "padded_rect", "union_bounds"]
