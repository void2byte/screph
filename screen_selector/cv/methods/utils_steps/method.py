"""
Утилитарные шаги pipeline: InvertMask и Morph.

Эти шаги не являются "полноценными" CV-методами, но регистрируются
в реестре как BaseCVMethod с step_type для единообразной работы
pipeline engine.
"""
from __future__ import annotations

from typing import Any, Dict, Optional, Tuple

import numpy as np

from ..core.nodes import MaskToContoursStep, MaskToMaskStep
from ..core.cv_utils import apply_morph, ensure_mask_uint8
from ..core.schema import ParamDef
from ..core.schema_helpers import defaults_from_schema, output_mode_param
from ..core.types import CVResult, MethodResult


class InvertMaskStep(MaskToMaskStep):
    """Инвертирует текущую маску (255 - mask)."""

    name = "_InvertMask"
    display_name = "Invert Mask"
    step_type = "invert_mask"
    category = "utility"
    pipeline_only = True

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (output_mode_param("auto"),)

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def run(
        self, panel, roi_img: np.ndarray, params: Dict[str, Any], *, force_save: bool = False
    ) -> MethodResult:
        # В UI-режиме этот метод не используется напрямую (нет его в mode_box).
        return MethodResult(mask=None, contours=None, metrics={}, preview_qimg=None)

    def run_as_step(
        self, img: np.ndarray, params: Dict[str, Any], state: Dict[str, Any], *, panel=None
    ) -> CVResult:
        mask = ensure_mask_uint8(state.get("mask"))
        if mask is not None:
            mask = (255 - mask).astype(np.uint8, copy=False)
        return CVResult(mask=mask, contours=None, metrics={})


class MorphStep(MaskToMaskStep):
    """Применяет морфологические операции (open/close/erode/dilate) к текущей маске."""

    name = "_Morph"
    display_name = "Morphology (Open/Close/Erode/Dilate)"
    step_type = "morph"
    category = "utility"
    pipeline_only = True

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("open_k", "Open", "int", 0, 0, 50, 1),
            ParamDef("close_k", "Close", "int", 0, 0, 50, 1),
            ParamDef("erode_k", "Erode", "int", 0, 0, 50, 1),
            ParamDef("dilate_k", "Dilate", "int", 0, 0, 50, 1),
            output_mode_param("auto"),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def run(
        self, panel, roi_img: np.ndarray, params: Dict[str, Any], *, force_save: bool = False
    ) -> MethodResult:
        # В UI-режиме этот метод не используется напрямую (нет его в mode_box).
        return MethodResult(mask=None, contours=None, metrics={}, preview_qimg=None)

    def run_as_step(
        self, img: np.ndarray, params: Dict[str, Any], state: Dict[str, Any], *, panel=None
    ) -> CVResult:
        mask = ensure_mask_uint8(state.get("mask"))
        if mask is not None:
            mask = apply_morph(mask, params)
        return CVResult(mask=mask, contours=None, metrics={})


class ExtractContoursStep(MaskToContoursStep):
    """Извлекает контуры из текущей маски (pipeline-only шаг)."""

    name = "_ExtractContours"
    display_name = "Contours"
    step_type = "extract_contours"
    category = "utility"
    pipeline_only = True

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("area_min", "Area min", "int", 10, 0, 999999, 1),
            ParamDef("area_max", "Area max", "int", 999999, 0, 999999, 1),
            ParamDef("circularity_min", "Circularity min", "float", 0.0, 0.0, 1.0, 0.01),
            output_mode_param("auto"),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def run(
        self, panel, roi_img: np.ndarray, params: Dict[str, Any], *, force_save: bool = False
    ) -> MethodResult:
        return MethodResult(mask=None, contours=None, metrics={}, preview_qimg=None)

    def run_as_step(
        self, img: np.ndarray, params: Dict[str, Any], state: Dict[str, Any], *, panel=None
    ) -> CVResult:
        mask = ensure_mask_uint8(state.get("mask"))
        if mask is None:
            return CVResult(mask=None, contours=None, metrics={})

        from vision.cv_algorithms.contours import ContourFilters, extract_contours

        filters = ContourFilters(
            area_min=float(params.get("area_min", 10) or 0),
            area_max=float(params.get("area_max", 999999) or 0),
            circularity_min=float(params.get("circularity_min", 0.0) or 0.0),
        )
        contours, stats = extract_contours(mask, filters)
        metrics = {}
        if isinstance(stats, dict):
            metrics.update(stats)
            metrics.update({f"contours.{k}": v for k, v in stats.items()})
        return CVResult(mask=mask, contours=contours, metrics=metrics)
