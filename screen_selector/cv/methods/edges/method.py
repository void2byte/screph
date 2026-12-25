from __future__ import annotations

from vision.cv_algorithms.frame_operations import canny

from typing import Any, Dict, Tuple

import numpy as np
from PySide6.QtCore import QCoreApplication

from ..core.nodes import ImageToMaskMethod
from ..core.mixins import OutputModePreviewMixin
from ..core.schema import ParamDef
from ..core.schema_helpers import defaults_from_schema, output_mode_param
from ..core.types import CVResult
from ...utils.roi import numpy_mask_to_qimage


class EdgesCVMethod(ImageToMaskMethod, OutputModePreviewMixin):
    name = "Edges"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Edges (Canny)")
    step_type = "canny"
    supports_headless = True
    category = "edges"
    presentation_support = "exact_mask"

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef(
                "threshold1", QCoreApplication.translate("EdgesCVMethod", "Нижний порог"),
                "int", 50, 0, 255, 1,
                help=QCoreApplication.translate("EdgesCVMethod", "Уменьшите, чтобы сохранить больше слабых границ, связанных с сильными. Увеличьте, если в результате много шума. Обычно ниже верхнего порога."),
            ),
            ParamDef(
                "threshold2", QCoreApplication.translate("EdgesCVMethod", "Верхний порог"),
                "int", 150, 0, 255, 1,
                help=QCoreApplication.translate("EdgesCVMethod", "Задаёт порог сильных границ. Уменьшите, если нужный контур пропадает; увеличьте, чтобы оставить более контрастные границы."),
            ),
            ParamDef(
                "blur", QCoreApplication.translate("EdgesCVMethod", "Сглаживание"),
                "int", 3, 0, 31, 1,
                help=QCoreApplication.translate("EdgesCVMethod", "Размер фильтра перед поиском границ. 0 отключает сглаживание. Большие значения уменьшают шум, но могут скрыть мелкие детали. Чётное значение округляется вверх до нечётного."),
            ),
            ParamDef(
                "aperture_size", QCoreApplication.translate("EdgesCVMethod", "Размер оператора"),
                "int", 3, 3, 7, 2,
                help=QCoreApplication.translate("EdgesCVMethod", "Размер оператора Собеля: 3, 5 или 7. Начните с 3; при изменении размера заново оцените границы и подберите пороги."),
            ),
            ParamDef(
                "l2gradient", QCoreApplication.translate("EdgesCVMethod", "Точный градиент (L2)"),
                "bool", False,
                help=QCoreApplication.translate("EdgesCVMethod", "Использует евклидову длину градиента. После переключения сравните результат: подходящие пороги могут измениться."),
            ),
            output_mode_param("auto"),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def run(
        self, panel, roi_img: np.ndarray, params: Dict[str, Any], *, force_save: bool = False
    ) -> CVResult:
        result = canny(roi_img, params)
        preview = numpy_mask_to_qimage(result["mask"])
        preview = self._finalize_preview(roi_img, result["mask"], preview, params)
        return CVResult(**result, preview_qimg=preview)

    def run_as_step(
        self, img: np.ndarray, params: Dict[str, Any], state: Dict[str, Any], *, panel=None
    ) -> CVResult:
        return CVResult(**canny(img, params))
