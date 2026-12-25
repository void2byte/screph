from __future__ import annotations

from PySide6.QtCore import QCoreApplication

from typing import Any, Dict, Tuple

import cv2
import numpy as np

from vision.cv_algorithms.components import (
    COMPONENT_EVIDENCE_SCHEMA_VERSION,
    analyze_binary_components,
)

from ...methods.core.nodes import ImageToImageStep, MaskToMaskStep, TypedCVMethod
from ...methods.core.schema import Choice, ParamDef
from ...methods.core.schema_helpers import defaults_from_schema
from ...methods.core.spatial import ensure_spatial_state
from ...methods.core.types import (
    CVDataKind,
    CVInputPort,
    CVNodeFamily,
    CVOutputPort,
    CVResult,
    CVResultStatus,
)
from ..runtime_resources import INDUSTRIAL_COMPONENT_MATERIAL_KEY


class NormalizeLightingStep(ImageToImageStep):
    name = "_IndustrialNormalizeLighting"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Normalize Lighting")
    step_type = "normalize_lighting"
    category = "industrial"

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef(
                "method",
                QCoreApplication.translate("CVParameterLabels", "Method"),
                "choice",
                "clahe",
                choices=(
                    Choice("clahe", QCoreApplication.translate("CVParameterLabels", "CLAHE")),
                    Choice("equalize_hist", QCoreApplication.translate("CVParameterLabels", "Histogram equalization")),
                ),
            ),
            ParamDef(
                "clip_limit",
                QCoreApplication.translate("CVParameterLabels", "Clip limit"),
                "float",
                2.0,
                0.01,
                100.0,
                0.1,
                decimals=2,
            ),
            ParamDef(
                "tile_grid_size",
                QCoreApplication.translate("CVParameterLabels", "Tile grid size"),
                "int",
                8,
                2,
                64,
                1,
            ),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def run(
        self,
        panel,
        roi_img: np.ndarray,
        params: Dict[str, Any],
        *,
        force_save: bool = False,
    ) -> CVResult:
        return self.run_as_step(roi_img, params, {}, panel=panel)

    def run_as_step(
        self,
        img: np.ndarray,
        params: Dict[str, Any],
        state: Dict[str, Any],
        *,
        panel=None,
    ) -> CVResult:
        if not isinstance(img, np.ndarray) or img.size == 0 or img.ndim not in {2, 3}:
            return _config_failure(
                self.step_type,
                "normalize_lighting requires a non-empty grayscale or BGR image.",
            )
        if img.dtype != np.uint8:
            return _config_failure(
                self.step_type,
                "normalize_lighting requires an uint8 image.",
            )
        method = str(params.get("method", "clahe") or "clahe").strip().lower()
        if method not in {"clahe", "equalize_hist"}:
            return _config_failure(
                self.step_type,
                f"Unsupported normalize_lighting method: {method!r}.",
            )
        if img.ndim == 3 and img.shape[2] != 3:
            return _config_failure(
                self.step_type,
                "normalize_lighting accepts only single-channel or three-channel images.",
            )

        channel, restore = _lighting_channel(img)
        if method == "clahe":
            clip_limit = float(params.get("clip_limit", 2.0) or 0.0)
            tile_grid_size = int(params.get("tile_grid_size", 8) or 0)
            if clip_limit <= 0.0:
                return _config_failure(
                    self.step_type,
                    "normalize_lighting clip_limit must be positive.",
                )
            if tile_grid_size < 2:
                return _config_failure(
                    self.step_type,
                    "normalize_lighting tile_grid_size must be at least 2.",
                )
            normalized = cv2.createCLAHE(
                clipLimit=clip_limit,
                tileGridSize=(tile_grid_size, tile_grid_size),
            ).apply(channel)
        else:
            normalized = cv2.equalizeHist(channel)

        output = restore(normalized)
        return CVResult(
            image=output,
            metrics={
                "industrial.normalize_lighting.method": method,
                "industrial.normalize_lighting.input_std": float(np.std(channel)),
                "industrial.normalize_lighting.output_std": float(np.std(normalized)),
            },
            status=CVResultStatus.OK,
        )


class MorphologyStep(MaskToMaskStep):
    name = "_IndustrialMorphology"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Morphology")
    step_type = "morphology"
    category = "industrial"

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef(
                "operation",
                QCoreApplication.translate("CVParameterLabels", "Operation"),
                "choice",
                "open",
                choices=(
                    Choice("open", QCoreApplication.translate("CVParameterLabels", "Open")),
                    Choice("close", QCoreApplication.translate("CVParameterLabels", "Close")),
                    Choice("erode", QCoreApplication.translate("CVParameterLabels", "Erode")),
                    Choice("dilate", QCoreApplication.translate("CVParameterLabels", "Dilate")),
                ),
            ),
            ParamDef("kernel_size", QCoreApplication.translate("CVParameterLabels", "Kernel size"), "int", 3, 1, 99, 2),
            ParamDef("iterations", QCoreApplication.translate("CVParameterLabels", "Iterations"), "int", 1, 1, 100, 1),
            ParamDef(
                "kernel_shape",
                QCoreApplication.translate("CVParameterLabels", "Kernel shape"),
                "choice",
                "ellipse",
                choices=(
                    Choice("ellipse", QCoreApplication.translate("CVParameterLabels", "Ellipse")),
                    Choice("rect", QCoreApplication.translate("CVParameterLabels", "Rectangle")),
                    Choice("cross", QCoreApplication.translate("CVParameterLabels", "Cross")),
                ),
            ),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def run(self, panel, roi_img, params, *, force_save: bool = False) -> CVResult:
        return CVResult()

    def run_as_step(
        self,
        img: np.ndarray,
        params: Dict[str, Any],
        state: Dict[str, Any],
        *,
        panel=None,
    ) -> CVResult:
        raw_mask = state.get("mask")
        if raw_mask is None:
            return CVResult.failure(
                "morphology requires an existing mask.",
                status=CVResultStatus.USER_CONFIG_ERROR,
                code="industrial_mask_required",
                source=self.step_type,
            )
        mask_array = np.asarray(raw_mask)
        if mask_array.size == 0 or mask_array.ndim not in {2, 3}:
            return _config_failure(
                self.step_type,
                "morphology requires a non-empty grayscale or BGR mask.",
            )
        if mask_array.ndim == 3 and mask_array.shape[2] != 3:
            return _config_failure(
                self.step_type,
                "morphology accepts only single-channel or three-channel masks.",
            )
        mask = _mask_uint8(raw_mask)
        operation = str(params.get("operation", "open") or "open").strip().lower()
        operation_codes = {
            "open": cv2.MORPH_OPEN,
            "close": cv2.MORPH_CLOSE,
            "erode": cv2.MORPH_ERODE,
            "dilate": cv2.MORPH_DILATE,
        }
        if operation not in operation_codes:
            return _config_failure(
                self.step_type,
                f"Unsupported morphology operation: {operation!r}.",
            )
        kernel_size = int(params.get("kernel_size", 3) or 0)
        iterations = int(params.get("iterations", 1) or 0)
        if kernel_size < 1 or kernel_size % 2 == 0:
            return _config_failure(
                self.step_type,
                "morphology kernel_size must be a positive odd integer.",
            )
        if iterations < 1:
            return _config_failure(
                self.step_type,
                "morphology iterations must be positive.",
            )
        shape = str(params.get("kernel_shape", "ellipse") or "ellipse").strip().lower()
        shape_codes = {
            "ellipse": cv2.MORPH_ELLIPSE,
            "rect": cv2.MORPH_RECT,
            "cross": cv2.MORPH_CROSS,
        }
        if shape not in shape_codes:
            return _config_failure(
                self.step_type,
                f"Unsupported morphology kernel_shape: {shape!r}.",
            )
        kernel = cv2.getStructuringElement(
            shape_codes[shape],
            (kernel_size, kernel_size),
        )
        output = cv2.morphologyEx(
            mask,
            operation_codes[operation],
            kernel,
            iterations=iterations,
        )
        return CVResult(
            mask=output,
            metrics={
                "industrial.morphology.operation": operation,
                "industrial.morphology.input_pixels": int(np.count_nonzero(mask)),
                "industrial.morphology.output_pixels": int(np.count_nonzero(output)),
            },
            status=CVResultStatus.OK,
        )


class ConnectedComponentsStep(TypedCVMethod):
    name = "_IndustrialConnectedComponents"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Connected Components")
    step_type = "connected_components"
    category = "industrial"
    pipeline_only = True
    supports_ui = False
    node_family = CVNodeFamily.GENERAL
    input_ports = (
        CVInputPort("mask", CVDataKind.MASK, "Mask"),
    )
    output_ports = (
        CVOutputPort("elements", CVDataKind.ELEMENTS, "Components"),
        CVOutputPort("mask", CVDataKind.MASK, "Filtered mask"),
    )

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef(
                "connectivity",
                QCoreApplication.translate("CVParameterLabels", "Connectivity"),
                "choice",
                8,
                choices=(Choice(4, QCoreApplication.translate("CVParameterLabels", "4")), Choice(8, QCoreApplication.translate("CVParameterLabels", "8"))),
            ),
            ParamDef("area_min", QCoreApplication.translate("CVParameterLabels", "Area min"), "int", 1, 1, 1000000000, 1),
            ParamDef(
                "area_max",
                QCoreApplication.translate("CVParameterLabels", "Area max"),
                "int",
                1000000000,
                1,
                1000000000,
                1,
            ),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def run(self, panel, roi_img, params, *, force_save: bool = False) -> CVResult:
        return CVResult.failure(
            "connected_components requires an existing mask.",
            status=CVResultStatus.USER_CONFIG_ERROR,
            code="industrial_mask_required",
            source=self.step_type,
        )

    def run_as_step(
        self,
        img: np.ndarray,
        params: Dict[str, Any],
        state: Dict[str, Any],
        *,
        panel=None,
    ) -> CVResult:
        raw_mask = state.get("mask")
        if raw_mask is None:
            return CVResult.failure(
                "connected_components requires an existing mask.",
                status=CVResultStatus.USER_CONFIG_ERROR,
                code="industrial_mask_required",
                source=self.step_type,
            )
        mask_array = np.asarray(raw_mask)
        if mask_array.size == 0 or mask_array.ndim != 2:
            return _config_failure(
                self.step_type,
                "connected_components requires a non-empty single-channel mask.",
            )
        mask = _mask_uint8(mask_array)
        unique_values = set(int(value) for value in np.unique(mask_array))
        if not unique_values.issubset({0, 255}):
            return _config_failure(
                self.step_type,
                "connected_components requires a binary mask with values 0 and 255.",
            )
        try:
            connectivity = int(params.get("connectivity", 8))
            area_min = int(params.get("area_min", 1))
            area_max = int(params.get("area_max", 1000000000))
        except (TypeError, ValueError) as exc:
            return _config_failure(
                self.step_type,
                f"connected_components parameters are invalid: {exc}",
            )
        if connectivity not in {4, 8}:
            return _config_failure(
                self.step_type,
                "connected_components connectivity must be 4 or 8.",
            )
        if area_min < 1 or area_max < area_min:
            return _config_failure(
                self.step_type,
                "connected_components requires 1 <= area_min <= area_max.",
            )

        try:
            analysis = analyze_binary_components(
                mask,
                source_image=img,
                connectivity=connectivity,
                area_min=area_min,
                area_max=area_max,
            )
        except (TypeError, ValueError) as exc:
            return _config_failure(
                self.step_type,
                f"connected_components input is invalid: {exc}",
            )
        filtered_mask = analysis.filtered_mask
        components: list[dict[str, Any]] = []
        links: list[dict[str, str]] = []
        for record in analysis.evidence:
            if not bool(record.get("accepted")):
                continue
            component_id = f"component_{len(components) + 1:03d}"
            component = {
                "component_id": component_id,
                "label": int(record["label"]),
                "space": "current_px",
                "bbox": dict(record["bbox"]),
                "area_px2": int(record["area_px2"]),
                "centroid": dict(record["centroid"]),
            }
            components.append(component)
            links.append(
                {
                    "component_id": component_id,
                    "evidence_id": str(record["evidence_id"]),
                }
            )

        industrial = _industrial_payload(state)
        context = _component_evidence_context(
            state,
            image=img,
            mask=mask,
            industrial=industrial,
        )
        industrial["components"] = components
        industrial["component_evidence_schema_version"] = (
            COMPONENT_EVIDENCE_SCHEMA_VERSION
        )
        industrial["component_evidence"] = [
            dict(item) for item in analysis.evidence
        ]
        industrial["component_evidence_links"] = links
        industrial["component_evidence_context"] = context
        # Canvas boxes participate in the pipeline's final spatial projection.
        # Measurements and centroids stay with the evidence in current pixels.
        elements = [
            {
                "component_id": item["component_id"],
                "label": item["label"],
                "bbox": dict(item["bbox"]),
                "bbox_format": "xywh",
            }
            for item in components
        ]
        return CVResult(
            mask=filtered_mask,
            elements=elements,
            data={
                "industrial": industrial,
                "elements": elements,
                INDUSTRIAL_COMPONENT_MATERIAL_KEY: {
                    "component_mask": np.ascontiguousarray(filtered_mask).copy(),
                    "component_source_image": np.ascontiguousarray(img).copy(),
                },
            },
            metrics={
                "industrial.connected_components.component_count": len(
                    components
                ),
                "industrial.connected_components.accepted_count": (
                    analysis.accepted_count
                ),
                "industrial.connected_components.rejected_count": (
                    analysis.rejected_count
                ),
                "industrial.connected_components.label_count": analysis.label_count,
                "industrial.connected_components.foreground_pixels": int(
                    np.count_nonzero(filtered_mask)
                ),
                "industrial.connected_components.input_foreground_pixels": int(
                    np.count_nonzero(mask)
                ),
            },
            status=(
                CVResultStatus.OK
                if components
                else CVResultStatus.OK_EMPTY
            ),
        )

class FilterContoursStep(TypedCVMethod):
    name = "_IndustrialFilterContours"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Filter Contours")
    step_type = "filter_contours"
    category = "industrial"
    pipeline_only = True
    supports_ui = False
    node_family = CVNodeFamily.GENERAL
    input_ports = (
        CVInputPort("contours", CVDataKind.CONTOURS, "Contours"),
    )
    output_ports = (
        CVOutputPort("contours", CVDataKind.CONTOURS, "Filtered contours"),
        CVOutputPort("mask", CVDataKind.MASK, "Mask", optional=True),
    )

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("area_min", QCoreApplication.translate("CVParameterLabels", "Area min"), "float", 0.0, 0.0, 999999999.0, 1.0),
            ParamDef("area_max", QCoreApplication.translate("CVParameterLabels", "Area max"), "float", 999999999.0, 0.0, 999999999.0, 1.0),
            ParamDef("circularity_min", QCoreApplication.translate("CVParameterLabels", "Circularity min"), "float", 0.0, 0.0, 1.0, 0.01),
            ParamDef("aspect_ratio_min", QCoreApplication.translate("CVParameterLabels", "Aspect ratio min"), "float", 0.0, 0.0, 1000000.0, 0.01),
            ParamDef("aspect_ratio_max", QCoreApplication.translate("CVParameterLabels", "Aspect ratio max"), "float", 1000000.0, 0.0, 1000000.0, 0.01),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def run(self, panel, roi_img, params, *, force_save: bool = False) -> CVResult:
        return CVResult()

    def run_as_step(
        self,
        img: np.ndarray,
        params: Dict[str, Any],
        state: Dict[str, Any],
        *,
        panel=None,
    ) -> CVResult:
        raw_contours = state.get("contours")
        if raw_contours is None:
            return CVResult.failure(
                "filter_contours requires existing contours.",
                status=CVResultStatus.USER_CONFIG_ERROR,
                code="industrial_contours_required",
                source=self.step_type,
            )
        contours = list(raw_contours or [])
        area_min = float(params.get("area_min", 0.0) or 0.0)
        area_max = float(params.get("area_max", 999999999.0) or 0.0)
        circularity_min = float(params.get("circularity_min", 0.0) or 0.0)
        aspect_min = float(params.get("aspect_ratio_min", 0.0) or 0.0)
        aspect_max = float(params.get("aspect_ratio_max", 1000000.0) or 0.0)
        if area_max < area_min:
            return _config_failure(
                self.step_type,
                "filter_contours area_max must be greater than or equal to area_min.",
            )
        if aspect_max < aspect_min:
            return _config_failure(
                self.step_type,
                "filter_contours aspect_ratio_max must be greater than or equal to aspect_ratio_min.",
            )

        filtered: list[np.ndarray] = []
        for contour in contours:
            area = float(cv2.contourArea(contour))
            if area < area_min or area > area_max:
                continue
            perimeter = float(cv2.arcLength(contour, True))
            circularity = (
                0.0
                if perimeter <= 0.0
                else float(4.0 * np.pi * area / (perimeter * perimeter))
            )
            if circularity < circularity_min:
                continue
            _x, _y, width, height = cv2.boundingRect(contour)
            aspect_ratio = float(width) / float(height) if height > 0 else 0.0
            if aspect_ratio < aspect_min or aspect_ratio > aspect_max:
                continue
            filtered.append(contour)

        industrial = _industrial_payload(state)
        industrial["contour_filter"] = {
            "input_count": len(contours),
            "output_count": len(filtered),
            "area_min": area_min,
            "area_max": area_max,
            "circularity_min": circularity_min,
            "aspect_ratio_min": aspect_min,
            "aspect_ratio_max": aspect_max,
        }
        return CVResult(
            mask=_mask_uint8(state.get("mask")) if state.get("mask") is not None else None,
            contours=filtered,
            data={"industrial": industrial},
            metrics={
                "industrial.filter_contours.input_count": len(contours),
                "industrial.filter_contours.output_count": len(filtered),
                "contours_count": len(filtered),
            },
            status=CVResultStatus.OK if filtered else CVResultStatus.OK_EMPTY,
        )


def _lighting_channel(image: np.ndarray):
    if image.ndim == 2:
        return image.copy(), lambda channel: channel
    lab = cv2.cvtColor(image, cv2.COLOR_BGR2LAB)
    _lightness, channel_a, channel_b = cv2.split(lab)

    def restore(lightness: np.ndarray) -> np.ndarray:
        return cv2.cvtColor(
            cv2.merge((lightness, channel_a, channel_b)),
            cv2.COLOR_LAB2BGR,
        )

    return lab[:, :, 0], restore


def _mask_uint8(mask: Any) -> np.ndarray:
    array = np.asarray(mask)
    if array.ndim == 3:
        array = cv2.cvtColor(array, cv2.COLOR_BGR2GRAY)
    return (array > 0).astype(np.uint8) * 255


def _industrial_payload(state: Dict[str, Any]) -> dict[str, Any]:
    data = dict(state.get("data", {}) or {})
    return dict(data.get("industrial", {}) or {})


def _component_evidence_context(
    state: Dict[str, Any],
    *,
    image: np.ndarray,
    mask: np.ndarray,
    industrial: dict[str, Any],
) -> dict[str, Any]:
    data = dict(state.get("data", {}) or {})
    spatial = ensure_spatial_state(
        data,
        base_image=state.get("base_img"),
        current_image=image,
    )
    source = dict(industrial.get("source", {}) or {})
    metadata = dict(source.get("metadata", {}) or {})
    context = dict(industrial.get("component_evidence_context", {}) or {})
    source_ref = str(
        context.get("canonical_source_ref")
        or metadata.get("canonical_source_ref")
        or source.get("source_ref")
        or "legacy_pipeline_input"
    )
    current_to_canonical = spatial.current_to_base_matrix()
    base_shape = tuple(int(item) for item in spatial.base_shape)
    canonical_size = (
        [base_shape[1], base_shape[0]]
        if len(base_shape) >= 2
        else [int(mask.shape[1]), int(mask.shape[0])]
    )
    context.update(
        {
            "schema_version": COMPONENT_EVIDENCE_SCHEMA_VERSION,
            "canonical_source_ref": source_ref,
            "source_revision": int(context.get("source_revision", 0) or 0),
            "context_revision": int(context.get("context_revision", 0) or 0),
            "input_presentation_id": context.get("input_presentation_id"),
            "material_revision": context.get("material_revision"),
            "mask_space": "current_px",
            "mask_size": [int(mask.shape[1]), int(mask.shape[0])],
            "canonical_size": canonical_size,
            "current_to_canonical_matrix": [
                [float(value) for value in row]
                for row in np.asarray(current_to_canonical, dtype=np.float64)
            ],
            "intensity_source_ref": str(
                context.get("intensity_source_ref")
                or source.get("source_ref")
                or source_ref
            ),
            "intensity_source_revision": context.get(
                "intensity_source_revision",
                source.get("content_hash"),
            ),
            "execution_recipe_root": context.get("execution_recipe_root"),
            "execution_recipe_hash": context.get("execution_recipe_hash"),
        }
    )
    return context


def _config_failure(step_type: str, message: str) -> CVResult:
    return CVResult.failure(
        message,
        status=CVResultStatus.USER_CONFIG_ERROR,
        code="invalid_action_contract",
        source=step_type,
    )
