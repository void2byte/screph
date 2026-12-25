"""Repeatable OCR anchor localization for size-changing GUI images."""

from __future__ import annotations

import math
import re
import unicodedata
from typing import Any

import cv2
import numpy as np
from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QImage

from ..core.nodes import ImageToDetectionsMethod
from ..core.schema import Choice, ParamDef
from ..core.schema_helpers import defaults_from_schema
from ..core.types import CVDataKind, CVOutputPort, CVResult, CVResultStatus
from ..text_ocr.gui import TextOCRParams
from ..text_ocr.runner import run_text_ocr


_SIDES = ("left", "right", "top", "bottom")



def _tokens(value: str) -> tuple[str, ...]:
    return tuple(re.findall(r"\w+", unicodedata.normalize("NFKC", value).casefold()))


def _anchor_matches(words: list[dict[str, Any]], phrase: str) -> list[dict[str, Any]]:
    wanted = _tokens(phrase)
    if not wanted:
        return []
    matches: list[dict[str, Any]] = []
    for start in range(len(words)):
        collected: list[str] = []
        selected: list[dict[str, Any]] = []
        for word in words[start:start + len(wanted)]:
            selected.append(word)
            collected.extend(_tokens(str(word["text"])))
            if len(collected) >= len(wanted):
                break
        if tuple(collected) != wanted:
            continue
        boxes = [word["box"] for word in selected]
        heights = [box[3] for box in boxes]
        centers = [box[1] + box[3] / 2 for box in boxes]
        if max(centers) - min(centers) > max(heights) * 0.75:
            continue
        if any(right[0] - (left[0] + left[2]) > max(left[3], right[3]) * 4
               for left, right in zip(boxes, boxes[1:])):
            continue
        x1 = min(box[0] for box in boxes)
        y1 = min(box[1] for box in boxes)
        x2 = max(box[0] + box[2] for box in boxes)
        y2 = max(box[1] + box[3] for box in boxes)
        matches.append({"text": phrase, "bbox": [x1, y1, x2, y2],
                        "confidence": min(float(word["conf"]) for word in selected)})
    return matches


def _preview(image: np.ndarray, box: tuple[int, int, int, int]) -> QImage:
    if image.ndim == 2:
        rgb = cv2.cvtColor(image, cv2.COLOR_GRAY2RGB)
    else:
        rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
    rgb = np.ascontiguousarray(rgb)
    x1, y1, x2, y2 = box
    cv2.rectangle(rgb, (x1, y1), (x2 - 1, y2 - 1), (255, 180, 0), 2)
    height, width = rgb.shape[:2]
    return QImage(rgb.data, width, height, rgb.strides[0], QImage.Format.Format_RGB888).copy()


class TextAnchorRegionCVMethod(ImageToDetectionsMethod):
    name = "Text Anchor Region"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "Text Anchor Region")
    step_type = "text_anchor_region"
    category = "text"
    output_ports = (
        CVOutputPort("detections", CVDataKind.DETECTIONS, "Regions"),
        CVOutputPort("text", CVDataKind.TEXT, "Region text", optional=True),
        CVOutputPort("mask", CVDataKind.MASK, "Region mask", optional=True),
        CVOutputPort("preview", CVDataKind.PREVIEW, "Preview", optional=True),
    )

    def get_params_schema(self, panel) -> tuple[ParamDef, ...]:
        params: list[ParamDef] = []
        labels = {
            "left": (QCoreApplication.translate('TextAnchorRegionCVMethod', "Left anchor text"), QCoreApplication.translate('TextAnchorRegionCVMethod', "Left anchor edge"), QCoreApplication.translate('TextAnchorRegionCVMethod', "Left frame offset")),
            "right": (QCoreApplication.translate('TextAnchorRegionCVMethod', "Right anchor text"), QCoreApplication.translate('TextAnchorRegionCVMethod', "Right anchor edge"), QCoreApplication.translate('TextAnchorRegionCVMethod', "Right frame offset")),
            "top": (QCoreApplication.translate('TextAnchorRegionCVMethod', "Top anchor text"), QCoreApplication.translate('TextAnchorRegionCVMethod', "Top anchor edge"), QCoreApplication.translate('TextAnchorRegionCVMethod', "Top frame offset")),
            "bottom": (QCoreApplication.translate('TextAnchorRegionCVMethod', "Bottom anchor text"), QCoreApplication.translate('TextAnchorRegionCVMethod', "Bottom anchor edge"), QCoreApplication.translate('TextAnchorRegionCVMethod', "Bottom frame offset")),
        }
        for side in _SIDES:
            anchor_label, edge_label, offset_label = labels[side]
            params.extend((
                ParamDef(f"{side}_anchor", anchor_label, "str", ""),
                ParamDef(f"{side}_anchor_edge", edge_label, "choice",
                         "start" if side in {"left", "top"} else "end",
                         choices=(Choice("start", QCoreApplication.translate('TextAnchorRegionCVMethod', "Start")), Choice("end", QCoreApplication.translate('TextAnchorRegionCVMethod', "End")))),
                ParamDef(f"{side}_offset_fraction", offset_label,
                         "float", 0.0, -1.0, 1.0, 0.01, decimals=3),
            ))
        params.extend((
            ParamDef("min_confidence", QCoreApplication.translate('TextAnchorRegionCVMethod', "Minimum anchor confidence"), "int", 40, 0, 100, 1),
            ParamDef("read_region_text", QCoreApplication.translate('TextAnchorRegionCVMethod', "Read text inside region"), "bool", True),
            ParamDef("language", QCoreApplication.translate('TextAnchorRegionCVMethod', "OCR language"), "str", ""),
            ParamDef("psm", QCoreApplication.translate('TextAnchorRegionCVMethod', "OCR page segmentation"), "int", 6, 0, 13, 1),
            ParamDef("scale", QCoreApplication.translate('TextAnchorRegionCVMethod', "OCR image scale"), "int", 2, 1, 4, 1),
            ParamDef("preprocess", QCoreApplication.translate('TextAnchorRegionCVMethod', "OCR preprocessing"), "choice", "otsu",
                     choices=(Choice("none", QCoreApplication.translate("CVParameterLabels", "none")), Choice("otsu", QCoreApplication.translate("CVParameterLabels", "otsu")),
                              Choice("adaptive", QCoreApplication.translate("CVParameterLabels", "adaptive")))),
        ))
        return tuple(params)

    def get_default_params(self, panel) -> dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def run(self, panel, roi_img: np.ndarray, params: dict[str, Any], *, force_save: bool = False) -> CVResult:
        source = self.step_type
        if roi_img is None or not isinstance(roi_img, np.ndarray) or roi_img.size == 0:
            return CVResult.failure(QCoreApplication.translate('TextAnchorRegionCVMethod', "Source image is unavailable."), code="source_missing",
                                    status=CVResultStatus.USER_CONFIG_ERROR, source=source)
        height, width = roi_img.shape[:2]
        configured = {side: str(params.get(f"{side}_anchor") or "").strip() for side in _SIDES}
        if not any(configured.values()):
            return CVResult.failure(QCoreApplication.translate('TextAnchorRegionCVMethod', "Configure at least one visible text anchor."),
                                    code="anchor_missing", status=CVResultStatus.USER_CONFIG_ERROR,
                                    source=source)
        if any(len(value) > 120 for value in configured.values()):
            return CVResult.failure(QCoreApplication.translate('TextAnchorRegionCVMethod', "Anchor text is too long."), code="anchor_invalid",
                                    status=CVResultStatus.USER_CONFIG_ERROR, source=source)
        try:
            confidence = int(params.get("min_confidence", 40))
            if not 0 <= confidence <= 100:
                raise ValueError("min_confidence")
            ocr_params = TextOCRParams(backend="tesseract", conf_min=confidence,
                                       psm=int(params.get("psm", 6)),
                                       scale=int(params.get("scale", 2)),
                                       preprocess=str(params.get("preprocess", "otsu")),
                                       language=str(params.get("language", "") or ""))
            offsets = {side: float(params.get(f"{side}_offset_fraction", 0.0)) for side in _SIDES}
            if any(not math.isfinite(value) or not -1 <= value <= 1 for value in offsets.values()):
                raise ValueError("offset_fraction")
            edges = {side: str(params.get(f"{side}_anchor_edge") or
                               ("start" if side in {"left", "top"} else "end")) for side in _SIDES}
            if any(value not in {"start", "end"} for value in edges.values()):
                raise ValueError("anchor_edge")
        except (TypeError, ValueError) as exc:
            return CVResult.failure(QCoreApplication.translate('TextAnchorRegionCVMethod', "Invalid text anchor parameters: {field}").format(field=exc),
                                    code="anchor_invalid", status=CVResultStatus.USER_CONFIG_ERROR,
                                    source=source)
        _mask, _contours, metrics, _ocr_preview = run_text_ocr(roi_img, ocr_params, panel=panel)
        if metrics.get("error"):
            return CVResult.failure(str(metrics["error"]), code="ocr_unavailable",
                                    status=CVResultStatus.USER_CONFIG_ERROR, source=source)
        words = list(metrics.get("ocr_data") or [])
        anchors: dict[str, dict[str, Any]] = {}
        for side, phrase in configured.items():
            if not phrase:
                continue  # Explicit frame edge for this boundary.
            matches = _anchor_matches(words, phrase)
            if len(matches) != 1:
                code = "anchor_not_found" if not matches else "anchor_ambiguous"
                return CVResult.failure(QCoreApplication.translate('TextAnchorRegionCVMethod', "Text anchor for {side} has {count} matches.").format(
                    side=side, count=len(matches)), code=code,
                    status=CVResultStatus.OK_EMPTY, source=source,
                    metrics={"matched_anchor_count": len(anchors), "failed_anchor_matches": len(matches)})
            anchors[side] = matches[0]
        coordinates = {}
        for side in _SIDES:
            extent = width if side in {"left", "right"} else height
            match = anchors.get(side)
            if match is None:
                position = 0 if side in {"left", "top"} else extent
            else:
                index = 0 if side in {"left", "right"} else 1
                position = match["bbox"][index + (2 if edges[side] == "end" else 0)]
            coordinates[side] = int(round(position + offsets[side] * extent))
        x1, x2 = coordinates["left"], coordinates["right"]
        y1, y2 = coordinates["top"], coordinates["bottom"]
        if not (0 <= x1 < x2 <= width and 0 <= y1 < y2 <= height):
            return CVResult.failure(QCoreApplication.translate('TextAnchorRegionCVMethod', "Anchor boundaries do not form a region inside the source image."),
                                    code="region_invalid", status=CVResultStatus.USER_CONFIG_ERROR,
                                    source=source, metrics={"source_width": width, "source_height": height})
        target_text = ""
        if bool(params.get("read_region_text", True)):
            if x2 - x1 < 10 or y2 - y1 < 10:
                return CVResult.failure(QCoreApplication.translate('TextAnchorRegionCVMethod', "Located region is too small for OCR."),
                                        code="region_too_small", status=CVResultStatus.USER_CONFIG_ERROR,
                                        source=source)
            _region_mask, _region_contours, region_metrics, _region_preview = run_text_ocr(
                roi_img[y1:y2, x1:x2], ocr_params, panel=panel)
            if region_metrics.get("error"):
                return CVResult.failure(str(region_metrics["error"]), code="region_ocr_failed",
                                        status=CVResultStatus.RUNTIME_ERROR, source=source)
            target_text = str(region_metrics.get("ocr_text") or "")
        mask = np.zeros((height, width), dtype=np.uint8)
        mask[y1:y2, x1:x2] = 255
        box = (x1, y1, x2, y2)
        detection = {"bbox": list(box), "label": "text_anchor_region",
                     "score": min((item["confidence"] for item in anchors.values()), default=0.0) / 100,
                     "text": target_text[:500]}
        return CVResult(mask=mask, detections=[detection], text=target_text,
                        metrics={"matched_anchor_count": len(anchors), "region_width": x2 - x1,
                                 "region_height": y2 - y1, "source_width": width, "source_height": height},
                        data={"anchors": anchors, "target_bbox": list(box),
                              "detections": [detection], "text": target_text},
                        preview_qimg=_preview(roi_img, box))
