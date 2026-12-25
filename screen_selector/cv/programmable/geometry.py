"""Explicit OpenCV geometry formats normalized to current-ROI pixel primitives."""
from __future__ import annotations
import math
import cv2
import numpy as np
from .contracts import ContractError

FORMATS = {"rect_xywh", "rotated_rect", "polygon", "points", "line_segments", "hough_lines",
           "circles", "ellipses", "keypoints"}


def resolve_hough_lines(records, spatial_shape):
    result = []
    for record in records:
        if record.get("geometry_type") != "hough_line":
            result.append(record)
            continue
        if spatial_shape is None or len(spatial_shape) < 2:
            raise ContractError("Hough polar lines require an input coordinate frame.")
        height, width = map(int, spatial_shape[:2])
        rho, theta = record["rho"], record["theta"]
        a, b = math.cos(theta), math.sin(theta)
        origin = np.array([a*rho, b*rho])
        delta = np.array([-b, a]) * (2 * max(height, width) + abs(rho))
        start, end = [tuple(int(round(v)) for v in pt) for pt in (origin-delta, origin+delta)]
        visible, start, end = cv2.clipLine((0, 0, width, height), start, end)
        result.append({**record, "geometry_type": "polyline", "points": [list(start), list(end)] if visible else [], "closed": False})
    return result


def normalize_geometry(record):
    """Unrecognized ordinary element records remain data, with no inferred shape."""
    fmt = record.get("geometry_format")
    if fmt is None:
        return [record]
    if fmt not in FORMATS or set(record) - {"geometry_format", "data", "label"}:
        raise ContractError("Unknown geometry format or fields.")
    data = record.get("data")
    label = str(record.get("label", ""))
    def numbers(value, count=None):
        source = np.asarray(value)
        if source.dtype.kind not in "iuf" or source.size > 100_000 or source.nbytes > 64 * 1024 * 1024:
            raise ContractError("Geometry numeric data exceeds its type/size limit.")
        array = source.astype(np.float64, copy=False)
        if not np.isfinite(array).all() or np.any(np.abs(array) > 2**30):
            raise ContractError("Geometry must contain bounded finite coordinates.")
        if count is not None and array.size != count:
            raise ContractError("Geometry dimensions do not match its declared format.")
        return array
    def polygon(points, closed=True):
        arr = numbers(points)
        if arr.ndim == 3 and arr.shape[1:] == (1, 2):
            arr = arr[:, 0, :]
        if arr.ndim != 2 or arr.shape[1] != 2:
            raise ContractError("Polygon requires N×2 or N×1×2 vertices.")
        return {"geometry_type": "polyline", "points": arr.tolist(), "closed": closed, "label": label}
    def ellipse(center, axes, angle):
        c = numbers(center, 2).reshape(2)
        a = numbers(axes, 2).reshape(2)
        if np.any(a < 0):
            raise ContractError("Ellipse dimensions must be nonnegative.")
        theta = np.linspace(0, 2 * math.pi, 73)[:-1]
        rad = float(numbers(angle, 1).reshape(-1)[0]) * math.pi / 180
        rotation = np.array([[math.cos(rad), -math.sin(rad)], [math.sin(rad), math.cos(rad)]])
        pts = np.column_stack((np.cos(theta) * a[0] / 2, np.sin(theta) * a[1] / 2)) @ rotation.T + c
        return polygon(pts)
    if fmt == "rect_xywh":
        x, y, w, h = numbers(data, 4).reshape(4)
        if w < 0 or h < 0:
            raise ContractError("Rectangle dimensions must be nonnegative.")
        return [polygon([[x, y], [x+w, y], [x+w, y+h], [x, y+h]])]
    if fmt in {"rotated_rect", "ellipses"}:
        entries = [data] if fmt == "rotated_rect" else data
        result = []
        for entry in entries:
            if not isinstance(entry, (list, tuple)) or len(entry) != 3:
                raise ContractError("Rotated rectangle/ellipse requires (center, size, angle).")
            center, size, angle = entry
            if fmt == "rotated_rect":
                c, s = numbers(center, 2), numbers(size, 2)
                if np.any(s < 0):
                    raise ContractError("Rectangle dimensions must be nonnegative.")
                result.append(polygon(cv2.boxPoints((tuple(c), tuple(s), float(numbers(angle, 1).flat[0])))))
            else:
                result.append(ellipse(center, size, angle))
        return result
    if fmt == "polygon":
        return [polygon(data)]
    if data is None:
        return []  # OpenCV returns None when Hough/keypoint search finds nothing.
    if fmt == "points":
        arr = numbers(data)
        if arr.size == 0:
            return []
        if arr.ndim == 3 and arr.shape[1:] == (1, 2):
            arr = arr[:, 0, :]
        if arr.ndim != 2 or arr.shape[1] != 2:
            raise ContractError("Points require N×2 or N×1×2 coordinates.")
        return [{"geometry_type": "keypoint", "pt": row.tolist(), "size": 0, "angle": -1, "label": label} for row in arr]
    if fmt in {"line_segments", "hough_lines", "circles"}:
        arr = numbers(data)
        if arr.size == 0:
            return []
        columns = 4 if fmt == "line_segments" else 2 if fmt == "hough_lines" else None
        if fmt == "circles":
            if arr.ndim == 3 and arr.shape[0] == 1:
                arr = arr[0]
            if arr.ndim != 2 or arr.shape[1] not in (3, 4):
                raise ContractError("Circles require N×(3 or 4), optionally 1×N×(3 or 4).")
            return [ellipse(row[:2], [row[2]*2, row[2]*2], 0) for row in arr]
        if arr.ndim == 3 and arr.shape[1] == 1:
            arr = arr[:, 0, :]
        if arr.ndim != 2 or (arr.shape[1] != columns and not (fmt == "hough_lines" and arr.shape[1] == 3)):
            raise ContractError("Line array dimensions do not match its format.")
        if fmt == "line_segments":
            return [polygon(row.reshape(2, 2), False) for row in arr]
        return [{"geometry_type": "hough_line", "rho": float(row[0]), "theta": float(row[1]), "label": label,
                 **({"votes": float(row[2])} if len(row) == 3 else {})} for row in arr]
    result = []
    for point in data:
        if isinstance(point, cv2.KeyPoint):
            point = {"pt": list(point.pt), "size": point.size, "angle": point.angle,
                     "response": point.response, "octave": point.octave, "class_id": point.class_id}
        if not isinstance(point, dict) or set(point) - {"pt", "size", "angle", "response", "octave", "class_id"}:
            raise ContractError("Keypoints require cv2.KeyPoint or explicit keypoint records.")
        pt = numbers(point.get("pt"), 2).reshape(2)
        size = float(numbers(point.get("size", 0), 1).flat[0])
        angle = float(numbers(point.get("angle", -1), 1).flat[0])
        response = float(numbers(point.get("response", 0), 1).flat[0])
        for key in ("octave", "class_id"):
            if key in point and type(point[key]) is not int:
                raise ContractError("Keypoint octave/class_id must be integers.")
        if size < 0:
            raise ContractError("Keypoint size must be nonnegative.")
        result.append({**point, "pt": pt.tolist(), "size": size, "angle": angle, "response": response,
                       "geometry_type": "keypoint", "label": label})
    return result
