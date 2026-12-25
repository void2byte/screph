"""CV-owned typed wrapper for the pure declarative layout region builder."""

from __future__ import annotations

import numpy as np
from PySide6.QtCore import QCoreApplication

from vision.cv_algorithms.layout_regions import build_layout_regions
from ..core.base import BaseCVMethod
from ..core.schema import ParamDef
from ..core.types import CVDataKind, CVInputPort, CVOutputPort, CVResult, CVResultStatus


def _has_unchanged_spatial_lineage(frame, image):
    """Inherited elements have no remap generation receipt; accept identity only.

    Inspect the explicit owner record rather than the permissive spatial parser,
    which intentionally fills missing state for other CV consumers.
    """
    state = dict(getattr(frame, "data", {}) or {}).get("spatial")
    if not isinstance(state, dict) or image is not frame.working_image:
        return False
    if type(state.get("spatial_generation")) is not int or state["spatial_generation"] != 0:
        return False
    if type(state.get("content_generation")) is not int or state["content_generation"] < 0:
        return False
    for key in ("base_shape", "current_shape"):
        shape = state.get(key)
        if not isinstance(shape, (list, tuple)) or len(shape) not in {2, 3}:
            return False
        if any(type(value) is not int or value <= 0 for value in shape):
            return False
    if tuple(state["current_shape"]) != tuple(image.shape):
        return False
    base_image = frame.base_image
    if not isinstance(base_image, np.ndarray) or tuple(state["base_shape"]) != tuple(base_image.shape):
        return False
    if tuple(state["base_shape"][:2]) != tuple(image.shape[:2]):
        return False
    for key in ("base_to_current", "current_to_base"):
        raw = state.get(key)
        if not isinstance(raw, (list, tuple)) or len(raw) != 3 or any(
            not isinstance(row, (list, tuple)) or len(row) != 3 or
            any(type(value) not in {int, float} for value in row) for row in raw
        ):
            return False
        try:
            matrix = np.asarray(raw, dtype=float)
        except (KeyError, TypeError, ValueError):
            return False
        if matrix.shape != (3, 3) or not np.isfinite(matrix).all() or not np.array_equal(matrix, np.eye(3)):
            return False
    return True


class LayoutRegionsCVMethod(BaseCVMethod):
    name = "Layout-Regions"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Layout Regions")
    step_type = "layout_regions"
    category = "gui"
    supports_headless = True
    pipeline_only = True
    supports_ui = False
    replace_derived_payloads = True
    input_ports = (CVInputPort("image", CVDataKind.IMAGE, "Image"),
                   CVInputPort("elements", CVDataKind.ELEMENTS, "Observed layout candidates"),
                   CVInputPort("anchors", CVDataKind.DETECTIONS, "OCR anchor candidates", optional=True))
    output_ports = (CVOutputPort("detections", CVDataKind.DETECTIONS, "Named layout regions"),
                    CVOutputPort("mask", CVDataKind.MASK, "Region mask", optional=True))

    def get_params_schema(self, panel):
        return (ParamDef("rules", QCoreApplication.translate("LayoutRegionsCVMethod", "Region rules"), "json",
                        {"version": 1, "regions": []},
                        help=QCoreApplication.translate("LayoutRegionsCVMethod", "Define named regions from observed candidate edges. Each region needs left, right, top and bottom selectors and at least one detected boundary. Missing or ambiguous candidates produce no region.")),)

    def get_default_params(self, panel):
        return {"rules": {"version": 1, "regions": []}}

    def run_node_result(self, frame, params, *, context=None):
        connected = getattr(context, "connected_inputs", None)
        if connected is not None:
            image = connected.get("image")
            elements = connected.get("elements")
            anchors = connected.get("anchors")
        else:
            image, elements, anchors = frame.working_image, frame.elements, frame.detections
        if not isinstance(image, np.ndarray) or image.ndim not in {2, 3} or image.size == 0:
            return CVResult.failure(QCoreApplication.translate("LayoutRegionsCVMethod", "Layout Regions requires current image pixels"), code="layout_image_missing",
                                    status=CVResultStatus.USER_CONFIG_ERROR, source=self.step_type)
        if elements is None:
            return CVResult.failure(QCoreApplication.translate("LayoutRegionsCVMethod", "Connect observed layout elements before building regions"), code="layout_elements_missing",
                                    status=CVResultStatus.USER_CONFIG_ERROR, source=self.step_type)
        if not _has_unchanged_spatial_lineage(frame, image):
            return CVResult.failure(QCoreApplication.translate("LayoutRegionsCVMethod", "Layout candidates require an explicit unchanged image coordinate lineage. Transformed or missing spatial state cannot prove inherited candidate coordinates."),
                                    code="layout_spatial_unproven", status=CVResultStatus.USER_CONFIG_ERROR,
                                    source=self.step_type)
        try:
            detections, diagnostics, digest = build_layout_regions(tuple(map(int, image.shape)), elements,
                                                                 params.get("rules"), anchors=anchors)
        except (TypeError, ValueError, OverflowError) as exc:
            return CVResult.failure(str(exc), code="layout_rules_invalid", status=CVResultStatus.USER_CONFIG_ERROR,
                                    source=self.step_type)
        mask = np.zeros(image.shape[:2], np.uint8)
        for row in detections:
            x1, y1, x2, y2 = row["bbox"]
            mask[int(np.floor(y1)):int(np.ceil(y2)), int(np.floor(x1)):int(np.ceil(x2))] = 255
        return CVResult(detections=detections, mask=mask, replace_derived_payloads=True,
                        status=CVResultStatus.OK if detections else CVResultStatus.OK_EMPTY,
                        data={"layout_regions": {"rules_sha256": digest, "regions": diagnostics}},
                        metrics={"layout_region_count": len(detections), "layout_unmatched_count": len(diagnostics)-len(detections)})
