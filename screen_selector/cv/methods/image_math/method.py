"""Image math operations: numeric texture and gradient features with a mask.

They live in the collapsed "image math" category of the operation pickers:
useful for tuning element features (empty background versus content), but too
specialised to crowd the main list. Each operation returns a binary mask and
flat metrics; ``<prefix>.score`` is the statistic selected in the parameters.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, Tuple

import numpy as np
from PySide6.QtCore import QCoreApplication

from vision.cv_algorithms.gradient_statistics import gradient_statistics
from vision.cv_algorithms.image_statistics import (
    high_frequency_energy,
    intensity_statistics,
    local_entropy,
    local_std,
)

from ..core.mixins import OutputModePreviewMixin
from ..core.nodes import ImageToMaskMethod
from ..core.schema import Choice, ParamDef
from ..core.schema_helpers import defaults_from_schema, output_mode_param
from ..core.types import CVResult, CVResultStatus
from ...utils.roi import numpy_mask_to_qimage

IMAGE_MATH_CATEGORY = "math"



def _statistic_param(default: str) -> ParamDef:
    return ParamDef(
        "statistic", QCoreApplication.translate("ImageMathCVMethod", "Статистика"), "choice", default,
        choices=(
            Choice("percentile", QCoreApplication.translate("ImageMathCVMethod", "Процентиль")),
            Choice("mean", QCoreApplication.translate("ImageMathCVMethod", "Среднее")),
            Choice("std", QCoreApplication.translate("ImageMathCVMethod", "СКО")),
        ),
        help=QCoreApplication.translate("ImageMathCVMethod", "Какое значение по области записать в итоговую оценку (.score). Остальные статистики тоже есть в метриках."),
    )


def _percentile_param(default: float) -> ParamDef:
    return ParamDef(
        "percentile", QCoreApplication.translate("ImageMathCVMethod", "Процентиль"), "float", default, 0.0, 100.0, 1.0, decimals=1,
        help=QCoreApplication.translate("ImageMathCVMethod", "Процентиль значений по области. Высокий процентиль (95–99) реагирует на небольшие резкие объекты на ровном фоне."),
    )


def _threshold_param(default: float, maximum: float, help_text: str) -> ParamDef:
    return ParamDef(
        "mask_threshold", QCoreApplication.translate("ImageMathCVMethod", "Порог маски"), "float", default, 0.0, maximum, 1.0, decimals=1,
        help=help_text,
    )


class _ImageMathMethod(ImageToMaskMethod, OutputModePreviewMixin):
    category = IMAGE_MATH_CATEGORY
    supports_headless = True
    presentation_support = "exact_mask"
    _algorithm: Callable[[np.ndarray, Dict[str, Any]], Dict[str, Any]]
    _issue_code = "invalid_image_math_input_or_params"

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def _compute(self, img: np.ndarray, params: Dict[str, Any]) -> CVResult:
        merged = {**self.get_default_params(None), **dict(params or {})}
        try:
            result = type(self)._algorithm(img, merged)
        except (TypeError, ValueError) as exc:
            return CVResult.failure(
                QCoreApplication.translate("ImageMathCVMethod", "Не удалось вычислить «{operation}»: {reason}").format(
                    operation=self.display_name, reason=str(exc)
                ),
                status=CVResultStatus.USER_CONFIG_ERROR,
                code=self._issue_code,
                source=self.step_type,
            )
        return CVResult(mask=result["mask"], metrics=result["metrics"])

    def run(self, panel, roi_img: np.ndarray, params: Dict[str, Any], *, force_save: bool = False) -> CVResult:
        result = self._compute(roi_img, params)
        if result.mask is not None:
            preview = numpy_mask_to_qimage(result.mask)
            result.preview_qimg = self._finalize_preview(roi_img, result.mask, preview, params)
        return result

    def run_as_step(self, img: np.ndarray, params: Dict[str, Any], state: Dict[str, Any], *, panel=None) -> CVResult:
        return self._compute(img, params)


class GradientStatisticsCVMethod(_ImageMathMethod):
    name = "Gradient-Statistics"
    step_type = "gradient_statistics"
    _algorithm = staticmethod(gradient_statistics)
    _issue_code = "invalid_gradient_statistics_params"

    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Статистика градиента")

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef(
                "operator", QCoreApplication.translate("ImageMathCVMethod", "Оператор"), "choice", "scharr",
                choices=(
                    Choice("scharr", QCoreApplication.translate("ImageMathCVMethod", "Шарр")),
                    Choice("sobel", QCoreApplication.translate("ImageMathCVMethod", "Собель")),
                    Choice("laplacian", QCoreApplication.translate("ImageMathCVMethod", "Лапласиан")),
                ),
                help=QCoreApplication.translate("ImageMathCVMethod", "Шарр точнее Собеля на малых ядрах; Лапласиан реагирует на точки и тонкие линии."),
            ),
            ParamDef(
                "median", QCoreApplication.translate("ImageMathCVMethod", "Медиана перед градиентом"), "int", 5, 0, 31, 1,
                help=QCoreApplication.translate("ImageMathCVMethod", "Размер медианного фильтра. Убирает одиночные яркие точки (звёзды, шум). 0 отключает; чётное округляется вверх."),
            ),
            _statistic_param("percentile"),
            _percentile_param(98.0),
            _threshold_param(60.0, 2000.0, QCoreApplication.translate("ImageMathCVMethod", "Пиксели с модулем градиента не ниже порога попадают в маску.")),
            output_mode_param("auto"),
        )


class LocalStdCVMethod(_ImageMathMethod):
    name = "Local-Std"
    step_type = "local_std"
    _algorithm = staticmethod(local_std)

    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Локальное СКО яркости")

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("window", QCoreApplication.translate("ImageMathCVMethod", "Окно"), "int", 7, 3, 99, 2,
                     help=QCoreApplication.translate("ImageMathCVMethod", "Сторона квадратного окна в пикселях; чётное округляется вверх.")),
            _statistic_param("mean"),
            _percentile_param(98.0),
            _threshold_param(12.0, 128.0, QCoreApplication.translate("ImageMathCVMethod", "Пиксели с локальным СКО не ниже порога попадают в маску.")),
            output_mode_param("auto"),
        )


class LocalEntropyCVMethod(_ImageMathMethod):
    name = "Local-Entropy"
    step_type = "local_entropy"
    _algorithm = staticmethod(local_entropy)

    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Локальная энтропия")

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("window", QCoreApplication.translate("ImageMathCVMethod", "Окно"), "int", 9, 3, 99, 2,
                     help=QCoreApplication.translate("ImageMathCVMethod", "Сторона квадратного окна в пикселях; чётное округляется вверх.")),
            ParamDef("bins", QCoreApplication.translate("ImageMathCVMethod", "Уровни яркости"), "int", 16, 2, 64, 1,
                     help=QCoreApplication.translate("ImageMathCVMethod", "На сколько уровней делится яркость перед подсчётом энтропии.")),
            _statistic_param("mean"),
            _percentile_param(98.0),
            _threshold_param(2.0, 6.0, QCoreApplication.translate("ImageMathCVMethod", "Пиксели с энтропией (бит) не ниже порога попадают в маску.")),
            output_mode_param("auto"),
        )


class HighFrequencyEnergyCVMethod(_ImageMathMethod):
    name = "High-Frequency-Energy"
    step_type = "high_frequency_energy"
    _algorithm = staticmethod(high_frequency_energy)

    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Энергия высоких частот")

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("sigma", QCoreApplication.translate("ImageMathCVMethod", "Сигма размытия"), "float", 2.0, 0.3, 20.0, 0.1, decimals=1,
                     help=QCoreApplication.translate("ImageMathCVMethod", "Гауссово размытие задаёт низкие частоты; остаток после вычитания считается высокими частотами.")),
            ParamDef("cutoff", QCoreApplication.translate("ImageMathCVMethod", "Граница спектра"), "float", 0.25, 0.01, 0.5, 0.01, decimals=2,
                     help=QCoreApplication.translate("ImageMathCVMethod", "Относительная частота (0,5 — предел), выше которой считается доля энергии спектра hf.spectral_ratio.")),
            _statistic_param("mean"),
            _percentile_param(98.0),
            _threshold_param(10.0, 255.0, QCoreApplication.translate("ImageMathCVMethod", "Пиксели с высокочастотной составляющей не ниже порога попадают в маску.")),
            output_mode_param("auto"),
        )


class IntensityStatisticsCVMethod(_ImageMathMethod):
    name = "Intensity-Statistics"
    step_type = "intensity_statistics"
    _algorithm = staticmethod(intensity_statistics)

    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Статистика яркости")

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("range_low", QCoreApplication.translate("ImageMathCVMethod", "Нижняя граница"), "int", 128, 0, 255, 1,
                     help=QCoreApplication.translate("ImageMathCVMethod", "Пиксели с яркостью в диапазоне попадают в маску.")),
            ParamDef("range_high", QCoreApplication.translate("ImageMathCVMethod", "Верхняя граница"), "int", 255, 0, 255, 1,
                     help=QCoreApplication.translate("ImageMathCVMethod", "Верхняя граница диапазона яркости, включительно.")),
            _statistic_param("mean"),
            _percentile_param(50.0),
            output_mode_param("auto"),
        )


IMAGE_MATH_METHODS = (
    GradientStatisticsCVMethod,
    LocalStdCVMethod,
    LocalEntropyCVMethod,
    HighFrequencyEnergyCVMethod,
    IntensityStatisticsCVMethod,
)
