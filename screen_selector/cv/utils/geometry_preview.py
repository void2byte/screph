"""Render declared result geometry without executing or interpreting user code."""
from __future__ import annotations
import cv2
import numpy as np
from PySide6.QtGui import QImage
from .contour_preview import _bgr_to_qimage


def build_geometry_preview(*, image=None, mask=None, contours=None, detections=None,
                           elements=None, reference_image=None):
    reference = image if image is not None else reference_image
    if not isinstance(reference, np.ndarray) or not reference.size:
        return None
    if reference.ndim == 2:
        canvas = cv2.cvtColor(reference, cv2.COLOR_GRAY2BGR)
    elif reference.ndim == 3 and reference.shape[2] == 1:
        canvas = cv2.cvtColor(reference[:, :, 0], cv2.COLOR_GRAY2BGR)
    elif reference.ndim == 3 and reference.shape[2] in (3, 4):
        canvas = reference[:, :, :3].copy()
    else:
        return None
    visible = image is not None
    color = (40, 230, 100)
    def points(raw):
        arr = np.asarray(raw, dtype=np.float64).reshape(-1, 2)
        return np.rint(np.clip(arr, -(2**30), 2**30)).astype(np.int32).reshape(-1, 1, 2)
    if mask is not None and np.asarray(mask).shape == canvas.shape[:2]:
        active = np.asarray(mask) > 0
        canvas[active] = (canvas[active].astype(np.float32) * .5 + np.array(color) * .5).astype(np.uint8)
        visible = visible or bool(active.any())
    for contour in contours or ():
        if np.asarray(contour).size:
            cv2.polylines(canvas, [points(contour)], True, color, 2, cv2.LINE_AA)
            visible = True
    for record in list(detections or ()) + list(elements or ()):
        if not isinstance(record, dict):
            continue
        kind = record.get("geometry_type")
        if kind == "polyline" and record.get("points"):
            cv2.polylines(canvas, [points(record["points"])], bool(record.get("closed", False)), color, 2, cv2.LINE_AA)
            visible = True
        elif kind == "keypoint":
            pt = tuple(int(round(v)) for v in record["pt"])
            radius = max(2, min(max(canvas.shape[:2]), int(round(float(record.get("size", 0)) / 2))))
            if record.get("support_points"):
                cv2.polylines(canvas, [points(record["support_points"])], True, color, 2, cv2.LINE_AA)
            else:
                cv2.circle(canvas, pt, radius, color, 2, cv2.LINE_AA)
            angle = float(record.get("angle", -1))
            if angle >= 0:
                rad = np.deg2rad(angle)
                end = tuple(int(round(v)) for v in record["orientation_end"]) if "orientation_end" in record else (int(round(pt[0] + radius*np.cos(rad))), int(round(pt[1] + radius*np.sin(rad))))
                cv2.line(canvas, pt, end, color, 1, cv2.LINE_AA)
            visible = True
        elif record.get("bbox") is not None:
            # Detections explicitly declare bbox; ordinary numeric records aren't guessed.
            bbox = record["bbox"]
            if isinstance(bbox, dict):
                keys = ("x", "y", "width", "height") if record.get("bbox_format") == "xywh" else ("x1", "y1", "x2", "y2")
                bbox = [bbox.get(key) for key in keys]
            arr = np.asarray(bbox, dtype=np.float64)
            if arr.shape != (4,) or not np.isfinite(arr).all():
                continue
            x1, y1, x2, y2 = arr
            if record.get("bbox_format") == "xywh":
                x2, y2 = x1+x2, y1+y2
            cv2.rectangle(canvas, tuple(points([[x1, y1]])[0, 0]), tuple(points([[x2, y2]])[0, 0]), color, 2)
            visible = True
    if not visible:
        return None
    if reference.ndim == 3 and reference.shape[2] == 4:
        rgba = cv2.cvtColor(canvas, cv2.COLOR_BGR2RGBA)
        rgba[:, :, 3] = reference[:, :, 3]
        return QImage(rgba.data, rgba.shape[1], rgba.shape[0], rgba.strides[0], QImage.Format.Format_RGBA8888).copy()
    return _bgr_to_qimage(canvas)
