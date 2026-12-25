"""ROI helpers for action-point driven CV."""

from __future__ import annotations

from dataclasses import dataclass

from ..domain.coordinates import CAPTURE_FRAME_PX, Point, Rect


@dataclass(frozen=True)
class ActionRoiConfig:
    size_px: int = 192
    min_size_px: int = 32


def build_click_roi(
    point: Point,
    *,
    frame_width: int,
    frame_height: int,
    config: ActionRoiConfig | None = None,
) -> Rect:
    if point.space != CAPTURE_FRAME_PX:
        raise ValueError(f"Action ROI expects capture_frame_px, got {point.space!r}")
    cfg = config or ActionRoiConfig()
    size = max(int(cfg.min_size_px), int(cfg.size_px))
    width = max(1, int(frame_width))
    height = max(1, int(frame_height))
    roi_w = min(size, width)
    roi_h = min(size, height)
    x = int(round(point.x - roi_w / 2))
    y = int(round(point.y - roi_h / 2))
    x = max(0, min(x, width - roi_w))
    y = max(0, min(y, height - roi_h))
    return Rect(x, y, roi_w, roi_h, CAPTURE_FRAME_PX)
