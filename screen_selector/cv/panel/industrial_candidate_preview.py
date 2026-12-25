from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Mapping

import numpy as np
from PySide6.QtCore import QCoreApplication, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget


logger = logging.getLogger(__name__)

_PREVIEW_MAX_WIDTH = 440
_PREVIEW_MAX_HEIGHT = 280
_CANDIDATE_COLOR = "#ffcc00"
_ROI_COLOR = "#00d4ff"


class IndustrialCandidateSourcePreviewPanel(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        self.summary_label = QLabel(self)
        self.summary_label.setWordWrap(True)
        self.summary_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        layout.addWidget(self.summary_label)

        self.preview_label = QLabel(self)
        self.preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_label.setWordWrap(True)
        self.preview_label.setFixedHeight(_PREVIEW_MAX_HEIGHT + 18)
        layout.addWidget(self.preview_label)
        self.setVisible(False)

    def set_preview(self, panel: object, preview: Mapping[str, Any]) -> None:
        payload = dict(preview or {})
        visible = bool(
            payload.get("candidate_id")
            or payload.get("source_ref")
            or payload.get("blockers")
        )
        self.setVisible(visible)
        self.summary_label.setText(_preview_summary_text(payload))
        self.preview_label.clear()
        if not visible:
            return
        try:
            pixmap = industrial_candidate_source_preview_pixmap(panel, payload)
        except Exception as exc:
            logger.exception("industrial candidate source preview failed")
            self.preview_label.setText(
                QCoreApplication.translate(
                    "IndustrialCandidateSourcePreviewPanel",
                    "Candidate preview failed: {error}",
                ).format(error=str(exc))
            )
            return
        if pixmap is None:
            self.preview_label.setText(
                QCoreApplication.translate(
                    "IndustrialCandidateSourcePreviewPanel",
                    "Source image is unavailable for this candidate.",
                )
            )
            return
        self.preview_label.setPixmap(pixmap)


def industrial_candidate_source_preview_summary(
    panel: object,
    *,
    plan: object,
    run: object = None,
    candidates: Mapping[str, Any],
    selected_candidate_id: str = "",
    candidate_required: bool = True,
) -> dict[str, Any]:
    rows = [
        dict(item)
        for item in list(candidates.get("candidates") or [])
        if isinstance(item, Mapping)
    ]
    selected_id = str(selected_candidate_id or "").strip()
    candidate = next(
        (
            row
            for row in rows
            if str(row.get("markup_candidate_id") or "").strip() == selected_id
        ),
        rows[0] if rows and not selected_id else {},
    )
    candidate_id = str(candidate.get("markup_candidate_id") or "").strip()
    action_id = str(candidate.get("action_id") or "").strip()
    action = _plan_action(plan, action_id)
    frames = industrial_candidate_frame_descriptors(panel, run=run)
    source_ref = str(
        candidate.get("frame_id") or action.get("source_ref") or ""
    ).strip()
    if not source_ref and len(frames) == 1:
        source_ref = str(frames[0].get("source_ref") or "").strip()
    frame = next(
        (
            item
            for item in frames
            if str(item.get("source_ref") or "").strip() == source_ref
        ),
        {},
    )
    geometry = dict(candidate.get("geometry") or {})
    candidate_bounds = _geometry_bounds(geometry)
    roi_bounds = _roi_bounds(action.get("roi"))
    blockers: list[str] = []
    if not candidate_id and candidate_required:
        blockers.append("candidate_missing")
    if not source_ref:
        blockers.append("source_ref_missing")
    elif not frame:
        blockers.append("source_frame_missing")
    if not candidate_bounds and (candidate_id or candidate_required):
        blockers.append("candidate_geometry_missing")
    state = (
        "blocked"
        if {"source_ref_missing", "source_frame_missing"}
        .intersection(blockers)
        or (candidate_required and "candidate_missing" in blockers)
        else "source_ready"
        if blockers
        else "ready"
    )
    return {
        "available": bool(frame and (candidate_id or not candidate_required)),
        "state": state,
        "candidate_id": candidate_id,
        "evidence_kind": str(candidate.get("evidence_kind") or "").strip(),
        "type_id": str(candidate.get("type_id") or "").strip(),
        "action_id": action_id,
        "source_ref": source_ref,
        "source_shape": list(frame.get("shape") or []),
        "source_dtype": str(frame.get("dtype") or ""),
        "source_kind": str(frame.get("source_kind") or ""),
        "source_artifact_ref": str(frame.get("artifact_ref") or ""),
        "candidate_geometry": geometry,
        "candidate_bounds": candidate_bounds,
        "roi_bounds": roi_bounds,
        "overlay_available": bool(candidate_bounds),
        "blockers": blockers,
    }


def industrial_candidate_frame_descriptors(
    panel: object,
    *,
    run: object = None,
) -> list[dict[str, Any]]:
    frames = _industrial_candidate_frames(panel)
    run_inputs = list(_to_mapping(run).get("inputs") or [])
    # A saved run owns its source; a missing artifact is not a live-frame fallback.
    persisted_refs = {
        str(item.get("source_ref") or "").strip()
        for item in run_inputs
        if isinstance(item, Mapping) and str(item.get("artifact_ref") or "").strip()
    }
    rows = [
        {
            "source_ref": source_ref,
            "shape": [int(value) for value in image.shape],
            "dtype": str(image.dtype),
            "source_kind": "memory_frame",
            "artifact_ref": "",
        }
        for source_ref, image in frames.items()
        if source_ref not in persisted_refs
    ]
    known_refs = {str(item.get("source_ref") or "") for item in rows}
    for item in run_inputs:
        if not isinstance(item, Mapping):
            continue
        source_ref = str(item.get("source_ref") or "").strip()
        artifact_ref = str(item.get("artifact_ref") or "").strip()
        if not source_ref or source_ref in known_refs or not artifact_ref:
            continue
        path = _persisted_source_artifact_path(panel, artifact_ref)
        if path is None or not path.is_file():
            continue
        rows.append(
            {
                "source_ref": source_ref,
                "shape": [int(value) for value in list(item.get("shape") or [])],
                "dtype": str(item.get("dtype") or ""),
                "source_kind": "persisted_artifact",
                "artifact_ref": artifact_ref,
            }
        )
    return rows


def industrial_candidate_source_preview_pixmap(
    panel: object,
    preview: Mapping[str, Any],
) -> QPixmap | None:
    source_ref = str(preview.get("source_ref") or "").strip()
    if not source_ref or "source_frame_missing" in (preview.get("blockers") or []):
        return None
    artifact_ref = str(preview.get("source_artifact_ref") or "").strip()
    # Honor the source selected by the summary, including after input replacement.
    image = (
        None if artifact_ref else _industrial_candidate_frames(panel).get(source_ref)
    )
    if image is not None:
        qimage = _numpy_image_to_qimage(image)
        source_pixmap = QPixmap.fromImage(qimage)
    else:
        path = _persisted_source_artifact_path(panel, artifact_ref)
        if path is None or not path.is_file():
            return None
        source_pixmap = QPixmap(str(path))
        if source_pixmap.isNull():
            raise ValueError(
                f"Industrial persisted source image is invalid: {artifact_ref!r}."
            )
        qimage = source_pixmap.toImage()
    pixmap = source_pixmap.scaled(
        _PREVIEW_MAX_WIDTH,
        _PREVIEW_MAX_HEIGHT,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    painted = QPixmap(pixmap)
    painter = QPainter(painted)
    try:
        scale_x = painted.width() / max(1, qimage.width())
        scale_y = painted.height() / max(1, qimage.height())
        _paint_bounds(
            painter,
            preview.get("roi_bounds"),
            scale_x=scale_x,
            scale_y=scale_y,
            color=_ROI_COLOR,
            dashed=True,
        )
        _paint_bounds(
            painter,
            preview.get("candidate_bounds"),
            scale_x=scale_x,
            scale_y=scale_y,
            color=_CANDIDATE_COLOR,
            dashed=False,
        )
    finally:
        painter.end()
    return painted


def _persisted_source_artifact_path(
    panel: object,
    artifact_ref: str,
) -> Path | None:
    normalized_ref = str(artifact_ref or "").strip().replace("\\", "/")
    if not normalized_ref:
        return None
    relative = Path(normalized_ref)
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError(
            "Industrial persisted source artifact_ref must stay inside the store."
        )
    root_value = getattr(panel, "industrial_cv_store_root", None) or getattr(
        panel,
        "industrial_store_root",
        None,
    )
    if root_value is None:
        return None
    root = Path(root_value).resolve()
    stored = getattr(panel, "industrial_cv_stored_run", None) or {}
    run_ref = str(
        (dict(stored).get("run_ref") or "")
        if isinstance(stored, Mapping)
        else ""
    ).strip()
    if not run_ref:
        run_ref = str(getattr(panel, "industrial_cv_run_ref", "") or "").strip()
    if not run_ref:
        return None
    run_path = (root / Path(run_ref.replace("\\", "/"))).resolve()
    target = (run_path.parent / relative).resolve()
    try:
        target.relative_to(root)
    except ValueError as exc:
        raise ValueError(
            "Industrial persisted source artifact_ref resolves outside the store."
        ) from exc
    return target


def _industrial_candidate_frames(panel: object) -> dict[str, np.ndarray]:
    from screen_selector.cv.industrial.domain.inputs import IndustrialInputBundle

    bundle = getattr(panel, "industrial_cv_input_bundle", None) or getattr(
        panel,
        "industrial_input_bundle",
        None,
    )
    if bundle is not None:
        if not isinstance(bundle, IndustrialInputBundle):
            raise TypeError("Industrial inputs must be an IndustrialInputBundle.")
        return {frame.source_ref: frame.image for frame in bundle.frames}
    raw_frames = getattr(panel, "industrial_cv_input_frames", None)
    if raw_frames is None:
        raw_frames = getattr(panel, "industrial_input_frames", None)
    if raw_frames is None:
        return {}
    if not isinstance(raw_frames, Mapping):
        raise TypeError("Industrial input frames must be a source_ref mapping.")
    frames: dict[str, np.ndarray] = {}
    for raw_ref, image in raw_frames.items():
        source_ref = str(raw_ref or "").strip()
        if not source_ref:
            raise ValueError("Industrial input frame source_ref is required.")
        if not isinstance(image, np.ndarray):
            raise TypeError("Industrial input frame image must be a numpy array.")
        frames[source_ref] = image
    return frames


def _plan_action(plan: object, action_id: str) -> dict[str, Any]:
    payload = _to_mapping(plan)
    actions = [
        dict(item)
        for item in list(payload.get("actions") or [])
        if isinstance(item, Mapping)
    ]
    if action_id:
        return next(
            (
                action
                for action in actions
                if str(action.get("action_id") or "").strip() == action_id
            ),
            {},
        )
    return actions[0] if len(actions) == 1 else {}


def _geometry_bounds(value: object) -> dict[str, float]:
    geometry = dict(value or {}) if isinstance(value, Mapping) else {}
    bbox = geometry.get("bbox")
    if isinstance(bbox, Mapping):
        return _normalized_bounds(bbox)
    raw_points = geometry.get("points") or []
    if isinstance(raw_points, Mapping):
        raw_points = list(raw_points.values())
    points = [
        dict(item)
        for item in list(raw_points)
        if isinstance(item, Mapping)
    ]
    if not points:
        return {}
    xs = [_number(item.get("x")) for item in points]
    ys = [_number(item.get("y")) for item in points]
    if any(value is None for value in (*xs, *ys)):
        return {}
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    return {
        "x": float(min_x),
        "y": float(min_y),
        "width": float(max_x - min_x),
        "height": float(max_y - min_y),
    }


def _roi_bounds(value: object) -> dict[str, float]:
    if not isinstance(value, Mapping):
        return {}
    return _normalized_bounds(value)


def _normalized_bounds(value: Mapping[str, Any]) -> dict[str, float]:
    x = _number(value.get("x", value.get("x1")))
    y = _number(value.get("y", value.get("y1")))
    width = _number(value.get("width", value.get("w")))
    height = _number(value.get("height", value.get("h")))
    if width is None and x is not None:
        x2 = _number(value.get("x2"))
        width = None if x2 is None else x2 - x
    if height is None and y is not None:
        y2 = _number(value.get("y2"))
        height = None if y2 is None else y2 - y
    if x is None or y is None or width is None or height is None:
        return {}
    if width <= 0 or height <= 0:
        return {}
    return {
        "x": float(x),
        "y": float(y),
        "width": float(width),
        "height": float(height),
    }


def _numpy_image_to_qimage(image: np.ndarray) -> QImage:
    if image.dtype != np.uint8:
        raise ValueError(
            "Industrial candidate preview requires an 8-bit source image."
        )
    if image.ndim == 2:
        gray = np.ascontiguousarray(image)
        return QImage(
            gray.data,
            gray.shape[1],
            gray.shape[0],
            gray.strides[0],
            QImage.Format.Format_Grayscale8,
        ).copy()
    if image.ndim != 3:
        raise ValueError("Industrial candidate preview source must be a 2D/3D image.")
    if image.shape[2] == 3:
        rgb = np.ascontiguousarray(image[:, :, ::-1])
        return QImage(
            rgb.data,
            rgb.shape[1],
            rgb.shape[0],
            rgb.strides[0],
            QImage.Format.Format_RGB888,
        ).copy()
    if image.shape[2] == 4:
        rgba = np.ascontiguousarray(image[:, :, [2, 1, 0, 3]])
        return QImage(
            rgba.data,
            rgba.shape[1],
            rgba.shape[0],
            rgba.strides[0],
            QImage.Format.Format_RGBA8888,
        ).copy()
    raise ValueError(
        "Industrial candidate preview source must have 1, 3 or 4 channels."
    )


def _paint_bounds(
    painter: QPainter,
    value: object,
    *,
    scale_x: float,
    scale_y: float,
    color: str,
    dashed: bool,
) -> None:
    if not isinstance(value, Mapping):
        return
    bounds = _normalized_bounds(value)
    if not bounds:
        return
    pen = QPen(QColor(color), 2)
    if dashed:
        pen.setStyle(Qt.PenStyle.DashLine)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawRect(
        QRectF(
            bounds["x"] * scale_x,
            bounds["y"] * scale_y,
            bounds["width"] * scale_x,
            bounds["height"] * scale_y,
        )
    )


def _preview_summary_text(preview: Mapping[str, Any]) -> str:
    blockers = ", ".join(str(item) for item in preview.get("blockers") or [])
    return QCoreApplication.translate(
        "IndustrialCandidateSourcePreviewPanel",
        "state={state}; source={source}; candidate={candidate}; type={type_id}; "
        "evidence={evidence}; overlay={overlay}; blockers={blockers}",
    ).format(
        state=str(preview.get("state") or "empty"),
        source=str(preview.get("source_ref") or "none"),
        candidate=str(preview.get("candidate_id") or "none"),
        type_id=str(preview.get("type_id") or "none"),
        evidence=str(preview.get("evidence_kind") or "none"),
        overlay=str(bool(preview.get("overlay_available"))).lower(),
        blockers=blockers or "none",
    )


def _to_mapping(value: object) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    converter = getattr(value, "to_dict", None)
    if callable(converter):
        payload = converter()
        if isinstance(payload, Mapping):
            return dict(payload)
    return {}


def _number(value: object) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
