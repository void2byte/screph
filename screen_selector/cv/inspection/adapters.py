"""Adapters exposing raw/material/display evidence without adding a viewport."""

from __future__ import annotations

import numpy as np
from PySide6.QtGui import QImage

from screen_selector.selector.application.canvas.presentations.pixel_source_resolver import (CanvasPixelLayer, CanvasPixelSourceResolver)
from screen_selector.selector.application.qimage_array import qimage_rgba_view
from .contracts import (
    InspectionCapability,
    InspectionPluginDescriptor,
    InspectionReport,
    InspectionRequest,
    InspectionSampleLevel,
)


def canvas_presentation_evidence_descriptor() -> InspectionPluginDescriptor:
    """Describe only the evidence the generic raster adapter can produce."""
    return InspectionPluginDescriptor(
        plugin_id="canvas.presentation",
        label="Canvas presentation evidence",
        capabilities=(
            InspectionCapability.PIXEL_SAMPLE,
            InspectionCapability.HISTOGRAM,
            InspectionCapability.CLIPPING,
            InspectionCapability.COMPARISON,
            InspectionCapability.PROVENANCE,
        ),
    )


class CanvasPresentationInspectionAdapter:
    def __init__(
        self,
        *,
        source_provider,
        frame_provider,
        pixel_source_resolver=None,
        plugin_id="canvas.presentation",
    ) -> None:
        self._source_provider = source_provider
        self._frame_provider = frame_provider
        self._pixel_sources = pixel_source_resolver or CanvasPixelSourceResolver(
            source_provider=source_provider,
            frame_provider=frame_provider,
        )
        self.plugin_id = plugin_id

    def __call__(self, request: InspectionRequest) -> InspectionReport:
        source = self._source_provider()
        frame = self._frame_provider(request.presentation_id)
        diagnostics: list[dict] = []
        if source is None or frame is None:
            return InspectionReport(
                plugin_id=self.plugin_id, presentation_id=request.presentation_id,
                summary={"status": "unavailable"},
                diagnostics=({"code": "inspection_input_unavailable", "severity": "error"},),
            )
        if request.source_revision != frame.source_revision or request.context_revision != frame.context_revision:
            return InspectionReport(
                plugin_id=self.plugin_id, presentation_id=request.presentation_id,
                summary={"status": "stale"},
                diagnostics=({"code": "inspection_revision_stale", "severity": "error"},),
            )
        samples, histograms, clipped = {}, {}, {}
        for level in request.levels:
            resolution = self._pixel_sources.resolve(
                CanvasPixelLayer(level.value),
                presentation_id=request.presentation_id,
                require_canvas_mapping=False,
            )
            payload = resolution.payload
            if not resolution.available or payload is None:
                diagnostics.append(
                    {
                        "code": resolution.error_code
                        or f"{level.value}_unavailable",
                        "severity": "info",
                    }
                )
                continue
            array = self._array(payload)
            if array is None:
                diagnostics.append({"code": f"{level.value}_not_raster", "severity": "warning"})
                continue
            if level is InspectionSampleLevel.MATERIAL and frame.material_kind == "mask":
                diagnostics.append({"code": "mask_material_not_image_input", "severity": "info"})
            histograms[level.value] = self._histogram(array)
            clipped[level.value] = {
                "low": int(np.count_nonzero(array == 0)),
                "high": int(np.count_nonzero(array == 255)),
            }
            if request.point is not None:
                x, y = request.point
                if 0 <= y < array.shape[0] and 0 <= x < array.shape[1]:
                    samples[level.value] = np.asarray(array[y, x]).tolist()
                else:
                    diagnostics.append({"code": "sample_point_out_of_bounds", "severity": "warning"})
        return InspectionReport(
            plugin_id=self.plugin_id, presentation_id=request.presentation_id,
            summary={
                "status": str(getattr(frame.status, "value", frame.status)),
                "kind": str(getattr(frame.kind, "value", frame.kind)),
                "material_kind": frame.material_kind,
                "geometry": list(frame.geometry),
                "sampleability": str(getattr(frame.sampleability, "value", frame.sampleability)),
            },
            diagnostics=tuple(diagnostics), provenance=dict(frame.provenance),
            samples=samples, histograms=histograms, clipped=clipped,
        )

    @staticmethod
    def _array(payload):
        if isinstance(payload, QImage):
            return qimage_rgba_view(payload)
        try:
            array = np.asarray(payload)
        except Exception:
            return None
        return array if array.ndim in {2, 3} else None

    @staticmethod
    def _histogram(array):
        if array.ndim == 2:
            return {"gray": np.bincount(array.astype(np.uint8).ravel(), minlength=256).tolist()}
        names = ("red", "green", "blue", "alpha")
        return {
            names[index]: np.bincount(array[..., index].astype(np.uint8).ravel(), minlength=256).tolist()
            for index in range(min(array.shape[2], len(names)))
        }
