"""One reproducible pixel operation for the workbench, chains and graphs."""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QImage

from vision.cv_algorithms.lighting import LIGHTING_DEFAULTS, apply_lighting
from ..core.nodes import ImageToImageStep
from ..core.schema import ParamDef
from ..core.types import CVResult, CVResultStatus


class LightingCVMethod(ImageToImageStep):
    name = "Lighting"
    step_type = "image_lighting"
    category = "preprocess"
    pipeline_only = False
    supports_ui = True
    supports_headless = True
    presentation_support = "exact_image"

    @property
    def display_name(self):
        return QCoreApplication.translate("LightingCVMethod", "Освещение и тон")

    def get_default_params(self, panel):
        return dict(LIGHTING_DEFAULTS)

    def get_params_schema(self, panel):
        return (
            ParamDef("brightness", QCoreApplication.translate("LightingCVMethod", "Яркость"), "int", 0, -100, 100, 1, suffix=QCoreApplication.translate("CVParameterLabels", "%"),
                     help=QCoreApplication.translate("LightingCVMethod", "Сдвиг на процент полного диапазона. Не является измерением освещённости.")),
            ParamDef("contrast", QCoreApplication.translate("LightingCVMethod", "Контраст"), "float", 1.0, 0.1, 3.0, 0.05,
                     decimals=4, help=QCoreApplication.translate("LightingCVMethod", "Контраст относительно середины тонального диапазона. 1 — без изменения.")),
            ParamDef("gamma", QCoreApplication.translate("LightingCVMethod", "Гамма"), "float", 1.0, 0.2, 3.0, 0.05,
                     decimals=4, help=QCoreApplication.translate("LightingCVMethod", "Степень x^гамма: ниже 1 осветляет полутона, выше 1 затемняет.")),
            ParamDef("black_point", QCoreApplication.translate("LightingCVMethod", "Чёрная точка"), "int", 0, 0, 254, 1,
                     help=QCoreApplication.translate("LightingCVMethod", "Входной уровень для чёрного. Должен быть ниже белой точки.")),
            ParamDef("white_point", QCoreApplication.translate("LightingCVMethod", "Белая точка"), "int", 255, 1, 255, 1,
                     help=QCoreApplication.translate("LightingCVMethod", "Входной уровень для белого. Слишком узкий диапазон обрезает детали.")),
            ParamDef("clahe_strength", QCoreApplication.translate("LightingCVMethod", "Локальный контраст"), "float", 0.0, 0.0, 1.0, 0.05,
                     decimals=4, help=QCoreApplication.translate("LightingCVMethod", "Доля CLAHE по светлоте Lab. 0 выключает; может усиливать шум и менять цвет.")),
            ParamDef("clip_limit", QCoreApplication.translate("LightingCVMethod", "Ограничение CLAHE"), "float", 2.0, 0.5, 6.0, 0.1,
                     decimals=4, help=QCoreApplication.translate("LightingCVMethod", "Ограничение усиления локального контраста. Большее значение сильнее подчёркивает шум.")),
            ParamDef("tile_grid", QCoreApplication.translate("LightingCVMethod", "Сетка CLAHE"), "int", 8, 2, 16, 1,
                     help=QCoreApplication.translate("LightingCVMethod", "Число ячеек по каждой оси. Больше ячеек — меньше область локальной адаптации.")),
            ParamDef("denoise", QCoreApplication.translate("LightingCVMethod", "Медианное сглаживание"), "int", 0, 0, 2, 1,
                     help=QCoreApplication.translate("LightingCVMethod", "0 — выключено, 1 — 3×3, 2 — 5×5. Может удалить тонкие линии и мелкий текст.")),
            ParamDef("sharpen", QCoreApplication.translate("LightingCVMethod", "Резкость"), "float", 0.0, 0.0, 2.0, 0.05,
                     decimals=4, help=QCoreApplication.translate("LightingCVMethod", "Нерезкое маскирование. 0 выключает; большие значения создают ореолы.")),
            ParamDef("saturation", QCoreApplication.translate("LightingCVMethod", "Насыщенность"), "float", 1.0, 0.0, 2.0, 0.05,
                     decimals=4, help=QCoreApplication.translate("LightingCVMethod", "1 сохраняет цвет, 0 убирает насыщенность. Не заменяет калибровку цвета.")),
        )

    def run(self, panel, roi_img, params, *, force_save=False):
        result = self._process(roi_img, params)
        if result.image is not None:
            image = result.image
            fmt = QImage.Format.Format_Grayscale8 if image.ndim == 2 else QImage.Format.Format_BGR888
            # The single-operation panel displays the explicit preview payload.
            # Own its bytes so worker/result lifetimes cannot invalidate it.
            result.preview_qimg = QImage(image.data, image.shape[1], image.shape[0],
                                         image.strides[0], fmt).copy()
        return result

    def run_as_step(self, img, params, state, *, panel=None):
        return self._process(img, params)

    def _process(self, image, params):
        try:
            output, metrics = apply_lighting(image, **dict(params or {}))
        except (TypeError, ValueError) as exc:
            return CVResult.failure(
                QCoreApplication.translate(
                    "LightingCVMethod", "Не удалось настроить освещение: {reason}"
                ).format(reason=str(exc)),
                status=CVResultStatus.USER_CONFIG_ERROR,
                code="invalid_lighting_input_or_params",
                source=self.step_type,
            )
        return CVResult(image=output, metrics=metrics)
