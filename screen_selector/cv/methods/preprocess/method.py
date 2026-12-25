from __future__ import annotations

from PySide6.QtCore import QCoreApplication

from typing import Any, Callable, Dict, Tuple

import numpy as np

from ..core.nodes import ImageToImageStep
from ..core.schema import Choice, ParamDef
from ..core.schema_helpers import defaults_from_schema
from ..core.spatial import CVSpatialUpdate
from ..core.contracts import CVSpatialEffect
from ..core.types import CVResult
from vision.cv_algorithms import preprocess


class _BasePreprocessStep(ImageToImageStep):
    category = "preprocess"
    supports_headless = True
    presentation_support = "exact_image"

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def run(
        self, panel, roi_img: np.ndarray, params: Dict[str, Any], *, force_save: bool = False
    ) -> CVResult:
        return CVResult()

    def _run_image_transform(
        self,
        img: np.ndarray,
        params: Dict[str, Any],
        transform: Callable[..., tuple[np.ndarray, dict[str, Any]]],
    ) -> CVResult:
        out, metrics = transform(img, **dict(params or {}))
        return CVResult(image=out, metrics=dict(metrics or {}))

    def _run_spatial_transform(
        self,
        img: np.ndarray,
        params: Dict[str, Any],
        transform: Callable[..., tuple[np.ndarray, dict[str, Any], Any]],
    ) -> CVResult:
        out, metrics, matrix = transform(img, **dict(params or {}))
        update = None
        if bool(dict(metrics or {}).get("changes_geometry", True)):
            update = CVSpatialUpdate.from_matrix(
                matrix,
                output_shape=getattr(out, "shape", ()),
                changes_geometry=True,
                reason=str(self.step_type or self.name or "preprocess"),
            )
        return CVResult(image=out, metrics=dict(metrics or {}), spatial_update=update)


class GrayscaleStep(_BasePreprocessStep):
    name = "_PreprocessGrayscale"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Grayscale")
    step_type = "preprocess_grayscale"

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef(
                "keep_channels",
                QCoreApplication.translate("CVParameterLabels", "Keep channels"),
                "bool",
                True,
                help=QCoreApplication.translate("CVParameterLabels", "Return BGR-like 3-channel grayscale so downstream image methods keep the expected shape."),
            ),
        )

    def run_as_step(
        self, img: np.ndarray, params: Dict[str, Any], state: Dict[str, Any], *, panel=None
    ) -> CVResult:
        return self._run_image_transform(img, params, preprocess.to_grayscale_image)


class BrightnessContrastStep(_BasePreprocessStep):
    name = "_PreprocessBrightnessContrast"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Brightness / Contrast")
    step_type = "preprocess_brightness_contrast"

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef(
                "alpha",
                QCoreApplication.translate("CVParameterLabels", "Contrast"),
                "float",
                1.0,
                0.1,
                3.0,
                0.05,
                help=QCoreApplication.translate("CVParameterLabels", "Linear contrast multiplier. 1.0 keeps contrast unchanged."),
                decimals=2,
                suffix=QCoreApplication.translate("CVParameterLabels", "x"),
            ),
            ParamDef(
                "beta",
                QCoreApplication.translate("CVParameterLabels", "Brightness"),
                "int",
                0,
                -100,
                100,
                1,
                help=QCoreApplication.translate("CVParameterLabels", "Linear brightness offset in pixel values. Negative values darken and clamp at 0."),
                suffix=QCoreApplication.translate("CVParameterLabels", " px"),
            ),
        )

    def run_as_step(
        self, img: np.ndarray, params: Dict[str, Any], state: Dict[str, Any], *, panel=None
    ) -> CVResult:
        return self._run_image_transform(img, params, preprocess.adjust_brightness_contrast)


class GammaCorrectionStep(_BasePreprocessStep):
    name = "_PreprocessGamma"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Gamma")
    step_type = "preprocess_gamma"

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef(
                "gamma",
                QCoreApplication.translate("CVParameterLabels", "Gamma"),
                "float",
                1.0,
                0.2,
                3.0,
                0.05,
                help=QCoreApplication.translate("CVParameterLabels", "OpenCV exponent convention: gamma below 1 brightens, above 1 darkens."),
                decimals=2,
                suffix=QCoreApplication.translate("CVParameterLabels", "x"),
                scrub_scale="log",
                log_floor=0.2,
            ),
        )

    def run_as_step(
        self, img: np.ndarray, params: Dict[str, Any], state: Dict[str, Any], *, panel=None
    ) -> CVResult:
        return self._run_image_transform(img, params, preprocess.apply_gamma)


class GaussianBlurStep(_BasePreprocessStep):
    name = "_PreprocessGaussianBlur"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Gaussian Blur")
    step_type = "preprocess_gaussian_blur"

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef(
                "kernel",
                QCoreApplication.translate("CVParameterLabels", "Kernel"),
                "int",
                3,
                1,
                31,
                2,
                help=QCoreApplication.translate("CVParameterLabels", "Odd blur kernel size. Disable the node for a no-op comparison."),
                suffix=QCoreApplication.translate("CVParameterLabels", " px"),
                value_rule="odd_int",
            ),
            ParamDef(
                "sigma",
                QCoreApplication.translate("CVParameterLabels", "Sigma"),
                "float",
                0.0,
                0.0,
                10.0,
                0.1,
                help=QCoreApplication.translate("CVParameterLabels", "Gaussian standard deviation. 0 lets OpenCV infer it from the kernel size."),
                decimals=1,
                special_value_text=QCoreApplication.translate("CVParameterLabels", "Auto"),
                scrub_scale="log",
                log_floor=0.1,
            ),
        )

    def run_as_step(
        self, img: np.ndarray, params: Dict[str, Any], state: Dict[str, Any], *, panel=None
    ) -> CVResult:
        return self._run_image_transform(img, params, preprocess.gaussian_blur)


class MedianBlurStep(_BasePreprocessStep):
    name = "_PreprocessMedianBlur"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Median Blur")
    step_type = "preprocess_median_blur"

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef(
                "kernel",
                QCoreApplication.translate("CVParameterLabels", "Kernel"),
                "int",
                3,
                1,
                15,
                2,
                help=QCoreApplication.translate("CVParameterLabels", "Odd median kernel size. Useful for speckle or salt-and-pepper noise."),
                suffix=QCoreApplication.translate("CVParameterLabels", " px"),
                value_rule="odd_int",
            ),
        )

    def run_as_step(
        self, img: np.ndarray, params: Dict[str, Any], state: Dict[str, Any], *, panel=None
    ) -> CVResult:
        return self._run_image_transform(img, params, preprocess.median_blur)


class ClaheStep(_BasePreprocessStep):
    name = "_PreprocessClahe"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Local Contrast / CLAHE")
    step_type = "preprocess_clahe"

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef(
                "color_mode",
                QCoreApplication.translate("CVParameterLabels", "Mode"),
                "choice",
                "lab_l",
                choices=(
                    Choice("lab_l", QCoreApplication.translate("CVParameterLabels", "Lab L")),
                    Choice("gray", QCoreApplication.translate("CVParameterLabels", "Gray")),
                ),
                help=QCoreApplication.translate("CVParameterLabels", "Apply local contrast either to the Lab luminance channel or to grayscale."),
            ),
            ParamDef(
                "clip_limit",
                QCoreApplication.translate("CVParameterLabels", "Clip limit"),
                "float",
                2.0,
                0.5,
                6.0,
                0.1,
                help=QCoreApplication.translate("CVParameterLabels", "Limits local contrast amplification; higher values can amplify noise."),
                decimals=1,
            ),
            ParamDef(
                "tile_grid",
                QCoreApplication.translate("CVParameterLabels", "Tile grid"),
                "int",
                8,
                2,
                16,
                1,
                help=QCoreApplication.translate("CVParameterLabels", "Number of CLAHE tiles per axis. Smaller tiles adapt more locally."),
                suffix=QCoreApplication.translate("CVParameterLabels", " tiles"),
            ),
        )

    def run_as_step(
        self, img: np.ndarray, params: Dict[str, Any], state: Dict[str, Any], *, panel=None
    ) -> CVResult:
        return self._run_image_transform(img, params, preprocess.apply_clahe)


class ResizeStep(_BasePreprocessStep):
    name = "_PreprocessResize"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Resize / Scale")
    step_type = "preprocess_resize"
    changes_geometry = True
    presentation_support = "none"

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef(
                "mode",
                QCoreApplication.translate("CVParameterLabels", "Mode"),
                "choice",
                "scale",
                choices=(
                    Choice("scale", QCoreApplication.translate("CVParameterLabels", "Scale")),
                    Choice("fit_width", QCoreApplication.translate("CVParameterLabels", "Fit width")),
                    Choice("fit_height", QCoreApplication.translate("CVParameterLabels", "Fit height")),
                    Choice("fit_box", QCoreApplication.translate("CVParameterLabels", "Fit box")),
                    Choice("exact", QCoreApplication.translate("CVParameterLabels", "Exact size")),
                ),
                help=(
                    QCoreApplication.translate("CVParameterLabels", "Scale proportionally or resize to explicit dimensions. "
                    "Width/height 0 means auto for proportional modes.")
                ),
            ),
            ParamDef(
                "scale",
                QCoreApplication.translate("CVParameterLabels", "Scale"),
                "float",
                1.0,
                0.1,
                8.0,
                0.1,
                help=QCoreApplication.translate("CVParameterLabels", "Scale factor used by Scale mode and as fallback for Exact size when a dimension is 0."),
                decimals=2,
                suffix=QCoreApplication.translate("CVParameterLabels", "x"),
            ),
            ParamDef(
                "width",
                QCoreApplication.translate("CVParameterLabels", "Width"),
                "int",
                0,
                0,
                8192,
                1,
                help=QCoreApplication.translate("CVParameterLabels", "Target width in pixels. 0 keeps it automatic for proportional modes."),
                suffix=QCoreApplication.translate("CVParameterLabels", " px"),
                special_value_text=QCoreApplication.translate("CVParameterLabels", "Auto"),
            ),
            ParamDef(
                "height",
                QCoreApplication.translate("CVParameterLabels", "Height"),
                "int",
                0,
                0,
                8192,
                1,
                help=QCoreApplication.translate("CVParameterLabels", "Target height in pixels. 0 keeps it automatic for proportional modes."),
                suffix=QCoreApplication.translate("CVParameterLabels", " px"),
                special_value_text=QCoreApplication.translate("CVParameterLabels", "Auto"),
            ),
            ParamDef(
                "interpolation",
                QCoreApplication.translate("CVParameterLabels", "Interpolation"),
                "choice",
                "area_or_cubic",
                choices=(
                    Choice("area_or_cubic", QCoreApplication.translate("CVParameterLabels", "Auto area/cubic")),
                    Choice("nearest", QCoreApplication.translate("CVParameterLabels", "Nearest")),
                    Choice("linear", QCoreApplication.translate("CVParameterLabels", "Linear")),
                    Choice("area", QCoreApplication.translate("CVParameterLabels", "Area")),
                    Choice("cubic", QCoreApplication.translate("CVParameterLabels", "Cubic")),
                    Choice("lanczos", QCoreApplication.translate("CVParameterLabels", "Lanczos")),
                ),
                help=QCoreApplication.translate("CVParameterLabels", "Auto uses area when shrinking and cubic when enlarging."),
            ),
        )

    def run_as_step(
        self, img: np.ndarray, params: Dict[str, Any], state: Dict[str, Any], *, panel=None
    ) -> CVResult:
        return self._run_spatial_transform(img, params, preprocess.resize_image)


class CropPadStep(_BasePreprocessStep):
    name = "_PreprocessCropPad"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Crop / Pad")
    step_type = "preprocess_crop_pad"
    changes_geometry = True
    spatial_effect = CVSpatialEffect.SCALE_PRESERVING_TRANSFORM
    presentation_support = "none"

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        signed_help = "Positive values crop inward; negative values add padding outward."
        return (
            ParamDef("left", QCoreApplication.translate("CVParameterLabels", "Left"), "int", 0, -4096, 4096, 1, help=signed_help, suffix=QCoreApplication.translate("CVParameterLabels", " px")),
            ParamDef("top", QCoreApplication.translate("CVParameterLabels", "Top"), "int", 0, -4096, 4096, 1, help=signed_help, suffix=QCoreApplication.translate("CVParameterLabels", " px")),
            ParamDef("right", QCoreApplication.translate("CVParameterLabels", "Right"), "int", 0, -4096, 4096, 1, help=signed_help, suffix=QCoreApplication.translate("CVParameterLabels", " px")),
            ParamDef("bottom", QCoreApplication.translate("CVParameterLabels", "Bottom"), "int", 0, -4096, 4096, 1, help=signed_help, suffix=QCoreApplication.translate("CVParameterLabels", " px")),
            ParamDef(
                "pad_mode",
                QCoreApplication.translate("CVParameterLabels", "Pad mode"),
                "choice",
                "constant",
                choices=(
                    Choice("constant", QCoreApplication.translate("CVParameterLabels", "Constant")),
                    Choice("replicate", QCoreApplication.translate("CVParameterLabels", "Replicate")),
                    Choice("reflect", QCoreApplication.translate("CVParameterLabels", "Reflect")),
                    Choice("reflect_101", QCoreApplication.translate("CVParameterLabels", "Reflect 101")),
                ),
                help=QCoreApplication.translate("CVParameterLabels", "Pixel extrapolation mode used only when a side is padded."),
            ),
            ParamDef(
                "pad_value",
                QCoreApplication.translate("CVParameterLabels", "Pad value"),
                "int",
                0,
                0,
                255,
                1,
                help=QCoreApplication.translate("CVParameterLabels", "Fill value for constant padding."),
            ),
        )

    def run_as_step(
        self, img: np.ndarray, params: Dict[str, Any], state: Dict[str, Any], *, panel=None
    ) -> CVResult:
        return self._run_spatial_transform(img, params, preprocess.crop_pad_image)


class RotateStep(_BasePreprocessStep):
    name = "_PreprocessRotate"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Rotate")
    step_type = "preprocess_rotate"
    changes_geometry = True
    spatial_effect = CVSpatialEffect.SCALE_PRESERVING_TRANSFORM
    presentation_support = "none"

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef(
                "angle",
                QCoreApplication.translate("CVParameterLabels", "Angle"),
                "float",
                0.0,
                -180.0,
                180.0,
                0.1,
                help=QCoreApplication.translate("CVParameterLabels", "Rotation angle in degrees. Positive values follow OpenCV's image-coordinate convention."),
                decimals=1,
                suffix=QCoreApplication.translate("CVParameterLabels", " deg"),
            ),
            ParamDef(
                "expand_canvas",
                QCoreApplication.translate("CVParameterLabels", "Expand canvas"),
                "bool",
                True,
                help=QCoreApplication.translate("CVParameterLabels", "Grow the output image so rotated corners are not clipped."),
            ),
            ParamDef(
                "interpolation",
                QCoreApplication.translate("CVParameterLabels", "Interpolation"),
                "choice",
                "linear",
                choices=(
                    Choice("nearest", QCoreApplication.translate("CVParameterLabels", "Nearest")),
                    Choice("linear", QCoreApplication.translate("CVParameterLabels", "Linear")),
                    Choice("cubic", QCoreApplication.translate("CVParameterLabels", "Cubic")),
                    Choice("lanczos", QCoreApplication.translate("CVParameterLabels", "Lanczos")),
                ),
                help=QCoreApplication.translate("CVParameterLabels", "Interpolation used by OpenCV warpAffine."),
            ),
            ParamDef(
                "border_mode",
                QCoreApplication.translate("CVParameterLabels", "Border"),
                "choice",
                "replicate",
                choices=(
                    Choice("constant", QCoreApplication.translate("CVParameterLabels", "Constant")),
                    Choice("replicate", QCoreApplication.translate("CVParameterLabels", "Replicate")),
                    Choice("reflect", QCoreApplication.translate("CVParameterLabels", "Reflect")),
                    Choice("reflect_101", QCoreApplication.translate("CVParameterLabels", "Reflect 101")),
                ),
                help=QCoreApplication.translate("CVParameterLabels", "Pixel extrapolation mode for areas outside the source image."),
            ),
            ParamDef(
                "border_value",
                QCoreApplication.translate("CVParameterLabels", "Border value"),
                "int",
                0,
                0,
                255,
                1,
                help=QCoreApplication.translate("CVParameterLabels", "Fill value for constant borders."),
            ),
        )

    def run_as_step(
        self, img: np.ndarray, params: Dict[str, Any], state: Dict[str, Any], *, panel=None
    ) -> CVResult:
        return self._run_spatial_transform(img, params, preprocess.rotate_image)


class DeskewStep(_BasePreprocessStep):
    name = "_PreprocessDeskew"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Deskew / Straighten")
    step_type = "preprocess_deskew"
    changes_geometry = True
    spatial_effect = CVSpatialEffect.SCALE_PRESERVING_TRANSFORM
    presentation_support = "none"

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef(
                "algorithm",
                QCoreApplication.translate("CVParameterLabels", "Algorithm"),
                "choice",
                "projection_profile",
                choices=(
                    Choice("projection_profile", QCoreApplication.translate("CVParameterLabels", "Projection profile")),
                    Choice("hough_lines", QCoreApplication.translate("CVParameterLabels", "Hough lines")),
                ),
                help=QCoreApplication.translate("CVParameterLabels", "Projection profile is safer for OCR text; Hough lines is useful for line-heavy UI."),
            ),
            ParamDef(
                "max_angle",
                QCoreApplication.translate("CVParameterLabels", "Max angle"),
                "float",
                7.0,
                0.5,
                45.0,
                0.5,
                help=QCoreApplication.translate("CVParameterLabels", "Maximum correction angle searched in either direction."),
                decimals=1,
                suffix=QCoreApplication.translate("CVParameterLabels", " deg"),
            ),
            ParamDef(
                "precision",
                QCoreApplication.translate("CVParameterLabels", "Precision"),
                "choice",
                "balanced",
                choices=(
                    Choice("fast", QCoreApplication.translate("CVParameterLabels", "Fast")),
                    Choice("balanced", QCoreApplication.translate("CVParameterLabels", "Balanced")),
                    Choice("precise", QCoreApplication.translate("CVParameterLabels", "Precise")),
                ),
                help=QCoreApplication.translate("CVParameterLabels", "Controls coarse/fine angle search resolution for projection-profile deskew."),
            ),
            ParamDef(
                "foreground_mode",
                QCoreApplication.translate("CVParameterLabels", "Foreground"),
                "choice",
                "auto",
                choices=(
                    Choice("auto", QCoreApplication.translate("CVParameterLabels", "Auto")),
                    Choice("dark_on_light", QCoreApplication.translate("CVParameterLabels", "Dark on light")),
                    Choice("light_on_dark", QCoreApplication.translate("CVParameterLabels", "Light on dark")),
                ),
                help=QCoreApplication.translate("CVParameterLabels", "Foreground polarity used by the projection-profile detector."),
            ),
            ParamDef(
                "min_confidence",
                QCoreApplication.translate("CVParameterLabels", "Min confidence"),
                "float",
                1.25,
                1.0,
                5.0,
                0.05,
                help=QCoreApplication.translate("CVParameterLabels", "Skip correction when the detected angle is not distinct enough."),
                decimals=2,
                suffix=QCoreApplication.translate("CVParameterLabels", "x"),
            ),
            ParamDef(
                "min_angle_to_apply",
                QCoreApplication.translate("CVParameterLabels", "Min apply angle"),
                "float",
                0.15,
                0.0,
                5.0,
                0.05,
                help=QCoreApplication.translate("CVParameterLabels", "Skip tiny corrections to avoid unnecessary resampling."),
                decimals=2,
                suffix=QCoreApplication.translate("CVParameterLabels", " deg"),
            ),
            ParamDef(
                "expand_canvas",
                QCoreApplication.translate("CVParameterLabels", "Expand canvas"),
                "bool",
                True,
                help=QCoreApplication.translate("CVParameterLabels", "Grow the output image so corrected corners are not clipped."),
            ),
            ParamDef(
                "interpolation",
                QCoreApplication.translate("CVParameterLabels", "Interpolation"),
                "choice",
                "linear",
                choices=(
                    Choice("nearest", QCoreApplication.translate("CVParameterLabels", "Nearest")),
                    Choice("linear", QCoreApplication.translate("CVParameterLabels", "Linear")),
                    Choice("cubic", QCoreApplication.translate("CVParameterLabels", "Cubic")),
                    Choice("lanczos", QCoreApplication.translate("CVParameterLabels", "Lanczos")),
                ),
                help=QCoreApplication.translate("CVParameterLabels", "Interpolation used by OpenCV warpAffine."),
            ),
            ParamDef(
                "border_mode",
                QCoreApplication.translate("CVParameterLabels", "Border"),
                "choice",
                "constant",
                choices=(
                    Choice("constant", QCoreApplication.translate("CVParameterLabels", "Constant")),
                    Choice("replicate", QCoreApplication.translate("CVParameterLabels", "Replicate")),
                    Choice("reflect", QCoreApplication.translate("CVParameterLabels", "Reflect")),
                    Choice("reflect_101", QCoreApplication.translate("CVParameterLabels", "Reflect 101")),
                ),
                help=QCoreApplication.translate("CVParameterLabels", "Pixel extrapolation mode for areas outside the source image."),
            ),
            ParamDef(
                "border_value",
                QCoreApplication.translate("CVParameterLabels", "Border value"),
                "int",
                255,
                0,
                255,
                1,
                help=QCoreApplication.translate("CVParameterLabels", "Fill value for constant borders."),
            ),
        )

    def run_as_step(
        self, img: np.ndarray, params: Dict[str, Any], state: Dict[str, Any], *, panel=None
    ) -> CVResult:
        return self._run_spatial_transform(img, params, preprocess.deskew_image)
