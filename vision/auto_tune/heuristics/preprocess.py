from __future__ import annotations

import numpy as np

from ..base import BaseHeuristic, HeuristicResult, ImageAnalysis
from screph_process.messages import translate


def _small_image_scale(analysis: ImageAnalysis) -> float:
    short_side = max(1, min(int(analysis.width or 0), int(analysis.height or 0)))
    if short_side < 180:
        return 3.0
    if short_side < 360:
        return 2.0
    return 1.0


class GrayscalePreprocessHeuristic(BaseHeuristic):
    algorithm = "_PreprocessGrayscale"
    description = "Настройка grayscale preprocessing"

    def analyze(self, image: np.ndarray, analysis: ImageAnalysis) -> HeuristicResult:
        return HeuristicResult(
            params={"keep_channels": True},
            confidence=0.75,
            explanation=translate(
                "VisionMessages",
                "Сохраняем 3 канала, чтобы downstream CV-методы получали ожидаемый "
                "BGR-like формат",
            ),
        )


class BrightnessContrastPreprocessHeuristic(BaseHeuristic):
    algorithm = "_PreprocessBrightnessContrast"
    description = "Настройка яркости и контраста"

    def analyze(self, image: np.ndarray, analysis: ImageAnalysis) -> HeuristicResult:
        alpha = 1.0
        beta = 0
        explanation = translate("VisionMessages", "Изображение уже выглядит сбалансированным")
        confidence = 0.55

        if analysis.is_low_light:
            alpha = 1.15
            beta = 28
            explanation = translate(
                "VisionMessages",
                "Низкая яркость: немного повышены brightness и contrast",
            )
            confidence = 0.72
        elif analysis.histogram_mean > 190:
            alpha = 0.95
            beta = -18
            explanation = translate("VisionMessages", "Светлое изображение: яркость слегка снижена")
            confidence = 0.62
        elif analysis.histogram_std and analysis.histogram_std < 35:
            alpha = 1.35
            beta = 6
            explanation = translate("VisionMessages", "Низкий локальный контраст: повышен contrast")
            confidence = 0.68

        return HeuristicResult(
            params={"alpha": alpha, "beta": beta},
            confidence=confidence,
            explanation=explanation,
        )


class GammaPreprocessHeuristic(BaseHeuristic):
    algorithm = "_PreprocessGamma"
    description = "Настройка gamma correction"

    def analyze(self, image: np.ndarray, analysis: ImageAnalysis) -> HeuristicResult:
        gamma = 1.0
        explanation = translate("VisionMessages", "Gamma оставлена без изменений")
        confidence = 0.55
        if analysis.is_low_light:
            gamma = 0.75
            explanation = translate(
                "VisionMessages",
                "Тёмное изображение: gamma ниже 1 осветляет средние тона",
            )
            confidence = 0.72
        elif analysis.histogram_mean > 190:
            gamma = 1.25
            explanation = translate(
                "VisionMessages",
                "Светлое изображение: gamma выше 1 приглушает средние тона",
            )
            confidence = 0.62
        return HeuristicResult(
            params={"gamma": gamma},
            confidence=confidence,
            explanation=explanation,
        )


class GaussianBlurPreprocessHeuristic(BaseHeuristic):
    algorithm = "_PreprocessGaussianBlur"
    description = "Настройка Gaussian blur"

    def analyze(self, image: np.ndarray, analysis: ImageAnalysis) -> HeuristicResult:
        if analysis.is_noisy:
            return HeuristicResult(
                params={"kernel": 5, "sigma": 0.0},
                confidence=0.72,
                explanation=translate(
                    "VisionMessages",
                    "Шумное изображение: выбран умеренный Gaussian blur",
                ),
            )
        if analysis.edge_density > 0.18:
            return HeuristicResult(
                params={"kernel": 1, "sigma": 0.0},
                confidence=0.62,
                explanation=translate(
                    "VisionMessages",
                    "Много тонких границ: blur почти отключён, чтобы не размыть детали",
                ),
            )
        return HeuristicResult(
            params={"kernel": 3, "sigma": 0.0},
            confidence=0.6,
            explanation=translate(
                "VisionMessages",
                "Лёгкое сглаживание перед downstream CV-методом",
            ),
        )


class MedianBlurPreprocessHeuristic(BaseHeuristic):
    algorithm = "_PreprocessMedianBlur"
    description = "Настройка Median blur"

    def analyze(self, image: np.ndarray, analysis: ImageAnalysis) -> HeuristicResult:
        kernel = 5 if analysis.is_noisy and analysis.edge_density < 0.08 else 3
        return HeuristicResult(
            params={"kernel": kernel},
            confidence=0.68 if analysis.is_noisy else 0.55,
            explanation=translate(
                "VisionMessages",
                "Median blur полезен для точечного шума без сильного смазывания границ",
            ),
        )


class ClahePreprocessHeuristic(BaseHeuristic):
    algorithm = "_PreprocessClahe"
    description = "Настройка локального контраста CLAHE"

    def analyze(self, image: np.ndarray, analysis: ImageAnalysis) -> HeuristicResult:
        clip_limit = 2.0
        tile_grid = 8
        confidence = 0.58
        explanation = translate("VisionMessages", "Умеренное усиление локального контраста")
        if analysis.histogram_std and analysis.histogram_std < 35:
            clip_limit = 3.0
            tile_grid = 8
            confidence = 0.72
            explanation = translate(
                "VisionMessages",
                "Низкий контраст: усилен локальный contrast через CLAHE",
            )
        elif analysis.is_noisy:
            clip_limit = 1.5
            tile_grid = 12
            confidence = 0.62
            explanation = translate(
                "VisionMessages",
                "Шумное изображение: CLAHE ограничен, чтобы не усиливать шум",
            )

        return HeuristicResult(
            params={
                "color_mode": "lab_l" if image.ndim == 3 else "gray",
                "clip_limit": clip_limit,
                "tile_grid": tile_grid,
            },
            confidence=confidence,
            explanation=explanation,
        )


class ResizePreprocessHeuristic(BaseHeuristic):
    algorithm = "_PreprocessResize"
    description = "Настройка resize/upscale preprocessing"

    def analyze(self, image: np.ndarray, analysis: ImageAnalysis) -> HeuristicResult:
        scale = _small_image_scale(analysis)
        return HeuristicResult(
            params={
                "mode": "scale",
                "scale": scale,
                "width": 0,
                "height": 0,
                "interpolation": "area_or_cubic",
            },
            confidence=0.68 if scale > 1.0 else 0.5,
            explanation=(
                translate("VisionMessages", "Малое изображение: предложен upscale для OCR/деталей")
                if scale > 1.0
                else translate("VisionMessages", "Размер уже достаточный: масштаб оставлен 1x")
            ),
        )


class CropPadPreprocessHeuristic(BaseHeuristic):
    algorithm = "_PreprocessCropPad"
    description = "Настройка crop/pad preprocessing"

    def analyze(self, image: np.ndarray, analysis: ImageAnalysis) -> HeuristicResult:
        return HeuristicResult(
            params={
                "left": 0,
                "top": 0,
                "right": 0,
                "bottom": 0,
                "pad_mode": "constant",
                "pad_value": 0,
            },
            confidence=0.45,
            explanation=translate(
                "VisionMessages",
                "Без явной цели безопаснее не менять границы изображения",
            ),
        )


class RotatePreprocessHeuristic(BaseHeuristic):
    algorithm = "_PreprocessRotate"
    description = "Настройка manual rotate preprocessing"

    def analyze(self, image: np.ndarray, analysis: ImageAnalysis) -> HeuristicResult:
        return HeuristicResult(
            params={
                "angle": 0.0,
                "expand_canvas": True,
                "interpolation": "linear",
                "border_mode": "replicate",
                "border_value": 0,
            },
            confidence=0.45,
            explanation=translate(
                "VisionMessages",
                "Без явной цели VLM/пользователя безопаснее не поворачивать изображение",
            ),
        )


class DeskewPreprocessHeuristic(BaseHeuristic):
    algorithm = "_PreprocessDeskew"
    description = "Настройка deskew preprocessing"

    def analyze(self, image: np.ndarray, analysis: ImageAnalysis) -> HeuristicResult:
        algorithm = "hough_lines" if analysis.edge_density > 0.12 else "projection_profile"
        return HeuristicResult(
            params={
                "algorithm": algorithm,
                "max_angle": 7.0,
                "precision": "balanced",
                "foreground_mode": "auto",
                "min_confidence": 1.25,
                "min_angle_to_apply": 0.15,
                "expand_canvas": True,
                "interpolation": "linear",
                "border_mode": "constant",
                "border_value": 255,
            },
            confidence=0.62,
            explanation=translate(
                "VisionMessages",
                "Deskew включён в безопасном режиме с ограниченным диапазоном углов",
            ),
        )


__all__ = [
    "BrightnessContrastPreprocessHeuristic",
    "ClahePreprocessHeuristic",
    "CropPadPreprocessHeuristic",
    "DeskewPreprocessHeuristic",
    "GammaPreprocessHeuristic",
    "GaussianBlurPreprocessHeuristic",
    "GrayscalePreprocessHeuristic",
    "MedianBlurPreprocessHeuristic",
    "ResizePreprocessHeuristic",
    "RotatePreprocessHeuristic",
]
