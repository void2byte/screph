"""
Utility pipeline steps: InvertMask and Morph.

These steps are not "full-fledged" CV methods, but they are registered
in the registry as BaseCVMethod with a step_type so that the pipeline engine
works with them uniformly.
"""
from __future__ import annotations

from PySide6.QtCore import QCoreApplication

from vision.cv_algorithms.frame_operations import contours_from_input

from typing import Any, Dict, Tuple

import numpy as np

from ..core.nodes import MaskToContoursStep, MaskToMaskStep, TypedCVMethod
from ..core.cv_utils import apply_mask_to_image, apply_morph, ensure_mask_uint8
from ..core.schema import ParamDef
from ..core.schema_helpers import defaults_from_schema, output_mode_param
from ..core.types import CVDataKind, CVInputPort, CVNodeFamily, CVOutputPort, CVResult


class ApplyMaskToImageStep(TypedCVMethod):
    """Makes the linear pipeline's masked working-image transition explicit in graphs."""

    name = "_ApplyMaskToImage"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Apply Mask To Image")
    step_type = "apply_mask_to_image"
    supports_headless = True
    category = "utility"
    node_family = CVNodeFamily.IMAGE_TO_IMAGE
    pipeline_only = True
    supports_ui = False
    presentation_support = "exact_image"
    input_ports = (
        CVInputPort("image", CVDataKind.IMAGE, "Image"),
        CVInputPort("mask", CVDataKind.MASK, "Mask"),
    )
    output_ports = (
        CVOutputPort("image", CVDataKind.IMAGE, "Image"),
        CVOutputPort("preview", CVDataKind.PREVIEW, "Preview", optional=True),
    )

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return ()

    def get_default_params(self, panel) -> Dict[str, Any]:
        return {}

    def run(
        self, panel, roi_img: np.ndarray, params: Dict[str, Any], *, force_save: bool = False
    ) -> CVResult:
        return CVResult()

    def run_as_step(
        self, img: np.ndarray, params: Dict[str, Any], state: Dict[str, Any], *, panel=None
    ) -> CVResult:
        mask = ensure_mask_uint8(state.get("mask"))
        if mask is None:
            return CVResult(
                image=img,
                metrics={"apply_mask_to_image.applied": False},
                preserve_derived_payloads=True,
            )
        return CVResult(
            image=apply_mask_to_image(img, mask),
            metrics={"apply_mask_to_image.applied": True},
            preserve_derived_payloads=True,
        )


class InvertMaskStep(MaskToMaskStep):
    """Inverts the current mask (255 - mask)."""

    name = "_InvertMask"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Invert Mask")
    step_type = "invert_mask"
    supports_headless = True
    category = "utility"
    pipeline_only = True
    presentation_support = "exact_mask"

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (output_mode_param("auto"),)

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def run(
        self, panel, roi_img: np.ndarray, params: Dict[str, Any], *, force_save: bool = False
    ) -> CVResult:
        # In UI mode this method is not used directly (it is not in mode_box).
        return CVResult()

    def run_as_step(
        self, img: np.ndarray, params: Dict[str, Any], state: Dict[str, Any], *, panel=None
    ) -> CVResult:
        mask = ensure_mask_uint8(state.get("mask"))
        if mask is not None:
            mask = (255 - mask).astype(np.uint8, copy=False)
        return CVResult(mask=mask, contours=None, metrics={})


class MorphStep(MaskToMaskStep):
    """Applies morphological operations (open/close/erode/dilate) to the current mask."""

    name = "_Morph"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Morphology (Open/Close/Erode/Dilate)")
    step_type = "morph"
    supports_headless = True
    category = "utility"
    pipeline_only = True
    presentation_support = "exact_mask"

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("open_k", QCoreApplication.translate("CVParameterLabels", "Open"), "int", 0, 0, 50, 1),
            ParamDef("close_k", QCoreApplication.translate("CVParameterLabels", "Close"), "int", 0, 0, 50, 1),
            ParamDef("erode_k", QCoreApplication.translate("CVParameterLabels", "Erode"), "int", 0, 0, 50, 1),
            ParamDef("dilate_k", QCoreApplication.translate("CVParameterLabels", "Dilate"), "int", 0, 0, 50, 1),
            output_mode_param("auto"),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def run(
        self, panel, roi_img: np.ndarray, params: Dict[str, Any], *, force_save: bool = False
    ) -> CVResult:
        # In UI mode this method is not used directly (it is not in mode_box).
        return CVResult()

    def run_as_step(
        self, img: np.ndarray, params: Dict[str, Any], state: Dict[str, Any], *, panel=None
    ) -> CVResult:
        mask = ensure_mask_uint8(state.get("mask"))
        if mask is not None:
            mask = apply_morph(mask, params)
        return CVResult(mask=mask, contours=None, metrics={})


class ExtractContoursStep(MaskToContoursStep):
    """Extract contours from a mask or explicitly connected source image."""

    name = "_ExtractContours"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Извлечь контуры")
    step_type = "extract_contours"
    supports_headless = True
    category = "utility"
    pipeline_only = True
    input_ports = (
        CVInputPort(
            "mask",
            CVDataKind.MASK,
            "Mask · standard",
            optional=True,
            description="Prepared binary mask; contours are extracted directly.",
        ),
        CVInputPort(
            "image",
            CVDataKind.IMAGE,
            "Image · advanced",
            optional=True,
            description=(
                "Source image; grayscale, blur and Canny preprocessing are applied "
                "before contour extraction."
            ),
        ),
    )

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef(
                "threshold1",
                QCoreApplication.translate("CVParameterLabels", "Advanced image · Canny threshold 1"),
                "int",
                50,
                0,
                255,
                1,
                help=QCoreApplication.translate("CVParameterLabels", "Used only when the Image (advanced) input is connected."),
            ),
            ParamDef(
                "threshold2",
                QCoreApplication.translate("CVParameterLabels", "Advanced image · Canny threshold 2"),
                "int",
                150,
                0,
                255,
                1,
                help=QCoreApplication.translate("CVParameterLabels", "Used only when the Image (advanced) input is connected."),
            ),
            ParamDef(
                "blur",
                QCoreApplication.translate("CVParameterLabels", "Advanced image · Blur"),
                "int",
                3,
                0,
                31,
                1,
                help=QCoreApplication.translate("CVParameterLabels", "Gaussian blur kernel used before Canny in advanced mode."),
            ),
            ParamDef(
                "aperture_size",
                QCoreApplication.translate("CVParameterLabels", "Advanced image · Canny aperture"),
                "int",
                3,
                3,
                7,
                2,
                help=QCoreApplication.translate("CVParameterLabels", "Canny Sobel aperture used only in advanced mode."),
            ),
            ParamDef(
                "l2gradient",
                QCoreApplication.translate("CVParameterLabels", "Advanced image · L2 gradient"),
                "bool",
                False,
                help=QCoreApplication.translate("CVParameterLabels", "Use the more precise L2 gradient norm in advanced mode."),
            ),
            ParamDef(
                "area_min",
                QCoreApplication.translate("CVParameterLabels", "Contour filter · Area min"),
                "int",
                10,
                0,
                999999,
                1,
                scrub_scale="log",
                log_floor=1.0,
            ),
            ParamDef(
                "area_max",
                QCoreApplication.translate("CVParameterLabels", "Contour filter · Area max"),
                "int",
                999999,
                0,
                999999,
                1,
                scrub_scale="log",
                log_floor=1.0,
            ),
            ParamDef(
                "circularity_min",
                QCoreApplication.translate("CVParameterLabels", "Contour filter · Circularity min"),
                "float",
                0.0,
                0.0,
                1.0,
                0.01,
            ),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def run(
        self, panel, roi_img: np.ndarray, params: Dict[str, Any], *, force_save: bool = False
    ) -> CVResult:
        return CVResult()

    def run_as_step(
        self, img: np.ndarray, params: Dict[str, Any], state: Dict[str, Any], *, panel=None
    ) -> CVResult:
        return CVResult(**contours_from_input(img, params, state.get("mask")))
