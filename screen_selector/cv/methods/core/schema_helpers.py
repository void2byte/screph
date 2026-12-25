from __future__ import annotations

from typing import Dict, Tuple

from PySide6.QtCore import QCoreApplication

from .output_modes import DEFAULT_OUTPUT_MODES, normalize_output_modes
from .schema import Choice, ParamDef


def output_mode_param(default="binary") -> ParamDef:
    normalized_default = normalize_output_modes(default, default=DEFAULT_OUTPUT_MODES)
    return ParamDef(
        "output_mode",
        QCoreApplication.translate("CVOutputParams", "Виды результата"),
        "multi_choice",
        normalized_default,
        choices=(
            Choice("binary", QCoreApplication.translate("CVOutputParams", "Маска")),
            Choice("grayscale", QCoreApplication.translate("CVOutputParams", "Полутона")),
            Choice("cutout", QCoreApplication.translate("CVOutputParams", "Вырезка")),
        ),
        help=QCoreApplication.translate("CVOutputParams", "Маска показывает найденные пиксели белым. Полутона и вырезка показывают исходное изображение внутри маски. Можно выбрать несколько видов; это меняет представление результата, а не саму маску."),
    )


def morphology_params() -> Tuple[ParamDef, ...]:
    return (
        ParamDef("open_k", QCoreApplication.translate("CVParameterLabels", "Open"), "int", 0, 0, 50, 1),
        ParamDef("close_k", QCoreApplication.translate("CVParameterLabels", "Close"), "int", 0, 0, 50, 1),
        ParamDef("erode_k", QCoreApplication.translate("CVParameterLabels", "Erode"), "int", 0, 0, 50, 1),
        ParamDef("dilate_k", QCoreApplication.translate("CVParameterLabels", "Dilate"), "int", 0, 0, 50, 1),
    )


def contour_filter_params() -> Tuple[ParamDef, ...]:
    return (
        ParamDef(
            "contour_area_min",
            QCoreApplication.translate("CVParameterLabels", "Area min"),
            "float",
            0.0,
            0.0,
            999999.0,
            1.0,
            scrub_scale="log",
            log_floor=1.0,
        ),
        ParamDef(
            "contour_area_max",
            QCoreApplication.translate("CVParameterLabels", "Area max"),
            "float",
            999999.0,
            0.0,
            999999.0,
            1.0,
            scrub_scale="log",
            log_floor=1.0,
        ),
        ParamDef("contour_circ_min", QCoreApplication.translate("CVParameterLabels", "Circularity min"), "float", 0.0, 0.0, 1.0, 0.01),
    )


def result_mode_param(default: str = "segmentation") -> ParamDef:
    return ParamDef(
        "result_mode",
        QCoreApplication.translate("CVParameterLabels", "Result"),
        "choice",
        default,
        choices=(Choice("segmentation", QCoreApplication.translate("CVParameterLabels", "segmentation")), Choice("structures", QCoreApplication.translate("CVParameterLabels", "structures"))),
    )


def defaults_from_schema(schema: Tuple[ParamDef, ...]) -> Dict[str, object]:
    return {p.name: p.default for p in schema}
