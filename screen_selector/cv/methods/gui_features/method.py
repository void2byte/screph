from __future__ import annotations

from PySide6.QtCore import QCoreApplication

from typing import Any, Dict, Iterable, Sequence, Tuple

import cv2
import numpy as np
from PySide6.QtGui import QImage
from vision.cv_algorithms.template_tracking import TemplateTrack
from vision.cv_algorithms.gui_features import (
    align_to_reference,
    analyze_shapes,
    assemble_ui_layout,
    before_after_diff,
    contours_from_gui_image,
    feature_match,
    line_rect_layout,
    load_image,
    mask_from_boxes,
    point_region_grow,
    target_track_klt,
    template_match,
    visual_reid_fingerprints,
)

from ..core.nodes import (
    ImageToDetectionsMethod,
    ImageToElementsMethod,
    ImageToImageStep,
    PromptSegmentationMethod,
)
from ..core.preview_policy import previews_enabled
from ..core.schema import Choice, ParamDef
from ..core.schema_helpers import defaults_from_schema, output_mode_param
from ..core.spatial import CVSpatialUpdate
from ..core.types import (
    CVDataKind, CVInputPort, CVOutputPort, CVResult, CVResultStatus,
)
from ...utils.roi import numpy_mask_to_qimage
from .reference_inputs import (
    ExplicitReferenceMethod,
    ReferenceInputError,
    resolve_explicit_reference,
)


def _bgr_to_qimage(img: np.ndarray) -> QImage | None:
    if not isinstance(img, np.ndarray) or img.size == 0:
        return None
    try:
        if img.ndim == 2:
            h, w = img.shape[:2]
            return QImage(img.data, w, h, w, QImage.Format.Format_Grayscale8).copy()
        rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
        h, w = rgb.shape[:2]
        return QImage(rgb.data, w, h, w * 3, QImage.Format.Format_RGB888).copy()
    except Exception:
        return None


def _preview_with_boxes(img: np.ndarray, items: Iterable[dict[str, Any]]) -> QImage | None:
    if not isinstance(img, np.ndarray) or img.size == 0 or not previews_enabled():
        return None
    overlay = img.copy()
    if overlay.ndim == 2:
        overlay = cv2.cvtColor(overlay, cv2.COLOR_GRAY2BGR)
    for item in list(items or []):
        box = _bbox_from_payload(item)
        if box is None:
            continue
        x1, y1, x2, y2 = [int(round(value)) for value in box]
        cv2.rectangle(overlay, (x1, y1), (x2, y2), (0, 220, 255), 2)
    return _bgr_to_qimage(overlay)


def _failure(source: str, message: str, code: str = "missing_input") -> CVResult:
    return CVResult.failure(
        message,
        status=CVResultStatus.USER_CONFIG_ERROR,
        code=code,
        source=source,
        data={"detections": [], "elements": []},
    )


def _container_lookup(state: Dict[str, Any], key: str) -> Any:
    if not key:
        return None
    for container_name in ("artifacts", "data", "metrics"):
        container = state.get(container_name)
        if isinstance(container, dict) and key in container:
            return container.get(key)
    if key in state:
        return state.get(key)
    return None


def _resolve_image_from_ref(
    params: Dict[str, Any],
    state: Dict[str, Any] | None,
    *,
    path_param: str,
    key_param: str,
    default_key: str,
) -> tuple[np.ndarray | None, str]:
    payload_state = dict(state or {})
    raw_path = str(params.get(path_param, "") or "").strip()
    if raw_path:
        try:
            return load_image(raw_path), f"{path_param}:{raw_path}"
        except Exception as exc:
            raise ValueError(f"{path_param} failed to load: {exc}") from exc

    key = str(params.get(key_param, "") or "").strip() or str(default_key or "")
    value = _container_lookup(payload_state, key)
    if isinstance(value, np.ndarray):
        return value, f"{key_param}:{key}"
    if isinstance(value, str) and value.strip():
        try:
            return load_image(value), f"{key_param}:{key}"
        except Exception as exc:
            raise ValueError(f"{key_param}={key!r} points to an unreadable image: {exc}") from exc
    return None, key


def _bbox_from_payload(payload: Any) -> list[float] | None:
    if not isinstance(payload, dict):
        return None
    raw = payload.get("bbox") or payload.get("box") or payload.get("rect") or payload.get("geometry")
    if isinstance(raw, dict):
        x = float(raw.get("x", raw.get("x1", 0)) or 0)
        y = float(raw.get("y", raw.get("y1", 0)) or 0)
        if "x2" in raw or "y2" in raw:
            return [x, y, float(raw.get("x2", x) or x), float(raw.get("y2", y) or y)]
        w = float(raw.get("width", raw.get("w", 0)) or 0)
        h = float(raw.get("height", raw.get("h", 0)) or 0)
        return [x, y, x + w, y + h]
    if isinstance(raw, (list, tuple)) and len(raw) >= 4:
        return [float(value or 0) for value in raw[:4]]
    return None


def _candidate_items_from_state(state: Dict[str, Any]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for key in ("detections", "elements"):
        value = state.get(key)
        if isinstance(value, list):
            items.extend(item for item in value if isinstance(item, dict))
        elif isinstance(value, dict):
            nested = value.get(key) or value.get("items")
            if isinstance(nested, list):
                items.extend(item for item in nested if isinstance(item, dict))
            else:
                items.append(value)
    for container_name in ("data", "metrics"):
        container = state.get(container_name)
        if not isinstance(container, dict):
            continue
        for key in ("detections", "elements"):
            value = container.get(key)
            if isinstance(value, list):
                items.extend(item for item in value if isinstance(item, dict))
            elif isinstance(value, dict):
                nested = value.get(key) or value.get("items")
                if isinstance(nested, list):
                    items.extend(item for item in nested if isinstance(item, dict))
                else:
                    items.append(value)
    return items


def _bbox_from_params_or_state(params: Dict[str, Any], state: Dict[str, Any]) -> list[float] | None:
    w = float(params.get("bbox_w", 0) or 0)
    h = float(params.get("bbox_h", 0) or 0)
    if w > 0 and h > 0:
        x = float(params.get("bbox_x", 0) or 0)
        y = float(params.get("bbox_y", 0) or 0)
        return [x, y, x + w, y + h]
    for item in _candidate_items_from_state(state):
        box = _bbox_from_payload(item)
        if box is not None:
            return box
    return None


def _point_from_state(state: Dict[str, Any]) -> tuple[int, int] | None:
    prompt = state.get("prompt")
    if isinstance(prompt, dict):
        point = prompt.get("point")
    else:
        point = None
    if isinstance(point, dict):
        try:
            return int(round(float(point.get("x")))), int(round(float(point.get("y"))))
        except Exception:
            return None
    if isinstance(point, (list, tuple)) and len(point) >= 2:
        try:
            return int(round(float(point[0]))), int(round(float(point[1])))
        except Exception:
            return None
    return None


def _detections_result(
    *,
    source: str,
    img: np.ndarray,
    detections: list[dict[str, Any]],
    mask: np.ndarray | None = None,
    contours: Any = None,
    metrics: Dict[str, Any] | None = None,
) -> CVResult:
    payload = dict(metrics or {})
    payload.setdefault("detections_count", int(len(detections)))
    preview = _preview_with_boxes(img, detections)
    if mask is not None and previews_enabled():
        preview = preview or numpy_mask_to_qimage(mask)
    if not detections:
        return CVResult.empty(
            mask=mask,
            contours=contours,
            detections=[],
            metrics=payload,
            preview_qimg=preview,
            data={"detections": []},
        )
    return CVResult(
        mask=mask,
        contours=contours,
        detections=detections,
        metrics=payload,
        preview_qimg=preview,
        data={"detections": detections},
        artifacts={source: {"detections_count": len(detections)}},
    )


def _elements_result(
    *,
    source: str,
    img: np.ndarray,
    elements: list[dict[str, Any]],
    mask: np.ndarray | None = None,
    contours: Any = None,
    metrics: Dict[str, Any] | None = None,
) -> CVResult:
    payload = dict(metrics or {})
    payload.setdefault("elements_count", int(len(elements)))
    preview = _preview_with_boxes(img, elements)
    if mask is not None and previews_enabled():
        preview = preview or numpy_mask_to_qimage(mask)
    if not elements:
        return CVResult.empty(
            mask=mask,
            contours=contours,
            elements=[],
            metrics=payload,
            preview_qimg=preview,
            data={"elements": []},
        )
    return CVResult(
        mask=mask,
        contours=contours,
        elements=elements,
        metrics=payload,
        preview_qimg=preview,
        data={"elements": elements},
        artifacts={source: {"elements_count": len(elements)}},
    )


class TemplateMatchCVMethod(ExplicitReferenceMethod, ImageToDetectionsMethod):
    name = "Template-Match"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Template Match")
    step_type = "template_match"
    category = "gui"
    input_ports = (
        CVInputPort("image", CVDataKind.IMAGE, "Image"),
        CVInputPort("template", CVDataKind.IMAGE, "Template", optional=True),
    )

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("template_path", QCoreApplication.translate("CVParameterLabels", "Template path"), "str", ""),
            ParamDef(
                "method",
                QCoreApplication.translate("CVParameterLabels", "Method"),
                "choice",
                "ccoeff_normed",
                choices=(
                    Choice("ccoeff_normed", QCoreApplication.translate("CVParameterLabels", "CCOEFF")),
                    Choice("ccorr_normed", QCoreApplication.translate("CVParameterLabels", "CCORR")),
                    Choice("sqdiff_normed", QCoreApplication.translate("CVParameterLabels", "SQDIFF")),
                ),
            ),
            ParamDef("threshold", QCoreApplication.translate("CVParameterLabels", "Threshold"), "float", 0.85, 0.0, 1.0, 0.01),
            ParamDef("scale_min", QCoreApplication.translate("CVParameterLabels", "Scale min"), "float", 1.0, 0.05, 8.0, 0.05),
            ParamDef("scale_max", QCoreApplication.translate("CVParameterLabels", "Scale max"), "float", 1.0, 0.05, 8.0, 0.05),
            ParamDef("scale_steps", QCoreApplication.translate("CVParameterLabels", "Scale steps"), "int", 1, 1, 50, 1),
            ParamDef("use_edges", QCoreApplication.translate("CVParameterLabels", "Use edges"), "bool", False),
            ParamDef("nms_iou", QCoreApplication.translate("CVParameterLabels", "NMS IoU"), "float", 0.25, 0.0, 1.0, 0.01),
            ParamDef("top_k", QCoreApplication.translate("CVParameterLabels", "Top K"), "int", 20, 1, 500, 1),
            output_mode_param("auto"),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def _run(self, img: np.ndarray, params: Dict[str, Any], connected_inputs: Dict[str, Any] | None) -> CVResult:
        try:
            template, source = resolve_explicit_reference(
                params,
                connected_inputs,
                port_key="template",
                path_param="template_path",
            )
        except ReferenceInputError as exc:
            return _failure(self.step_type, str(exc), exc.code)
        if template is None:
            return _failure(
                self.step_type,
                "Template Match requires a connected template image or template_path.",
                "template_missing",
            )
        tracker = params.get("_template_track")
        match = template_match
        if isinstance(tracker, TemplateTrack):
            from functools import partial
            match = partial(tracker.match, template_match)
        detections, mask, metrics = match(
            img,
            template,
            method=str(params.get("method", "ccoeff_normed") or "ccoeff_normed"),
            threshold=float(params.get("threshold", 0.85)),
            scale_min=float(params.get("scale_min", 1.0) or 1.0),
            scale_max=float(params.get("scale_max", 1.0) or 1.0),
            scale_steps=int(params.get("scale_steps", 1) or 1),
            use_edges=bool(params.get("use_edges", False)),
            nms_iou=float(params.get("nms_iou", 0.25)),
            top_k=int(params.get("top_k", 20) or 20),
            # Runtime-only hints of the caller (not saved with the binding).
            search_point=params.get("search_point"),
            search_region=params.get("search_region"),
        )
        metrics["template_source"] = source
        return _detections_result(
            source=self.step_type,
            img=img,
            detections=detections,
            mask=mask,
            metrics=metrics,
        )

    def run(self, panel, roi_img: np.ndarray, params: Dict[str, Any], *, force_save: bool = False) -> CVResult:
        return self._run(roi_img, params, None)

    def run_as_step(self, img: np.ndarray, params: Dict[str, Any], state: Dict[str, Any], *, panel=None) -> CVResult:
        return self._run(img, params, None)


class PointRegionGrowCVMethod(PromptSegmentationMethod):
    name = "Point-Region-Grow"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Point Region Grow")
    step_type = "point_region_grow"
    category = "gui"
    output_ports = (
        CVOutputPort("mask", CVDataKind.MASK, "Mask"),
        CVOutputPort("elements", CVDataKind.ELEMENTS, "Elements", optional=True),
        CVOutputPort("contours", CVDataKind.CONTOURS, "Contours", optional=True),
        CVOutputPort("preview", CVDataKind.PREVIEW, "Preview", optional=True),
    )

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef(
                "color_space",
                QCoreApplication.translate("CVParameterLabels", "Color space"),
                "choice",
                "lab",
                choices=(Choice("lab", QCoreApplication.translate("CVParameterLabels", "Lab")), Choice("hsv", QCoreApplication.translate("CVParameterLabels", "HSV")), Choice("gray", QCoreApplication.translate("CVParameterLabels", "Gray"))),
            ),
            ParamDef("tolerance", QCoreApplication.translate("CVParameterLabels", "Tolerance"), "float", 18.0, 1.0, 255.0, 1.0),
            ParamDef("min_area", QCoreApplication.translate("CVParameterLabels", "Min area"), "int", 4, 0, 1_000_000, 1),
            ParamDef("max_area_ratio", QCoreApplication.translate("CVParameterLabels", "Max area"), "float", 0.45, 0.01, 1.0, 0.01),
            ParamDef("close_k", QCoreApplication.translate("CVParameterLabels", "Close"), "int", 1, 0, 31, 1),
            output_mode_param("auto"),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def _run_point(self, img: np.ndarray, point_xy: tuple[int, int], params: Dict[str, Any]) -> CVResult:
        mask, contours, metrics, elements = point_region_grow(
            img,
            point_xy,
            color_space=str(params.get("color_space", "lab") or "lab"),
            tolerance=float(params.get("tolerance", 18.0) or 18.0),
            min_area=int(params.get("min_area", 4) or 0),
            max_area_ratio=float(params.get("max_area_ratio", 0.45) or 0.45),
            close_k=int(params.get("close_k", 1) or 0),
        )
        preview = numpy_mask_to_qimage(mask)
        if not elements:
            return CVResult.empty(
                mask=mask,
                contours=contours,
                elements=[],
                metrics=metrics,
                preview_qimg=preview,
                data={"elements": []},
            )
        return CVResult(
            mask=mask,
            contours=contours,
            elements=elements,
            metrics=metrics,
            preview_qimg=preview,
            data={"elements": elements},
        )

    def run(self, panel, roi_img: np.ndarray, params: Dict[str, Any], *, force_save: bool = False) -> CVResult:
        return _failure(
            self.step_type,
            "Point Region Grow requires a point prompt; run it from cursor/action point flow or method graph point input.",
            "point_prompt_missing",
        )

    def run_with_point(self, panel, current_img: np.ndarray, point_xy: Tuple[int, int], params: Dict[str, Any]) -> CVResult:
        return self._run_point(current_img, point_xy, params)

    def run_as_step(self, img: np.ndarray, params: Dict[str, Any], state: Dict[str, Any], *, panel=None) -> CVResult:
        point = _point_from_state(state)
        if point is None:
            return _failure(
                self.step_type,
                "Point Region Grow pipeline step requires state.prompt.point.",
                "point_prompt_missing",
            )
        return self._run_point(img, point, params)


class ShapeAnalyzeCVMethod(ImageToElementsMethod):
    name = "Shape-Analyze"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Shape Analyze")
    step_type = "shape_analyze"
    presentation_support = "exact_mask"
    category = "gui"

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("threshold_mode", QCoreApplication.translate("CVParameterLabels", "Threshold"), "choice", "auto", choices=(Choice("auto", QCoreApplication.translate("CVParameterLabels", "Otsu")), Choice("adaptive", QCoreApplication.translate("CVParameterLabels", "Adaptive")))),
            ParamDef("blur", QCoreApplication.translate("CVParameterLabels", "Blur"), "int", 3, 0, 31, 1),
            ParamDef("area_min", QCoreApplication.translate("CVParameterLabels", "Area min"), "float", 4.0, 0.0, 999999.0, 1.0, scrub_scale="log", log_floor=1.0),
            ParamDef("area_max", QCoreApplication.translate("CVParameterLabels", "Area max"), "float", 999999.0, 0.0, 999999.0, 1.0, scrub_scale="log", log_floor=1.0),
            ParamDef("max_items", QCoreApplication.translate("CVParameterLabels", "Max items"), "int", 200, 1, 2000, 1),
            output_mode_param("auto"),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def _run(self, img: np.ndarray, params: Dict[str, Any], state: Dict[str, Any] | None) -> CVResult:
        contours = None
        if state is not None:
            contours = state.get("contours")
        mask = None
        metrics: Dict[str, Any] = {}
        if not contours:
            contours, mask, metrics = contours_from_gui_image(
                img,
                threshold_mode=str(params.get("threshold_mode", "auto") or "auto"),
                blur=int(params.get("blur", 3) or 0),
                area_min=float(params.get("area_min", 4.0) or 0.0),
            )
        elements, shape_metrics = analyze_shapes(
            img.shape[:2],
            contours or [],
            area_min=float(params.get("area_min", 4.0) or 0.0),
            area_max=float(params.get("area_max", 999999.0) or 999999.0),
            max_items=int(params.get("max_items", 200) or 200),
        )
        metrics.update(shape_metrics)
        if mask is None:
            mask = mask_from_boxes(img.shape[:2], [item["bbox"] for item in elements])
        return _elements_result(
            source=self.step_type,
            img=img,
            elements=elements,
            mask=mask,
            contours=contours,
            metrics=metrics,
        )

    def run(self, panel, roi_img: np.ndarray, params: Dict[str, Any], *, force_save: bool = False) -> CVResult:
        return self._run(roi_img, params, None)

    def run_as_step(self, img: np.ndarray, params: Dict[str, Any], state: Dict[str, Any], *, panel=None) -> CVResult:
        return self._run(img, params, state)


class LineRectLayoutCVMethod(ImageToElementsMethod):
    name = "Line-Rect-Layout"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Line / Rect Layout")
    step_type = "line_rect_layout"
    presentation_support = "exact_mask"
    category = "gui"

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("min_line_length", QCoreApplication.translate("CVParameterLabels", "Line min"), "int", 16, 1, 4096, 1),
            ParamDef("min_rect_area", QCoreApplication.translate("CVParameterLabels", "Rect area"), "float", 36.0, 0.0, 999999.0, 1.0, scrub_scale="log", log_floor=1.0),
            ParamDef("axis_tolerance_deg", QCoreApplication.translate("CVParameterLabels", "Axis tol"), "float", 12.0, 0.0, 45.0, 0.5, suffix=QCoreApplication.translate("CVParameterLabels", " deg")),
            ParamDef("max_items", QCoreApplication.translate("CVParameterLabels", "Max items"), "int", 250, 1, 2000, 1),
            output_mode_param("auto"),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def _run(self, img: np.ndarray, params: Dict[str, Any]) -> CVResult:
        elements, contours, mask, metrics = line_rect_layout(
            img,
            min_line_length=int(params.get("min_line_length", 16) or 16),
            min_rect_area=float(params.get("min_rect_area", 36.0) or 0.0),
            axis_tolerance_deg=float(params.get("axis_tolerance_deg", 12.0) or 0.0),
            max_items=int(params.get("max_items", 250) or 250),
        )
        return _elements_result(
            source=self.step_type,
            img=img,
            elements=elements,
            mask=mask,
            contours=contours,
            metrics=metrics,
        )

    def run(self, panel, roi_img: np.ndarray, params: Dict[str, Any], *, force_save: bool = False) -> CVResult:
        return self._run(roi_img, params)

    def run_as_step(self, img: np.ndarray, params: Dict[str, Any], state: Dict[str, Any], *, panel=None) -> CVResult:
        return self._run(img, params)


class FeatureMatchCVMethod(ExplicitReferenceMethod, ImageToDetectionsMethod):
    name = "Feature-Match"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Feature Match")
    step_type = "feature_match"
    category = "gui"
    input_ports = (
        CVInputPort("image", CVDataKind.IMAGE, "Image"),
        CVInputPort("reference", CVDataKind.IMAGE, "Reference", optional=True),
    )

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("reference_path", QCoreApplication.translate("CVParameterLabels", "Reference path"), "str", ""),
            ParamDef("detector", QCoreApplication.translate("CVParameterLabels", "Detector"), "choice", "orb", choices=(Choice("orb", QCoreApplication.translate("CVParameterLabels", "ORB")), Choice("akaze", QCoreApplication.translate("CVParameterLabels", "AKAZE")), Choice("sift", QCoreApplication.translate("CVParameterLabels", "SIFT")))),
            ParamDef("max_features", QCoreApplication.translate("CVParameterLabels", "Features"), "int", 1000, 32, 10000, 32),
            ParamDef("ratio", QCoreApplication.translate("CVParameterLabels", "Ratio"), "float", 0.75, 0.1, 1.0, 0.01),
            ParamDef("min_matches", QCoreApplication.translate("CVParameterLabels", "Min matches"), "int", 8, 2, 500, 1),
            ParamDef("ransac_reproj_threshold", QCoreApplication.translate("CVParameterLabels", "RANSAC"), "float", 5.0, 0.1, 50.0, 0.1),
            output_mode_param("auto"),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def _run(self, img: np.ndarray, params: Dict[str, Any], connected_inputs: Dict[str, Any] | None) -> CVResult:
        try:
            reference, source = resolve_explicit_reference(
                params,
                connected_inputs,
                port_key="reference",
                path_param="reference_path",
            )
        except ReferenceInputError as exc:
            return _failure(self.step_type, str(exc), exc.code)
        if reference is None:
            return _failure(
                self.step_type,
                "Feature Match requires a connected reference image or reference_path.",
                "reference_missing",
            )
        detections, metrics = feature_match(
            img,
            reference,
            detector=str(params.get("detector", "orb") or "orb"),
            max_features=int(params.get("max_features", 1000) or 1000),
            ratio=float(params.get("ratio", 0.75) or 0.75),
            min_matches=int(params.get("min_matches", 8) or 8),
            ransac_reproj_threshold=float(params.get("ransac_reproj_threshold", 5.0) or 5.0),
        )
        metrics["reference_source"] = source
        mask = mask_from_boxes(img.shape[:2], [item["bbox"] for item in detections])
        return _detections_result(
            source=self.step_type,
            img=img,
            detections=detections,
            mask=mask,
            metrics=metrics,
        )

    def run(self, panel, roi_img: np.ndarray, params: Dict[str, Any], *, force_save: bool = False) -> CVResult:
        return self._run(roi_img, params, None)

    def run_as_step(self, img: np.ndarray, params: Dict[str, Any], state: Dict[str, Any], *, panel=None) -> CVResult:
        return self._run(img, params, None)


class BeforeAfterDiffCVMethod(ExplicitReferenceMethod, ImageToDetectionsMethod):
    name = "Before-After-Diff"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Before / After Diff")
    step_type = "before_after_diff"
    category = "gui"
    input_ports = (
        CVInputPort("image", CVDataKind.IMAGE, "After image"),
        CVInputPort("reference", CVDataKind.IMAGE, "Before / reference", optional=True),
    )

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("reference_path", QCoreApplication.translate("CVParameterLabels", "Before path"), "str", ""),
            ParamDef("color_space", QCoreApplication.translate("CVParameterLabels", "Color"), "choice", "lab", choices=(Choice("lab", QCoreApplication.translate("CVParameterLabels", "Lab")), Choice("gray", QCoreApplication.translate("CVParameterLabels", "Gray")), Choice("bgr", QCoreApplication.translate("CVParameterLabels", "BGR")))),
            ParamDef("threshold", QCoreApplication.translate("CVParameterLabels", "Threshold"), "float", 24.0, 0.0, 255.0, 1.0),
            ParamDef("min_area", QCoreApplication.translate("CVParameterLabels", "Min area"), "int", 8, 0, 1_000_000, 1),
            ParamDef("close_k", QCoreApplication.translate("CVParameterLabels", "Close"), "int", 3, 0, 31, 1),
            ParamDef("align", QCoreApplication.translate("CVParameterLabels", "Align"), "bool", False),
            output_mode_param("auto"),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def _run(self, img: np.ndarray, params: Dict[str, Any], connected_inputs: Dict[str, Any] | None) -> CVResult:
        try:
            reference, source = resolve_explicit_reference(
                params,
                connected_inputs,
                port_key="reference",
                path_param="reference_path",
            )
        except ReferenceInputError as exc:
            return _failure(self.step_type, str(exc), exc.code)
        if reference is None:
            return _failure(
                self.step_type,
                "Before / After Diff requires a connected reference image or reference_path.",
                "reference_missing",
            )
        mask, contours, detections, metrics = before_after_diff(
            reference,
            img,
            color_space=str(params.get("color_space", "lab") or "lab"),
            threshold=float(params.get("threshold", 24.0)),
            min_area=int(params.get("min_area", 8) or 0),
            close_k=int(params.get("close_k", 3) or 0),
            align=bool(params.get("align", False)),
        )
        metrics["reference_source"] = source
        return _detections_result(
            source=self.step_type,
            img=img,
            detections=detections,
            mask=mask,
            contours=contours,
            metrics=metrics,
        )

    def run(self, panel, roi_img: np.ndarray, params: Dict[str, Any], *, force_save: bool = False) -> CVResult:
        return self._run(roi_img, params, None)

    def run_as_step(self, img: np.ndarray, params: Dict[str, Any], state: Dict[str, Any], *, panel=None) -> CVResult:
        return self._run(img, params, None)


class AlignToReferenceCVMethod(ExplicitReferenceMethod, ImageToImageStep):
    name = "Align-To-Reference"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Align To Reference")
    step_type = "align_to_reference"
    category = "gui"
    pipeline_only = False
    supports_ui = True
    changes_geometry = True
    input_ports = (
        CVInputPort("image", CVDataKind.IMAGE, "Image"),
        CVInputPort("reference", CVDataKind.IMAGE, "Reference", optional=True),
    )

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("reference_path", QCoreApplication.translate("CVParameterLabels", "Reference path"), "str", ""),
            ParamDef("mode", QCoreApplication.translate("CVParameterLabels", "Mode"), "choice", "phase", choices=(Choice("phase", QCoreApplication.translate("CVParameterLabels", "Phase")), Choice("ecc", QCoreApplication.translate("CVParameterLabels", "ECC")))),
            ParamDef("warp_mode", QCoreApplication.translate("CVParameterLabels", "ECC warp"), "choice", "translation", choices=(Choice("translation", QCoreApplication.translate("CVParameterLabels", "Translation")), Choice("euclidean", QCoreApplication.translate("CVParameterLabels", "Euclidean")), Choice("affine", QCoreApplication.translate("CVParameterLabels", "Affine")))),
            ParamDef("max_iterations", QCoreApplication.translate("CVParameterLabels", "ECC iter"), "int", 50, 1, 500, 1),
            ParamDef("epsilon", QCoreApplication.translate("CVParameterLabels", "ECC eps"), "float", 0.0001, 0.000001, 0.01, 0.0001, decimals=6),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def _run(self, img: np.ndarray, params: Dict[str, Any], connected_inputs: Dict[str, Any] | None) -> CVResult:
        try:
            reference, source = resolve_explicit_reference(
                params,
                connected_inputs,
                port_key="reference",
                path_param="reference_path",
            )
        except ReferenceInputError as exc:
            return _failure(self.step_type, str(exc), exc.code)
        if reference is None:
            return _failure(
                self.step_type,
                "Align To Reference requires a connected reference image or reference_path.",
                "reference_missing",
            )
        aligned, matrix, metrics = align_to_reference(
            img,
            reference,
            mode=str(params.get("mode", "phase") or "phase"),
            warp_mode=str(params.get("warp_mode", "translation") or "translation"),
            max_iterations=int(params.get("max_iterations", 50) or 50),
            epsilon=float(params.get("epsilon", 0.0001) or 0.0001),
        )
        metrics["reference_source"] = source
        preview = _bgr_to_qimage(aligned)
        return CVResult(
            image=aligned,
            metrics=metrics,
            preview_qimg=preview,
            data={"alignment_matrix": matrix.tolist()},
            spatial_update=CVSpatialUpdate.from_matrix(
                matrix,
                output_shape=aligned.shape,
                changes_geometry=True,
                reason=self.step_type,
            ),
        )

    def run(self, panel, roi_img: np.ndarray, params: Dict[str, Any], *, force_save: bool = False) -> CVResult:
        return self._run(roi_img, params, None)

    def run_as_step(self, img: np.ndarray, params: Dict[str, Any], state: Dict[str, Any], *, panel=None) -> CVResult:
        return self._run(img, params, None)


class TargetTrackKltCVMethod(ImageToDetectionsMethod):
    name = "Target-Track-KLT"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Target Track (KLT)")
    step_type = "target_track_klt"
    category = "gui"

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("reference_path", QCoreApplication.translate("CVParameterLabels", "Before path"), "str", ""),
            ParamDef("reference_key", QCoreApplication.translate("CVParameterLabels", "Before key"), "str", "before_image"),
            ParamDef("bbox_x", QCoreApplication.translate("CVParameterLabels", "BBox X"), "int", 0, 0, 100000, 1),
            ParamDef("bbox_y", QCoreApplication.translate("CVParameterLabels", "BBox Y"), "int", 0, 0, 100000, 1),
            ParamDef("bbox_w", QCoreApplication.translate("CVParameterLabels", "BBox W"), "int", 0, 0, 100000, 1, special_value_text=QCoreApplication.translate("CVParameterLabels", "Auto")),
            ParamDef("bbox_h", QCoreApplication.translate("CVParameterLabels", "BBox H"), "int", 0, 0, 100000, 1, special_value_text=QCoreApplication.translate("CVParameterLabels", "Auto")),
            ParamDef("max_corners", QCoreApplication.translate("CVParameterLabels", "Corners"), "int", 64, 4, 1000, 1),
            ParamDef("quality_level", QCoreApplication.translate("CVParameterLabels", "Quality"), "float", 0.01, 0.0001, 0.5, 0.001, decimals=4),
            ParamDef("min_distance", QCoreApplication.translate("CVParameterLabels", "Min dist"), "float", 3.0, 1.0, 100.0, 0.5),
            ParamDef("min_points", QCoreApplication.translate("CVParameterLabels", "Min points"), "int", 4, 1, 200, 1),
            output_mode_param("auto"),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def _run(self, img: np.ndarray, params: Dict[str, Any], state: Dict[str, Any] | None) -> CVResult:
        payload_state = dict(state or {})
        try:
            reference, source = _resolve_image_from_ref(
                params,
                payload_state,
                path_param="reference_path",
                key_param="reference_key",
                default_key="before_image",
            )
        except ValueError as exc:
            return _failure(self.step_type, str(exc), "reference_load_failed")
        if reference is None:
            return _failure(
                self.step_type,
                "Target Track KLT requires reference_path or a state image under reference_key.",
                "reference_missing",
            )
        box = _bbox_from_params_or_state(params, payload_state)
        if box is None:
            return _failure(
                self.step_type,
                "Target Track KLT requires bbox params or a prior detection/element bbox in state.",
                "bbox_missing",
            )
        detections, metrics = target_track_klt(
            reference,
            img,
            box,
            max_corners=int(params.get("max_corners", 64) or 64),
            quality_level=float(params.get("quality_level", 0.01) or 0.01),
            min_distance=float(params.get("min_distance", 3.0) or 3.0),
            min_points=int(params.get("min_points", 4) or 4),
        )
        metrics["reference_source"] = source
        mask = mask_from_boxes(img.shape[:2], [item["bbox"] for item in detections])
        return _detections_result(
            source=self.step_type,
            img=img,
            detections=detections,
            mask=mask,
            metrics=metrics,
        )

    def run(self, panel, roi_img: np.ndarray, params: Dict[str, Any], *, force_save: bool = False) -> CVResult:
        return self._run(roi_img, params, None)

    def run_as_step(self, img: np.ndarray, params: Dict[str, Any], state: Dict[str, Any], *, panel=None) -> CVResult:
        return self._run(img, params, state)


class UiLayoutParserLocalCVMethod(ImageToElementsMethod):
    name = "UI-Layout-Local"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "UI Layout (Local)")
    step_type = "ui_layout_parser_local"
    presentation_support = "exact_mask"
    category = "gui"

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("include_ocr_data", QCoreApplication.translate("CVParameterLabels", "Use OCR"), "bool", True),
            ParamDef("max_items", QCoreApplication.translate("CVParameterLabels", "Max items"), "int", 300, 1, 3000, 1),
            output_mode_param("auto"),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def _run(self, img: np.ndarray, params: Dict[str, Any], state: Dict[str, Any] | None) -> CVResult:
        text_items: Sequence[Any] = ()
        if bool(params.get("include_ocr_data", True)) and state is not None:
            data = state.get("data") if isinstance(state.get("data"), dict) else {}
            metrics = state.get("metrics") if isinstance(state.get("metrics"), dict) else {}
            text_items = data.get("ocr_data") or data.get("ocr_lines") or metrics.get("ocr_data") or ()
        elements, mask, metrics = assemble_ui_layout(
            img,
            text_items=text_items,
            max_items=int(params.get("max_items", 300) or 300),
        )
        return _elements_result(
            source=self.step_type,
            img=img,
            elements=elements,
            mask=mask,
            contours=None,
            metrics=metrics,
        )

    def run(self, panel, roi_img: np.ndarray, params: Dict[str, Any], *, force_save: bool = False) -> CVResult:
        return self._run(roi_img, params, None)

    def run_as_step(self, img: np.ndarray, params: Dict[str, Any], state: Dict[str, Any], *, panel=None) -> CVResult:
        return self._run(img, params, state)


class VisualReIdCVMethod(ImageToElementsMethod):
    name = "Visual-ReID"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Visual ReID")
    step_type = "visual_reid"
    category = "gui"

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("reference_hash", QCoreApplication.translate("CVParameterLabels", "Reference hash"), "str", ""),
            ParamDef("max_items", QCoreApplication.translate("CVParameterLabels", "Max items"), "int", 200, 1, 2000, 1),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def _run(self, img: np.ndarray, params: Dict[str, Any], state: Dict[str, Any] | None) -> CVResult:
        candidates = _candidate_items_from_state(dict(state or {}))
        elements, metrics = visual_reid_fingerprints(
            img,
            candidates=candidates,
            reference_hash=str(params.get("reference_hash", "") or ""),
            max_items=int(params.get("max_items", 200) or 200),
        )
        mask = mask_from_boxes(img.shape[:2], [item["bbox"] for item in elements])
        return _elements_result(
            source=self.step_type,
            img=img,
            elements=elements,
            mask=mask,
            metrics=metrics,
        )

    def run(self, panel, roi_img: np.ndarray, params: Dict[str, Any], *, force_save: bool = False) -> CVResult:
        return self._run(roi_img, params, None)

    def run_as_step(self, img: np.ndarray, params: Dict[str, Any], state: Dict[str, Any], *, panel=None) -> CVResult:
        return self._run(img, params, state)
