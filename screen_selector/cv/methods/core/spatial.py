from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

import cv2
import numpy as np
from vision.calibration.mapping import PixelMapping


SPATIAL_STATE_DATA_KEY = "spatial"
FRAME_SOURCE_IDENTITY_DATA_KEY = "source_identity"


def normalize_source_identity(
    data: dict[str, Any] | None,
) -> tuple[tuple[str, str], ...]:
    payload = dict(data or {})
    raw = payload.get(FRAME_SOURCE_IDENTITY_DATA_KEY)
    if isinstance(raw, dict):
        return tuple(
            sorted(
                (str(key), str(value))
                for key, value in raw.items()
                if value not in ("", None)
            )
        )
    if raw not in ("", None):
        return (("identity", str(raw)),)
    fallback = {
        key: payload.get(key)
        for key in (
            "canonical_source_ref",
            "source_revision",
            "context_revision",
        )
        if payload.get(key) not in ("", None)
    }
    return tuple(
        sorted((str(key), str(value)) for key, value in fallback.items())
    )


def image_shape(value: Any) -> tuple[int, ...]:
    shape = getattr(value, "shape", None)
    if not isinstance(shape, tuple):
        return ()
    result: list[int] = []
    for item in shape:
        try:
            result.append(int(item))
        except Exception:
            return ()
    return tuple(result)


def _matrix3(value: Any | None = None) -> np.ndarray:
    if value is None:
        return np.eye(3, dtype=np.float64)
    array = np.asarray(value, dtype=np.float64)
    if array.shape != (3, 3):
        raise ValueError(f"Expected a 3x3 spatial matrix, got shape {array.shape!r}.")
    return array


def _matrix_to_data(value: Any) -> list[list[float]]:
    matrix = _matrix3(value)
    return [[float(matrix[row, col]) for col in range(3)] for row in range(3)]


def _shape_to_data(value: Iterable[Any] | None) -> list[int]:
    result: list[int] = []
    for item in tuple(value or ()):
        try:
            result.append(int(item))
        except Exception:
            return []
    return result


def _shape_hw(value: Iterable[Any] | None) -> tuple[int, int]:
    shape = _shape_to_data(value)
    if len(shape) < 2:
        return 0, 0
    height = int(shape[0])
    width = int(shape[1])
    if height <= 0 or width <= 0:
        return 0, 0
    return height, width


def transform_points(points: Any, matrix: Any) -> np.ndarray:
    if isinstance(matrix, PixelMapping):
        return matrix.map_points(points)
    array = np.asarray(points, dtype=np.float64)
    if array.size == 0:
        return np.asarray(array, dtype=np.float64)
    if array.ndim == 1:
        if array.shape[0] < 2:
            raise ValueError("Expected point coordinates with at least x and y.")
        leading_shape: tuple[int, ...] = ()
        coords = array[:2].reshape(1, 2)
    else:
        if array.shape[-1] < 2:
            raise ValueError("Expected point coordinates with x and y in the last axis.")
        leading_shape = tuple(array.shape[:-1])
        coords = array[..., :2].reshape(-1, 2)

    mat = _matrix3(matrix)
    homogeneous = np.concatenate(
        [coords, np.ones((coords.shape[0], 1), dtype=np.float64)],
        axis=1,
    )
    mapped = (mat @ homogeneous.T).T
    denom = mapped[:, 2:3]
    safe_denom = np.where(np.abs(denom) < 1e-12, 1.0, denom)
    result = mapped[:, :2] / safe_denom
    if not leading_shape:
        return result[0]
    return result.reshape(*leading_shape, 2)


def _coordinate_dtype(value: Any) -> np.dtype | None:
    try:
        dtype = np.asarray(value).dtype
    except Exception:
        return None
    if np.issubdtype(dtype, np.integer) or np.issubdtype(dtype, np.floating):
        return dtype
    return None


def _coerce_coordinates_like(value: np.ndarray, source: Any, *, round_values: bool = False) -> np.ndarray:
    dtype = _coordinate_dtype(source)
    if dtype is None:
        return np.rint(value).astype(np.int32) if round_values else value
    if np.issubdtype(dtype, np.integer):
        return np.rint(value).astype(dtype)
    if round_values:
        value = np.rint(value)
    return value.astype(dtype, copy=False)


def remap_contour(contour: Any, matrix: Any, *, round_values: bool = True) -> np.ndarray:
    if isinstance(matrix, PixelMapping):
        source = np.asarray(contour)
        mapped = matrix.map_polyline(source.reshape(-1, 2), closed=True)
        if source.ndim == 3 and source.shape[1:] == (1, 2):
            mapped = mapped.reshape(-1, 1, 2)
    else:
        mapped = transform_points(contour, matrix)
    return _coerce_coordinates_like(mapped, contour, round_values=round_values)


def remap_contours(contours: Any, matrix: Any, *, round_values: bool = True) -> list[np.ndarray] | None:
    if contours is None:
        return None
    output: list[np.ndarray] = []
    for contour in list(contours or []):
        if contour is None:
            continue
        try:
            if len(contour) <= 0:
                continue
        except Exception:
            continue
        output.append(remap_contour(contour, matrix, round_values=round_values))
    return output


def _box_values(value: Any) -> tuple[float, float, float, float]:
    if not isinstance(value, (list, tuple, np.ndarray)) or len(value) < 4:
        raise ValueError("Expected a box with four numeric values.")
    return (
        float(value[0]),
        float(value[1]),
        float(value[2]),
        float(value[3]),
    )


def _finalize_box(values: Iterable[float], *, round_values: bool = False) -> list[float] | list[int]:
    data = [float(item) for item in values]
    if round_values:
        return [int(round(item)) for item in data]
    return data


def remap_box_xyxy(box: Any, matrix: Any, *, round_values: bool = False) -> list[float] | list[int]:
    x1, y1, x2, y2 = _box_values(box)
    corners = np.array(
        [
            [x1, y1],
            [x2, y1],
            [x2, y2],
            [x1, y2],
        ],
        dtype=np.float64,
    )
    mapped = matrix.boundary((x1, y1, x2, y2)) if isinstance(matrix, PixelMapping) else transform_points(corners, matrix)
    min_xy = np.min(mapped, axis=0)
    max_xy = np.max(mapped, axis=0)
    return _finalize_box(
        (min_xy[0], min_xy[1], max_xy[0], max_xy[1]),
        round_values=round_values,
    )


def remap_box_xywh(box: Any, matrix: Any, *, round_values: bool = False) -> list[float] | list[int]:
    x, y, width, height = _box_values(box)
    xyxy = remap_box_xyxy(
        (x, y, x + width, y + height),
        matrix,
        round_values=False,
    )
    x1, y1, x2, y2 = (float(item) for item in xyxy)
    return _finalize_box(
        (x1, y1, x2 - x1, y2 - y1),
        round_values=round_values,
    )


def remap_mask(
    mask: Any,
    matrix: Any,
    output_shape: Iterable[Any] | None,
    *,
    interpolation: int = cv2.INTER_NEAREST,
    border_value: int = 0,
) -> np.ndarray | None:
    if mask is None:
        return None
    height, width = _shape_hw(output_shape)
    if height <= 0 or width <= 0:
        raise ValueError("Expected output_shape with positive height and width.")
    array = np.asarray(mask)
    if array.size == 0:
        return array.copy()
    if isinstance(matrix, PixelMapping):
        return matrix.warp(array, (height, width), interpolation=interpolation, border_value=border_value)
    return cv2.warpPerspective(
        array,
        _matrix3(matrix),
        (width, height),
        flags=int(interpolation),
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=int(border_value),
    )


def remap_detection_items(
    items: Any,
    matrix: Any,
    *,
    bbox_key: str = "bbox",
    bbox_format: str = "xyxy",
    round_values: bool = False,
) -> Any:
    normalized_format = str(bbox_format or "xyxy").strip().lower()

    if isinstance(items, dict):
        out = dict(items)
        if out.get("geometry_type") == "polyline" and out.get("points"):
            mapped = matrix.map_polyline(out["points"], closed=bool(out.get("closed", False))) if isinstance(matrix, PixelMapping) else transform_points(out["points"], matrix)
            out["points"] = mapped.reshape(-1, 2).tolist()
        if out.get("geometry_type") == "keypoint":
            point = np.asarray(out["pt"], dtype=np.float64)
            mapped = transform_points([point], matrix).reshape(2)
            radius = float(out.get("size", 0)) / 2
            angle = float(out.get("angle", -1))
            # Preserve an affine/perspective-transformed support as a polygon;
            # a scalar radius would incorrectly imply an unchanged circle.
            if radius > 0:
                theta = np.linspace(0, 2*np.pi, 73)[:-1]
                ring = point + np.column_stack((np.cos(theta)*radius, np.sin(theta)*radius))
                out["support_points"] = transform_points(ring, matrix).reshape(-1, 2).tolist()
            out["pt"] = mapped.tolist()
            if angle >= 0:
                end = transform_points([point + [radius*np.cos(np.deg2rad(angle)), radius*np.sin(np.deg2rad(angle))]], matrix).reshape(2)
                out["orientation_end"] = end.tolist()
        key = str(bbox_key or "bbox")
        if key in out and out.get(key) is not None:
            item_format = str(
                out.get("bbox_format")
                or out.get("box_format")
                or out.get("bbox_mode")
                or normalized_format
            ).strip().lower()
            raw_box = out.get(key)
            if item_format == "xywh":
                source_box = (
                    (
                        raw_box.get("x"),
                        raw_box.get("y"),
                        raw_box.get("width"),
                        raw_box.get("height"),
                    )
                    if isinstance(raw_box, dict)
                    else raw_box
                )
                mapped = remap_box_xywh(
                    source_box,
                    matrix,
                    round_values=round_values,
                )
                out[key] = (
                    dict(zip(("x", "y", "width", "height"), mapped))
                    if isinstance(raw_box, dict)
                    else mapped
                )
            else:
                source_box = (
                    (
                        raw_box.get("x1"),
                        raw_box.get("y1"),
                        raw_box.get("x2"),
                        raw_box.get("y2"),
                    )
                    if isinstance(raw_box, dict)
                    else raw_box
                )
                mapped = remap_box_xyxy(
                    source_box,
                    matrix,
                    round_values=round_values,
                )
                out[key] = (
                    dict(zip(("x1", "y1", "x2", "y2"), mapped))
                    if isinstance(raw_box, dict)
                    else mapped
                )
        for collection_key in ("detections", "elements", "items"):
            value = out.get(collection_key)
            if isinstance(value, list):
                out[collection_key] = remap_detection_items(
                    value,
                    matrix,
                    bbox_key=key,
                    bbox_format=normalized_format,
                    round_values=round_values,
                )
        return out
    if isinstance(items, tuple):
        return tuple(
            remap_detection_items(
                item,
                matrix,
                bbox_key=bbox_key,
                bbox_format=normalized_format,
                round_values=round_values,
            )
            if isinstance(item, dict)
            else item
            for item in items
        )
    if isinstance(items, list):
        return [
            remap_detection_items(
                item,
                matrix,
                bbox_key=bbox_key,
                bbox_format=normalized_format,
                round_values=round_values,
            )
            if isinstance(item, dict)
            else item
            for item in items
        ]
    return items


def remap_ocr_items(
    items: Any,
    matrix: Any,
    *,
    box_key: str = "box",
    round_values: bool = True,
) -> Any:
    if isinstance(items, dict):
        out = dict(items)
        key = str(box_key or "box")
        if key in out and out.get(key) is not None:
            out[key] = remap_box_xywh(out.get(key), matrix, round_values=round_values)
        value = out.get("ocr_data")
        if isinstance(value, list):
            out["ocr_data"] = remap_ocr_items(
                value,
                matrix,
                box_key=key,
                round_values=round_values,
            )
        return out
    if isinstance(items, tuple):
        return tuple(
            remap_ocr_items(item, matrix, box_key=box_key, round_values=round_values)
            if isinstance(item, dict)
            else item
            for item in items
        )
    if isinstance(items, list):
        return [
            remap_ocr_items(item, matrix, box_key=box_key, round_values=round_values)
            if isinstance(item, dict)
            else item
            for item in items
        ]
    return items


@dataclass(frozen=True)
class CVSpatialUpdate:
    current_to_next: tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]
    output_shape: tuple[int, ...] = ()
    changes_geometry: bool = True
    reason: str = ""
    pixel_mapping: PixelMapping | None = None

    @classmethod
    def from_mapping(cls, mapping: PixelMapping, *, output_shape=(), reason=""):
        return cls(tuple(tuple(row) for row in np.eye(3)), tuple(output_shape), True, reason, mapping)

    @classmethod
    def from_matrix(
        cls,
        current_to_next: Any,
        *,
        output_shape: Iterable[Any] | None = None,
        changes_geometry: bool = True,
        reason: str = "",
    ) -> "CVSpatialUpdate":
        rows = _matrix_to_data(current_to_next)
        return cls(
            current_to_next=tuple(tuple(float(item) for item in row) for row in rows),  # type: ignore[arg-type]
            output_shape=tuple(_shape_to_data(output_shape)),
            changes_geometry=bool(changes_geometry),
            reason=str(reason or ""),
        )

    @classmethod
    def from_any(cls, value: Any) -> "CVSpatialUpdate | None":
        if value is None:
            return None
        if isinstance(value, cls):
            return value
        if isinstance(value, dict):
            if value.get("pixel_mapping") is not None:
                return cls.from_mapping(PixelMapping.from_data(value["pixel_mapping"]),
                    output_shape=value.get("output_shape", ()), reason=value.get("reason", ""))
            matrix = (
                value.get("current_to_next")
                or value.get("current_to_output")
                or value.get("transform")
                or value.get("matrix")
            )
            if matrix is None:
                return None
            return cls.from_matrix(
                matrix,
                output_shape=value.get("output_shape") or value.get("shape") or (),
                changes_geometry=bool(value.get("changes_geometry", True)),
                reason=str(value.get("reason") or ""),
            )
        return cls.from_matrix(value)

    def matrix(self) -> np.ndarray:
        if self.pixel_mapping is not None:
            raise ValueError("An optical pixel mapping is not a 3x3 matrix")
        return _matrix3(self.current_to_next)

    def to_data(self) -> dict[str, Any]:
        if self.pixel_mapping is not None:
            return {"pixel_mapping": self.pixel_mapping.to_data(), "output_shape": list(self.output_shape),
                    "changes_geometry": True, "reason": self.reason}
        return {
            "current_to_next": _matrix_to_data(self.current_to_next),
            "output_shape": _shape_to_data(self.output_shape),
            "changes_geometry": bool(self.changes_geometry),
            "reason": str(self.reason or ""),
        }


@dataclass(frozen=True)
class CVSpatialState:
    base_to_current: tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]
    current_to_base: tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]
    base_shape: tuple[int, ...] = ()
    current_shape: tuple[int, ...] = ()
    spatial_generation: int = 0
    content_generation: int = 0
    pixel_mapping: PixelMapping | None = None

    @classmethod
    def identity(cls, *, image_shape_value: Iterable[Any] | None = None) -> "CVSpatialState":
        shape = tuple(_shape_to_data(image_shape_value))
        matrix = _matrix_to_data(None)
        return cls(
            base_to_current=tuple(tuple(row) for row in matrix),  # type: ignore[arg-type]
            current_to_base=tuple(tuple(row) for row in matrix),  # type: ignore[arg-type]
            base_shape=shape,
            current_shape=shape,
        )

    @classmethod
    def from_images(cls, *, base_image: Any = None, current_image: Any = None) -> "CVSpatialState":
        base_shape = image_shape(base_image)
        current_shape = image_shape(current_image) or base_shape
        state = cls.identity(image_shape_value=base_shape)
        if current_shape != base_shape:
            state = state.with_content_update(current_shape=current_shape)
        return state

    @classmethod
    def from_data(cls, value: Any, *, default_shape: Iterable[Any] | None = None) -> "CVSpatialState":
        if isinstance(value, cls):
            return value
        if not isinstance(value, dict):
            return cls.identity(image_shape_value=default_shape)
        base_to_current = _matrix3(value.get("base_to_current"))
        current_to_base = _matrix3(value.get("current_to_base"))
        return cls(
            base_to_current=tuple(tuple(row) for row in _matrix_to_data(base_to_current)),  # type: ignore[arg-type]
            current_to_base=tuple(tuple(row) for row in _matrix_to_data(current_to_base)),  # type: ignore[arg-type]
            base_shape=tuple(_shape_to_data(value.get("base_shape") or default_shape)),
            current_shape=tuple(_shape_to_data(value.get("current_shape") or default_shape)),
            spatial_generation=max(int(value.get("spatial_generation", 0) or 0), 0),
            content_generation=max(int(value.get("content_generation", 0) or 0), 0),
            pixel_mapping=PixelMapping.from_data(value["pixel_mapping"]) if value.get("pixel_mapping") is not None else None,
        )

    def base_to_current_matrix(self) -> np.ndarray:
        if self.pixel_mapping is not None:
            raise ValueError("Nonlinear mapping cannot be consumed as a homography")
        return _matrix3(self.base_to_current)

    def current_to_base_matrix(self) -> np.ndarray:
        if self.pixel_mapping is not None:
            raise ValueError("Nonlinear mapping cannot be consumed as a homography")
        return _matrix3(self.current_to_base)

    def base_to_current_transform(self):
        return self.pixel_mapping if self.pixel_mapping is not None else self.base_to_current_matrix()

    def current_to_base_transform(self):
        return self.pixel_mapping.inverted() if self.pixel_mapping is not None else self.current_to_base_matrix()

    def map_points_current_to_base(self, points: Any) -> np.ndarray:
        return transform_points(points, self.current_to_base_transform())

    def map_points_base_to_current(self, points: Any) -> np.ndarray:
        return transform_points(points, self.base_to_current_transform())

    def remap_contours_current_to_base(self, contours: Any, *, round_values: bool = True) -> list[np.ndarray] | None:
        return remap_contours(contours, self.current_to_base_transform(), round_values=round_values)

    def remap_box_xyxy_current_to_base(self, box: Any, *, round_values: bool = False) -> list[float] | list[int]:
        return remap_box_xyxy(box, self.current_to_base_transform(), round_values=round_values)

    def remap_box_xywh_current_to_base(self, box: Any, *, round_values: bool = False) -> list[float] | list[int]:
        return remap_box_xywh(box, self.current_to_base_transform(), round_values=round_values)

    def remap_mask_current_to_base(
        self,
        mask: Any,
        *,
        interpolation: int = cv2.INTER_NEAREST,
        border_value: int = 0,
    ) -> np.ndarray | None:
        return remap_mask(
            mask,
            self.current_to_base_transform(),
            self.base_shape,
            interpolation=interpolation,
            border_value=border_value,
        )

    def to_data(self) -> dict[str, Any]:
        return {
            "base_to_current": _matrix_to_data(self.base_to_current),
            "current_to_base": _matrix_to_data(self.current_to_base),
            "base_shape": _shape_to_data(self.base_shape),
            "current_shape": _shape_to_data(self.current_shape),
            "spatial_generation": int(self.spatial_generation),
            "content_generation": int(self.content_generation),
            **({"pixel_mapping": self.pixel_mapping.to_data()} if self.pixel_mapping is not None else {}),
        }

    def with_content_update(self, *, current_shape: Iterable[Any] | None = None) -> "CVSpatialState":
        return CVSpatialState(
            base_to_current=self.base_to_current,
            current_to_base=self.current_to_base,
            base_shape=self.base_shape,
            current_shape=tuple(_shape_to_data(current_shape)) or self.current_shape,
            spatial_generation=int(self.spatial_generation),
            content_generation=int(self.content_generation) + 1,
            pixel_mapping=self.pixel_mapping,
        )

    def apply_update(self, update: CVSpatialUpdate | dict[str, Any] | Any) -> "CVSpatialState":
        normalized = CVSpatialUpdate.from_any(update)
        if normalized is None:
            return self
        if self.pixel_mapping is not None or normalized.pixel_mapping is not None:
            mapping = self.pixel_mapping or PixelMapping.from_matrix(self.base_to_current_matrix())
            mapping = mapping.then(normalized.pixel_mapping or normalized.matrix())
            return CVSpatialState(tuple(tuple(row) for row in np.eye(3)), tuple(tuple(row) for row in np.eye(3)),
                self.base_shape, tuple(normalized.output_shape) or self.current_shape,
                self.spatial_generation + 1, self.content_generation + 1, mapping)
        step_matrix = normalized.matrix()
        base_to_current = step_matrix @ self.base_to_current_matrix()
        current_to_base = np.linalg.inv(base_to_current)
        return CVSpatialState(
            base_to_current=tuple(tuple(row) for row in _matrix_to_data(base_to_current)),  # type: ignore[arg-type]
            current_to_base=tuple(tuple(row) for row in _matrix_to_data(current_to_base)),  # type: ignore[arg-type]
            base_shape=self.base_shape,
            current_shape=tuple(_shape_to_data(normalized.output_shape)) or self.current_shape,
            spatial_generation=int(self.spatial_generation) + 1,
            content_generation=int(self.content_generation) + 1,
        )


def ensure_spatial_state(
    data: dict[str, Any] | None,
    *,
    base_image: Any = None,
    current_image: Any = None,
) -> CVSpatialState:
    payload = dict(data or {})
    default_shape = image_shape(base_image) or image_shape(current_image)
    existing = payload.get(SPATIAL_STATE_DATA_KEY)
    if existing is not None:
        return CVSpatialState.from_data(existing, default_shape=default_shape)
    return CVSpatialState.from_images(base_image=base_image, current_image=current_image)


def write_spatial_state(data: dict[str, Any] | None, state: CVSpatialState) -> dict[str, Any]:
    payload = dict(data or {})
    payload[SPATIAL_STATE_DATA_KEY] = state.to_data()
    return payload
