import numpy as np

from ..base import BaseHeuristic, HeuristicResult, ImageAnalysis
from screph_process.messages import translate


class TextOCRHeuristic(BaseHeuristic):
    algorithm = "Text / OCR"
    description = "Tune OCR settings (PSM, OEM, preprocessing and confidence threshold)"

    def analyze(self, image: np.ndarray, analysis: ImageAnalysis) -> HeuristicResult:
        h, w = image.shape[:2]
        aspect = (w / h) if h else 1.0

        invert = bool(analysis.histogram_mean < 110 and analysis.histogram_std < 80)

        if analysis.is_high_contrast and not analysis.is_noisy:
            preprocess = "none" if analysis.histogram_std > 75 else "otsu"
        else:
            preprocess = (
                "adaptive" if analysis.is_noisy or analysis.is_low_light else "otsu"
            )

        scale = 2 if min(h, w) < 320 else 1

        if aspect >= 4.0 and h < 140:
            psm = 7
            psm_explain = translate("VisionMessages", "одна строка")
        elif aspect <= 0.45 and w < 180:
            psm = 5
            psm_explain = translate("VisionMessages", "вертикальный блок")
        elif analysis.edge_density > 0.12:
            psm = 11
            psm_explain = translate("VisionMessages", "разреженный текст")
        else:
            psm = 6
            psm_explain = translate("VisionMessages", "блок текста")

        if analysis.is_high_contrast and not analysis.is_noisy:
            conf_min = 50
        elif analysis.is_noisy:
            conf_min = 35
        else:
            conf_min = 40

        params = {
            "language": "auto",
            "ocr_conf_min": int(conf_min),
            "ocr_psm": int(psm),
            "ocr_oem": 3,
            "ocr_scale": int(scale),
            "ocr_preprocess": str(preprocess),
            "ocr_invert": bool(invert),
            "ocr_dpi": 300,
        }

        confidence = 0.65
        explanation = (
            f"OCR: preprocess={preprocess}, invert={invert}, scale={scale}, "
            f"psm={psm} ({psm_explain}), conf_min={conf_min}"
        )

        warnings = []
        if min(h, w) < 40:
            warnings.append(
                translate(
                    "VisionMessages",
                    "ROI слишком маленький для стабильного OCR (увеличьте область или "
                    "scale).",
                )
            )

        return HeuristicResult(
            params=params,
            confidence=confidence,
            explanation=explanation,
            alternatives=[
                {
                    "language": "auto",
                    "ocr_psm": 6,
                    "ocr_preprocess": "otsu",
                    "ocr_invert": invert,
                    "ocr_scale": scale,
                    "ocr_conf_min": 40,
                    "ocr_oem": 3,
                    "ocr_dpi": 300,
                },
                {
                    "language": "auto",
                    "ocr_psm": 11,
                    "ocr_preprocess": "adaptive",
                    "ocr_invert": invert,
                    "ocr_scale": 2,
                    "ocr_conf_min": 30,
                    "ocr_oem": 3,
                    "ocr_dpi": 300,
                },
            ],
            warnings=warnings,
        )
