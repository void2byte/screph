"""Qt-free edit operations for a Selector source image.

An edit never changes the pixels it started from. Each operation maps one
RGBA ``uint8`` array (height, width, 4) to a new array, and the ordered
operations form a recipe that is stored as the provenance of the derived
image. Rectangles are expressed in the coordinates of the image the operation
receives, so a recipe replays exactly on the original pixels.

The recipe also answers whether the result is still a plain translation of
the original (crop and padding only). Only then can the screen mapping of a
screenshot be carried over to the derived image; rotation, mirroring and
scaling leave the result without a screen mapping.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, ClassVar, Mapping

import numpy as np

SCHEMA = "screph.image_edit.v1"
# 64 megapixels: a 4K screenshot scaled 200% still fits, a runaway resize
# or padding does not allocate gigabytes on the GUI thread.
MAX_OUTPUT_PIXELS = 64 * 1024 * 1024
MAX_SIDE_PX = 32768


class ImageEditError(ValueError):
    """An operation cannot be applied to the given image or parameters."""


Rgba = tuple[int, int, int, int]
Rgb = tuple[int, int, int]


def _int(value: Any, name: str) -> int:
    if isinstance(value, bool):
        raise ImageEditError(f"{name} must be an integer")
    try:
        result = int(value)
    except (TypeError, ValueError) as exc:
        raise ImageEditError(f"{name} must be an integer") from exc
    if float(value) != float(result):
        raise ImageEditError(f"{name} must be an integer")
    return result


def _bounded(value: Any, name: str, low: int, high: int) -> int:
    result = _int(value, name)
    if not low <= result <= high:
        raise ImageEditError(f"{name} must be within {low}..{high}")
    return result


def _real(value: Any, name: str, low: float, high: float) -> float:
    if isinstance(value, bool):
        raise ImageEditError(f"{name} must be a number")
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise ImageEditError(f"{name} must be a number") from exc
    if not np.isfinite(result) or not low <= result <= high:
        raise ImageEditError(f"{name} must be within {low}..{high}")
    return result


def _color(value: Any, name: str, *, alpha: bool) -> tuple[int, ...]:
    size = 4 if alpha else 3
    if not isinstance(value, (list, tuple)) or len(value) != size:
        raise ImageEditError(f"{name} must contain {size} channel values")
    return tuple(_bounded(item, name, 0, 255) for item in value)


def _require_rgba(image: np.ndarray) -> np.ndarray:
    if (
        not isinstance(image, np.ndarray)
        or image.dtype != np.uint8
        or image.ndim != 3
        or image.shape[2] != 4
    ):
        raise ImageEditError("An RGBA uint8 image (height, width, 4) is required")
    if image.shape[0] < 1 or image.shape[1] < 1:
        raise ImageEditError("The image is empty")
    return image


def _check_output_size(width: int, height: int) -> None:
    if width < 1 or height < 1:
        raise ImageEditError("The result would be empty")
    if width > MAX_SIDE_PX or height > MAX_SIDE_PX:
        raise ImageEditError(f"The result side would exceed {MAX_SIDE_PX} px")
    if width * height > MAX_OUTPUT_PIXELS:
        raise ImageEditError("The result would exceed the image size limit")


def luminance(rgba: np.ndarray) -> np.ndarray:
    """ITU-R BT.601 luma, the same weights as the Canvas display transform."""
    rgb = rgba[..., :3].astype(np.float32)
    return rgb[..., 0] * 0.299 + rgb[..., 1] * 0.587 + rgb[..., 2] * 0.114


def _apply_lut(rgba: np.ndarray, lut: np.ndarray) -> np.ndarray:
    result = rgba.copy()
    result[..., :3] = lut[rgba[..., :3]]
    return result


@dataclass(frozen=True)
class EditRect:
    """Pixel rectangle; ``x``/``y`` is the top-left corner."""

    x: int
    y: int
    w: int
    h: int

    def __post_init__(self) -> None:
        for name in ("x", "y", "w", "h"):
            object.__setattr__(self, name, _int(getattr(self, name), name))
        if self.w < 1 or self.h < 1:
            raise ImageEditError("A rectangle needs a positive width and height")

    @classmethod
    def from_corners(cls, x1: float, y1: float, x2: float, y2: float) -> "EditRect":
        left, right = sorted((float(x1), float(x2)))
        top, bottom = sorted((float(y1), float(y2)))
        left_px, top_px = int(np.floor(left)), int(np.floor(top))
        right_px, bottom_px = int(np.ceil(right)), int(np.ceil(bottom))
        return cls(left_px, top_px, max(1, right_px - left_px), max(1, bottom_px - top_px))

    def clamped(self, width: int, height: int) -> "EditRect | None":
        left = max(0, self.x)
        top = max(0, self.y)
        right = min(int(width), self.x + self.w)
        bottom = min(int(height), self.y + self.h)
        if right <= left or bottom <= top:
            return None
        return EditRect(left, top, right - left, bottom - top)

    def require_inside(self, width: int, height: int) -> "EditRect":
        clamped = self.clamped(width, height)
        if clamped is None:
            raise ImageEditError("The rectangle lies outside the image")
        return clamped

    def to_dict(self) -> dict[str, int]:
        return {"x": self.x, "y": self.y, "w": self.w, "h": self.h}

    @classmethod
    def from_dict(cls, payload: Any) -> "EditRect":
        if not isinstance(payload, Mapping):
            raise ImageEditError("rect must be an object")
        try:
            return cls(payload["x"], payload["y"], payload["w"], payload["h"])
        except KeyError as exc:
            raise ImageEditError(f"rect is missing {exc.args[0]}") from exc


Translation = tuple[int, int]


@dataclass(frozen=True)
class ImageEditOperation:
    """Base class: one deterministic step of a recipe."""

    kind: ClassVar[str] = ""
    # Whether the result keeps every pixel at a translated position.
    preserves_translation: ClassVar[bool] = True

    def apply(self, image: np.ndarray) -> np.ndarray:  # pragma: no cover - abstract
        raise NotImplementedError

    def translate(self, offset: Translation | None) -> Translation | None:
        """Where the result's (0, 0) lies in the original image, if known."""
        return offset if self.preserves_translation else None

    def params(self) -> dict[str, Any]:
        return {}

    def to_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, **self.params()}


@dataclass(frozen=True)
class Crop(ImageEditOperation):
    rect: EditRect
    kind: ClassVar[str] = "crop"

    def apply(self, image: np.ndarray) -> np.ndarray:
        image = _require_rgba(image)
        rect = self.rect.require_inside(image.shape[1], image.shape[0])
        return image[rect.y:rect.y + rect.h, rect.x:rect.x + rect.w].copy()

    def translate(self, offset: Translation | None) -> Translation | None:
        if offset is None:
            return None
        return offset[0] + self.rect.x, offset[1] + self.rect.y

    def params(self) -> dict[str, Any]:
        return {"rect": self.rect.to_dict()}


@dataclass(frozen=True)
class Rotate(ImageEditOperation):
    """Clockwise rotation by a multiple of 90 degrees."""

    quarter_turns: int
    kind: ClassVar[str] = "rotate"
    preserves_translation: ClassVar[bool] = False

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "quarter_turns", _bounded(self.quarter_turns, "quarter_turns", 1, 3)
        )

    def apply(self, image: np.ndarray) -> np.ndarray:
        return np.ascontiguousarray(np.rot90(_require_rgba(image), k=-self.quarter_turns))

    def params(self) -> dict[str, Any]:
        return {"quarter_turns": self.quarter_turns}


@dataclass(frozen=True)
class Flip(ImageEditOperation):
    axis: str
    kind: ClassVar[str] = "flip"
    preserves_translation: ClassVar[bool] = False

    def __post_init__(self) -> None:
        if self.axis not in {"horizontal", "vertical"}:
            raise ImageEditError("axis must be horizontal or vertical")

    def apply(self, image: np.ndarray) -> np.ndarray:
        axis = 1 if self.axis == "horizontal" else 0
        return np.ascontiguousarray(np.flip(_require_rgba(image), axis=axis))

    def params(self) -> dict[str, Any]:
        return {"axis": self.axis}


@dataclass(frozen=True)
class Resize(ImageEditOperation):
    """Uniform scale; ``nearest`` keeps UI pixels sharp for template matching."""

    percent: float
    interpolation: str = "nearest"
    kind: ClassVar[str] = "resize"
    preserves_translation: ClassVar[bool] = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "percent", _real(self.percent, "percent", 1.0, 800.0))
        if self.interpolation not in {"nearest", "smooth"}:
            raise ImageEditError("interpolation must be nearest or smooth")

    def output_size(self, width: int, height: int) -> tuple[int, int]:
        factor = self.percent / 100.0
        return max(1, int(round(width * factor))), max(1, int(round(height * factor)))

    def apply(self, image: np.ndarray) -> np.ndarray:
        image = _require_rgba(image)
        height, width = image.shape[:2]
        out_w, out_h = self.output_size(width, height)
        _check_output_size(out_w, out_h)
        if (out_w, out_h) == (width, height):
            return image.copy()
        if self.interpolation == "nearest":
            rows = np.minimum((np.arange(out_h) * height) // out_h, height - 1)
            cols = np.minimum((np.arange(out_w) * width) // out_w, width - 1)
            return np.ascontiguousarray(image[rows][:, cols])
        import cv2

        # Premultiplied alpha keeps transparent pixels from bleeding their
        # hidden colour into the visible edge.
        alpha = image[..., 3:4].astype(np.float32) / 255.0
        premultiplied = np.concatenate(
            (image[..., :3].astype(np.float32) * alpha, alpha * 255.0), axis=2
        )
        method = cv2.INTER_AREA if out_w < width else cv2.INTER_CUBIC
        resized = cv2.resize(premultiplied, (out_w, out_h), interpolation=method)
        resized = np.clip(resized, 0.0, 255.0)
        out_alpha = resized[..., 3:4] / 255.0
        rgb = np.where(out_alpha > 0, resized[..., :3] / np.maximum(out_alpha, 1e-6), 0.0)
        result = np.concatenate((rgb, resized[..., 3:4]), axis=2)
        return np.clip(np.rint(result), 0, 255).astype(np.uint8)

    def params(self) -> dict[str, Any]:
        return {"percent": self.percent, "interpolation": self.interpolation}


@dataclass(frozen=True)
class Pad(ImageEditOperation):
    """Add margins, transparent by default (letterbox / canvas size)."""

    left: int
    top: int
    right: int
    bottom: int
    color: Rgba = (0, 0, 0, 0)
    kind: ClassVar[str] = "pad"

    def __post_init__(self) -> None:
        for name in ("left", "top", "right", "bottom"):
            object.__setattr__(self, name, _bounded(getattr(self, name), name, 0, MAX_SIDE_PX))
        object.__setattr__(self, "color", _color(self.color, "color", alpha=True))
        if not any((self.left, self.top, self.right, self.bottom)):
            raise ImageEditError("Padding needs at least one non-zero margin")

    def apply(self, image: np.ndarray) -> np.ndarray:
        image = _require_rgba(image)
        height, width = image.shape[:2]
        out_w = width + self.left + self.right
        out_h = height + self.top + self.bottom
        _check_output_size(out_w, out_h)
        result = np.empty((out_h, out_w, 4), dtype=np.uint8)
        result[...] = np.asarray(self.color, dtype=np.uint8)
        result[self.top:self.top + height, self.left:self.left + width] = image
        return result

    def translate(self, offset: Translation | None) -> Translation | None:
        if offset is None:
            return None
        return offset[0] - self.left, offset[1] - self.top

    def params(self) -> dict[str, Any]:
        return {
            "left": self.left, "top": self.top, "right": self.right,
            "bottom": self.bottom, "color": list(self.color),
        }


@dataclass(frozen=True)
class Opacity(ImageEditOperation):
    percent: int
    kind: ClassVar[str] = "opacity"

    def __post_init__(self) -> None:
        object.__setattr__(self, "percent", _bounded(self.percent, "percent", 0, 100))

    def apply(self, image: np.ndarray) -> np.ndarray:
        result = _require_rgba(image).copy()
        alpha = result[..., 3].astype(np.uint32) * self.percent
        result[..., 3] = ((alpha + 50) // 100).astype(np.uint8)
        return result

    def params(self) -> dict[str, Any]:
        return {"percent": self.percent}


@dataclass(frozen=True)
class ColorToAlpha(ImageEditOperation):
    """Make pixels close to ``color`` transparent (template mask background)."""

    color: Rgb
    tolerance: int = 0
    kind: ClassVar[str] = "color_to_alpha"

    def __post_init__(self) -> None:
        object.__setattr__(self, "color", _color(self.color, "color", alpha=False))
        object.__setattr__(self, "tolerance", _bounded(self.tolerance, "tolerance", 0, 255))

    def apply(self, image: np.ndarray) -> np.ndarray:
        result = _require_rgba(image).copy()
        reference = np.asarray(self.color, dtype=np.int16)
        distance = np.abs(result[..., :3].astype(np.int16) - reference).max(axis=2)
        result[..., 3][distance <= self.tolerance] = 0
        return result

    def params(self) -> dict[str, Any]:
        return {"color": list(self.color), "tolerance": self.tolerance}


@dataclass(frozen=True)
class RegionAlpha(ImageEditOperation):
    """Make the outside (``keep="inside"``) or the inside of a rectangle transparent."""

    rect: EditRect
    keep: str = "inside"
    kind: ClassVar[str] = "region_alpha"

    def __post_init__(self) -> None:
        if self.keep not in {"inside", "outside"}:
            raise ImageEditError("keep must be inside or outside")

    def apply(self, image: np.ndarray) -> np.ndarray:
        result = _require_rgba(image).copy()
        rect = self.rect.require_inside(result.shape[1], result.shape[0])
        inside = np.zeros(result.shape[:2], dtype=bool)
        inside[rect.y:rect.y + rect.h, rect.x:rect.x + rect.w] = True
        result[..., 3][~inside if self.keep == "inside" else inside] = 0
        return result

    def params(self) -> dict[str, Any]:
        return {"rect": self.rect.to_dict(), "keep": self.keep}


@dataclass(frozen=True)
class Flatten(ImageEditOperation):
    """Remove transparency by compositing over a solid colour."""

    color: Rgb = (255, 255, 255)
    kind: ClassVar[str] = "flatten"

    def __post_init__(self) -> None:
        object.__setattr__(self, "color", _color(self.color, "color", alpha=False))

    def apply(self, image: np.ndarray) -> np.ndarray:
        image = _require_rgba(image)
        alpha = image[..., 3:4].astype(np.float32) / 255.0
        background = np.asarray(self.color, dtype=np.float32)
        rgb = image[..., :3].astype(np.float32) * alpha + background * (1.0 - alpha)
        result = np.empty_like(image)
        result[..., :3] = np.clip(np.rint(rgb), 0, 255).astype(np.uint8)
        result[..., 3] = 255
        return result

    def params(self) -> dict[str, Any]:
        return {"color": list(self.color)}


@dataclass(frozen=True)
class BrightnessContrast(ImageEditOperation):
    brightness: int = 0
    contrast: int = 0
    kind: ClassVar[str] = "brightness_contrast"

    def __post_init__(self) -> None:
        object.__setattr__(self, "brightness", _bounded(self.brightness, "brightness", -100, 100))
        object.__setattr__(self, "contrast", _bounded(self.contrast, "contrast", -100, 100))

    def lut(self) -> np.ndarray:
        level = self.contrast * 2.55
        factor = (259.0 * (level + 255.0)) / (255.0 * (259.0 - level))
        values = np.arange(256, dtype=np.float32)
        mapped = factor * (values - 128.0) + 128.0 + self.brightness * 2.55
        return np.clip(np.rint(mapped), 0, 255).astype(np.uint8)

    def apply(self, image: np.ndarray) -> np.ndarray:
        return _apply_lut(_require_rgba(image), self.lut())

    def params(self) -> dict[str, Any]:
        return {"brightness": self.brightness, "contrast": self.contrast}


@dataclass(frozen=True)
class Gamma(ImageEditOperation):
    gamma: float
    kind: ClassVar[str] = "gamma"

    def __post_init__(self) -> None:
        object.__setattr__(self, "gamma", _real(self.gamma, "gamma", 0.1, 5.0))

    def apply(self, image: np.ndarray) -> np.ndarray:
        values = np.arange(256, dtype=np.float32) / 255.0
        lut = np.clip(np.rint(255.0 * values ** (1.0 / self.gamma)), 0, 255).astype(np.uint8)
        return _apply_lut(_require_rgba(image), lut)

    def params(self) -> dict[str, Any]:
        return {"gamma": self.gamma}


@dataclass(frozen=True)
class AutoContrast(ImageEditOperation):
    """Stretch the joint RGB range of visible pixels, clipping outliers."""

    clip_percent: float = 0.5
    kind: ClassVar[str] = "auto_contrast"

    def __post_init__(self) -> None:
        object.__setattr__(self, "clip_percent", _real(self.clip_percent, "clip_percent", 0.0, 10.0))

    def apply(self, image: np.ndarray) -> np.ndarray:
        image = _require_rgba(image)
        visible = image[..., 3] > 0
        values = image[..., :3][visible] if visible.any() else image[..., :3].reshape(-1, 3)
        low, high = np.percentile(values, (self.clip_percent, 100.0 - self.clip_percent))
        if high - low < 1.0:
            return image.copy()
        mapped = (np.arange(256, dtype=np.float32) - low) * (255.0 / (high - low))
        return _apply_lut(image, np.clip(np.rint(mapped), 0, 255).astype(np.uint8))

    def params(self) -> dict[str, Any]:
        return {"clip_percent": self.clip_percent}


@dataclass(frozen=True)
class Equalize(ImageEditOperation):
    """Histogram equalization of luma; ``adaptive`` uses CLAHE tiles."""

    adaptive: bool = True
    clip_limit: float = 2.0
    kind: ClassVar[str] = "equalize"

    def __post_init__(self) -> None:
        if not isinstance(self.adaptive, bool):
            raise ImageEditError("adaptive must be a boolean")
        object.__setattr__(self, "clip_limit", _real(self.clip_limit, "clip_limit", 0.5, 40.0))

    def apply(self, image: np.ndarray) -> np.ndarray:
        import cv2

        image = _require_rgba(image)
        ycrcb = cv2.cvtColor(np.ascontiguousarray(image[..., :3]), cv2.COLOR_RGB2YCrCb)
        if self.adaptive:
            clahe = cv2.createCLAHE(clipLimit=self.clip_limit, tileGridSize=(8, 8))
            ycrcb[..., 0] = clahe.apply(ycrcb[..., 0])
        else:
            ycrcb[..., 0] = cv2.equalizeHist(ycrcb[..., 0])
        result = image.copy()
        result[..., :3] = cv2.cvtColor(ycrcb, cv2.COLOR_YCrCb2RGB)
        return result

    def params(self) -> dict[str, Any]:
        return {"adaptive": self.adaptive, "clip_limit": self.clip_limit}


@dataclass(frozen=True)
class Grayscale(ImageEditOperation):
    kind: ClassVar[str] = "grayscale"

    def apply(self, image: np.ndarray) -> np.ndarray:
        image = _require_rgba(image)
        gray = np.clip(np.rint(luminance(image)), 0, 255).astype(np.uint8)
        result = image.copy()
        result[..., :3] = gray[..., None]
        return result


@dataclass(frozen=True)
class Invert(ImageEditOperation):
    kind: ClassVar[str] = "invert"

    def apply(self, image: np.ndarray) -> np.ndarray:
        result = _require_rgba(image).copy()
        result[..., :3] = 255 - result[..., :3]
        return result


@dataclass(frozen=True)
class Threshold(ImageEditOperation):
    """Binarize luma to black and white (OCR, masks); alpha is kept."""

    level: int = 128
    kind: ClassVar[str] = "threshold"

    def __post_init__(self) -> None:
        object.__setattr__(self, "level", _bounded(self.level, "level", 0, 255))

    def apply(self, image: np.ndarray) -> np.ndarray:
        image = _require_rgba(image)
        result = image.copy()
        result[..., :3] = np.where(luminance(image) >= self.level, 255, 0).astype(np.uint8)[..., None]
        return result

    def params(self) -> dict[str, Any]:
        return {"level": self.level}


@dataclass(frozen=True)
class Pixelate(ImageEditOperation):
    """Hide a region with coarse blocks; unlike blur it does not keep detail."""

    rect: EditRect
    block: int = 12
    kind: ClassVar[str] = "pixelate"

    def __post_init__(self) -> None:
        object.__setattr__(self, "block", _bounded(self.block, "block", 2, 256))

    def apply(self, image: np.ndarray) -> np.ndarray:
        result = _require_rgba(image).copy()
        rect = self.rect.require_inside(result.shape[1], result.shape[0])
        region = result[rect.y:rect.y + rect.h, rect.x:rect.x + rect.w]
        # Block sums in one pass; edge blocks average only their own pixels.
        row_starts = np.arange(0, rect.h, self.block)
        col_starts = np.arange(0, rect.w, self.block)
        sums = np.add.reduceat(
            np.add.reduceat(region.astype(np.uint64), row_starts, axis=0),
            col_starts,
            axis=1,
        )
        row_sizes = np.diff(np.append(row_starts, rect.h))
        col_sizes = np.diff(np.append(col_starts, rect.w))
        counts = (row_sizes[:, None] * col_sizes[None, :])[..., None]
        means = np.rint(sums / counts).astype(np.uint8)
        region[...] = np.repeat(np.repeat(means, row_sizes, axis=0), col_sizes, axis=1)
        return result

    def params(self) -> dict[str, Any]:
        return {"rect": self.rect.to_dict(), "block": self.block}


@dataclass(frozen=True)
class FillRect(ImageEditOperation):
    """Paint a solid rectangle (redaction or clearing UI noise)."""

    rect: EditRect
    color: Rgba = (0, 0, 0, 255)
    kind: ClassVar[str] = "fill_rect"

    def __post_init__(self) -> None:
        object.__setattr__(self, "color", _color(self.color, "color", alpha=True))

    def apply(self, image: np.ndarray) -> np.ndarray:
        result = _require_rgba(image).copy()
        rect = self.rect.require_inside(result.shape[1], result.shape[0])
        result[rect.y:rect.y + rect.h, rect.x:rect.x + rect.w] = np.asarray(
            self.color, dtype=np.uint8
        )
        return result

    def params(self) -> dict[str, Any]:
        return {"rect": self.rect.to_dict(), "color": list(self.color)}


OPERATION_TYPES: dict[str, type[ImageEditOperation]] = {
    operation.kind: operation
    for operation in (
        Crop, Rotate, Flip, Resize, Pad, Opacity, ColorToAlpha, RegionAlpha,
        Flatten, BrightnessContrast, Gamma, AutoContrast, Equalize, Grayscale,
        Invert, Threshold, Pixelate, FillRect,
    )
}


def operation_from_dict(payload: Any) -> ImageEditOperation:
    if not isinstance(payload, Mapping):
        raise ImageEditError("An operation must be an object")
    kind = str(payload.get("kind") or "")
    operation_type = OPERATION_TYPES.get(kind)
    if operation_type is None:
        raise ImageEditError(f"Unknown image edit operation: {kind!r}")
    values = {key: value for key, value in payload.items() if key != "kind"}
    if "rect" in values:
        values["rect"] = EditRect.from_dict(values["rect"])
    for key in ("color",):
        if key in values and isinstance(values[key], list):
            values[key] = tuple(values[key])
    try:
        return operation_type(**values)
    except TypeError as exc:
        raise ImageEditError(f"Invalid parameters for {kind}: {exc}") from exc


@dataclass(frozen=True)
class ImageEditRecipe:
    operations: tuple[ImageEditOperation, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        operations = tuple(self.operations)
        for operation in operations:
            if not isinstance(operation, ImageEditOperation):
                raise ImageEditError("A recipe contains only image edit operations")
        object.__setattr__(self, "operations", operations)

    def __len__(self) -> int:
        return len(self.operations)

    def appended(self, operation: ImageEditOperation) -> "ImageEditRecipe":
        return ImageEditRecipe(self.operations + (operation,))

    def apply(self, image: np.ndarray) -> np.ndarray:
        result = _require_rgba(image)
        for operation in self.operations:
            result = operation.apply(result)
        return result if result is not image else image.copy()

    def translation(self) -> Translation | None:
        """Offset of the result in the original image, or ``None``."""
        offset: Translation | None = (0, 0)
        for operation in self.operations:
            offset = operation.translate(offset)
        return offset

    def to_list(self) -> list[dict[str, Any]]:
        return [operation.to_dict() for operation in self.operations]

    @classmethod
    def from_list(cls, payload: Any) -> "ImageEditRecipe":
        if not isinstance(payload, (list, tuple)):
            raise ImageEditError("A recipe must be a list of operations")
        return cls(tuple(operation_from_dict(item) for item in payload))


def trim_rect(image: np.ndarray, tolerance: int = 0) -> EditRect | None:
    """Content bounds after removing uniform borders.

    The background is transparent when any corner is fully transparent,
    otherwise the colour of the top-left corner. Returns ``None`` when the
    whole image is background or there is nothing to trim.
    """
    image = _require_rgba(image)
    tolerance = _bounded(tolerance, "tolerance", 0, 255)
    height, width = image.shape[:2]
    corners = image[[0, 0, -1, -1], [0, -1, 0, -1]]
    if (corners[:, 3] == 0).any():
        content = image[..., 3] > tolerance
    else:
        reference = image[0, 0].astype(np.int16)
        content = (np.abs(image.astype(np.int16) - reference).max(axis=2) > tolerance)
    rows = np.flatnonzero(content.any(axis=1))
    cols = np.flatnonzero(content.any(axis=0))
    if rows.size == 0 or cols.size == 0:
        return None
    rect = EditRect(int(cols[0]), int(rows[0]), int(cols[-1] - cols[0] + 1), int(rows[-1] - rows[0] + 1))
    if (rect.x, rect.y, rect.w, rect.h) == (0, 0, width, height):
        return None
    return rect


def border_color(image: np.ndarray) -> Rgb:
    """Most frequent opaque colour on the image border (a background guess)."""
    image = _require_rgba(image)
    border = np.concatenate(
        (image[0], image[-1], image[1:-1, 0], image[1:-1, -1]), axis=0
    )
    opaque = border[border[:, 3] > 0]
    pixels = (opaque if opaque.size else border)[:, :3]
    packed = (
        pixels[:, 0].astype(np.uint32) << 16
        | pixels[:, 1].astype(np.uint32) << 8
        | pixels[:, 2].astype(np.uint32)
    )
    values, counts = np.unique(packed, return_counts=True)
    value = int(values[int(np.argmax(counts))])
    return (value >> 16) & 255, (value >> 8) & 255, value & 255


def square_padding(width: int, height: int) -> tuple[int, int, int, int]:
    """Margins (left, top, right, bottom) that centre the image in a square."""
    width, height = _int(width, "width"), _int(height, "height")
    side = max(width, height)
    horizontal, vertical = side - width, side - height
    return horizontal // 2, vertical // 2, horizontal - horizontal // 2, vertical - vertical // 2
