"""Qt-free exact source contracts shared by frame consumers."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from functools import singledispatch
import math
from typing import Any, Mapping

from runtime.inspection.contracts import FrameReference
from runtime.portable_values import freeze_portable_mapping, valid_code

SOURCE_CONTRACT_VERSION = "1.0"


class SourceError(ValueError):
    """Base error for source configuration or lifecycle."""


class SourceContractError(SourceError):
    """A source value object is malformed or inconsistent."""


class SourceUnavailableError(SourceError):
    """The exact source cannot be opened by its owner."""


class SourceReadError(SourceError):
    """Only an explicit machine-readable refusal may reach program history and agent notices."""

    def __init__(self, code: str):
        self.code = code if valid_code(code) else "source_error"
        super().__init__(self.code)


class SourceKind(str, Enum):
    CURRENT_IMAGE = "current_image"
    PROJECT_ARTIFACT = "project_artifact"
    IMAGE_SERIES = "image_series"
    VIDEO = "video"
    RECORDED_TIMELINE = "recorded_timeline"
    MONITOR = "monitor"
    WINDOW = "window"
    REGION = "region"

    @property
    def is_live(self) -> bool:
        return self in {
            SourceKind.MONITOR,
            SourceKind.WINDOW,
            SourceKind.REGION,
        }

    @property
    def is_seekable(self) -> bool:
        return self in {
            SourceKind.IMAGE_SERIES,
            SourceKind.VIDEO,
            SourceKind.RECORDED_TIMELINE,
        }


class BackpressurePolicy(str, Enum):
    REJECT = "reject"
    DROP_OLDEST = "drop_oldest"
    DROP_NEWEST = "drop_newest"


class SourceTimingMode(str, Enum):
    NATIVE = "native"
    FIXED_FPS = "fixed_fps"
    FASTEST = "fastest"


def _required_text(value: object, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise SourceContractError(f"{field_name} must be a non-empty string")
    return value.strip()


def _positive_int(value: object, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise SourceContractError(f"{field_name} must be a positive integer")
    return value


def _non_negative_int(value: object, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise SourceContractError(
            f"{field_name} must be a non-negative integer"
        )
    return value


def _mapping_copy(value: Mapping[str, Any], field_name: str) -> Mapping[str, Any]:
    return freeze_portable_mapping(value, field_name, error_type=SourceContractError)


@dataclass(frozen=True, slots=True)
class SourceRect:
    """Rectangle in the declared coordinate space."""

    left: int
    top: int
    width: int
    height: int

    def __post_init__(self) -> None:
        if isinstance(self.left, bool) or not isinstance(self.left, int):
            raise SourceContractError("left must be an integer")
        if isinstance(self.top, bool) or not isinstance(self.top, int):
            raise SourceContractError("top must be an integer")
        object.__setattr__(self, "width", _positive_int(self.width, "width"))
        object.__setattr__(self, "height", _positive_int(self.height, "height"))


@dataclass(frozen=True, slots=True)
class CoordinateSpace:
    """Exact raster coordinate system resolved before source start."""

    coordinate_space_id: str
    revision: str
    width: int
    height: int
    origin: str = "top_left"
    unit: str = "physical_pixel"

    def __post_init__(self) -> None:
        for field_name in ("coordinate_space_id", "revision", "origin", "unit"):
            object.__setattr__(
                self,
                field_name,
                _required_text(getattr(self, field_name), field_name),
            )
        object.__setattr__(self, "width", _positive_int(self.width, "width"))
        object.__setattr__(self, "height", _positive_int(self.height, "height"))


@dataclass(frozen=True, slots=True)
class SourceSpec:
    """Immutable, fully resolved input snapshot for one source session."""

    source_id: str
    kind: SourceKind
    source_ref: str
    source_revision: str
    coordinate_space: CoordinateSpace
    color_space: str = "BGRA"
    roi: SourceRect | None = None
    timing: SourceTimingMode = SourceTimingMode.NATIVE
    fixed_fps: float | None = None
    backpressure: BackpressurePolicy = BackpressurePolicy.REJECT
    queue_capacity: int = 4
    details: Mapping[str, Any] = field(default_factory=dict)
    contract_version: str = SOURCE_CONTRACT_VERSION

    def __post_init__(self) -> None:
        for field_name in (
            "source_id",
            "source_ref",
            "source_revision",
            "color_space",
            "contract_version",
        ):
            object.__setattr__(
                self,
                field_name,
                _required_text(getattr(self, field_name), field_name),
            )
        try:
            kind = SourceKind(self.kind)
        except (TypeError, ValueError) as exc:
            raise SourceContractError(f"unknown source kind: {self.kind}") from exc
        try:
            timing = SourceTimingMode(self.timing)
        except (TypeError, ValueError) as exc:
            raise SourceContractError(f"unknown timing mode: {self.timing}") from exc
        try:
            backpressure = BackpressurePolicy(self.backpressure)
        except (TypeError, ValueError) as exc:
            raise SourceContractError(
                f"unknown backpressure policy: {self.backpressure}"
            ) from exc
        object.__setattr__(self, "kind", kind)
        object.__setattr__(self, "timing", timing)
        object.__setattr__(self, "backpressure", backpressure)
        object.__setattr__(
            self,
            "queue_capacity",
            _positive_int(self.queue_capacity, "queue_capacity"),
        )
        if not isinstance(self.coordinate_space, CoordinateSpace):
            raise SourceContractError(
                "coordinate_space must be a CoordinateSpace"
            )
        if self.roi is not None:
            if not isinstance(self.roi, SourceRect):
                raise SourceContractError("roi must be a SourceRect")
            if (
                self.roi.left < 0
                or self.roi.top < 0
                or self.roi.left + self.roi.width > self.coordinate_space.width
                or self.roi.top + self.roi.height > self.coordinate_space.height
            ):
                raise SourceContractError(
                    "roi must stay inside the declared coordinate space"
                )
        if timing is SourceTimingMode.FIXED_FPS:
            if (
                isinstance(self.fixed_fps, bool)
                or not isinstance(self.fixed_fps, (int, float))
                or not math.isfinite(self.fixed_fps)
                or float(self.fixed_fps) <= 0.0
            ):
                raise SourceContractError(
                    "fixed_fps timing requires a finite positive fixed_fps"
                )
            object.__setattr__(self, "fixed_fps", float(self.fixed_fps))
        elif self.fixed_fps is not None:
            raise SourceContractError(
                "fixed_fps is allowed only when timing is fixed_fps"
            )
        if kind.is_live and timing is SourceTimingMode.FASTEST:
            raise SourceContractError("live sources cannot use fastest timing")
        object.__setattr__(self, "details", _mapping_copy(self.details, "details"))


def frame_checksum(pixels: bytes | memoryview) -> str:
    """XXH3-128 of the exact frame bytes. Authentication belongs to the channel."""
    from xxhash import xxh3_128_hexdigest

    return xxh3_128_hexdigest(pixels)


@singledispatch
def pixel_owner_valid(owner) -> bool:
    """Native buffer adapters register a live check for their read-only allocations."""
    return isinstance(owner, bytes)


@dataclass(frozen=True, slots=True)
class SourceFrame:
    """A frame backed by bytes or a read-only view with a checkable lifetime."""

    frame_ref: FrameReference
    width: int
    height: int
    stride: int
    pixel_format: str
    pixels: bytes | memoryview
    metadata: Mapping[str, Any] = field(default_factory=dict)
    _pixel_checksum: str | None = field(default=None, init=False, repr=False, compare=False)

    @property
    def pixels_valid(self) -> bool:
        """A cached digest cannot establish that a borrowed allocation is still valid."""
        owner = self.pixels
        if isinstance(owner, memoryview):
            try:
                owner = owner.obj
            except ValueError:  # A released memoryview no longer exposes its owner.
                return False
        return pixel_owner_valid(owner)

    @property
    def pixel_checksum(self) -> str:
        """Cache only a locally computed checksum. Replacing the pixels resets it."""
        digest = self._pixel_checksum
        if digest is None:
            digest = frame_checksum(self.pixels)
            object.__setattr__(self, "_pixel_checksum", digest)
        return digest

    def __post_init__(self) -> None:
        if not isinstance(self.frame_ref, FrameReference):
            raise SourceContractError("frame_ref must be a FrameReference")
        width = _positive_int(self.width, "width")
        height = _positive_int(self.height, "height")
        stride = _positive_int(self.stride, "stride")
        data = self.pixels
        if not self.pixels_valid:
            raise SourceContractError("invalid pixel owner")
        if not isinstance(data, bytes) and not (
            isinstance(data, memoryview) and data.readonly and data.c_contiguous
            and data.ndim == 1 and data.format == "B"
        ):
            raise SourceContractError("pixels must have immutable storage")
        if len(self.pixels) < stride * height:
            raise SourceContractError(
                f"frame buffer is too small: {len(self.pixels)} < {stride * height}"
            )
        object.__setattr__(self, "width", width)
        object.__setattr__(self, "height", height)
        object.__setattr__(self, "stride", stride)
        object.__setattr__(
            self, "pixel_format", _required_text(self.pixel_format, "pixel_format")
        )
        object.__setattr__(
            self, "metadata", _mapping_copy(self.metadata, "metadata")
        )


@dataclass(frozen=True, slots=True)
class SourceGap:
    session_id: str
    source_id: str
    sequence: int
    reason: str
    detail: str

    def __post_init__(self) -> None:
        for field_name in ("session_id", "source_id", "reason", "detail"):
            object.__setattr__(
                self,
                field_name,
                _required_text(getattr(self, field_name), field_name),
            )
        object.__setattr__(
            self, "sequence", _non_negative_int(self.sequence, "sequence")
        )


__all__ = [
    "SOURCE_CONTRACT_VERSION",
    "BackpressurePolicy",
    "CoordinateSpace",
    "SourceError",
    "SourceFrame",
    "SourceGap",
    "SourceKind",
    "SourceRect",
    "SourceSpec",
    "SourceUnavailableError",
    "SourceTimingMode",
    "SourceContractError",
    "frame_checksum",
]
