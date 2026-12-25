"""Geometry.

The service argument supplies graph maps, membership state and mutation guards.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QRectF

from screen_selector.selector.domain.features import ImagePrimitiveFeature
from screen_selector.selector.domain.models import ScreenElement

if TYPE_CHECKING:
    from ..selection_area_service import SelectionAreaService


def union_rect_for_subjects(
    service: SelectionAreaService,
    element_ids: Sequence[str],
    feature_ids: Sequence[str],
) -> QRectF | None:
    rects: list[QRectF] = []
    for element_id in element_ids:
        element = service.elements_map.get(element_id)
        if isinstance(element, ScreenElement):
            rects.append(
                QRectF(
                    float(element.x1),
                    float(element.y1),
                    max(0.0, float(element.width)),
                    max(0.0, float(element.height)),
                )
            )
    for feature_id in feature_ids:
        feature = service.features_map.get(feature_id)
        if isinstance(feature, ImagePrimitiveFeature):
            feature_rect = _feature_rect_for_union(feature)
            if feature_rect is not None:
                rects.append(feature_rect)
    return _union_rects(rects)


def geometry_contexts_for_subjects(
    service: SelectionAreaService,
    element_ids: Sequence[str],
    feature_ids: Sequence[str],
) -> set[tuple[str, str]]:
    contexts: set[tuple[str, str]] = set()
    for element_id in element_ids:
        element = service.elements_map.get(element_id)
        if not isinstance(element, ScreenElement):
            continue
        geometry = element.geometry_v1
        if not geometry.source_revision:
            raise ValueError(f"Element {element.id!r} has no geometry source revision.")
        contexts.add((geometry.coordinate_space, geometry.source_revision))
    for feature_id in feature_ids:
        feature = service.features_map.get(feature_id)
        if not isinstance(feature, ImagePrimitiveFeature):
            continue
        geometry = getattr(feature, "geometry", None)
        geometry_v1 = getattr(geometry, "geometry_v1", None)
        if geometry_v1 is None or not geometry_v1.source_revision:
            raise ValueError(f"Feature {feature.id!r} has no geometry source revision.")
        contexts.add((geometry_v1.coordinate_space, geometry_v1.source_revision))
    return contexts


def _clean_ids(ids: Iterable[str] | None) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for raw_id in ids or []:
        item = str(raw_id or "").strip()
        if not item or item in seen:
            continue
        result.append(item)
        seen.add(item)
    return result


def _rect_from_bbox(bbox: Mapping[str, Any] | Sequence[Any] | QRectF) -> QRectF | None:
    if isinstance(bbox, QRectF):
        return QRectF(bbox)
    if isinstance(bbox, Mapping):
        if {"x", "y", "w", "h"}.issubset(set(bbox.keys())):
            return QRectF(
                float(bbox.get("x") or 0),
                float(bbox.get("y") or 0),
                float(bbox.get("w") or 0),
                float(bbox.get("h") or 0),
            )
        if {"x", "y", "width", "height"}.issubset(set(bbox.keys())):
            return QRectF(
                float(bbox.get("x") or 0),
                float(bbox.get("y") or 0),
                float(bbox.get("width") or 0),
                float(bbox.get("height") or 0),
            )
        if {"x1", "y1", "x2", "y2"}.issubset(set(bbox.keys())):
            x1 = float(bbox.get("x1") or 0)
            y1 = float(bbox.get("y1") or 0)
            x2 = float(bbox.get("x2") or 0)
            y2 = float(bbox.get("y2") or 0)
            return QRectF(x1, y1, x2 - x1, y2 - y1)
    if all(hasattr(bbox, name) for name in ("x", "y", "width", "height")):
        return QRectF(
            _numeric_attr(bbox, "x"),
            _numeric_attr(bbox, "y"),
            _numeric_attr(bbox, "width"),
            _numeric_attr(bbox, "height"),
        )
    if isinstance(bbox, Sequence) and len(bbox) == 4:
        x, y, w, h = bbox
        return QRectF(float(x or 0), float(y or 0), float(w or 0), float(h or 0))
    return None


def _numeric_attr(subject: object, name: str) -> float:
    value = getattr(subject, name)
    if callable(value):
        value = value()
    return float(value or 0)


def _union_rects(rects: Sequence[QRectF]) -> QRectF | None:
    valid = [rect for rect in rects if rect.width() >= 0 and rect.height() >= 0]
    if not valid:
        return None
    left = min(rect.left() for rect in valid)
    top = min(rect.top() for rect in valid)
    right = max(rect.right() for rect in valid)
    bottom = max(rect.bottom() for rect in valid)
    return QRectF(left, top, right - left, bottom - top)


def _feature_rect_for_union(feature: ImagePrimitiveFeature) -> QRectF | None:
    geometry = getattr(feature, "geometry", None)
    if geometry is not None:
        return QRectF(
            float(getattr(geometry, "x", 0) or 0),
            float(getattr(geometry, "y", 0) or 0),
            max(0.0, float(getattr(geometry, "w", 0) or 0)),
            max(0.0, float(getattr(geometry, "h", 0) or 0)),
        )
    point = getattr(feature, "point", None) or getattr(feature, "target_point", None)
    if point is None:
        return None
    return QRectF(float(point.x), float(point.y), 1.0, 1.0)


def _rect_to_log_payload(rect: QRectF) -> dict[str, int]:
    return {
        "x": int(round(rect.x())),
        "y": int(round(rect.y())),
        "w": int(round(rect.width())),
        "h": int(round(rect.height())),
    }
