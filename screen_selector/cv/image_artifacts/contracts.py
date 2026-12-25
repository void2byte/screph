"""Closed image-view format; coordinates are frozen in source pixel space."""

from __future__ import annotations

from dataclasses import dataclass
import re

FORMAT = "screph.image-view.v1"
MIME = "application/vnd.screph.image-view+json"
SUFFIX = ".image.json"
OBJECTS_DIR = "image_objects"
MAX_PIXELS = 64 * 1024 * 1024
MAX_ENCODED_BYTES = 256 * 1024 * 1024
MAX_DESCRIPTOR_BYTES = 4096
MAX_DEPTH = 8
_HASH = re.compile(r"sha256:[0-9a-f]{64}\Z")
_FILE = re.compile(r"[0-9a-f]{64}(?:\.png|\.image\.json)\Z")


def digest_value(value: object) -> str:
    if not isinstance(value, str) or _HASH.fullmatch(value) is None:
        raise ValueError("Image reference requires a typed lowercase SHA-256")
    return value


def _keys(data: object, expected: set[str]) -> dict:
    if not isinstance(data, dict) or set(data) != expected:
        raise ValueError("Invalid image-view fields")
    return data


@dataclass(frozen=True)
class ImageDependency:
    file: str
    sha256: str

    def __post_init__(self) -> None:
        digest_value(self.sha256)
        if not isinstance(self.file, str) or _FILE.fullmatch(self.file) is None:
            raise ValueError(
                "Image dependencies must be sibling content-addressed files"
            )
        if self.file.split(".", 1)[0] != self.sha256.removeprefix("sha256:"):
            raise ValueError("Image dependency name and digest disagree")

    def to_dict(self) -> dict:
        return {"file": self.file, "sha256": self.sha256}

    @classmethod
    def from_dict(cls, data: object) -> ImageDependency:
        return cls(**_keys(data, {"file", "sha256"}))


@dataclass(frozen=True)
class ImageView:
    source: ImageDependency
    window_px: tuple[int, int, int, int]
    color_mode: str
    alpha: ImageDependency | None
    rgba_sha256: str

    def __post_init__(self) -> None:
        if len(self.window_px) != 4 or any(type(v) is not int for v in self.window_px):
            raise ValueError("Image window must contain four integer pixel coordinates")
        x, y, w, h = self.window_px
        if min(x, y) < 0 or min(w, h) <= 0 or w * h > MAX_PIXELS:
            raise ValueError("Image window is empty, negative or too large")
        if not isinstance(self.color_mode, str) or self.color_mode not in {
            "rgba",
            "rgb",
            "grayscale",
        }:
            raise ValueError("Unknown image-view color operation")
        digest_value(self.rgba_sha256)

    def to_dict(self) -> dict:
        return {
            "format": FORMAT,
            "source": self.source.to_dict(),
            "window_px": dict(zip(("x", "y", "w", "h"), self.window_px)),
            "color_mode": self.color_mode,
            "alpha": self.alpha.to_dict() if self.alpha is not None else None,
            "rgba_sha256": self.rgba_sha256,
        }

    @classmethod
    def from_dict(cls, data: object) -> ImageView:
        data = _keys(
            data,
            {"format", "source", "window_px", "color_mode", "alpha", "rgba_sha256"},
        )
        if data["format"] != FORMAT:
            raise ValueError("Unsupported image-view format")
        window = _keys(data["window_px"], {"x", "y", "w", "h"})
        return cls(
            source=ImageDependency.from_dict(data["source"]),
            window_px=tuple(window[key] for key in ("x", "y", "w", "h")),
            color_mode=data["color_mode"],
            alpha=(
                ImageDependency.from_dict(data["alpha"])
                if data["alpha"] is not None
                else None
            ),
            rgba_sha256=data["rgba_sha256"],
        )
