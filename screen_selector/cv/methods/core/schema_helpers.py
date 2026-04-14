from __future__ import annotations

from typing import Dict, Tuple

from .output_modes import DEFAULT_OUTPUT_MODES, normalize_output_modes
from .schema import Choice, ParamDef


def output_mode_param(default="binary") -> ParamDef:
    normalized_default = normalize_output_modes(default, default=DEFAULT_OUTPUT_MODES)
    return ParamDef(
        "output_mode",
        "Outputs",
        "multi_choice",
        normalized_default,
        choices=(
            Choice("binary", "mask"),
            Choice("grayscale", "grayscale"),
            Choice("cutout", "cutout"),
        ),
    )


def simple_cut_param(default: bool = False) -> ParamDef:
    return ParamDef("simple_cut", "Simple cut", "bool", bool(default))


def morphology_params() -> Tuple[ParamDef, ...]:
    return (
        ParamDef("open_k", "Open", "int", 0, 0, 50, 1),
        ParamDef("close_k", "Close", "int", 0, 0, 50, 1),
        ParamDef("erode_k", "Erode", "int", 0, 0, 50, 1),
        ParamDef("dilate_k", "Dilate", "int", 0, 0, 50, 1),
    )


def contour_filter_params() -> Tuple[ParamDef, ...]:
    return (
        ParamDef("contour_area_min", "Area min", "float", 0.0, 0.0, 999999.0, 1.0),
        ParamDef("contour_area_max", "Area max", "float", 999999.0, 0.0, 999999.0, 1.0),
        ParamDef("contour_circ_min", "Circularity min", "float", 0.0, 0.0, 1.0, 0.01),
    )


def result_mode_param(default: str = "segmentation") -> ParamDef:
    return ParamDef(
        "result_mode",
        "Result",
        "choice",
        default,
        choices=(Choice("segmentation", "segmentation"), Choice("structures", "structures")),
    )


def defaults_from_schema(schema: Tuple[ParamDef, ...]) -> Dict[str, object]:
    return {p.name: p.default for p in schema}
