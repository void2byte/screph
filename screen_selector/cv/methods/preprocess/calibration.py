"""Optical correction using the same exact recipe as standalone execution."""
from __future__ import annotations

from PySide6.QtCore import QCoreApplication

from camera_calibration.application.recipes import execute_correction
from ..core.nodes import ImageToImageStep
from ..core.schema import ParamDef
from ..core.spatial import CVSpatialUpdate, ensure_spatial_state
from ..core.contracts import CVSpatialEffect
from ..core.types import CVResult, CVResultStatus


class CameraUndistortStep(ImageToImageStep):
    name = "_CameraUndistort"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Коррекция объектива")
    step_type = "camera_undistort"
    category = "preprocess"
    supports_headless = True
    changes_geometry = True
    spatial_effect = CVSpatialEffect.GEOMETRY_TRANSFORM
    presentation_support = "exact_image"

    def get_params_schema(self, panel):
        return (ParamDef("recipe_json", QCoreApplication.translate("CVParameterLabels", "Точный рецепт калибровки"), "str", "",
            help=QCoreApplication.translate("CVParameterLabels", "Рецепт из библиотеки камер. Включает версию профиля и геометрию; текущий профиль окна не используется.")),)

    def get_default_params(self, panel):
        return {"recipe_json": ""}

    def run_as_step(self, img, params, state, *, panel=None):
        try:
            data = dict(state.get("data") or {})
            spatial = ensure_spatial_state(data, base_image=state.get("base_img"), current_image=img)
            output, mapping, _support, receipt = execute_correction(img, params.get("recipe_json", ""),
                source_binding=data.get("calibration_source"), prior_mapping=spatial.pixel_mapping)
            return CVResult(image=output, metrics=receipt,
                spatial_update=CVSpatialUpdate.from_mapping(mapping, output_shape=output.shape, reason=self.step_type))
        except (ValueError, TypeError, KeyError) as exc:
            return CVResult.failure(str(exc), status=CVResultStatus.USER_CONFIG_ERROR,
                code=getattr(exc, "code", "invalid_calibration_recipe"), source=self.step_type)
