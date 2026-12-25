"""Metric measurements through an exact plane and current nonlinear CV mapping."""

from PySide6.QtCore import QCoreApplication
import json

import cv2
import numpy as np

from camera_calibration.application.advanced import advanced_from_dict
from vision.calibration.mapping import PixelMapping
from vision.calibration.plane import map_plane_points
from ...methods.core.schema import Choice, ParamDef
from ...methods.core.schema_helpers import defaults_from_schema
from ...methods.core.spatial import ensure_spatial_state
from ...methods.core.types import CVDataKind, CVInputPort, CVOutputPort, CVResult, CVResultStatus
from .value_method import IndustrialMeasurementMethod
from ..measurement_values import measurement_result


class CalibratedPlaneMeasureStep(IndustrialMeasurementMethod):
    name = "_IndustrialCalibratedPlaneMeasure"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Измерение на калиброванной плоскости")
    step_type = "calibrated_plane_measure"
    category = "industrial"
    pipeline_only = True
    supports_ui = False
    supports_headless = True
    input_ports = (CVInputPort("image", CVDataKind.IMAGE, "Image"),
                   CVInputPort("contours", CVDataKind.CONTOURS, "Contours", optional=True))
    output_ports = (CVOutputPort("values", CVDataKind.VALUES, "Plane measurements"),)

    def get_params_schema(self, panel):
        return (ParamDef("plane_calibration", QCoreApplication.translate("CVParameterLabels", "Точная калибровка плоскости (JSON)"), "str", ""),
                ParamDef("measurement", QCoreApplication.translate("CVParameterLabels", "Измерение"), "choice", "distance", choices=(Choice("distance", QCoreApplication.translate("CVParameterLabels", "Расстояние")), Choice("contours", QCoreApplication.translate("CVParameterLabels", "Контуры")))),
                ParamDef("object_height_mm", QCoreApplication.translate("CVParameterLabels", "Высота объекта"), "float", 0.0, -1e6, 1e6, .1, suffix=QCoreApplication.translate("CVParameterLabels", " mm")),
                ParamDef("x1", QCoreApplication.translate("CVParameterLabels", "X1"), "float", 0., -1e6, 1e6, .1), ParamDef("y1", QCoreApplication.translate("CVParameterLabels", "Y1"), "float", 0., -1e6, 1e6, .1),
                ParamDef("x2", QCoreApplication.translate("CVParameterLabels", "X2"), "float", 0., -1e6, 1e6, .1), ParamDef("y2", QCoreApplication.translate("CVParameterLabels", "Y2"), "float", 0., -1e6, 1e6, .1),
                ParamDef("raw_from_base_json", QCoreApplication.translate("CVParameterLabels", "От исходной области к растру калибровки (JSON 3×3)"), "str", "",
                         help=QCoreApplication.translate("CVParameterLabels", "Для исходной ROI/crop/resize требуется явная геометрия. Оптический рецепт передаёт её через mapping.")))

    def get_default_params(self, panel):
        return defaults_from_schema(self.get_params_schema(panel))

    def run(self, panel, roi_img, params, *, force_save=False):
        return self.run_as_step(roi_img, params, {"base_img": roi_img, "data": {}}, panel=panel)

    def run_as_step(self, img, params, state, *, panel=None):
        try:
            raw_artifact = params.get("plane_calibration", "")
            if isinstance(raw_artifact, str):
                if len(raw_artifact.encode("utf-8")) > 1_000_000:
                    raise ValueError("Plane calibration exceeds 1 MiB")
                raw_artifact = json.loads(raw_artifact)
            artifact = advanced_from_dict(raw_artifact)
            plane = artifact["result"]
            if plane["task"] != "plane":
                raise ValueError("Metric measurement requires a plane artifact")
            spatial = ensure_spatial_state(state.get("data"), base_image=state.get("base_img"), current_image=img)
            raw_from_base = self._raw_from_base(params, spatial, plane)
            height = params.get("object_height_mm", 0.)

            def mapped(points):
                base = spatial.map_points_current_to_base(points)
                raw = raw_from_base.map_points(base)
                return map_plane_points(plane, raw.tolist(), height_mm=height)

            kind = params.get("measurement", "distance")
            if kind == "distance":
                pixels = [[float(params.get("x1", 0.)), float(params.get("y1", 0.))],
                          [float(params.get("x2", 0.)), float(params.get("y2", 0.))]]
                points = mapped(pixels)
                measurements = [{"kind": "distance", "value": float(np.linalg.norm(points[1] - points[0])),
                                 "unit": "mm", "points_plane_mm": points.tolist()}]
            elif kind == "contours":
                contours = state.get("contours")
                if contours is None or not 1 <= len(contours) <= 100:
                    raise ValueError("Plane contour measurement requires 1 to 100 contours")
                measurements = []
                for index, contour in enumerate(contours):
                    pixels = np.asarray(contour, float).reshape(-1, 2)
                    if not 3 <= len(pixels) <= 4096:
                        raise ValueError("Plane contour requires 3 to 4096 vertices")
                    # Sample straight current-pixel segments before nonlinear
                    # conversion; vertex-only mapping misses curved boundaries.
                    sampled = np.concatenate([pixels[index] + np.linspace(0., 1., 8, endpoint=False)[:, None]
                                              * (pixels[(index + 1) % len(pixels)] - pixels[index]) for index in range(len(pixels))])
                    if len(sampled) > 4096:
                        raise ValueError("Plane contour boundary exceeds 4096 sampled points")
                    points = mapped(sampled)
                    loop = np.roll(points, -1, axis=0)
                    area = float(abs(np.sum(points[:, 0] * loop[:, 1] - loop[:, 0] * points[:, 1])) * .5)
                    measurements.append({"kind": "contour", "contour_index": index, "area_mm2": area,
                                         "perimeter_mm": float(np.linalg.norm(loop - points, axis=1).sum()),
                                         "unit": "mm", "points_plane_mm": points.tolist()})
            else:
                raise ValueError("Unknown calibrated plane measurement kind")
            exact_ref = {key: artifact[key] for key in ("id", "revision", "digest")}
            for measurement in measurements:
                measurement.update(plane_ref=exact_ref, plane_frame=plane["frame"], object_height_mm=height,
                                   measurement_basis="exact_calibrated_plane", raw_from_base=raw_from_base.to_data())
            return measurement_result(state, measurements, step_type=self.step_type, units="mm",
                            metrics={"industrial.calibrated_plane_measure.count": len(measurements),
                                     "industrial.calibrated_plane_measure.measurements": measurements},
                            )
        except (ValueError, TypeError, KeyError, OverflowError, cv2.error) as exc:
            return CVResult.failure(str(exc), status=CVResultStatus.USER_CONFIG_ERROR,
                                    code="invalid_plane_calibration", source=self.step_type)

    @staticmethod
    def _raw_from_base(params, spatial, plane):
        mapping = spatial.pixel_mapping
        if mapping is not None and mapping.optical_digests and plane.get("lens"):
            if set(mapping.optical_digests) != {plane["lens"]["lens_ref"]["digest"]}:
                raise ValueError("CV optical geometry differs from the exact plane lens version")
        explicit = params.get("raw_from_base_json", "")
        if explicit:
            if isinstance(explicit, str):
                if len(explicit) > 4096:
                    raise ValueError("Raw ROI mapping exceeds its bound")
                explicit = json.loads(explicit)
            return PixelMapping.from_matrix(explicit)
        if mapping is not None and mapping.optical_digests:
            if plane.get("lens") and set(mapping.optical_digests) != {plane["lens"]["lens_ref"]["digest"]}:
                raise ValueError("CV optical geometry differs from the exact plane lens version")
            prefix = np.eye(3)
            for step in mapping.to_data()["steps"]:
                if step["kind"] == "lens":
                    if step["image_size"] != plane["image_size"]:
                        raise ValueError("CV optical raw raster differs from the plane geometry")
                    return PixelMapping.from_matrix(prefix)
                prefix = np.asarray(step["matrix"]) @ prefix
        if tuple(spatial.base_shape[:2]) != (plane["image_size"][1], plane["image_size"][0]):
            raise ValueError("Plane measurement on an initial ROI requires explicit raw_from_base_json")
        return PixelMapping.from_matrix(np.eye(3))
