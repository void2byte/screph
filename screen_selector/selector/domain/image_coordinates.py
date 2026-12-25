"""Shared image coordinate context and transforms for selector canvas data."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Mapping



COORDINATE_SPACE_ALIASES: dict[str, str] = {
    "screenshot": "screenshot_raw_px",
    "screenshot_raw_px": "screenshot_raw_px",
    "canvas": "canvas_logical_px",
    "canvas_logical_px": "canvas_logical_px",
    "screen": "screen_physical_px",
    "screen_physical_px": "screen_physical_px",
    "screen_logical_px": "screen_logical_px",
    "window": "window_logical_px",
    "window_logical_px": "window_logical_px",
    "window_client_logical_px": "window_client_logical_px",
}


def normalize_coordinate_space(value: str | None) -> str:
    return COORDINATE_SPACE_ALIASES.get(
        str(value or "").strip().lower(),
        "screenshot_raw_px",
    )


def _copy_dict(value: Mapping[str, Any] | None) -> dict[str, Any]:
    return dict(value or {}) if isinstance(value, Mapping) else {}


def _positive_float(value: Any, default: float = 1.0) -> float:
    try:
        result = float(value)
    except Exception:
        result = float(default)
    return result if result > 0 else float(default)


def _int_pair_from_rect(value: Mapping[str, Any] | None) -> tuple[int, int] | None:
    payload = _copy_dict(value)
    if not payload:
        return None
    return int(payload.get("x", 0) or 0), int(payload.get("y", 0) or 0)


@dataclass(frozen=True)
class CanvasImageContext:
    """Stable context for image-space coordinates used by the selector canvas."""

    source_screenshot_id: str = ""
    source_image_ref: str = ""
    source_image_sha256: str = ""
    raw_size_px: dict[str, int] = field(default_factory=dict)
    device_pixel_ratio: float = 1.0
    capture_origin: dict[str, int] = field(default_factory=lambda: {"x": 0, "y": 0})
    coordinate_origin: str = "top_left"
    logical_window_rect: dict[str, Any] = field(default_factory=dict)
    window_client_logical_rect: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def empty(cls) -> "CanvasImageContext":
        return cls()

    @classmethod
    def from_capture_context(
        cls,
        capture_context: Mapping[str, Any] | None,
        *,
        image_size_px: Mapping[str, Any] | None = None,
    ) -> "CanvasImageContext":
        payload = _copy_dict(capture_context)
        size = _copy_dict(payload.get("raw_size_px"))
        if not size:
            size = _copy_dict(image_size_px)
        raw_size_px = {
            "w": int(size.get("w", size.get("width", 0)) or 0),
            "h": int(size.get("h", size.get("height", 0)) or 0),
        }
        origin = _copy_dict(payload.get("capture_origin"))
        capture_origin = {
            "x": int(origin.get("x", 0) or 0),
            "y": int(origin.get("y", 0) or 0),
        }
        source_hash = str(
            payload.get("source_image_sha256")
            or payload.get("source_image_hash")
            or ""
        )
        metadata = {
            key: value
            for key, value in payload.items()
            if key
            not in {
                "source_screenshot_id",
                "source_image_ref",
                "source_image_sha256",
                "source_image_hash",
                "raw_size_px",
                "device_pixel_ratio",
                "display_scale_factor",
                "coordinate_origin",
                "capture_origin",
                "logical_window_rect",
                "window_client_logical_rect",
            }
        }
        return cls(
            source_screenshot_id=str(payload.get("source_screenshot_id") or ""),
            source_image_ref=str(payload.get("source_image_ref") or ""),
            source_image_sha256=source_hash,
            raw_size_px=raw_size_px,
            device_pixel_ratio=_positive_float(
                payload.get("device_pixel_ratio", payload.get("display_scale_factor", 1.0))
            ),
            capture_origin=capture_origin,
            coordinate_origin=str(payload.get("coordinate_origin") or "top_left"),
            logical_window_rect=_copy_dict(payload.get("logical_window_rect")),
            window_client_logical_rect=_copy_dict(
                payload.get("window_client_logical_rect")
            ),
            metadata=metadata,
        )

    @classmethod
    def from_image_size(
        cls,
        *,
        width: int,
        height: int,
        capture_context: Mapping[str, Any] | None = None,
    ) -> "CanvasImageContext":
        return cls.from_capture_context(
            capture_context,
            image_size_px={"w": int(width or 0), "h": int(height or 0)},
        )

    def to_capture_context(self) -> dict[str, Any]:
        payload = dict(self.metadata or {})
        payload.update(
            {
                "source_screenshot_id": self.source_screenshot_id,
                "source_image_ref": self.source_image_ref,
                "source_image_hash": self.source_image_sha256,
                "raw_size_px": dict(self.raw_size_px or {}),
                "device_pixel_ratio": float(self.device_pixel_ratio or 1.0),
                "display_scale_factor": float(self.device_pixel_ratio or 1.0),
                "coordinate_origin": self.coordinate_origin or "top_left",
                "capture_origin": dict(self.capture_origin or {}),
                "logical_window_rect": dict(self.logical_window_rect or {}),
                "window_client_logical_rect": dict(
                    self.window_client_logical_rect or {}
                ),
            }
        )
        return payload

    def coordinate_contract(self) -> dict[str, Any]:
        return {
            "space": "screenshot_raw_px",
            "units": "px",
            "origin": self.coordinate_origin or "top_left",
            "source_screenshot_id": self.source_screenshot_id,
            "source_image_ref": self.source_image_ref,
            "source_image_sha256": self.source_image_sha256,
            "raw_size_px": dict(self.raw_size_px or {}),
        }

    def transform_xy(
        self,
        x: int,
        y: int,
        *,
        source_space: str,
        target_space: str,
    ) -> tuple[int, int]:
        return transform_xy_between_spaces(
            x,
            y,
            source_space=source_space,
            target_space=target_space,
            capture_context=self.to_capture_context(),
        )

    def transform_bbox(
        self,
        bbox: Mapping[str, Any],
        *,
        source_space: str = "screenshot_raw_px",
        target_space: str,
    ) -> dict[str, int]:
        return transform_bbox_between_spaces(
            bbox,
            source_space=source_space,
            target_space=target_space,
            capture_context=self.to_capture_context(),
        )




def transform_bbox_between_spaces(
    payload: Mapping[str, Any],
    *,
    source_space: str = "screenshot_raw_px",
    target_space: str,
    capture_context: Mapping[str, Any] | None,
) -> dict[str, int]:
    bbox = _copy_dict(payload)
    x = int(bbox.get("x", bbox.get("x1", 0)) or 0)
    y = int(bbox.get("y", bbox.get("y1", 0)) or 0)
    w = int(bbox.get("w", bbox.get("width", 0)) or 0)
    h = int(bbox.get("h", bbox.get("height", 0)) or 0)
    x1, y1 = transform_xy_between_spaces(
        x,
        y,
        source_space=source_space,
        target_space=target_space,
        capture_context=capture_context,
    )
    x2, y2 = transform_xy_between_spaces(
        x + w,
        y + h,
        source_space=source_space,
        target_space=target_space,
        capture_context=capture_context,
    )
    return {
        "x": int(x1),
        "y": int(y1),
        "w": max(0, int(x2 - x1)),
        "h": max(0, int(y2 - y1)),
    }


def transform_xy_between_spaces(
    x: int,
    y: int,
    *,
    source_space: str,
    target_space: str,
    capture_context: Mapping[str, Any] | None,
) -> tuple[int, int]:
    normalized_source = normalize_coordinate_space(source_space)
    normalized_target = normalize_coordinate_space(target_space)
    if normalized_source == normalized_target:
        return int(x), int(y)

    payload = _copy_dict(capture_context)
    raw_x = float(x)
    raw_y = float(y)
    dpr = _positive_float(
        payload.get("device_pixel_ratio", payload.get("display_scale_factor", 1.0))
    )
    origin_payload = _copy_dict(payload.get("capture_origin"))
    origin_x = int(origin_payload.get("x", 0) or 0)
    origin_y = int(origin_payload.get("y", 0) or 0)

    if normalized_source == "screen_physical_px":
        raw_x -= float(origin_x)
        raw_y -= float(origin_y)
    elif normalized_source == "screen_logical_px":
        raw_x = (raw_x * dpr) - float(origin_x)
        raw_y = (raw_y * dpr) - float(origin_y)
    elif normalized_source == "window_logical_px":
        window_origin = _int_pair_from_rect(payload.get("logical_window_rect"))
        if window_origin is None:
            return int(round(raw_x)), int(round(raw_y))
        raw_x = ((raw_x + float(window_origin[0])) * dpr) - float(origin_x)
        raw_y = ((raw_y + float(window_origin[1])) * dpr) - float(origin_y)
    elif normalized_source == "window_client_logical_px":
        window_origin = _int_pair_from_rect(payload.get("window_client_logical_rect"))
        if window_origin is None:
            return int(round(raw_x)), int(round(raw_y))
        raw_x = ((raw_x + float(window_origin[0])) * dpr) - float(origin_x)
        raw_y = ((raw_y + float(window_origin[1])) * dpr) - float(origin_y)

    if normalized_target in {"screenshot_raw_px", "canvas_logical_px"}:
        return int(round(raw_x)), int(round(raw_y))
    if normalized_target == "screen_physical_px":
        return int(round(raw_x + float(origin_x))), int(round(raw_y + float(origin_y)))
    if normalized_target == "screen_logical_px":
        return (
            int(round((raw_x + float(origin_x)) / dpr)),
            int(round((raw_y + float(origin_y)) / dpr)),
        )
    if normalized_target == "window_logical_px":
        window_origin = _int_pair_from_rect(payload.get("logical_window_rect"))
        if window_origin is None:
            return int(round(raw_x)), int(round(raw_y))
        return (
            int(round(((raw_x + float(origin_x)) / dpr) - float(window_origin[0]))),
            int(round(((raw_y + float(origin_y)) / dpr) - float(window_origin[1]))),
        )
    if normalized_target == "window_client_logical_px":
        window_origin = _int_pair_from_rect(payload.get("window_client_logical_rect"))
        if window_origin is None:
            return int(round(raw_x)), int(round(raw_y))
        return (
            int(round(((raw_x + float(origin_x)) / dpr) - float(window_origin[0]))),
            int(round(((raw_y + float(origin_y)) / dpr) - float(window_origin[1]))),
        )
    return int(round(raw_x)), int(round(raw_y))
