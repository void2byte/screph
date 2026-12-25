"""Canvas annotation frame snapshots for the pixel magnifier."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QRectF


@dataclass(frozen=True)
class MagnifierOverlaySnapshot:
    existing_frames: tuple[QRectF, ...] = ()
    draft_frames: tuple[QRectF, ...] = ()


class CanvasMagnifierOverlayProvider:
    def __init__(self, *, canvas_view) -> None:
        self._canvas_view = canvas_view

    def bind_canvas_view(self, canvas_view) -> None:
        if canvas_view is None:
            raise ValueError("canvas_view is required")
        self._canvas_view = canvas_view

    def snapshot(self) -> MagnifierOverlaySnapshot:
        existing = []
        # The pane already owns the current source/visibility projection.
        # Pixel inspection must not re-run domain filters for every mouse move.
        for element in self._canvas_view.elements_to_draw.values():
            rect = QRectF(
                float(element.x1),
                float(element.y1),
                float(element.x2) - float(element.x1),
                float(element.y2) - float(element.y1),
            ).normalized()
            if not rect.isEmpty():
                existing.append(rect)

        for feature in self._canvas_view.features_to_draw.values():
            rect = _feature_rect(feature)
            if rect is not None and not rect.isEmpty():
                existing.append(rect)

        draft = []
        region_payload = getattr(self._canvas_view, "region_draft_overlay", {})
        region_rect = _draft_rect(region_payload)
        if region_rect is not None and not region_rect.isEmpty():
            draft.append(region_rect)

        return MagnifierOverlaySnapshot(
            existing_frames=tuple(existing),
            draft_frames=tuple(draft),
        )


def _feature_rect(feature) -> QRectF | None:
    geometry = getattr(feature, "geometry", None)
    bbox = getattr(geometry, "bbox", None)
    if not isinstance(bbox, dict):
        return None
    try:
        return QRectF(
            float(bbox["x"]),
            float(bbox["y"]),
            float(bbox["w"]),
            float(bbox["h"]),
        ).normalized()
    except (KeyError, TypeError, ValueError):
        return None


def _draft_rect(payload) -> QRectF | None:
    if isinstance(payload, QRectF):
        return QRectF(payload).normalized()
    if not isinstance(payload, dict):
        return _feature_rect(payload)
    bbox = payload.get("bbox")
    if isinstance(bbox, dict):
        try:
            return QRectF(
                float(bbox["x"]),
                float(bbox["y"]),
                float(bbox["w"]),
                float(bbox["h"]),
            ).normalized()
        except (KeyError, TypeError, ValueError):
            return None
    rect = payload.get("rect")
    if isinstance(rect, QRectF):
        return QRectF(rect).normalized()
    points = list(payload.get("points") or [])
    preview = payload.get("preview")
    if preview is not None:
        points.append(preview)
    coordinates = []
    for point in points:
        try:
            if hasattr(point, "x") and hasattr(point, "y"):
                coordinates.append((float(point.x()), float(point.y())))
            else:
                coordinates.append((float(point[0]), float(point[1])))
        except (IndexError, TypeError, ValueError):
            continue
    if not coordinates:
        return None
    xs = [point[0] for point in coordinates]
    ys = [point[1] for point in coordinates]
    return QRectF(
        min(xs),
        min(ys),
        max(xs) - min(xs),
        max(ys) - min(ys),
    ).normalized()
